import json
from pathlib import Path


def build(result, meta):
    return {
        "meta": meta,
        "kpis": result["kpis"],
        "metrics": result["metrics"],
        "daily": result["daily"],
        "scorecard": result["scorecard"],
        "findings": result["findings"],
        "insights": result["insights"],
        "total_findings": result["kpis"]["total_findings"],
    }


def write_snapshot(data, path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    path.write_text(f"window.DASHBOARD_DATA = {payload};\n", encoding="utf-8")
    return path
