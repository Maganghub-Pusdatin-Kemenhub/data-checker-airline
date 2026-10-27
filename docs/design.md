# Desain Sistem: Data Checker Airline

**Status snapshot: 27 Oktober 2026.** Jalur pengembangan melalui HTTP, worker, MySQL, API, dan dashboard sudah tersedia dan pernah diuji lokal. Otomatisasi Windows Task Scheduler belum dipasang. Kontrak HUBNET asli, penempatan server produksi, dan kapasitas produksi belum terbukti. Rincian cara menjalankan dan bukti yang lebih lengkap ada di [pipeline bulanan](data_pipeline.md), [runbook](runbook.md), dan [catatan pengujian](testing.md).

## Ringkasan

Sistem mengambil satu berkas ekspor bulanan melalui layanan HTTP fake HUBNET, menormalkan dan memeriksa seluruh baris dalam proses ETL Python, lalu menerbitkan satu versi hasil ke MySQL. FastAPI yang dijalankan Uvicorn membaca MySQL dan melayani dashboard; JavaScript menampilkan hasil pada browser. Memilih bulan dan memfilter dashboard hanya membaca hasil yang sudah terbit. Tombol pemeriksaan masih dapat memulai ETL untuk pengujian lokal, sedangkan tujuan operasi rutin adalah penjadwal menjalankannya tanpa menunggu pengguna.

Python, Uvicorn, FastAPI, dan MySQL tetap dipakai saat sistem dipindahkan. Yang belum diputuskan ialah mesin mana yang menjalankan setiap proses, apakah aplikasi dan database berada di mesin yang sama, alamat jaringan, perlindungan akses, pencadangan, jadwal bulan yang diambil, serta aturan retensi.

## Alur saat ini dan tujuan operasi

```text
PERSIAPAN HASIL
Windows Task Scheduler [TARGET, belum dipasang]
  -> worker.py, proses Python satu kali
  -> HTTP ke fake HUBNET lokal (ekspor asli bulanan)
  -> normalisasi -> aturan -> label -> laporan
  -> MySQL (lima tabel; versi lengkap)

PEMBACAAN PENGGUNA
Browser -> HTTP -> FastAPI/Uvicorn -> SQL baca -> MySQL
Browser <- HTTP <- FastAPI/Uvicorn <- hasil terbit
```

Pada simulasi sekarang, `backend/dev/fake_hubnet.py` menyajikan ekspor asli tanpa mengubahnya. API dan dashboard membaca MySQL tanpa fallback ke JSON atau snapshot. Tombol lokal dapat meminta worker subprocess dan menunggu hasilnya. Task Scheduler lima menit sudah dipilih untuk simulasi otomatis, tetapi belum dipasang. Dalam operasi rutin yang dituju, Scheduler memulai worker; pengguna membuka dashboard dan tidak perlu menekan tombol atau menunggu ETL.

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
| Windows Task Scheduler | Target dipilih untuk interval lima menit, belum dipasang atau diuji sebagai pekerjaan terjadwal. |

Worker memakai modul Python di proses yang sama. Secara ringkas, `worker.py` memanggil `ingest.hubnet_client` dan `ingest.file_loader`, lalu `pipeline.rows` dan `pipeline.reports`, kemudian `db.write` dan `db.connection`. `etl_trace.py` mencatat rentang waktu. FastAPI berjalan sebagai proses terpisah dan memakai `db.read`. Fake HUBNET adalah proses HTTP terpisah saat simulasi.

## Kontrak data dan perubahan bentuk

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

Trace ETL mencatat aksi dari pemilihan konfigurasi dan koneksi hingga HTTP, transformasi, setiap kelompok aturan, laporan, kueri/batch SQL, publikasi, dan cleanup. Catatan disimpan di `backend/results/etl-traces/` untuk diagnosis, tidak dibaca dashboard, dan tidak memasukkan kredensial atau isi penumpang. Trace lengkap dan angka run tertentu dirujuk di [katalog aksi](etl-actions.md) dan [catatan pengujian](testing.md). Waktu lokal satu laptop bukan SLA atau kapasitas produksi.

CI menjalankan pytest dan pemeriksaan galat Python di Ubuntu serta Windows. Job CI biasa tidak menyediakan MySQL layanan; integrasi MySQL memerlukan opt-in lokal. Tes browser dan beban yang pernah dijalankan adalah pemeriksaan lokal terpisah, bukan bagian dari jaminan CI.

## Yang belum diputuskan atau dibuktikan

- Kontrak HUBNET asli: endpoint, autentikasi, bentuk respons, `PASSENGER_DETAIL`, kelengkapan transfer, dan aturan kiriman ulang.
- Mesin, OS, CPU, RAM, disk, jaringan, alamat layanan, autentikasi dashboard, dan pemilik operasi database.
- Bulan yang dijadwalkan pada tiap interval, kebijakan retry/jadwal terlewat, serta refresh browser setelah hasil baru terbit.
- Backup, retensi/penghapusan versi, batas volume, dan SLA.
- Instalasi dan pembuktian Windows Task Scheduler pada mesin target.
- Pengukuran penggunaan memori dan uji beban pada perangkat deployment.

Tujuan perpindahan tetap memakai teknologi serta batas proses yang sama, dengan perubahan konfigurasi dan adapter sumber yang terlokalisasi. Kesiapan tujuan itu baru dapat dinyatakan setelah kontrak sumber dan operasi mesin target diverifikasi.
