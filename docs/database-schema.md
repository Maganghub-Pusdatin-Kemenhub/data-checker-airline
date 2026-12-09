# Kamus Skema Database (Split 2-DB)

Penyimpanan **Data Checker Airline** dibagi menjadi dua database MySQL 8.4 terpisah (**6 tabel** total):

- **DB1 (`airline_source`)** — *Raw Archive*: menyimpan JSON mentah hasil penarikan HUBNET apa adanya (`source_runs`, `source_records`).
- **DB2 (`airline_dashboard`)** — *Evaluated & Serving*: menyimpan hasil evaluasi aturan mutu, ringkasan siap baca, dan log aktivitas dashboard (`runs`, `flights`, `summaries`, `user_logs`).

---

## Bagaimana DB1 dan DB2 Berinteraksi

**DB1** dan **DB2** tidak pernah berkomunikasi langsung (tidak ada replikasi MySQL maupun `JOIN` lintas database). Seluruh alur single-pass dijalankan oleh `worker.py` (dipicu Cron/CLI atau mengklaim antrean DB2 dari `api/etl.py :8001`) dengan akun berhak akses minimal:

```mermaid
flowchart LR
    etl["ETL API :8001"] -.->|"antrekan proses ETL"| db2[("DB2<br/>Hasil & Ringkasan")]
    db2 -.->|"ambil antrean ETL"| wrk["ETL Worker"]
    wrk -->|"simpan source data"| db1[("DB1<br/>Source Data")]
    wrk -->|"terbitkan hasil"| db2
    db2 -.->|"SELECT / INSERT log"| api["Read API :8000"]

    style etl stroke:#d97706,stroke-width:2px,stroke-dasharray: 5 5
    linkStyle 0,1 stroke:#d97706,stroke-width:2px
```

1. **Lock DB1, Fetch & Arsip Mentah (`worker.py` + `ingest.py` + `store/source.py`):** Worker lebih dulu mengambil `worker_lock` di DB1 dan memulihkan `source_runs` yang terputus (`source.recover_interrupted` → `InterruptedRun`). Jika DB1 down, eksekusi berhenti bersih tanpa menyentuh HUBNET atau DB2. Data bulanan ditarik dan dinormalisasi sekali di memori (`normalize` → `check_ready`), lalu metadata (`source_runs`) dan payload mentah (`source_records`) disimpan memakai akun `airline_writer`.
2. **Lock DB2, Evaluasi In-Memory & Publish Atomik (`checker/` + `store/write.py`):** Worker mengambil `worker_lock` di DB2, memulihkan `runs` yang terputus (`write.recover_interrupted`), membuka `runs` baru (`start_run`), menjalankan `checker/rules.py` dan `checker/reports.py` di memori, lalu menulis `flights`, `summaries`, dan mengubah `runs.status = 'published'` dalam satu transaksi DB2 (`airline_writer`). Run `published` bulan yang sama sebelumnya otomatis ditandai `superseded`. Jika DB2 sedang down, arsip mentah DB1 tetap aman tersimpan dan siap dipulihkan dengan `worker.py --rebuild`.
3. **Pemangkasan Payload DB1 (`store/source.py::prune_older_payloads`):** Segera setelah DB2 publish berhasil, baris `source_records` milik run bulan yang sama yang lebih lama dihapus sambil mencatat `payload_deleted_at` dan `replaced_by_run_id` di `source_runs` (retensi metadata tetap terjaga).
4. **Penyajian Dashboard (`read-api` `:8000`):** `api/app.py` + `store/read.py` membaca DB2 (`airline_reader` dengan izin `SELECT` pada semua tabel + `INSERT` append-only ke `user_logs`) pada baris `runs` yang berstatus `published` (atau `superseded` yang payload-nya belum dihapus). Penulisan log `user_logs` berjalan asinkron via `BackgroundTask` setelah respons terkirim; `airline_reader` tidak dapat `UPDATE`/`DELETE` `user_logs` maupun menulis ke `runs`, `flights`, atau `summaries`.

---

## DB1: `airline_source` (Raw Intake)

Definisi SQL: [`backend/src/store/sql/split/db1_source.sql`](../backend/src/store/sql/split/db1_source.sql)

### 1. `source_runs`
*1 baris per pekerjaan penarikan (ingest) ETL.*

| Kolom | Contoh | Peran |
| --- | --- | --- |
| `run_id` | `cd593ff2-c783-...` | Primary key UUID yang menandai satu run ETL secara unik. |
| `ingest_sequence` | `3` | Nomor urut otomatis; menentukan urutan run dalam satu bulan saat pemangkasan payload lama. |
| `period_month` | `2026-08-01` | Bulan laporan target (selalu tanggal `01` sesuai constraint DB). |
| `source` | `hubnet` | Asal input (`hubnet` lewat HTTP, atau `file` pada mode CLI lokal). |
| `status` | `completed` | Status ingest: `running`, `completed`, atau `failed`. |
| `started_at` | `2026-11-26 03:54:00.754830` | Waktu mulai ETL (UTC). |
| `finished_at` | `2026-11-26 03:54:11.549807` | Waktu selesai ETL (UTC; `NULL` saat masih `running`). |
| `error_message` | `NULL` / `Timeout HUBNET` | Pesan gagal (terisi jika `status = 'failed'`, mis. `InterruptedRun`). |
| `record_count` | `63284` | Jumlah baris JSON mentah yang tersimpan di `source_records` untuk run ini. |
| `payload_deleted_at` | `NULL` | Waktu penghapusan baris JSON mentah di `source_records` setelah tergantikan run baru yang sukses terbit di DB2. |
| `replaced_by_run_id` | `NULL` / `<uuid-baru>` | Menunjuk ke `run_id` lebih baru yang menggantikan run ini (diisi bersamaan dengan `payload_deleted_at`). |

### 2. `source_records`
*1 baris per rekaman penerbangan mentah dari HUBNET (immutable sampai dipangkas oleh run bulan baru).*

| Kolom | Contoh | Peran |
| --- | --- | --- |
| `run_id` | `cd593ff2-c783-...` | Foreign key ke `source_runs.run_id`. |
| `row_no` | `1` .. `63284` | Nomor urut baris (mulai 1) dalam run tersebut; `(run_id, row_no)` menjadi primary key. |
| `payload` | `{"FLT_NUMBER":"ZX100","ORI":"CGK",...}` | Objek JSON asli penerbangan dari HUBNET sebelum normalisasi. |

---

## DB2: `airline_dashboard` (Evaluated & Serving)

Definisi SQL: [`backend/src/store/sql/split/db2_dashboard.sql`](../backend/src/store/sql/split/db2_dashboard.sql)

### 3. `runs`
*1 baris per hasil publikasi dashboard. Menjamin hanya **satu** run berstatus `published` per bulan.*

| Kolom | Contoh | Peran |
| --- | --- | --- |
| `run_id` | `cd593ff2-c783-...` | Primary key UUID yang sama dengan `source_runs.run_id` di DB1. |
| `period_month` | `2026-08-01` | Bulan laporan (selalu tanggal `01`). |
| `source` | `hubnet` | Asal sumber data (`hubnet` / `file`). |
| `status` | `published` | Siklus hidup publikasi: `queued` (antrean dari `etl-api`), `running`, `published` (aktif di dashboard), `superseded` (tergantikan run baru), atau `failed`. |
| `started_at` | `2026-11-26 03:54:00.754830` | Waktu mulai (UTC). |
| `finished_at` | `2026-11-26 03:56:12.104727` | Waktu selesai (UTC; `NULL` saat `running`). |
| `published_at` | `2026-11-26 03:56:12.104727` | Waktu mulai tampil di dashboard (UTC; `NULL` jika belum/gagal terbit). |
| `phase` | `Selesai` | Label tahap progres yang terbaca manusia (mis. `Memulai pemeriksaan`, `Menyimpan data`, `Memeriksa data`, `Selesai`). |
| `progress_pct` | `100` | Persentase progres `0–100` (dipantau UI saat run berlangsung). |
| `error_message` | `NULL` | Teks error jika `status = 'failed'`. |
| `schema_version` | `5` | Versi skema/aturan evaluasi yang dipakai saat membangun run ini. |
| `payload_deleted_at` | `NULL` | Waktu penandaan ketika `flights` & `summaries` milik run lama dihapus saat publish run bulan yang sama berikutnya. |
| `source_stamp` | `2026-10-01T01:33:28Z` | Penanda waktu/versi ekspor sumber. |
| `record_count` | `63284` | Total penerbangan yang dievaluasi pada run ini. |
| `published_month` | `2026-08-01` atau `NULL` | **Generated column** (`period_month` saat `status = 'published'`, selain itu `NULL`) dengan index `UNIQUE` — mencegah DB memiliki dua hasil live untuk bulan yang sama. |

### 4. `flights`
*1 baris per penerbangan hasil evaluasi — melayani tabel temuan, filter, dan detail modal penerbangan.*

| Kolom | Contoh | Peran |
| --- | --- | --- |
| `run_id` | `cd593ff2-c783-...` | Foreign key ke `runs.run_id`. |
| `row_no` | `42` | Nomor urut baris yang cocok dengan DB1 (`(run_id, row_no)` adalah primary key). |
| `source_id` | `403.ZX1.1785542400` | Nilai `id` asli dari ekspor HUBNET. |
| `source_ref_id` | `1785542400000` | Nilai `ref_id` asli (timestamp kirim dalam milidetik). |
| `airline_code` | `GA` | Kode maskapai 2 huruf (di-index untuk filter maskapai). |
| `flight_number` | `GA100` | Nomor penerbangan (untuk pencarian dan tampilan). |
| `flight_date` | `2026-08-01` | Tanggal penerbangan `FLT_DATE` (di-index untuk filter rentang tanggal). |
| `origin_code` | `CGK` | Kode bandara asal (`ORI`). |
| `destination_code` | `SUB` | Kode bandara tujuan (`DEST`). |
| `is_complete` | `1` / `0` | Status kelengkapan (`1` = seluruh field wajib terisi, `0` = ada yang kosong). |
| `content_label` | `Valid` / `Tidak Sesuai` / `Warning` / `Tidak Dinilai` | Label evaluasi isi (`Tidak Dinilai` jika `is_complete = 0`). |
| `is_duplicate` | `0` / `1` | Penanda keunikan (`1` = terdeteksi sebagai duplikat). |
| `is_finding` | `0` / `1` | Penanda temuan utama: `1` jika `is_complete = 0` ATAU `content_label != 'Valid'` ATAU `is_duplicate = 1`. |
| `duplicate_group` | `NULL` / `<hash 64-hex>` | Hash bersama yang mengelompokkan baris-baris duplikat (non-`NULL` hanya jika `is_duplicate = 1`). |
| `row_result` | `{"flags":["FORMAT_NAT"],"problems":[...],...}` | Detail JSON lengkap untuk baris UI & modal (daftar `flags`, teks masalah, nilai normalisasi, rincian kebangsaan). |

### 5. `summaries`
*Ringkasan KPI, skor, dan hitungan harian terhitung di muka agar dashboard tidak perlu memindai puluhan ribu baris setiap kali dibuka.*

| Kolom | Contoh | Peran |
| --- | --- | --- |
| `run_id` | `cd593ff2-c783-...` | Foreign key ke `runs.run_id`. |
| `summary_key` | `global` / `airline:GA` / `day:2026-08-01` / `day_airline:2026-08-01:GA` | Kunci unik penentu irisan data (divalidasi oleh constraint DB). |
| `scope` | `global` / `airline` / `day` / `day_airline` | Tingkat agregasi irisan. |
| `airline_code` | `NULL` atau `GA` | Terisi pada scope `airline` dan `day_airline`; selain itu `NULL`. |
| `summary_date` | `NULL` atau `2026-08-01` | Terisi pada scope `day` dan `day_airline`; selain itu `NULL`. |
| `payload` | `{"total":63284,"skor":86.2,"kelengkapan":82.5,...}` | JSON agregasi KPI, skor 4 dimensi, masalah teratas, dan insight. |

### 6. `user_logs`
*Log aktivitas & performa API dashboard bersifat append-only (dibaca langsung via SQL/DBeaver; tidak ada endpoint publik baca log).*

| Kolom | Contoh | Peran |
| --- | --- | --- |
| `id` | `1` | Primary key `BIGINT UNSIGNED AUTO_INCREMENT`. |
| `ts` | `2026-12-09 08:25:52.049` | Waktu request dicatat dalam UTC (`DATETIME(3)`, ter-index di `ix_user_logs_ts`). |
| `ip` | `172.18.0.1` | Alamat IP klien (`VARCHAR(45) NULL`), diteruskan via Uvicorn `--proxy-headers` (`FORWARDED_ALLOW_IPS`). |
| `visitor` | `e60c251f65b1809e` | ID sesi acak 16-karakter hex (`CHAR(16) NULL`) dari cookie sesi `dca_vid` (`HttpOnly; SameSite=Lax`) untuk membedakan browser di balik NAT kantor. |
| `method` | `GET` / `POST` | Metode HTTP (`ENUM('GET', 'POST')`). |
| `route` | `/api/flights/{row_no}` | Template rute FastAPI (`VARCHAR(64)`). Request `GET /api/runs/status` (polling UI 1 detik & healthcheck `read-api`) dilewati. |
| `status` | `200` / `204` | Kode status HTTP (`SMALLINT UNSIGNED`). |
| `ms` | `275` | Durasi eksekusi endpoint dalam milidetik (`INT UNSIGNED`). |
| `params` | `month=2026-08&rows=64` | Query string request (`VARCHAR(255) NULL`), termasuk metadata beacon ekspor `POST /api/export/csv` dan `POST /api/export/xlsx`. |

---

## Catatan Desain

- **Mengapa memakai kolom `JSON` penuh?**
  - **DB1 (`source_records.payload`):** Ekspor HUBNET memiliki array bertingkat (`PASSENGER_DETAIL`) dan variasi penamaan kolom (`PASSANGER` vs. `PASSENGER`). Menyimpan JSON utuh menjaga DB1 tetap menjadi arsip mentah yang aman dari perubahan minor skema sumber.
  - **DB2 (`flights.row_result`, `summaries.payload`):** Menggunakan pola hibrid — kolom datar ter-index (`airline_code`, `flight_date`, `is_complete`, `content_label`, `is_finding`) dipakai untuk `WHERE` / filter cepat, sedangkan kolom `JSON` menyimpan detail UI agar `read-api` cukup melakukan 1 query tanpa `JOIN`.
  - Jika ruang disk menjadi kendala di produksi, tabel berisi JSON dapat memakai `ROW_FORMAT=COMPRESSED` di InnoDB tanpa mengubah kode aplikasi.
