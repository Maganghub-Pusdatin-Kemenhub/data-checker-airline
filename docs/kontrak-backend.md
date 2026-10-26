# Kontrak awal backend: Alief dan Saepul

Tanggal: 26 Oktober 2026. Pemilik kontrak: Alief.

Dokumen ini menghubungkan pekerjaan Alief dan Saepul tanpa mengharuskan keduanya mengedit berkas yang sama. Alief menyediakan perhitungan, penulisan MySQL, dan worker; Saepul menyediakan sumber data dan pembacaan untuk dashboard. Satu run berarti satu usaha pemeriksaan untuk satu bulan: hasil setiap usaha disimpan terpisah, tetapi pembaca MySQL hanya memilih satu hasil yang berhasil dipublikasikan untuk bulan itu. Skema dan fixture sudah lulus pemeriksaan pada MySQL 8.4.13 lokal; uji integrasi writer/worker aplikasi sudah lulus pada MySQL 8.4.13. API saat ini tetap memakai JSON.

## 1. Status dan batas pekerjaan

| Bagian | Status |
| --- | --- |
| `pipeline/rows.py`, `pipeline/reports.py` | ADA: perhitungan dalam memori, memakai ulang modul domain |
| `services/check_service.py` | ADA: adapter lama tetap memuat ekspor, menghitung, lalu menyimpan JSON |
| `db/schema.sql` | ADA: lima tabel, berhasil dibuat dan diperiksa pada MySQL 8.4.13 lokal |
| `db/development.sql` | ADA: data buatan dari fixture enam rekaman, berhasil dimuat dan diperiksa |
| `db/connection.py`, `db/write.py` | ADA: Connector/Python resmi, penulisan dan publikasi; uji MySQL aplikasi lulus |
| `db/read.py` | Bagian Saepul; tidak ditambahkan melalui A3/A4 |
| `worker.py`, pengunci MySQL | ADA: worker satu kali melalui perintah; pemicu API tetap ditunda |
| API dan frontend | Jalur yang ada tetap berlaku; belum dipindahkan ke MySQL |

MySQL 8.4.13 dipasang oleh Alief dan dipakai untuk uji skema lokal. Alief memilih driver resmi `mysql-connector-python` dan pengunci MySQL `GET_LOCK`. Versi paket yang terpasang saat implementasi adalah 9.7.0. Koneksi aplikasi membaca `MYSQL_HOST`, `MYSQL_PORT`, `MYSQL_DATABASE`, `MYSQL_USER`, `MYSQL_PASSWORD` dari environment atau `backend/.env`; contoh tanpa kredensial ada di `backend/.env.example`. Tidak ada pembuatan tabel atau pemuatan fixture otomatis saat worker dimulai.

## 2. Batas perhitungan yang sudah tersedia

```python
from pipeline import rows, reports

checked = rows.build(frame)
report = reports.build(checked)
```

`frame` adalah tabel pandas setelah normalisasi, bukan daftar respons HTTP. Nama kolom mengikuti `ingest/file_loader.py`: ejaan `PASSENGER`, `PASSENGER_SEAT`, `PASSENGER_DETAIL`; `FLT_DATE` sudah diurai menjadi datetime pandas atau `NaT`. Kolom numerik asli tetap ada; kolom bantu `_N` boleh belum ada dan akan dihitung pada salinan tabel. Indeks wajib unik; boleh tidak berurutan. Indeks menghubungkan flag dan rincian kebangsaan, bukan identitas penerbangan di database.

`CheckedRows` menyediakan `frame`, `flags`, dan `nationalities`. Fungsi `rows.build()` menyalin tabel sebelum menjalankan aturan sehingga tidak menambahkan kolom pada tabel pemanggil. Daftar detail tidak diubah oleh tahap ini. `reports.build()` mengembalikan `kpis`, `metrics`, `daily`, `daily_by_airline`, `scorecard`, `findings`, `valid_rows`, sampel kedua daftar, `findings_total_by_airline`, `insights`, dan `sumber_stempel`.

Kedua fungsi tidak memuat berkas, membaca konfigurasi, menyimpan hasil, atau mengubah status run global. Keduanya menerima parameter opsional `progress`, fungsi dengan masukan `(fase: str, persen: int)` untuk pelaporan kemajuan oleh pemanggil. Kegagalan diteruskan ke pemanggil; belum ada retry atau publikasi di tahap ini. Metadata usaha, seperti ID run, waktu mulai, sumber, dan fingerprint, tetap tugas adapter atau worker.

Pemanggilan lama `check_service.run_check(data_path=None, df=None, source="file")` tetap tersedia dan tetap menyimpan JSON. Jangan memanggilnya lalu menambah penulisan MySQL untuk mendapatkan perhitungan saja. Writer A3 memakai `checked` dan `report` dari dua fungsi di atas.

Worker membawa bulan permintaan secara eksplisit. Sumber kosong, semua tanggal tidak terbaca, atau tanggal terbaca di luar bulan permintaan menggagalkan usaha dan mempertahankan hasil publik lama. Ini penghentian aman pengembangan, bukan kebijakan skor kosong produksi. Sebagian tanggal tidak terbaca tetap boleh disimpan sebagai temuan dengan tanggal NULL; ringkasan harian tidak membuat tanggal rekaan untuk baris tersebut.

### Angka yang wajib dipertahankan

- Kewajaran memakai flag `WARN_*`, meskipun label akhir rekaman `Tidak Sesuai`. KPI Warning tetap mengikuti label Warning.
- `metric_counts` berisi `passed` dan `eligible` untuk setiap metrik. Jumlahkan hitungan dahulu sebelum menghitung persentase lintas hari atau maskapai.
- Gunakan `domain.scorecard.metric_percentage()` untuk hitungan; jangan memakai pembulatan SQL yang berbeda. Pembulatan satu desimal mengikuti pembulatan ke genap ketika tepat setengah.
- Penyebut nol menghasilkan `null`, bukan 0 atau 100. Hasil lama tanpa hitungan tidak mendapat skor agregat dengan rumus lama.
- Empat metrik dan prioritas dua penanda tidak berubah. Pertanyaan mentor dan kebijakan skor data kosong tetap terbuka.

## 3. Draf penyimpanan MySQL

Keputusan Alief, 26 Oktober 2026: simpan setiap hasil secara terpisah dan tampilkan hasil terbaru yang berhasil. Ini menambah penggunaan ruang, tetapi menjaga bukti dan tidak membutuhkan tebakan tentang aturan resend HUBNET. Muat ulang bulan yang sama boleh menambah versi tersimpan; versi publik tetap hanya satu, sehingga angka dashboard tidak dijumlahkan lintas versi.

Semua tabel memakai InnoDB dan `utf8mb4_bin`. Waktu operasional `DATETIME(6)` ditulis dalam UTC. `period_month` adalah tanggal pertama bulan yang diminta, bukan tanggal minimum hasil sumber. Kode dan ID sumber dipertahankan; kolom filter memiliki batas panjang dalam DDL. Data yang melebihi batas harus menggagalkan pemuatan secara jelas pada A3, bukan dipotong diam-diam. ID sumber disimpan sebagai teks tanpa klaim ukuran atau keunikan produksi.

| Tabel | Isi dan identitas | Kegunaan pembaca |
| --- | --- | --- |
| `runs` | PK `run_id` berupa UUID teks 36 karakter untuk jalur MySQL; bulan, sumber, status, waktu, kemajuan, kegagalan, versi bentuk hasil, stempel sumber, jumlah baris | Memilih versi publik dan membaca status |
| `flights` | PK `(run_id, row_no)`; nomor urut 1-based pada input run; ID sumber, maskapai/rute/tanggal, dua penanda, duplikat, kelompok duplikat, `record_payload` dan `row_result` | Filter, pencarian, halaman, dan detail |
| `nationality_entries` | PK `(run_id, row_no, entry_no)`; urutan 1-based rincian, kode dan jumlah asli, kode pemetaan, angka terurai dan flag pemeriksaan | Menelusuri rincian tanpa menukar penerbangan |
| `flags` | PK `(run_id, row_no, flag_code)`; hanya flag `MISS_*`, `FORMAT_*`, `WARN_*` yang menyala | Rincian jenis masalah dan pemeriksaan rekonsiliasi |
| `summaries` | PK `(run_id, summary_key)`; cakupan global/maskapai/hari/hari-maskapai dan `payload` JSON | Membaca ringkasan yang dihitung domain |

FK, yaitu hubungan wajib antartabel, menghubungkan semua hasil ke `runs`, serta flag dan kebangsaan ke baris `flights` pada run yang sama. Tidak ada penghapusan otomatis. Indeks mendukung pemilihan run per bulan, filter maskapai/tanggal/penanda, kelompok duplikat, kode flag, kode kebangsaan, dan cakupan ringkasan. Pencarian substring masih memerlukan pembatasan ke run/filter yang dipilih; tidak ada klaim performa produksi atau penambahan mesin pencarian.

`record_payload` menyimpan nilai rekaman normalisasi dalam JSON, bukan salinan respons HTTP mentah yang belum tersedia. Nilai bukan angka tetap disimpan apa adanya; datetime diubah ke teks ISO dan nilai tidak tersedia ke JSON null. Penyimpanan respons mentah tetap pertanyaan terpisah. `row_result` menyimpan satu objek tampilan keluaran domain per penerbangan, sesuai bentuk temuan atau Valid saat ini, agar migrasi pembacaan tidak membutuhkan mesin aturan atau formatter baru. Ini menambah sebagian pengulangan nilai tampilan; belum merupakan pemisahan daftar dan detail. Bukti rinci tetap dapat ditelusuri lewat tabel relasional dan payload rekaman.

ID sumber tidak unik di skema. Kunci penerbangan bisnis `FLT_NUMBER + FLT_DATE + ORI + DEST` juga bukan unique key. `duplicate_group` adalah SHA-256 JSON array empat nilai tersebut, UTF-8 dengan pemisah `,` dan `:`, tanpa spasi; tanggal memakai ISO. Isi hanya untuk baris yang menurut pemeriksa merupakan duplikat, selain itu NULL. Jangan memakai hash ini untuk menghapus kiriman. Pemetaan `row_no` dan `entry_no` harus dibuat dari posisi input dan indeks `checked`, bukan dengan mencari baris berdasarkan ID sumber.

### Bentuk tabel ringkasan

| `scope` | `summary_key` | `payload` |
| --- | --- | --- |
| `global` | `global` | Objek dengan `kpis`, `metrics`, `insights`, `findings_total_by_airline` |
| `airline` | `airline:<kode>` | Satu objek `scorecard`, termasuk hitungan metrik, flag, dan kebangsaan |
| `day` | `day:YYYY-MM-DD` | Satu objek `daily`, termasuk `metric_counts` |
| `day_airline` | `day_airline:YYYY-MM-DD:<kode>` | Satu objek `daily_by_airline`, termasuk `metric_counts` |

Kolom `airline_code` dan `summary_date` diisi sesuai cakupan, NULL bila tidak berlaku. Semua payload berasal dari hasil domain yang sama. SQL tidak menghitung ulang aturan atau merata-ratakan persentase. Pemilihan tanggal memerlukan penggabungan hitungan harian sesuai kontrak metrik di atas.

### Publikasi dan kegagalan: implementasi A3/A4

Status adalah `running`, `published`, `superseded`, `failed`. `published` berarti satu hasil yang sedang dipakai untuk bulan tersebut; `superseded` berarti hasil berhasil yang sudah digantikan. Kolom generated `published_month` hanya berisi bulan untuk status `published`; unique index menolak dua versi publik untuk bulan yang sama. Ini pagar integritas, bukan pengganti lock worker.

1. Worker membuat UUID baru dan menyimpan usaha berstatus `running` terlebih dahulu. Usaha ini terlihat pada status, bukan pada laporan dashboard.
2. Di bawah pengunci worker A4, A3 menulis penerbangan, flag, kebangsaan, dan ringkasan dalam satu unit penyimpanan semua atau tidak sama sekali. Setelah rekonsiliasi berhasil, tandai hasil publik lama pada bulan itu `superseded`, lalu hasil baru `published` dalam unit yang sama; isi waktu selesai dan publikasi. COMMIT membuat semuanya terlihat bersama.
3. Jika salah satu langkah gagal, ROLLBACK membatalkan seluruh hasil baru dan pergantian status lama. Catat `failed`, pesan kesalahan, dan waktu selesai melalui penulisan status terpisah. Jangan menandai `published` sebelum semua hasil lengkap.
4. Jika proses mati sebelum sempat mencatat gagal, status mungkin tetap `running`. Worker berikutnya yang berhasil memperoleh pengunci database menandainya `failed` sebelum membuat usaha baru. Koneksi yang kehilangan pengunci tidak disambung ulang untuk melanjutkan publikasi.

Urutan publikasi diserialkan oleh lock A4; pemegang lock menyelesaikan pemrosesan dan publikasi sebelum run berikutnya. Jangan mengandalkan timestamp saja untuk memilih pemenang run bersamaan. Retry dengan `run_id` yang sama tidak boleh menambah baris kedua: PK menolak duplikasi dan writer mendatang harus memeriksa status sebelum mencoba ulang. Usaha baru memakai UUID baru dan tetap dipisahkan. Ini tidak menetapkan kebijakan koreksi/resend HUBNET.

Pembaca memilih `status='published' AND period_month=...`, lalu memakai `run_id` tersebut untuk SEMUA kueri pada satu respons. Jangan menjumlahkan seluruh isi tabel tanpa pembatas run. Bulan belum tersedia berarti tidak ada run publik, berbeda dengan run publik berisi nol penerbangan. Run berjalan/gagal tidak menggantikan hasil publik. Konsistensi antarpermintaan dashboard, nama parameter bulan, dan cara mengirim identitas versi perlu kontrak HTTP bersama frontend sebelum B4; belum ada field API baru melalui pekerjaan ini.

Saepul mempertahankan endpoint dan field respons yang sudah dipakai frontend. `/api/findings` memakai `mark`, `airline`, `q`, `from_date`, `to_date`, `offset`, `limit` dan mengembalikan `{rows, total, offset, limit, pages}`. Hitung `total` setelah filter sebelum pemotongan halaman; tab Valid memakai `is_finding=0`, tab temuan memakai definisi penanda pada daftar temuan. Urutan saat ini tanggal menaik dengan tanggal tidak terbaca di akhir, lalu ID sumber menaik; tambahkan `row_no` sebagai pengikat urutan bila ID sumber sama. Pencarian mempertahankan substring tanpa membedakan huruf besar/kecil pada judul, rute, dan maskapai. Dalam SQL, `%` dan `_` dari masukan pencarian bukan wildcard pengguna; nilai filter selalu memakai parameter terikat. Isi `row_result` dipakai untuk bentuk respons, bukan seluruh `record_payload` dikirim otomatis ke browser.

## 4. Menyiapkan dan memeriksa data pengembangan

Prasyarat: server dan klien MySQL 8.4 LTS milik pengembang. Jangan menjalankan pada database kantor atau database berisi data. Skema tidak memilih database dan sengaja gagal bila tabel sudah ada; tidak ada DROP atau migrasi otomatis. Jalankan melalui klien interaktif, dari akar repo:

```sql
CREATE DATABASE airline_checker_dev CHARACTER SET utf8mb4 COLLATE utf8mb4_bin;
USE airline_checker_dev;
SOURCE backend/src/db/schema.sql;
SOURCE backend/src/db/development.sql;
```

Masuk menggunakan `mysql --user=<akun-lokal> --password`; jangan menaruh sandi dalam perintah yang dibagikan. DDL atau perintah pembuatan tabel bukan bagian dari uji rollback data. Untuk mengulang setup, gunakan database pengembangan baru; dokumen ini tidak memerintahkan penghapusan database.

Fixture SQL berasal dari `backend/tests/fixtures/sample_records.json`, memakai perhitungan domain. Seluruh angka berikut adalah DATA UJI BUATAN: dua versi masing-masing enam rekaman, ditambah satu usaha gagal tanpa hasil. Total tersimpan 12 penerbangan, tetapi publik hanya enam; KPI publik lengkap 3, tidak lengkap 1, valid 1, tidak sesuai 1, warning 1, duplikat 2, penumpang 240, temuan 5. Metrik fixture: 75,0 / 75,0 / 75,0 / 66,7; skor 72,9. Bukan angka ekspor atau kapasitas produksi.

```sql
SELECT status, COUNT(*) FROM runs GROUP BY status;
-- Satu published, satu superseded, satu failed.
SELECT COUNT(*) FROM flights;
-- 12.
SELECT COUNT(*) FROM flights f JOIN runs r ON r.run_id=f.run_id
WHERE r.period_month='2026-08-01' AND r.status='published';
-- 6, bukan 12.
SELECT s.payload FROM summaries s JOIN runs r ON r.run_id=s.run_id
WHERE r.period_month='2026-08-01' AND r.status='published'
AND s.summary_key='global';
-- KPI dan metrics sesuai angka fixture di atas.
SELECT COUNT(*) FROM flights f JOIN runs r ON r.run_id=f.run_id
WHERE r.status='published' AND f.is_finding=1;
-- 5; filter tab Valid memakai is_finding=0, hasilnya 1.
SELECT COUNT(*) FROM runs WHERE period_month='2026-09-01' AND status='published';
-- 0: bulan belum tersedia.
```

VERIFIED, 26 Oktober 2026: Alief menjalankan skrip SQL melalui klien lokal MySQL 8.4.13, dan log hasilnya diperiksa. Database uji terpisah `airline_checker_dev_check_20261026_ecb05e82` memuat data buatan saja. Lulus: pembuatan lima tabel; penyimpanan dua versi dengan enam baris publik; KPI/skor/hitungan metrik; filter temuan/Valid/Warning/maskapai/tanggal; bulan belum tersedia dan bukti duplikat; penolakan PK ganda; penolakan flag tanpa penerbangan melalui FK; penolakan dua versi publik satu bulan; serta rollback kegagalan publikasi yang mempertahankan hasil publik sebelumnya. Skrip dan log lokal berada di `backend/results/mysql-schema-verify.sql` dan `.log`, diabaikan Git. Ini pemeriksaan SQL langsung, bukan tambahan kasus pytest atau bukti writer/worker aplikasi sudah berjalan. Review kontrak A1 tetap dilakukan sebelum B3 bergantung padanya.

## 5. Kepemilikan dan langkah berikutnya

Alief memiliki `domain/`, `pipeline/`, skema, koneksi dan writer database, worker, `check_service.py`, `storage.py`, serta ekspor snapshot. Saepul memiliki `ingest/`, reader database, `report_service.py`, `api/app.py`, dan adapter `jobs/`. Frontend tetap pemilik halaman dan JavaScript. `config.py`, dependensi, `.env.example`, `backend/tests/conftest.py`, fixture bersama, `pytest.ini`, dan workflow CI dikoordinasikan melalui Alief; jangan diubah bersamaan tanpa penyerahan file.

Alief memelihara uji aturan, skor/temuan, pipeline, penyimpanan/ekspor. Saepul memelihara uji klien sumber dan API. `test_loading_and_nationalities.py` masih mencampur normalisasi dan pemetaan domain: sepakati giliran sebelum menyentuh file itu. Tidak perlu memecahnya hanya untuk memulai pekerjaan sekarang.

Uji bersama sekarang memblokir HTTP sungguhan, termasuk localhost. Saat B1 menambahkan uji simulator HTTP, Saepul mengusulkan perubahan fixture kepada Alief agar hanya server uji loopback yang diizinkan pada uji tersebut; jangan menonaktifkan blokir jaringan untuk seluruh suite. Uji API yang memakai laporan dalam memori tidak membuktikan integrasi MySQL atau worker.

Langkah berikut: review serahan bersama pekerjaan Saepul setelah kedua PR tersedia. Pemicu API ditunda atas pilihan Alief agar tidak mengikat implementasi Saepul. Publikasi cabang dan pembuatan PR dilakukan atas instruksi eksplisit Alief; merge serta keputusan perubahan arsitektur belum termasuk persetujuan tersebut.

## 6. Menjalankan dan mengaudit worker

Worker adalah satu proses Python yang memuat sumber, menghitung, memublikasikan ke MySQL, lalu berhenti. Jalankan hanya terhadap database pengembangan yang sudah berisi tabel dari `schema.sql`. Worker tidak menulis `latest.json` atau snapshot, dan tidak mengganti jalur API sekarang. Jalankan dari akar repo setelah memasang dependensi dan mengisi konfigurasi lokal:

```powershell
python backend/src/worker.py --month 2026-08 --file backend/tests/fixtures/sample_records.json
```

Fixture tersebut data buatan enam rekaman. Untuk memeriksa ekspor pembanding, ganti `--file` dengan lokasi ekspor dan gunakan `--month 2026-08`, sesuai tanggal di isinya. Bulan bukan ditebak dari nama berkas. Jangan memakai `development.sql` sebagai masukan worker; berkas itu seed SQL untuk pengembangan reader.

Urutan kode: `connection.connect()` -> `write.worker_lock()` -> `recover_interrupted()` -> `start_run()` -> pemuat sumber -> `rows.build()` -> `reports.build()` -> `write.publish()` -> tutup koneksi. `worker.run(month, load_frame, source='file', connect=...)` menerima fungsi tanpa argumen yang mengembalikan tabel normalisasi; ini batas sambungan B2 tanpa perubahan pada berkas ingest Saepul. Sumber HUBNET belum disambungkan melalui CLI ini.

Pengunci bernama `airline-worker:<48 karakter SHA-256 nama database>` berlaku untuk seluruh database, bukan hanya satu bulan. `GET_LOCK(...,0)` menolak worker kedua segera. Seluruh penulisan memakai koneksi pemegang pengunci yang sama. Tidak ada pool atau retry koneksi otomatis. Pengunci advisory berarti semua writer aplikasi wajib mengikuti protokol ini; akses SQL langsung tetap bisa melanggarnya.

Status kemajuan disimpan dan di-COMMIT sebelum tahap publikasi. `publish()` mengunci baris run, menolak run yang sudah selesai, menulis hasil dalam batch 250 baris per perintah, memeriksa jumlah empat tabel hasil, lalu mengganti versi dalam satu COMMIT. Batch tidak berarti COMMIT per batch. Kegagalan dibatalkan dan worker mencatat kelas kesalahan pada run secara terpisah; pesan sumber dan driver tidak disalin agar kredensial tidak bocor. Pemanggil langsung `publish()` bertanggung jawab mencatat kegagalan melalui `fail_run()` setelah rollback.

Segera setelah `start_run()` berhasil menyimpan usaha, worker mencetak `Started run: <UUID>` ke stderr dengan flush langsung, sebelum memuat sumber. Jika koneksi putus saat COMMIT, klien dapat tidak mengetahui apakah server sudah menerbitkan hasil. Jangan mengulang publikasi dengan menebak; gunakan UUID dari baris tersebut untuk memeriksa status di `runs`. `Published run: <UUID>` pada stdout hanya dicetak setelah publikasi berhasil. Hasil tersimpan tetap semua atau tidak sama sekali. Proses yang kehilangan koneksi tidak boleh menyambung ulang untuk meneruskan run. Pengunci baru bebas setelah server menutup sesi lama; gangguan jaringan dapat menunda pelepasannya.

Pembaca status milik Saepul dapat memilih `run_id`, `period_month`, `status`, `started_at`, `finished_at`, `phase`, `progress_pct`, `error_message` dari `runs`. Status `running` yang tertinggal belum berarti proses masih hidup; pemulihan dilakukan hanya setelah worker memperoleh pengunci. Kode keluar CLI: 0 berhasil, 2 worker lain memegang pengunci, 1 gagal. Kesalahan argumen memakai kode 2 dari argparse dan terjadi sebelum koneksi database.

Untuk Task Scheduler Windows, buat task manual dengan program Python yang sama dengan lingkungan pengembangan, argumen absolut ke `backend/src/worker.py`, `--month` dan `--file` yang eksplisit, serta direktori kerja akar repo. Waktu operasi yang dimaksud adalah `Asia/Jakarta` (UTC+7); periksa zona waktu mesin sebelum memasang jadwal. Belum ada task atau jadwal berulang yang dipasang, dan belum ada perhitungan bulan jadwal otomatis. API, autentikasi pemicu, jadwal produksi, dan perpindahan dashboard tetap pekerjaan lanjutan.

Dasar perilaku koneksi: [Connector/Python connection arguments](https://dev.mysql.com/doc/connector-python/en/connector-python-connectargs.html). Pengunci dilepas saat sesi berakhir dan tidak dilepas oleh COMMIT/ROLLBACK: [MySQL 8.4 locking functions](https://dev.mysql.com/doc/refman/8.4/en/locking-functions.html).

### Dasar rancangan yang dibaca

- [MySQL: indeks untuk generated column](https://dev.mysql.com/doc/refman/8.4/en/create-table-secondary-indexes.html) mendukung unique index untuk kolom hasil perhitungan. [MySQL: CREATE INDEX](https://dev.mysql.com/doc/refman/8.4/en/create-index.html) menjelaskan perlakuan NULL pada unique index. Kombinasinya dipakai untuk satu versi publik per bulan.
- Referensi System Design 101 yang diberikan Alief: [atomicity dan isolation](https://bytebytego.com/guides/what-does-acid-mean), [idempotency](https://bytebytego.com/guides/top-6-cases-to-apply-idempotency). Penerapannya di sini adalah publikasi bersama, perlindungan terhadap retry penulisan, dan pemisahan hitungan dari penyimpanan; bukan alasan menambah layanan baru.
