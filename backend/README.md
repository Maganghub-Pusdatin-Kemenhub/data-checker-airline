# Panduan Backend

Layanan backend berbasis FastAPI + MySQL (`11` file inti di `backend/src/`) untuk mengambil data penerbangan bulanan dari HUBNET dalam satu pass (`worker.py`), menyimpan arsip mentah ke **DB1**, mengevaluasi mutu data di memori terhadap empat dimensi aturan (`checker/`), lalu menerbitkan ringkasan dan temuan atomik ke **DB2** agar disajikan ke dashboard (sambil mencatat log aktivitas append-only ke `user_logs`).

## Ringkas: Masuk Lewat Mana?

- **Urusan API dashboard (baca DB2 + log aktivitas `user_logs`)?** — `api/app.py` (`:8000`)
- **Picu ETL lewat HTTP internal (`POST /runs`)?** — `api/etl.py` (`:8001`, Bearer token)
- **Jalankan ETL single-pass via Cron / CLI?** — `worker.py` (`--month YYYY-MM --hubnet` atau `--file PATH`)
- **Fetch HUBNET & normalisasi data mentah?** — `ingest.py` (`fetch_month`, `normalize`, `check_ready`)
- **Aturan, skor, temuan?** — `checker/` (`rules.py` → `reports.py`)
- **Semua yang sentuh MySQL?** — `store/` (`db.py`, `source.py`, `write.py`, `read.py`; lihat [Kamus Skema Database](../docs/database-schema.md))

---

## Cara Kerja Backend (2 Alur Utama)

Alih-alih pipeline multi-hop atau polling daemon, sistem cukup memiliki **dua jalur utama** dengan batas impor satu arah:

1. **Data Masuk (Single-Pass CLI atau Queue Control):**
   Default-nya worker berjalan sekali jalan lewat Cron/Scheduler (`docker compose run --rm etl-worker --month YYYY-MM --hubnet`). Jika profil `etl-queue` diaktifkan di `.env`, `api/etl.py` (`POST /runs`) memvalidasi Bearer token lalu menulis baris `'queued'` ke tabel `runs` di **DB2** (`db.enqueue_run` via `airline_writer`, tanpa kredensial HUBNET atau DB1) agar diambil `etl-worker-queue` (`worker.py --serve`, tanpa port inbound, `FOR UPDATE SKIP LOCKED`). Kedua mode menjalankan alur yang sama: **mengunci DB1 lebih dulu** (`source.recover_interrupted`), menarik & menormalkan JSON HUBNET **sekali di memori** (`ingest.py`), mengarsipkannya ke DB1 (`source.save_run`), lalu mengunci DB2 (`write.start_run`), menjalankan `checker/rules.py` dan `checker/reports.py` di memori, menerbitkan hasil atomik ke **DB2** (`write.publish`), dan memangkas payload bulan lama di **DB1** (`source.prune_older_payloads`). Untuk pemulihan bencana DB2, `worker.py --rebuild` membaca arsip **DB1** lalu membangun ulang **DB2** tanpa memanggil HUBNET.

```mermaid
flowchart LR
    trg["Jadwal / Pemicu ETL"] --> ing["Ambil & Rapikan Data<br/>ingest.py"]
    ing --> db1[("DB1: Source Data<br/>airline_source")]
    ing --> chk["Cek Aturan & Skor<br/>checker/"]
    db1 -.->|"baca source data saat rebuild"| chk
    chk --> db2[("DB2: Hasil Dashboard<br/>airline_dashboard")]
```

2. **Data Keluar (Read API — Read-Only Data + Append-Only Log):**
   Browser memanggil `api/app.py` (`:8000`), yang membaca snapshot hasil terbit dari `store/read.py` memakai akun `airline_reader` (`SELECT` di **DB2** + `INSERT` append-only ke `user_logs`), serta menerima beacon ekspor `POST /api/export/{csv,xlsx}`. Saat `SIMULATION_MODE=true`, `POST /api/runs` di `app.py` hanya meneruskan request ke `ETL_BASE_URL/runs` (`api/etl.py :8001`) dengan Bearer token.

```mermaid
flowchart LR
    db2[("DB2: Hasil Dashboard<br/>airline_dashboard")] -.->|"SELECT / INSERT user_logs"| api["Read API :8000<br/>api/app.py"] --> ui["Browser"]
```

---

## Mau Ubah Apa? Buka File Ini

| Kalau mau mengubah... | Buka file ini di `backend/src/` |
| --- | --- |
| Aturan wajib (`MISS_*`), format (`FORMAT_*`, ISO2 kebangsaan), warning (`WARN_*`), & duplikat | `checker/rules.py` |
| Skor 4 dimensi, agregasi harian/maskapai, label, daftar temuan, & detail baris UI | `checker/reports.py` |
| Request HTTP HUBNET atau normalisasi kolom JSON (`PASSANGER`, `details`, dll.) | `ingest.py` |
| Endpoint dashboard HTTP (`/api/*`), middleware log aktivitas (`user_logs`), & beacon ekspor | `api/app.py` |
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
| `store/db.py` | `connect`, `acquire_lock`, `release_lock`, `enqueue_run`, `log_user`, `MissingReport`, `ReplacedReport`, `WorkerBusy`, `RunConflict` | Membuka koneksi DB1/DB2 sesuai peran, MySQL `GET_LOCK`, retry deadlock/timeout, pencatatan `user_logs`, dan daftar error domain |
| `store/source.py` | `recover_interrupted`, `save_run`, `prune_older_payloads` | Menandai run yatim DB1, menyimpan `source_runs` + `source_records`, dan memangkas payload bulan lama |
| `store/write.py` | `recover_interrupted`, `start_run`, `update_progress`, `publish`, `fail_run`, `validate_month` | Lock penulis tunggal & transaksi publish atomik ke DB2 (`published` vs `superseded`) |
| `store/read.py` | `months`, `overview`, `daily`, `findings`, `flight`, `run_status` | Pembaca snapshot dashboard DB2 (mengembalikan HTTP `410` jika payload telah diganti) |
| `worker.py` | `run`, `rebuild`, `run_queued_once`, `main` | CLI single-pass default (`--month`) untuk Cron/Task Scheduler, mode antrean opsional (`--serve`, profil `etl-queue`), dan DR `--rebuild` DB1→DB2 |
| `api/etl.py` | `start_run`, `get_run` | Layanan HTTP internal Bearer-protected (`:8001`) untuk antre run `'queued'` ke DB2 via `airline_writer` (tanpa kredensial HUBNET/DB1) dan cek status read-only |
| `api/app.py` | `api_middleware`, `months`, `overview`, `flight`, `daily`, `findings`, `create_run`, `run_status`, `log_export` | API dashboard (`:8000`: `SELECT` hasil terbit + `INSERT` append-only ke `user_logs`) tanpa import `worker`, `ingest`, `store.write`, atau `store.source` |
| `store/sql/split/` | `db1_source.sql`, `db2_dashboard.sql` | Skema DDL 6 tabel di DB1 (2 tabel) dan DB2 (4 tabel) |

---

## Aturan Penting Saat Mengedit

1. **Batas impor satu arah (`backend/tests/test_store_boundary.py`):**
   - `store/` **hanya** mengimpor stdlib, `mysql.connector`, `config`, dan sesama `store.*` — dilarang mengimpor `ingest`, `checker`, `pandas`, `api`, atau `worker`.
   - `checker/` **harus murni Python & pandas** — tidak ada HTTP request, akses DB, atau baca file.
   - `api/app.py` **tanpa tulis hasil/arsip** — hanya mengakses `store.db` (`log_user` append-only ke `user_logs`) dan `store.read` (dilarang mengimpor `worker`, `ingest`, `store.write`, atau `store.source`).
2. **Satu fetch, satu kali normalisasi (`ingest.py`):** Data dari HUBNET/file dinormalisasi sekali di memori lalu dipakai bersama untuk arsip DB1, evaluasi `checker/`, dan publish DB2.
3. **Publish atomik & satu penulis per DB:** Penulis wajib memegang `worker_lock` MySQL; penyisipan `flights`/`summaries`, promosi `published`, dan penandaan `superseded` terjadi dalam satu transaksi DB2.

---

## Skrip Dev & Simulasi (`backend/dev/`)

| Skrip | Fungsi |
| --- | --- |
| `fake_hubnet.py` | Server HTTP HUBNET tiruan lokal (`:8100`) untuk profil `fake-hubnet` di `compose.yaml` dan `start-local.ps1`. |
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
