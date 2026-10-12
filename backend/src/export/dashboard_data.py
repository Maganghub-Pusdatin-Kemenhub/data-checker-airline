import json
from datetime import datetime
from pathlib import Path

import config


def snapshot_meta(result):
    """Meta snapshot. digenerate = mtime berkas data, bukan now(), supaya snapshot
    tidak berubah setiap kali dibangun ulang dengan data yang sama."""
    return {
        "periode": result["kpis"]["periode"],
        "sumber": "berkas ekspor HUBNET",
        "digenerate": datetime.fromtimestamp(
            Path(config.DATA_FILE).stat().st_mtime
        ).isoformat(timespec="seconds"),
    }


def build(result, meta):
    return {
        "meta": meta,
        "kpis": result["kpis"],
        "metrics": result["metrics"],
        "daily": result["daily"],
        "scorecard": result["scorecard"],
        "findings": result["findings_sample"],
        "findings_total_by_airline": result.get("findings_total_by_airline", {}),
        "valid_rows": result.get("valid_sample", []),
        "insights": result["insights"],
        "total_findings": result["kpis"]["total_findings"],
    }


def write_snapshot(data, path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    path.write_text(f"window.DASHBOARD_DATA = {payload};\n", encoding="utf-8")
    return path
