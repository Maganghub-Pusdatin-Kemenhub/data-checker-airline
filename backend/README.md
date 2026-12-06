# Panduan Backend

Layanan backend berbasis FastAPI + MySQL (`11` file inti di `backend/src/`) untuk mengambil data penerbangan bulanan dari HUBNET dalam satu pass (`worker.py`), menyimpan arsip mentah ke **DB1**, mengevaluasi mutu data di memori terhadap empat dimensi aturan (`checker/`), lalu menerbitkan ringkasan dan temuan atomik ke **DB2** agar disajikan read-only ke dashboard.

## Ringkas: Masuk Lewat Mana?

- **Urusan API dashboard (read-only DB2)?** — `api/app.py` (`:8000`)
- **Picu ETL lewat HTTP internal (`POST /runs`)?** — `api/etl.py` (`:8001`, Bearer token)
- **Jalankan ETL single-pass via Cron / CLI?** — `worker.py` (`--month YYYY-MM --hubnet` atau `--file PATH`)
- **Fetch HUBNET & normalisasi data mentah?** — `ingest.py` (`fetch_month`, `normalize`, `check_ready`)
- **Aturan, skor, temuan?** — `checker/` (`rules.py` → `reports.py`)
- **Semua yang sentuh MySQL?** — `store/` (`db.py`, `source.py`, `write.py`, `read.py`; lihat [Kamus Skema Database](../docs/database-schema.md))

---

## Cara Kerja Backend (2 Alur Utama)

Alih-alih pipeline multi-hop atau polling daemon, sistem cukup memiliki **dua jalur utama** dengan batas impor satu arah:

1. **Data Masuk (Queue Control + Portless Worker):**
   `api/etl.py` (`POST /runs`) hanya memvalidasi Bearer token dan menulis baris `'queued'` ke tabel `runs` di **DB2** (`db.enqueue_run` via `airline_etl_control`, tanpa kredensial HUBNET atau DB1). Container **`etl-worker`** (`worker.py --serve`, tanpa port inbound — atau sekali jalan lewat CLI `--month`) mengklaim antrean DB2 (`FOR UPDATE SKIP LOCKED`), **mengunci DB1 lebih dulu** (`source.recover_interrupted`), menarik & menormalkan JSON HUBNET **sekali di memori** (`ingest.py`), mengarsipkannya ke DB1 (`source.save_run`), lalu mengunci DB2 (`write.start_run`), menjalankan `checker/rules.py` dan `checker/reports.py` di memori, menerbitkan hasil atomik ke **DB2** (`write.publish`), dan memangkas payload bulan lama di **DB1** (`source.prune_older_payloads`). Untuk pemulihan bencana DB2, `worker.py --rebuild` membaca arsip **DB1** lalu membangun ulang **DB2** tanpa memanggil HUBNET.

```mermaid
%%{init: {"flowchart": {"nodeSpacing": 20, "rankSpacing": 32, "curve": "stepAfter"}, "themeVariables": {"fontSize": "14px"}}}%%
flowchart LR
    trg["Cron / worker.py<br/>atau POST :8001/runs"] --> ing["ingest.py<br/>fetch & normalize"]
    ing --> src["store/source.py<br/>save_run & prune"] --> db1[("DB1<br/>airline_source")]
    ing --> chk["checker/<br/>rules.py -> reports.py"]
    db1 -.->|"--rebuild (jika perlu)"| chk
    db1 -.->|"rebuild DB2 dari DB1 (jika perlu)"| db2
    chk --> pub["store/write.py<br/>publish atomik"] --> db2[("DB2<br/>airline_dashboard")]

    classDef db fill:#0f294a,stroke:#0b0f19,stroke-width:2px,color:#f8fafc
    classDef svc fill:#f8fafc,stroke:#111827,stroke-width:1.5px,color:#0b0f19
    classDef core fill:#e0f2fe,stroke:#0369a1,stroke-width:1.5px,color:#0c4a6e
    class db1,db2 db
    class trg,src svc
    class ing,chk,pub core
```

2. **Data Keluar (Read API — Strictly Read-Only):**
   Browser memanggil `api/app.py` (`:8000`), yang membaca snapshot hasil terbit dari `store/read.py` memakai akun `airline_dashboard_reader` (`SELECT` saja di **DB2**). Saat `SIMULATION_MODE=true`, `POST /api/runs` di `app.py` hanya meneruskan request ke `ETL_BASE_URL/runs` (`api/etl.py :8001`) dengan Bearer token.

```mermaid
%%{init: {"flowchart": {"nodeSpacing": 20, "rankSpacing": 36, "curve": "stepAfter"}, "themeVariables": {"fontSize": "14px"}}}%%
flowchart LR
    db2[("DB2<br/>dashboard")] --> srd["store/read.py"] --> api["api/app.py :8000"] --> ui["Browser"]

    classDef db fill:#0f294a,stroke:#0b0f19,stroke-width:2px,color:#f8fafc
    classDef svc fill:#f8fafc,stroke:#111827,stroke-width:1.5px,color:#0b0f19
    classDef core fill:#e0f2fe,stroke:#0369a1,stroke-width:1.5px,color:#0c4a6e
    class db2 db
    class api,ui svc
    class srd core
```

---

## Mau Ubah Apa? Buka File Ini

| Kalau mau mengubah... | Buka file ini di `backend/src/` |
| --- | --- |
| Aturan wajib (`MISS_*`), format (`FORMAT_*`, ISO2 kebangsaan), warning (`WARN_*`), & duplikat | `checker/rules.py` |
| Skor 4 dimensi, agregasi harian/maskapai, label, daftar temuan, & detail baris UI | `checker/reports.py` |
| Request HTTP HUBNET atau normalisasi kolom JSON (`PASSANGER`, `details`, dll.) | `ingest.py` |
| Endpoint dashboard HTTP (`/api/*`) & proxy simulasi | `api/app.py` |
| Endpoint pemicu ETL internal (`POST /runs`, `GET /runs/{run_id}`) & Bearer auth | `api/etl.py` |
| Urutan langkah single-pass ETL, CLI args, atau pruning DB1 | `worker.py` |
| Koneksi MySQL, retry error sementara, lock, & custom exceptions | `store/db.py` |
| Operasi tabel DB1 (`source_runs`, `source_records`) & pruning | `store/source.py` |
| Lock penulis tunggal & publish atomik DB2 (`runs`, `flights`, `summaries`) | `store/write.py` |
| Query baca dashboard DB2 & status run (`HTTP 410` jika terhapus) | `store/read.py` |
| Konfigurasi `.env`, parsing bulan/UUID, & konstanta token/URL | `config.py` |

---

## Peta 11 Modul (`backend/src/`)

| File | Fungsi / simbol utama | Peran |
| --- | --- | --- |
| `config.py` | `load_env`, `parse_month`, `parse_run_id` | Membaca env `backend/.env` secara eksplisit (tanpa side effect saat import) dan validasi bulan/UUID |
| `ingest.py` | `normalize`, `check_ready`, `fetch_month` | Menarik JSON bulanan HUBNET via `httpx` dan menormalkan variasi header JSON sekali di memori |
| `checker/rules.py` | `evaluate`, `build_checked_rows` | Menjalankan aturan `MISS_*`/`FORMAT_*`/`WARN_*`, validasi ISO kebangsaan, serta hash duplikat |
| `checker/reports.py` | `build_report`, `build_payloads`, `clean` | Menyusun label, skor 4 dimensi, ringkasan harian/maskapai, temuan, dan JSON payload `flights`/`summaries` |
| `store/db.py` | `connect`, `acquire_lock`, `release_lock`, `MissingReport`, `ReplacedReport`, `WorkerBusy`, `RunIdConflict` | Membuka koneksi DB1/DB2 sesuai peran, MySQL `GET_LOCK`, retry deadlock/timeout, dan daftar error domain |
| `store/source.py` | `recover_interrupted`, `save_run`, `prune_older_payloads` | Menandai run yatim DB1, menyimpan `source_runs` + `source_records`, dan memangkas payload bulan lama |
| `store/write.py` | `recover_interrupted`, `start_run`, `update_progress`, `publish`, `fail_run`, `validate_month` | Lock penulis tunggal & transaksi publish atomik ke DB2 (`published` vs `superseded`) |
| `store/read.py` | `months`, `overview`, `daily`, `findings`, `flight`, `run_status` | Pembaca snapshot dashboard DB2 (mengembalikan HTTP `410` jika payload telah diganti) |
| `worker.py` | `run`, `rebuild`, `run_queued_once`, `main` | Worker ETL portless (`--serve`), CLI single-pass (`--month`) untuk Cron/Task Scheduler, dan DR `--rebuild` DB1→DB2 |
| `api/etl.py` | `start_run`, `get_run` | Layanan HTTP internal Bearer-protected (`:8001`) untuk antre run `'queued'` ke DB2 via `airline_etl_control` (tanpa kredensial HUBNET/DB1) dan cek status read-only |
| `api/app.py` | `months`, `overview`, `flight`, `daily`, `findings`, `create_run`, `run_status` | API dashboard read-only (`:8000`) tanpa import `worker`, `ingest`, `store.write`, atau `store.source` |
| `store/sql/split/` | `db1_source.sql`, `db2_dashboard.sql` | Skema DDL 5 tabel di DB1 (2 tabel) dan DB2 (3 tabel) |

---

## Aturan Penting Saat Mengedit

1. **Batas impor satu arah (`backend/tests/test_store_boundary.py`):**
   - `store/` **hanya** mengimpor stdlib, `mysql.connector`, `config`, dan sesama `store.*` — dilarang mengimpor `ingest`, `checker`, `pandas`, `api`, atau `worker`.
   - `checker/` **harus murni Python & pandas** — tidak ada HTTP request, akses DB, atau baca file.
   - `api/app.py` **strictly read-only** — hanya mengakses `store.db` dan `store.read` (dilarang mengimpor `worker`, `ingest`, `store.write`, atau `store.source`).
2. **Satu fetch, satu kali normalisasi (`ingest.py`):** Data dari HUBNET/file dinormalisasi sekali di memori lalu dipakai bersama untuk arsip DB1, evaluasi `checker/`, dan publish DB2.
3. **Publish atomik & satu penulis per DB:** Penulis wajib memegang `worker_lock` MySQL; penyisipan `flights`/`summaries`, promosi `published`, dan penandaan `superseded` terjadi dalam satu transaksi DB2.

---

## Skrip Dev & Simulasi (`backend/dev/`)

| Skrip | Fungsi |
| --- | --- |
| `fake_hubnet.py` | Server HTTP HUBNET tiruan lokal (`:8100`) untuk `compose.yaml` dan `start-local.ps1`. |
| `simulation.py` | Penggerak jadwal otomatis lokal yang memanggil `worker.py` dari `simulation.ps1`. |
| `shift_export_months.py` | Menyalin satu file JSON bulanan menjadi beberapa bulan (`hubnet_YYYY-MM.json`) untuk uji multi-bulan. |

---

## Verifikasi

Jalankan dari akar proyek:

```powershell
python -m pytest -q backend/tests
python -m ruff check --select E,F --ignore E501 backend/tests
pyright
```
