# Arsitektur Target Data Checker Airline dengan C4

Dokumen ini menjelaskan arsitektur C1–C4 sistem **Data Checker Airline** dengan mode penyimpanan terpisah **Split 2-DB** (**DB1 `airline_source`** untuk data mentah dan **DB2 `airline_dashboard`** untuk hasil pemeriksaan siap baca), serta batas penerapan simulasi lokal terhadap lingkungan produksi yang belum ditetapkan.

Sistem ini memeriksa mutu data penerbangan per bulan dari HUBNET. Empat proses aplikasi berjalan terpisah, yaitu **layanan pemicu ETL** (`api/etl_app.py`), **worker ingest** (`worker.py`), **builder evaluasi** (`builder.py`), dan **API baca** (`api/app.py`), ditambah server berkas statis `frontend/`. Penjadwal atau operator memanggil CLI pemicu `trigger_etl.py`. Layanan pemicu memulai worker untuk mengambil data bulanan dan menyimpannya ke DB1. Builder membaca DB1, menjalankan aturan pemeriksaan (`checker/`), menerbitkan hasil ke DB2, serta memulihkan DB2 kosong otomatis via `store/recovery.py`. API baca menyajikan JSON dari DB2 untuk dashboard.

## 1. Cakupan target dan status

Dokumen ini mencakup dashboard di browser, penyaji berkas frontend, API baca, layanan pemicu ETL, CLI pemicu, worker ingest, builder evaluasi, DB1 (`airline_source`), DB2 (`airline_dashboard`), dan fungsi penjadwalan. HUBNET asli berada di luar batas sistem. Diagram menunjukkan tanggung jawab aplikasi, bukan kepemilikan atau lokasi mesin.

Keputusan untuk rancangan target ada pada tabel berikut.

| Bagian | Rancangan target |
| --- | --- |
| Aktor | Pembaca dashboard meninjau hasil. Operator sistem menjalankan pemicu dan mengelola jadwal. Hak akses pengguna dashboard belum ditentukan. |
| Pemicu | Penjadwal memanggil CLI `trigger_etl.py`. CLI mengirim perintah bertoken ke layanan pemicu ETL (`etl-control`). Layanan itu memulai `worker.py`. |
| Pemisahan proses & DB | `worker.py` hanya menulis data mentah ke **DB1 (`airline_source`)**. `builder.py` memproses DB1 dan menerbitkan hasil ke **DB2 (`airline_dashboard`)**. `read-api` hanya membaca DB2 dan tidak memulai worker. |
| Penyaji halaman | Server berkas statis terpisah mengirim `frontend/`. API baca hanya menyajikan JSON. |
| Penyimpanan | DB1 menyimpan `source_runs` dan `source_records` secara imun (tidak diubah sesudah selesai). DB2 menyimpan `runs`, `flights`, `summaries`, dan `builder_checkpoints`. Publikasi baru mengganti payload lama pada bulan yang sama di DB2; metadata seluruh run dipertahankan. |

Tujuan penerapan adalah menjalankan ETL otomatis, memuat dashboard dalam kurang dari 10 detik, dan mengemas seluruh layanan memakai Docker (`compose.yaml`). Kesiapan produksi tetap perlu dibuktikan terhadap layanan HUBNET asli serta uji beban saat ETL, builder, dan pembaca dashboard berjalan bersamaan.

| Status | Bagian | Kondisi saat ini | Perlu diperiksa / diputuskan |
| --- | --- | --- | --- |
| Sudah ada | Worker ingest (`worker.py`) | Menerima bulan dan `run_id`, mengambil JSON bulanan via `ingest/hubnet_client.py`, lalu dalam mode Split 2-DB menulis data mentah atomik ke DB1 (`store/source.py`) dan trace ke `etl_trace.py`. | Adapter pengembangan belum membuktikan kontrak endpoint, autentikasi, dan payload HUBNET asli. |
| Sudah ada | Pemicu ETL (`etl-control`) | CLI `trigger_etl.py` membuat `run_id`, mengirim `POST /runs` bertoken ke `api/etl_app.py :8001`, dan memantau `GET /runs/{run_id}`. Layanan menjawab 202 setelah worker memegang lock dan mencatat row `running`. | Simulasi lokal memakai Windows Task Scheduler lima menit (`simulation.ps1`); penjadwal dan host produksi belum ditetapkan. |
| Sudah ada | Builder & pemulihan (`builder.py`) | Polling DB1 tiap 5 detik (portabel ke interval terkonfigurasi), menjalankan `checker/rows.py` dan `checker/reports.py`, lalu menerbitkan hasil ke DB2 (`store/write.py`) sambil mencatat `builder_checkpoints`. Jika DB2 kosong sementara DB1 berisi riwayat, `store/recovery.py` membangun ulang DB2 otomatis. | Menentukan pemicu/kebijakan penempatan proses daemon `builder.py` pada server target. |
| Sudah ada | API baca (`read-api`) | FastAPI (`api/app.py :8000`) membaca DB2 melalui `api/reports.py` dan `store/read.py`, hanya menyajikan JSON. `POST /api/runs` hanya meneruskan pemicu saat `SIMULATION_MODE=true`. | Batas jaringan, CORS produksi, dan terminasi TLS belum ditetapkan. |
| Sudah ada | Penyaji halaman | Server berkas statis terpisah mengirim `frontend/` (`:8080` lokal / Nginx di `compose.yaml`). | Hosting statis dan cara halaman terbuka berganti otomatis ke run terbaru belum ditetapkan. |
| Sudah ada | Skema Split 2-DB | `store/sql/split/db1_source.sql` (2 tabel), `db2_dashboard.sql` (3 tabel), `db2_builder.sql` (1 tabel `builder_checkpoints`), dengan akun DB berhak minimum per peran. `store/sql/legacy/single_db.sql` tersedia untuk kompatibilitas 1-DB lokal. | Host, penyimpanan persisten, backup terenkripsi, dan retensi data jangka panjang pada server produksi. |
| Sudah ada (lokal/demo) | Kemasan container & skrip setup | `compose.yaml` (Docker Compose multi-container untuk DB1, DB2, `fake_hubnet`, `etl-control`, `builder`, `read-api`, `frontend`) dan `start-windows.ps1` tersedia dan terverifikasi lokal, bersama suite verifikasi di `verification/`. | Host produksi, volume persisten, hak akses operator, dan uji beban bersamaan target `< 10` detik. |

`fake_hubnet.py`, `simulation.py`, `shift_export_months.py`, dan `verify_mysql_backup.py` di `backend/dev/` hanya mendukung simulasi dan pengujian pengembangan, bukan komponen arsitektur produksi.

## 2. Cara membaca C4

C4 menjelaskan sistem dari gambaran umum ke bagian yang lebih rinci. C1 menunjukkan aktor dan sistem luar. C2 menunjukkan proses yang berjalan, dua database terpisah (DB1 dan DB2), dan akun koneksi per peran. C3 memetakan tanggung jawab modul internal di dalam worker, builder, layanan pemicu ETL, dan API baca. C4 Code mengikuti rantai panggilan fungsi nyata pada kode saat ini.

Diagram C1 memakai sintaks C4 Mermaid. Diagram C2, C3, dan C4 Code memakai flowchart Mermaid dengan garis ortogonal bertingkat (`"curve": "stepAfter"`). **Container C4** berarti unit proses yang berjalan atau database, bukan selalu satu Docker container terpisah. Panah putus-putus menandai jalur pembacaan atau jalur yang hanya aktif pada mode simulasi.

## 3. C1: System Context

Pembaca meninjau hasil pemeriksaan mutu data melalui dashboard. Operator menjalankan CLI pemicu dan mengelola jadwal. HUBNET menyediakan data penerbangan bulanan yang diminta sistem.

```mermaid
C4Context
title Konteks Data Checker Airline
UpdateLayoutConfig($c4ShapeInRow="2", $c4BoundaryInRow="1")
Person(reader, "Pembaca dashboard", "Meninjau hasil mutu data penerbangan.")
Person(operator, "Operator sistem", "Menjalankan pemicu dan mengatur jadwal.")
System(system, "Data Checker Airline", "Mengambil data bulanan ke DB1, memeriksa mutu lewat builder ke DB2, dan menyajikan hasil.")
System_Ext(hubnet, "HUBNET asli", "Sumber data bulanan. Kontrak layanan perlu diverifikasi.")
Rel_D(reader, system, "Membaca hasil")
Rel_D(operator, system, "Menjalankan pemicu & jadwal")
Rel_R(system, hubnet, "Data bulanan", "HTTP")
UpdateRelStyle(reader, system, $offsetX="-45", $offsetY="-5")
UpdateRelStyle(operator, system, $offsetX="20", $offsetY="-15")
UpdateRelStyle(system, hubnet, $offsetX="-32", $offsetY="-28")
```

## 4. C2: Container

Dalam mode **Split 2-DB**, pekerjaan penulisan dipisahkan secara fisik menjadi dua tahap dan dua database: worker menulis bahan mentah ke DB1 (`airline_source`), sedangkan builder mengolahnya menjadi tabel siap baca di DB2 (`airline_dashboard`). Setiap koneksi memakai akun MySQL berhak minimum sesuai perannya.

```mermaid
%%{init: {"flowchart": {"nodeSpacing": 70, "rankSpacing": 80, "curve": "stepAfter"}, "themeVariables": {"fontSize": "17px"}}}%%
flowchart TB
    operator["Person: Operator sistem"]
    hubnet["External System: HUBNET asli<br/>Kontrak endpoint dan auth perlu diverifikasi"]
    reader["Person: Pembaca dashboard"]

    subgraph boundary["Software System: Data Checker Airline (Split 2-DB)"]
        direction TB
        scheduler["Container: Penjadwal simulasi<br/>simulation.ps1 / simulation.py<br/>Task Scheduler 5 menit (lokal)"]
        cli["Container: CLI pemicu<br/>backend/src/trigger_etl.py<br/>Buat UUID & pantau status"]
        etl["Container: Layanan pemicu ETL<br/>api/etl_app.py · :8001<br/>Bearer token & peluncur worker"]
        worker["Container: Worker ingest<br/>worker.py<br/>Ambil data & commit mentah"]
        db1[("DB1 airline_source<br/>MySQL 8.4 · :3307<br/>source_runs · source_records")]
        builder["Container: Builder evaluasi<br/>builder.py · poll 5s<br/>Cek aturan & recovery DB2"]
        db2[("DB2 airline_dashboard<br/>MySQL 8.4 · :3308<br/>runs · flights · summaries · checkpoints")]

        dashboard["Container: Dashboard di browser<br/>frontend/assets/js/app.js<br/>Filter & pertahankan month + run_id"]
        static["Container: Penyaji frontend<br/>HTTP statis / Nginx · :8080<br/>Kirim HTML, CSS, JavaScript"]
        api["Container: API baca<br/>api/app.py · :8000<br/>Sajikan JSON hasil terbit"]
    end

    operator -->|"Perintah bulan"| cli
    scheduler -->|"Bulan & UUID tetap"| cli
    cli -->|"POST / GET Bearer"| etl
    etl -->|"Subprocess worker.py"| worker
    worker -->|"HTTP bulanan"| hubnet
    worker -->|"airline_ingest (RW)"| db1
    db1 -.->|"airline_source_reader (RO)"| builder
    builder -->|"airline_builder (RW)"| db2

    reader -->|"Buka halaman & filter"| dashboard
    dashboard -->|"GET aset"| static
    dashboard -->|"GET /api/* (JSON)"| api
    api -.->|"POST /api/runs (simulasi)"| etl
    db2 -.->|"airline_dashboard_reader (RO)"| api
```

### Proses, koneksi, dan hak akses

| Unit | Proses yang berjalan dan tanggung jawab | Koneksi & batas data |
| --- | --- | --- |
| Dashboard | JavaScript browser (`frontend/assets/js/app.js`) meminta katalog bulan, overview, ringkasan, temuan, dan detail. | Menyimpan `month` dan `run_id` aktif di sisi browser. Tidak menyentuh MySQL, HUBNET, atau layanan pemicu secara langsung. |
| Penyaji halaman | Server statis (`python -m http.server` lokal atau Nginx pada `compose.yaml`) mengirim isi `frontend/` di port `8080`. | Tidak terhubung ke database. |
| API baca (`read-api`) | Uvicorn menjalankan `api.app:app` di port `8000`. Hanya melayani rute JSON (`GET /api/*`) plus `POST /api/runs` saat `SIMULATION_MODE=true`. | Membaca DB2 lewat akun `airline_dashboard_reader` (`SELECT` saja). |
| Layanan pemicu (`etl-control`) | Uvicorn menjalankan `api.etl_app:app` di port `8001`. Memeriksa Bearer token, memanggil pemulihan status bila lock kosong, dan memulai worker. | Mengecek status pada DB1/DB2, tidak menerima akses dari browser produksi. |
| CLI pemicu | `backend/src/trigger_etl.py --month YYYY-MM` mengirim permintaan run dengan `run_id` UUID idempoten hingga selesai. | Menghubungi `etl-control` lewat `ETL_BASE_URL` dan `ETL_CONTROL_TOKEN`. |
| Worker ingest | `backend/src/worker.py --month YYYY-MM --hubnet --run-id UUID` mengambil data bulanan dan menyimpannya utuh. | Menghubungi HUBNET lewat HTTP dan menulis DB1 memakai akun `airline_ingest`. Trace lokal ditulis ke `backend/results/etl-traces/`. |
| Builder evaluasi | `backend/src/builder.py` polling DB1 setiap 5 detik, memproses run `completed` yang belum dibangun, atau memulihkan DB2 kosong via `store/recovery.py`. | Membaca DB1 lewat `airline_source_reader` (`SELECT`), lalu menulis DB2 lewat `airline_builder`. |
| DB1 (`airline_source`) | Server MySQL 8.4 (`:3307`) menyimpan registry run dan seluruh JSON record mentah hasil ingest. | Didefinisikan oleh `backend/src/store/sql/split/db1_source.sql`. |
| DB2 (`airline_dashboard`) | Server MySQL 8.4 (`:3308`) menyimpan metadata run, hasil per penerbangan, agregasi summary, dan checkpoint builder. | Didefinisikan oleh `db2_dashboard.sql` dan `db2_builder.sql`. |

### Skema penyimpanan Split 2-DB

Dalam skema Split 2-DB, rincian temuan (`flags`) dan kebangsaan (`nationality_entries`) disimpan di dalam `flights.row_result` JSON alih-alih tabel terpisah, sementara JSON sumber asli hanya dimiliki DB1 (`source_records.payload`). Untuk kompatibilitas pengujian 1-DB lokal tanpa `builder.py`, skema lama tetap tersedia di `backend/src/store/sql/legacy/single_db.sql`.

| Database | Tabel | Sumber DDL & Tujuan |
| --- | --- | --- |
| DB1 | `source_runs` | `db1_source.sql` — Identitas `run_id`, `ingest_sequence`, status (`running`, `completed`, `failed`, `metadata_only`), jumlah rekaman, dan metadata pengiriman/pemulihan. |
| DB1 | `source_records` | `db1_source.sql` — Salinan objek JSON mentah per baris (`run_id`, `row_no`, `payload JSON`). |
| DB2 | `runs` | `db2_dashboard.sql` — Metadata versi run (`running`, `published`, `superseded`, `failed`), `published_month` unik per bulan aktif, `payload_deleted_at`, serta `result_run_id` opsional. |
| DB2 | `flights` | `db2_dashboard.sql` — Rekaman penerbangan terperiksa, penanda `is_complete`, `content_label`, `is_duplicate`, `is_finding`, dan `row_result JSON`. |
| DB2 | `summaries` | `db2_dashboard.sql` — Agregasi pra-hitung untuk scope `global`, `airline`, `day`, dan `day_airline`. |
| DB2 | `builder_checkpoints` | `db2_builder.sql` — Status sinkronisasi tiap `source_run` (`waiting`, `pending`, `processing`, `published`, `failed`, `superseded`) dan jumlah percobaan (`attempts`). |

## 5. C3: Komponen worker ingest dan builder evaluasi

Proses pengambilan data dan pemeriksaan mutu data terpisah menjadi dua program agar pengambilan HTTP HUBNET tidak terblokir perhitungan Pandas, dan hasil mentah di DB1 dapat dipakai untuk membangun ulang DB2 tanpa mengambil ulang dari HUBNET.

```mermaid
%%{init: {"flowchart": {"nodeSpacing": 36, "rankSpacing": 64, "curve": "stepAfter"}, "themeVariables": {"fontSize": "18px"}}}%%
flowchart TB
    cli["Container: Layanan pemicu ETL<br/>api/etl_app.py"]
    hubnet["External System: HUBNET asli"]
    db1[("DB1: airline_source")]
    db2[("DB2: airline_dashboard")]

    subgraph worker["Container: Worker ingest | worker.py"]
        direction TB
        w_ctrl["Component: Koordinator ingest<br/>worker.py::_run_split & run<br/>Validasi bulan & siklus run DB1"]
        w_ingest["Component: Pengambil sumber<br/>ingest/hubnet_client.py<br/>Permintaan HTTP bulanan"]
        w_src["Component: Penulis sumber DB1<br/>store/source.py<br/>Lock worker, simpan JSON & metadata"]
        w_trace["Component: Pencatat tindakan<br/>etl_trace.py<br/>Trace JSONL proses worker"]
    end

    subgraph bld["Container: Builder evaluasi | builder.py"]
        direction TB
        b_poll["Component: Koordinator & checkpoint<br/>builder.py::run_once<br/>Polling DB1, pilih kandidat & update checkpoint"]
        b_rec["Component: Pemulih DB2 kosong<br/>store/recovery.py::restore_history<br/>Bangun ulang seluruh riwayat dari DB1"]
        b_norm["Component: Penormal record<br/>ingest/file_loader.py<br/>Normalisasi kolom & check_ready"]
        b_chk["Component: Pemeriksa aturan<br/>checker/rows.py & spec_rules.py<br/>Kelengkapan, Isi, kebangsaan & duplikat"]
        b_rep["Component: Penyusun ringkasan<br/>checker/reports.py & scorecard.py<br/>Skor, temuan, tren & insight"]
        b_pub["Component: Penerbit atomik DB2<br/>store/write.py::publish<br/>Ganti payload bulan target & promote versi"]
    end

    cli -->|"Mulai CLI per bulan + run_id"| w_ctrl
    w_ctrl -->|"Minta records bulanan"| w_ingest
    w_ingest -->|"HTTP POST bulanan"| hubnet
    w_ctrl -->|"Commit sumber & lock"| w_src
    w_ctrl -->|"Rekam span & SQL"| w_trace
    w_src -->|"INSERT source_runs & source_records"| db1

    db1 -.->|"Snapshot source_runs & payload"| b_poll
    b_poll -->|"Normalisasi record kandidat"| b_norm
    b_poll -->|"Jika DB2 kosong tapi DB1 berriwayat"| b_rec
    b_norm -->|"Frame siap diperiksa"| b_chk
    b_rec -->|"Normalisasi & hitung ulang"| b_chk
    b_chk -->|"CheckedRows"| b_rep
    b_rep -->|"Report & payloads"| b_pub
    b_pub -->|"Transaksi penggantian atomik + checkpoint"| db2
    b_rec -->|"Restore runs, flights, summaries & checkpoints"| db2
```

### Kode saat ini dan peran komponen

| Komponen | Lokasi kode saat ini | Peran dalam sistem |
| --- | --- | --- |
| Koordinator ingest | `backend/src/worker.py` (`main`, `_main`, `run`, `_run_split`) | Memilih jalur Split 2-DB (`_run_split`) atau legacy 1-DB, membuka `Trace`, mendelegasikan sesi DB ke `store/run.py`, dan mengembalikan `store/errors.py::RunOutcome` (`RunStatus`). |
| Pengambil & penormal sumber | `ingest/hubnet_client.py` (`fetch_month`), `ingest/file_loader.py` (`normalize`, `check_ready`) | `hubnet_client` mengambil JSON bulanan via HTTPX; `file_loader` memetakan variasi header `PASSANGER`/`details` sekali di batas sistem. |
| Penyimpan sumber & sesi control/run | `store/source.py`, `store/run.py`, `store/control.py`, `store/errors.py` | Mengelola `source_runs` & `source_records`, membungkus siklus run worker (`open_run_session`), status & pemulihan `etl_app.py` (`control.py`), serta enum/dataclass `RunStatus` & `RunOutcome`. |
| Builder & checkpoint | `backend/src/builder.py` (`main`, `run_once`, `_build`), `store/build.py` (`open_build_session`, `BuildSession`) | Memilih run DB1 yang menunggu publikasi, menyinkronkan `builder_checkpoints`, dan menjalankan evaluasi via `BuildSession`. |
| Pemulihan DB2 kosong | `store/recovery.py` (`restore_history`), dipicu via `store/build.py::restore_history_if_needed` | Dipanggil otomatis oleh `builder.py` ketika `runs`/`flights`/`summaries` di DB2 kosong tetapi DB1 sudah memiliki riwayat metadata pengiriman. |
| Pemeriksa baris | `checker/rows.py`, `checker/spec_rules.py`, `checker/labels.py`, `checker/nationalities.py` | Menghasilkan penanda `Kelengkapan`, `Isi`, flag `MISS_*`/`FORMAT_*`/`WARN_*`, validasi ISO kebangsaan, dan hash duplikat per penerbangan. |
| Penyusun ringkasan | `checker/reports.py`, `checker/scorecard.py`, `checker/findings.py`, `checker/insights.py` | Menyusun agregasi global, harian, dan per maskapai beserta metrik berbobot sama. |
| Penerbit hasil DB2 | `store/write.py` (`publish`, `validate_month`, `worker_lock`) | Mengunci DB2, memvalidasi bulan, menulis baris baru, menghapus payload bulan yang sama, dan mempromosikan run secara atomik. |
| Pencatat tindakan | `etl_trace.py` (`Trace`, `span`, `TimedConnection`) | Menulis durasi langkah dan SQL teranonimkan ke `backend/results/etl-traces/*.jsonl`. Tidak dibaca dashboard. |

## 6. C3: API baca, penyaji halaman, dan layanan pemicu ETL

API baca menyajikan JSON dari DB2 melalui `api/reports.py` dan `store/read.py`. Layanan pemicu ETL (`api/etl_app.py`) memeriksa Bearer token, menangani status run pada DB1/DB2, dan memulai `worker.py` sebagai subprocess terpisah.

```mermaid
%%{init: {"flowchart": {"nodeSpacing": 36, "rankSpacing": 64, "curve": "stepAfter"}, "themeVariables": {"fontSize": "18px"}}}%%
flowchart TB
    browser["Container: Dashboard di browser<br/>Mempertahankan month dan run_id"]
    static["Container: Penyaji berkas frontend<br/>Server statis :8080"]
    db2[("DB2: airline_dashboard")]

    subgraph api["Container: API baca (port 8000)"]
        direction TB
        routes["Component: Rute pembacaan HTTP<br/>api/app.py<br/>months, overview, kpis, metrics, trends, daily, findings, scorecard, insights, flight, run_status"]
        service["Component: Pengolah laporan ringkasan<br/>api/reports.py<br/>Membentuk respons KPI, tren, temuan, scorecard, insight"]
        read["Component: Pembaca snapshot DB2<br/>store/read.py<br/>_select_run, summary_report, findings, flight, run_status"]
    end

    browser -->|"HTTP GET aset halaman"| static
    browser -->|"HTTP GET /api/* (month, run_id, filter)"| routes
    routes -->|"Panggilan rute ringkasan & temuan"| service
    routes -->|"Pembacaan langsung (months, overview, flight, status)"| read
    service -->|"Memanggil summary_report / findings"| read
    read -->|"SELECT DB2 (airline_dashboard_reader)"| db2
```

```mermaid
%%{init: {"flowchart": {"nodeSpacing": 36, "rankSpacing": 64, "curve": "stepAfter"}, "themeVariables": {"fontSize": "18px"}}}%%
flowchart TB
    cli["Container: CLI pemicu<br/>trigger_etl.py"]
    operator["Person: Operator sistem"]
    api["Container: API baca<br/>Hanya mode simulasi"]
    db1[("DB1: airline_source")]
    db2[("DB2: airline_dashboard")]
    worker["Container: Worker ingest<br/>worker.py"]

    subgraph etl["Container: Layanan pemicu ETL | api/etl_app.py :8001"]
        direction TB
        auth["Component: Pemeriksa token<br/>api/etl_app.py::_authenticate<br/>Bearer token ETL_CONTROL_TOKEN"]
        start["Component: Rute mulai run<br/>POST /runs (start_run)"]
        status["Component: Rute status run<br/>GET /runs/{run_id} (get_run)"]
        spawn["Component: Peluncur worker<br/>api/etl_app.py::_spawn_worker<br/>Jalankan subprocess & tunggu konfirmasi"]
    end

    operator -->|"Menjalankan trigger_etl.py --month"| cli
    cli -->|"HTTP POST /runs (Bearer)"| auth
    cli -->|"HTTP GET /runs/{run_id} (Bearer)"| auth
    api -.->|"POST /api/runs saat SIMULATION_MODE=true"| auth
    auth -->|"Token sah"| start
    auth -->|"Token sah"| status
    start -->|"Cek run / pulihkan lock idle"| db1
    status -->|"Gabungkan status DB1 & DB2"| db2
    start -->|"Mulai subprocess"| spawn
    spawn -->|"python worker.py --month --hubnet --run-id"| worker
    worker -->|"Tulis source_runs & source_records"| db1
```

Urutan pembacaan yang dipertahankan oleh browser (`frontend/assets/js/app.js`):

1. Browser memanggil `GET /api/months` untuk daftar bulan berstatus `published`.
2. Browser memanggil `GET /api/overview` untuk bulan terpilih guna memperoleh `run_id` aktif.
3. Browser menyertakan pasangan `month` dan `run_id` pada seluruh request lanjutan (`/api/kpis`, `/api/metrics`, `/api/trends`, `/api/daily`, `/api/scorecard`, `/api/insights`, `/api/findings`, `/api/flights/{row_no}`).
4. `store/read.py::_select_run` mengizinkan `published` atau `superseded` yang payload-nya belum dihapus (`payload_deleted_at IS NULL`). Jika bulan tersebut sudah digantikan payload-nya, API menjawab HTTP `410` (`ReplacedReport`).

## 7. C4 Code: rantai panggilan utama

Diagram berikut memetakan panggilan fungsi aktual pada kode saat ini dengan garis bertingkat (`stepAfter`).

### 7.1 Pemicu ETL dan ingest ke DB1

```mermaid
%%{init: {"flowchart": {"nodeSpacing": 36, "rankSpacing": 64, "curve": "stepAfter"}, "themeVariables": {"fontSize": "18px"}}}%%
flowchart TB
    task["Windows Task Scheduler / Operator"]
    sim["backend/dev/simulation.py::tick"]
    cli["trigger_etl.execute"]
    etl["api.etl_app::start_run & _spawn_worker"]
    worker["worker.run -> worker._run_split"]
    hubnet["ingest.hubnet_client::fetch_month"]
    src["store.source::ingest_from_loader"]
    db1[("DB1: source_runs & source_records")]

    task -->|"Interval simulasi / manual"| sim
    sim -->|"Bulan + UUID tetap"| cli
    cli -->|"POST /runs (Bearer token)"| etl
    etl -->|"Subprocess worker.py"| worker
    worker -->|"Ambil JSON bulanan"| hubnet
    hubnet -->|"Daftar dict mentah"| worker
    worker -->|"Simpan dalam snapshot transaksi"| src
    src -->|"INSERT status completed"| db1
```

### 7.2 Builder polling DB1 dan pemulihan DB2 kosong

```mermaid
%%{init: {"flowchart": {"nodeSpacing": 36, "rankSpacing": 64, "curve": "stepAfter"}, "themeVariables": {"fontSize": "18px"}}}%%
flowchart TB
    loop["builder.main (loop tiap poll-seconds)"]
    once["builder.run_once"]
    snap["builder._source_snapshot (RO DB1)"]
    check{"_needs_history_restore?"}
    rec["store.recovery.restore_history"]
    sync["builder._sync_registry & _mirror_source_run"]
    pick["Candidate run completed?"]
    norm["ingest.file_loader.normalize & check_ready"]
    build["builder._build & _mark_published"]

    loop -->|"Tiap siklus poll"| once
    once -->|"Ambil worker_lock DB2"| snap
    snap --> check
    check -->|"DB2 kosong & DB1 punya metadata"| rec
    check -->|"Normal"| sync
    sync --> pick
    pick -->|"Ada kandidat"| norm
    norm --> build
```

### 7.3 Pemeriksaan baris dan penyusunan laporan

```mermaid
%%{init: {"flowchart": {"nodeSpacing": 36, "rankSpacing": 64, "curve": "stepAfter"}, "themeVariables": {"fontSize": "18px"}}}%%
flowchart TB
    frame["DataFrame ternormalisasi (check_ready)"]
    val["store.write.validate_month"]
    rows["checker.rows.build<br/>(spec_rules, labels, nationalities, duplikat)"]
    rep["checker.reports.build<br/>(scorecard, findings, insights)"]
    pub["store.write.publish"]

    frame -->|"Pastikan baris cocok bulan target"| val
    val -->|"Evaluasi 4 dimensi per baris"| rows
    rows -->|"CheckedRows"| rep
    rep -->|"Report & summaries"| pub
```

### 7.4 Penggantian hasil bulanan secara atomik di DB2

```mermaid
%%{init: {"flowchart": {"nodeSpacing": 36, "rankSpacing": 64, "curve": "stepAfter"}, "themeVariables": {"fontSize": "18px"}}}%%
flowchart TB
    prep["store.write.publish: assert_lock, status running, validate_month"]
    ins["INSERT flights & summaries baru (payloads)"]
    ref["Cek larangan rujukan owner lintas bulan"]
    del["DELETE flights & summaries lama bulan yang sama"]
    mark["Tandai payload_deleted_at & status=superseded lama; ubah run baru ke published"]
    chk["builder._mark_published: update builder_checkpoints"]
    com["COMMIT: seluruh perubahan terlihat bersama"]
    rb["ROLLBACK: hasil aktif sebelumnya tetap utuh"]

    prep --> ins
    ins -->|"Jumlah cocok"| ref
    ref -->|"Rujukan sah"| del
    del --> mark
    mark --> chk
    chk --> com
    ins -->|"Error"| rb
    ref -->|"Error"| rb
    del -->|"Error"| rb
    mark -->|"Error"| rb
```

### 7.5 Pencatatan tindakan ETL ke trace JSONL

```mermaid
%%{init: {"flowchart": {"nodeSpacing": 36, "rankSpacing": 64, "curve": "stepAfter"}, "themeVariables": {"fontSize": "18px"}}}%%
flowchart LR
    main["worker.main / builder.run_once"]
    enter["etl_trace.Trace.__enter__"]
    span["etl_trace.span / TimedConnection"]
    emit["etl_trace.Trace.emit"]
    exit["etl_trace.Trace.__exit__"]
    file[("backend/results/etl-traces/*.jsonl")]

    main --> enter
    enter --> file
    main --> span
    span --> emit
    emit --> file
    main --> exit
    exit --> file
```

### 7.6 API baca: memilih bulan dan membaca ringkasan

```mermaid
%%{init: {"flowchart": {"nodeSpacing": 36, "rankSpacing": 64, "curve": "stepAfter"}, "themeVariables": {"fontSize": "18px"}}}%%
flowchart TB
    browser["frontend/assets/js/app.js<br/>(loadData & versionQuery)"]
    m_route["GET /api/months -> api.app.months"]
    o_route["GET /api/overview -> api.app.overview"]
    s_routes["GET /api/kpis, /metrics, /trends, /daily, /scorecard, /insights"]
    rep_svc["api.reports.* -> _latest"]
    select["store.read._select_run"]
    s_read["store.read.summary_report"]
    db2[("DB2: runs & summaries")]

    browser --> m_route
    m_route -->|"store.read.months"| db2
    browser --> o_route
    o_route -->|"store.read.overview"| s_read
    browser -->|"Sertakan month & run_id"| s_routes
    s_routes --> rep_svc
    rep_svc --> s_read
    s_read --> select
    select -->|"Cek published/superseded & payload_deleted_at"| db2
```

### 7.7 Layanan pemicu ETL: autentikasi, start, dan status

```mermaid
%%{init: {"flowchart": {"nodeSpacing": 36, "rankSpacing": 64, "curve": "stepAfter"}, "themeVariables": {"fontSize": "18px"}}}%%
flowchart TB
    cli["trigger_etl.py"]
    auth["api.etl_app._authenticate"]
    start["POST /runs -> start_run"]
    stat["GET /runs/{run_id} -> get_run"]
    chk["_split_source_status / _status"]
    spawn["_spawn_worker -> worker.py"]
    ans["202 Accepted / 200 Status / 409 Conflict / 504 Timeout"]

    cli --> auth
    auth --> start
    auth --> stat
    start --> chk
    stat --> chk
    start -->|"Belum ada / perlu proses"| spawn
    spawn -->|"Konfirmasi baris worker"| ans
    chk --> ans
```

### 7.8 API baca: temuan, detail penerbangan, dan status run

```mermaid
%%{init: {"flowchart": {"nodeSpacing": 70, "rankSpacing": 80, "curve": "stepAfter"}, "themeVariables": {"fontSize": "17px"}}}%%
flowchart TB
    browser["Browser dashboard (month + run_id)"]
    f_route["GET /api/findings<br/>api.app.findings -> api.reports.findings"]
    fl_route["GET /api/flights/{row_no}<br/>api.app.flight"]
    st_route["GET /api/runs/status<br/>api.app.run_status"]
    f_read["store.read.findings"]
    fl_read["store.read.flight"]
    st_read["store.read.run_status<br/>(+ _checkpoint_status)"]
    sel["store.read._select_run"]
    db2[("DB2: runs, flights, builder_checkpoints")]

    browser --> f_route
    browser --> fl_route
    browser --> st_route
    f_route --> f_read
    fl_route --> fl_read
    st_route --> st_read
    f_read --> sel
    fl_read --> sel
    sel --> db2
    st_read --> db2
```

## 8. Perilaku gagal dan pembuktian sistem

Split 2-DB memisahkan risiko kegagalan HTTP/ingest dari pemrosesan dan pembacaan dashboard:

| Skenario | Perilaku yang terjamin di kode |
| --- | --- |
| HUBNET gagal atau data tidak lengkap | `worker.py` menandai `source_runs` sebagai `failed` di DB1; `builder.py` menandai `runs`/`builder_checkpoints` `failed`; hasil aktif bulan tersebut di DB2 tetap utuh. |
| Worker mati mendadak saat `running` | `_recover_all_if_idle` / `_recover_interrupted_if_idle` (`etl_app.py`) dan `recover_interrupted` (`source.py` / `write.py`) menandai run yatim menjadi `failed` hanya ketika lock tersedia. |
| Worker lain memegang lock atau UUID bentrok bulan | `api/etl_app.py` mengembalikan HTTP `409` tanpa membuat run baru atau merusak run yang sedang berjalan. |
| Builder gagal di tengah pemrosesan DB2 | Error sementara memicu `ROLLBACK` dan percobaan ulang pada siklus poll berikutnya; error non-transien menandai `builder_checkpoints` `failed` sambil mempertahankan versi `published` lama di DB2. |
| DB2 hilang / dikosongkan total sementara DB1 masih ada | Pada siklus `builder.run_once` berikutnya, `_needs_history_restore` mendeteksi kondisi tersebut dan `store/recovery.py::restore_history` membangun ulang `runs`, `flights`, `summaries`, dan `builder_checkpoints` langsung dari `source_runs` dan `source_records` di DB1. |
| Builder menerbitkan versi baru saat pengguna membaca | Pasangan `month` + `run_id` menjaga tampilan konsisten pada versi lama sampai payload bulan itu dihapus bersama commit baru; request ke payload terhapus menerima HTTP `410` dan UI menampilkan tombol muat ulang terbaru. |
| Belum ada hasil untuk bulan tertentu | API mengembalikan status kosong/404 sesuai rute; UI tidak memakai file JSON statis atau angka contoh. |

Selain uji unit dan integrasi MySQL nyata pada Split 2-DB maupun legacy 1-DB di `backend/tests/`, konsistensi perilaku dikunci di `verification/` melalui:

- `verification/golden_lock.py` (43 skenario respons API dan 3 mode payload penulisan)
- `verification/z3_proofs.py` (11 bukti formal aturan & skor)
- `verification/test_properties.py` (Hypothesis property-based testing)
- `verification/PublishFlow.tla` & `test_publish_model.py` (model checking TLA+ / TLC atas state publikasi & penggantian bulan)

## 9. Hal yang belum diputuskan untuk produksi

| Status | Hal | Yang perlu diputuskan |
| --- | --- | --- |
| Perlu diperiksa | Layanan HUBNET asli: URL, metode HTTP, autentikasi, struktur payload penuh, dan kebijakan kirim ulang. | Cocokkan `ingest/hubnet_client.py` dengan dokumentasi/akses resmi HUBNET. |
| Belum diputuskan | Penjadwal produksi: layanan penjadwal, interval, zona waktu, bulan sasaran, dan mekanisme retry. | Tetapkan oleh pemilik operasi. |
| Belum diputuskan | Infrastruktur produksi: host/VM/cluster, jaringan privat vs publik, terminasi TLS, dan model deploy container. | Tetapkan topologi jaringan dan penempatan `compose.yaml`. |
| Belum diputuskan | Operasional DB1 & DB2: penyimpanan persisten, jadwal backup & uji restore berkala, serta lokasi/retensi log trace JSONL. | Tetapkan pemilik operasi dan SLA pemulihan. |
| Belum diputuskan | Kontrol akses pengguna dashboard (regulator/maskapai) serta cara halaman terbuka otomatis memperbarui versi saat ada terbitan baru. | Tetapkan model otorisasi bila diperlukan di luar jaringan internal. |

## 10. Ringkasan implementasi saat ini vs target produksi

| Bagian | Implementasi terverifikasi sekarang | Target operasi produksi |
| --- | --- | --- |
| Ingest sumber | `trigger_etl.py` → `etl-control :8001` → `worker.py` → `fake_hubnet :8100` → DB1 (`source_runs`, `source_records`). | Penjadwal produksi → `trigger_etl.py` → `etl-control` → `worker.py` → **HUBNET asli** → DB1. |
| Evaluasi & pemulihan | `builder.py` memproses DB1 lewat `checker/` → DB2 (`runs`, `flights`, `summaries`, `builder_checkpoints`) serta `store/recovery.py` untuk rebuild DB2 kosong. | Tetap dipakai tanpa perubahan arsitektur inti; penempatan container/service ditentukan di host target. |
| Penyajian & API baca | Server statis (`frontend/`) + `read-api` (`api/app.py`) membaca DB2 via `store/read.py`. | API baca tetap hanya JSON dengan batas jaringan privat/TLS terpasang. |
| Kemasan & pengujian | `compose.yaml`, `start-windows.ps1`, dan seluruh 256 test + bukti formal (`verification/`) berjalan lulus. | Tambahkan uji beban serentak target `< 10` detik pada infrastruktur target. |
