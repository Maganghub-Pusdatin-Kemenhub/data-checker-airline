# Desain Sistem: Data Checker Airline

Sistem sudah tersedia untuk pengembangan lokal. Dokumen ini menjelaskan keadaan sekarang dan membedakannya dari target produksi. Langkah menjalankan sistem dan bukti uji ada di [runbook](runbook.md), sedangkan aturan pemeriksaan ada di [persyaratan sistem](requirements.md).

## Status sistem

| Status | Bagian |
| --- | --- |
| Sudah ada | Simulasi lokal dengan frontend statis, API baca, layanan ETL, fake HUBNET, worker, MySQL, dan CLI pemicu. Satu run Agustus 2026 telah diproses dari sumber HTTP sampai MySQL dan API; browser juga diuji membaca API dan mempertahankan versi yang dipilih. Binding port dicatat di [runbook](runbook.md). |
| Direncanakan | Migrasi schema kerja untuk digest/owner dan konsolidasi payload legacy setelah clone restore/rollback lulus; tugas Task Scheduler dan deployment Docker/container. |
| Belum diputuskan | Parameter tugas Task Scheduler, penempatan layanan produksi, akses jaringan produksi, backup, dan pengaturan operasi. |

Kontrak HUBNET asli masih perlu diperiksa sebelum sistem dinyatakan siap memakai sumber asli. Pengujian lokal mencakup tampilan semua maskapai dan pemilihan maskapai JT setelah state filter direset. Versi hasil tetap disimpan sampai ada permintaan penghapusan eksplisit.

Schema kerja masih memakai versi sebelum kolom digest dan owner. Worker baru memerlukan kolom itu. Jangan jalankan worker baru pada schema kerja sebelum migrasi yang dijelaskan di [runbook](runbook.md) selesai.

## Ringkasan

Sistem memeriksa data penumpang per bulan dan menyimpan versi hasilnya di MySQL. Browser memuat frontend statis dan meminta hasil melalui API baca; browser tidak menghubungi MySQL, fake HUBNET, atau layanan ETL langsung. Layanan kendali ETL menerima perintah privat bertoken dari CLI pemicu atau, hanya dalam simulasi, dari API baca. Binding port, jalur full lokal, dan pemeriksaan UI dicatat di [runbook](runbook.md).

Python, Uvicorn, FastAPI, dan MySQL tetap dipakai saat sistem dipindahkan. Yang belum diputuskan ialah mesin mana yang menjalankan setiap proses, apakah aplikasi dan database berada di mesin yang sama, alamat jaringan, perlindungan akses, pencadangan, jadwal bulan yang diambil, serta aturan retensi.

## Alur saat ini dan tujuan operasi

```text
SIMULASI LOKAL SETELAH PEMISAHAN PROSES
Berkas ekspor -[dibaca dengan pemetaan bulan eksplisit]-> fake HUBNET
fake HUBNET -[HTTP POST bulanan, autentikasi simulasi]-> layanan ETL
layanan ETL -[subprocess worker.py dengan bulan dan run_id]-> worker Python
worker Python -[SQL insert dan publikasi versi]-> MySQL
Browser -[HTTP GET HTML, CSS, JavaScript]-> frontend statis
Browser -[HTTP GET JSON /api/*]-> API baca
API baca -[kueri db.read]-> MySQL
API baca -[Bearer token, mode simulasi saja]-> layanan ETL
trigger_etl.py -[bulan eksplisit, HTTP privat POST dan GET /runs]-> layanan ETL

OPERASI TARGET
Task Scheduler -[menjalankan CLI setelah jadwal ditentukan]-> trigger_etl.py
trigger_etl.py -[HTTP privat dengan token dan run_id]-> layanan ETL -[subprocess worker]-> worker Python
worker Python -[HTTP ke HUBNET asli, kontrak belum diverifikasi]-> HUBNET asli
worker Python -[SQL insert dan publikasi versi]-> MySQL
Browser -[HTTP GET aset]-> frontend statis
Browser -[HTTP GET JSON]-> API baca -[kueri SQL]-> MySQL
Parameter dan pemasangan tugas penjadwal belum ditetapkan.
```

Dalam simulasi, `backend/dev/fake_hubnet.py` menyajikan ekspor bulanan tanpa mengubah isinya. Layanan ETL mengambil sumber dan menerbitkan hasil ke MySQL; API baca tidak menjalankan worker. `POST /api/runs?month=YYYY-MM&run_id=<UUID>&source=hubnet` hanya menjadi pintu pemicu UI ketika `SIMULATION_MODE=true`, lalu API meneruskan perintah ke layanan ETL dengan token yang tidak pernah dikirim ke browser. Saat mode simulasi mati, pemicu UI ditolak dengan HTTP 403. CLI `trigger_etl.py` memakai layanan ETL secara langsung dengan bulan eksplisit. Tugas Task Scheduler belum dipasang dan parameternya belum ditetapkan.

Frontend statis, API baca, layanan kendali ETL, fake HUBNET, worker, dan MySQL memiliki batas proses yang jelas walaupun dijalankan pada satu laptop untuk simulasi. Binding loopback dan port contoh lokal dirinci di [runbook](runbook.md). Penempatan jaringan produksi belum diputuskan; perubahan ini tidak membuktikan kontrak HUBNET asli atau kesiapan deployment.

## Proses dan tanggung jawab

| Komponen | Status dan tanggung jawab |
|---|---|
| Fake HUBNET | Sudah ada untuk pengembangan. Menyajikan byte ekspor bulanan melalui HTTP; pemetaan bulan dan path diberikan eksplisit. |
| Klien HUBNET | Sudah ada. Mengambil satu respons bulanan melalui HTTP; belum dibuktikan terhadap server HUBNET asli. |
| Worker | Sudah ada. Proses Python satu kali yang mengatur pengambilan, pemeriksaan, pelaporan, penerbitan, dan cleanup dengan modul lain. Bukan satu berkas yang memuat seluruh logika. |
| Pipeline/domain | Sudah ada. Normalisasi tabel kerja, aturan, label, kebangsaan, duplikat, skor, temuan, insight, dan payload. |
| MySQL | Sudah ada dan diuji lokal pada 8.4.13. Menyimpan usaha, baris, flag, rincian kebangsaan, dan ringkasan setiap versi. |
| API baca FastAPI/Uvicorn | Sudah ada. Memvalidasi parameter dashboard dan membaca MySQL. Tidak menyajikan frontend dan tidak menjalankan worker. |
| Layanan kendali ETL FastAPI/Uvicorn | Sudah ada. Endpoint privat bertoken menerima perintah run, memastikan lock dan row run tersimpan sebelum menjawab 202, lalu mengembalikan status berdasarkan `run_id`. Jalur full lokal sudah diuji. |
| Frontend statis | Sudah ada sebagai berkas di `frontend/` dan dilayani terpisah. Tampilan semua maskapai dan JT berhasil dimuat pada pemeriksaan UI. |
| CLI pemicu | Sudah ada di `backend/src/trigger_etl.py`. Menerima bulan eksplisit, membuat satu UUID, mengirim perintah ke layanan ETL, lalu memeriksa run yang sama setiap satu detik. Satu run lokal berstatus `published`. |
| Penjadwal | Belum dipasang. Task Scheduler dipilih untuk memanggil CLI setelah pemilik operasi menentukan bulan dan jadwal; parameter tugas belum diputuskan. |

Worker memakai modul Python di proses yang sama. Secara ringkas, `worker.py` memanggil `ingest.hubnet_client` dan `ingest.file_loader`, lalu `pipeline.rows` dan `pipeline.reports`, kemudian `db.write` dan `db.connection`. `etl_trace.py` mencatat rentang waktu. API baca berjalan sebagai proses terpisah dan memakai `db.read`; layanan kendali ETL juga terpisah dan mengatur pemanggilan worker. Fake HUBNET dan server frontend statis masing-masing merupakan proses HTTP terpisah saat simulasi.

## Data sumber dan perubahan bentuk

Ekspor JSON bulanan adalah berkas sumber. Fake HUBNET hanya mengirim byte yang dipilih; ia tidak membersihkan atau memfilter baris. Worker membaca respons HTTP lengkap, lalu mengubahnya menjadi DataFrame dan kolom bantu untuk menjalankan aturan. Nama lama `PASSANGER`, `PASSANGER_SEAT`, dan `details` dipetakan ke nama yang digunakan kode saat ini. Nilai sumber tetap dapat dilacak dan tidak diperbaiki diam-diam. Tanggal yang tidak terbaca tetap menjadi bukti untuk pemeriksaan; data dari bulan yang salah atau respons yang tidak lengkap menggagalkan pemuatan.

Satu percobaan untuk satu bulan diberi `run_id`. Row `runs` tiap percobaan dipertahankan. Run baru dapat menunjuk ke payload root yang sama setelah fingerprint lengkap input dan logika cocok. Hanya versi terbaru yang berhasil dipublikasikan menjadi versi aktif untuk bulan tersebut; versi lama tetap tersedia untuk pembaca yang sudah memakai `run_id` itu. Worker memakai pengunci MySQL untuk mencegah dua penerbitan bersamaan. Penyimpanan memeriksa hitungan lalu menerbitkan satu versi secara utuh. Kegagalan sebelum commit tidak mengganti hasil aktif; jika koneksi putus saat commit, status run harus diperiksa sebelum mencoba ulang.

## Data dan hubungan MySQL

Skema memiliki lima tabel InnoDB:

| Tabel | Isi |
|---|---|
| `runs` | Bulan, status, waktu, identitas tiap usaha, dua digest opsional, dan pemilik hasil yang dipakai bersama. |
| `flights` | Satu baris per rekaman sumber per run, payload sumber, label, hasil, dan status duplikat. |
| `flags` | Temuan aturan per penerbangan. Foreign key ke `(run_id,row_no)`. |
| `nationality_entries` | Rincian kebangsaan per penerbangan. Foreign key ke `(run_id,row_no)`. |
| `summaries` | Ringkasan global, maskapai, harian, dan harian per maskapai. Foreign key ke `runs`. |

Kolom `runs.input_digest` dan `runs.processing_digest` bertipe `BINARY(32)`, yaitu field MySQL untuk 32 byte. Kedua kolom boleh `NULL`. Kolom `runs.result_run_id` bertipe `CHAR(36)` dan boleh `NULL`. Index `ix_runs_result_run_id` mempercepat pencarian owner. Foreign key mengaitkannya ke `runs.run_id`, dan check constraint melarang run menunjuk dirinya sendiri. Skema tetap lima tabel.

`backend/src/db/schema.sql` membuat schema baru dengan kolom ini. Schema kerja lama tidak berubah saat API atau worker mulai. Gunakan `backend/src/db/result_migration.py` untuk migrasi yang sudah disetujui.

`run_id` tetap mengidentifikasi setiap usaha. `row_no` mengidentifikasi baris dalam satu run; ini bukan ID bisnis dari sumber. Nilai JSON pada kolom MySQL adalah payload database, bukan file JSON yang dibaca dashboard. SQL dijalankan langsung melalui MySQL Connector/Python; proyek ini tidak menggunakan ORM.

Digest adalah sidik digital yang dihitung dengan SHA-256. `input_digest` mewakili nilai JSON lengkap setelah parsing. Bentuk canonical JSON mengurutkan key object dan membuang spasi yang tidak mengubah nilai. Bentuk ini mempertahankan urutan array, duplikat, field yang ada, tipe nilai, dan semua field sumber. Digest mewakili isi yang diproses, bukan byte transfer.

`processing_digest` adalah SHA-256 dari manifest logika hasil. Manifest berisi hash file ETL yang menghasilkan hasil, versi Python, versi paket yang relevan, versi skema, nama kolom, aturan, dan mapping kebangsaan manual. Manifest tidak berisi URL, kredensial, port, atau jadwal. Perubahan pada input atau manifest menghentikan penggunaan ulang hasil.

Untuk hasil baru, `result_run_id=NULL` berarti run itu memiliki payloadnya sendiri. Sistem hanya memakai ulang hasil yang lengkap pada bulan dan versi skema yang sama, dengan kedua digest yang cocok. Sistem tetap membuat row `runs` dan UUID baru. Row baru menunjuk ke owner payload melalui `result_run_id`. API menerima UUID lama, mencari owner payload, lalu membaca empat tabel hasil. Semua row, status, waktu, dan riwayat run tetap tersimpan.

Run legacy adalah run yang dibuat sebelum kolom digest tersedia. Nilai ketiga kolom baru tetap `NULL` untuk row ini. Sistem tidak menebak fingerprint dari hasil lama dan tidak memakai run legacy untuk jalur penggunaan ulang. Migrasi menambah kolom, tetapi tidak mengisi digest lama.

Konsolidasi legacy hanya boleh berbagi payload setelah memeriksa empat tabel: `flights`, `flags`, `nationality_entries`, dan `summaries`. Perbandingan typed berarti nilai dan tipe setiap field harus sama; urutan baris dan JSON juga dibandingkan. Digest dan hitungan memilih kandidat, tetapi tidak membuktikan kesamaan. Jika satu nilai berbeda, sistem tidak menghapus payload group tersebut. Sistem menyimpan semua row `runs` walaupun payload yang sama hanya tinggal di satu owner.

Pemeriksaan memakai batch bulanan agar dashboard tidak menghitung ulang puluhan ribu baris ketika pengguna mengganti filter. Ringkasan disimpan supaya halaman overview hanya membaca data ringkas. Worker masih memuat satu bulan ke memori; penggunaan RAM untuk volume yang jauh lebih besar belum diuji. Penggunaan ulang hasil hanya terjadi pada worker setelah fingerprint cocok. Dashboard tidak memakai cache hasil.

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
| `GET /api/months` | Daftar bulan terbit, bulan default, dan `simulation_mode` agar frontend mengetahui apakah tombol simulasi ditampilkan tanpa request tambahan. |
| `GET /api/overview?month=YYYY-MM&run_id=...` | Metrik, KPI, tren, scorecard, dan insight. `run_id` opsional; tanpa nilai itu API memilih versi terbit aktif, lalu mengembalikan identitas run yang dipilih. |
| `GET /api/findings?month=...&run_id=...` | Pencarian, filter, dan satu halaman ringkasan temuan. |
| `GET /api/flights/{row_no}?month=...&run_id=...` | Rincian satu penerbangan saat panel detail dibuka. |
| `GET /api/daily?month=...&run_id=...` | Rangkaian harian, dapat dibatasi maskapai. |
| `POST /api/runs?month=YYYY-MM&run_id=<UUID>` | Pintu pemicu UI yang hanya aktif ketika `SIMULATION_MODE=true`. API meneruskan perintah ke layanan ETL; worker tidak dijalankan di proses API. Jika mode simulasi mati, rute menolak permintaan dengan HTTP 403. |
| `GET /api/runs/status?run_id=<UUID>` | Status run tertentu. Jika hanya `month` yang diberikan, rute tetap mengembalikan status terbaru untuk bulan itu. Respons menyertakan `run_id`, `month`, `status`, `running`, `pct`, `fase`, dan `error`. |

Layanan kendali ETL yang privat menyediakan `POST /runs?month=YYYY-MM&run_id=<UUID>` dan `GET /runs/{run_id}`. Keduanya memerlukan `Authorization: Bearer <ETL_CONTROL_TOKEN>`. POST bersifat replay-safe untuk UUID yang sama dan baru menjawab HTTP 202 setelah worker memperoleh lock serta row `running` tersimpan di MySQL. Status GET mengacu ke run tepat tersebut. Token hanya berada di konfigurasi server, bukan di browser. CLI `backend/src/trigger_etl.py` memanggil layanan ini langsung, membuat satu UUID, dan memeriksa run yang sama tiap satu detik.

Endpoint KPI, metrics, trends, scorecard, dan insights yang lama masih tersedia sebagai pembaca kompatibilitas. Frontend memakai `month` dan `run_id` dari overview untuk menjaga semua permintaan tetap pada versi yang sama. Pemilihan bulan tidak menjalankan ETL. Hasil yang belum ada ditampilkan sebagai tidak tersedia; API atau database gagal tidak memicu fallback ke file lama.

## Batas bukti produksi

Bukti perintah, trace ETL, pengujian unit/integrasi, dan angka dari run lokal dicatat di [runbook](runbook.md). Waktu lokal satu laptop bukan SLA atau kapasitas produksi. Kontrak HUBNET asli, penempatan layanan, dan simulasi ETL bersama pengguna di lingkungan deployment masih harus dibuktikan sebelum sistem dinyatakan siap produksi.

## Keputusan dan pemeriksaan yang tersisa

| Jenis | Hal yang perlu diselesaikan |
| --- | --- |
| Perlu diperiksa | Alamat dan rincian API HUBNET asli, autentikasi, bentuk respons, rincian penumpang, batas ukuran, kelengkapan transfer, waktu tunggu, dan aturan kirim ulang. |
| Belum diputuskan | Parameter tugas Task Scheduler: bulan yang diperiksa, jadwal, penanganan gagal atau jadwal terlewat, dan cara memperbarui halaman yang sudah terbuka. Tugasnya belum dipasang. |
| Belum diputuskan | Mesin, jaringan, alamat layanan, akses, backup, pemulihan, serta pemilik operasi. |
| Perlu diuji | Deployment Docker/container, penggunaan memori, waktu muat, dan konsistensi versi ketika ETL serta pengguna berjalan bersamaan. |

Teknologi dan batas proses dipertahankan saat deployment. Versi hasil yang tersimpan tidak dihapus oleh rencana ini. Hasil pengujian lokal dijelaskan di [panduan pengujian](runbook.md), bukan dianggap sebagai kapasitas produksi.

## Alur data bulanan

Bagian ini menjelaskan batas proses yang digunakan pemisahan lokal. Fake HUBNET menyajikan satu berkas bulanan lewat HTTP. Layanan ETL mengatur worker Python, yang memeriksa data dan menerbitkan hasil ke MySQL. Browser mengambil frontend statis dan meminta ringkasan melalui API baca; ia tidak membaca berkas ekspor atau hasil JSON lama. Bukti bahwa seluruh batas ini berjalan bersama dicatat di [runbook](runbook.md).

### Batas penjelasan

Alur berikut membedakan pemicu simulasi dari pembacaan dashboard. API baca tidak menjalankan worker; pemicu browser hanya diteruskan ke layanan ETL saat mode simulasi diaktifkan. CLI memanggil layanan ETL secara langsung. Task Scheduler belum dipasang.

### Proses dan sambungan yang benar-benar berjalan

```text
Disk sumber (ekspor JSON bulanan yang tidak diubah)
  -[pemetaan berkas untuk bulan yang ditetapkan]-> fake_hubnet.py, proses HTTP lokal
  -[HTTP POST /nle-udara/get-data-pax-airlines, Basic Auth, form month=YYYY-MM]-> layanan ETL api.etl_app, proses FastAPI
  -[subprocess worker dengan bulan dan run_id]-> worker.py, proses Python terpisah
       Extract: satu body HTTP lengkap, JSON array
       Transform: file_loader.normalize -[normalisasi tabel kerja]-> pipeline.rows -[pemeriksaan baris]-> pipeline.reports
       Load: db.write -[koneksi MySQL dan publikasi]-> lima tabel
  -[SQL write]-> MySQL 8.4 LTS, satu versi publik per bulan dan semua versi lama disimpan
MySQL -[kueri db.read]-> api.app, API baca FastAPI
Browser -[HTTP JSON GET /api/months, /api/overview, /api/findings]-> API baca
Browser -[HTTP GET aset statis]-> frontend; detail penuh diambil ketika panel dibuka

Pemicu terpisah:
trigger_etl.py -[bulan eksplisit, HTTP privat POST dan GET /runs]-> layanan ETL
API baca -[HTTP privat dengan Bearer token server, hanya SIMULATION_MODE=true]-> layanan ETL
```

Tidak ada sambungan langsung browser ke MySQL, fake HUBNET, atau layanan ETL. API membaca MySQL; hanya layanan ETL yang mengatur worker. Semua proses dapat berjalan pada laptop yang sama tanpa menghilangkan batas HTTP dan koneksi database. Port dan bind address lokal dimiliki runbook.

| Lokasi aktual | Masukan dan pekerjaan | Keluaran dan kondisi gagal |
|---|---|---|
| `backend/dev/fake_hubnet.py` | Mapping bulan ke path sumber yang ditetapkan operator | Membuka dan mengirim berkas terpilih per chunk sebagai array JSON asli. Bulan salah 422, tidak tersedia 404, autentikasi salah 401. Tidak menyaring tanggal baris atau mengubah isi |
| `backend/src/ingest/hubnet_client.py:fetch_month` | Satu POST, baca body lengkap, periksa status, uraikan JSON dan bentuk array objek | Seluruh rekaman; putus, JSON rusak, bentuk salah, dan kosong menggagalkan usaha. Tidak beralih ke pengambilan per tanggal atau per halaman jika pemuatan bulanan gagal |
| `backend/src/ingest/file_loader.py:normalize` | Ejaan lama dipetakan, kolom diperiksa, FLT_DATE diurai, setiap kolom numerik dikonversi ke kolom bantu | DataFrame dengan indeks sejajar. Nilai mentah numerik tidak ditimpa. Tanggal rusak menjadi NaT, tetap dibawa ke pemeriksaan |
| `backend/src/pipeline/rows.py:build` | Salin tabel, aturan `domain/spec_rules.py`, kebangsaan, label dua penanda, duplikat | CheckedRows: frame, flags, nationalities. Indeks tidak unik ditolak |
| `backend/src/pipeline/reports.py:build` | Skor global/maskapai/hari/hari-maskapai, temuan dan baris bersih, insight, stempel isi sumber | Laporan dalam memori; empat metrik sama berat, metric_counts dan pembulatan setengah ke genap tetap berlaku |
| `backend/src/db/write.py:payloads` | Selaraskan rincian dengan indeks input; susun dan serialisasikan payload flights, flag, kebangsaan dan ringkasan | Daftar parameter untuk batch SQL. Identitas sumber yang sama tidak menggabungkan dua baris |
| `backend/src/db/write.py:publish` | Periksa lock/status/bulan, INSERT per 250 baris, rekonsiliasi hitungan, ganti status versi, COMMIT | Semua atau tidak sama sekali. Versi publik sebelumnya tetap jika gagal sebelum commit. Putus saat COMMIT berarti hasil belum pasti; periksa run_id |
| `backend/src/db/read.py` | Pilih bulan dan versi lalu baca hanya scope yang diminta; filter/count/pagination di SQL | Overview tidak membaca day_airline atau flights. Detail memuat satu row_result. Database gagal tidak diganti sumber lain |
| `frontend/assets/js/app.js` | Katalog bulan, overview, satu halaman temuan; state aktif, token/abort untuk respons terlambat | Satu bulan dan run_id konsisten. Draft tanggal baru berlaku setelah Terapkan. Batal tidak mengambil data |

### Penyimpanan dan alasannya

InnoDB menyimpan payload dan metadata run dalam satu database agar publikasi dan pembacaan memiliki batas transaksi yang jelas. Foreign key menjaga rincian melekat pada penerbangan. Key `(run_id,row_no)` mempertahankan identitas baris untuk tiap run. JSON pada `record_payload`, `row_result`, dan `payload` adalah bagian database, bukan fallback berkas.

Worker memeriksa satu bulan sebagai batch. Dashboard membaca ringkasan yang sudah disimpan agar filter tidak menghitung ulang data. Skema tetap lima tabel; tidak ada ORM, connection pool baru, cache dashboard, atau database lain. Penggunaan memori untuk volume yang jauh lebih besar belum dibuktikan.

Angka data lokal dan jumlah baris yang dibaca untuk run tertentu dicatat di [runbook](runbook.md), bersama sumber dan batas bukti masing-masing.

### Bulan, versi, dan kegagalan

Default adalah bulan kalender terbesar yang berstatus published, sehingga memeriksa ulang Agustus sesudah September tidak memindahkan default. Overview memilih run_id sekali. Semua halaman, filter, deret maskapai dan detail memakai pasangan month/run_id tersebut; versi superseded tetap dapat diselesaikan pembaca. Tidak menerima running/failed sebagai sumber tampilan.

Layanan ETL memastikan `GET_LOCK` didapatkan dan row run tersimpan sebelum menerima perintah sebagai HTTP 202. Setelah itu worker mengambil sumber, memeriksa data, dan menerbitkan hasil. Penguncian menolak run lain yang bertabrakan. Worker memulihkan usaha yang terputus, menyimpan progress, dan menolak bulan kosong, seluruh tanggal tak terbaca, atau tanggal terbaca di luar bulan yang diminta. Tanggal rusak pada sebagian baris tidak dibuang. Kelengkapan unduhan tidak sama dengan kualitas isian: data buruk tetap perlu dinilai, transfer sebagian harus ditolak.

Tombol simulasi dan CLI memeriksa SELURUH bulan yang dipilih. Tombol hanya tersedia ketika `SIMULATION_MODE=true`; API menolak pemicu dengan 403 ketika mode mati. API meneruskan pemicu ke layanan ETL, tidak menjalankan worker di proses API. CLI membuat UUID dan memantau run tepat itu setiap satu detik. Hasil publik lama boleh terlihat dengan keterangan run baru berjalan. Setelah berhasil, tampilan mengambil versi baru untuk bulan itu. Gagal berarti tidak menampilkan hasil sebagian. Run lain yang memegang lock: 409. MySQL tidak tersedia: 503. Parameter bulan salah: 422; bulan/versi/rekaman belum ada: 404.

### Waktu dan trace ETL

Worker memakai `backend/src/etl_trace.py` untuk mencatat waktu aksi. Format trace, urutan aksi, lokasi file, dan cara membaca durasi hanya dijelaskan di [runbook](runbook.md).

### Bentuk masukan dan modul lama

Satu respons bulanan merupakan bentuk masukan pada pengembangan lokal. Klien tanggal/pagination lama tetap ada untuk bentuk permintaannya sendiri dan tidak dipakai sebagai fallback.

`storage.py`, `check_service.py`, `jobs/export_snapshot.py`, `jobs/daily_ingest.py`, dan snapshot lama tetap tersimpan tetapi tidak dipanggil API/dashboard. Tidak ada fallback JSON, angka contoh, cache pada dashboard, atau penghapusan run. Pemakaian ulang payload ETL lewat `result_run_id` bukan sumber pengganti untuk pembacaan API. [Catatan pengujian](runbook.md) membedakan bukti nyata, fixture buatan, dan batas yang tersisa.

## Kontrak antarbagian

Dokumen ini hanya memuat kontrak antarbagian: masukan dan keluaran tiap komponen, perilaku API, serta cara versi dikunci. Alasan desain dan keputusan yang masih terbuka ada di desain sistem, langkah operasi di [runbook](runbook.md), dan definisi aturan kualitas di [persyaratan sistem](requirements.md).

### Jalur bulanan

| Komponen | Masukan | Keluaran / jaminan |
|---|---|---|
| `backend/dev/fake_hubnet.py` | Mapping eksplisit bulan ke path sumber | Menyajikan byte sumber melalui HTTP. Tidak menormalkan, membersihkan, atau menghapus baris. |
| `ingest/hubnet_client.fetch_month(month)` | Bulan `date` dari worker | Satu respons HTTP lengkap sebagai daftar objek. Error HTTP, JSON tidak sah, bentuk salah, dan array kosong menggagalkan run. Tidak fallback ke pagination lama. |
| `ingest/file_loader.normalize(records)` | Respons array sumber | DataFrame dengan nama kolom dan kolom bantu numerik; nilai mentah tetap ada. Tanggal tidak terbaca menjadi `NaT`, tidak dibuang. |
| `pipeline.rows.build(frame, progress=None)` | DataFrame ternormalisasi dengan indeks unik | `CheckedRows(frame, flags, nationalities)`. Indeks mengaitkan rincian ke baris sumber. Fungsi tidak menyimpan data atau mengubah input pemanggil. |
| `pipeline.reports.build(checked, progress=None)` | `CheckedRows` | Laporan KPI, metrik dan hitungannya, harian, scorecard, temuan, insight, dan daftar Valid. Tidak membaca file atau MySQL. |
| `db.write` dan `worker.run(month, load_frame, source, connect)` | Bulan, pemuat frame, sumber, koneksi | Membuat run, mengunci worker, memvalidasi bulan, menulis semua tabel, dan menerbitkan satu versi secara utuh. |
| `db.read` | Bulan dan opsional `run_id` | Membaca bulan/run yang konsisten; menjalankan filter, hitungan, halaman, dan detail dalam SQL. Tidak membaca file JSON. |
| `api.app` | Parameter HTTP dashboard | Memvalidasi parameter dan membaca melalui `db.read`; pemicu manual hanya diproxy ke ETL saat mode simulasi aktif. Tidak menjalankan worker dan tidak menyajikan frontend statis. |
| `api.etl_app` | HTTP privat bertoken dari API atau CLI | Meminta lock dan menyimpan row `running`, baru kemudian menjawab 202; menyediakan status tepat per `run_id` dan mengatur worker. |
| `backend/src/trigger_etl.py` | Bulan eksplisit | Membuat UUID, mengirimnya ke layanan ETL, mengulang permintaan yang jawabannya hilang dengan UUID yang sama, memantau status run itu tiap satu detik, dan keluar sesuai hasil akhir. Perintah lengkap ada di runbook. |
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
| `GET /api/months` | `months` terbit menurun, `default_month` kalender terbaru, dan top-level `simulation_mode`; kosong berarti months [] dan default_month null |
| `GET /api/overview?month=2026-08&run_id=...` | `run_id` opsional; meta {month,run_id,published_at,source_stamp}, kpis, metrics/metric_counts, daily, scorecard, insights |
| `GET /api/findings?month=...&run_id=...` | Filter mark/airline/q/from_date/to_date, offset/limit. Ringkasan tanpa teknis atau anggota duplikat; row_no disertakan |
| `GET /api/findings?...&view=technical` | Detail teknis satu halaman sekaligus |
| `GET /api/flights/{row_no}?month=...&run_id=...` | Satu rincian penuh untuk panel terbuka |
| `GET /api/daily?month=...&run_id=...&airline=GA` | Hanya deret harian GA |
| `POST /api/runs?month=2026-08&run_id=<UUID>&source=hubnet` | Pemicu UI simulasi yang diproxy ke layanan ETL. Rute hanya aktif jika `SIMULATION_MODE=true`; selain itu HTTP 403. API tidak menjalankan worker. |
| `GET /api/runs/status?run_id=<UUID>` | Status tepat run tersebut, dibaca langsung dari MySQL, dengan `run_id`, `month`, `status`, `running`, `pct`, `fase`, `error`. |
| `GET /api/runs/status?month=2026-08` | Jalur kompatibilitas untuk status terbaru bulan itu. |

Layanan privat `api.etl_app` menyediakan `POST /runs?month=YYYY-MM&run_id=<UUID>` dan `GET /runs/{run_id}`. Kedua rute memerlukan header `Authorization: Bearer <ETL_CONTROL_TOKEN>`. POST menerima UUID yang sama secara replay-safe dan hanya menjawab 202 setelah lock diperoleh dan row run tersimpan. Browser tidak pernah mengetahui token atau memanggil rute privat.

Parameter `month` memilih bulan dan `run_id` memilih versi; keduanya harus cocok. Frontend selalu meneruskan pasangan itu dari overview. Tanpa konteks tersebut, endpoint kompatibilitas `kpis`, `metrics`, `trends`, `scorecard`, dan `insights` membaca bulan kalender terbit terbaru, dan pembacaannya dibatasi scope yang diperlukan. Versi `superseded`, yaitu hasil terbit terdahulu yang sudah digantikan, tetap dapat dibaca oleh pembaca yang sudah terikat padanya. Semua respons memakai `Cache-Control: no-store`.

Parameter bulan salah menghasilkan HTTP 422. Bulan, versi, atau rekaman yang tidak tersedia menghasilkan HTTP 404. Run lain yang memegang pengunci menghasilkan HTTP 409 pada pemicu. Pemicu UI dalam mode selain simulasi menghasilkan HTTP 403. MySQL tidak tersedia menghasilkan HTTP 503. Dashboard tidak beralih ke berkas JSON atau snapshot saat pembacaan gagal.

### Batas dokumen ini

Status komponen, keputusan yang masih terbuka, kebijakan penyimpanan versi, dan hal yang perlu diverifikasi pada layanan HUBNET asli semuanya dicatat di desain sistem. Dokumen ini tidak mengulanginya, sehingga bila status berubah hanya desain sistem yang diperbarui.
