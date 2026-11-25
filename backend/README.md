# Backend Architecture

MySQL-backed data quality checker and dashboard API for HUBNET monthly airline flight exports.

## Where to Look

- **Browser hits an API?** -> `api/app.py` (response shaping in `api/reports.py`)
- **Triggering or running ETL?** -> `trigger_etl.py` -> `api/etl_app.py` -> `worker.py` (and `builder.py` in split 2-DB mode)
- **Fetching or cleaning raw JSON?** -> `ingest/` (`hubnet_client.py`, `file_loader.py`)
- **Rules, scores, findings, or insights?** -> `checker/` (`rows.py` -> `reports.py`)
- **Anything touching MySQL?** -> `store/` (and only `store/`, enforced by `backend/tests/test_store_boundary.py`)

## Layout (`backend/src/`)

| Path | Role |
| --- | --- |
| `ingest/` | Boundary normalization (`file_loader.py`, mapping `PASSANGER` / `PASSANGER_SEAT` / `details` once) and HUBNET HTTP client (`hubnet_client.py`). |
| `checker/` | Pure rules (`spec_rules.py`, `nationalities.py`), classification (`labels.py`), row orchestration (`rows.py`), and aggregations (`scorecard.py`, `findings.py`, `insights.py`, `reports.py`). |
| `store/` | MySQL connections (`connection.py`), snapshot reads (`read.py`), atomic publishes (`write.py`), split DB1 source store (`source.py`), DB2 recovery (`recovery.py`), typed orchestration sessions (`build.py`, `control.py`, `run.py`), shared error/outcome types (`errors.py`), and SQL schemas (`sql/split/`, `sql/legacy/`). |
| `api/` | Public read/proxy API (`app.py`, `reports.py`) and private ETL control API (`etl_app.py`). |
| Entrypoints & core | `worker.py`, `builder.py`, `trigger_etl.py`, `config.py`, `fingerprints.py`, `etl_trace.py`. |

## Execution Modes

```text
Legacy single-DB:
  JSON / HUBNET -> worker.py -> ingest -> checker -> store.write.publish -> MySQL -> api.app

Split 2-DB (when SOURCE_DB_DATABASE or DASHBOARD_DB_DATABASE is set):
  JSON / HUBNET -> worker.py -> DB1 (source_runs/source_records)
                                    |
                                builder.py -> checker -> DB2 (runs/flights/summaries) -> api.app
```

## Dev Scripts (`backend/dev/`)

| Script | Purpose |
| --- | --- |
| `fake_hubnet.py` | Local mock HUBNET HTTP server used by `compose.yaml` and `start-local.ps1`. |
| `simulation.py` | Scheduler driver invoked by `simulation.ps1` to run test schedules against local data. |
| `shift_export_months.py` | Copies one monthly JSON export into earlier or chosen `YYYY-MM` JSON files (`simulation_YYYY-MM.json`). |
| `verify_mysql_backup.py` | Runs Windows `mysqldump.exe` + `mysql.exe` restore into a temporary database and verifies row-by-row parity. |

## Publish & Lock Rules

- One writer per schema holds MySQL named lock `worker_lock`.
- Before starting a new run, `recover_interrupted` marks any stale `running` row `failed`.
- Reusing a `run_id` is rejected (`RunAlreadyExists` on same month, `RunIdConflict` on another month).
- `store.write.publish` deletes prior month payloads, inserts new rows, marks the prior published run `superseded`, and promotes the new run to `published` in a single transaction (`uq_one_public_run` enforces at most one `published` run per month).

## Verification

Run from repo root:

```powershell
python -m ruff check --no-cache --select E9,F63,F7,F82 backend
python -m ruff check --no-cache --select E,F --ignore E501 backend/tests
python -m pytest -q backend/tests
```
