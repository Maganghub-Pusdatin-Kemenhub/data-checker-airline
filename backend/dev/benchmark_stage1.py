"""Fresh read/storage comparison; never writes to either configured database.

Run separately for the baseline and candidate while competing workloads are
stopped. Ingest performance cannot be inferred from these read measurements.
"""

import argparse
import json
import statistics
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from db import connection, read


def percentile(values, fraction):
    ordered = sorted(values)
    position = (len(ordered) - 1) * fraction
    left = int(position)
    right = min(left + 1, len(ordered) - 1)
    return ordered[left] + (ordered[right] - ordered[left]) * (position - left)


def measure(month, repeats):
    catalog = read.months()
    match = next((item for item in catalog["months"] if item["month"] == month), None)
    if match is None:
        raise ValueError("Requested month has no published result")
    identity = match["run_id"]
    calls = {
        "overview": lambda: read.overview(month, identity),
        "list": lambda: read.findings(month=month, run_id=identity),
        "search": lambda: read.findings(q="CGK", month=month, run_id=identity),
        "technical": lambda: read.findings(view="technical", month=month, run_id=identity),
    }
    page = calls["list"]()
    if page["rows"]:
        number = page["rows"][0]["row_no"]
        calls["detail"] = lambda: read.flight(number, month, identity)
    samples = {name: [] for name in calls}
    for call in calls.values():
        call()  # One identical warmup per endpoint, excluded from samples.
    for _ in range(repeats):
        for name, call in calls.items():
            started = time.perf_counter()
            call()
            samples[name].append((time.perf_counter() - started) * 1000)
    return {name: {"n": len(values), "median_ms": statistics.median(values),
                   "p95_ms": percentile(values, .95), "samples_ms": values}
            for name, values in samples.items()}


def allocated(role):
    conn = connection.connect(role)
    try:
        with conn.cursor() as cursor:
            cursor.execute("""SELECT TABLE_NAME,DATA_LENGTH,INDEX_LENGTH
                FROM information_schema.TABLES WHERE TABLE_SCHEMA=DATABASE()
                AND TABLE_TYPE='BASE TABLE' ORDER BY TABLE_NAME""")
            return [{"table": name, "data_bytes": int(data or 0),
                     "index_bytes": int(index or 0)} for name, data, index in cursor.fetchall()]
    finally:
        conn.close()


def compare(left, right):
    if left["mode"] != "baseline" or right["mode"] != "split":
        raise ValueError("Compare a fresh baseline capture against a fresh split capture")
    if left["month"] != right["month"]:
        raise ValueError("Months must match")
    result = {"warning": "Confirm equivalent input, settings, host conditions and paired repeats",
              "queries": {}, "ingest_gate": "BLOCKED: no equivalent ingest-only baseline isolated",
              "functional_gate": "NOT_EVALUATED", "acceptance": "NOT_ACCEPTED"}
    for name in left["queries"].keys() & right["queries"].keys():
        before, after = left["queries"][name], right["queries"][name]
        result["queries"][name] = {
            "median_delta_pct": (after["median_ms"] / before["median_ms"] - 1) * 100,
            "p95_delta_pct": (after["p95_ms"] / before["p95_ms"] - 1) * 100,
            "gate": "PASS" if after["median_ms"] < before["median_ms"]
                    and after["p95_ms"] < before["p95_ms"] else "FAIL"}
    result["storage_delta_pct"] = (right["allocated_bytes"] / left["allocated_bytes"] - 1) * 100
    result["storage_gate"] = "PASS" if right["allocated_bytes"] <= left["allocated_bytes"] * 1.10 else "FAIL"
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("baseline", "split"))
    parser.add_argument("--month")
    parser.add_argument("--repeats", type=int, default=20)
    parser.add_argument("--compare", nargs=2, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    if args.compare:
        result = compare(*(json.loads(path.read_text(encoding="utf-8")) for path in args.compare))
    else:
        if not args.month or not args.mode or args.repeats < 5:
            parser.error("Capture requires --mode, --month and at least five repeats")
        if (args.mode == "split") != connection.split_enabled():
            parser.error("Mode must match configured database connections")
        roles = ("source_read", "read") if args.mode == "split" else ("legacy",)
        tables = {role: allocated(role) for role in roles}
        result = {"captured_at": datetime.now(timezone.utc).isoformat(), "mode": args.mode,
                  "month": args.month, "tables": tables,
                  "allocated_bytes": sum(t["data_bytes"] + t["index_bytes"]
                                         for group in tables.values() for t in group),
                  "queries": measure(args.month, args.repeats),
                  "ingest_gate": "NOT_MEASURED", "build_time": "NOT_MEASURED",
                  "publication_latency": "NOT_MEASURED", "scaling": "NOT_MEASURED",
                  "cpu_ram": "NOT_MEASURED", "acceptance": "NOT_ACCEPTED"}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(args.output)


if __name__ == "__main__":
    main()
