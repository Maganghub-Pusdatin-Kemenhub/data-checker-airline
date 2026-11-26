# Kamus Skema Database (Split 2-DB)

Penyimpanan **Data Checker Airline** dibagi menjadi dua database MySQL 8.4 terpisah (**6 tabel** total):

- **DB1 (`airline_source`)** — *Write Side*: menyimpan JSON mentah hasil penarikan HUBNET apa adanya (`source_runs`, `source_records`).
- **DB2 (`airline_dashboard`)** — *Read Side*: menyimpan hasil evaluasi aturan mutu dan ringkasan siap baca untuk dashboard (`runs`, `flights`, `summaries`, `builder_checkpoints`).

---

## Bagaimana DB1 dan DB2 Berinteraksi

**DB1** dan **DB2** tidak pernah berkomunikasi langsung (tidak ada replikasi MySQL maupun `JOIN` lintas database). Seluruh sinkronisasi dijembatani oleh proses aplikasi dengan akun berhak akses minimal:

```mermaid
flowchart LR
    etl["etl-control / worker"] -->|"airline_ingest: tulis"| db1[("DB1: source_runs + source_records")]
    db1 -.->|"airline_source_reader: poll 5 dtk"| bld["builder.py"]
    bld -->|"airline_builder: tulis hasil"| db2[("DB2: builder_checkpoints, flights, summaries, runs")]
    db2 -.->|"reconcile status"| etl
    db2 -.->|"airline_dashboard_reader: baca published"| api["read-api -> Dashboard"]
```

1. **Ingest ke DB1 (`etl-control` + `worker.py`):** Menulis 1 baris `source_runs` (`status='running'` → `'completed'`) dan menyisipkan seluruh JSON mentah dari HUBNET ke `source_records` memakai akun `airline_ingest`.
2. **Deteksi & Checkpoint (`builder.py`):** Melakukan polling `source_runs` DB1 lewat `airline_source_reader` berurutan sesuai `ingest_sequence`, lalu mencatat status kerja di `builder_checkpoints` DB2 (`waiting` → `pending` → `processing`).
3. **Evaluasi & Publish Atomik ke DB2 (`builder.py`):** Membaca `source_records.payload` dari DB1, menjalankan 4 dimensi aturan mutu, lalu menulis `flights`, `summaries`, dan mengubah `runs.status = 'published'` dalam satu transaksi DB2 (`airline_builder`). Run bulan yang sama sebelumnya otomatis ditandai `superseded`.
4. **Konfirmasi Balik ke DB1 (`etl-control`):** Loop rekonsiliasi membaca status `published` dari DB2 lalu memperbarui `delivered_at` dan `delivery_metadata` pada `source_runs` di DB1. Jika payload lama di `source_records` dipangkas untuk hemat disk, `payload_deleted_at` dan `replaced_by_run_id` ikut dicatat.
5. **Penyajian Dashboard (`read-api`):** Hanya membaca DB2 (`airline_dashboard_reader` dengan izin `SELECT` saja) pada baris `runs` yang berstatus `published` — tidak pernah menyentuh DB1 saat melayani user.

---

## DB1: `airline_source` (Raw Intake)

Definisi SQL: [`backend/src/store/sql/split/db1_source.sql`](../backend/src/store/sql/split/db1_source.sql)

### 1. `source_runs`
*1 baris per pekerjaan penarikan (ingest) ETL.*

| Kolom | Contoh | Peran |
| --- | --- | --- |
| `run_id` | `cd593ff2-c783-...` | Primary key UUID yang menandai satu run ETL secara unik. |
| `ingest_sequence` | `3` | Nomor urut otomatis; dipakai `builder.py` untuk menentukan run mana yang lebih baru. |
| `period_month` | `2026-08-01` | Bulan laporan target (selalu tanggal `01` sesuai constraint DB). |
| `source` | `hubnet` | Asal input (`hubnet` lewat HTTP, atau `file` pada mode CLI lokal lama). |
| `status` | `completed` | Status ingest: `running`, `completed`, `failed`, atau `metadata_only` (riwayat migrasi). |
| `started_at` | `2026-11-26 03:54:00.754830` | Waktu mulai ETL (UTC). |
| `finished_at` | `2026-11-26 03:54:11.549807` | Waktu selesai ETL (UTC; `NULL` saat masih `running`). |
| `error_message` | `NULL` / `Timeout HUBNET` | Pesan gagal (hanya terisi jika `status = 'failed'`). |
| `record_count` | `63284` | Jumlah baris JSON mentah yang tersimpan di `source_records` untuk run ini. |
| `payload_deleted_at` | `NULL` | Waktu penghapusan baris JSON mentah di `source_records` untuk menghemat disk saat data sudah diganti. |
| `replaced_by_run_id` | `NULL` / `<uuid-baru>` | Menunjuk ke `run_id` lebih baru yang menggantikan run ini (diisi bersamaan dengan `payload_deleted_at`). |
| `delivered_at` | `2026-11-26 03:56:12.104727` | Waktu konfirmasi (UTC) saat `builder.py` selesai menerbitkan run ini ke DB2. |
| `legacy_metadata` | `NULL` | Metadata tambahan khusus riwayat `metadata_only` (bawaan migrasi lama). |
| `delivery_metadata` | `{"status":"published",...}` | Salinan JSON status akhir run dari DB2 yang dicerminkan ke DB1 untuk pengecekan status. |

### 2. `source_records`
*1 baris per rekaman penerbangan mentah dari HUBNET (bersifat immutable).*

| Kolom | Contoh | Peran |
| --- | --- | --- |
| `run_id` | `cd593ff2-c783-...` | Foreign key ke `source_runs.run_id`. |
| `row_no` | `1` .. `63284` | Nomor urut baris (mulai 1) dalam run tersebut; `(run_id, row_no)` menjadi primary key. |
| `payload` | `{"FLT_NUMBER":"ZX100","ORI":"CGK",...}` | Objek JSON asli penerbangan dari HUBNET sebelum normalisasi. |

---

## DB2: `airline_dashboard` (Evaluated & Serving)

Definisi SQL: [`backend/src/store/sql/split/db2_dashboard.sql`](../backend/src/store/sql/split/db2_dashboard.sql) dan [`backend/src/store/sql/split/db2_builder.sql`](../backend/src/store/sql/split/db2_builder.sql)

### 3. `runs`
*1 baris per hasil build/publikasi dashboard. Menjamin hanya **satu** run berstatus `published` per bulan.*

| Kolom | Contoh | Peran |
| --- | --- | --- |
| `run_id` | `cd593ff2-c783-...` | Primary key UUID yang sama dengan `source_runs.run_id` di DB1. |
| `period_month` | `2026-08-01` | Bulan laporan (selalu tanggal `01`). |
| `source` | `hubnet` | Asal sumber data (`hubnet` / `file`). |
| `status` | `published` | Siklus hidup publikasi: `running`, `published` (aktif di dashboard), `superseded` (tergantikan run baru), atau `failed`. |
| `started_at` | `2026-11-26 03:54:00.754830` | Waktu mulai (UTC). |
| `finished_at` | `2026-11-26 03:56:12.104727` | Waktu selesai (UTC; `NULL` saat `running`). |
| `published_at` | `2026-11-26 03:56:12.104727` | Waktu mulai tampil di dashboard (UTC; `NULL` jika belum/gagal terbit). |
| `phase` | `Selesai` | Label tahap progres yang terbaca manusia (mis. `Memeriksa data`, `Selesai`). |
| `progress_pct` | `100` | Persentase progres `0–100` (dipantau UI saat run berlangsung). |
| `error_message` | `NULL` | Teks error jika `status = 'failed'`. |
| `schema_version` | `5` | Versi skema/aturan evaluasi yang dipakai saat membangun run ini. |
| `input_digest` | `NULL` / `<SHA256 32-byte>` | Hash input mentah (bawaan mode 1-DB lama untuk deteksi ulang/reuse). |
| `processing_digest` | `NULL` / `<SHA256 32-byte>` | Hash kombinasi input dan versi aturan (bawaan mode 1-DB lama). |
| `result_run_id` | `NULL` / `<uuid-lain>` | Penunjuk opsional ke run lain jika hasil dipakai ulang (mode 1-DB lama; tidak pernah ke diri sendiri). |
| `payload_deleted_at` | `NULL` | Waktu pencerminan saat payload mentah dihapus. |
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

### 6. `builder_checkpoints`
*Buku catatan sinkronisasi `builder.py` untuk melacak setiap `source_runs` DB1 yang dilihat, diproses, atau diulang.*

| Kolom | Contoh | Peran |
| --- | --- | --- |
| `run_id` | `cd593ff2-c783-...` | Primary key UUID yang cocok dengan `source_runs.run_id` di DB1. |
| `period_month` | `2026-08-01` | Bulan laporan dari run terkait. |
| `source` | `hubnet` | Sumber data yang disalin dari DB1. |
| `source_status` | `completed` | Status terakhir yang terlihat di DB1 (`running`, `completed`, `failed`, `metadata_only`). |
| `source_started_at` | `2026-11-26 03:54:00.754830` | Waktu mulai yang disalin dari DB1. |
| `source_finished_at` | `2026-11-26 03:54:11.549807` | Waktu selesai yang disalin dari DB1 (`NULL` jika masih `running`). |
| `source_record_count` | `63284` | Jumlah rekaman yang disalin dari DB1. |
| `source_sequence` | `3` | Salinan `ingest_sequence` dari DB1 agar `builder.py` memproses berurutan secara ketat. |
| `build_status` | `published` | Status kerja builder: `waiting` → `pending` → `processing` → `published` / `failed` / `superseded`. |
| `attempts` | `1` | Jumlah percobaan build (untuk retry saat gangguan sementara). |
| `last_error` | `NULL` | Ringkasan error percobaan gagal terakhir (maks. 255 karakter). |
| `migration_snapshot_id` | `NULL` | UUID opsional khusus migrasi satu kali dari skema 1-DB lama ke Split 2-DB (tetap `NULL` pada instalasi baru). |
| `updated_at` | `2026-11-26 03:56:12.104727` | Timestamp UTC yang diperbarui otomatis setiap kali baris checkpoint berubah. |

---

## Catatan Desain

- **Mengapa memakai kolom `JSON` penuh?**
  - **DB1 (`source_records.payload`):** Ekspor HUBNET memiliki array bertingkat (`PASSENGER_DETAIL`) dan variasi penamaan kolom (`PASSANGER` vs. `PASSENGER`). Menyimpan JSON utuh menjaga DB1 tetap menjadi arsip mentah yang aman dari perubahan minor skema sumber.
  - **DB2 (`flights.row_result`, `summaries.payload`):** Menggunakan pola hibrid — kolom datar ter-index (`airline_code`, `flight_date`, `is_complete`, `content_label`, `is_finding`) dipakai untuk `WHERE` / filter cepat, sedangkan kolom `JSON` menyimpan detail UI agar `read-api` cukup melakukan 1 query tanpa `JOIN`.
  - Jika ruang disk menjadi kendala di produksi, tabel berisi JSON dapat memakai `ROW_FORMAT=COMPRESSED` di InnoDB tanpa mengubah kode aplikasi.
- **Kolom bawaan skema lama (1-DB):** `input_digest`, `processing_digest`, `result_run_id`, `migration_snapshot_id`, dan `legacy_metadata` bernilai `NULL` pada alur Split 2-DB standar, namun tetap dipertahankan agar kompatibel dengan mode 1-DB lama dan suite pengujiannya.
