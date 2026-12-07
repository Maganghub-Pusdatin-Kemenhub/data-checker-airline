# Infrastructure & Onboarding Guide

Quick-reference guide for operating, debugging, and reading the **Data Checker Airline** codebase.

> **Editable VM &amp; Infra Diagram:** Open [`docs/infrastruktur-handoff.drawio`](infrastruktur-handoff.drawio) in Draw.io (desktop, VS Code extension, or app.diagrams.net) for the editable infrastructure &amp; VM allocation diagram.

---

## 1. Infrastructure & Port Map

The system uses a **Split 2-DB** MySQL 8.4 topology (`airline_source` + `airline_dashboard`) with a single-pass ETL worker and a strictly read-only dashboard API.

| Component | Entrypoint / Image | Host Port | Container Port | MySQL Role & Permissions | Key Environment Variables |
| --- | --- | --- | --- | --- | --- |
| **`db1`** (`airline_source`) | `mysql:8.4.13` (`db1_source.sql`) | `127.0.0.1:3307` *(demo)* | `3306` | Owns `source_runs`, `source_records` | `MYSQL_DATABASE`, `MYSQL_ROOT_PASSWORD` |
| **`db2`** (`airline_dashboard`) | `mysql:8.4.13` (`db2_dashboard.sql`) | `127.0.0.1:3308` *(demo)* | `3306` | Owns `runs`, `flights`, `summaries` | `MYSQL_DATABASE`, `MYSQL_ROOT_PASSWORD` |
| **`etl-worker`** (`worker.py --serve`) | `python backend/src/worker.py --serve` *(or `--month` / `--rebuild`)* | None *(outbound only)* | — | DB1 `airline_ingest` (RW) + DB2 `airline_builder` (RW) | `SOURCE_DB_*`, `DASHBOARD_DB_HOST/PORT/DATABASE`, `DASHBOARD_DB_WRITER_*`, `HUBNET_*` |
| **`etl-api`** | `uvicorn api.etl:app --port 8001` | `127.0.0.1:8001` *(internal)* | `8001` | DB2 `airline_etl_control` (`SELECT, INSERT ON runs` only) + DB2 read (`SELECT`) — **ZERO HUBNET / DB1 creds** | `DASHBOARD_DB_HOST/PORT/DATABASE`, `DASHBOARD_DB_USER/PASSWORD`, `DASHBOARD_DB_CONTROL_USER/PASSWORD`, `ETL_CONTROL_TOKEN` |
| **`read-api`** | `uvicorn api.app:app --port 8000` | `127.0.0.1:8000` | `8000` | DB2 `airline_dashboard_reader` (**SELECT only**, zero DB1/write creds) | `DASHBOARD_DB_HOST/PORT/DATABASE`, `DASHBOARD_DB_USER/PASSWORD`, `FRONTEND_ORIGINS`, `SIMULATION_MODE`, `ETL_BASE_URL`, `ETL_CONTROL_TOKEN` |
| **`frontend`** | `nginx:1.27-alpine` *(Docker)* / `python -m http.server 8080` *(local)* | `0.0.0.0:8080` *(prod)* / `127.0.0.1:8080` *(demo)* | `80` *(Docker)* / `8080` *(local)* | None | `READ_API_UPSTREAM`, `FRONTEND_BIND` *(Docker)*; `<meta name="api-base-url">` *(static)* |
| **`fake-hubnet`** *(demo only)* | `python backend/dev/fake_hubnet.py` | `127.0.0.1:8100` | `8100` | None | `FAKE_HUBNET_USER`, `FAKE_HUBNET_PASS` |

> **Zero shared credentials:** `read-api` never holds `SOURCE_DB_*` or `DASHBOARD_DB_WRITER_*` credentials, and `etl-api` never holds `SOURCE_DB_*`, `HUBNET_*`, or `DASHBOARD_DB_WRITER_*` credentials (it only queues runs into DB2). Only the portless `etl-worker` container holds HUBNET and write credentials.

---

## 2. End-to-End Data Flow

```mermaid
flowchart LR
    cron["Cron / Task Scheduler / CLI"] -->|"worker.py --month YYYY-MM --hubnet"| wrk["etl-worker (Portless)"]
    etlapi["etl-api :8001<br/>POST /runs (Bearer)"] -->|"db.enqueue_run (status='queued')"| db2[("DB2 airline_dashboard<br/>runs · flights · summaries")]
    db2 -.->|"claim_next_queued (FOR UPDATE SKIP LOCKED)"| wrk
    sim["read-api :8000<br/>POST /api/runs (SIMULATION_MODE=true)"] -.->|"HTTPS/HTTP + Bearer"| etlapi
    hubnet["HUBNET / fake-hubnet :8100"] -->|"1x HTTP fetch + normalize"| wrk
    wrk -->|"1. Lock DB1 + save_run<br/>3. Prune older month payloads"| db1[("DB1 airline_source<br/>source_runs · source_records")]
    wrk -->|"2. Check in memory &<br/>atomic DB2 publish"| db2
    db1 -.->|"worker.py --rebuild<br/>(DR read-only, no Hubnet)"| wrk
    db2 -.->|"SELECT published (REPEATABLE READ)"| rapi["read-api :8000<br/>GET /api/*"]
    rapi -.-> ui["frontend :8080"]
```

Step-by-step execution inside `worker.run()` (DB1-first so DB2 outages never block raw ingestion):
1. **Enqueue (`POST /runs` -> DB2) or CLI start:** `api/etl.py` validates Bearer auth and calls `db.enqueue_run()`, inserting `'queued'` in DB2 `runs` and returning HTTP `202` immediately. `worker.py --serve` claims queued rows via `write.claim_next_queued()` (`FOR UPDATE SKIP LOCKED`).
2. **Lock DB1, fetch & archive raw source:** `db.acquire_lock(db1)` -> `source.recover_interrupted(db1)` marks any orphaned DB1 `'running'` rows as `'failed'` (`InterruptedRun`) -> `ingest.fetch_month()` pulls raw JSON dicts once, `ingest.normalize()` + `ingest.check_ready()` builds one validated `DataFrame`, and `source.save_run()` stores `source_runs` + `source_records` in DB1. (If DB1 is down/busy, exits immediately before calling Hubnet or DB2.)
3. **Lock DB2, evaluate & atomically publish:** `db.acquire_lock(db2)` -> `write.recover_interrupted(db2)` -> `write.start_run(...)` (promotes `'queued'` -> `'running'`) -> `checker/rules.py` + `checker/reports.py` compute row flags, duplicates, 4-dimension scores, and pre-aggregated summaries in memory, then `write.publish()` inserts `flights`/`summaries`, deletes prior month payloads, marks older published runs `'superseded'`, and sets the new run `'published'` in one `COMMIT`. (If DB2 is down here, DB1 already safely holds the raw archive for `--rebuild`.)
4. **Prune old DB1 payloads:** Right after DB2 commits, `source.prune_older_payloads()` deletes `source_records` for older same-month runs while preserving `source_runs` audit rows (`payload_deleted_at`, `replaced_by_run_id`).

---

## 3. How to Run

### Docker Compose — Local Demo (`compose.yaml`)
```powershell
docker compose up --build -d --wait
docker compose exec etl-worker python backend/src/worker.py --month 2026-08 --hubnet
```
Open `http://localhost:8080/`. To reset demo databases cleanly: `docker compose down -v`.

### Docker Compose — Production (`compose.prod.yaml`)
Default `up -d` starts only `read-api` and `frontend` (all UI vendor assets are bundled locally for offline/intranet use; each VM only needs the env vars for its own services). Create `airline_source` / `airline_dashboard` and minimal-privilege roles using the SQL block in [`README.md` (Opsi A.2)](../README.md#opsi-a-docker) together with [`db1_source.sql`](../backend/src/store/sql/split/db1_source.sql) and [`db2_dashboard.sql`](../backend/src/store/sql/split/db2_dashboard.sql).
```powershell
Copy-Item .env.prod.example .env.prod   # fill service env vars needed on this VM
docker compose -f compose.prod.yaml --env-file .env.prod up -d --build --wait
```
Schedule ETL via Cron / Task Scheduler (one-shot, no 24/7 polling daemon):
```powershell
docker compose -f compose.prod.yaml --env-file .env.prod run --rm etl-worker python backend/src/worker.py --month YYYY-MM --hubnet
```
*(Optional: add `--profile etl-queue` on `up -d` to enable `etl-api :8001` and `etl-worker-queue`, then trigger `POST http://127.0.0.1:8001/runs?month=YYYY-MM&run_id=<uuid>` with `Authorization: Bearer $ETL_CONTROL_TOKEN`.)*

### Windows Local (MySQL + `.venv`)
- **Automated:** `.\start-windows.ps1` (initializes local MySQL `DB1 :3307` and `DB2 :3308`, starts `fake-hubnet`, `etl-api`, `etl-worker`, `read-api`, and `frontend`, and seeds `2026-08`).
- **App services only (DB1/DB2 already running):** `.\start-local.ps1`
- **Task Scheduler 5-minute rotation:** `.\simulation.ps1 -Target Local -Action Install` then `-Action Start` (or `-Target Docker`).

### Manual / Cron `worker.py`
```powershell
# From HUBNET (or fake-hubnet in local .env)
python backend/src/worker.py --month 2026-08 --hubnet

# From a local JSON export
python backend/src/worker.py --month 2026-08 --file backend/tests/fixtures/sample_records.json
```
Exit codes: `0` on `published`/`superseded`, `2` on busy `worker_lock`, `1` on failure.

### Disaster Recovery (`DB1 -> worker.py --rebuild -> DB2`)
Rebuilds DB2 directly from intact `completed` DB1 archives without calling Hubnet or modifying/pruning DB1. Acquires the same lock order (`dashboard_writer` then `source`), reuses DB1's `run_id` when DB2 is empty, and skips already-published runs unless `--force` is passed (which mints a new UUID).
```powershell
# Restore all active months after DB2 data loss
python backend/src/worker.py --rebuild --all-months

# Restore one specific month (add --force to re-publish over an existing DB2 run)
python backend/src/worker.py --rebuild --month 2026-08 [--force]
```

### Verification Suite
```powershell
python -m pytest -q backend/tests
python -m ruff check --select E,F --ignore E501 backend/tests
pyright
```
To run live MySQL 8.4 integration tests (`test_split_db_mysql.py`), set `$env:MYSQL_INTEGRATION='1'` along with `TEST_MYSQL_HOST`, `TEST_MYSQL_PORT`, `TEST_MYSQL_USER`, and `TEST_MYSQL_PASSWORD` before `pytest`.

---

## 4. How to Read the Code

The core backend in [`backend/src/`](../backend/src/) consists of **11 Python files** arranged in strict top-to-bottom dependency order:

| Order | File | Purpose |
| --- | --- | --- |
| 1 | `backend/src/config.py` | Explicit `.env` loader (`load_env()`), URLs/tokens, and `parse_month`/`parse_run_id`. |
| 2 | `backend/src/ingest.py` | HUBNET HTTP fetch (`fetch_month`), JSON header normalization (`normalize`), and `check_ready`. |
| 3 | `backend/src/checker/rules.py` | Pure pandas/Python row rules (`MISS_*`, `FORMAT_*`, `WARN_*`), ISO2 country checks, duplicate hashing. |
| 4 | `backend/src/checker/reports.py` | Labels, 4-dimension scores, `global`/`airline`/`day`/`day_airline` summaries, findings, and DB2 row serialization. |
| 5 | `backend/src/store/db.py` | MySQL connection factory per role (`source`, `read`, `dashboard_writer`, `etl_control`), `enqueue_run`, `worker_lock`, deadlock/timeout retry, and domain exceptions. |
| 6 | `backend/src/store/source.py` | DB1 (`airline_source`) persistence & DR reads: `recover_interrupted`, `save_run`, `prune_older_payloads`, `list_latest_completed`, `load_records`. |
| 7 | `backend/src/store/write.py` | DB2 (`airline_dashboard`) writes: `recover_interrupted`, `start_run`, `claim_next_queued`, `progress`, `publish`, `fail_run`. |
| 8 | `backend/src/store/read.py` | DB2 read-only snapshot queries (`months`, `overview`, `daily`, `findings`, `flight`, `run_status`). |
| 9 | `backend/src/worker.py` | Portless ETL container (`--serve`), CLI (`--month`), and DB1->DB2 DR (`--rebuild`) tying steps 1–8 together. |
| 10 | `backend/src/api/etl.py` | Internal `:8001` FastAPI (`POST /runs` enqueue to DB2 via `airline_etl_control`, read-only `GET /runs/{run_id}`). |
| 11 | `backend/src/api/app.py` | Public `:8000` FastAPI (`GET /api/*` read-only routes + simulation proxy to `:8001`). |

### Strict 1-Way Import Boundaries (Tested in `backend/tests/test_store_boundary.py`)
- **`store/` is a pure SQL/persistence leaf:** `store/` may only import Python stdlib, `mysql.connector`, `config`, and sibling `store.*` modules — never `ingest`, `checker`, `pandas`, `api`, or `worker`.
- **`checker/` is pure Python/pandas:** Zero SQL, zero HTTP calls, zero filesystem I/O.
- **`api/app.py` and `api/etl.py` never import `worker`, `ingest`, `store.write`, or `store.source`:** Both HTTP APIs stay decoupled from ETL execution and write/HUBNET secrets.
- **No raw SQL outside `store/`:** All queries live in `backend/src/store/{source,write,read,db}.py`.
