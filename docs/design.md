# Desain Sistem: Data Checker Airline

Sistem sudah tersedia untuk pengembangan lokal. Dokumen ini menjelaskan keadaan sekarang dan membedakannya dari target produksi. Langkah menjalankan sistem ada di [runbook](runbook.md), aturan pemeriksaan di [persyaratan sistem](requirements.md), dan bukti uji di [panduan pengujian](runbook.md).

## Status sistem

| Status | Bagian |
| --- | --- |
| Sudah ada | Jalur pengembangan HTTP, worker bulanan, MySQL, API, dashboard, serta catatan waktu ETL. |
| Direncanakan | Penjadwal memulai worker langsung, API hanya membaca hasil, dan deployment Docker/container. |
| Belum diputuskan | Penjadwal produksi, interval simulasi, penempatan layanan, akses, backup, dan pengaturan operasi. |

Rincian layanan HUBNET asli masih perlu diperiksa sebelum sistem dinyatakan siap memakai sumber asli. Versi hasil tetap disimpan sampai ada permintaan penghapusan eksplisit.

## Ringkasan

Sistem mengambil satu berkas ekspor bulanan melalui layanan HTTP fake HUBNET, menormalkan dan memeriksa seluruh baris dalam proses ETL Python, lalu menerbitkan satu versi hasil ke MySQL. FastAPI yang dijalankan Uvicorn membaca MySQL dan melayani dashboard; JavaScript menampilkan hasil pada browser. Memilih bulan dan memfilter dashboard hanya membaca hasil yang sudah terbit. Tombol pemeriksaan masih dapat memulai ETL untuk pengujian lokal, sedangkan tujuan operasi rutin adalah penjadwal menjalankannya tanpa menunggu pengguna.

Python, Uvicorn, FastAPI, dan MySQL tetap dipakai saat sistem dipindahkan. Yang belum diputuskan ialah mesin mana yang menjalankan setiap proses, apakah aplikasi dan database berada di mesin yang sama, alamat jaringan, perlindungan akses, pencadangan, jadwal bulan yang diambil, serta aturan retensi.

## Alur saat ini dan tujuan operasi

```text
SIMULASI LOKAL YANG SUDAH ADA
Berkas ekspor -> fake HUBNET -> HTTP -> worker Python -> MySQL
Browser -> HTTP -> FastAPI/Uvicorn -> pembacaan MySQL
API juga menyajikan berkas frontend kepada browser.

OPERASI TARGET
Penjadwal -> worker Python -> HTTP ke HUBNET asli -> pemeriksaan -> MySQL
Browser -> HTTP -> API baca-saja -> pembacaan MySQL
Produk penjadwal dan penempatan mesin belum diputuskan.
```

Pada simulasi lokal, `backend/dev/fake_hubnet.py` menyajikan ekspor bulanan tanpa mengubah isinya. API dan dashboard membaca MySQL. Endpoint `POST /api/runs` masih tersedia untuk memulai worker pada jalur pengembangan dan menunggu hasilnya. Pada target, penjadwal memulai worker langsung dan API hanya membaca hasil. Jadwal produksi belum ditetapkan.

Semua proses dapat berjalan di satu laptop pada simulasi. Sasaran deployment mempertahankan batas proses dan HTTP/SQL yang sama di mesin yang disediakan. Lokasi mesin bukan alasan untuk mengganti teknologi: ETL tetap Python, API tetap FastAPI/Uvicorn, dan penyimpanan tetap MySQL.

## Proses dan tanggung jawab

| Komponen | Status dan tanggung jawab |
|---|---|
| Fake HUBNET | Ada untuk pengembangan. Menyajikan byte ekspor bulanan melalui HTTP; pemetaan bulan dan path diberikan eksplisit. |
| Klien HUBNET | Ada. Mengambil satu respons bulanan melalui HTTP; belum dibuktikan terhadap server HUBNET asli. |
| Worker | Ada. Proses Python satu kali yang mengatur pengambilan, pemeriksaan, pelaporan, penerbitan, dan cleanup dengan modul lain. Bukan satu berkas yang memuat seluruh logika. |
| Pipeline/domain | Ada. Normalisasi tabel kerja, aturan, label, kebangsaan, duplikat, skor, temuan, insight, dan payload. |
| MySQL | Ada dan diuji lokal pada 8.4.13. Menyimpan usaha, baris, flag, rincian kebangsaan, dan ringkasan setiap versi. |
| FastAPI/Uvicorn | Ada. FastAPI memvalidasi parameter dan mengatur endpoint; Uvicorn menjalankan layanan HTTP. API membaca MySQL. |
| Dashboard | Ada. JavaScript meminta katalog bulan, overview, halaman temuan, dan rincian sesuai kebutuhan. Tidak terhubung langsung ke MySQL atau file ekspor. |
| Penjadwal | Direncanakan untuk memulai worker otomatis. Produk produksi dan interval simulasi belum diputuskan atau dikonfirmasi. |

Worker memakai modul Python di proses yang sama. Secara ringkas, `worker.py` memanggil `ingest.hubnet_client` dan `ingest.file_loader`, lalu `pipeline.rows` dan `pipeline.reports`, kemudian `db.write` dan `db.connection`. `etl_trace.py` mencatat rentang waktu. FastAPI berjalan sebagai proses terpisah dan memakai `db.read`. Fake HUBNET adalah proses HTTP terpisah saat simulasi.

## Data sumber dan perubahan bentuk

Ekspor JSON bulanan adalah berkas sumber. Fake HUBNET hanya mengirim byte yang dipilih; ia tidak membersihkan atau memfilter baris. Worker membaca respons HTTP lengkap, lalu mengubahnya menjadi DataFrame dan kolom bantu untuk menjalankan aturan. Nama lama `PASSANGER`, `PASSANGER_SEAT`, dan `details` dipetakan ke nama yang digunakan kode saat ini. Nilai sumber tetap dapat dilacak dan tidak diperbaiki diam-diam. Tanggal yang tidak terbaca tetap menjadi bukti untuk pemeriksaan; data dari bulan yang salah atau respons yang tidak lengkap menggagalkan pemuatan.

Satu percobaan untuk satu bulan diberi `run_id`. Hasil setiap percobaan dipertahankan. Hanya versi terbaru yang berhasil dipublikasikan menjadi versi aktif untuk bulan tersebut; versi lama tetap tersedia untuk pembaca yang sudah memakai `run_id` itu. Worker memakai pengunci MySQL untuk mencegah dua penerbitan bersamaan. Penyimpanan memeriksa hitungan lalu menerbitkan satu versi secara utuh. Kegagalan sebelum commit tidak mengganti hasil aktif; jika koneksi putus saat commit, status run harus diperiksa sebelum mencoba ulang.

## Data dan hubungan MySQL

Skema memiliki lima tabel InnoDB:

| Tabel | Isi |
|---|---|
| `runs` | Bulan, status, waktu, dan identitas tiap usaha. |
| `flights` | Satu baris per rekaman sumber per run, payload sumber, label, hasil, dan status duplikat. |
| `flags` | Temuan aturan per penerbangan. Foreign key ke `(run_id,row_no)`. |
| `nationality_entries` | Rincian kebangsaan per penerbangan. Foreign key ke `(run_id,row_no)`. |
| `summaries` | Ringkasan global, maskapai, harian, dan harian per maskapai. Foreign key ke `runs`. |

Kunci `run_id` menjaga semua pembacaan tetap pada satu versi. `row_no` adalah identitas baris dalam run, bukan klaim bahwa sumber memberi ID bisnis yang unik. Nilai JSON pada kolom MySQL adalah payload tersimpan di database, bukan file JSON yang dibaca dashboard. SQL dijalankan langsung melalui MySQL Connector/Python; proyek ini tidak menggunakan ORM.

Pemeriksaan memakai batch bulanan agar dashboard tidak menghitung ulang puluhan ribu baris ketika pengguna mengganti filter. Ringkasan disimpan supaya halaman overview hanya membaca data ringkas. Worker masih memuat satu bulan ke memori; penggunaan RAM untuk volume yang jauh lebih besar belum diuji. Cache hasil baru tidak ditambahkan.

## Pemeriksaan dan hasil

Setiap penerbangan memiliki dua penanda mutu terpisah:

| Dimensi | Nilai | Arti |
|---|---|---|
| Kelengkapan | Lengkap / Tidak Lengkap | Apakah field wajib terisi. Ini tidak membuktikan isi benar. |
| Isi | Valid / Tidak Sesuai / Warning / Tidak Dinilai | Kepatuhan pada aturan tertulis dan pemeriksaan kewajaran. |

`Tidak Sesuai` menang sebagai label isi bila pelanggaran format tertulis dan peringatan kewajaran terjadi bersamaan; flag kedua tetap disimpan. `Warning` adalah pemeriksaan kewajaran internal, bukan aturan yang diklaim berasal dari pedoman. Baris tidak lengkap tanpa pelanggaran isi yang terbaca diberi `Tidak Dinilai`. Duplikat dihitung terpisah dan tidak menggantikan dua penanda.

Rincian skor berisi Kelengkapan, Kesesuaian, Kewajaran, dan Keunikan. Keempatnya berbobot sama dalam skor gabungan. Setiap metrik menyimpan jumlah `passed` dan `eligible`; persentase agregat dihitung dari jumlah tersebut, bukan rata-rata persentase kelompok. Jika tidak ada baris yang dapat diperiksa, nilainya tidak tersedia. Sumber aturan rinci adalah [kebutuhan](requirements.md).

## API dan pengalaman dashboard

API utama:

| Endpoint | Tugas |
|---|---|
| `GET /api/months` | Daftar bulan yang memiliki hasil terbit dan bulan default. |
| `GET /api/overview?month=YYYY-MM` | Metrik, KPI, tren, scorecard, dan insight untuk versi bulan terpilih. Mengembalikan `run_id`. |
| `GET /api/findings?month=...&run_id=...` | Pencarian, filter, dan satu halaman ringkasan temuan. |
| `GET /api/flights/{row_no}?month=...&run_id=...` | Rincian satu penerbangan saat panel detail dibuka. |
| `GET /api/daily?month=...&run_id=...` | Rangkaian harian, dapat dibatasi maskapai. |
| `POST /api/runs?month=YYYY-MM` | Memulai worker subprocess pada jalur lokal dan menunggu selesai. Ini mekanisme uji/manual, bukan jadwal rutin sasaran. |
| `GET /api/runs/status?month=...` | Status run dari MySQL. |

Endpoint KPI, metrics, trends, scorecard, dan insights yang lama masih tersedia sebagai pembaca kompatibilitas. Frontend memakai `month` dan `run_id` dari overview untuk menjaga semua permintaan tetap pada versi yang sama. Pemilihan bulan tidak menjalankan ETL. Hasil yang belum ada ditampilkan sebagai tidak tersedia; API atau database gagal tidak memicu fallback ke file lama.

## Waktu, pengujian, dan batas bukti

Trace ETL mencatat aksi dari pemilihan konfigurasi dan koneksi hingga HTTP, transformasi, setiap kelompok aturan, laporan, kueri/batch SQL, publikasi, dan cleanup. Catatan disimpan di `backend/results/etl-traces/` untuk diagnosis, tidak dibaca dashboard, dan tidak memasukkan kredensial atau isi penumpang. Trace lengkap dan angka run tertentu dirujuk di [catatan tindakan](runbook.md) dan [catatan pengujian](runbook.md). Waktu lokal satu laptop bukan SLA atau kapasitas produksi.

CI menjalankan pytest dan pemeriksaan galat Python di Ubuntu serta Windows. Job CI biasa tidak menyediakan MySQL layanan; integrasi MySQL memerlukan opt-in lokal. Tes browser dan beban yang pernah dijalankan adalah pemeriksaan lokal terpisah, bukan bagian dari jaminan CI.

## Keputusan dan pemeriksaan yang tersisa

| Jenis | Hal yang perlu diselesaikan |
| --- | --- |
| Perlu diperiksa | Alamat dan rincian API HUBNET asli, autentikasi, bentuk respons, rincian penumpang, batas ukuran, kelengkapan transfer, waktu tunggu, dan aturan kirim ulang. |
| Belum diputuskan | Penjadwal produksi, bulan yang diperiksa, jadwal, penanganan gagal atau jadwal terlewat, dan cara memperbarui halaman yang sudah terbuka. |
| Belum diputuskan | Mesin, jaringan, alamat layanan, akses, backup, pemulihan, serta pemilik operasi. |
| Perlu diuji | Deployment Docker/container, penggunaan memori, waktu muat, dan konsistensi versi ketika ETL serta pengguna berjalan bersamaan. |

Teknologi dan batas proses dipertahankan saat deployment. Versi hasil yang tersimpan tidak dihapus oleh rencana ini. Hasil pengujian lokal dijelaskan di [panduan pengujian](runbook.md), bukan dianggap sebagai kapasitas produksi.

## Alur data bulanan

Status: sudah ada pada lingkungan pengembangan lokal. Fake HUBNET menyajikan satu berkas asli untuk satu bulan lewat HTTP. Worker adalah proses Python yang mengambil berkas itu, mengubahnya menjadi tabel kerja, memeriksa data, lalu menerbitkan hasil ke MySQL. Dashboard meminta ringkasan bulan dan halaman penerbangan dari API; ia tidak membaca berkas ekspor atau hasil JSON lama. Mulai dari [runbook](runbook.md), lalu gunakan [catatan tindakan](runbook.md) untuk menelusuri waktu dan kode.

### Batas penjelasan

Alur di bawah menjelaskan implementasi sekarang. Endpoint pemicu worker dari API masih tersedia untuk pengembangan. Pada target, penjadwal memulai worker langsung dan API hanya membaca hasil.

### Proses dan sambungan yang benar-benar berjalan

```text
Disk sumber (ekspor JSON bulanan yang tidak diubah)
  -> fake_hubnet.py, proses HTTP lokal port 8100
  -> HTTP POST /nle-udara/get-data-pax-airlines, Basic Auth, form month=YYYY-MM
  -> worker.py --month YYYY-MM --hubnet, proses Python terpisah
       Extract: satu body HTTP lengkap, JSON array
       Transform: file_loader.normalize -> pipeline.rows -> pipeline.reports
       Load: db.write -> koneksi MySQL -> lima tabel
  -> MySQL 8.4 LTS, satu versi publik per bulan dan semua versi lama disimpan
  -> api.app, proses FastAPI port 8000, koneksi MySQL melalui db.read
  -> HTTP /api/months -> /api/overview -> /api/findings
  -> browser; detail penuh diambil ketika panel dibuka
```

Port contoh dapat diganti. Tidak ada sambungan langsung browser ke MySQL atau fake HUBNET. API memulai worker subprocess saat tombol ditekan; statusnya dibaca dari MySQL. Ketiga proses dapat berjalan pada laptop yang sama, tetapi dua batas HTTP dan sambungan database tetap nyata.

| Lokasi aktual | Masukan dan pekerjaan | Keluaran dan kondisi gagal |
|---|---|---|
| `backend/dev/fake_hubnet.py` | Pemetaan eksplisit `--month-file YYYY-MM=PATH`; buka dan kirim berkas terpilih per chunk | Array JSON asli lewat HTTP. Bulan salah 422, tidak tersedia 404, autentikasi salah 401. Tidak menyaring tanggal baris atau mengubah isi |
| `backend/src/ingest/hubnet_client.py:fetch_month` | Satu POST, baca body lengkap, periksa status, uraikan JSON dan bentuk array objek | Seluruh rekaman; putus, JSON rusak, bentuk salah, dan kosong menggagalkan usaha. Tidak beralih ke pengambilan per tanggal atau per halaman jika pemuatan bulanan gagal |
| `backend/src/ingest/file_loader.py:normalize` | Ejaan lama dipetakan, kolom diperiksa, FLT_DATE diurai, setiap kolom numerik dikonversi ke kolom bantu | DataFrame dengan indeks sejajar. Nilai mentah numerik tidak ditimpa. Tanggal rusak menjadi NaT, tetap dibawa ke pemeriksaan |
| `backend/src/pipeline/rows.py:build` | Salin tabel, aturan `domain/spec_rules.py`, kebangsaan, label dua penanda, duplikat | CheckedRows: frame, flags, nationalities. Indeks tidak unik ditolak |
| `backend/src/pipeline/reports.py:build` | Skor global/maskapai/hari/hari-maskapai, temuan dan baris bersih, insight, stempel isi sumber | Laporan dalam memori; empat metrik sama berat, metric_counts dan pembulatan setengah ke genap tetap berlaku |
| `backend/src/db/write.py:payloads` | Selaraskan rincian dengan indeks input; susun dan serialisasikan payload flights, flag, kebangsaan dan ringkasan | Daftar parameter untuk batch SQL. Identitas sumber yang sama tidak menggabungkan dua baris |
| `backend/src/db/write.py:publish` | Periksa lock/status/bulan, INSERT per 250 baris, rekonsiliasi hitungan, ganti status versi, COMMIT | Semua atau tidak sama sekali. Versi publik sebelumnya tetap jika gagal sebelum commit. Putus saat COMMIT berarti hasil belum pasti; periksa run_id |
| `backend/src/db/read.py` | Pilih bulan dan versi lalu baca hanya scope yang diminta; filter/count/pagination di SQL | Overview tidak membaca day_airline atau flights. Detail memuat satu row_result. Database gagal tidak diganti sumber lain |
| `frontend/assets/js/app.js` | Katalog bulan, overview, satu halaman temuan; state aktif, token/abort untuk respons terlambat | Satu bulan dan run_id konsisten. Draft tanggal baru berlaku setelah Terapkan. Batal tidak mengambil data |

### Penyimpanan dan alasannya

MySQL menyimpan `runs` (usaha/status/bulan), `flights` (rekaman dan hasil per baris), `nationality_entries` (rincian kebangsaan), `flags` (pelanggaran), dan `summaries` (hasil per cakupan). Kunci `(run_id,row_no)` menjaga dua kiriman yang terlihat sama tetap menjadi dua bukti. Foreign key menjaga rincian tidak terlepas dari penerbangannya. JSON pada kolom `record_payload`, `row_result`, dan `payload` adalah bagian database, bukan fallback berkas.

Pemeriksaan dilakukan sebagai batch bulanan di worker supaya membuka atau memfilter dashboard tidak mengulang aturan atas puluhan ribu rekaman. Ringkasan disimpan karena ukuran tampilan jauh lebih kecil dari data mentah. Skema tetap lima tabel; tidak ada ORM, pool, indeks baru, cache hasil, scheduler, atau database lain pada perubahan ini. Semua data satu bulan masih ditahan worker dalam memori; konsumsi RAM worker bukan kapasitas yang sudah dibuktikan untuk bulan jauh lebih besar.

Pada ekspor asli Agustus 2026: 63.284 flights dan 2.080 summaries. Overview membaca 96 summaries (global 1, hari 31, maskapai 64), 81.616 byte teks payload MySQL. Deret satu maskapai membaca 31 baris day_airline, bukan seluruh 1.984. Ini ukuran dataset lokal, bukan batas produksi.

### Bulan, versi, dan kegagalan

Default adalah bulan kalender terbesar yang berstatus published, sehingga memeriksa ulang Agustus sesudah September tidak memindahkan default. Overview memilih run_id sekali. Semua halaman, filter, deret maskapai dan detail memakai pasangan month/run_id tersebut; versi superseded tetap dapat diselesaikan pembaca. Tidak menerima running/failed sebagai sumber tampilan.

Worker memperoleh pengunci sesi `GET_LOCK`, memulihkan usaha yang terputus, menyimpan ID run dan progress sebelum mengambil sumber. Ia menolak bulan kosong, seluruh tanggal tak terbaca, atau tanggal terbaca di luar bulan yang diminta. Tanggal rusak pada sebagian baris tidak dibuang. Kelengkapan unduhan tidak sama dengan kualitas isian: data buruk tetap perlu dinilai, transfer sebagian harus ditolak.

Tombol tetap memeriksa SELURUH bulan terpilih. API menunggu subprocess selesai; belum ada antrean yang bertahan setelah restart. Hasil publik lama boleh terlihat dengan keterangan run baru berjalan. Setelah berhasil, tampilan mengambil versi baru untuk bulan itu. Gagal berarti tidak menampilkan hasil sebagian. Worker lain memegang lock: 409. MySQL tidak tersedia: 503. Parameter bulan salah: 422; bulan/versi/rekaman belum ada: 404.

### Seluruh aksi dan waktu ETL

`backend/src/etl_trace.py` menyediakan Trace dan span: rentang waktu bernama dengan trace_id, span_id, parent_span_id, run_id setelah tersedia, month, UTC mulai/selesai, duration_ms, self_ms, status, error class aman, serta count/bytes/batch_no sesuai operasi. Durasi memakai perf_counter_ns agar tidak bergantung penyesuaian jam sistem. Kegagalan sebelum ID run tetap mempunyai trace_id. Header X-ETL-Trace-ID menghubungkan worker dan fake server sampai pengiriman body selesai, bukan hanya saat handler mengembalikan respons.

Urutan yang dicatat: argumen dan pemilihan konfigurasi, koneksi/lock/recovery/start run, HTTP dan body/JSON, normalisasi per kolom, setiap aturan flag dan pemetaan kebangsaan, label/duplikat, setiap kelompok skor/laporan, penyelarasan dan serialisasi payload, setiap batch dan kueri SQL, rekonsiliasi/status/COMMIT, lalu failure/ROLLBACK/unlock/close. Loop rekaman dalam memori dicatat sebagai aksi kelompok; setiap kejadian I/O terpisah. [Katalog aksi](runbook.md) mencantumkan kode dan batas tiap operasi. Import interpreter/modul sebelum usaha CLI belum diprofilkan; `.env` dimuat pada tahap import.

Log lengkap berada di `backend/results/etl-traces/<trace_id>.jsonl`. Sumber memakai `<trace_id>-source-<id>.jsonl`. File ini gitignored, diagnostik saja, tanpa password, header Authorization, isi penumpang, atau parameter SQL. Tidak ada sampling, penghapusan otomatis, atau pembacaan file ini oleh dashboard. I/O pencatatan gagal akan menggagalkan usaha, bukan diam-diam menghilangkan bukti.

Jangan menjumlahkan duration_ms induk dan anak. Total usaha adalah durasi monotonic sampai koneksi ditutup; self_ms adalah durasi di luar anak. trace.complete mencatat jumlah kejadian dan logging_ms (serialisasi/penulisan event), tidak termasuk penulisan event penutup dan close file sendiri. Ini biaya instrumentasi yang terukur, bukan eksperimen pembanding tracing mati vs hidup.

### Bentuk masukan dan modul lama

Satu respons bulanan merupakan bentuk masukan pada pengembangan lokal. Klien tanggal/pagination lama tetap ada untuk bentuk permintaannya sendiri dan tidak dipakai sebagai fallback.

`storage.py`, `check_service.py`, `jobs/export_snapshot.py`, `jobs/daily_ingest.py`, dan snapshot lama tetap tersimpan tetapi tidak dipanggil API/dashboard. Tidak ada fallback JSON, angka contoh, cache hasil baru, atau penghapusan run. [Catatan pengujian](runbook.md) membedakan bukti nyata, fixture buatan, dan batas yang tersisa.

## Kontrak antarbagian

Dokumen ini hanya memuat kontrak antarbagian: masukan dan keluaran tiap komponen, perilaku API, serta cara versi dikunci. Alasan desain dan keputusan yang masih terbuka ada di desain sistem, langkah operasi di [runbook](runbook.md), dan definisi aturan kualitas di [persyaratan sistem](requirements.md).

### Jalur bulanan

| Komponen | Masukan | Keluaran / jaminan |
|---|---|---|
| `backend/dev/fake_hubnet.py` | Mapping eksplisit `--month-file YYYY-MM=PATH` | Menyajikan byte sumber melalui HTTP. Tidak menormalkan, membersihkan, atau menghapus baris. |
| `ingest/hubnet_client.fetch_month(month)` | Bulan `date` dari worker | Satu respons HTTP lengkap sebagai daftar objek. Error HTTP, JSON tidak sah, bentuk salah, dan array kosong menggagalkan run. Tidak fallback ke pagination lama. |
| `ingest/file_loader.normalize(records)` | Respons array sumber | DataFrame dengan nama kolom dan kolom bantu numerik; nilai mentah tetap ada. Tanggal tidak terbaca menjadi `NaT`, tidak dibuang. |
| `pipeline.rows.build(frame, progress=None)` | DataFrame ternormalisasi dengan indeks unik | `CheckedRows(frame, flags, nationalities)`. Indeks mengaitkan rincian ke baris sumber. Fungsi tidak menyimpan data atau mengubah input pemanggil. |
| `pipeline.reports.build(checked, progress=None)` | `CheckedRows` | Laporan KPI, metrik dan hitungannya, harian, scorecard, temuan, insight, dan daftar Valid. Tidak membaca file atau MySQL. |
| `db.write` dan `worker.run(month, load_frame, source, connect)` | Bulan, pemuat frame, sumber, koneksi | Membuat run, mengunci worker, memvalidasi bulan, menulis semua tabel, dan menerbitkan satu versi secara utuh. |
| `db.read` | Bulan dan opsional `run_id` | Membaca bulan/run yang konsisten; menjalankan filter, hitungan, halaman, dan detail dalam SQL. Tidak membaca file JSON. |
| `api.app` | Parameter HTTP | Memvalidasi request dan meneruskan ke pembaca atau worker subprocess. Mengubah error domain/database menjadi status HTTP. |
| `frontend/assets/js/app.js` | API dan state bulan/run aktif | Menampilkan hasil satu versi; tidak berbicara langsung ke MySQL atau file sumber. |

### Bentuk pipeline pemeriksaan

```python
checked = rows.build(frame, progress)
report = reports.build(checked, progress)
write.publish(conn, run_id, checked, report)
```

Pipeline mempertahankan dua penanda per baris: Kelengkapan dan Isi. Flag format dan kewajaran disimpan terpisah walaupun label akhir Isi mengutamakan Tidak Sesuai. Metrik memiliki `passed` dan `eligible`; gabungan lintas hari/maskapai menjumlahkan hitungan sebelum menghitung persentase. Lihat [aturan pemeriksaan](requirements.md) untuk definisi normatif.

### Kunci penyimpanan dan publikasi

Skema memiliki tabel `runs`, `flights`, `flags`, `nationality_entries`, dan `summaries`. `flights` memakai primary key `(run_id,row_no)`; rincian flags dan kebangsaan memiliki foreign key ke baris tersebut. Dua baris sumber yang sama tetap dua bukti. `summaries` menyimpan cakupan global, maskapai, hari, dan hari-maskapai.

Untuk satu bulan, hanya satu run berstatus `published`; versi berhasil sebelumnya menjadi `superseded` dan tetap tersimpan. Worker memakai `GET_LOCK`. Penerbitan hasil memakai prinsip semua atau tidak sama sekali, walaupun perintah INSERT dikelompokkan menjadi batch. Kesalahan sebelum commit tidak meninggalkan hasil parsial publik. Jika klien kehilangan koneksi ketika commit berlangsung, periksa `run_id` sebelum mengulang karena hasil commit belum diketahui.

### API yang digunakan frontend

| Rute | Hasil dan perilaku |
| --- | --- |
| `GET /api/months` | months terbit menurun, default_month kalender terbaru; kosong berarti []/null |
| `GET /api/overview?month=2026-08` | meta {month,run_id,published_at,source_stamp}, kpis, metrics/metric_counts, daily, scorecard, insights |
| `GET /api/findings?month=...&run_id=...` | Filter mark/airline/q/from_date/to_date, offset/limit. Ringkasan tanpa teknis atau anggota duplikat; row_no disertakan |
| `GET /api/findings?...&view=technical` | Detail teknis satu halaman sekaligus |
| `GET /api/flights/{row_no}?month=...&run_id=...` | Satu rincian penuh untuk panel terbuka |
| `GET /api/daily?month=...&run_id=...&airline=GA` | Hanya deret harian GA |
| `POST /api/runs?month=2026-08` | Worker subprocess untuk seluruh bulan; permintaan menunggu selesai. Jalur uji/manual lokal, bukan otomatisasi operasi rutin sasaran. |
| `GET /api/runs/status?month=2026-08` | Status usaha terakhir bulan itu, bukan angka progress buatan |

Parameter `month` memilih bulan dan `run_id` memilih versi; keduanya harus cocok. Frontend selalu meneruskan pasangan itu dari overview. Tanpa konteks tersebut, endpoint kompatibilitas `kpis`, `metrics`, `trends`, `scorecard`, dan `insights` membaca bulan kalender terbit terbaru, dan pembacaannya dibatasi scope yang diperlukan. Versi `superseded`, yaitu hasil terbit terdahulu yang sudah digantikan, tetap dapat dibaca oleh pembaca yang sudah terikat padanya. Semua respons memakai `Cache-Control: no-store`.

Parameter bulan salah menghasilkan HTTP 422. Bulan, versi, atau rekaman yang tidak tersedia menghasilkan HTTP 404. Worker lain yang memegang pengunci menghasilkan HTTP 409 pada jalur pemicu manual. MySQL tidak tersedia menghasilkan HTTP 503. Dashboard tidak beralih ke berkas JSON atau snapshot saat pembacaan gagal.

### Batas dokumen ini

Status komponen, keputusan yang masih terbuka, kebijakan penyimpanan versi, dan hal yang perlu diverifikasi pada layanan HUBNET asli semuanya dicatat di desain sistem. Dokumen ini tidak mengulanginya, sehingga bila status berubah hanya desain sistem yang diperbarui.
