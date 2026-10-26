# Pengujian dan CI Backend

Status: suite dan workflow CI disiapkan pada 23 Oktober 2026. CI pada PR #1 sudah lulus di Ubuntu dan Windows. Atas keputusan pengguna pada hari yang sama, tes yang mengunci detail penyimpanan dan startup dilonggarkan untuk pelaksanaan PLAN bersama tim. Jumlah kasus tetap 152; perubahan pelonggaran ini diverifikasi secara lokal sebelum dipublikasikan.

## 1. Tujuan

Pengujian memeriksa perilaku backend memakai data penerbangan buatan yang kecil dan diberi identitas `synthetic-*`. CI, yaitu pemeriksaan otomatis pada perubahan kode, menjalankan suite yang sama melalui GitHub Actions untuk pull request ke `main` dan push ke `main`. Uji API memakai laporan dalam memori; uji yang menulis hasil atau snapshot memakai folder sementara. HTTP luar melalui transport HTTPX nyata diblokir oleh fixture. Jalankan perintah di bawah dari akar repositori untuk mengulang pemeriksaan lokal.

## 2. Cara menjalankan

Gunakan Python 3.12 dan dependensi yang sudah dideklarasikan:

```text
python -m pip install -r backend/requirements.txt
python -m pytest -v
```

Konfigurasi `pytest.ini` menambahkan `backend/src` ke jalur impor dan membatasi penemuan uji ke `backend/tests`. Cache pytest dinonaktifkan agar folder cache lama yang tidak dapat diakses tidak memengaruhi pelaksanaan.

Perintah lint yang sama dengan CI:

```text
python -m ruff check --no-cache --select E9,F63,F7,F82 backend
python -m ruff check --no-cache --select E,F --ignore E501 backend/tests
```

Pemeriksaan aplikasi mencakup kesalahan Python fatal dan nama yang tidak terdefinisi. Kode uji diperiksa dengan aturan E dan F tanpa batas panjang baris. Ini bukan penerapan ulang format atau seluruh aturan gaya pada kode aplikasi lama.

Untuk diagnosis, jalankan hanya kelompok regresi dengan `python -m pytest -m regression -v`, atau kelompok lain dengan `python -m pytest -m "not regression" -v`. Pemisahan ini hanya untuk mencari masalah. Workflow CI selalu menjalankan seluruh suite dengan `python -m pytest -v` dan tidak menyembunyikan kelompok regresi.

## 3. Cakupan

| Berkas uji | Perilaku yang diperiksa |
| --- | --- |
| `test_rules_and_labels.py` | Field wajib, terisi bukan angka, format durasi, ISO2, semua jenis warning, prioritas dua penanda, dan duplikat |
| `test_loading_and_nationalities.py` | Pemetaan ejaan lama, nilai numerik asli, tanggal tidak terbaca, ISO2/ISO3/nama negara, dan koreksi manual |
| `test_scores_and_findings.py` | Skor dan `metric_counts` dari fixture, cakupan penyebut, rekonsiliasi hitungan harian/maskapai, semua masalah pada satu baris, rincian duplikat, dan urutan deterministik |
| `test_hubnet_client.py` | Klien sebenarnya dengan HTTPX MockTransport: Basic Auth, parameter permintaan, semua halaman, penolakan HTTP, timeout, dan JSON rusak |
| `test_storage_and_export.py` | Laporan publik tetap lengkap, pembaca melihat hasil baru, snapshot deterministik, dan laporan sebelumnya tetap utuh ketika publikasi gagal |
| `test_pipeline_and_startup.py` | Pemeriksaan eksplisit hingga laporan publik, kegagalan tidak mengganti laporan sebelumnya, pembacaan tanpa menjalankan checker, lock, dan status |
| `test_api_and_reports.py` | Endpoint HTTP melalui TestClient dengan laporan dalam memori: filter, pencarian, halaman, referensi run, penolakan sumber tidak dikenal, kegagalan, dan JSON null |

Fixture `backend/tests/fixtures/sample_records.json` berisi data uji buatan. Angka harapannya hanya berlaku untuk fixture tersebut, bukan hasil ekspor HUBNET atau volume produksi. Klien sumber diuji dengan transport HTTP dalam memori; suite ini tidak menghubungi HUBNET asli atau menjalankan server simulator terpisah.

Suite awal menguji JSON dan proses lama. A3/A4 menambahkan lima tes batas writer/worker dan satu uji integrasi MySQL opsional; lihat catatan 26 Oktober di bawah. Uji opsional tidak dijalankan di CI tanpa server dan kredensial pengembangan.

## 4. Regresi yang sudah diperbaiki

Uji awal menemukan 10 kegagalan dalam lima kelompok. Perbaikannya sudah masuk ke kode dan semua kasus regresi tetap berjalan sebagai uji biasa. Marker `regression` hanya mengelompokkan uji, bukan mengubahnya menjadi `skip` atau `xfail`.

| Masalah | Contoh yang diperiksa |
| --- | --- |
| Dampak warning pada skor | Flag `WARN_*` dihitung terpisah dari label tampilan di metrik global, per maskapai, harian, dan harian per maskapai. Label `Tidak Sesuai` tetap berprioritas; jumlah kartu Warning tetap memakai label. |
| Penggabungan skor | Hasil menyimpan jumlah `passed` dan `eligible` per metrik. API mingguan/bulanan dan filter tanggal di dashboard menjumlahkan hitungan dahulu, lalu menghitung persentase. |
| Hubungan detail setelah filter | Indeks asli dipakai untuk flag, rincian temuan, dan peringkat kode kebangsaan agar data tidak bergeser pada potongan DataFrame. |
| Metrik kosong | Nilai yang tidak tersedia dikirim sebagai JSON `null`; metrik tanpa rekaman yang dapat diperiksa tetap tidak tersedia. |
| Publikasi hasil | Riwayat dan `latest.json` ditulis ke berkas sementara lalu dipindah dengan `os.replace`. Kegagalan menulis atau mengganti `latest.json` menjaga hasil sebelumnya dan menghapus berkas sementara. |

`metric_counts` tersedia di hasil global (`metrics.metric_counts`), tiap baris `scorecard`, serta ringkasan harian dan harian per maskapai. Setiap metrik berisi `passed` dan `eligible`. Snapshot lama tanpa hitungan ini menampilkan skor terkait sebagai tidak tersedia sampai pengecekan dijalankan ulang.

Fixture `publication_failure` di `test_storage_and_export.py` mensimulasikan kegagalan saat menulis berkas sementara dan saat memindahkan berkas ke `latest.json`. Uji memeriksa laporan melalui `storage.load_latest()`, tanpa mengunci byte JSON atau nama berkas sementara. Fixture ini khusus backend JSON saat ini dan perlu disesuaikan bersama implementasi MySQL; jaminan laporan lama tetap utuh dipertahankan.

Suite awal berisi 150 kasus. Pemisahan dua kegagalan penyimpanan menambah satu kasus, dan regresi pembulatan menambah satu kasus. Backend dan frontend memakai satu desimal dengan pembulatan ke genap saat tepat setengah agar skor yang sama tidak tampil berbeda 0,1 poin.

Keputusan pengguna, 23 Oktober 2026: pertahankan pembulatan ke genap saat tepat setengah. Contoh: 94,45 menjadi 94,4; 94,55 menjadi 94,6. Dua celah cakupan dari audit independen ditutup dengan menambah assertion pada kasus yang sudah ada: `metric_counts` masing-masing maskapai diperiksa terhadap angka fixture, dan rekaman dengan kesalahan format sekaligus warning harus menurunkan Kewajaran tanpa menambah KPI Warning. Jumlah kasus tetap 152.

Kebijakan skor ketika semua masukan kosong masih pertanyaan terbuka. Suite memeriksa bahwa metrik isi tidak dianggap lulus tanpa input, tetapi tidak menetapkan skor komposit baru untuk kasus tersebut.

## 5. Workflow GitHub Actions

Lokasi: `.github/workflows/ci.yml`.

- `Python error checks`: menjalankan dua perintah Ruff di atas.
- `Backend tests (ubuntu-latest)` dan `Backend tests (windows-latest)`: menjalankan seluruh suite dengan Python 3.12 dan dependensi deklaratif yang sama.
- Pemicu: pull request ke `main`, push ke `main`, dan pelaksanaan manual `workflow_dispatch` setelah workflow tersedia di GitHub.
- Izin token hanya `contents: read`; workflow tidak menulis commit atau menjalankan deployment.
- Pembaruan pada PR yang sama membatalkan run lama. Kedua OS tetap mendapat kesempatan selesai meskipun salah satunya gagal.
- Batas tiap job adalah 10 menit; ini batas operasional CI, bukan hasil pengukuran kapasitas aplikasi.

Referensi konfigurasi: [sintaks workflow GitHub Actions](https://docs.github.com/en/actions/reference/workflows-and-actions/workflow-syntax). Action memakai versi yang diterbitkan pada [checkout v7](https://github.com/actions/checkout/tree/v7) dan [setup-python v7](https://github.com/actions/setup-python/tree/v7).

Workflow sudah berjalan pada [PR #1](https://github.com/Maganghub-Pusdatin-Kemenhub/data-checker-airline/pull/1); [run CI pertama](https://github.com/Maganghub-Pusdatin-Kemenhub/data-checker-airline/actions/runs/39953469579) lulus untuk ketiga job. Pengaturan perlindungan `main` tidak diubah. Pemakaian PR tetap merupakan kesepakatan tim.

Dependensi memakai batas versi yang sudah ada di `backend/requirements.txt`. Hasil CI berlaku untuk commit yang diperiksa pada run tersebut; perubahan lokal berikutnya tetap perlu diperiksa melalui PR sendiri.

## 6. Batas yang fleksibel untuk kerja tim

Keputusan pengguna: detail implementasi yang mungkin berubah saat PLAN dibangun boleh diuji lebih longgar. Tidak ada kasus yang dinonaktifkan dengan skip atau xfail. Semua kasus tetap ikut CI, sedangkan aturan kualitas data dan hitungan skor tetap diperiksa seperti sebelumnya.

| Bagian | Yang dilonggarkan atau dipisahkan |
| --- | --- |
| Setup bersama | `conftest.py` berisi data sintetis dan lokasi sementara. Tidak lagi mereset cache privat atau dict `RUN_STATE`; data domain diperiksa langsung dalam memori. Konstanta konfigurasi berkas boleh dipensiunkan tanpa menggagalkan setup semua tes. |
| API | Fixture `api_report` dan `client` berada di modul uji API. Laporan berasal dari memori; startup dan eksekusi checker diganti pada batas tes. Routing, filter, pencarian, dan pagination tetap memakai kode aplikasi sebenarnya. |
| Bentuk respons | Field tambahan diperbolehkan; batas maksimum halaman tidak harus 200. Permintaan run boleh selesai dengan HTTP 200 atau diakui dengan HTTP 202. Membaca status tidak menuntut pekerjaan sudah selesai saat permintaan kembali. |
| Sumber data | Tes tidak lagi melarang pengaktifan HUBNET di masa depan. Sumber yang jelas tidak dikenal tetap harus ditolak. |
| Penyimpanan | Tidak mewajibkan identitas objek cache, metode invalidasi mtime, lokasi berkas riwayat, atau skema metadata internal. Hasil baru harus terbaca dan publikasi gagal tetap menjaga laporan lama. |
| Startup dan pipeline | Tidak mewajibkan rebuild pada startup, fingerprint kode, atau penolakan startup karena berkas lokal hilang. Uji memakai pemeriksaan eksplisit, pembacaan laporan, dan pelestarian hasil ketika sumber gagal. Kalimat insight serta nama fase boleh berubah. |

**Alief** memelihara uji aturan, skor, pipeline, penulisan hasil, dan fixture kegagalan penyimpanan. **Saepul** memelihara uji ingest, normalisasi sumber, endpoint, dan fixture laporan API. Keduanya menyepakati bentuk API dan batas baca/tulis sebelum mengubahnya. Perubahan implementasi dan tes yang terkait masuk dalam PR fitur yang sama.

Batas kelonggaran: uji API ini tidak membuktikan integrasi HTTP hingga MySQL atau worker sebenarnya. Uji snapshot tetap mengunci determinisme yang sudah disepakati. Uji A3/A4 terpisah dari uji API; penyambungan reader/API milik Saepul belum dilakukan. Harapan skor tidak diubah agar CI hijau.

## Regresi pengambilan sumber setelah PR #3 dan #4

Program pengambil data HUBNET (`backend/src/ingest/hubnet_client.py`) menolak perubahan `last_page` di tengah pengambilan dan nilai boolean atau pecahan yang sebelumnya dapat dibaca sebagai nomor halaman. Simulator menyaring `FLT_DATE` sebelum menghitung pembagian halaman, mengembalikan daftar kosong untuk tanggal tanpa data buatan, serta menolak tanggal yang tidak sah. Ini aturan simulator pengembangan; bentuk respons dan perilaku HUBNET asli tetap perlu diverifikasi.

Enam kasus baru memeriksa metadata halaman; lima kasus baru pada `test_fake_hubnet_http.py` menjalankan program pengambil data dan simulator melalui HTTP sungguhan pada komputer yang sama. Port dipilih sistem operasi, pengecualian HTTP hanya mengizinkan port server tes itu, dan server dihentikan setelah tes. Blokir HTTP untuk tes lain tetap berlaku. Dataset tetap 230 rekaman buatan Agustus 2026; ukuran halaman 3 pada tes memaksa beberapa halaman setelah filter tanggal. Kasus mencakup tanggal cocok, tanggal di luar dataset, tidak ada kebocoran antarhari, tanggal salah, halaman kedua gagal, metadata hilang, dan penolakan autentikasi.

Sebelum perbaikan, uji terarah mereproduksi tujuh kegagalan. Sesudah perbaikan, seluruh 190 kasus lulus dalam 19,60 detik dengan integrasi MySQL aktif; lint aplikasi/tes serta pemeriksaan whitespace lulus. Jumlah suite bertambah dari 179 menjadi 190 karena 11 kasus regresi tersebut, bukan perubahan harapan pada tes lama.

## Riwayat verifikasi A3/A4

Perbaikan A5: worker mencetak UUID ke stderr dengan flush langsung setelah usaha tercatat, sebelum memuat sumber. Kasus kegagalan yang sudah ada diperluas untuk memeriksa keluaran CLI ketika sumber maupun publikasi gagal, ID tetap tersedia, dan pesan mentah tidak bocor. Jumlah kasus tetap 158; verifikasi ulang menghasilkan 157 lulus dan satu integrasi opt-in dilewati, dengan lint serta pemeriksaan whitespace lulus. Atas permintaan Alief, integrasi MySQL kemudian dijalankan terpisah dan lulus dalam 7,13 detik pada database buatan `airline_checker_worker_test_9330a6c17a35`; keluaran UUID awal juga terlihat. Status koneksi/writer/worker pada rencana kerja dan panduan eksternal diselaraskan; reader dan pemicu API tetap belum disambungkan.

Ditambahkan `test_worker_and_write.py` dengan lima kasus: identitas baris/duplikat/ringkasan, validasi bulan dan tanggal tak terbaca, worker sibuk, kegagalan sumber tanpa kebocoran pesan, serta rollback ketika penulisan anak gagal. Tes lama tidak dikurangi atau dilonggarkan melalui perubahan ini. Jumlah terkini: 158 kasus. Seluruhnya lulus secara lokal dengan MYSQL_INTEGRATION=1 pada MySQL 8.4.13. Tanpa opt-in, 157 lulus dan satu integrasi dilewati secara eksplisit. Lima kasus baru berjalan pada CI yang ada; tidak ada job MySQL baru melalui pekerjaan ini.

`test_mysql_worker_integration.py` memakai MySQL sungguhan, bukan mock SQL. Aktifkan secara eksplisit dari akar repo setelah konfigurasi koneksi tersedia:

```powershell
$env:MYSQL_INTEGRATION='1'
python -B -m pytest -v -s backend/tests/test_mysql_worker_integration.py
Remove-Item Env:MYSQL_INTEGRATION
```

Uji memerlukan akun pengembangan dengan izin CREATE DATABASE. Uji membuat dan mempertahankan database terpisah `airline_checker_worker_test_<acak>`, mencetak namanya, menerapkan skema, dan memakai fixture buatan. Tidak ada DROP atau perubahan hasil di database asal. Jangan jalankan memakai akun/database produksi. Kegagalan autentikasi saat opt-in adalah kegagalan tes, bukan skip.

Skenario integrasi: dua versi berhasil dengan hanya satu publik; kesetaraan KPI/metric_counts; penolakan retry run selesai; kegagalan saat menulis flag; kegagalan setelah versi lama ditandai superseded tetapi sebelum publikasi selesai; sumber kosong/bulan salah; worker kedua melalui proses OS berbeda; penghentian paksa proses pemegang pengunci; pemulihan run terputus dan publikasi run berikutnya. VERIFIED: uji integrasi aplikasi lulus pada MySQL 8.4.13. Database fixture pertama adalah `airline_checker_worker_test_8650c31ca78c`. Pemeriksaan SQL A1 di bagian berikut tetap bukti terpisah. Uji juga membuktikan nilai yang melebihi batas kolom ditolak oleh mode SQL ketat, tanpa menimpa hasil publik.

## 7. Pemisahan perhitungan, 26 Oktober 2026

`pipeline.rows.build(frame)` mengembalikan tabel, flag, dan kebangsaan yang sejajar; `pipeline.reports.build(checked)` menghitung laporan tanpa menyimpan. `check_service.run_check()` tetap menjadi adapter lama yang memuat sumber dan menyimpan JSON. Kontrak pemakaian dan draf MySQL ada pada [kontrak backend](kontrak-backend.md).

VERIFIED pada pengembangan lokal: 152 kasus lulus dalam 8,85 detik; pemeriksaan Ruff untuk aplikasi, tes, dan modul yang diubah lulus. Tidak ada kasus baru atau kasus yang dinonaktifkan. Kasus pipeline yang sudah ada diperluas untuk membandingkan perhitungan terpisah dengan laporan yang dipublikasikan, menjaga input dan status pemanggil, menolak pemuatan/fingerprint/penyimpanan dari tahap perhitungan, serta memeriksa indeks unik yang tidak berurutan dan penolakan indeks berulang. Titik simulasi kegagalan aturan dipindahkan ke modul yang sekarang memanggil aturan; pemeriksaan pelestarian hasil lama tetap ada.

Pada ekspor lokal 63.284 rekaman, hash SHA-256 JSON dengan kunci diurutkan cocok sebelum/sesudah untuk 12 bagian: KPI, metrik, harian, harian per maskapai, scorecard, temuan, sampel temuan, jumlah temuan per maskapai, baris Valid, sampel Valid, insight, dan stempel sumber. Metadata waktu/ID/fingerprint usaha tidak dibandingkan karena memang bukan hasil domain. Pemeriksaan dilakukan dalam memori tanpa menyimpan ulang hasil atau snapshot. Skor tetap 85,1, penumpang 8.791.159, temuan 31.073; ini angka ekspor pembanding, bukan volume produksi.

Verifikasi lanjutan, 26 Oktober 2026: Alief menjalankan skema dan `development.sql` pada MySQL 8.4.13 lokal; log di `backend/results/mysql-schema-verify.log` diperiksa. Sembilan kelompok pemeriksaan SQL lulus: lima tabel; dua versi tersimpan dengan satu versi publik; KPI/skor/metric_counts; filter; bulan belum tersedia dan bukti duplikat; PK ganda; FK flag; larangan dua versi publik satu bulan; dan rollback kegagalan publikasi. Database uji adalah `airline_checker_dev_check_20261026_ecb05e82` dan hanya memuat fixture buatan. Pada tahap A1, ini hanya uji skema SQL dan belum menguji kode Python. Verifikasi A3/A4 di atas sekarang mencakup koneksi, writer, dan worker nyata; reader Saepul dan job CI MySQL tetap belum termasuk.

Verifikasi ekspor pembanding A3/A4: worker nyata menerbitkan run `f6f7fff1-fa00-43a3-9659-cd9e8eda8300` pada database terpisah `airline_checker_worker_real_check_79280b155efd`. Tersimpan 63.284 penerbangan, 293.739 rincian kebangsaan, 46.584 flag, dan 2.080 ringkasan. KPI, metrics termasuk metric_counts, insights, dan findings_total_by_airline cocok dengan latest.json yang sudah ada; skor tetap 85,1. Ini data ekspor lokal, bukan volume produksi. API dan snapshot tidak dipindahkan ke MySQL melalui uji ini. Lint aplikasi/tes dan git diff --check lulus.
