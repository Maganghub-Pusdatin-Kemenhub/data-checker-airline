import argparse
from collections.abc import Callable, Sequence
import math
import time
from typing import Any, cast
from uuid import uuid4

import httpx

import config
from worker import parse_month, parse_run_id

# --- CONSTANTS & ARG PARSING ---

_VALID_STATUSES = {"running", "ingested", "published", "superseded", "failed"}


# Function to validate positive finite CLI timeouts, because zero or NaN would break polling deadlines
def _positive_seconds(value: str) -> float:
    try:
        seconds = float(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("Gunakan angka detik yang lebih besar dari nol.") from exc

    if not math.isfinite(seconds) or seconds <= 0:
        raise argparse.ArgumentTypeError("Gunakan angka detik yang lebih besar dari nol.")

    return seconds


# --- HTTP POLLING & STARTUP HELPERS ---

# Function to cap HTTP timeouts to the remaining run budget, because calls must stop at the overall deadline
def _remaining_request_timeout(deadline: float) -> float | None:
    remaining = deadline - time.monotonic()
    return None if remaining <= 0 else min(config.ETL_REQUEST_TIMEOUT_SECONDS, remaining)


# Function to query run status from the ETL control API, because POST failures may still leave a run active
def _request_status(
    client: Any,
    run_id: str,
    month: str,
    headers: dict[str, str],
    timeout_seconds: float,
    *,
    stage: str = "publication",
) -> tuple[dict[str, Any] | None, str | None]:
    # This part fetches the run status endpoint, because split mode can stop early at ingest
    try:
        if stage == "ingest":
            response = client.get(f"/runs/{run_id}", headers=headers, timeout=timeout_seconds, params={"stage": "ingest"})
        else:
            response = client.get(f"/runs/{run_id}", headers=headers, timeout=timeout_seconds)
    except httpx.RequestError:
        return None, "unreachable"

    if response.status_code == 404:
        return None, "missing"
    if response.status_code != 200:
        return None, f"http-{response.status_code}"

    # This part decodes the JSON body, because non-JSON or non-dict payloads mean a broken server
    try:
        raw: Any = response.json()
    except ValueError:
        return None, "invalid-json"

    if not isinstance(raw, dict):
        return None, "invalid-json-shape"

    # This part checks every status field explicitly, because polling relies on exact run_id, month, and state
    status: dict[str, Any] = {str(k): v for k, v in cast(dict[Any, Any], raw).items()}
    if status.get("run_id") != run_id:
        return None, "run-id-mismatch"
    if status.get("month") != month:
        return None, "month-mismatch"
    if status.get("status") not in _VALID_STATUSES:
        return None, "unknown-status"
    if not isinstance(status.get("running"), bool):
        return None, "invalid-running-flag"

    return status, None


# Function to sleep up to one poll interval without overshooting the overall deadline
def _sleep_poll(deadline: float) -> None:
    time.sleep(min(config.ETL_POLL_INTERVAL_SECONDS, max(0.0, deadline - time.monotonic())))


# Function to check POST /runs acceptance payloads, because a mismatched run_id or month means a server bug
def _validate_start_response(response: Any, run_id: str, month: str) -> str | None:
    try:
        accepted: Any = response.json()
    except ValueError:
        accepted = None

    if not isinstance(accepted, dict):
        return "Layanan ETL mengembalikan respons yang tidak sah."

    accepted_map = cast(dict[Any, Any], accepted)
    if accepted_map.get("run_id") != run_id or accepted_map.get("month") != month:
        return "Layanan ETL mengembalikan run_id atau bulan yang berbeda."
    if accepted_map.get("status") not in _VALID_STATUSES:
        return "Layanan ETL mengembalikan status yang tidak sah."

    return None


# Function to send POST /runs and resolve ambiguous outcomes via GET /runs, because idempotency keys on run_id
def _start_attempt(
    client: Any,
    params: dict[str, str],
    headers: dict[str, str],
    deadline: float,
    status_stage: str,
) -> tuple[str, str | None]:
    run_id, month = params["run_id"], params["month"]
    request_timeout = _remaining_request_timeout(deadline)
    if request_timeout is None:
        return "timeout", None

    # This part sends POST /runs and checks GET /runs if the network drops before a response arrives
    try:
        response = client.post("/runs", params=params, headers=headers, timeout=request_timeout)
    except httpx.RequestError:
        status_timeout = _remaining_request_timeout(deadline)
        if status_timeout is None:
            return "timeout", None
        status, problem = _request_status(client, run_id, month, headers, status_timeout, stage=status_stage)
        if status is not None:
            return "polling", None               # POST actually succeeded before the socket dropped
        if problem in ("missing", "unreachable"):
            return "retry", None
        return "fail", f"Tidak dapat memastikan status run {run_id}: {problem}."

    # This part handles normal 200/202 acceptance immediately
    if response.status_code in (200, 202):
        err = _validate_start_response(response, run_id, month)
        return ("fail", err) if err else ("polling", None)

    # This part resolves HTTP 409 conflicts, because 409 can mean either "this run_id exists" or "another worker is busy"
    if response.status_code == 409:
        status_timeout = _remaining_request_timeout(deadline)
        if status_timeout is None:
            return "timeout", None
        status, problem = _request_status(client, run_id, month, headers, status_timeout, stage=status_stage)
        if status is not None:
            return "polling", None
        if problem == "missing":
            return "fail", f"Worker lain sedang berjalan; run {run_id} tidak dimasukkan ke antrean."
        return "fail", f"Layanan ETL menolak run {run_id} (HTTP 409)."

    # This part resolves 5xx server errors via GET /runs, because the worker may still have started
    if response.status_code >= 500:
        status_timeout = _remaining_request_timeout(deadline)
        if status_timeout is None:
            return "timeout", None
        status, problem = _request_status(client, run_id, month, headers, status_timeout, stage=status_stage)
        if status is not None:
            return "polling", None
        if problem in ("missing", "unreachable"):
            return "retry", None
        return "fail", f"Tidak dapat memastikan status run {run_id}: {problem}."

    return "fail", f"Layanan ETL menolak run {run_id} (HTTP {response.status_code})."


# --- EXECUTION & ENTRYPOINT ---

# Function to trigger one monthly ETL run over HTTP and wait until done, because cron/CI needs a final exit code
def execute(
    month: str,
    timeout_seconds: float | None = None,
    client_factory: Callable[..., Any] = httpx.Client,
    run_id: str | None = None,
    *,
    wait_for_publication: bool = True,
) -> int:
    if not config.ETL_CONTROL_TOKEN:
        print("ETL_CONTROL_TOKEN belum dikonfigurasi.")
        return 2

    run_id = parse_run_id(run_id) if run_id else str(uuid4())
    print(f"run_id={run_id}", flush=True)         # print run_id upfront so callers can trace timeouts

    deadline = time.monotonic() + (timeout_seconds or config.ETL_RUN_TIMEOUT_SECONDS)
    headers = {"Authorization": f"Bearer {config.ETL_CONTROL_TOKEN}"}
    params = {"month": month, "run_id": run_id}
    status_stage = "publication" if wait_for_publication else "ingest"

    # This part loops between starting the run and polling its status until a terminal state or timeout
    with client_factory(base_url=config.ETL_BASE_URL, timeout=config.ETL_REQUEST_TIMEOUT_SECONDS) as client:
        needs_start = True
        while time.monotonic() < deadline:
            if needs_start:
                outcome, msg = _start_attempt(client, params, headers, deadline, status_stage)
                if outcome == "timeout":
                    break
                if outcome == "fail":
                    print(msg)
                    return 1
                if outcome == "retry":
                    _sleep_poll(deadline)
                    continue
                needs_start = False

            status_timeout = _remaining_request_timeout(deadline)
            if status_timeout is None:
                break

            status, problem = _request_status(client, run_id, month, headers, status_timeout, stage=status_stage)
            if status is not None:
                state = status.get("status")
                if state == "ingested" and not wait_for_publication:
                    print(f"Ingesti run {run_id} selesai; publikasi berjalan terpisah.")
                    return 0
                if state in ("published", "superseded"):
                    print(f"Run {run_id} selesai dengan status {state}.")
                    return 0
                if state == "failed":
                    print(f"Run {run_id} gagal: {status.get('error') or 'alasan tidak tersedia'}.")
                    return 1
                if state not in ("running", "ingested"):
                    print(f"Status run {run_id} tidak dikenali: {state!r}.")
                    return 1
            elif problem == "missing":
                needs_start = True                # re-submit the same run_id; server idempotency prevents duplicates
            elif problem != "unreachable":
                print(f"Tidak dapat membaca status run {run_id}: {problem}.")
                return 1

            _sleep_poll(deadline)

    print(f"Waktu tunggu habis; worker tidak dibatalkan. Periksa run_id {run_id}.")
    return 1


# Function to parse CLI flags and run execute(), because scheduled tasks invoke trigger_etl as __main__
def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Mulai dan pantau satu ETL bulanan melalui layanan ETL privat.")
    parser.add_argument("--month", required=True, type=parse_month)
    parser.add_argument("--timeout-seconds", type=_positive_seconds)
    parser.add_argument("--run-id", type=parse_run_id)

    args = parser.parse_args(argv)
    return execute(args.month.strftime("%Y-%m"), timeout_seconds=args.timeout_seconds, run_id=args.run_id)


if __name__ == "__main__":
    raise SystemExit(main())
