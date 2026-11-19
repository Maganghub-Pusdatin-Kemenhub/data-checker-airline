"""Start one ETL run over the private control API and poll its exact run ID."""

import argparse
import math
import time
from uuid import uuid4

import config
import httpx
from worker import parse_month, parse_run_id


def _positive_seconds(value):
    try:
        seconds = float(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("Gunakan angka detik yang lebih besar dari nol.") from exc
    if not math.isfinite(seconds) or seconds <= 0:
        raise argparse.ArgumentTypeError("Gunakan angka detik yang lebih besar dari nol.")
    return seconds


def _request_status(client, run_id, month, headers, timeout_seconds, *, stage="publication"):
    try:
        options = {"headers": headers, "timeout": timeout_seconds}
        if stage == "ingest":
            options["params"] = {"stage": "ingest"}
        response = client.get(f"/runs/{run_id}", **options)
    except httpx.RequestError:
        return None, "unreachable"
    if response.status_code == 404:
        return None, "missing"
    if response.status_code != 200:
        return None, f"http-{response.status_code}"
    try:
        status = response.json()
    except ValueError:
        return None, "invalid-json"
    if not isinstance(status, dict):
        return None, "invalid-json-shape"
    if status.get("run_id") != run_id:
        return None, "run-id-mismatch"
    if status.get("month") != month:
        return None, "month-mismatch"
    if status.get("status") not in {"running", "ingested", "published", "superseded", "failed"}:
        return None, "unknown-status"
    if not isinstance(status.get("running"), bool):
        return None, "invalid-running-flag"
    return status, None


def _remaining_request_timeout(deadline):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        return None
    return min(config.ETL_REQUEST_TIMEOUT_SECONDS, remaining)


def execute(month, timeout_seconds=None, client_factory=httpx.Client, run_id=None, *, wait_for_publication=True):
    if not config.ETL_CONTROL_TOKEN:
        print("ETL_CONTROL_TOKEN belum dikonfigurasi.")
        return 2
    run_id = parse_run_id(run_id) if run_id else str(uuid4())
    print(f"run_id={run_id}", flush=True)
    deadline = time.monotonic() + (timeout_seconds or config.ETL_RUN_TIMEOUT_SECONDS)
    headers = {"Authorization": f"Bearer {config.ETL_CONTROL_TOKEN}"}
    params = {"month": month, "run_id": run_id}
    status_options = {} if wait_for_publication else {"stage": "ingest"}

    client_context = client_factory(
        base_url=config.ETL_BASE_URL,
        timeout=config.ETL_REQUEST_TIMEOUT_SECONDS,
    )

    with client_context as client:
        needs_start = True
        while time.monotonic() < deadline:
            request_timeout = _remaining_request_timeout(deadline)
            if request_timeout is None:
                break
            if needs_start:
                try:
                    response = client.post("/runs", params=params, headers=headers, timeout=request_timeout)
                except httpx.RequestError:
                    # The server may have committed the run before the reply was lost.
                    status_timeout = _remaining_request_timeout(deadline)
                    if status_timeout is None:
                        break
                    status, problem = _request_status(
                        client, run_id, month, headers, status_timeout, **status_options,
                    )
                    if status is not None:
                        needs_start = False
                    elif problem not in ("missing", "unreachable"):
                        print(f"Tidak dapat memastikan status run {run_id}: {problem}.")
                        return 1
                    else:
                        time.sleep(min(config.ETL_POLL_INTERVAL_SECONDS, max(0, deadline - time.monotonic())))
                        continue
                else:
                    if response.status_code in (200, 202):
                        try:
                            accepted = response.json()
                        except ValueError:
                            accepted = None
                        if not isinstance(accepted, dict):
                            print("Layanan ETL mengembalikan respons yang tidak sah.")
                            return 1
                        if accepted.get("run_id") != run_id or accepted.get("month") != month:
                            print("Layanan ETL mengembalikan run_id atau bulan yang berbeda.")
                            return 1
                        if accepted.get("status") not in {"running", "ingested", "published", "superseded", "failed"}:
                            print("Layanan ETL mengembalikan status yang tidak sah.")
                            return 1
                        needs_start = False
                    elif response.status_code == 409:
                        status_timeout = _remaining_request_timeout(deadline)
                        if status_timeout is None:
                            break
                        status, problem = _request_status(
                            client, run_id, month, headers, status_timeout, **status_options,
                        )
                        if status is not None:
                            needs_start = False
                        elif problem == "missing":
                            print(f"Worker lain sedang berjalan; run {run_id} tidak dimasukkan ke antrean.")
                            return 1
                        else:
                            print(f"Layanan ETL menolak run {run_id} (HTTP 409).")
                            return 1
                    elif response.status_code >= 500:
                        status_timeout = _remaining_request_timeout(deadline)
                        if status_timeout is None:
                            break
                        status, problem = _request_status(
                            client, run_id, month, headers, status_timeout, **status_options,
                        )
                        if status is not None:
                            needs_start = False
                        elif problem in ("missing", "unreachable"):
                            needs_start = True
                            time.sleep(min(config.ETL_POLL_INTERVAL_SECONDS, max(0, deadline - time.monotonic())))
                            continue
                        else:
                            print(f"Tidak dapat memastikan status run {run_id}: {problem}.")
                            return 1
                    else:
                        print(f"Layanan ETL menolak run {run_id} (HTTP {response.status_code}).")
                        return 1

            status_timeout = _remaining_request_timeout(deadline)
            if status_timeout is None:
                break
            status, problem = _request_status(
                client, run_id, month, headers, status_timeout, **status_options,
            )
            if status is not None:
                state = status.get("status")
                if state == "ingested":
                    # A source receipt is not successful dashboard publication.
                    needs_start = False
                    if not wait_for_publication:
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
                # Re-submit the same UUID only. ETL service idempotency prevents a
                # second run if the original POST was accepted but not yet visible.
                needs_start = True
            elif problem not in ("unreachable",):
                print(f"Tidak dapat membaca status run {run_id}: {problem}.")
                return 1
            time.sleep(min(config.ETL_POLL_INTERVAL_SECONDS, max(0, deadline - time.monotonic())))

    print(f"Waktu tunggu habis; worker tidak dibatalkan. Periksa run_id {run_id}.")
    return 1


def main(argv=None):
    parser = argparse.ArgumentParser(description="Mulai dan pantau satu ETL bulanan melalui layanan ETL privat.")
    parser.add_argument("--month", required=True, type=parse_month)
    parser.add_argument("--timeout-seconds", type=_positive_seconds)
    parser.add_argument("--run-id", type=parse_run_id)
    args = parser.parse_args(argv)
    return execute(args.month.strftime("%Y-%m"), timeout_seconds=args.timeout_seconds, run_id=args.run_id)


if __name__ == "__main__":
    raise SystemExit(main())
