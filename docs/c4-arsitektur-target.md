# Arsitektur Target Data Checker Airline dengan C4

Dokumen ini menjelaskan arsitektur C1–C4 sistem **Data Checker Airline** dengan mode penyimpanan terpisah **Split 2-DB** (**DB1 `airline_source`** untuk arsip data mentah dan **DB2 `airline_dashboard`** untuk hasil pemeriksaan siap baca), serta batas penerapan simulasi lokal terhadap lingkungan produksi yang belum ditetapkan.

Sistem ini memeriksa mutu data penerbangan per bulan dari HUBNET menggunakan **worker single-pass (`worker.py`)** yang dipicu langsung oleh Cron/Task Scheduler atau lewat **layanan pemicu ETL internal (`api/etl.py` `:8001`)**. Dalam satu kali eksekusi, worker mengambil data bulanan dan menormalkannya sekali di memori (`ingest.py`), menyimpan arsip mentah ke **DB1**, menjalankan aturan pemeriksaan (`checker/rules.py` dan `checker/reports.py`) di memori, lalu menerbitkan hasil secara atomik ke **DB2** dan memangkas payload mentah bulan yang lebih lama di DB1. **API baca (`api/app.py` `:8000`)** membaca hasil terbit dari DB2 sambil mencatat log aktivitas append-only ke `user_logs` untuk melayani dashboard (`frontend/`).

## 1. Cakupan target dan status

Dokumen ini mencakup dashboard di browser, penyaji berkas frontend, API baca (`api/app.py`), layanan pemicu ETL internal (`api/etl.py`), worker single-pass (`worker.py`), modul `ingest.py`, `checker/`, `store/`, DB1 (`airline_source`), DB2 (`airline_dashboard`), dan penjadwalan. HUBNET asli berada di luar batas sistem. Diagram menunjukkan tanggung jawab aplikasi, bukan kepemilikan atau lokasi mesin.

Keputusan untuk rancangan target ada pada tabel berikut.

| Bagian | Rancangan target |
| --- | --- |
| Aktor | Pembaca dashboard meninjau hasil. Operator sistem menjalankan worker/pemicu dan mengelola jadwal. Hak akses pengguna dashboard belum ditentukan. |
| Pemicu & Single-Pass | Cron/Scheduler menjalankan `worker.py --month YYYY-MM --hubnet` langsung (`docker compose run --rm etl-worker ...`); secara opsional (`COMPOSE_PROFILES=etl-queue`), `etl-api` (`api/etl.py :8001`, memakai `airline_writer` DB2) mengantrekan status `'queued'` ke DB2 dan `etl-worker-queue` (`worker.py --serve`) mengklaim antrean. |
| Pemisahan baca vs tulis | `worker.py` menulis arsip mentah ke **DB1 (`airline_source`)**, mengevaluasi `checker/` di memori, dan publish atomik ke **DB2 (`airline_dashboard`)**. `read-api` (`api/app.py`) membaca DB2 memakai `airline_reader` (`SELECT` + `INSERT` append-only ke `user_logs`) dan tidak pernah mengimpor `worker`, `ingest`, `store.write`, atau `store.source`. |
| Penyaji halaman | Server berkas statis terpisah mengirim `frontend/`. API baca hanya menyajikan JSON. |
| Penyimpanan | DB1 menyimpan `source_runs` dan `source_records` (payload bulan lama dipangkas setelah DB2 publish sukses, metadata `source_runs` tetap ada). DB2 menyimpan `runs`, `flights`, `summaries`, dan `user_logs`. Publikasi baru mengganti payload lama pada bulan yang sama di DB2 secara atomik. |

Tujuan penerapan adalah menjalankan ETL otomatis tanpa polling berantai, memuat dashboard dalam kurang dari 10 detik, dan mengemas seluruh layanan memakai Docker (`compose.yaml` + `.env` terpadu). Kesiapan produksi tetap perlu dibuktikan terhadap layanan HUBNET asli serta uji beban saat ETL dan pembaca dashboard berjalan bersamaan.

| Status | Bagian | Kondisi saat ini | Perlu diperiksa / diputuskan |
| --- | --- | --- | --- |
| Sudah ada | Worker single-pass (`worker.py`) | CLI `--serve` (portless queue daemon), `--month YYYY-MM [--run-id UUID] (--hubnet \| --file)`, atau `--rebuild` memegang `worker_lock` DB1 lalu DB2, memulihkan run yatim (`InterruptedRun`), fetch+normalize 1x, simpan ke DB1, cek `checker/` in-memory, publish atomik ke DB2, lalu pangkas payload lama DB1. | Adapter HUBNET (`ingest.py`) perlu diverifikasi terhadap endpoint, auth, dan payload HUBNET asli. |
| Sudah ada | Layanan pemicu ETL (`etl-api`) | FastAPI (`api/etl.py :8001`) dengan Bearer `ETL_CONTROL_TOKEN`: `POST /runs` mencatat baris `'queued'` ke DB2 (`db.enqueue_run`, mengembalikan `202`, `200`, `409`, `503`) dan `GET /runs/{run_id}` membaca status DB2. Tidak memegang kredensial HUBNET maupun DB1. | Penjadwal produksi (Cron host vs profil `etl-queue` dengan `etl-worker-queue --serve`) ditetapkan oleh operator server. |
| Sudah ada | API baca (`read-api`) | FastAPI (`api/app.py :8000`) memakai `store/read.py` (`SELECT`) + `db.log_user` (`INSERT` append-only ke `user_logs` via `BackgroundTask`), serta proxy `POST /api/runs` ke `etl-api :8001` saat `SIMULATION_MODE=true`. | Batas jaringan, CORS produksi, `FORWARDED_ALLOW_IPS`, dan terminasi TLS belum ditetapkan. |
| Sudah ada | Penyaji halaman | Server berkas statis terpisah mengirim `frontend/` (`:8080` pada `compose.yaml` dan `start-local.ps1`). | Hosting statis / reverse proxy produksi belum ditetapkan. |
| Sudah ada | Skema Split 2-DB | `store/sql/split/db1_source.sql` (2 tabel) dan `db2_dashboard.sql` (4 tabel), total 6 tabel dengan akun DB berhak minimum per peran. | Host, penyimpanan persisten, backup terenkripsi, dan retensi data jangka panjang pada server produksi. |
| Sudah ada (lokal/demo) | Kemasan container & skrip setup | `compose.yaml`, `.env.example`, `docker/init-mysql.sh`, `start-windows.ps1`, `start-local.ps1`, dan `simulation.ps1` tersedia dan terverifikasi lokal. | Host produksi, volume persisten, hak akses operator, dan uji beban bersamaan target `< 10` detik. |

`fake_hubnet.py`, `simulation.py`, dan `shift_export_months.py` di `backend/dev/` hanya mendukung simulasi dan pengujian pengembangan, bukan komponen arsitektur produksi.

## 2. Cara membaca C4

C4 menjelaskan sistem dari gambaran umum ke bagian yang lebih rinci. C1 menunjukkan aktor dan sistem luar. C2 menunjukkan proses yang berjalan, dua database terpisah (DB1 dan DB2), dan akun koneksi per peran. C3 memetakan tanggung jawab 11 modul Python di `backend/src/`. C4 Code mengikuti rantai panggilan fungsi nyata pada kode saat ini.

Diagram C1 memakai sintaks C4 Mermaid. Diagram C2, C3, dan C4 Code memakai flowchart Mermaid dengan garis ortogonal bertingkat (`"curve": "stepAfter"`). **Container C4** berarti unit proses yang berjalan atau database, bukan selalu satu Docker container terpisah. Panah putus-putus menandai jalur pembacaan atau jalur yang hanya aktif pada mode simulasi.

## 3. C1: System Context

Pembaca meninjau hasil pemeriksaan mutu data melalui dashboard. Operator atau penjadwal menjalankan worker ETL bulanan. HUBNET menyediakan data penerbangan bulanan yang diminta sistem.

```mermaid
C4Context
title Konteks Data Checker Airline
UpdateLayoutConfig($c4ShapeInRow="2", $c4BoundaryInRow="1")
Person(reader, "Pembaca dashboard", "Meninjau hasil mutu data penerbangan.")
Person(operator, "Operator sistem", "Menjalankan worker & mengatur jadwal.")
System(system, "Data Checker Airline", "Menarik data bulanan ke DB1, memeriksa mutu di memori ke DB2, dan menyajikan hasil.")
System_Ext(hubnet, "HUBNET asli", "Sumber data bulanan. Kontrak layanan perlu diverifikasi.")
Rel_D(reader, system, "Membaca hasil")
Rel_D(operator, system, "Menjalankan worker & jadwal")
Rel_R(system, hubnet, "Data bulanan", "HTTP")
UpdateRelStyle(reader, system, $offsetX="-45", $offsetY="-5")
UpdateRelStyle(operator, system, $offsetX="20", $offsetY="-15")
UpdateRelStyle(system, hubnet, $offsetX="-32", $offsetY="-28")
```

## 4. C2: Container

Dalam mode **Split 2-DB**, penyimpanan dipisahkan secara fisik menjadi dua database: **DB1 (`airline_source`)** menyimpan arsip mentah dari HUBNET, sedangkan **DB2 (`airline_dashboard`)** menyimpan hasil evaluasi siap baca. `worker.py` (langsung via CLI/Cron atau dipanggil dari `api/etl.py :8001`) memproses keduanya dalam satu lintasan (*single-pass*) di memori tanpa daemon polling perantara.

```mermaid
%%{init: {"flowchart": {"nodeSpacing": 70, "rankSpacing": 80, "curve": "stepAfter"}, "themeVariables": {"fontSize": "17px"}}}%%
flowchart TB
    operator["Person: Operator / Cron / Task Scheduler"]
    hubnet["External System: HUBNET asli<br/>Kontrak endpoint dan auth perlu diverifikasi"]
    reader["Person: Pembaca dashboard"]

    subgraph boundary["Software System: Data Checker Airline (Split 2-DB Single-Pass)"]
        direction TB
        scheduler["Container: Penjadwal simulasi<br/>simulation.ps1 / simulation.py<br/>Task Scheduler 5 menit (lokal)"]
        etl["Container: Layanan pemicu ETL<br/>api/etl.py · :8001<br/>Bearer token & antre DB2 (tanpa HUBNET/DB1)"]
        worker["Container: Worker single-pass (tanpa port)<br/>worker.py --serve / CLI<br/>Klaim antrean, DB1, cek & publish DB2"]
        db1[("DB1 airline_source<br/>MySQL 8.4 · :3307<br/>source_runs · source_records")]
        db2[("DB2 airline_dashboard<br/>MySQL 8.4 · :3308<br/>runs · flights · summaries · user_logs")]

        dashboard["Container: Dashboard di browser<br/>frontend/assets/js/app.js<br/>Filter & pertahankan month + run_id"]
        static["Container: Penyaji frontend<br/>HTTP statis · :8080<br/>Kirim HTML, CSS, JavaScript"]
        api["Container: API baca<br/>api/app.py · :8000<br/>Read JSON + log aktivitas"]
    end

    operator -->|"CLI --month YYYY-MM"| worker
    scheduler -->|"Panggil worker bulanan"| worker
    operator -->|"POST / GET Bearer"| etl
    etl -->|"airline_writer (enqueue queued DB2)"| db2
    db2 -.->|"FOR UPDATE SKIP LOCKED"| worker
    worker -->|"HTTP bulanan (1x fetch)"| hubnet
    worker -->|"airline_writer (RW)"| db1
    db1 -.->|"baca source data saat rebuild"| worker
    worker -->|"airline_writer (RW)"| db2

    reader -->|"Buka halaman & filter"| dashboard
    dashboard -->|"GET aset"| static
    dashboard -->|"GET /api/* · POST /api/export/*"| api
    api -.->|"POST /api/runs (simulasi)"| etl
    db2 -.->|"airline_reader (SELECT + INSERT user_logs)"| api
```

### Proses, koneksi, dan hak akses

| Unit | Proses yang berjalan dan tanggung jawab | Koneksi & batas data |
| --- | --- | --- |
| Dashboard | JavaScript browser (`frontend/assets/js/app.js`) meminta katalog bulan, overview, ringkasan, temuan, dan detail. | Menyimpan `month` dan `run_id` aktif di sisi browser. Tidak menyentuh MySQL, HUBNET, atau layanan pemicu secara langsung. |
| Penyaji halaman | Server statis (`python -m http.server` atau Nginx reverse proxy) mengirim isi `frontend/` di port `8080`. | Tidak terhubung ke database. |
| API baca (`read-api`) | Uvicorn menjalankan `api.app:app` di port `8000`. Menyajikan rute JSON (`GET /api/*`), mencatat aktivitas ke `user_logs` (termasuk `POST /api/export/{csv,xlsx}`), serta proxy `POST /api/runs` saat `SIMULATION_MODE=true`. | Membaca DB2 + `INSERT` append-only ke `user_logs` lewat `airline_reader`; tanpa kredensial `airline_writer`. |
| Layanan pemicu (`etl-api`) | Uvicorn menjalankan `api.etl:app` di port `8001` (internal). Memeriksa Bearer `ETL_CONTROL_TOKEN`, mengantrekan status `'queued'` ke DB2 (`db.enqueue_run`), dan menyediakan `GET /runs/{run_id}`. | Memegang kredensial DB2 (`airline_writer` & `airline_reader`); **tidak memegang kredensial HUBNET maupun DB1 host**. |
| Worker single-pass (`worker.py`) | `backend/src/worker.py --month YYYY-MM [--hubnet \| --file]` atau `--rebuild (--month YYYY-MM \| --all-months) [--force]`. | Menarik HUBNET via HTTP, mengarsip ke DB1 dan publish atomik ke DB2 memakai `airline_writer`, serta memulihkan DB2 dari DB1 tanpa HUBNET. |
| DB1 (`airline_source`) | Server MySQL 8.4 (`:3307`) menyimpan `source_runs` dan payload JSON mentah di `source_records`. | Didefinisikan oleh [`backend/src/store/sql/split/db1_source.sql`](../backend/src/store/sql/split/db1_source.sql). |
| DB2 (`airline_dashboard`) | Server MySQL 8.4 (`:3308`) menyimpan `runs`, `flights`, `summaries`, dan `user_logs`. | Didefinisikan oleh [`backend/src/store/sql/split/db2_dashboard.sql`](../backend/src/store/sql/split/db2_dashboard.sql). |

### Skema penyimpanan Split 2-DB (6 tabel)

Dalam skema Split 2-DB, seluruh rincian temuan dan kebangsaan tiap penerbangan disimpan di dalam `flights.row_result` JSON di DB2, sementara JSON sumber asli hanya disimpan di DB1 (`source_records.payload`).

| Database | Tabel | Sumber DDL & Tujuan |
| --- | --- | --- |
| DB1 | `source_runs` | `db1_source.sql` — Identitas `run_id`, `ingest_sequence`, status (`running`, `completed`, `failed`), `record_count`, `payload_deleted_at`, dan `replaced_by_run_id`. |
| DB1 | `source_records` | `db1_source.sql` — Salinan objek JSON mentah per baris (`run_id`, `row_no`, `payload JSON`), dipangkas untuk bulan yang sama setelah run baru terbit di DB2. |
| DB2 | `runs` | `db2_dashboard.sql` — Metadata versi run (`running`, `published`, `superseded`, `failed`), `published_month` unik per bulan aktif, progres `phase`/`progress_pct`, dan `payload_deleted_at`. |
| DB2 | `flights` | `db2_dashboard.sql` — Rekaman penerbangan terperiksa, penanda `is_complete`, `content_label`, `is_duplicate`, `is_finding`, `duplicate_group`, dan `row_result JSON`. |
| DB2 | `summaries` | `db2_dashboard.sql` — Agregasi pra-hitung untuk scope `global`, `airline`, `day`, dan `day_airline`. |
| DB2 | `user_logs` | `db2_dashboard.sql` — Log aktivitas & performa API append-only (`ts`, `ip`, `visitor`, `method`, `route`, `status`, `ms`, `params`). |

## 5. C3: Komponen worker single-pass

Pengambilan HUBNET, arsip DB1, evaluasi Pandas (`checker/`), dan publish atomik DB2 dijalankan berurutan dalam **satu proses `worker.py`**. Data dinormalisasi sekali di memori (`ingest.py`) sehingga tidak ada parsing ulang atau polling antar-database.

```mermaid
%%{init: {"flowchart": {"nodeSpacing": 36, "rankSpacing": 64, "curve": "stepAfter"}, "themeVariables": {"fontSize": "18px"}}}%%
flowchart TB
    trg["Cron / CLI / api/etl.py :8001"]
    hubnet["External System: HUBNET asli"]
    db1[("DB1: airline_source")]
    db2[("DB2: airline_dashboard")]

    subgraph wrk["Single-Pass Worker | worker.py"]
        direction TB
        w_ctrl["Component: Orkestrator worker<br/>worker.py::run<br/>Lock DB1 -> DB2, recover InterruptedRun & fase progres"]
        w_ing["Component: Fetch & normalizer<br/>ingest.py::fetch_month, normalize, check_ready<br/>Permintaan HTTP & normalisasi skema 1x di memori"]
        w_src["Component: Penyimpan DB1<br/>store/source.py<br/>recover_interrupted, save_run & prune_older_payloads"]
        w_rul["Component: Pemeriksa aturan<br/>checker/rules.py<br/>Kelengkapan, format, ISO2 & duplikat"]
        w_rep["Component: Penyusun laporan<br/>checker/reports.py<br/>Skor 4 dimensi, temuan, flights & summaries JSON"]
        w_pub["Component: Penerbit atomik DB2<br/>store/write.py<br/>start_run, update_progress, publish, fail_run"]
    end

    trg -->|"Mulai run bulan + run_id"| w_ctrl
    w_ctrl -->|"Fetch & normalisasi 1x"| w_ing
    w_ing -->|"HTTP POST bulanan"| hubnet
    w_ctrl -->|"Stage 1: Lock DB1 & simpan source data"| w_src
    w_src -->|"INSERT source_runs + source_records"| db1
    db1 -.->|"baca source data saat rebuild"| w_src
    w_ctrl -->|"Stage 2: Lock DB2 & start_run"| w_pub
    w_ing -->|"DataFrame siap periksa"| w_rul
    w_rul -->|"CheckedRows"| w_rep
    w_rep -->|"Payloads flights & summaries"| w_pub
    w_pub -->|"Transaksi penggantian atomik DB2"| db2
    w_ctrl -->|"Stage 3: Setelah DB2 publish"| w_src
```

### Kode saat ini (`11` file inti `backend/src/`) dan peran komponen

| Komponen | Lokasi kode saat ini | Peran dalam sistem |
| --- | --- | --- |
| Konfigurasi & parsing | `backend/src/config.py` | Membaca env eksplisit (`load_env`), URL/token (`ETL_BASE_URL`, `ETL_CONTROL_TOKEN`), `parse_month`, dan `parse_run_id`. |
| Fetch & normalisasi | `backend/src/ingest.py` | `fetch_month` mengambil JSON bulanan via `httpx`; `normalize` & `check_ready` memetakan variasi header `PASSANGER`/`details` sekali di memori. |
| Pemeriksa aturan | `backend/src/checker/rules.py` | Menghasilkan flag `MISS_*`/`FORMAT_*`/`WARN_*`, validasi ISO2 kebangsaan, serta deteksi `duplicate_group`. |
| Penyusun laporan | `backend/src/checker/reports.py` | Menghasilkan label, skor 4 dimensi berbobot sama, agregat `global`/`airline`/`day`/`day_airline`, daftar temuan, dan payload `flights`/`summaries`. |
| Infrastruktur & error DB | `backend/src/store/db.py` | Membuka koneksi DB1/DB2 (`connect`), `worker_lock` MySQL, retry error sementara, serta domain exceptions (`MissingReport`, `ReplacedReport`, `WorkerBusy`, `RunIdConflict`). |
| Penyimpan DB1 | `backend/src/store/source.py` | `recover_interrupted`, `save_run`, `prune_older_payloads`, serta pembaca arsip disaster-recovery (`list_latest_completed`, `load_records`). |
| Penerbit hasil DB2 | `backend/src/store/write.py` | `recover_interrupted`, `start_run`, `update_progress`, `publish` atomik (`published` / `superseded`), dan `fail_run`. |
| Pembaca dashboard DB2 | `backend/src/store/read.py` | `months`, `overview`, `daily`, `findings`, `flight`, dan `run_status` memakai koneksi `read-only` DB2. |
| Orkestrator ETL CLI | `backend/src/worker.py` | Menjalankan siklus single-pass (`run`) maupun rebuild DB1->DB2 (`rebuild`, `main`) untuk Cron/Task Scheduler atau `api/etl.py`. |
| Layanan pemicu ETL | `backend/src/api/etl.py` | Endpoint internal `:8001` dengan Bearer auth (`POST /runs`, `GET /runs/{run_id}`). |
| API baca dashboard | `backend/src/api/app.py` | FastAPI `:8000` (`GET /api/*` baca DB2, `POST /api/export/{csv,xlsx}`, middleware `user_logs`) plus forward `POST /api/runs` ke `etl-api` pada mode simulasi. |

## 6. C3: API baca, penyaji halaman, dan layanan pemicu ETL

API baca menyajikan JSON dari DB2 melalui `store/read.py` dan mencatat log aktivitas append-only ke `user_logs` melalui `db.log_user`, tanpa akses tulis tabel hasil maupun import ke `worker`/`ingest`. Layanan pemicu ETL (`api/etl.py`, opsional via profil `etl-queue`) memeriksa Bearer token, mengantrekan baris `'queued'` ke DB2 melalui `db.enqueue_run` (`airline_writer`) untuk respons cepat `202`/`200`/`409` yang kemudian diklaim oleh worker portless `etl-worker-queue` (`worker.py --serve`), dan menyediakan query status read-only.

```mermaid
%%{init: {"flowchart": {"nodeSpacing": 36, "rankSpacing": 64, "curve": "stepAfter"}, "themeVariables": {"fontSize": "18px"}}}%%
flowchart TB
    browser["Container: Dashboard di browser<br/>Mempertahankan month dan run_id"]
    static["Container: Penyaji berkas frontend<br/>Server statis :8080"]
    db2[("DB2: airline_dashboard")]

    subgraph api["Container: API baca (port 8000)"]
        direction TB
        routes["Component: Rute & middleware HTTP<br/>api/app.py<br/>api_middleware, months, overview, daily, findings, flight, run_status, log_export"]
        read["Component: Pembaca snapshot DB2<br/>store/read.py<br/>_select_run, overview, daily, findings, flight, run_status"]
    end

    browser -->|"HTTP GET aset halaman"| static
    browser -->|"HTTP GET /api/* · POST /api/export/*"| routes
    routes -->|"Memanggil read.* & db.log_user"| read
    read -->|"SELECT / INSERT user_logs (airline_reader)"| db2
```

```mermaid
flowchart TB
    operator["Operator / Jadwal"]
    api["Read API<br/>khusus mode simulasi"]
    db2[("DB2: airline_dashboard")]
    wrk["ETL Worker<br/>ambil & jalankan antrean"]

    subgraph etl["Layanan Pemicu ETL (:8001)"]
        direction TB
        auth["Cek Token Akses"]
        start["Terima Permintaan ETL<br/>POST /runs"]
        status["Cek Status Proses<br/>GET /runs/{id}"]
    end

    operator -->|"minta & pantau proses ETL"| auth
    api -.->|"teruskan saat simulasi"| auth
    auth --> start
    auth --> status
    start -->|"antrekan proses ETL"| db2
    db2 -.->|"ambil antrean"| wrk
    status -->|"baca status"| db2
```

Urutan pembacaan yang dipertahankan oleh browser (`frontend/assets/js/app.js`):

1. Browser memanggil `GET /api/months` untuk daftar bulan berstatus `published`.
2. Browser memanggil `GET /api/overview` untuk bulan terpilih guna memperoleh `run_id` aktif.
3. Browser menyertakan pasangan `month` dan `run_id` pada seluruh request lanjutan (`/api/daily`, `/api/findings`, `/api/flights/{row_no}`).
4. `store/read.py::_select_run` mengizinkan `published` atau `superseded` yang payload-nya belum dihapus (`payload_deleted_at IS NULL`). Jika bulan tersebut sudah digantikan payload-nya, API menjawab HTTP `410` (`ReplacedReport`).

## 7. C4 Code: rantai panggilan utama

Diagram berikut memetakan panggilan fungsi aktual pada kode saat ini dengan garis bertingkat (`stepAfter`).

### 7.1 Pemicu ETL dan eksekusi single-pass `worker.py`

```mermaid
%%{init: {"flowchart": {"nodeSpacing": 36, "rankSpacing": 64, "curve": "stepAfter"}, "themeVariables": {"fontSize": "18px"}}}%%
flowchart TB
    sched["Cron / Task Scheduler / simulation.py"]
    cli["worker.main / worker.run"]
    l1["1. db.acquire_lock(db1) & source.recover_interrupted"]
    ing["2. ingest.fetch_month -> normalize -> check_ready"]
    save1["3. source.save_run (commit mentah DB1)"]
    l2["4. db.acquire_lock(db2) & write.recover_interrupted & write.start_run"]
    chk["5. checker.rules & checker.reports + write.publish (DB2)"]
    prn["6. source.prune_older_payloads (DB1)"]

    sched -->|"Bulan + source"| cli
    cli --> l1
    l1 --> ing
    ing --> save1
    save1 -->|"DB1 aman tersimpan"| l2
    l2 --> chk
    chk --> prn
```

### 7.2 Layanan HTTP ETL (`api/etl.py :8001`)

```mermaid
flowchart TB
    req["Klien HTTP / Proxy Simulasi"]
    auth["Cek Token (_authenticate)"]
    start["Antrekan Proses ETL (start_run -> enqueue_run)"]
    stat["Baca Status (get_run -> run_status)"]
    db2[("DB2: tabel runs")]
    wrk["ETL Worker (ambil antrean -> run)"]

    req --> auth
    auth -->|"POST /runs"| start
    auth -->|"GET /runs/{id}"| stat
    start -->|"antrekan proses ETL (202 / 409)"| db2
    db2 -.->|"proses di latar belakang"| wrk
    stat -->|"baca status (200 / 404)"| db2
```

### 7.3 Pemeriksaan baris, laporan, dan penggantian atomik DB2

```mermaid
%%{init: {"flowchart": {"nodeSpacing": 36, "rankSpacing": 64, "curve": "stepAfter"}, "themeVariables": {"fontSize": "18px"}}}%%
flowchart TB
    frame["DataFrame ternormalisasi (ingest.check_ready)"]
    val["store.write.validate_month"]
    rules["checker.rules.evaluate<br/>(MISS_*, FORMAT_*, ISO2, WARN_*, duplicate_group)"]
    rep["checker.reports.build_report & build_payloads<br/>(scorecard 4 dimensi, findings, flights/summaries)"]
    prep["store.write.publish: assert_lock, INSERT flights & summaries baru"]
    swap["DELETE payload lama bulan sama; UPDATE superseded lama & published baru"]
    com["COMMIT DB2 -> lanjut prune_older_payloads DB1"]
    rb["ROLLBACK DB2 + write.fail_run"]

    frame --> val
    val --> rules
    rules --> rep
    rep --> prep
    prep -->|"Sukses"| swap
    swap --> com
    prep -->|"Error"| rb
    swap -->|"Error"| rb
```

### 7.4 API baca (`api/app.py :8000`)

```mermaid
%%{init: {"flowchart": {"nodeSpacing": 70, "rankSpacing": 80, "curve": "stepAfter"}, "themeVariables": {"fontSize": "17px"}}}%%
flowchart TB
    browser["Browser dashboard (month + run_id)"]
    m_route["GET /api/months -> store.read.months"]
    o_route["GET /api/overview -> store.read.overview"]
    d_route["GET /api/daily -> store.read.daily"]
    f_route["GET /api/findings -> store.read.findings"]
    fl_route["GET /api/flights/{row_no} -> store.read.flight"]
    st_route["GET /api/runs/status -> store.read.run_status"]
    exp_route["POST /api/export/csv, xlsx -> 204"]
    log_bg["api_middleware BackgroundTask -> db.log_user"]
    sel["store.read._select_run (published / superseded + payload_deleted_at IS NULL)"]
    db2[("DB2: runs, flights, summaries, user_logs")]

    browser --> m_route
    browser --> o_route
    browser --> d_route
    browser --> f_route
    browser --> fl_route
    browser --> st_route
    browser --> exp_route
    m_route --> db2
    o_route --> sel
    d_route --> sel
    f_route --> sel
    fl_route --> sel
    sel --> db2
    st_route --> db2
    m_route -.-> log_bg
    o_route -.-> log_bg
    d_route -.-> log_bg
    f_route -.-> log_bg
    fl_route -.-> log_bg
    exp_route -.-> log_bg
    log_bg -.->|"INSERT append-only"| db2
```

## 8. Perilaku gagal dan pembuktian sistem

Split 2-DB single-pass menangani kondisi gagal secara deterministik tanpa state machine tersembunyi:

| Skenario | Perilaku yang terjamin di kode |
| --- | --- |
| HUBNET gagal, timeout, atau data kosong | `worker.py` menangkap error dan memanggil `store/write.fail_run` (`status = 'failed'` di DB2); hasil `published` bulan tersebut yang sudah ada tetap utuh. |
| Worker mati mendadak saat `running` (OOM/kill -9) | Pada run berikutnya setelah `acquire_lock`, `write.recover_interrupted(db2)` dan `source.recover_interrupted(db1)` menandai baris `running` yatim menjadi `failed` (`InterruptedRun`). |
| Worker lain sedang memegang `worker_lock` | `db.acquire_lock` melempar `WorkerBusy`; `api/etl.py` mengembalikan HTTP `409`, dan CLI Cron keluar bersih tanpa merusak run aktif. |
| DB1 sukses commit lalu DB2 gagal / sedang down | Transaksi DB2 melakukan `ROLLBACK` penuh (`published` lama tetap aman) sementara arsip mentah di DB1 **sudah tersimpan utuh**; saat DB2 pulih, `worker.py --rebuild` menerbitkan ulang DB2 tanpa memanggil HUBNET. |
| DB2 kosong / corrupt sementara arsip DB1 masih utuh | `worker.py --rebuild --all-months` (atau `--month YYYY-MM [--force]`) membaca `source_records` terbaru DB1 tanpa memanggil HUBNET maupun mengubah DB1, lalu mempublikasikan ulang DB2 secara atomik. |
| Kegagalan worker setelah antrean HTTP `202` diterima | `etl-worker-queue` (`worker.py --serve`) menandai run DB2 `failed` (`write.fail_run`) sementara hasil `published` bulan yang sama tetap utuh; jika worker crash saat `running`, `recover_interrupted` menandainya `failed` (`InterruptedRun`). |
| Worker menerbitkan versi baru saat pengguna membaca | Pasangan `month` + `run_id` menjaga tampilan konsisten sampai payload lama dihapus saat commit baru; request terhadap payload terhapus menerima HTTP `410` (`ReplacedReport`). |
| Belum ada hasil untuk bulan tertentu | API mengembalikan status `404` (`MissingReport`); UI tidak memakai file JSON statis atau angka contoh. |

Konsistensi perilaku dan aturan pemeriksaan diuji melalui unit test `pytest backend/tests`, batas impor paket di `backend/tests/test_store_boundary.py`, lint `ruff`, static type-check `pyright`, serta uji integrasi MySQL nyata pada Split 2-DB di `backend/tests/test_split_db_mysql.py` dan `backend/tests/test_user_logs.py`.

## 9. Hal yang belum diputuskan untuk produksi

| Status | Hal | Yang perlu diputuskan |
| --- | --- | --- |
| Perlu diperiksa | Layanan HUBNET asli: URL, metode HTTP, autentikasi, struktur payload penuh, dan kebijakan kirim ulang. | Cocokkan `ingest.py` (`fetch_month`) dengan dokumentasi/akses resmi HUBNET. |
| Belum diputuskan | Penjadwal produksi: layanan penjadwal (Cron host vs `etl-worker` container vs `POST :8001/runs`), interval, zona waktu, dan bulan sasaran. | Tetapkan oleh pemilik operasi. |
| Belum diputuskan | Infrastruktur produksi: host/VM/cluster, jaringan privat vs publik, terminasi TLS, dan model deploy container. | Tetapkan topologi jaringan dan penempatan layanan `compose.yaml` (1 VM atau multi-VM / DB eksternal). |
| Belum diputuskan | Operasional DB1 & DB2: penyimpanan persisten serta jadwal backup & uji restore berkala. | Tetapkan pemilik operasi dan SLA pemulihan. |
| Belum diputuskan | Kontrol akses pengguna dashboard (regulator/maskapai) serta cara halaman terbuka otomatis memperbarui versi saat ada terbitan baru. | Tetapkan model otorisasi bila diperlukan di luar jaringan internal. |

## 10. Ringkasan implementasi saat ini vs target produksi

| Bagian | Implementasi terverifikasi sekarang | Target operasi produksi |
| --- | --- | --- |
| Ingest, evaluasi & publish | Cron / Task Scheduler / `etl-api :8001` → `worker.py` → `fake_hubnet :8100` → DB1 (`source_runs`, `source_records`) → `checker/` in-memory → DB2 (`runs`, `flights`, `summaries`). | Penjadwal produksi (`compose.yaml`, default Cron `run --rm etl-worker`) → `worker.py` / `etl-api` → **HUBNET asli** → DB1 → `checker/` → DB2 (`runs`, `flights`, `summaries`, `user_logs`). |
| Penyajian & API baca | Server statis (`frontend/ :8080`) + `read-api` (`api/app.py :8000`) membaca DB2 via `store/read.py` dan mencatat aktivitas append-only ke `user_logs` via `db.log_user`. | Reverse proxy + TLS ke `frontend/` dan `read-api` dengan batas jaringan privat & `FORWARDED_ALLOW_IPS` terpasang. |
| Kemasan & pengujian | `compose.yaml`, `.env.example`, `docker/init-mysql.sh`, `start-windows.ps1`, `pytest backend/tests`, `test_store_boundary.py`, `ruff`, `pyright`, dan uji MySQL nyata (`test_split_db_mysql.py`, `test_user_logs.py`). | Tambahkan uji beban serentak target `< 10` detik pada infrastruktur target. |
