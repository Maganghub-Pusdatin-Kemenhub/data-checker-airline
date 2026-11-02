# Arsitektur Target Data Checker Airline dengan C4

Status dokumen ini adalah rancangan target. Penerapan produksi belum tersedia. Semua komponen pada diagram sudah ada dan diuji di lingkungan pengembangan, kecuali penjadwal.

Sistem ini memeriksa mutu data penerbangan per bulan dari HUBNET. Tiga program berjalan, yaitu API baca, layanan pemicu ETL, dan worker. API baca menyajikan hasil terbit. Layanan pemicu ETL menerima perintah privat dan memulai worker. Worker mengambil data, memeriksa baris, lalu menulis MySQL. Pembaca dashboard meninjau hasil. Operator sistem mengelola operasi. Langkah berikutnya adalah memigrasikan schema kerja, menetapkan rincian produksi, lalu menguji ETL dan dashboard secara bersamaan.

## 1. Cakupan target dan status

Dokumen ini mencakup dashboard di browser, penyaji berkas frontend, API baca, layanan pemicu ETL, CLI pemicu, worker ETL, MySQL, dan fungsi penjadwalan. HUBNET asli berada di luar batas sistem. Diagram menunjukkan tanggung jawab aplikasi, bukan kepemilikan atau lokasi mesin.

Keputusan untuk rancangan target ada pada tabel berikut.

| Bagian | Rancangan target |
| --- | --- |
| Aktor | Pembaca dashboard melihat hasil. Operator sistem menjalankan pemicu dan mengelola operasi. Jabatan dan hak akses belum ditentukan. |
| Pemicu | Penjadwal memanggil CLI pemicu. CLI mengirim perintah bertoken ke layanan pemicu ETL. Layanan itu memulai worker. |
| Pemrosesan | Worker berjalan sebagai proses terpisah. API baca tidak memulai worker. |
| Halaman | Penyaji berkas statis mengirim halaman. API baca hanya menyajikan JSON. |
| Penyimpanan | MySQL menyimpan hasil beserta versi run. Versi lama tetap disimpan. Hasil identik dapat dipakai ulang melalui rujukan pemilik payload. |

Tujuan penerapan adalah menjalankan ETL otomatis, memuat dashboard dalam kurang dari 10 detik, dan mengemas aplikasi dengan Docker/container melalui konfigurasi. Kesiapan harus dibuktikan saat ETL dan pengguna berjalan bersamaan. Sasaran 10 detik berasal dari desain sistem. Angka itu belum hasil uji produksi.

| Status | Bagian | Kondisi | Perlu diperiksa |
| --- | --- | --- | --- |
| Sudah ada | Worker dan pipeline | Perintah worker menerima satu bulan, mengambil data melalui HTTP, memeriksa baris, menyusun laporan, menulis MySQL, dan mencatat waktu tindakan ke file JSONL (satu objek JSON per baris). | Adapter pengembangan belum membuktikan rincian layanan HUBNET asli. |
| Sudah ada | Pemicu ETL | CLI `trigger_etl.py` membuat `run_id`, mengirim `POST /runs` bertoken ke layanan pemicu ETL, lalu memantau `GET /runs/{run_id}` tiap satu detik. Layanan menjawab 202 setelah lock dan row `running` tersimpan. | Produk dan host penjadwal belum diputuskan. |
| Sudah ada | API baca | FastAPI membaca MySQL dan hanya menyajikan JSON. `POST /api/runs` hanya meneruskan pemicu saat mode simulasi aktif. | Batas akses jaringan dan TLS belum ditetapkan. |
| Sudah ada | Penyaji halaman | Server berkas statis terpisah mengirim `frontend/`. API baca tidak menyajikan halaman. | Cara penyajian halaman di produksi belum diputuskan. |
| Sudah ada | Penyimpanan | Skema MySQL memakai lima tabel. Tiga kolom baru pada `runs` menyimpan dua digest dan rujukan pemilik payload. Worker menerbitkan satu versi utuh per bulan dan mempertahankan versi sebelumnya. | Schema kerja belum dimigrasi. Lihat `design.md` dan `runbook.md`. |
| Sudah ada | Penggunaan ulang hasil | Worker menghitung digest masukan dan digest logika. Hasil lengkap dengan digest sama dipakai ulang melalui `result_run_id`. | Konsolidasi payload lama belum dijalankan dan belum disetujui. |
| Direncanakan | Otomatisasi | Penjadwal memanggil CLI pemicu. API baca tetap hanya membaca hasil terbit. | Produk penjadwal, interval, pemilihan bulan, zona waktu, dan kebijakan coba ulang belum diputuskan. |
| Direncanakan | Penerapan dan uji | Docker/container diatur melalui konfigurasi. Uji melibatkan worker dan pengguna secara bersamaan. | Host, jaringan, penyimpanan persisten, kondisi uji, dan hasil untuk sasaran 10 detik. |
| Belum diputuskan | Operasi produksi | Host, jaringan, hak akses, pemilik operasi, lokasi trace, cadangan data, pemulihan, dan cara halaman berganti ke run terbaru. | Pemilik sistem perlu menetapkan kebijakan operasional. |

Fake HUBNET dan berkas ekspor hanya mendukung pengujian pengembangan. Keduanya bukan elemen arsitektur target. Detail metode, autentikasi, dan respons HUBNET asli perlu diperiksa.

## 2. Cara membaca C4

C4 menjelaskan sistem dari gambaran umum ke bagian yang lebih rinci. C1 menunjukkan aktor dan sistem luar. C2 menunjukkan program yang berjalan dan penyimpanan. C3 mengelompokkan tanggung jawab di dalam worker, API baca, dan layanan pemicu ETL. C4 Code mengikuti panggilan fungsi utama yang sudah ada. Diagram ini tidak merinci setiap baris kode.

Diagram C1 memakai sintaks C4 Mermaid. Diagram C2, C3, dan C4 Code memakai flowchart Mermaid dengan label C4 yang eksplisit agar tanggung jawab dan hubungan tetap terbaca. **Container C4** berarti program yang berjalan atau penyimpanan data. Istilah ini tidak selalu berarti Docker container. Kotak batas menunjukkan tanggung jawab, bukan lokasi mesin. Panah menunjukkan arah interaksi dan menyebutkan protokol bila sudah diketahui. Panah putus-putus menunjukkan hubungan yang belum dipasang atau hanya berlaku pada mode simulasi. Balasan kembali melalui koneksi yang sama.

API baca dan layanan pemicu ETL adalah dua proses berbeda. Keduanya memakai FastAPI dan Uvicorn, tetapi menerima permintaan yang berbeda. Jangan menggabungkannya menjadi satu container pada diagram.

## 3. C1: System Context

Pembaca melihat hasil pemeriksaan melalui dashboard. Operator menjalankan CLI pemicu dan mengelola jadwal. Cara mengakses fungsi operasi belum diputuskan. HUBNET menyediakan data yang diminta per bulan.

```mermaid
C4Context
title Konteks Data Checker Airline
UpdateLayoutConfig($c4ShapeInRow="2", $c4BoundaryInRow="1")
Person(reader, "Pembaca dashboard", "Meninjau hasil mutu data penerbangan.")
Person(operator, "Operator sistem", "Menjalankan pemicu dan mengelola operasi.")
System(system, "Data Checker Airline", "Memeriksa data bulanan dan menyajikan hasil terbit.")
System_Ext(hubnet, "HUBNET asli", "Sumber data bulanan. Rincian layanan perlu diperiksa.")
Rel_D(reader, system, "Membaca hasil")
Rel_D(operator, system, "Menjalankan pemicu dan mengatur jadwal")
Rel_D(system, hubnet, "Data bulanan", "HTTP")
UpdateRelStyle(reader, system, $offsetX="-45", $offsetY="0")
UpdateRelStyle(operator, system, $offsetX="45", $offsetY="0")
UpdateRelStyle(system, hubnet, $offsetX="-25", $offsetY="-15")
```

HUBNET menyediakan data. Worker aplikasi mengambil, memeriksa, dan menerbitkan hasil. Rujuk desain sistem dan [alur pipeline](design.md) untuk bukti alur.

## 4. C2: Container

Browser menjalankan dashboard dan meminta hasil melalui HTTP, yaitu aturan komunikasi lewat jaringan. Penyaji berkas statis mengirim halaman. API baca menyajikan JSON dari MySQL. Layanan pemicu ETL menerima perintah privat dan memulai worker sebagai proses terpisah. Worker berjalan terpisah dan memeriksa data tanpa menunggu permintaan dashboard. MySQL menyimpan hasil per versi. API baca hanya membaca hasil yang sudah terbit.

```mermaid
flowchart TB
    reader["Person: Pembaca dashboard"]
    operator["Person: Operator sistem"]
    hubnet["External System: HUBNET asli<br/>Rincian layanan belum diverifikasi"]
    subgraph boundary["Software System: Data Checker Airline"]
        scheduler["Container: Penjadwal ETL<br/>TARGET. Produk belum diputuskan<br/>Memanggil CLI pemicu"]
        dashboard["Container: Dashboard di browser<br/>HTML, CSS, JavaScript<br/>Menampilkan hasil dan mempertahankan month + run_id"]
        static["Container: Penyaji berkas frontend<br/>Server statis, pengembangan port 8080<br/>Mengirim HTML, CSS, JavaScript"]
        cli["Container: CLI pemicu<br/>trigger_etl.py<br/>Membuat run_id dan memantau status"]
        etl["Container: Layanan pemicu ETL<br/>Python, FastAPI, Uvicorn, port 8001<br/>Memeriksa token dan memulai worker"]
        api["Container: API baca<br/>Python, FastAPI, Uvicorn, port 8000<br/>Menyajikan JSON hasil terbit"]
        worker["Container: Worker ETL<br/>Python CLI, proses terpisah<br/>Mengambil, memeriksa, dan menerbitkan data bulanan"]
        mysql[("Container: Penyimpanan hasil<br/>MySQL 8.4 LTS<br/>Run, penerbangan, temuan, kebangsaan, ringkasan")]
    end
    reader -->|"Menggunakan halaman dan filter"| dashboard
    dashboard -->|"HTTP: mengambil HTML/CSS/JS"| static
    dashboard -->|"HTTP: GET /api/*"| api
    operator -->|"Menjalankan perintah bulan"| cli
    scheduler -.->|"TARGET: memanggil CLI untuk bulan tertentu"| cli
    cli -->|"HTTP: POST /runs dan GET /runs/{run_id} dengan Bearer token"| etl
    etl -->|"Memulai worker.py dengan bulan dan run_id"| worker
    api -.->|"HTTP: POST /api/runs hanya saat mode simulasi"| etl
    worker -->|"HTTP: meminta data per bulan. Rincian layanan perlu diperiksa"| hubnet
    worker -->|"Koneksi MySQL: mencatat run dan menerbitkan hasil utuh"| mysql
    api -->|"Koneksi MySQL: membaca run dan hasil terbit"| mysql
```

### Proses, koneksi, dan lokasi data

| Unit | Proses yang berjalan dan tanggung jawab | Lokasi data dan batas mesin |
| --- | --- | --- |
| Dashboard | JavaScript di browser meminta katalog bulan, ringkasan, temuan, dan detail. | Menyimpan pilihan `month` dan `run_id` selama tampilan dibuka. Browser tidak terhubung langsung ke MySQL, HUBNET, atau layanan pemicu ETL. |
| Penyaji halaman | Server berkas statis mengirim isi `frontend/`. Pada pengembangan, perintah `python -m http.server` memakai port 8080. | Tidak membaca MySQL. Alamat dan cara penyajian di produksi belum diputuskan. |
| API baca | Uvicorn menjalankan `api.app:app`. FastAPI melayani rute GET dan satu rute POST simulasi. | Membaca MySQL melalui konfigurasi. Alamat, TLS, dan host produksi belum diputuskan. |
| Layanan pemicu ETL | Uvicorn menjalankan `api.etl_app:app`. Layanan memeriksa Bearer token, memegang lock, dan memulai worker sebagai proses terpisah. | Menulis dan membaca tabel `runs` lewat MySQL. Hanya untuk jaringan privat. |
| CLI pemicu | Proses Python menjalankan `backend/src/trigger_etl.py --month YYYY-MM`. | Menghubungi layanan pemicu ETL. Tidak menghubungi MySQL. |
| Penjadwal | Memanggil CLI pemicu secara otomatis, bukan melalui browser atau API baca. | Produk, host, interval, zona waktu, dan penanggung jawab belum diputuskan. |
| Worker | Proses Python menjalankan `backend/src/worker.py --month YYYY-MM --hubnet --run-id UUID`. | Menghubungi HUBNET dan MySQL. Trace ditulis ke `backend/results/etl-traces/`. Tempat penyimpanan trace produksi belum diputuskan. |
| MySQL | Proses server database menyimpan hasil pemeriksaan dan versinya. | Host, penyimpanan persisten, backup, dan pemulihan belum ditentukan. Versi tersimpan dipertahankan. |

Browser meminta API baca melalui HTTP. Worker meminta data HUBNET melalui HTTP. Worker dan API baca terhubung ke MySQL memakai MySQL Connector/Python. Sambungan itu dapat melintasi mesin. Lokasi mesin belum ditentukan. Host dan port berasal dari konfigurasi ([koneksi MySQL](../backend/src/db/connection.py)).

CLI pemicu dan layanan pemicu ETL memakai `ETL_BASE_URL` dan `ETL_CONTROL_TOKEN` dari konfigurasi ([config.py](../backend/src/config.py)). Token hanya dibaca oleh proses backend. Browser tidak menerimanya. API baca memakai token yang sama hanya saat meneruskan `POST /api/runs` pada mode simulasi.

Docker/container menjadi sasaran pengemasan dan penerapan. Jumlah container dan susunan mesin belum diputuskan. Kotak C4 tidak berarti satu container untuk setiap unit.

### Penyimpanan hasil

| Tabel | Tujuan dan hubungan |
| --- | --- |
| `runs` | Menyimpan identitas, status, dua digest, dan rujukan pemilik payload tiap pemeriksaan. Satu versi menjadi versi terbit aktif. Versi lama tetap tersimpan. |
| `flights` | Menyimpan rekaman penerbangan hasil pemeriksaan milik suatu run. |
| `flags` | Menyimpan temuan pemeriksaan yang terkait dengan rekaman penerbangan. |
| `nationality_entries` | Menyimpan rincian jumlah penumpang per kebangsaan yang terkait dengan rekaman penerbangan. |
| `summaries` | Menyimpan ringkasan hasil milik suatu run untuk kebutuhan dashboard. |

Skema dan hubungan tabel ada di [`backend/src/db/schema.sql`](../backend/src/db/schema.sql). Trace JSONL mencatat tindakan ETL untuk diagnosis, bukan sumber dashboard. Dashboard tidak memakai file JSON, snapshot, data contoh, atau cache hasil.

### Kolom identitas dan pemilik hasil

`runs` memiliki tiga kolom tambahan. Semuanya boleh `NULL`.

| Kolom | Tipe | Arti |
| --- | --- | --- |
| `input_digest` | `BINARY(32)` | SHA-256 dari nilai JSON sumber yang sudah diurai. Urutan key dan spasi tidak mengubah digest. Urutan array, duplikat, tipe nilai, dan semua field sumber tetap dihitung. |
| `processing_digest` | `BINARY(32)` | SHA-256 dari manifest logika hasil. Manifest itu memuat hash file ETL, versi Python, versi paket, versi skema, nama kolom, aturan, dan pemetaan kebangsaan manual. |
| `result_run_id` | `CHAR(36)` | Rujukan ke run pemilik payload. `NULL` berarti run ini memiliki payloadnya sendiri. |

Index `ix_runs_result_run_id` mempercepat pencarian pemilik. Check constraint `ck_run_result_not_self` melarang run menunjuk dirinya sendiri. Foreign key `fk_run_result_owner` mengaitkan kolom itu ke `runs.run_id`.

Worker hanya memakai ulang hasil yang lengkap, pada bulan dan versi skema yang sama, dengan kedua digest yang cocok, dan dengan `result_run_id IS NULL`. Worker tetap membuat row `runs` baru dengan UUID baru. Row baru menunjuk pemilik payload melalui `result_run_id`. API baca menerima UUID baru, mencari pemilik, lalu membaca empat tabel hasil. Semua row, status, waktu, dan riwayat run tetap tersimpan.

Run lama tidak memiliki digest. Sistem tidak menebak digest dari hasil lama dan tidak memakai run lama untuk jalur penggunaan ulang. Migrasi menambah kolom, tetapi tidak mengisi nilai lama.

## 5. C3: Komponen worker ETL

Worker mengoordinasikan pemeriksaan bulanan dari pengambilan data sampai penerbitan hasil. Komponen dikelompokkan menurut tanggung jawab. Kode saat ini menjadi dasar rancangan worker. Rincian layanan HUBNET asli belum diverifikasi.

```mermaid
flowchart TB
%%{init: {"flowchart": {"nodeSpacing": 36, "rankSpacing": 64, "curve": "linear"}, "themeVariables": {"fontSize": "20px"}}}%%
    cli["Container: CLI pemicu / layanan pemicu ETL"]
    hubnet["External System: HUBNET asli"]
    mysql[("Container: MySQL 8.4 LTS")]
    subgraph worker["Container: Worker ETL | Python"]
        direction TB
        control["Component: Koordinator run<br/>worker.py<br/>Mengatur bulan, lock, run, urutan, dan hasil eksekusi"]
        ingest["Component: Pengambil dan penormal sumber<br/>ingest/hubnet_client.py, ingest/file_loader.py<br/>Mengambil bulanan dan menyiapkan bentuk data"]
        fingerprint["Component: Sidik jari hasil<br/>fingerprints.py<br/>Digest masukan dan digest logika"]
        checks["Component: Pemeriksaan rekaman<br/>pipeline/rows.py dan domain/<br/>Aturan, dua penanda, serta duplikat"]
        report["Component: Penyusun ringkasan<br/>pipeline/reports.py dan domain/scorecard.py<br/>Skor, agregasi, dan hasil untuk dashboard"]
        publish["Component: Penerbit hasil<br/>db/write.py<br/>Menyimpan, memakai ulang, atau mengganti versi"]
        trace["Component: Pencatat tindakan ETL<br/>etl_trace.py<br/>Merekam waktu tindakan ke artefak JSONL worker"]
        control ~~~ fingerprint ~~~ ingest ~~~ checks ~~~ report ~~~ publish ~~~ trace
    end
    cli -->|"Memulai CLI untuk bulan yang dipilih"| control
    control -->|"Meminta digest logika. Panggilan Python"| fingerprint
    control -->|"Meminta sumber bulan dan normalisasi. Panggilan Python"| ingest
    ingest -->|"Meminta data bulanan melalui HTTP. Rincian layanan perlu diperiksa"| hubnet
    control -->|"Meminta pencarian hasil lengkap dengan digest sama"| publish
    control -->|"Mengirim data ternormalisasi untuk diperiksa. Panggilan Python"| checks
    control -->|"Mengirim hasil pemeriksaan untuk diringkas. Panggilan Python"| report
    control -->|"Meminta penyimpanan status dan penerbitan hasil. Panggilan Python"| publish
    publish -->|"Koneksi MySQL: tulis, rekonsiliasi, dan terbitkan satu versi"| mysql
    publish -->|"Koneksi MySQL: catat rujukan pemilik payload"| mysql
    control -->|"Mencatat durasi dan hasil tindakan ETL"| trace
```

### Kode saat ini dan peran komponen

| Komponen | Kode yang tersedia | Peran dalam target |
| --- | --- | --- |
| Koordinator pemeriksaan | [`worker.py`](../backend/src/worker.py), fungsi `run(month, ...)` dan CLI `_main`. | Menerima satu bulan dan `run_id` opsional, mengambil lock MySQL, membuat row run, lalu memanggil tahap ETL berurutan. Layanan pemicu ETL memulai CLI ini. |
| Pengambil dan penyiap data | [`ingest/hubnet_client.py`](../backend/src/ingest/hubnet_client.py), [`ingest/file_loader.py`](../backend/src/ingest/file_loader.py). | Mengambil respons bulanan melalui HTTP, menata nama dan tipe kolom, lalu memastikan data dapat diperiksa. `file_loader.py` menyiapkan respons. Target tidak membaca file ekspor lokal. |
| Sidik jari hasil | [`fingerprints.py`](../backend/src/fingerprints.py). | Menghitung digest masukan setelah parsing dan digest logika hasil dari daftar file, versi runtime, dan input semantik yang eksplisit. |
| Pemeriksa baris | [`pipeline/rows.py`](../backend/src/pipeline/rows.py), [`domain/spec_rules.py`](../backend/src/domain/spec_rules.py), [`domain/labels.py`](../backend/src/domain/labels.py). | Menghasilkan penanda Kelengkapan dan Isi. Duplikat dihitung terpisah. Baris Tidak Lengkap tidak mendapat label Isi Valid. |
| Penyusun ringkasan | [`pipeline/reports.py`](../backend/src/pipeline/reports.py), [`domain/scorecard.py`](../backend/src/domain/scorecard.py). | Menyusun skor, metrik, temuan, dan ringkasan untuk dashboard dengan aturan yang sudah ditetapkan. |
| Penerbit hasil | [`db/write.py`](../backend/src/db/write.py). | Mencari hasil lengkap dengan digest sama, menulis hasil ke MySQL dalam batch, memeriksa jumlah, lalu menerbitkan versi secara utuh atau mencatat rujukan pemilik. |
| Pencatat tindakan | [`etl_trace.py`](../backend/src/etl_trace.py), [`docs/runbook.md`](runbook.md). | Mencatat durasi dan hasil tindakan ETL ke trace JSONL. Trace tidak dibaca dashboard. |

Komponen worker saling memanggil di dalam proses Python. Kode memakai pandas dan pycountry. Adapter pengembangan memakai HTTPX, mengirim HTTP POST dengan Basic Auth dan bulan. Perlu memeriksa apakah HUBNET asli menerima metode, alamat, autentikasi, dan bentuk data yang sama.

### Urutan keputusan penggunaan ulang

1. Worker mencatat `processing_digest` sebelum mengambil data.
2. Worker mengambil data, lalu mencatat `input_digest`.
3. Worker mencari run berhasil pada bulan dan versi skema yang sama dengan kedua digest yang cocok dan `result_run_id IS NULL`.
4. Jika hasil ditemukan dan lengkap, worker memanggil `publish_reference`. Worker tidak memeriksa ulang baris.
5. Jika hasil tidak ditemukan, worker menormalkan data, memeriksa baris, menyusun laporan, lalu memanggil `publish`.

Pencarian memakai lock worker yang sama. Penerbitan rujukan memeriksa jumlah baris `flights` dan keberadaan ringkasan `global` sebelum menulis. Jika satu pemeriksaan gagal, worker tidak menulis rujukan.

## 6. C3: API baca, penyaji halaman, dan layanan pemicu ETL

API baca meneruskan permintaan dashboard ke pembaca MySQL. Penyaji berkas statis mengirim halaman dari proses lain. Layanan pemicu ETL menerima perintah privat, memeriksa token, dan memulai worker. Setelah halaman dimuat, JavaScript berjalan di browser. Pembacaan memakai bulan dan versi yang sama untuk ringkasan dan detail.

```mermaid
flowchart TB
%%{init: {"flowchart": {"nodeSpacing": 36, "rankSpacing": 64, "curve": "linear"}, "themeVariables": {"fontSize": "20px"}}}%%
    browser["Container: Dashboard di browser<br/>Mempertahankan month dan run_id"]
    static["Container: Penyaji berkas frontend<br/>Server statis"]
    mysql[("Container: MySQL 8.4 LTS")]
    subgraph api["Container: API baca | FastAPI/Uvicorn"]
        direction TB
        routes["Component: Rute pembacaan HTTP<br/>api/app.py<br/>Katalog bulan, ringkasan, temuan, detail, status"]
        service["Component: Pengolah permintaan laporan<br/>services/report_service.py<br/>Memilih data ringkasan untuk rute"]
        read["Component: Pembaca hasil terbit<br/>db/read.py<br/>Memilih versi, menelusuri pemilik, membaca MySQL"]
    end
    browser -->|"HTTP GET: meminta berkas halaman"| static
    browser -->|"HTTP GET /api/*: bulan, run_id, dan filter"| routes
    routes -->|"Panggilan Python: permintaan laporan"| service
    routes -->|"Panggilan Python: pembacaan langsung sesuai rute"| read
    service -->|"Panggilan Python: membaca laporan tersimpan"| read
    read -->|"Koneksi MySQL: SELECT versi, pemilik, dan hasil"| mysql
```

Kode saat ini ada di [`api/app.py`](../backend/src/api/app.py), [`services/report_service.py`](../backend/src/services/report_service.py), [`db/read.py`](../backend/src/db/read.py), dan [`frontend/assets/js/app.js`](../frontend/assets/js/app.js). API baca hanya menyajikan JSON. Permintaan ke akar API memberi 404.

```mermaid
flowchart TB
    cli["Container: CLI pemicu<br/>trigger_etl.py"]
    operator["Person: Operator sistem"]
    api["Container: API baca<br/>Hanya mode simulasi"]
    mysql[("Container: MySQL 8.4 LTS")]
    worker["Container: Worker ETL<br/>worker.py"]
    subgraph etl["Container: Layanan pemicu ETL | FastAPI/Uvicorn"]
        direction TB
        auth["Component: Pemeriksa token<br/>api/etl_app.py::_authenticate<br/>Bearer token dari konfigurasi"]
        start["Component: Rute mulai run<br/>POST /runs<br/>Memeriksa bulan dan run_id"]
        status["Component: Rute status run<br/>GET /runs/{run_id}<br/>Membaca status tepat satu run"]
        spawn["Component: Peluncur worker<br/>api/etl_app.py::_spawn_worker<br/>Menjalankan worker"]
    end
    operator -->|"Menjalankan perintah bulan"| cli
    cli -->|"HTTP POST /runs dengan Bearer token"| auth
    cli -->|"HTTP GET /runs/{run_id} dengan Bearer token"| auth
    api -.->|"HTTP POST /api/runs saat mode simulasi"| auth
    auth -->|"Token sah"| start
    auth -->|"Token sah"| status
    start -->|"Memulai worker"| spawn
    spawn -->|"python worker.py --month --hubnet --run-id"| worker
    start -->|"Membaca dan menulis status run"| mysql
    status -->|"SELECT status dari runs"| mysql
    worker -->|"Menulis hasil"| mysql
```

Layanan pemicu ETL memakai lock worker yang sama dengan worker. Saat layanan mulai, fungsi `_recover_all_if_idle` menandai row `running` yang tidak memiliki worker hanya jika lock tersedia. Saat satu proses worker selesai, `_recover_interrupted_if_idle` melakukan pemeriksaan yang sama.

Urutan pembacaan yang dipertahankan ada di bawah ini.

1. Browser meminta `GET /api/months` untuk mengetahui bulan hasil yang tersedia.
2. Browser meminta satu `GET /api/overview` untuk bulan terpilih. Respons memberi identitas run.
3. Browser mempertahankan pasangan `month` dan `run_id` pada permintaan lanjutan yang membaca hasil, termasuk filter, temuan, dan detail.
4. API membaca run yang sesuai. Versi `superseded`, yaitu versi terbit lama yang sudah digantikan, tetap dapat dibaca dengan `run_id` dan bulan yang cocok.
5. Jika `run_id` menunjuk pemilik payload, API membaca empat tabel hasil milik pemilik itu. Respons tetap membawa `run_id` yang diminta, bukan `run_id` pemilik.

Pengikatan ke `run_id` menjaga satu tampilan tetap membaca versi yang sama saat worker menerbitkan hasil baru. Cara halaman yang sudah terbuka beralih ke versi terbaru belum diputuskan. Dokumen ini tidak menambahkan polling atau cache.

## 7. C4 Code: fungsi utama

Diagram berikut mengikuti fungsi yang benar-benar ada di kode. Label menyebut tanggung jawab dalam bahasa sehari-hari, lalu nama fungsi atau berkas. Panah “memanggil” menunjukkan panggilan fungsi. Panah “mengembalikan” menunjukkan hasilnya. Hubungan penjadwal ke CLI adalah rancangan target, bukan perilaku kode yang sudah diterapkan sepenuhnya.

### 7.1 Worker: menerima bulan dan mengambil data

Layanan pemicu ETL menjalankan perintah worker untuk satu bulan dan satu `run_id`. `main` membuka trace, lalu `_main` menyiapkan loader HUBNET dan memberikannya ke `run`. Worker meminta data bulanan, menata kolom, lalu memastikan datanya siap diperiksa. HTTP gagal, JSON kosong atau rusak, atau tanggal tidak dapat dibaca akan menggagalkan pemeriksaan.

```mermaid
flowchart TB
%%{init: {"flowchart": {"nodeSpacing": 100, "rankSpacing": 120, "curve": "linear"}}}%%
    etl["Memulai pemeriksaan bulanan<br/>Layanan pemicu ETL"]
    main["Membuka catatan ETL dan menjalankan worker<br/>backend/src/worker.py<br/>::main"]
    entry["Membaca --month, --hubnet, --run-id<br/>backend/src/worker.py<br/>::_main"]
    run["Mengatur satu pemeriksaan<br/>backend/src/worker.py<br/>::run"]
    load["Mengambil dan menyiapkan data bulan<br/>backend/src/worker.py<br/>::load_records, ::normalize_records"]
    client["Meminta array JSON bulanan<br/>backend/src/ingest/<br/>hubnet_client.py::<br/>fetch_month"]
    hubnet["Sumber penerbangan<br/>HUBNET asli. Rincian layanan perlu diperiksa"]
    normalize["Menata nama kolom dan tipe<br/>backend/src/ingest/<br/>file_loader.py::<br/>normalize"]
    ready["Memastikan data dapat diperiksa<br/>backend/src/ingest/<br/>file_loader.py::<br/>periksa_siap_diperiksa"]
    frame["DataFrame siap diperiksa"]
    etl -->|"Memulai worker.py<br/>--month YYYY-MM --hubnet --run-id UUID"| main
    main -->|"Memanggil"| entry
    entry -->|"Memberikan loader dan run_id"| run
    run -->|"Memanggil load_records()"| load
    load -->|"Memanggil"| client
    client -->|"HTTP POST pada adapter saat ini. Kirim bulan"| hubnet
    client -->|"Mengembalikan<br/>records"| load
    load -->|"Memanggil"| normalize
    normalize -->|"Mengembalikan<br/>frame"| load
    load -->|"Memanggil"| ready
    ready -->|"Mengembalikan<br/>frame siap"| load
    load -->|"Mengembalikan<br/>frame"| run
    frame -->|"Diterima oleh run untuk pemeriksaan"| run
```

Kode memakai HTTPX untuk mengirim permintaan bulanan. Metode dan alamat pada adapter saat ini belum membuktikan bahwa HUBNET asli menerima permintaan yang sama. Sumber `--file` masih tersedia untuk pengembangan, tetapi bukan jalur target.

### 7.2 Worker: menghitung digest dan memeriksa baris

Setelah loader mengembalikan tabel, `run` menghitung digest logika sebelum mengambil data, lalu menghitung digest masukan setelah parsing. Worker mencari hasil yang dapat dipakai ulang. Jika tidak ada, `rows.build` membuat flag aturan, label Kelengkapan dan Isi, serta penanda duplikat. `reports.build` lalu menghitung skor, temuan, tren, dan insight.

```mermaid
flowchart TB
%%{init: {"flowchart": {"nodeSpacing": 120, "rankSpacing": 140, "curve": "linear"}}}%%
    run["Mengatur urutan pemeriksaan<br/>backend/src/worker.py::run"]
    process["Menghitung digest logika hasil<br/>backend/src/fingerprints.py::<br/>processing_digest"]
    saveProcess["Menyimpan processing_digest<br/>backend/src/db/write.py::<br/>set_run_digests"]
    frame["Tabel bulanan yang sudah disiapkan"]
    input["Menghitung digest masukan<br/>backend/src/fingerprints.py::<br/>input_digest"]
    saveInput["Menyimpan input_digest<br/>backend/src/db/write.py::<br/>set_run_digests"]
    lookup["Mencari hasil lengkap dengan digest sama<br/>backend/src/db/write.py::<br/>find_reusable_result"]
    reuse{"Hasil lengkap ditemukan?"}
    reference["Menerbitkan rujukan pemilik payload<br/>backend/src/db/write.py::<br/>publish_reference"]
    validate["Memeriksa bulan data<br/>backend/src/db/write.py::validate_month"]
    rows["Membangun CheckedRows<br/>backend/src/pipeline/rows.py::build"]
    rules["Memeriksa aturan dan rincian kebangsaan<br/>backend/src/domain/spec_rules.py::evaluate"]
    labels["Menetapkan dua penanda<br/>backend/src/domain/labels.py::classify"]
    duplicates["Menandai duplikat<br/>backend/src/domain/labels.py::duplicate_mask"]
    checked["CheckedRows: frame, flags, nationalities"]
    reports["Menyusun laporan<br/>backend/src/pipeline/reports.py::build"]
    score["Menghitung scorecard dan metrik<br/>backend/src/domain/scorecard.py::build,<br/>global_metrics, daily,<br/>daily_by_airline"]
    findings["Menyusun temuan dan baris Valid<br/>backend/src/domain/findings.py::build,<br/>build_valid"]
    insights["Menyusun insight<br/>backend/src/domain/insights.py::build"]
    report["Laporan lengkap untuk penerbit MySQL"]
    run -->|"Sebelum mengambil data"| process
    process -->|"Hasil digest"| saveProcess
    frame -->|"Setelah parsing"| input
    input -->|"Hasil digest"| saveInput
    saveInput -->|"Memanggil"| lookup
    lookup -->|"Mengembalikan kandidat"| reuse
    reuse -->|"Ya: lewati pemeriksaan"| reference
    reuse -->|"Tidak"| validate
    validate -->|"Bulan sesuai"| rows
    frame -->|"Masukan"| rows
    rows -->|"Masukan: frame"| rules
    rules -->|"Hasil: flags + nationalities"| rows
    rows -->|"Masukan: flags"| labels
    labels -->|"Hasil: flags berlabel"| rows
    rows -->|"Masukan: frame"| duplicates
    duplicates -->|"Hasil: mask DUP"| rows
    rows -->|"Mengembalikan"| checked
    checked -->|"Masukan"| reports
    run -->|"Memanggil"| reports
    reports -->|"Memanggil"| score
    reports -->|"Memanggil"| findings
    reports -->|"Memanggil"| insights
    score -->|"Hasil metrik"| reports
    findings -->|"Hasil temuan dan baris bersih"| reports
    insights -->|"Hasil insight"| reports
    reports -->|"Mengembalikan"| report
```

`reports.build` juga menyusun KPI dan stempel isi sumber. Jika aturan atau penghitungan gagal, `run` tidak memanggil penerbit hasil. Nama fungsi pada diagram merujuk ke modul kode yang ditautkan pada tabel komponen worker.

### 7.3 Worker: menerbitkan versi MySQL atau rujukan hasil

`run` mengunci satu worker, menandai run, dan memperbarui tahap kemajuan. `publish` menulis baris dan ringkasan dalam satu transaksi MySQL, lalu mengganti versi aktif setelah jumlahnya cocok. `publish_reference` mencatat rujukan ke pemilik payload tanpa menulis ulang baris hasil. `COMMIT` mengesahkan seluruh perubahan. Jika terjadi kesalahan sebelum `COMMIT`, `ROLLBACK` membatalkan perubahan. Versi lama tetap aktif.

```mermaid
flowchart LR
    run["Mengatur run dan menangani galat<br/>backend/src/worker.py::run"]
    lock["Mengunci satu worker<br/>backend/src/db/write.py::worker_lock"]
    recover["Menandai run terputus<br/>backend/src/db/write.py::recover_interrupted"]
    start["Membuat run_id berstatus running<br/>backend/src/db/write.py::start_run"]
    notify["Meneruskan tahap melalui fungsi lokal notify(phase, pct)<br/>backend/src/worker.py::run"]
    progress["Menyimpan tahap dan kemajuan<br/>backend/src/db/write.py::progress"]
    publish["Menyiapkan penerbitan hasil penuh<br/>backend/src/db/write.py::publish"]
    reference["Menyiapkan penerbitan rujukan<br/>backend/src/db/write.py::publish_reference"]
    assertLock["Memastikan lock masih aktif<br/>backend/src/db/write.py::assert_lock"]
    validMonth["Memastikan data sesuai bulan run<br/>backend/src/db/write.py::validate_month"]
    payload["Menyusun payload tabel<br/>backend/src/db/write.py::payloads"]
    rows[("MySQL: runs, flights, flags, nationality_entries, summaries")]
    commit["Mengesahkan semua penulisan<br/>conn.commit()"]
    rollback["Membatalkan penulisan yang belum disahkan<br/>conn.rollback()"]
    failed["Menandai run gagal<br/>backend/src/db/write.py::fail_run"]
    run -->|"Memasuki konteks lock"| lock
    lock -->|"Memegang GET_LOCK selama run"| run
    run -->|"Di dalam lock memulihkan run terputus"| recover
    run -->|"Di dalam lock membuat run baru"| start
    start -->|"Menyimpan identitas run"| rows
    run -->|"Memanggil di awal/simpan dan memberikan ke rows.build/reports.build"| notify
    notify -->|"Memanggil"| progress
    progress -->|"UPDATE runs"| rows
    run -->|"Setelah laporan selesai memanggil"| publish
    run -->|"Jika hasil identik ditemukan memanggil"| reference
    publish -->|"Memanggil sebelum menulis"| assertLock
    publish -->|"Memeriksa frame sebelum menulis"| validMonth
    publish -->|"Menyusun payload"| payload
    payload -->|"Mengembalikan kelompok baris dan ringkasan"| publish
    publish -->|"INSERT batch, rekonsiliasi, ganti status versi"| rows
    reference -->|"Memeriksa pemilik, jumlah baris, dan ringkasan global"| rows
    publish -->|"Berhasil"| commit
    reference -->|"Berhasil"| commit
    commit -->|"Versi baru menjadi published"| rows
    publish -->|"Gagal"| rollback
    reference -->|"Gagal"| rollback
    rollback -->|"Meneruskan galat ke run"| run
    run -->|"Jika run sudah dibuat dan tahap berikutnya gagal"| failed
    failed -->|"Memperbarui status run"| rows
```

Jika koneksi putus saat `COMMIT`, pemanggil belum tahu apakah MySQL menyelesaikan penulisan. Periksa `run_id` sebelum mencoba ulang. Kode penerbitan dan skema ada di [`db/write.py`](../backend/src/db/write.py) dan [`schema.sql`](../backend/src/db/schema.sql).

### 7.4 Worker: mencatat waktu tindakan

`main` membuka file trace untuk satu proses worker dan menjalankan `_main` di dalam konteks itu. Fungsi yang memakai `@action` atau `span()` mencatat waktu, hasil, dan galat ke trace aktif. Saat proses selesai, `Trace` menulis ringkasan akhir dan menutup file.

```mermaid
flowchart LR
    main["Membuka dan menutup sesi trace<br/>backend/src/worker.py::main"]
    enter["Membuat file JSONL dan menetapkan trace aktif<br/>backend/src/etl_trace.py::Trace.__enter__"]
    cli["Menjalankan CLI di dalam trace<br/>backend/src/worker.py::_main"]
    action["Membungkus fungsi instrumentasi<br/>backend/src/etl_trace.py::action"]
    span["Mengukur satu tindakan<br/>backend/src/etl_trace.py::span"]
    current["Mendapatkan trace aktif<br/>backend/src/etl_trace.py::current"]
    emit["Menulis satu catatan JSON<br/>backend/src/etl_trace.py::Trace.emit"]
    exit["Menulis ringkasan dan menutup file<br/>backend/src/etl_trace.py::Trace.__exit__"]
    file[("backend/results/etl-traces/*.jsonl")]
    main -->|"Membuka konteks"| enter
    main -->|"Memanggil di dalam konteks"| cli
    action -->|"Membuka rentang waktu"| span
    span -->|"Mencari trace aktif"| current
    current -->|"Mengembalikan konteks Trace"| span
    span -->|"Menulis saat tindakan berakhir"| emit
    enter -->|"Membuat file"| file
    emit -->|"Menambah satu baris"| file
    main -->|"Keluar dari konteks"| exit
    exit -->|"Menambah ringkasan lalu menutup"| file
```

Trace menyimpan catatan diagnostik, bukan hasil dashboard. Jalur dan masa simpan trace pada server produksi belum diputuskan.

### 7.5 API baca: memilih bulan dan membaca ringkasan

API baca menangani permintaan baca dari browser. `loadData` meminta daftar bulan, lalu mengambil overview untuk satu bulan. Setelah itu, `versionQuery` menyertakan `month` dan `run_id` pada permintaan lanjutan. Rute KPI, metrik, tren, harian, scorecard, dan insight memakai layanan laporan sebelum membaca tabel `summaries`.

```mermaid
flowchart TB
    browser["Browser dashboard"]
    loadData["Memuat halaman dan overview<br/>frontend/assets/js/app.js::<br/>loadData"]
    version["Menyusun month dan run_id<br/>frontend/assets/js/app.js::<br/>versionQuery"]
    monthsRoute["GET /api/months<br/>backend/src/api/app.py::<br/>months"]
    monthsRead["Memilih bulan published<br/>backend/src/db/read.py::<br/>months"]
    overviewRoute["GET /api/overview<br/>backend/src/api/app.py::<br/>overview"]
    overviewRead["Menyusun overview terpilih<br/>backend/src/db/read.py::<br/>overview"]
    reports["Membaca scope ringkasan<br/>backend/src/db/read.py::<br/>summary_report"]
    selectRun["Memilih run dan menelusuri pemilik<br/>backend/src/db/read.py::<br/>_select_run"]
    summaryRoutes["GET /api/kpis, /api/metrics,<br/>/api/trends, /api/daily,<br/>/api/scorecard, /api/insights<br/>backend/src/api/app.py::<br/>kpis, metrics, trends,<br/>daily, scorecard, insights"]
    service["Menyiapkan laporan sesuai rute<br/>backend/src/services/report_service.py::<br/>kpis, metrics, trends,<br/>daily_by_airline, scorecard,<br/>insights, _latest"]
    mysql[("MySQL: runs dan summaries")]
    browser -->|"Memanggil saat buka"| loadData
    loadData -->|"HTTP GET"| monthsRoute
    monthsRoute -->|"Memanggil"| monthsRead
    monthsRead -->|"SELECT bulan terbit"| mysql
    loadData -->|"HTTP GET dengan month"| overviewRoute
    overviewRoute -->|"Memanggil langsung"| overviewRead
    overviewRead -->|"Memanggil"| reports
    browser -->|"Permintaan ringkasan<br/>setelah overview"| version
    version -->|"Menambahkan month dan run_id"| summaryRoutes
    summaryRoutes -->|"Memanggil"| service
    service -->|"Memanggil _latest lalu summary_report"| reports
    reports -->|"Memanggil"| selectRun
    selectRun -->|"Memilih versi dan pemilik. summary_report membaca scope"| mysql
```

`_select_run` menerima run berstatus `published`. Jika browser mengirim `run_id` yang lama bersama bulan yang sesuai, fungsi itu juga menerima `superseded`. Jika row menunjuk pemilik payload, fungsi itu memeriksa bulan, versi skema, status pemilik, dan bahwa pemilik tidak menunjuk run lain. Metadata internal pemilik dibuang oleh `_public_meta` sebelum respons dikirim. Koneksi browser ke API memakai HTTP. API membaca MySQL melalui `db.read`.

### 7.6 Layanan pemicu ETL: menerima perintah dan memulai worker

Layanan pemicu ETL hanya menerima permintaan bertoken. `start_run` memeriksa bulan dan `run_id`, lalu memeriksa row yang sudah ada. `_spawn_worker` menjalankan `worker.py` sebagai proses terpisah dan menunggu baris konfirmasi. `get_run` membaca status tepat satu run.

```mermaid
flowchart TB
    cli["CLI pemicu<br/>trigger_etl.py"]
    operator["Operator sistem"]
    auth["Memeriksa Bearer token<br/>backend/src/api/etl_app.py::<br/>_authenticate"]
    startRoute["POST /runs<br/>backend/src/api/etl_app.py::<br/>start_run"]
    statusRoute["GET /runs/{run_id}<br/>backend/src/api/etl_app.py::<br/>get_run"]
    existing["Membaca row run yang ada<br/>backend/src/db/read.py::<br/>run_status"]
    spawn["Menjalankan worker<br/>backend/src/api/etl_app.py::<br/>_spawn_worker"]
    wait["Menunggu konfirmasi worker<br/>Batas ETL_START_TIMEOUT_SECONDS"]
    answer["Menjawab 202 atau 200<br/>beserta status run"]
    worker["Worker ETL<br/>backend/src/worker.py"]
    mysql[("MySQL: runs")]
    operator -->|"Menjalankan perintah bulan"| cli
    cli -->|"HTTP POST dengan token"| auth
    cli -->|"HTTP GET dengan token"| auth
    auth -->|"Token sah"| startRoute
    auth -->|"Token sah"| statusRoute
    startRoute -->|"Memanggil"| existing
    startRoute -->|"Memanggil"| spawn
    spawn -->|"Memulai proses"| worker
    spawn -->|"Memanggil"| wait
    wait -->|"Membaca status"| existing
    existing -->|"SELECT status dari runs"| mysql
    startRoute -->|"Mengembalikan"| answer
    statusRoute -->|"Mengembalikan"| answer
```

`POST /runs` menjawab 202 hanya setelah lock worker diperoleh dan row `running` tersimpan. Jika run sudah selesai, layanan menjawab 200 dengan status akhir. Jika `run_id` sudah dipakai untuk bulan lain, layanan menjawab 409. Jika worker lain memegang lock, layanan menjawab 409 dan `run_id` baru tidak memiliki row. Jika worker tidak mengonfirmasi dalam batas waktu, layanan menjawab 504 dan pemanggil harus memeriksa `run_id`.

CLI `trigger_etl.py` mengulang `POST` dengan UUID yang sama bila jawaban hilang. CLI tidak membuat UUID baru. CLI berhenti dengan kode 0 hanya untuk status `published` atau `superseded`.

### 7.7 API baca: membaca temuan, detail, dan status run

Permintaan temuan meneruskan filter, pencarian, dan batas halaman ke MySQL. Permintaan detail mengambil satu baris dari versi yang sama. Status run dibaca terpisah dari tabel `runs`. Jalur target hanya memakai rute GET. Rute POST saat ini hanya meneruskan pemicu simulasi.

```mermaid
flowchart TB
    browser["Browser dashboard<br/>Mengirim month dan run_id"]
    findingsRoute["GET /api/findings<br/>backend/src/api/app.py::<br/>findings"]
    findingsService["Meneruskan filter temuan<br/>backend/src/services/<br/>report_service.py::<br/>findings"]
    findingsRead["Memfilter dan membatasi halaman<br/>backend/src/db/<br/>read.py::<br/>findings"]
    flightRoute["GET /api/flights/{row_no}<br/>backend/src/api/app.py::<br/>flight"]
    flightRead["Membaca satu detail<br/>backend/src/db/<br/>read.py::<br/>flight"]
    statusRoute["GET /api/runs/status<br/>backend/src/api/app.py::<br/>run_status"]
    statusRead["Membaca status run terbaru<br/>backend/src/db/<br/>read.py::<br/>run_status"]
    selectRun["Memeriksa month, run_id,<br/>dan pemilik payload<br/>backend/src/db/<br/>read.py::<br/>_select_run"]
    mysql[("MySQL: runs, flights, dan summaries")]
    browser -->|"HTTP GET dengan versi terpilih"| findingsRoute
    findingsRoute -->|"Memanggil"| findingsService
    findingsService -->|"Memanggil"| findingsRead
    browser -->|"HTTP GET dengan month, run_id, row_no"| flightRoute
    flightRoute -->|"Memanggil langsung"| flightRead
    browser -->|"HTTP GET status bulan"| statusRoute
    statusRoute -->|"Memanggil langsung"| statusRead
    findingsRead -->|"Memilih versi dan pemilik"| selectRun
    flightRead -->|"Memilih versi dan pemilik"| selectRun
    selectRun -->|"Mencari run yang cocok"| mysql
    findingsRead -->|"COUNT, filter, urut,<br/>halaman pada flights"| mysql
    flightRead -->|"SELECT row_result<br/>satu baris"| mysql
    statusRead -->|"SELECT status dari runs"| mysql
```

Jika `run_id` tidak cocok dengan bulan, API menolak permintaan. Jika rujukan pemilik tidak sah, API menolak permintaan. Jika filter temuan tidak cocok dengan baris, API mengembalikan halaman kosong dan total nol. Jika `row_no` detail tidak ditemukan pada versi terpilih, API mengembalikan 404. Kegagalan MySQL tidak diganti dengan file atau angka contoh.

## 8. Perilaku gagal dan pembuktian target

MySQL memisahkan penulisan ETL dari pembacaan dashboard. Worker menyiapkan hasil baru lalu menerbitkannya secara utuh. Perintah `COMMIT` mengesahkan semua perubahan. Jika penulisan gagal sebelum `COMMIT`, MySQL membatalkan perubahan dan mempertahankan versi terbit lama. Jika sambungan terputus saat `COMMIT`, hasil belum pasti. Periksa `run_id`.

| Skenario | Perilaku atau bukti yang dibutuhkan |
| --- | --- |
| HUBNET gagal atau data belum siap diperiksa | Worker tidak menerbitkan hasil sebagian. Kebijakan coba ulang, batas waktu, dan kelengkapan data sumber perlu diperiksa. |
| Layanan pemicu ETL tidak dapat dihubungi | CLI berhenti dengan kode bukan nol. Tidak ada row run baru. Periksa `ETL_BASE_URL`, proses port 8001, dan token. |
| Token salah atau kosong | Layanan menjawab 401. Jika token belum dikonfigurasi, layanan menjawab 503. CLI tidak membuat run. |
| Worker lain memegang lock | Layanan menjawab 409 dan `run_id` baru tidak memiliki row. Tunggu run yang berjalan. Jangan membuat UUID baru secara buta. |
| Worker tidak mengonfirmasi dalam batas waktu | Layanan menjawab 504. Periksa `run_id` sebelum mencoba ulang. Worker tidak dibatalkan oleh batas waktu itu. |
| Penulisan gagal sebelum `COMMIT` | MySQL membatalkan perubahan yang belum disahkan. Versi lama tetap tersedia. Dasar: [`db/write.py`](../backend/src/db/write.py). |
| Sambungan putus saat `COMMIT` | Periksa status dengan `run_id`. Jangan menebak apakah hasil sudah terbit. |
| Digest cocok tetapi hasil pemilik tidak lengkap | `publish_reference` menolak rujukan. Worker menandai run gagal. Tidak ada rujukan yang diterbitkan. |
| Digest tidak cocok | Worker memeriksa ulang seluruh data dan menerbitkan hasil penuh. Tidak ada penggunaan ulang. |
| Worker menerbitkan versi saat pengguna membaca | Pasangan `month` dan `run_id` menjaga permintaan tetap membaca versi yang sama. Versi lama tidak dihapus. |
| Belum ada hasil untuk bulan yang dipilih | API dan dashboard menampilkan keadaan belum tersedia. Jangan membuat data contoh atau membaca snapshot. |
| Penjadwal memulai dua pekerjaan bersamaan | Uji lock MySQL, pemilihan bulan, dan status run pada penjadwal serta mesin target. Diagram saja tidak membuktikan perilaku ini. |
| Container dimulai ulang | Hasil MySQL dan trace yang dibutuhkan harus tetap ada. Cara menyimpan data persisten belum diputuskan. |

Verifikasi harus mencakup jalur HUBNET melalui HTTP, worker, MySQL, API baca, dan browser. Fake HUBNET hanya menguji jalur pengembangan. Ia tidak memverifikasi layanan HUBNET asli. Untuk sasaran kurang dari 10 detik, jalankan ETL dan pengguna bersamaan. Catat mesin, jumlah pengguna, ukuran data uji, awal dan akhir pengukuran, durasi, kegagalan, serta konsistensi versi. Beri label data uji. Jangan sebut sebagai kapasitas produksi.

## 9. Hal yang belum diputuskan dan perlu diperiksa

| Status | Hal | Yang perlu dilakukan |
| --- | --- | --- |
| Perlu diperiksa | Layanan HUBNET asli: alamat, metode HTTP, autentikasi, bentuk dan kelengkapan respons, serta aturan kirim ulang. | Cocokkan adapter dengan dokumentasi dan akses resmi. |
| Belum diputuskan | Migrasi schema kerja: kapan menambah kolom digest dan owner pada database kerja. | Ikuti prosedur backup, clone, dan rollback di [runbook](runbook.md). Jangan jalankan worker baru sebelum migrasi selesai. |
| Belum diputuskan | Konsolidasi payload lama: apakah payload identik boleh dihapus setelah perbandingan bertipe. | Tinjau rencana `migrate_results.py` tanpa flag apply, lalu setujui atau tolak penghapusan payload. |
| Belum diputuskan | Penjadwal produksi: produk, interval, zona waktu, bulan yang dipilih, coba ulang, dan pekerjaan yang terlewat. | Minta keputusan pemilik operasi. |
| Belum diputuskan | Host, jaringan, TLS, Docker/container, serta cara penjadwal memanggil CLI. | Tentukan lingkungan penerapan dan batas mesin. |
| Belum diputuskan | Lokasi MySQL, penyimpanan persisten, backup, pemulihan, dan tempat menyimpan trace. | Tentukan pemilik, cara pemulihan, dan masa simpan trace. |
| Belum diputuskan | Siapa yang dapat membaca hasil atau mengelola operasi. | Tentukan hak akses dan pemilik operasi. Dua aktor pada C1 tidak menetapkan model akses. |
| Belum diputuskan | Cara halaman terbuka beralih ke versi terbaru. | Tentukan perilaku saat worker menerbitkan run baru. |
| Direncanakan | Uji sasaran muat kurang dari 10 detik saat ETL dan pengguna berjalan bersamaan. | Sepakati mesin, data uji, jumlah pengguna, dan batas pengukuran. |

Rancangan ini tidak menetapkan antrean pesan, cache, penyedia cloud, atau layanan identitas baru.

## 10. Yang tersedia sekarang dan rancangan target

| Bagian | Kode yang tersedia sekarang | Rancangan target |
| --- | --- | --- |
| Pemicu ETL | CLI `trigger_etl.py` memanggil layanan pemicu ETL bertoken. `POST /api/runs` hanya meneruskan pemicu saat mode simulasi. | Penjadwal memanggil CLI. API baca tidak menjadi pemicu. |
| Sumber HTTP | Fake HUBNET menyajikan file ekspor untuk pengujian pengembangan. | HUBNET asli menjadi sumber luar. Rincian layanan perlu diperiksa. |
| Penyajian halaman | Server berkas statis terpisah mengirim `frontend/`. API baca tidak menyajikan halaman. | Cara penyajian produksi belum diputuskan. API baca tetap hanya JSON. |
| Hasil dan pembacaan | Worker menulis MySQL. API membaca `db/read.py`. Browser memakai bulan dan `run_id`. | Jalur ini dipakai. Penempatan dan uji penerapan masih diperlukan. |
| Penggunaan ulang hasil | Worker memakai digest dan `result_run_id` untuk hasil identik. Schema kerja belum dimigrasi. | Jalur ini dipakai setelah migrasi disetujui dan diuji pada clone. |
| Container dan penjadwal | Penerapan container dan penjadwal produksi belum tersedia. | Docker/container menjadi sasaran. Produk penjadwal dan host belum diputuskan. |

Dokumen ini menjelaskan rancangan target. Kode saat ini belum mencerminkan semua pilihan target.
