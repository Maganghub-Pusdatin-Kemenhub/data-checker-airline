# Arsitektur Target Data Checker Airline dengan C4

Status: rancangan target. Penerapan produksi belum tersedia.

Sistem ini memeriksa mutu data penerbangan per bulan dari HUBNET. ETL, yaitu proses mengambil, menyiapkan, memeriksa, dan menyimpan data, berjalan melalui worker, yaitu program pemeriksa, tanpa menunggu pengguna. Dashboard meminta hasil terbit melalui API, yaitu layanan HTTP yang membaca database MySQL. Pembaca dashboard meninjau hasil; Operator sistem mengelola operasi. Langkah berikutnya adalah menetapkan rincian produksi yang belum diputuskan, lalu menguji ETL dan dashboard secara bersamaan.

## 1. Cakupan target dan status

Dokumen ini mencakup dashboard di browser, layanan FastAPI, worker ETL, MySQL, dan fungsi penjadwalan. HUBNET asli berada di luar batas sistem. Diagram menunjukkan tanggung jawab aplikasi, bukan kepemilikan atau lokasi mesin.

Keputusan untuk rancangan target:

| Bagian | Rancangan target |
| --- | --- |
| Aktor | Pembaca dashboard melihat hasil. Operator sistem mengelola operasi. Jabatan dan hak akses belum ditentukan. |
| Pemrosesan | Penjadwal memulai worker langsung. API hanya membaca hasil terbit. |
| Halaman | FastAPI menyediakan API dan berkas statis. JavaScript berjalan di browser. |
| Penyimpanan | MySQL menyimpan hasil beserta versi run. Versi lama tetap disimpan. |

Tujuan penerapan adalah menjalankan ETL otomatis, memuat dashboard dalam kurang dari 10 detik, dan mengemas aplikasi dengan Docker/container melalui konfigurasi. Kesiapan harus dibuktikan saat ETL dan pengguna berjalan bersamaan. Sasaran 10 detik berasal dari desain sistem; ini belum hasil uji produksi.

| Status | Bagian | Kondisi | Perlu diperiksa |
| --- | --- | --- | --- |
| Sudah ada | Worker dan pipeline | Perintah worker menerima satu bulan, mengambil data melalui HTTP, memeriksa baris, menyusun laporan, menulis MySQL, dan mencatat waktu tindakan ke file JSONL (satu objek JSON per baris). | Adapter pengembangan belum membuktikan rincian layanan HUBNET asli. |
| Sudah ada | API dan halaman | FastAPI membaca MySQL dan menyediakan berkas frontend. Browser mempertahankan `month` dan `run_id`. | `POST /api/runs` masih ada pada kode pengembangan; jalur itu bukan pemicu target. |
| Sudah ada | Penyimpanan | Skema MySQL memakai lima tabel. Worker menerbitkan satu versi utuh per bulan dan mempertahankan versi sebelumnya. | Penyimpanan persisten, cadangan data, dan pemulihan pada lingkungan target. |
| Direncanakan | Otomatisasi | Penjadwal memulai worker langsung. API target hanya membaca hasil terbit. | Produk dan host penjadwal, interval, pemilihan bulan, zona waktu, dan kebijakan coba ulang belum diputuskan. |
| Direncanakan | Penerapan dan uji | Docker/container diatur melalui konfigurasi. Uji melibatkan worker dan pengguna secara bersamaan. | Host, jaringan, penyimpanan persisten, kondisi uji, dan hasil untuk sasaran 10 detik. |
| Belum diputuskan | Operasi produksi | Host, jaringan, hak akses, pemilik operasi, lokasi trace, cadangan data, pemulihan, dan cara halaman berganti ke run terbaru. | Pemilik sistem perlu menetapkan kebijakan operasional. |

Fake HUBNET dan berkas ekspor hanya mendukung pengujian pengembangan. Keduanya bukan elemen arsitektur target. Detail metode, autentikasi, dan respons HUBNET asli perlu diperiksa.

## 2. Cara membaca C4

C4 menjelaskan sistem dari gambaran umum ke bagian yang lebih rinci. C1 menunjukkan aktor dan sistem luar. C2 menunjukkan program yang berjalan dan penyimpanan. C3 mengelompokkan tanggung jawab di dalam worker dan API. C4 Code mengikuti panggilan fungsi utama yang sudah ada. Diagram ini tidak merinci setiap baris kode.

Diagram C1 memakai sintaks C4 Mermaid. Diagram C2, C3, dan C4 Code memakai flowchart Mermaid dengan label C4 yang eksplisit agar tanggung jawab dan hubungan tetap terbaca. **Container C4** berarti program yang berjalan atau penyimpanan data; istilah ini tidak selalu berarti Docker container. Kotak batas menunjukkan tanggung jawab, bukan lokasi mesin. Panah menunjukkan arah interaksi dan menyebutkan protokol bila sudah diketahui. Balasan kembali melalui koneksi yang sama.

## 3. C1: System Context

Pembaca melihat hasil pemeriksaan melalui dashboard. Operator mengelola sistem; cara mengakses fungsi operasi belum diputuskan. HUBNET menyediakan data yang diminta per bulan.

```mermaid
C4Context
title Konteks Data Checker Airline
UpdateLayoutConfig($c4ShapeInRow="2", $c4BoundaryInRow="1")
Person(reader, "Pembaca dashboard", "Meninjau hasil mutu data penerbangan.")
Person(operator, "Operator sistem", "Mengelola operasi; cara akses belum diputuskan.")
System(system, "Data Checker Airline", "Memeriksa data bulanan dan menyajikan hasil terbit.")
System_Ext(hubnet, "HUBNET asli", "Sumber data bulanan; rincian layanan perlu diperiksa.")
Rel_D(reader, system, "Membaca hasil")
Rel_D(operator, system, "Mengoperasikan")
Rel_D(system, hubnet, "Data bulanan", "HTTP")
UpdateRelStyle(reader, system, $offsetX="-45", $offsetY="0")
UpdateRelStyle(operator, system, $offsetX="45", $offsetY="0")
UpdateRelStyle(system, hubnet, $offsetX="-25", $offsetY="-15")
```

HUBNET menyediakan data. Worker aplikasi mengambil, memeriksa, dan menerbitkan hasil. Rujuk desain sistem dan [alur pipeline](design.md) untuk bukti alur.

## 4. C2: Container

Browser menjalankan dashboard dan meminta hasil melalui HTTP, yaitu aturan komunikasi lewat jaringan. Satu layanan FastAPI/Uvicorn mengirim berkas halaman serta menyediakan API. Worker berjalan terpisah dan memeriksa data tanpa menunggu permintaan dashboard. MySQL menyimpan hasil per versi; API hanya membaca hasil yang sudah terbit.

```mermaid
flowchart TB
    reader["Person: Pembaca dashboard"]
    operator["Person: Operator sistem"]
    hubnet["External System: HUBNET asli<br/>Rincian layanan belum diverifikasi"]
    subgraph boundary["Software System: Data Checker Airline | TARGET"]
        dashboard["Container: Dashboard di browser<br/>HTML, CSS, JavaScript<br/>Menampilkan hasil dan mempertahankan month + run_id"]
        api["Container: Layanan API dan berkas frontend<br/>Python, FastAPI, Uvicorn<br/>Menyajikan halaman dan membaca hasil terbit"]
        scheduler["Container: Fungsi penjadwal ETL<br/>Produk produksi belum diputuskan<br/>Memulai pemeriksaan otomatis"]
        worker["Container: Worker ETL<br/>Python CLI<br/>Mengambil, memeriksa, dan menerbitkan data bulanan"]
        mysql[("Container: Penyimpanan hasil<br/>MySQL 8.4 LTS<br/>Run, penerbangan, temuan, kebangsaan, ringkasan")]
    end
    reader -->|"Menggunakan halaman dan filter"| dashboard
    dashboard -->|"HTTP: mengambil HTML/CSS/JS dan GET /api/*"| api
    operator -->|"Mengelola operasi jadwal; cara akses belum diputuskan"| scheduler
    scheduler -->|"Memulai CLI worker untuk bulan tertentu; produk dan host belum diputuskan"| worker
    worker -->|"HTTP: meminta data per bulan; rincian layanan perlu diperiksa"| hubnet
    worker -->|"Koneksi MySQL: mencatat run dan menerbitkan hasil utuh"| mysql
    api -->|"Koneksi MySQL: membaca run dan hasil terbit"| mysql
```

### Proses, koneksi, dan lokasi data

| Unit | Proses yang berjalan dan tanggung jawab | Lokasi data dan batas mesin |
| --- | --- | --- |
| Dashboard | JavaScript di browser meminta katalog bulan, ringkasan, temuan, dan detail. | Menyimpan pilihan `month` dan `run_id` selama tampilan dibuka. Browser tidak terhubung langsung ke MySQL atau HUBNET. |
| API dan halaman | Uvicorn menjalankan `api.app:app`; FastAPI melayani GET API dan berkas `frontend/`. | Membaca MySQL melalui konfigurasi. Alamat, TLS, dan host produksi belum diputuskan. |
| Penjadwal | Memulai CLI worker secara otomatis, bukan melalui browser atau API. | Produk, host, interval, zona waktu, dan penanggung jawab belum diputuskan. |
| Worker | Proses Python menjalankan `backend/src/worker.py --month YYYY-MM --hubnet`. Perintah ini tersedia untuk target. | Menghubungi HUBNET dan MySQL. Trace ditulis ke `backend/results/etl-traces/`; tempat penyimpanan trace produksi belum diputuskan. |
| MySQL | Proses server database menyimpan hasil pemeriksaan dan versinya. | Host, penyimpanan persisten, backup, dan pemulihan belum ditentukan. Versi tersimpan dipertahankan. |

Browser meminta API melalui HTTP. Worker meminta data HUBNET melalui HTTP. Worker dan API terhubung ke MySQL memakai MySQL Connector/Python. Sambungan tersebut dapat melintasi mesin; lokasi mesin belum ditentukan. Host dan port berasal dari konfigurasi ([koneksi MySQL](../backend/src/db/connection.py)).

Docker/container menjadi sasaran pengemasan dan penerapan. Jumlah container dan susunan mesin belum diputuskan. Kotak C4 tidak berarti satu container untuk setiap unit.

### Penyimpanan hasil

| Tabel | Tujuan dan hubungan |
| --- | --- |
| `runs` | Menyimpan identitas dan status pemeriksaan per bulan. Satu versi menjadi versi terbit aktif; versi lama tetap tersimpan. |
| `flights` | Menyimpan rekaman penerbangan hasil pemeriksaan milik suatu run. |
| `flags` | Menyimpan temuan pemeriksaan yang terkait dengan rekaman penerbangan. |
| `nationality_entries` | Menyimpan rincian jumlah penumpang per kebangsaan yang terkait dengan rekaman penerbangan. |
| `summaries` | Menyimpan ringkasan hasil milik suatu run untuk kebutuhan dashboard. |

Skema dan hubungan tabel ada di [`backend/src/db/schema.sql`](../backend/src/db/schema.sql). Trace JSONL mencatat tindakan ETL untuk diagnosis, bukan sumber dashboard. Dashboard tidak memakai file JSON, snapshot, data contoh, atau cache hasil.

## 5. C3: Komponen worker ETL

Worker mengoordinasikan pemeriksaan bulanan dari pengambilan data sampai penerbitan hasil. Komponen dikelompokkan menurut tanggung jawab. Kode saat ini menjadi dasar rancangan worker; rincian layanan HUBNET asli belum diverifikasi.


```mermaid
flowchart TB
    scheduler["Container: Penjadwal<br/>Produk belum diputuskan"]
    hubnet["External System: HUBNET asli"]
    mysql[("Container: MySQL 8.4 LTS")]
    subgraph worker["Container: Worker ETL | Python"]
        control["Component: Koordinator run<br/>worker.py<br/>Mengatur bulan, lock, run, urutan, dan hasil eksekusi"]
        ingest["Component: Pengambil dan penormal sumber<br/>ingest/hubnet_client.py, ingest/file_loader.py<br/>Mengambil bulanan dan menyiapkan bentuk data"]
        checks["Component: Pemeriksaan rekaman<br/>pipeline/rows.py dan domain/<br/>Aturan, dua penanda, serta duplikat"]
        report["Component: Penyusun ringkasan<br/>pipeline/reports.py dan domain/scorecard.py<br/>Skor, agregasi, dan hasil untuk dashboard"]
        publish["Component: Penerbit hasil<br/>db/write.py<br/>Menyimpan dan mengganti versi terbit secara utuh"]
        trace["Component: Pencatat tindakan ETL<br/>etl_trace.py<br/>Merekam waktu tindakan ke artefak JSONL worker"]
    end
    scheduler -->|"Memulai CLI untuk bulan yang dipilih"| control
    control -->|"Meminta sumber bulan dan normalisasi; panggilan Python"| ingest
    ingest -->|"Meminta data bulanan melalui HTTP; rincian layanan perlu diperiksa"| hubnet
    control -->|"Mengirim data ternormalisasi untuk diperiksa; panggilan Python"| checks
    control -->|"Mengirim hasil pemeriksaan untuk diringkas; panggilan Python"| report
    control -->|"Meminta penyimpanan status dan penerbitan hasil; panggilan Python"| publish
    publish -->|"Koneksi MySQL: tulis, rekonsiliasi, dan terbitkan satu versi"| mysql
    control -->|"Mencatat durasi dan hasil tindakan ETL"| trace
```

### Kode saat ini dan peran komponen

| Komponen | Kode yang tersedia | Peran dalam target |
| --- | --- | --- |
| Koordinator pemeriksaan | [`worker.py`](../backend/src/worker.py), fungsi `run(month, ...)` dan CLI `_main`. | Menerima satu bulan, mengambil lock MySQL, membuat `run_id`, lalu memanggil tahap ETL berurutan. Penjadwal target memulai CLI ini secara langsung. |
| Pengambil dan penyiap data | [`ingest/hubnet_client.py`](../backend/src/ingest/hubnet_client.py), [`ingest/file_loader.py`](../backend/src/ingest/file_loader.py). | Mengambil respons bulanan melalui HTTP, menata nama dan tipe kolom, lalu memastikan data dapat diperiksa. `file_loader.py` menyiapkan respons; target tidak membaca file ekspor lokal. |
| Pemeriksa baris | [`pipeline/rows.py`](../backend/src/pipeline/rows.py), [`domain/spec_rules.py`](../backend/src/domain/spec_rules.py), [`domain/labels.py`](../backend/src/domain/labels.py). | Menghasilkan penanda Kelengkapan dan Isi. Duplikat dihitung terpisah. Baris Tidak Lengkap tidak mendapat label Isi Valid. |
| Penyusun ringkasan | [`pipeline/reports.py`](../backend/src/pipeline/reports.py), [`domain/scorecard.py`](../backend/src/domain/scorecard.py). | Menyusun skor, metrik, temuan, dan ringkasan untuk dashboard dengan aturan yang sudah ditetapkan. |
| Penerbit hasil | [`db/write.py`](../backend/src/db/write.py). | Menulis hasil ke MySQL dalam batch, memeriksa jumlah, lalu menerbitkan versi secara utuh. |
| Pencatat tindakan | [`etl_trace.py`](../backend/src/etl_trace.py), [`docs/etl-actions.md`](runbook.md). | Mencatat durasi dan hasil tindakan ETL ke trace JSONL. Trace tidak dibaca dashboard. |

Komponen worker saling memanggil di dalam proses Python. Kode memakai pandas dan pycountry. Adapter pengembangan memakai HTTPX, mengirim HTTP POST dengan Basic Auth dan bulan. Perlu memeriksa apakah HUBNET asli menerima metode, alamat, autentikasi, dan bentuk data yang sama.

## 6. C3: Komponen layanan API dan frontend

API meneruskan permintaan dashboard ke pembaca MySQL. FastAPI juga mengirim berkas HTML, CSS, dan JavaScript dari proses yang sama. Setelah halaman dimuat, JavaScript berjalan di browser. Pembacaan memakai bulan dan versi yang sama untuk ringkasan dan detail.

```mermaid
flowchart LR
    browser["Container: Dashboard di browser<br/>Mempertahankan month dan run_id"]
    mysql[("Container: MySQL 8.4 LTS")]
    subgraph api["Container: Layanan API dan berkas frontend | FastAPI/Uvicorn"]
        direction TB
        static["Component: Penyaji frontend statis<br/>api/app.py dan frontend/<br/>Mengirim HTML, CSS, JavaScript"]
        routes["Component: Rute pembacaan HTTP<br/>api/app.py<br/>Katalog bulan, ringkasan, temuan, detail"]
        service["Component: Pengolah permintaan laporan<br/>services/report_service.py<br/>Memilih data ringkasan untuk rute"]
        read["Component: Pembaca hasil terbit<br/>db/read.py<br/>Memilih versi dan membaca MySQL"]
    end
    browser -->|"HTTP GET: meminta berkas halaman"| static
    browser -->|"HTTP GET /api/*: bulan, run_id, dan filter"| routes
    routes -->|"Panggilan Python: permintaan laporan"| service
    routes -->|"Panggilan Python: pembacaan langsung sesuai rute"| read
    service -->|"Panggilan Python: membaca laporan tersimpan"| read
    read -->|"Koneksi MySQL: SELECT versi dan hasil"| mysql
```

Kode saat ini: [`api/app.py`](../backend/src/api/app.py), [`services/report_service.py`](../backend/src/services/report_service.py), [`db/read.py`](../backend/src/db/read.py), dan [`frontend/assets/js/app.js`](../frontend/assets/js/app.js). FastAPI menyajikan halaman dan API dari satu proses.

Urutan pembacaan yang dipertahankan:

1. Browser meminta `GET /api/months` untuk mengetahui bulan hasil yang tersedia.
2. Browser meminta satu `GET /api/overview` untuk bulan terpilih. Respons memberi identitas run.
3. Browser mempertahankan pasangan `month` dan `run_id` pada permintaan lanjutan yang membaca hasil, termasuk filter, temuan, dan detail.
4. API membaca run yang sesuai. Versi `superseded`, yaitu versi terbit lama yang sudah digantikan, tetap dapat dibaca dengan `run_id` dan bulan yang cocok.

Pengikatan ke `run_id` menjaga satu tampilan tetap membaca versi yang sama saat worker menerbitkan hasil baru. Cara halaman yang sudah terbuka beralih ke versi terbaru belum diputuskan. Dokumen ini tidak menambahkan polling atau cache.

## 7. C4 Code: fungsi utama

Diagram berikut mengikuti fungsi yang benar-benar ada di kode. Label menyebut tanggung jawab dalam bahasa sehari-hari, lalu nama fungsi atau berkas. Panah “memanggil” menunjukkan panggilan fungsi; panah “mengembalikan” menunjukkan hasilnya. Hubungan penjadwal ke worker dan API baca-saja adalah rancangan target, bukan perilaku kode yang sudah diterapkan sepenuhnya.

### 7.1 Worker: menerima bulan dan mengambil data

Penjadwal target menjalankan perintah worker untuk satu bulan. `main` membuka trace, lalu `_main` memilih loader HUBNET dan memberikannya ke `run`. Worker meminta data bulanan, menata kolom, lalu memastikan datanya siap diperiksa. HTTP gagal, JSON kosong atau rusak, atau tanggal tidak dapat dibaca akan menggagalkan pemeriksaan.

```mermaid
flowchart TB
%%{init: {"flowchart": {"nodeSpacing": 100, "rankSpacing": 120, "curve": "linear"}}}%%
    scheduler["Memulai pemeriksaan bulanan<br/>Penjadwal; produk produksi belum dipilih"]
    main["Membuka catatan ETL dan menjalankan worker<br/>backend/src/worker.py<br/>::main"]
    entry["Membaca --month dan --hubnet<br/>backend/src/worker.py<br/>::_main"]
    run["Mengatur satu pemeriksaan<br/>backend/src/worker.py<br/>::run"]
    callback["Loader sumber HUBNET<br/>lambda: load_hubnet_month(month)"]
    load["Mengambil dan menyiapkan data bulan<br/>backend/src/worker.py<br/>::load_hubnet_month"]
    client["Meminta array JSON bulanan<br/>backend/src/ingest/<br/>hubnet_client.py::<br/>fetch_month"]
    hubnet["Sumber penerbangan<br/>HUBNET asli; rincian layanan perlu diperiksa"]
    normalize["Menata nama kolom dan tipe<br/>backend/src/ingest/<br/>file_loader.py::<br/>normalize"]
    ready["Memastikan data dapat diperiksa<br/>backend/src/ingest/<br/>file_loader.py::<br/>periksa_siap_diperiksa"]
    frame["DataFrame siap diperiksa"]
    scheduler -->|"Memulai worker.py<br/>--month YYYY-MM --hubnet"| main
    main -->|"Memanggil"| entry
    entry -->|"Memilih dan memberikan loader"| run
    entry -->|"Untuk --hubnet memilih"| callback
    run -->|"Memanggil load_frame()"| callback
    callback -->|"Memanggil"| load
    load -->|"Memanggil"| client
    client -->|"HTTP POST pada adapter saat ini; kirim bulan"| hubnet
    client -->|"Mengembalikan<br/>records"| load
    load -->|"Memanggil"| normalize
    normalize -->|"Mengembalikan<br/>frame"| load
    load -->|"Memanggil"| ready
    ready -->|"Mengembalikan<br/>frame siap"| load
    load -->|"Mengembalikan<br/>frame"| callback
    callback -->|"Mengembalikan nilai load_frame()"| frame
    frame -->|"Diterima oleh run untuk pemeriksaan"| run
```

Kode memakai HTTPX untuk mengirim permintaan bulanan. Metode dan alamat pada adapter saat ini belum membuktikan bahwa HUBNET asli menerima permintaan yang sama. Sumber `--file` masih tersedia untuk pengembangan, tetapi bukan jalur target.

### 7.2 Worker: memeriksa baris dan menyusun laporan

Setelah loader mengembalikan tabel, `run` memeriksa kesesuaian bulan dan memanggil `rows.build`. Fungsi itu membuat flag aturan, label Kelengkapan dan Isi, serta penanda duplikat. `reports.build` lalu menghitung skor, temuan, tren, dan insight. Hasil lengkap dikembalikan sebagai laporan dalam memori.

```mermaid
flowchart TB
%%{init: {"flowchart": {"nodeSpacing": 120, "rankSpacing": 140, "curve": "linear"}}}%%
    run["Mengatur urutan pemeriksaan<br/>backend/src/worker.py::run"]
    frame["Tabel bulanan yang sudah disiapkan"]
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
    run -->|"Memeriksa bulan"| validate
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

### 7.3 Worker: menerbitkan versi MySQL

`run` mengunci satu worker, menandai run, dan memperbarui tahap kemajuan. `publish` menulis baris dan ringkasan dalam satu transaksi MySQL, lalu mengganti versi aktif setelah jumlahnya cocok. `COMMIT` mengesahkan seluruh perubahan; jika sebelum itu terjadi kesalahan, `ROLLBACK` membatalkan perubahan dan versi lama tetap aktif.

```mermaid
flowchart LR
    run["Mengatur run dan menangani galat<br/>backend/src/worker.py::run"]
    lock["Mengunci satu worker<br/>backend/src/db/write.py::worker_lock"]
    recover["Menandai run terputus<br/>backend/src/db/write.py::recover_interrupted"]
    start["Membuat run_id berstatus running<br/>backend/src/db/write.py::start_run"]
    notify["Meneruskan tahap melalui fungsi lokal notify(phase, pct)<br/>backend/src/worker.py::run"]
    progress["Menyimpan tahap dan kemajuan<br/>backend/src/db/write.py::progress"]
    publish["Menyiapkan penerbitan<br/>backend/src/db/write.py::publish"]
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
    publish -->|"Memanggil sebelum menulis"| assertLock
    publish -->|"Memeriksa frame sebelum menulis"| validMonth
    publish -->|"Menyusun payload"| payload
    payload -->|"Mengembalikan kelompok baris dan ringkasan"| publish
    publish -->|"INSERT batch, rekonsiliasi, ganti status versi"| rows
    publish -->|"Jika semua berhasil"| commit
    commit -->|"Versi baru menjadi published"| rows
    publish -->|"Jika terjadi kesalahan"| rollback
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

### 7.5 API: menyajikan halaman, memilih bulan, dan membaca ringkasan

FastAPI mengirim berkas halaman dan menangani permintaan baca dari browser. `loadData` meminta daftar bulan, lalu mengambil overview untuk satu bulan. Setelah itu, `versionQuery` menyertakan `month` dan `run_id` pada permintaan lanjutan. Rute KPI, metrik, tren, harian, scorecard, dan insight memakai layanan laporan sebelum membaca tabel `summaries`.

```mermaid
flowchart TB
    browser["Browser dashboard"]
    loadData["Memuat halaman dan overview<br/>frontend/assets/js/app.js::<br/>loadData"]
    version["Menyusun month dan run_id<br/>frontend/assets/js/app.js::<br/>versionQuery"]
    static["Mengirim berkas frontend<br/>backend/src/api/app.py::<br/>app.mount"]
    monthsRoute["GET /api/months<br/>backend/src/api/app.py::<br/>months"]
    monthsRead["Memilih bulan published<br/>backend/src/db/read.py::<br/>months"]
    overviewRoute["GET /api/overview<br/>backend/src/api/app.py::<br/>overview"]
    overviewRead["Menyusun overview terpilih<br/>backend/src/db/read.py::<br/>overview"]
    reports["Membaca scope ringkasan<br/>backend/src/db/read.py::<br/>summary_report"]
    selectRun["Memilih run yang cocok<br/>backend/src/db/read.py::<br/>_select_run"]
    summaryRoutes["GET /api/kpis, /api/metrics,<br/>/api/trends, /api/daily,<br/>/api/scorecard, /api/insights<br/>backend/src/api/app.py::<br/>kpis, metrics, trends,<br/>daily, scorecard, insights"]
    service["Menyiapkan laporan sesuai rute<br/>backend/src/services/report_service.py::<br/>kpis, metrics, trends,<br/>daily_by_airline, scorecard,<br/>insights, _latest"]
    mysql[("MySQL: runs dan summaries")]
    browser -->|"GET /"| static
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
    selectRun -->|"Memilih versi; summary_report membaca scope"| mysql
```

`_select_run` menerima run berstatus `published`. Jika browser mengirim `run_id` yang lama bersama bulan yang sesuai, fungsi itu juga menerima `superseded`. Koneksi browser ke API memakai HTTP; API membaca MySQL melalui `db.read`.

### 7.6 API: membaca temuan, detail, dan status run

Permintaan temuan meneruskan filter, pencarian, dan batas halaman ke MySQL. Permintaan detail mengambil satu baris dari versi yang sama. Status run dibaca terpisah dari tabel `runs`. Jalur target hanya memakai rute GET; rute POST saat ini dijelaskan di bagian perbandingan kode dan target.

```mermaid
flowchart TB
    browser["Browser; mengirim month<br/>dan run_id"]
    findingsRoute["GET /api/findings<br/>backend/src/api/app.py::<br/>findings"]
    findingsService["Meneruskan filter temuan<br/>backend/src/services/<br/>report_service.py::<br/>findings"]
    findingsRead["Memfilter dan membatasi halaman<br/>backend/src/db/<br/>read.py::<br/>findings"]
    flightRoute["GET /api/flights/{row_no}<br/>backend/src/api/app.py::<br/>flight"]
    flightRead["Membaca satu detail<br/>backend/src/db/<br/>read.py::<br/>flight"]
    statusRoute["GET /api/runs/status<br/>backend/src/api/app.py::<br/>run_status"]
    statusRead["Membaca status run terbaru<br/>backend/src/db/<br/>read.py::<br/>run_status"]
    selectRun["Memeriksa month dan run_id<br/>backend/src/db/<br/>read.py::<br/>_select_run"]
    mysql[("MySQL: runs dan flights")]
    browser -->|"HTTP GET dengan versi terpilih"| findingsRoute
    findingsRoute -->|"Memanggil"| findingsService
    findingsService -->|"Memanggil"| findingsRead
    browser -->|"HTTP GET dengan month, run_id, row_no"| flightRoute
    flightRoute -->|"Memanggil langsung"| flightRead
    browser -->|"HTTP GET status bulan"| statusRoute
    statusRoute -->|"Memanggil langsung"| statusRead
    findingsRead -->|"Memilih versi"| selectRun
    flightRead -->|"Memilih versi"| selectRun
    selectRun -->|"Mencari run yang cocok"| mysql
    findingsRead -->|"COUNT, filter, urut,<br/>halaman pada flights"| mysql
    flightRead -->|"SELECT row_result<br/>satu baris"| mysql
    statusRead -->|"SELECT status dari runs"| mysql
```

Jika `run_id` tidak cocok dengan bulan, API menolak permintaan. Jika filter temuan tidak cocok dengan baris, API mengembalikan halaman kosong dan total nol. Jika `row_no` detail tidak ditemukan pada versi terpilih, API mengembalikan 404. Kegagalan MySQL tidak diganti dengan file atau angka contoh.

## 8. Perilaku gagal dan pembuktian target

MySQL memisahkan penulisan ETL dari pembacaan dashboard. Worker menyiapkan hasil baru lalu menerbitkannya secara utuh. Perintah `COMMIT` mengesahkan semua perubahan. Jika penulisan gagal sebelum `COMMIT`, MySQL membatalkan perubahan dan mempertahankan versi terbit lama. Jika sambungan terputus saat `COMMIT`, hasil belum pasti; periksa `run_id`.

| Skenario | Perilaku atau bukti yang dibutuhkan |
| --- | --- |
| HUBNET gagal atau data belum siap diperiksa | Worker tidak menerbitkan hasil sebagian. Kebijakan coba ulang, batas waktu, dan kelengkapan data sumber perlu diperiksa. |
| Penulisan gagal sebelum `COMMIT` | MySQL membatalkan perubahan yang belum disahkan. Versi lama tetap tersedia. Dasar: [`db/write.py`](../backend/src/db/write.py). |
| Sambungan putus saat `COMMIT` | Periksa status dengan `run_id`. Jangan menebak apakah hasil sudah terbit. |
| Worker menerbitkan versi saat pengguna membaca | Pasangan `month` dan `run_id` menjaga permintaan tetap membaca versi yang sama. Versi lama tidak dihapus. |
| Belum ada hasil untuk bulan yang dipilih | API dan dashboard menampilkan keadaan belum tersedia. Jangan membuat data contoh atau membaca snapshot. |
| Penjadwal memulai dua pekerjaan bersamaan | Uji lock MySQL, pemilihan bulan, dan status run pada penjadwal serta mesin target. Diagram saja tidak membuktikan perilaku ini. |
| Container dimulai ulang | Hasil MySQL dan trace yang dibutuhkan harus tetap ada. Cara menyimpan data persisten belum diputuskan. |

Verifikasi harus mencakup jalur HUBNET melalui HTTP, worker, MySQL, API, dan browser. Fake HUBNET hanya menguji jalur pengembangan; ia tidak memverifikasi layanan HUBNET asli. Untuk sasaran kurang dari 10 detik, jalankan ETL dan pengguna bersamaan. Catat mesin, jumlah pengguna, ukuran data uji, awal dan akhir pengukuran, durasi, kegagalan, serta konsistensi versi. Beri label data uji; jangan sebut sebagai kapasitas produksi.

## 9. Hal yang belum diputuskan dan perlu diperiksa

| Status | Hal | Yang perlu dilakukan |
| --- | --- | --- |
| Perlu diperiksa | Layanan HUBNET asli: alamat, metode HTTP, autentikasi, bentuk dan kelengkapan respons, serta aturan kirim ulang. | Cocokkan adapter dengan dokumentasi dan akses resmi. |
| Belum diputuskan | Penjadwal produksi: produk, interval, zona waktu, bulan yang dipilih, coba ulang, dan pekerjaan yang terlewat. | Minta keputusan pemilik operasi. |
| Belum diputuskan | Host, jaringan, TLS, Docker/container, serta cara penjadwal menjalankan worker. | Tentukan lingkungan penerapan dan batas mesin. |
| Belum diputuskan | Lokasi MySQL, penyimpanan persisten, backup, pemulihan, dan tempat menyimpan trace. | Tentukan pemilik, cara pemulihan, dan masa simpan trace. |
| Belum diputuskan | Siapa yang dapat membaca hasil atau mengelola operasi. | Tentukan hak akses dan pemilik operasi. Dua aktor pada C1 tidak menetapkan model akses. |
| Belum diputuskan | Cara halaman terbuka beralih ke versi terbaru. | Tentukan perilaku saat worker menerbitkan run baru. |
| Direncanakan | Uji sasaran muat kurang dari 10 detik saat ETL dan pengguna berjalan bersamaan. | Sepakati mesin, data uji, jumlah pengguna, dan batas pengukuran. |

Rancangan ini tidak menetapkan antrean pesan, cache, penyedia cloud, atau layanan identitas baru.

## 10. Yang tersedia sekarang dan rancangan target

| Bagian | Kode yang tersedia sekarang | Rancangan target |
| --- | --- | --- |
| Pemicu ETL | `POST /api/runs` pada `backend/src/api/app.py` masih memulai worker sebagai subprocess. | Penjadwal memulai worker langsung. API hanya membaca hasil. |
| Sumber HTTP | Fake HUBNET menyajikan file ekspor untuk pengujian pengembangan. | HUBNET asli menjadi sumber luar; rincian layanan perlu diperiksa. |
| Penyajian halaman | FastAPI mengirim berkas frontend statis. | FastAPI tetap melayani halaman dan API. |
| Hasil dan pembacaan | Worker menulis MySQL; API membaca `db/read.py`; browser memakai bulan dan `run_id`. | Jalur ini dipakai; penempatan dan uji penerapan masih diperlukan. |
| Container dan penjadwal | Penerapan container dan penjadwal produksi belum tersedia. | Docker/container menjadi sasaran. Produk penjadwal dan host belum diputuskan. |





Dokumen ini menjelaskan rancangan target. Kode saat ini belum mencerminkan semua pilihan target.
