import json
from pathlib import Path

import config


def snapshot_meta(result):
    """Meta snapshot.

    digenerate = stempel isi data (waktu pengiriman terakhir yang benar-benar
    ada di rekaman), bukan mtime berkas: nilai yang sama pada copy file mana
    pun, sehingga snapshot deterministik dan tetap jujur soal versi data.
    schema = versi bentuk hasil; penjaga kesegaran startup memakainya supaya
    hasil bentuk lama tidak pernah disajikan sebagai hasil baru.
    """
    return {
        "periode": result["kpis"]["periode"],
        "sumber": "berkas ekspor HUBNET",
        "digenerate": result.get("sumber_stempel", ""),
        "schema": result.get("schema", config.SCHEMA_VERSI),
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
    """Tulis snapshot hanya bila isinya berubah; byte-identik dilewati.

    Ditulis dengan LF eksplisit supaya berkas byte-identik lintas mesin;
    aturan .gitattributes menjaga barisnya tetap LF di git.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = "window.DASHBOARD_DATA = " + json.dumps(
        data, ensure_ascii=False, separators=(",", ":")) + ";\n"
    if path.exists():
        try:
            if path.read_text(encoding="utf-8") == payload:
                return path
        except OSError:
            pass
    path.write_text(payload, encoding="utf-8", newline="\n")
    return path
