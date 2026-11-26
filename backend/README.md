# Panduan Backend

Layanan backend berbasis FastAPI + MySQL untuk mengambil data penerbangan bulanan dari HUBNET, memeriksa mutu datanya terhadap empat dimensi aturan, lalu menyajikan ringkasan dan temuan ke dashboard.

## Ringkas: Masuk Lewat Mana?

- **Urusan API dashboard?** — `api/app.py`
- **Picu & jalankan ETL?** — `trigger_etl.py → api/etl_app.py → worker.py → builder.py`
- **Load/Fetch & clean data mentah?** — `ingest/` (`hubnet_client.py`, `file_loader.py`)
- **Aturan, skor, temuan?** — `checker/` (`rows.py → reports.py`)
- **Semua yang sentuh MySQL?** — `store/` (lihat juga [Kamus Skema Database](../docs/database-schema.md))

---

## Cara Kerja Backend (2 Alur Utama)

Alih-alih menghafal ratusan fungsi, cukup pahami **dua jalur utama** ini:

1. **Data Masuk (ETL):**
   `trigger_etl.py` mengirim perintah ke `api/etl_app.py`, yang menyalakan `worker.py` di latar belakang. `worker.py` mengambil dan membersihkan input lewat `ingest/`:
   - **Split 2-DB (setup utama):** `worker.py` menyimpan data mentah ke **DB1** (`airline_source`). Proses terpisah `builder.py` melakukan polling DB1 setiap 5 detik, menjalankan `checker/`, lalu menerbitkan hasil ke **DB2** (`airline_dashboard`).
   - **Mode 1-DB (jalur pintas lokal opsional):** `worker.py` langsung menjalankan `checker/` dan publish ke satu MySQL tanpa `builder.py` (garis putus-putus).

```mermaid
%%{init: {"flowchart": {"nodeSpacing": 20, "rankSpacing": 32, "curve": "stepAfter"}, "themeVariables": {"fontSize": "14px"}}}%%
flowchart LR
    trg["trigger_etl.py<br/>-> api/etl_app.py"] --> wrk["worker.py<br/>+ ingest/"]
    wrk --> db1[("DB1<br/>source")]
    db1 --> bld["builder.py"]
    bld --> chk["checker/"]
    wrk -.->|"opsional: 1-DB"| chk
    chk --> pub["store/<br/>publish"] --> db2[("DB2<br/>dashboard")]

    classDef db fill:#0f294a,stroke:#0b0f19,stroke-width:2px,color:#f8fafc
    classDef svc fill:#f8fafc,stroke:#111827,stroke-width:1.5px,color:#0b0f19
    classDef core fill:#e0f2fe,stroke:#0369a1,stroke-width:1.5px,color:#0c4a6e
    class db1,db2 db
    class trg,wrk,bld svc
    class chk,pub core
```

2. **Data Keluar (Read API):**
   Browser memanggil `api/app.py`, yang memformat laporan lewat `api/reports.py` dan mengambil snapshot hasil terbit dari `store/read.py` (hanya membaca baris berstatus `published` di **DB2**).

```mermaid
%%{init: {"flowchart": {"nodeSpacing": 20, "rankSpacing": 36, "curve": "stepAfter"}, "themeVariables": {"fontSize": "14px"}}}%%
flowchart LR
    db2[("DB2<br/>dashboard")] --> srd["store/read.py"] --> rep["api/reports.py"] --> api["api/app.py"] --> ui["Browser"]

    classDef db fill:#0f294a,stroke:#0b0f19,stroke-width:2px,color:#f8fafc
    classDef svc fill:#f8fafc,stroke:#111827,stroke-width:1.5px,color:#0b0f19
    classDef core fill:#e0f2fe,stroke:#0369a1,stroke-width:1.5px,color:#0c4a6e
    class db2 db
    class rep,api,ui svc
    class srd core
```

---

## Mau Ubah Apa? Buka File Ini

| Kalau mau mengubah... | Buka file ini di `backend/src/` |
| --- | --- |
| Aturan wajib, format, atau warning kewajaran | `checker/spec_rules.py`, `checker/rows.py` |
| Validasi kode kebangsaan ISO | `checker/nationalities.py` |
| Status `Kelengkapan` / `Isi` & deteksi duplikat | `checker/labels.py` |
| Rumus skor per maskapai, global, & tren | `checker/scorecard.py` |
| Daftar temuan atau teks narasi *insight* | `checker/findings.py`, `checker/insights.py` |
| Mapping nama kolom JSON HUBNET (`PASSANGER`, `details`, dll.) | `ingest/file_loader.py` |
| Request HTTP, auth, atau parsing respon HUBNET | `ingest/hubnet_client.py` |
| Endpoint dashboard HTTP (`/api/*`) & bentuk JSON | `api/app.py`, `api/reports.py` |
| Otorisasi & kontrol jalannya worker (`/runs`) | `api/etl_app.py`, `trigger_etl.py`, `worker.py` |
| Polling DB1, recovery DB2 kosong, atau retry error | `builder.py`, `store/build.py`, `store/recovery.py` |
| Query SQL, schema tabel, lock, atau publish atomik | `store/read.py`, `store/write.py`, `store/source.py`, `store/sql/` |

---

## Peta File & Fungsi Utama (`backend/src/`)

Setiap file punya ratusan detail internal, tetapi Anda cukup mengenal **pintu masuk publik** di bawah ini:

### `api/` — Endpoint HTTP FastAPI
| File | Fungsi utama | Peran |
| --- | --- | --- |
| `api/app.py` | `months`, `overview`, `flight`, `findings`, `scorecard`, `insights`, `create_run`, `run_status` | Router baca dashboard (`:8000`) & proxy simulasi |
| `api/etl_app.py` | `start_run`, `get_run`, `main` | Layanan privat kontrol ETL (`:8001`) dengan Bearer token |
| `api/reports.py` | `kpis`, `metrics`, `trends`, `daily_by_airline`, `findings`, `scorecard`, `insights` | Menghubungkan rute API ke pembaca `store/read.py` |

### `ingest/` — Pengambilan & Normalisasi Input
| File | Fungsi utama | Peran |
| --- | --- | --- |
| `ingest/hubnet_client.py` | `fetch_month` | Mengambil JSON bulanan dari HUBNET via HTTP |
| `ingest/file_loader.py` | `load`, `normalize`, `check_ready` | Menormalkan variasi header JSON sekali di batas masuk |

### `checker/` — Aturan Mutu & Agregasi (Python/pandas Murni)
| File | Fungsi utama | Peran |
| --- | --- | --- |
| `checker/spec_rules.py` | `evaluate` | Menjalankan aturan `MISS_*`, `FORMAT_*`, dan `WARN_*` |
| `checker/nationalities.py` | `map_nationality` | Memetakan & memvalidasi kode kebangsaan ISO 3166-1 Alpha-2 |
| `checker/labels.py` | `classify`, `duplicate_mask` | Menentukan label `Kelengkapan`, `Isi`, dan baris duplikat |
| `checker/rows.py` | `build`, `CheckedRows` | Menggabungkan hasil cek menjadi DataFrame tervalidasi |
| `checker/scorecard.py` | `build`, `global_metrics`, `daily_by_airline` | Menghitung skor 4 dimensi berbobot sama & agregat harian |
| `checker/findings.py` | `build`, `build_valid` | Menyusun daftar temuan & rekap per baris |
| `checker/insights.py` | `build` | Membuat ringkasan *insight* mutu per maskapai dan bulan |
| `checker/reports.py` | `build` | Menggabungkan seluruh laporan siap simpan dari hasil `rows.build` |

### `store/` — Semua Akses MySQL, Lock, & Publish
| File | Fungsi utama / kelas | Peran |
| --- | --- | --- |
| `store/connection.py` | `connect`, `split_enabled` | Membuka koneksi MySQL sesuai peran (`ingest`, `builder`, `reader`) |
| `store/errors.py` | `RunStatus`, `RunOutcome`, `WorkerBusy`, `RunAlreadyExists`, `RunIdConflict` | Tipe status hasil run yang seragam & daftar error domain |
| `store/run.py` | `open_run_session`, `RunSession`, `ingest_source_run` | Membungkus transaksi & lock untuk `worker.py` |
| `store/build.py` | `open_build_session`, `BuildSession`, `BuildTask` | Membungkus snapshot DB1, checkpoint, & publish DB2 untuk `builder.py` |
| `store/control.py` | `is_split_mode`, `get_control_run_status`, `recover_idle_runs` | Pembaca status & pemulih run yatim untuk `api/etl_app.py` |
| `store/source.py` | `ingest`, `ingest_from_loader`, `read_payloads`, `reconcile_deliveries` | Operasi tabel DB1 (`source_runs`, `source_records`) |
| `store/write.py` | `publish`, `worker_lock`, `validate_month`, `recover_interrupted` | Lock penulis tunggal & publish atomik DB2 / single-DB |
| `store/read.py` | `months`, `overview`, `flight`, `findings`, `run_status` | Pembaca snapshot dashboard (mengembalikan HTTP 410 jika tergantikan) |
| `store/recovery.py` | `restore_history` | Membangun ulang DB2 yang kosong dari riwayat DB1 |
| `store/sql/` | `split/*.sql`, `legacy/*.sql` | Skema DDL tabel DB1, DB2, dan mode 1-DB lokal |

### Entrypoint & Utilitas (`backend/src/`)
| File | Fungsi utama | Peran |
| --- | --- | --- |
| `worker.py` | `run`, `main` | Menjalankan ingest bulanan & selalu mengembalikan `RunOutcome` |
| `builder.py` | `run_once`, `main` | Daemon polling DB1 -> menjalankan `checker/` -> publish ke DB2 |
| `trigger_etl.py` | `execute`, `main` | CLI pemicu run idempoten lewat `api/etl_app.py` |
| `config.py` | `parse_month`, `parse_run_id` | Membaca env `backend/.env` dan validasi bulan/UUID |
| `fingerprints.py` | `input_digest`, `processing_digest` | Digest data masuk & versi kode pemrosesan |
| `etl_trace.py` | `Trace`, `span`, `TimedConnection` | Mencatat durasi langkah & SQL teranonimkan ke JSONL |

---

## Aturan Penting Saat Mengedit

1. **Semua SQL & koneksi MySQL hanya di `store/`.** Modul `api/`, `checker/`, `worker.py`, dan `builder.py` tidak pernah membuka koneksi atau menulis query SQL langsung.
2. **`checker/` harus murni Python & pandas.** Tidak ada HTTP request, akses DB, atau baca file — cukup terima data di memori dan kembalikan hasil.
3. **Rapikan data kotor sekali di `ingest/file_loader.py`.** Variasi key JSON (seperti `PASSANGER` / `details`) dinormalisasi di pintu masuk agar seluruh `checker/` memakai satu skema bersih.
4. **Satu penulis per database & publish atomik.** Penulis wajib memegang MySQL lock `worker_lock`; pergantian payload bulan + promosi status `published` (dan `superseded` untuk run lama) terjadi dalam satu transaksi.

---

## Skrip Dev & Simulasi (`backend/dev/`)

| Skrip | Fungsi |
| --- | --- |
| `fake_hubnet.py` | Server HTTP HUBNET tiruan lokal (`:8100`) untuk `compose.yaml` dan `start-local.ps1`. |
| `simulation.py` | Penggerak jadwal otomatis lokal yang dipanggil `simulation.ps1`. |
| `shift_export_months.py` | Menyalin satu file JSON bulanan menjadi beberapa bulan (`simulation_YYYY-MM.json`) untuk uji multi-bulan. |
| `verify_mysql_backup.py` | Menjalankan `mysqldump` + restore sementara untuk memverifikasi paritas backup baris demi baris. |

---

## Verifikasi

Jalankan dari akar proyek:

```powershell
python -m ruff check --no-cache --select E9,F63,F7,F82 backend
python -m ruff check --no-cache --select E,F --ignore E501 backend/tests
python -m pytest -q backend/tests
```
