# Pengujian dan CI Backend

Status: suite dan workflow CI disiapkan pada 23 Oktober 2026. Lima kelompok regresi yang ditemukan saat uji awal sudah diperbaiki; 152 kasus lulus secara lokal. GitHub Actions belum berjalan karena perubahan belum dipublikasikan ke GitHub.

## 1. Tujuan

Pengujian memeriksa perilaku backend memakai data penerbangan buatan yang kecil dan diberi identitas `synthetic-*`. CI, yaitu pemeriksaan otomatis pada perubahan kode, menjalankan suite yang sama melalui GitHub Actions untuk pull request ke `main` dan push ke `main`. Seluruh hasil pemeriksaan dan snapshot pada uji ditulis ke folder sementara, sementara HTTP luar melalui transport HTTPX nyata diblokir oleh fixture. Jalankan perintah di bawah dari akar repositori untuk mengulang pemeriksaan lokal.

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
| `test_storage_and_export.py` | Hasil penuh versus sampel riwayat, invalidasi cache, snapshot LF dan tulis-hanya-bila-berubah, serta penulisan yang terputus |
| `test_pipeline_and_startup.py` | Alur nyata dari fixture hingga hasil JSON, kegagalan sebelum penyimpanan, lock thread, status, dan fingerprint startup |
| `test_api_and_reports.py` | Endpoint HTTP melalui TestClient, filter gabungan, pencarian, halaman, pemicu run, HTTP 400/409/422/500, dan serialisasi metrik |

Fixture `backend/tests/fixtures/sample_records.json` berisi data uji buatan. Angka harapannya hanya berlaku untuk fixture tersebut, bukan hasil ekspor HUBNET atau volume produksi. Klien sumber diuji dengan transport HTTP dalam memori; suite ini tidak menghubungi HUBNET asli atau menjalankan server simulator terpisah.

MySQL dan worker terpisah masih rencana. Suite ini menguji JSON dan proses yang benar-benar ada saat ini. Uji integrasi MySQL ditambahkan bersama implementasinya, bukan dilaporkan seolah sudah tersedia.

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

Pengujian penyimpanan mensimulasikan kegagalan saat menulis berkas sementara dan saat memindahkan berkas ke `latest.json`. Keduanya harus mempertahankan keluaran terakhir yang utuh.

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

Workflow belum aktif hanya karena berkasnya ada di checkout lokal. Aktivasi memerlukan publikasi perubahan ke GitHub yang diizinkan. Pengaturan agar pemeriksaan wajib lulus sebelum merge adalah konfigurasi terpisah pada aturan `main`; pengaturan tersebut belum diubah dalam pekerjaan ini.

Dependensi memakai batas versi yang sudah ada di `backend/requirements.txt`. Lingkungan CI yang memasang versi lebih baru dapat mengungkap perbedaan dependensi; jangan menganggap hasil lokal membuktikan kedua runner GitHub sudah lulus.
