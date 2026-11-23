# Desain Sistem: Data Checker Airline

## CQRS tahap 1

Jalur satu DB menjadi pembanding. Mode dua DB memisahkan sumber dan hasil.
Ingest merupakan satu-satunya penulis DB1. Registry sumber dan penanda selesai
disimpan bersama data pada DB1. Builder memakai akun SELECT pada DB1 dan akun
penulis pada DB2. API baca memakai akun SELECT pada DB2. Tidak ada fallback
JSON atau pembacaan silang ke DB1 dari API dashboard.

Sumber asli setiap ingest disimpan sebagai JSON tanpa kompresi pada
`source_records.payload` di DB1. DB2 memakai lima tabel hasil. Satu perubahan
kepemilikan kolom memisahkan sumber: `flights.record_payload` tidak disalin ke
DB2. SQL sumber dijalankan pada DB1; SQL hasil pemeriksaan tetap pada DB2.
Seluruh kolom hasil, indeks, jenis kunci, empat scope ringkasan, dan dokumen
tampilan per baris tetap sama dengan jalur satu DB.

| Informasi pada jalur satu DB | Pemilik pada mode dua DB | Bukti pelestarian |
| --- | --- | --- |
| `flights.record_payload` | DB1 `source_records.payload`, dengan key `run_id,row_no` | JSON asli disimpan; normalisasi ejaan hanya dilakukan saat membentuk hasil. |
| Identitas, tanggal, maskapai, rute dan penanda pada `flights` | DB2 `flights`, kolom bertipe yang sama | Tidak ada penyempitan jenis atau perubahan nilai hasil. |
| `flights.row_result` | DB2 `flights.row_result` | Semua key tampilan, teknis, dan duplikat dipertahankan. |
| `flags`, `nationality_entries`, `summaries` | DB2, tabel dan kolom yang sama | Hasil mapper, parser, flag, dan seluruh agregat tetap dapat diperiksa lewat SQL. |
| Metadata ingest | DB1 `source_runs` | UUID, urutan ingest, bulan permintaan, jumlah baris, waktu, dan status dipertahankan. |
| Metadata pemeriksaan dan publikasi | DB2 `runs`, dengan checkpoint sumber | Tidak ada metadata run yang dihapus saat payload bulan diganti. |

JSON pada DB1 memakai nama dan bentuk nilai pada sumber. Contohnya, ekspor lama
dapat memakai `PASSANGER` dan `details`; sumber baru dapat memakai `PASSENGER`
dan `PASSENGER_DETAIL`. Tabel hasil pada DB2 tetap memakai kontrak aplikasi yang
sama. Tidak ada aturan pemeriksaan yang disalin menjadi aturan SQL baru.

Perbandingan ini memakai implementasi satu DB asli, bukan prototipe dua DB
sebelumnya. Pemisahan tanggung jawab baca dan tulis disebut CQRS. Tujuannya
adalah membiarkan penerimaan sumber dan layanan dashboard pulih sendiri.
Kecepatan dan ukuran tetap harus dibuktikan dengan pengukuran.

| Bagian | NOW: satu DB asli | Kandidat tahap 1 |
| --- | --- | --- |
| Penerimaan | `worker.py` mengambil JSON, memeriksa, membuat laporan, lalu menyimpan sumber dan hasil. | `worker.py` memeriksa bentuk input dan bulan. Ia menyimpan sumber dan penanda selesai di DB1. Pemeriksaan kualitas berjalan terpisah. |
| Sukses ingest | Tidak ada commit sumber tersendiri. `write.publish()` menyimpan sumber, hasil, dan publikasi bersama. | Commit `source_records` dan `source_runs.status='completed'` menyelesaikan ingest. DB2 tidak dihubungi. |
| Pembentukan hasil | `pipeline.rows` dan `pipeline.reports` berjalan dalam worker penerimaan. | Proses `builder.py` membaca DB1 setiap lima detik. Fungsi pemeriksaan dan laporan tetap sama. |
| Penyimpanan | Satu MySQL dengan lima tabel. `flights` memuat sumber dan dokumen hasil. | DB1 memiliki dua tabel sumber. DB2 memiliki lima tabel hasil dan satu checkpoint. Tabel tambahan menetapkan kepemilikan dan kemajuan antarhost. |
| Hak SQL | Worker menulis sumber dan hasil pada koneksi yang sama. API hanya membaca. | Ingest menulis DB1. Builder memakai akun SELECT DB1 dan akun penulis DB2. API memakai akun SELECT DB2. |
| Dashboard | Browser meminta HTTP ke API; API membaca MySQL. | Browser meminta HTTP yang sama ke API; API membaca DB2 saja. |
| Bulan dan versi | Permintaan sesudah overview memakai `month,run_id`. Hasil lama yang dihapus memberi HTTP 410. | Pasangan dan HTTP 410 tetap sama. Checkpoint membedakan sumber menunggu, diproses, gagal, dan dilewati. |
| Penggantian bulanan | Publikasi baru mengganti payload lama pada bulan yang diminta. Semua metadata run tetap ada. | DB2 mengganti hasil secara utuh. Ingest memelihara sumber lama setelah publikasi terkonfirmasi. Bulan lain dan backup tetap ada. |
| DB1 gagal | Satu database gagal berarti sumber dan dashboard tidak tersedia. | Dashboard membaca hasil DB2 yang sudah terbit. Builder menunggu DB1 pulih. |
| DB2 gagal | Tidak ada database hasil terpisah. | Ingest tetap commit pada DB1. Builder melanjutkan setelah DB2 pulih. Dashboard memberi kegagalan yang jelas sampai DB2 pulih. |
| Operator | Launcher, `trigger_etl.py --month`, status UUID dan backup yang sudah ada. | Perintah tetap sama. Launcher menyalakan builder. CLI menunggu publikasi. Backup mencakup kedua DB. |

Host DB1 dan DB2 harus berbeda dalam penerapan target. Koneksi memakai host
dan port yang eksplisit. Tidak ada pergantian diam-diam ke database lokal.
Pengujian dua proses pada satu laptop membuktikan gangguan proses, bukan
hilangnya salah satu host produksi.

Ingest selesai setelah DB1 commit. Selesai ingest tidak berarti hasil sudah
terbit. Builder memproses sumber selesai dan menerbitkan hasil bulanan dengan
aturan semua atau tidak sama sekali. Checkpoint builder berada pada DB2.
Kegagalan DB2 tidak menghentikan ingest; kegagalan DB1 tidak menghentikan
pembacaan hasil DB2 yang sudah terbit. Versi lama yang diganti tetap memberi
HTTP 410. Saat tertinggal, builder memilih hasil sumber selesai terbaru per
bulan dan mempertahankan metadata sumber lain. Urutan ingest yang diberikan
DB1 menentukan versi; perubahan jam dan retry versi lama tidak boleh
mengalahkan urutan tersebut. Gangguan jaringan dicoba ulang.

Setelah DB2 mengonfirmasi publikasi, layanan ingest mencatat metadata hasil
pada `source_runs.delivery_metadata`. Layanan ingest lalu mengganti payload
sumber lama pada bulan yang sama. Aturan ini mengikuti penggantian bulanan
yang sudah ada. Metadata sumber tidak dihapus. Sumber yang belum terbit,
bulan lain, dan backup tetap disimpan. Builder tidak melakukan DELETE pada
DB1. Saat DB2 mati, sumber yang menunggu dapat menambah ukuran DB1. Ukuran
gabungan dan puncak ukuran selama antrean harus dilaporkan. Target ukuran, waktu, dan bukti penerimaan
dimiliki [runbook](runbook.md#cqrs-tahap-1). Catatan pelaksanaan bukan bukti
kelayakan produksi.

Migrasi awal memakai `db/cqrs_migration.py`. Alat ini membaca database lama
dengan snapshot SQL hanya-baca. Alat menyalin seluruh metadata run, sumber
yang masih tersedia, dan hasil ke dua tujuan kosong. Informasi hasil yang
sudah dihapus tetap menjadi metadata; alat tidak membuat sumber pengganti.
Nilai bertipe dan hash tiap tabel diperiksa sebelum hasil siap dipakai.
Penanda migrasi pada checkpoint DB2 memungkinkan pemulihan setelah DB1
selesai ditulis. Builder dapat membentuk kembali DB2 kosong dari DB1 saja.
Untuk hasil lama, pembentukan ulang harus cocok dengan hash hasil asal.
Untuk hasil baru, waktu publikasi dipertahankan bila konfirmasinya sudah
dicatat di DB1. Backup DB2 tetap diperlukan untuk metadata yang belum
sempat dikonfirmasi saat DB2 hilang seluruhnya.

## CQRS tahap 2 (perubahan 1)

Tahap 2 menggantikan kontrak lima tabel DB2 pada tahap 1 dengan tiga tabel hasil (`runs`, `flights`, `summaries`) ditambah `builder_checkpoints`, tanpa view kompatibilitas. Jalur satu DB (`schema.sql`) tetap memakai lima tabel.

- **`flags` dan `nationality_entries` dihapus dari DB2 (`dashboard_schema.sql`)**: keduanya tidak pernah dibaca API baca, dashboard, atau job mana pun.
- **Sumber fakta tetap lengkap**: daftar flag per baris dan agregat flag per maskapai/hari tersimpan di `flights.row_result` dan `summaries.payload`; rincian kebangsaan temuan ada di `flights.row_result.teknis.nat`, sedangkan sumber mentah lengkap (termasuk baris valid) dimiliki DB1 `source_records.payload`.
- **Builder & pemulihan**: `builder.py` memanggil `write.publish(..., include_source=False, include_detail_tables=False)` sehingga melewati pembentukan, penghapusan, penyisipan, dan rekonsiliasi kedua tabel tersebut. `cqrs_migration.py` memakai `LEGACY_TABLES` (5 tabel) saat menangkap snapshot DB lama dan `DASHBOARD_TABLES` (3 tabel: `runs`, `flights`, `summaries`) untuk salin, verifikasi, dan `restore_history()`.

Sistem sudah tersedia untuk pengembangan lokal. Dokumen ini menjelaskan keadaan sekarang dan membedakannya dari target produksi. Langkah menjalankan sistem dan bukti uji ada di [runbook](runbook.md), sedangkan aturan pemeriksaan ada di [persyaratan sistem](requirements.md).

## Batas penerapan

Dokumen ini menetapkan kontrak pengembangan lokal. Bukti pelaksanaan, perintah, port, dan pemulihan ada di [runbook](runbook.md). Kontrak HUBNET asli, deployment Docker/container, serta kapasitas produksi tetap perlu diverifikasi pada lingkungan target.

## Ringkasan

Sistem memeriksa data penumpang per bulan dan menyimpan versi hasilnya di MySQL. Browser memuat frontend statis dan meminta hasil melalui API baca; browser tidak menghubungi MySQL, fake HUBNET, atau layanan ETL langsung. Layanan kendali ETL menerima perintah privat bertoken dari CLI pemicu atau, hanya dalam simulasi, dari API baca. Binding port, jalur full lokal, dan pemeriksaan UI dicatat di [runbook](runbook.md).

Python, Uvicorn, FastAPI, dan MySQL tetap dipakai saat sistem dipindahkan. Yang belum diputuskan ialah mesin mana yang menjalankan setiap proses, apakah aplikasi dan database berada di mesin yang sama, alamat jaringan, perlindungan akses, pencadangan, jadwal bulan yang diambil, serta kebijakan retensi produksi di luar simulasi ini.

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
Task Scheduler -[interval lima menit, satu bulan, kendali simulation.py]-> trigger_etl.py
trigger_etl.py -[HTTP privat dengan token dan run_id]-> layanan ETL -[subprocess worker]-> worker Python
worker Python -[HTTP ke HUBNET asli, kontrak belum diverifikasi]-> HUBNET asli
worker Python -[SQL insert dan publikasi versi]-> MySQL
Browser -[HTTP GET aset]-> frontend statis
Browser -[HTTP GET JSON]-> API baca -[kueri SQL]-> MySQL
Penjadwal simulasi memakai mode rotate, latest, atau custom. Layanan dinyalakan manual.
```

Dalam simulasi, `backend/dev/fake_hubnet.py` menyajikan ekspor bulanan tanpa mengubah isinya. Layanan ETL mengambil sumber dan menerbitkan hasil ke MySQL; API baca tidak menjalankan worker. `POST /api/runs?month=YYYY-MM&run_id=<UUID>&source=hubnet` hanya menjadi pintu pemicu UI ketika `SIMULATION_MODE=true`, lalu API meneruskan perintah ke layanan ETL dengan token yang tidak pernah dikirim ke browser. Saat mode simulasi mati, pemicu UI ditolak dengan HTTP 403. CLI `trigger_etl.py` memakai layanan ETL secara langsung dengan bulan eksplisit. Task Scheduler simulasi memanggil CLI melalui kendali yang menyimpan UUID percobaan.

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
| Penjadwal | Task Scheduler memanggil kendali simulasi, lalu CLI dan layanan ETL. Satu bulan diproses setiap lima menit saat pengguna login Windows. |

Worker memakai modul Python di proses yang sama. Secara ringkas, `worker.py` memanggil `ingest.hubnet_client` dan `ingest.file_loader`, lalu `pipeline.rows` dan `pipeline.reports`, kemudian `db.write` dan `db.connection`. `etl_trace.py` mencatat rentang waktu. API baca berjalan sebagai proses terpisah dan memakai `db.read`; layanan kendali ETL juga terpisah dan mengatur pemanggilan worker. Fake HUBNET dan server frontend statis masing-masing merupakan proses HTTP terpisah saat simulasi.

## Data sumber dan perubahan bentuk

Ekspor JSON bulanan adalah berkas sumber. Fake HUBNET hanya mengirim byte yang dipilih; ia tidak membersihkan atau memfilter baris. Worker membaca respons HTTP lengkap, lalu mengubahnya menjadi DataFrame dan kolom bantu untuk menjalankan aturan. Nama lama `PASSANGER`, `PASSANGER_SEAT`, dan `details` dipetakan ke nama yang digunakan kode saat ini. Nilai sumber tetap dapat dilacak dan tidak diperbaiki diam-diam. Tanggal yang tidak terbaca tetap menjadi bukti untuk pemeriksaan; data dari bulan yang salah atau respons yang tidak lengkap menggagalkan pemuatan.

Pemeriksaan menghapus spasi ASCII di akhir kode maskapai untuk pengelompokan hasil. Rekaman sumber tetap menyimpan kode yang dikirim.

Satu percobaan memiliki UUID `run_id`. Setiap run baru mengunduh dan menghitung ulang sumber. Worker aktif tidak menghitung fingerprint input atau logika dan tidak mencari hasil identik. Pengunci MySQL mencegah worker bertumpuk. Penggantian hasil mengikuti kontrak penyimpanan di bawah.

## Data, retensi, dan audit MySQL

Lima tabel InnoDB mempertahankan hubungan berikut:

| Tabel | Fakta dan primary key | Hubungan dan batas |
| --- | --- | --- |
| `runs` | Satu pelaksanaan; PK `run_id`. Bulan, status, progres, waktu, kegagalan, versi schema, dan jumlah hasil. | `result_run_id` adalah FK legacy ke pemilik hasil. Metadata run tidak dihapus oleh ETL. |
| `flights` | Satu baris hasil; PK `(run_id,row_no)`. | FK ke `runs`. Posisi input menentukan `row_no`; ini bukan identitas penerbangan lintas run. |
| `flags` | Satu flag pada satu baris; PK `(run_id,row_no,flag_code)`. | FK ke `flights`. |
| `nationality_entries` | Satu entri kebangsaan pada satu baris; PK `(run_id,row_no,entry_no)`. | FK ke `flights`. Posisi entri tidak menjadi kode negara. |
| `summaries` | Satu dokumen agregasi; PK `(run_id,summary_key)`. | FK ke `runs`. Empat scope: global, airline, day, dan day_airline. |

`source_id` dan `source_ref_id` menyalin `id` dan `ref_id` sumber. Keduanya bukan PK atau FK dan tidak memiliki constraint unik. Identitas bisnis untuk pemeriksaan duplikat adalah `FLT_NUMBER + FLT_DATE + ORI + DEST`. Dua identitas sumber berbeda dapat menghasilkan kunci duplikat yang sama. Makna timestamp pada ekspor pengembangan belum membuktikan kontrak HUBNET asli.

### Kontrak penggantian bulanan

Worker menulis hasil baru pada UUID baru, lalu memeriksa jumlah baris. Dalam satu penerbitan, worker menghapus payload run terdahulu pada bulan yang sama, memberi `payload_deleted_at`, mengganti status aktif, dan menyelesaikan seluruh perubahan bersama. Urutan penghapusan mengikuti FK: flags, nationality_entries, flights, lalu summaries. Bulan lain tidak dihapus. Kegagalan sebelum commit membatalkan penulisan dan penghapusan hasil. Putus ketika commit memerlukan pemeriksaan UUID yang sama sebelum mencoba ulang.

Metadata `runs` tetap ada. `superseded` berarti pernah diterbitkan dan telah digantikan; `payload_deleted_at` menyatakan rincian hasilnya sudah dihapus. `published` adalah versi aktif. `running` dan `failed` tidak menjadi sumber angka dashboard. Kolom turunan `published_month` dan unique key `uq_one_public_run` membatasi satu versi aktif per bulan. Kolom turunan ini merupakan pengecualian teknis yang disengaja.

Kolom legacy `input_digest`, `processing_digest`, dan `result_run_id` dipertahankan. Run baru membiarkannya NULL. Reader masih menyelesaikan alias legacy ke pemilik satu tingkat, memeriksa bulan/schema/status, dan menolak pemilik yang hasilnya telah dihapus. Penggantian bulan menandai pemilik dan seluruh alias berhasil pada bulan itu. Rujukan pemilik lintas bulan menghentikan penggantian. Modul fingerprint dan konsolidasi legacy tetap tersedia sebagai alat kompatibilitas; keduanya bukan jalur worker aktif.

SHA-256 untuk kunci duplikat, nama pengunci, trace SQL, dan integritas backup tetap dipakai. Penghapusan pemeriksaan kesamaan input tidak mengubah fungsi tersebut.

### Audit ketergantungan dan normalisasi

Targetnya 3NF untuk inti relasional. Audit ini menilai struktur relasional dengan JSON sebagai satu nilai dokumen. Penilaian itu bukan bukti bahwa seluruh isi JSON telah dimodelkan secara relasional. Calon kunci dan ketergantungan harus dibenarkan dari aturan domain, bukan kebetulan data sampel.

| Tabel | Ketergantungan yang dapat dipertanggungjawabkan | Penilaian dan pengecualian |
| --- | --- | --- |
| `runs` | `run_id` menentukan atribut pelaksanaan. Bulan tidak menentukan run karena pemeriksaan dapat diulang. | Inti lifecycle memiliki kunci tunggal. `published_month` turunan dari status/bulan. Identitas owner dan record_count legacy membawa informasi hasil bersama. Karena pengecualian ini, jangan menyebut seluruh tabel murni 3NF. |
| `flights` | `(run_id,row_no)` menentukan nilai baris. Identitas sumber bukan calon kunci yang dijamin. | JSON sumber/hasil dan kolom pencarian menyimpan proyeksi yang dapat berulang. Label dan finding juga terkait aturan domain. Ini pengecualian dokumen hasil dan proyeksi baca; 3NF seluruh tabel belum terbukti. |
| `flags` | Seluruh key mengidentifikasi keanggotaan flag. Tidak ada atribut non-key. | Relasi inti memenuhi 3NF berdasarkan atribut dan aturan yang tersedia. Ini tidak membuktikan konsistensi isi flag terhadap JSON hasil. |
| `nationality_entries` | Key penuh menentukan nilai entri. Kode mentah, pemetaan, nilai numerik, dan hasil pemeriksaan dapat memiliki ketergantungan semantik. | Pemisahan antara fakta sumber dan hasil turunan perlu rancangan lebih lanjut. 3NF seluruh tabel belum terbukti. |
| `summaries` | Key penuh menentukan payload. Menurut format aplikasi, `summary_key` sendiri menentukan scope, maskapai, dan tanggal. | Ada indikasi ketergantungan parsial pada key gabungan. Ini agregasi tersimpan dengan pengecualian terjelaskan; jangan mengklaim 2NF/3NF penuh. |

Pada `summaries`, NULL berarti dimensi tidak berlaku: global tidak memakai maskapai/tanggal, airline hanya memakai maskapai, day hanya tanggal, dan day_airline memakai keduanya. Constraint pola NULL tidak menjamin isi key cocok dengan dimensi. Database juga belum memberi unique key terpisah untuk kombinasi dimensi. Audit data memeriksa kedua kondisi tersebut; hasil kuerinya dicatat di runbook.

Nilai maskapai/tanggal yang hilang pada sumber tetap masuk total global, tetapi dapat tidak membentuk kelompok. Karena itu jumlah kelompok tidak wajib sama dengan global. Jangan memperbaikinya dengan baris default buatan.

Belum ada migrasi pemecahan tabel untuk normalisasi. BCNF bukan sasaran wajib. Desain pemisahan berikutnya memerlukan daftar ketergantungan domain yang lengkap dan keputusan pengecualian per tabel. Migrasi simulasi hanya menambah penanda ketersediaan hasil.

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
| `GET /api/months` | Daftar bulan terbit, bulan default, dan `simulation_mode` untuk tombol simulasi di Admin. |
| `GET /api/overview?month=YYYY-MM&run_id=...` | Metrik, KPI, tren, scorecard, dan insight. `run_id` opsional; tanpa nilai itu API memilih versi terbit aktif, lalu mengembalikan identitas run yang dipilih. |
| `GET /api/findings?month=...&run_id=...` | Pencarian, filter, dan satu halaman ringkasan temuan. |
| `GET /api/flights/{row_no}?month=...&run_id=...` | Rincian satu penerbangan saat panel detail dibuka. |
| `GET /api/daily?month=...&run_id=...` | Rangkaian harian, dapat dibatasi maskapai. |
| `POST /api/runs?month=YYYY-MM&run_id=<UUID>` | Pintu pemicu UI yang hanya aktif ketika `SIMULATION_MODE=true`. API meneruskan perintah ke layanan ETL; worker tidak dijalankan di proses API. Jika mode simulasi mati, rute menolak permintaan dengan HTTP 403. |
| `GET /api/runs/status?run_id=<UUID>` | Status run tertentu. Jika hanya `month` yang diberikan, rute tetap mengembalikan status terbaru untuk bulan itu. Respons menyertakan `run_id`, `month`, `status`, `running`, `pct`, `fase`, `error`, dan `result_available`. |

Layanan kendali ETL yang privat menyediakan `POST /runs?month=YYYY-MM&run_id=<UUID>` dan `GET /runs/{run_id}`. Keduanya memerlukan `Authorization: Bearer <ETL_CONTROL_TOKEN>`. POST bersifat replay-safe untuk UUID yang sama dan baru menjawab HTTP 202 setelah worker memperoleh lock serta row `running` tersimpan di MySQL. Status GET mengacu ke run tepat tersebut. Token hanya berada di konfigurasi server, bukan di browser. CLI `backend/src/trigger_etl.py` memanggil layanan ini langsung, membuat satu UUID, dan memeriksa run yang sama tiap satu detik.

Endpoint KPI, metrics, trends, scorecard, dan insights yang lama masih tersedia sebagai pembaca kompatibilitas. Frontend memakai `month` dan `run_id` dari overview untuk menjaga semua permintaan tetap pada versi yang sama. Pemilihan bulan tidak menjalankan ETL. Hasil yang belum ada ditampilkan sebagai tidak tersedia; API atau database gagal tidak memicu fallback ke file lama.

Operator memilih satu kode di `mode.html`. Halaman `maskapai.html` memakai kode dari URL saat membaca ringkasan, tren, temuan, dan rincian. Tampilan ini dipakai untuk demo internal. Akses eksternal memerlukan autentikasi dan otorisasi berdasarkan identitas maskapai.

## Batas bukti produksi

Bukti perintah, trace ETL, pengujian unit/integrasi, dan angka dari run lokal dicatat di [runbook](runbook.md). Waktu lokal satu laptop bukan SLA atau kapasitas produksi. Kontrak HUBNET asli, penempatan layanan, dan simulasi ETL bersama pengguna di lingkungan deployment masih harus dibuktikan sebelum sistem dinyatakan siap produksi.

## Keputusan dan pemeriksaan yang tersisa

| Jenis | Hal yang perlu diselesaikan |
| --- | --- |
| Perlu diperiksa | Alamat dan rincian API HUBNET asli, autentikasi, bentuk respons, rincian penumpang, batas ukuran, kelengkapan transfer, waktu tunggu, dan aturan kirim ulang. |
| Perlu diuji di lingkungan target | Operasi penjadwal produksi, jadwal, pemilihan bulan, dan pemulihan setelah host restart. |
| Belum diputuskan | Mesin, jaringan, alamat layanan, akses, backup, pemulihan, serta pemilik operasi. |
| Perlu diuji | Deployment Docker/container, penggunaan memori, waktu muat, dan konsistensi versi ketika ETL serta pengguna berjalan bersamaan. |

Teknologi dan batas proses dipertahankan saat deployment. Retensi hasil mengikuti kontrak penggantian bulanan; metadata run tetap disimpan. Hasil pengujian lokal dijelaskan di [panduan pengujian](runbook.md), bukan dianggap sebagai kapasitas produksi.

## Alur data bulanan

Bagian ini menjelaskan batas proses yang digunakan pemisahan lokal. Fake HUBNET menyajikan satu berkas bulanan lewat HTTP. Layanan ETL mengatur worker Python, yang memeriksa data dan menerbitkan hasil ke MySQL. Browser mengambil frontend statis dan meminta ringkasan melalui API baca; ia tidak membaca berkas ekspor atau hasil JSON lama. Bukti bahwa seluruh batas ini berjalan bersama dicatat di [runbook](runbook.md).

### Batas penjelasan

Alur berikut membedakan pemicu simulasi dari pembacaan dashboard. API baca tidak menjalankan worker; pemicu browser hanya diteruskan ke layanan ETL saat mode simulasi diaktifkan. CLI memanggil layanan ETL secara langsung. Task Scheduler simulasi memanggil kendali bulanan lalu CLI layanan ETL.

### Proses dan sambungan yang benar-benar berjalan

```text
Disk sumber (ekspor JSON bulanan yang tidak diubah)
  -[pemetaan berkas untuk bulan yang ditetapkan]-> fake_hubnet.py, proses HTTP lokal
  -[HTTP POST /nle-udara/get-data-pax-airlines, Basic Auth, form month=YYYY-MM]-> layanan ETL api.etl_app, proses FastAPI
  -[subprocess worker dengan bulan dan run_id]-> worker.py, proses Python terpisah
       Extract: satu body HTTP lengkap, JSON array
       Transform: file_loader.normalize -[normalisasi tabel kerja]-> pipeline.rows -[pemeriksaan baris]-> pipeline.reports
       Load: db.write -[koneksi MySQL dan publikasi]-> lima tabel
  -[SQL write]-> MySQL 8.4 LTS, satu versi publik per bulan dan metadata semua run disimpan; payload lama bulan yang diganti dihapus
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

Default adalah bulan kalender terbesar yang berstatus published, sehingga memeriksa ulang Agustus sesudah September tidak memindahkan default. Overview memilih run_id sekali. Semua halaman, filter, deret maskapai dan detail memakai pasangan month/run_id tersebut; versi superseded dengan payload terhapus memberi HTTP 410. Satu respons yang sudah memegang snapshot baca dapat diselesaikan secara konsisten. Tidak menerima running/failed sebagai sumber tampilan.

Layanan ETL memastikan `GET_LOCK` didapatkan dan row run tersimpan sebelum menerima perintah sebagai HTTP 202. Setelah itu worker mengambil sumber, memeriksa data, dan menerbitkan hasil. Penguncian menolak run lain yang bertabrakan. Worker memulihkan usaha yang terputus, menyimpan progress, dan menolak bulan kosong, seluruh tanggal tak terbaca, atau tanggal terbaca di luar bulan yang diminta. Tanggal rusak pada sebagian baris tidak dibuang. Kelengkapan unduhan tidak sama dengan kualitas isian: data buruk tetap perlu dinilai, transfer sebagian harus ditolak.

Tombol simulasi dan CLI memeriksa SELURUH bulan yang dipilih. Tombol hanya tersedia ketika `SIMULATION_MODE=true`; API menolak pemicu dengan 403 ketika mode mati. API meneruskan pemicu ke layanan ETL, tidak menjalankan worker di proses API. CLI membuat UUID dan memantau run tepat itu setiap satu detik. Hasil publik lama boleh terlihat dengan keterangan run baru berjalan. Setelah berhasil, tampilan mengambil versi baru untuk bulan itu. Gagal berarti tidak menampilkan hasil sebagian. Run lain yang memegang lock: 409. MySQL tidak tersedia: 503. Parameter bulan salah: 422; bulan/versi/rekaman belum ada: 404.

### Waktu dan trace ETL

Worker memakai `backend/src/etl_trace.py` untuk mencatat waktu aksi. Format trace, urutan aksi, lokasi file, dan cara membaca durasi hanya dijelaskan di [runbook](runbook.md).

### Bentuk masukan dan modul lama

Satu respons bulanan merupakan bentuk masukan pada pengembangan lokal. Klien tanggal/pagination lama tetap ada untuk bentuk permintaannya sendiri dan tidak dipakai sebagai fallback.

`storage.py`, `check_service.py`, `jobs/export_snapshot.py`, `jobs/daily_ingest.py`, dan snapshot lama tetap tersimpan tetapi tidak dipanggil API/dashboard. Tidak ada fallback JSON, angka contoh, cache pada dashboard, atau penghapusan run. Rujukan legacy lewat `result_run_id` hanya dibaca selama payload pemilik tersedia. [Catatan pengujian](runbook.md) membedakan bukti nyata, fixture buatan, dan batas yang tersisa.

## Kontrak antarbagian

Dokumen ini hanya memuat kontrak antarbagian: masukan dan keluaran tiap komponen, perilaku API, serta cara versi dikunci. Alasan desain dan keputusan yang masih terbuka ada di desain sistem, langkah operasi di [runbook](runbook.md), dan definisi aturan kualitas di [persyaratan sistem](requirements.md).

### Jalur bulanan

| Komponen | Masukan | Keluaran / jaminan |
|---|---|---|
| `backend/dev/fake_hubnet.py` | Mapping eksplisit bulan ke path sumber | Menyajikan byte sumber melalui HTTP. Tidak menormalkan, membersihkan, atau menghapus baris. |
| `ingest/hubnet_client.fetch_month(month)` | Bulan `date` dari worker | Satu respons HTTP lengkap sebagai daftar objek. Error HTTP, JSON tidak sah, bentuk salah, dan array kosong menggagalkan run. Tidak fallback ke pagination lama. |
| `ingest/file_loader.normalize(records)` | Respons array sumber | DataFrame dengan nama kolom dan kolom bantu numerik; nilai mentah tetap ada. Tanggal tidak terbaca menjadi `NaT`, tidak dibuang. |
| `pipeline.rows.build(frame, progress=None)` | DataFrame ternormalisasi dengan indeks unik | `CheckedRows` memuat tabel pemeriksaan, flag, rincian kebangsaan, dan `submitted_airline_codes` untuk kode yang dipangkas. Indeks mengaitkan rincian ke baris sumber. Fungsi tidak menyimpan data atau mengubah input pemanggil. |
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

Untuk satu bulan, hanya satu run berstatus `published`. Metadata versi lama tetap tersimpan dengan status `superseded`. Worker memakai `GET_LOCK` dan menyiapkan payload baru sebelum mengubah hasil lama. Worker memilih UUID run lama untuk bulan sasaran, menghapus payloadnya sesuai urutan foreign key, lalu memasukkan payload baru dalam batch. Penghapusan, pengisian, dan penerbitan memakai prinsip semua atau tidak sama sekali. Jika penulisan gagal sebelum commit, rollback mengembalikan hasil lama. Jika klien kehilangan koneksi saat commit, periksa `run_id` sebelum mengulang.

### API yang digunakan frontend

| Rute | Hasil dan perilaku |
| --- | --- |
| `GET /api/months` | `months` terbit menurun, `default_month` kalender terbaru, dan top-level `simulation_mode`; kosong berarti months [] dan default_month null |
| `GET /api/overview?month=2026-08&run_id=...` | `run_id` opsional; meta {month,run_id,published_at,source_stamp}, kpis, metrics/metric_counts, daily, scorecard, insights |
| `GET /api/overview?month=2026-08&airline=JT` | `meta`, `scorecard` untuk JT, serta Kelengkapan, Kesesuaian, Kewajaran, dan Keunikan gabungan dalam `metrics`. Daftar `scorecard` kosong jika kode tidak tersedia pada bulan itu. |
| `GET /api/findings?month=...&run_id=...` | Filter mark/airline/q/from_date/to_date, offset/limit. Ringkasan tanpa teknis atau anggota duplikat; row_no disertakan |
| `GET /api/findings?...&view=technical` | Detail teknis satu halaman sekaligus |
| `GET /api/findings?...&airline=JT&airline_view=true` | Temuan JT. Mode teknis menyertakan nilai kiriman dan kode temuan. Daftar anggota duplikat hanya diperiksa pada rute rincian. |
| `GET /api/flights/{row_no}?month=...&run_id=...` | Satu rincian penuh untuk panel terbuka |
| `GET /api/flights/{row_no}?month=...&run_id=...&airline=JT` | Rincian hanya jika baris milik JT. Baris di luar cakupan mendapat HTTP 404. Daftar anggota duplikat disertakan jika seluruh anggota terverifikasi milik JT. |
| `GET /api/daily?month=...&run_id=...&airline=GA` | Hanya deret harian GA |
| `POST /api/runs?month=2026-08&run_id=<UUID>&source=hubnet` | Pemicu UI simulasi yang diproxy ke layanan ETL. Rute hanya aktif jika `SIMULATION_MODE=true`; selain itu HTTP 403. API tidak menjalankan worker. |
| `GET /api/runs/status?run_id=<UUID>` | Status tepat run tersebut, dibaca langsung dari MySQL, dengan `run_id`, `month`, `status`, `running`, `pct`, `fase`, `error`, `result_available`. |
| `GET /api/runs/status?month=2026-08` | Jalur kompatibilitas untuk status terbaru bulan itu. |

Layanan privat `api.etl_app` menyediakan `POST /runs?month=YYYY-MM&run_id=<UUID>` dan `GET /runs/{run_id}`. Kedua rute memerlukan header `Authorization: Bearer <ETL_CONTROL_TOKEN>`. POST menerima UUID yang sama secara replay-safe dan hanya menjawab 202 setelah lock diperoleh dan row run tersimpan. Browser tidak pernah mengetahui token atau memanggil rute privat.

Parameter `month` memilih bulan dan `run_id` memilih versi; keduanya harus cocok. Frontend selalu meneruskan pasangan itu dari overview. Tanpa konteks tersebut, endpoint kompatibilitas `kpis`, `metrics`, `trends`, `scorecard`, dan `insights` membaca bulan kalender terbit terbaru, dan pembacaannya dibatasi scope yang diperlukan. Versi yang payloadnya telah dihapus memberi HTTP 410 dengan kode `RESULT_REPLACED`. Dashboard membatalkan permintaan versi itu, membersihkan angka, dan menyediakan tombol Muat hasil terbaru. Tindakan itu memuat katalog bulan dan overview sebelum menetapkan pasangan month/run_id baru. Semua respons memakai `Cache-Control: no-store`.

Parameter bulan salah menghasilkan HTTP 422. Bulan, versi, atau rekaman yang tidak dikenal menghasilkan HTTP 404; versi yang hasilnya telah dihapus menghasilkan HTTP 410. Run lain yang memegang pengunci menghasilkan HTTP 409 pada pemicu. Pemicu UI dalam mode selain simulasi menghasilkan HTTP 403. MySQL tidak tersedia menghasilkan HTTP 503. Dashboard tidak beralih ke berkas JSON atau snapshot saat pembacaan gagal.

Query demo dengan kode kosong atau nilai `Semua Maskapai` mendapat HTTP 422. Parameter `airline_view=true` juga mewajibkan satu kode.

### Batas dokumen ini

Status komponen, keputusan yang masih terbuka, kebijakan penyimpanan versi, dan hal yang perlu diverifikasi pada layanan HUBNET asli semuanya dicatat di desain sistem. Dokumen ini tidak mengulanginya, sehingga bila status berubah hanya desain sistem yang diperbarui.

## Kontrak kendali simulasi

Task Scheduler memanggil `backend/dev/simulation.py tick`. Kendali menyimpan konfigurasi dan posisi di `backend/results/simulation/`, terpisah dari data dashboard. Mode rotate memproses daftar bulan dari paling lama dan berulang. Mode latest memakai bulan terbesar pada sumber, bukan tanggal laptop. Mode custom memakai satu bulan yang sudah dipetakan. Setiap pemicu menjalankan paling banyak satu bulan. Perubahan mode berlaku setelah percobaan tertunda selesai; memilih rotate mengembalikan posisi ke bulan tertua.

UUID disimpan sebelum permintaan HTTP. Koneksi tidak pasti mempertahankan UUID; status gagal melepas UUID dan mencoba bulan yang sama pada interval berikutnya. Status published atau superseded membuktikan percobaan pernah berhasil dan memajukan posisi. Tidak ada antrean pemicu tertinggal. Pengunci worker dan larangan instance scheduler bertumpuk tetap berlaku. Penghentian menonaktifkan pemicu berikutnya dan membiarkan worker aktif selesai. Perintah operasi dimiliki runbook.
