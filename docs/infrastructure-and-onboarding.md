# Infrastructure & Onboarding Guide

Quick-reference guide for operating, debugging, and reading the **Data Checker Airline** codebase.

> **Editable VM &amp; Infra Diagram:** Open [`docs/infrastruktur-handoff.drawio`](infrastruktur-handoff.drawio) in Draw.io (desktop, VS Code extension, or app.diagrams.net) for the editable infrastructure &amp; VM allocation diagram.

---

## 1. Infrastructure & Port Map

The system uses a **Split 2-DB** MySQL 8.4 topology (`airline_source` + `airline_dashboard`) with a single-pass ETL worker and a dashboard read API (with append-only `user_logs` activity logging).

| Component | Entrypoint / Image | Host Port | Container Port | MySQL Role & Permissions | Key Environment Variables |
| --- | --- | --- | --- | --- | --- |
| **`db1`** (`airline_source`) | `mysql:8.4.13` (`db1_source.sql` + `docker/init-mysql.sh`, volume `db1-data`) | `127.0.0.1:3307` *(configurable via `DB1_BIND`)* | `3306` | Owns `source_runs`, `source_records` | `DB1_BIND`, `MYSQL_ROOT_PASSWORD`, `SOURCE_DB_HOST/PORT/DATABASE`, `DB_WRITER_*` |
| **`db2`** (`airline_dashboard`) | `mysql:8.4.13` (`db2_dashboard.sql` + `docker/init-mysql.sh`, volume `db2-data`) | `127.0.0.1:3308` *(configurable via `DB2_BIND`)* | `3306` | Owns `runs`, `flights`, `summaries`, `user_logs` | `DB2_BIND`, `MYSQL_ROOT_PASSWORD`, `DASHBOARD_DB_HOST/PORT/DATABASE`, `DB_READER_*`, `DB_WRITER_*` |
| **`etl-worker`** / **`etl-worker-queue`** | `python backend/src/worker.py --month ...` *(default `run --rm`)* / `--serve` *(optional `etl-queue` profile)* | None *(outbound only)* | — | `airline_writer` (RW on DB1 & DB2) | `SOURCE_DB_HOST/PORT/DATABASE`, `DASHBOARD_DB_HOST/PORT/DATABASE`, `DB_WRITER_*`, `HUBNET_*` |
| **`etl-api`** *(optional `etl-queue` profile)* | `uvicorn api.etl:app --port 8001` | `127.0.0.1:8001` *(configurable via `ETL_API_BIND`)* | `8001` | `airline_writer` (DB2 queue) + `airline_reader` (DB2 read) — **ZERO HUBNET / DB1 host creds** | `DASHBOARD_DB_HOST/PORT/DATABASE`, `DB_READER_*`, `DB_WRITER_*`, `ETL_CONTROL_TOKEN`, `ETL_API_BIND` |
| **`read-api`** | `uvicorn api.app:app --port 8000` | `0.0.0.0:8000` *(configurable via `READ_API_BIND`; `127.0.0.1:8000` local Windows)* | `8000` | `airline_reader` (`SELECT` on DB2 + append-only `INSERT` on `user_logs`; zero DB1/writer creds) | `DASHBOARD_DB_HOST/PORT/DATABASE`, `DB_READER_*`, `FRONTEND_ORIGINS`, `SIMULATION_MODE`, `ETL_BASE_URL`, `ETL_CONTROL_TOKEN`, `READ_API_WORKERS`, `DASHBOARD_DB_POOL_SIZE`, `FORWARDED_ALLOW_IPS` |
| **`frontend`** | `nginx:1.27-alpine` *(Docker; `resolver 127.0.0.11 valid=5s ipv6=off`)* / `python -m http.server 8080` *(local)* | `0.0.0.0:8080` *(configurable via `FRONTEND_BIND`; `127.0.0.1:8080` local Windows)* | `80` *(Docker)* / `8080` *(local)* | None | `READ_API_UPSTREAM`, `FRONTEND_BIND` *(Docker)*; `<meta name="api-base-url">` *(static)* |
| **`fake-hubnet`** *(optional `fake-hubnet` profile)* | `python backend/dev/fake_hubnet.py` | `127.0.0.1:8100` *(internal)* | `8100` | None | `HUBNET_USER`/`HUBNET_PASS` *(mapped to `FAKE_HUBNET_USER`/`FAKE_HUBNET_PASS`)* |

> **Zero shared write credentials on `read-api`:** `read-api` never holds `DB_WRITER_*` or `HUBNET_*` credentials (only `SELECT` on DB2 plus append-only `INSERT` on `user_logs`), and `etl-api` never holds `HUBNET_*` or `SOURCE_DB_HOST` credentials. Only `etl-worker` holds HUBNET and DB1 write credentials.

---

## 2. End-to-End Data Flow

```mermaid
flowchart LR
    cron["Cron / Task Scheduler / CLI"] -->|"worker.py --month YYYY-MM --hubnet"| wrk["etl-worker (Portless)"]
    etlapi["etl-api :8001<br/>POST /runs (Bearer)"] -->|"db.enqueue_run (status='queued')"| db2[("DB2 airline_dashboard<br/>runs · flights · summaries · user_logs")]
    db2 -.->|"claim_next_queued (FOR UPDATE SKIP LOCKED)"| wrk
    sim["read-api :8000<br/>POST /api/runs (SIMULATION_MODE=true)"] -.->|"HTTPS/HTTP + Bearer"| etlapi
    hubnet["HUBNET / fake-hubnet :8100"] -->|"1x HTTP fetch + normalize"| wrk
    wrk -->|"1. Lock DB1 + save_run<br/>3. Prune older month payloads"| db1[("DB1 airline_source<br/>source_runs · source_records")]
    wrk -->|"2. Check in memory &<br/>atomic DB2 publish"| db2
    db1 -.->|"worker.py --rebuild<br/>(DR read-only, no Hubnet)"| wrk
    db2 -.->|"SELECT published / INSERT user_logs"| rapi["read-api :8000<br/>GET /api/* · POST /api/export/*"]
    rapi -.-> ui["frontend :8080"]
```

Step-by-step execution inside `worker.run()` (DB1-first so DB2 outages never block raw ingestion):
1. **Enqueue (`POST /runs` -> DB2) or CLI start:** `api/etl.py` validates Bearer auth and calls `db.enqueue_run()`, inserting `'queued'` in DB2 `runs` and returning HTTP `202` immediately. `worker.py --serve` claims queued rows via `write.claim_next_queued()` (`FOR UPDATE SKIP LOCKED`).
2. **Lock DB1, fetch & archive raw source:** `db.acquire_lock(db1)` -> `source.recover_interrupted(db1)` marks any orphaned DB1 `'running'` rows as `'failed'` (`InterruptedRun`) -> `ingest.fetch_month()` pulls raw JSON dicts once, `ingest.normalize()` + `ingest.check_ready()` builds one validated `DataFrame`, and `source.save_run()` stores `source_runs` + `source_records` in DB1. (If DB1 is down/busy, exits immediately before calling Hubnet or DB2.)
3. **Lock DB2, evaluate & atomically publish:** `db.acquire_lock(db2)` -> `write.recover_interrupted(db2)` -> `write.start_run(...)` (promotes `'queued'` -> `'running'`) -> `checker/rules.py` + `checker/reports.py` compute row flags, duplicates, 4-dimension scores, and pre-aggregated summaries in memory, then `write.publish()` inserts `flights`/`summaries`, deletes prior month payloads, marks older published runs `'superseded'`, and sets the new run `'published'` in one `COMMIT`. (If DB2 is down here, DB1 already safely holds the raw archive for `--rebuild`.)
4. **Prune old DB1 payloads:** Right after DB2 commits, `source.prune_older_payloads()` deletes `source_records` for older same-month runs while preserving `source_runs` audit rows (`payload_deleted_at`, `replaced_by_run_id`).

---

## 3. How to Run

### Docker Compose (`compose.yaml` + `.env`)

One unified [`compose.yaml`](../compose.yaml) covers local PoC/demo and production (`1 VM` or `multi-VM` / external MySQL). All UI vendor assets are bundled locally for offline/intranet use.

```powershell
Copy-Item .env.example .env   # fill passwords, HUBNET creds, and mode flags
```

Select one mode in `.env` (`SIMULATION_MODE` + `COMPOSE_PROFILES`):

| Mode | `.env` Setting | Containers |
| --- | --- | --- |
| **Prod Cron (default)** | `SIMULATION_MODE=false`, `COMPOSE_PROFILES=` | **4** (`db1`, `db2`, `read-api`, `frontend`) |
| **Button ON (manual queue)** | `SIMULATION_MODE=true`, `COMPOSE_PROFILES=etl-queue` | **6** (+ `etl-api`, `etl-worker-queue`) |
| **Local without button** | `SIMULATION_MODE=false`, `COMPOSE_PROFILES=fake-hubnet` | **5** (+ `fake-hubnet`) |
| **Local with button** | `SIMULATION_MODE=true`, `COMPOSE_PROFILES=etl-queue,fake-hubnet` | **7** (+ `etl-api`, `etl-worker-queue`, `fake-hubnet`) |

Start or update containers (no CLI `--profile` flags needed):
```powershell
docker compose up -d --build --wait
```
To turn an active profile off without wiping `db1-data`/`db2-data`: `docker compose --profile '*' down` then `docker compose up -d --wait` *(add `-v` only for a full DB reset)*.

Schedule ETL via Cron / Task Scheduler (one-shot, no 24/7 polling daemon; use `2026-08` for PoC):
```powershell
docker compose run --rm etl-worker python backend/src/worker.py --month YYYY-MM --hubnet
```

Multi-VM or existing external MySQL splits (set `SOURCE_DB_HOST`, `DASHBOARD_DB_HOST`, and `READ_API_UPSTREAM` in `.env`, and run the SQL block in [`README.md` (Opsi A.2)](../README.md#opsi-a-docker) with [`db1_source.sql`](../backend/src/store/sql/split/db1_source.sql) and [`db2_dashboard.sql`](../backend/src/store/sql/split/db2_dashboard.sql) when using an existing MySQL server):
- **App + FE (external DB):** `docker compose up -d --build --wait read-api frontend`
- **FE only (no DB/HUBNET secrets):** `docker compose up -d --build --wait frontend`
- **DB only on separate DB VM (set `DB1_BIND` & `DB2_BIND`):** `docker compose up -d --wait db1 db2`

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
To run live MySQL 8.4 integration tests (`test_split_db_mysql.py`, `test_user_logs.py`), set `$env:MYSQL_INTEGRATION='1'` along with `TEST_MYSQL_HOST`, `TEST_MYSQL_PORT`, `TEST_MYSQL_USER`, and `TEST_MYSQL_PASSWORD` before `pytest`.

---

## 4. How to Read the Code

The core backend in [`backend/src/`](../backend/src/) consists of **11 Python files** arranged in strict top-to-bottom dependency order:

| Order | File | Purpose |
| --- | --- | --- |
| 1 | `backend/src/config.py` | Explicit `.env` loader (`load_env()`), URLs/tokens, and `parse_month`/`parse_run_id`. |
| 2 | `backend/src/ingest.py` | HUBNET HTTP fetch (`fetch_month`), JSON header normalization (`normalize`), and `check_ready`. |
| 3 | `backend/src/checker/rules.py` | Pure pandas/Python row rules (`MISS_*`, `FORMAT_*`, `WARN_*`), ISO2 country checks, duplicate hashing. |
| 4 | `backend/src/checker/reports.py` | Labels, 4-dimension scores, `global`/`airline`/`day`/`day_airline` summaries, findings, and DB2 row serialization. |
| 5 | `backend/src/store/db.py` | MySQL connection factory per role (`source`, `read`, `dashboard_writer`, `etl_control`), `enqueue_run`, `log_user`, `worker_lock`, deadlock/timeout retry, and domain exceptions. |
| 6 | `backend/src/store/source.py` | DB1 (`airline_source`) persistence & DR reads: `recover_interrupted`, `save_run`, `prune_older_payloads`, `list_latest_completed`, `load_records`. |
| 7 | `backend/src/store/write.py` | DB2 (`airline_dashboard`) writes: `recover_interrupted`, `start_run`, `claim_next_queued`, `progress`, `publish`, `fail_run`. |
| 8 | `backend/src/store/read.py` | DB2 read-only snapshot queries (`months`, `overview`, `daily`, `findings`, `flight`, `run_status`). |
| 9 | `backend/src/worker.py` | Portless ETL container (`--serve`), CLI (`--month`), and DB1->DB2 DR (`--rebuild`) tying steps 1–8 together. |
| 10 | `backend/src/api/etl.py` | Internal `:8001` FastAPI (`POST /runs` enqueue to DB2 via `airline_writer`, read-only `GET /runs/{run_id}`). |
| 11 | `backend/src/api/app.py` | Public `:8000` FastAPI (`GET /api/*` routes, async `user_logs` middleware + `/api/export/{csv,xlsx}` beacons, and simulation proxy to `:8001`). |

### Strict 1-Way Import Boundaries (Tested in `backend/tests/test_store_boundary.py`)
- **`store/` is a pure SQL/persistence leaf:** `store/` may only import Python stdlib, `mysql.connector`, `config`, and sibling `store.*` modules — never `ingest`, `checker`, `pandas`, `api`, or `worker`.
- **`checker/` is pure Python/pandas:** Zero SQL, zero HTTP calls, zero filesystem I/O.
- **`api/app.py` and `api/etl.py` never import `worker`, `ingest`, `store.write`, or `store.source`:** Both HTTP APIs stay decoupled from ETL execution and write/HUBNET secrets.
- **No raw SQL outside `store/`:** All queries live in `backend/src/store/{source,write,read,db}.py`.
