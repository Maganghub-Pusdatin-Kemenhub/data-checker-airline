import argparse
import os
import secrets
import sys
from pathlib import Path
from urllib.parse import parse_qs

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, PlainTextResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import config
from worker import parse_month


# --- CONSTANTS & STATE ---

app = FastAPI(title="Simulator HUBNET (pengembangan)", version="0.1")
security = HTTPBasic(auto_error=False)
_state = {"scenario": "ok"}

# Explicit default export month; filename does not auto-detect months.
MONTH_FILES = {"2026-08": config.DATA_FILE}


# --- HELPERS ---

# Function to verify HTTP Basic credentials against simulation env vars, because tests exercise auth checks
def _cek_kredensial(cred: HTTPBasicCredentials | None = Depends(security)):
    user = os.environ.get("FAKE_HUBNET_USER", "simulasi")
    password = os.environ.get("FAKE_HUBNET_PASS", "simulasi")
    if cred is None:
        raise HTTPException(
            status_code=401,
            detail="Kredensial simulasi diperlukan.",
            headers={"WWW-Authenticate": "Basic"},
        )

    user_ok = secrets.compare_digest(cred.username, user)
    pass_ok = secrets.compare_digest(cred.password, password)
    if not (user_ok and pass_ok):
        raise HTTPException(
            status_code=401,
            detail="Kredensial simulasi ditolak.",
            headers={"WWW-Authenticate": "Basic"},
        )


# --- ROUTES ---

# Function to report live simulator status and configured months, because callers probe readiness before tests
@app.get("/")
def status():
    return {
        "simulator": True,
        "catatan": "Simulator pengembangan, bukan HUBNET asli.",
        "scenario": _state["scenario"],
        "months": sorted(MONTH_FILES),
    }


# Function to serve monthly HUBNET JSON exports under the active test scenario, because local runs avoid live APIs
@app.post("/nle-udara/get-data-pax-airlines")
async def get_data_pax(request: Request, _=Depends(_cek_kredensial)):
    if _state["scenario"] == "malformed":
        return PlainTextResponse("bukan-json", status_code=200)

    # This part reads and validates the requested month form field, because invalid formats fail fast
    body = await request.body()
    form = parse_qs(body.decode("utf-8"))
    month = form.get("month", [""])[0].strip()
    try:
        parse_month(month)
    except argparse.ArgumentTypeError as exc:
        raise HTTPException(422, "Bulan harus YYYY-MM.") from exc

    path = MONTH_FILES.get(month)
    if path is None:
        raise HTTPException(404, "Berkas bulan ini tidak tersedia.")

    if _state["scenario"] == "empty":
        return []

    return FileResponse(path, media_type="application/json")


# --- ENTRYPOINT ---

# Function to configure simulated month-file mappings from CLI args and start uvicorn, because local setups override paths
def main():
    import uvicorn

    parser = argparse.ArgumentParser(description="Simulator HUBNET untuk pengembangan.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8100)
    parser.add_argument("--month-file", action="append", default=[], metavar="YYYY-MM=PATH")
    args = parser.parse_args()

    # This part replaces the default month mapping when explicit CLI paths are provided
    if args.month_file:
        MONTH_FILES.clear()
        for mapping in args.month_file:
            month, separator, raw_path = mapping.partition("=")
            try:
                parse_month(month)
            except argparse.ArgumentTypeError as exc:
                parser.error(str(exc))

            if not separator or month in MONTH_FILES:
                parser.error("Pemetaan ganda atau berkas tidak tersedia.")

            file_path = Path(raw_path)
            config.ensure_standard_export_name(file_path.parent)
            if not file_path.is_file():
                parser.error("Pemetaan ganda atau berkas tidak tersedia.")

            MONTH_FILES[month] = file_path

    # This part verifies every configured monthly file exists on disk before binding the port
    for path in MONTH_FILES.values():
        config.ensure_standard_export_name(path.parent)
        if not path.is_file():
            parser.error("Berkas sumber bulanan tidak tersedia.")

    print(f"Simulator HUBNET di http://{args.host}:{args.port} skenario={_state['scenario']}")
    print(f"Bulan tersedia: {sorted(MONTH_FILES)}; berkas dibaca saat diminta.")
    print(
        "Kredensial simulasi: lihat FAKE_HUBNET_USER / FAKE_HUBNET_PASS "
        "(bawaan: simulasi / simulasi)."
    )
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
