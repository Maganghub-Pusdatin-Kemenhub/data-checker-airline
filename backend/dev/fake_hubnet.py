import argparse
import asyncio
from datetime import date
import json
import math
import os
import secrets
import sys
from pathlib import Path
from urllib.parse import parse_qs

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import PlainTextResponse, StreamingResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import config
from etl_trace import Trace, span, current
from uuid import UUID, uuid4

# --- CONSTANTS & STATE ---

PER_PAGE_MAX = 100
SKENARIO = {
    "ok", "empty", "unauthorized", "fail_page2", "slow", "no_pagination", "malformed",
}

app = FastAPI(title="Simulator HUBNET (pengembangan)", version="0.1")
security = HTTPBasic(auto_error=False)
_state = {"scenario": os.environ.get("FAKE_HUBNET_SCENARIO", "ok")}

# Explicit default export month; filename does not auto-detect months.
MONTH_FILES = {"2026-08": config.DATA_FILE}


# --- SOURCE & TIMING HELPERS ---

# Function to load and date-index a local HUBNET JSON file, because legacy FLT_DATE queries page by date
def _load_records(path):
    with open(path, encoding="utf-8") as source:
        records = json.load(source)
    if not isinstance(records, list) or not all(isinstance(row, dict) for row in records):
        raise ValueError("Ekspor HUBNET harus berupa daftar objek JSON.")
    by_date = {}
    for row in records:
        day = str(row.get("FLT_DATE") or "")[:10]
        by_date.setdefault(day, []).append(row)
    return records, by_date


# Function to lazily load legacy date globals on module access, because monthly streams avoid building the full index
def __getattr__(name):
    # Explicit legacy date contract only; monthly requests never build this index.
    if name in ("RECORDS", "RECORDS_BY_DATE"):
        records, by_date = _load_records(config.DATA_FILE)
        return records if name == "RECORDS" else by_date
    raise AttributeError(name)


class SourceTiming:
    # Function to store the wrapped ASGI app, because traced simulator runs emit source-side spans
    def __init__(self, app):
        self.inner = app

    # Function to record source HTTP send timings when X-ETL-Trace-Id is supplied, because traces correlate caller/server latency
    async def __call__(self, scope, receive, send):
        headers = dict(scope.get("headers", []))
        raw = headers.get(b"x-etl-trace-id")
        if scope["type"] != "http" or not raw:
            return await self.inner(scope, receive, send)
        try:
            trace_id = str(UUID(raw.decode("ascii")))
        except (ValueError, UnicodeError):
            return await self.inner(scope, receive, send)
        with Trace(config.RESULTS_DIR / "etl-traces", "source", trace_id,
                   process="source-" + str(uuid4())):
            # Function to time each ASGI body chunk sent back to the ETL client
            async def timed_send(message):
                with span("source.http.send", bytes=len(message.get("body", b""))):
                    await send(message)

            with span("source.http.complete"):
                await self.inner(scope, receive, timed_send)


app.add_middleware(SourceTiming)


# Function to verify HTTP Basic credentials against configured simulation env vars, because client tests test auth failures
def _cek_kredensial(cred: HTTPBasicCredentials | None = Depends(security)):
    with span("source.authenticate"):
        user = os.environ.get("FAKE_HUBNET_USER", "simulasi")
        password = os.environ.get("FAKE_HUBNET_PASS", "simulasi")
        if cred is None:
            raise HTTPException(
                status_code=401,
                detail="Kredensial simulasi diperlukan.",
                headers={"WWW-Authenticate": "Basic"},
            )
        cocok = secrets.compare_digest(cred.username, user) and secrets.compare_digest(
            cred.password, password
        )
        if not cocok:
            raise HTTPException(
                status_code=401,
                detail="Kredensial simulasi ditolak.",
                headers={"WWW-Authenticate": "Basic"},
            )


# Function to parse integer form parameters with 400 error reporting, because query pagination expects ints
def _angka(form, nama, bawaan):
    nilai = form.get(nama, [str(bawaan)])[0]
    try:
        return int(nilai)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail=f"{nama} harus bilangan bulat.")


# --- SIMULATOR ROUTES & ENTRYPOINT ---

# Function to report live simulator status and configured months, because callers probe readiness before tests
@app.get("/")
def status():
    return {
        "simulator": True,
        "catatan": "Simulator pengembangan, bukan HUBNET asli.",
        "scenario": _state["scenario"],
        "months": sorted(MONTH_FILES),
    }


# Function to switch active fault-injection scenario at runtime, because test suites exercise retries without restarts
@app.post("/_scenario/{nama}")
def ganti_skenario(nama: str):
    if nama not in SKENARIO:
        raise HTTPException(status_code=400, detail=f"Skenario tidak dikenal: {nama}")
    _state["scenario"] = nama
    return {"scenario": nama}


# Function to stream monthly exports or paginate legacy FLT_DATE slices under the active fault scenario
@app.post("/nle-udara/get-data-pax-airlines")
async def get_data_pax(request: Request, _=Depends(_cek_kredensial)):
    # Apply global scenario overrides (auth failure, artificial latency, malformed payload) first.
    skenario = _state["scenario"]
    if skenario == "unauthorized":
        raise HTTPException(status_code=401, detail="Kredensial ditolak (skenario simulasi).")
    if skenario == "slow":
        await asyncio.sleep(float(os.environ.get("FAKE_HUBNET_DELAY", "65")))
    if skenario == "malformed":
        return PlainTextResponse("bukan-json", status_code=200)

    # Stream configured monthly file bytes when month form parameter is sent.
    form = parse_qs((await request.body()).decode("utf-8"))
    if "month" in form:
        with span("source.month.select"):
            month = form["month"][0]
            if current():
                current().month = month
            from worker import parse_month
            try:
                parse_month(month)
            except argparse.ArgumentTypeError as exc:
                raise HTTPException(422, "Bulan harus YYYY-MM.") from exc
            path = MONTH_FILES.get(month)
            if path is None:
                raise HTTPException(404, "Berkas bulan ini tidak tersedia.")
        if skenario == "empty":
            return []

        # Function to stream 1 MiB file chunks while logging traced read spans
        def chunks():
            with span("source.file.open"):
                source = open(path, "rb")
            try:
                batch = 0
                while True:
                    batch += 1
                    with span("source.file.read", batch_no=batch) as info:
                        chunk = source.read(1 << 20)
                        info["bytes"] = len(chunk)
                    if not chunk:
                        break
                    yield chunk
            finally:
                with span("source.file.close"):
                    source.close()

        return StreamingResponse(chunks(), media_type="application/json")

    # Serve legacy paginated FLT_DATE contract when no month parameter is supplied.
    records, records_by_date = _load_records(config.DATA_FILE)
    if not form.get("FLT_DATE", [""])[0].strip():
        raise HTTPException(status_code=400, detail="FLT_DATE wajib diisi.")
    requested_date = form["FLT_DATE"][0].strip()
    try:
        if date.fromisoformat(requested_date).isoformat() != requested_date:
            raise ValueError
    except ValueError:
        raise HTTPException(status_code=400, detail="FLT_DATE harus tanggal sah YYYY-MM-DD.")
    page = _angka(form, "page", 1)
    per_page = _angka(form, "per_page", PER_PAGE_MAX)
    if page < 1:
        raise HTTPException(status_code=400, detail="page minimal 1.")
    if not 1 <= per_page <= PER_PAGE_MAX:
        raise HTTPException(status_code=400, detail=f"per_page 1 sampai {PER_PAGE_MAX}.")

    if skenario == "fail_page2" and page == 2:
        raise HTTPException(status_code=503, detail="Halaman 2 gagal (skenario simulasi).")

    data = [] if skenario == "empty" else records_by_date.get(requested_date, [])
    last_page = max(1, math.ceil(len(data) / per_page))
    potong = data[(page - 1) * per_page: page * per_page]

    if skenario == "no_pagination":
        # Simulate missing pagination metadata; clients must reject this as incomplete.
        return {"data": potong}

    return {
        "data": potong,
        "pagination": {
            "current_page": page,
            "last_page": last_page,
            "per_page": per_page,
            "total": len(data),
        },
    }


# Function to configure simulated month-file mappings from CLI args and start uvicorn
def main():
    import uvicorn

    parser = argparse.ArgumentParser(description="Simulator HUBNET untuk pengembangan.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8100)
    parser.add_argument("--scenario", choices=sorted(SKENARIO), default=None)
    parser.add_argument("--month-file", action="append", default=[], metavar="YYYY-MM=PATH")
    args = parser.parse_args()
    if args.month_file:
        MONTH_FILES.clear()
        for mapping in args.month_file:
            month, separator, path = mapping.partition("=")
            from worker import parse_month
            try:
                parse_month(month)
            except argparse.ArgumentTypeError as exc:
                parser.error(str(exc))
            if not separator or month in MONTH_FILES:
                parser.error("Pemetaan ganda atau berkas tidak tersedia.")
            config.ensure_standard_export_name(Path(path).parent)
            if not Path(path).is_file():
                parser.error("Pemetaan ganda atau berkas tidak tersedia.")
            MONTH_FILES[month] = Path(path)
    for path in MONTH_FILES.values():
        config.ensure_standard_export_name(path.parent)
        if not path.is_file():
            parser.error("Berkas sumber bulanan tidak tersedia.")
    if args.scenario:
        _state["scenario"] = args.scenario
    print(f"Simulator HUBNET di http://{args.host}:{args.port} skenario={_state['scenario']}")
    print(f"Bulan tersedia: {sorted(MONTH_FILES)}; berkas dibaca saat diminta.")
    print("Kredensial simulasi: lihat FAKE_HUBNET_USER / FAKE_HUBNET_PASS "
          "(bawaan: simulasi / simulasi).")
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
