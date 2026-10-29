# Data Checker Airline

Dashboard untuk memeriksa kualitas data penumpang penerbangan dari HUBNET. Hasilnya membantu pembaca melihat data yang belum lengkap, isi yang tidak sesuai aturan, nilai yang perlu diperiksa, dan duplikat.

## Cara kerja

Data ditarik per bulan melalui HTTP, diperiksa oleh worker Python, lalu diterbitkan ke MySQL. API membaca hasil tersebut dan menyajikannya ke dashboard di browser. Pengguna membaca hasil yang sudah terbit tanpa menjalankan pemeriksaan ulang.

Setiap rekaman memiliki dua penanda: **Kelengkapan** dan **Isi**. Duplikat dihitung terpisah. Skor merangkum Kelengkapan, Kesesuaian, Kewajaran, dan Keunikan; rincian aturannya ada di [persyaratan sistem](docs/requirements.md).

## Status

| Status | Bagian sistem |
| --- | --- |
| Sudah ada | Worker bulanan, penyimpanan hasil dan versi di MySQL, API, serta dashboard. Simulasi lokal memakai fake HUBNET, yaitu server uji yang menyediakan data dari berkas ekspor. |
| Direncanakan | ETL otomatis melalui penjadwal, API yang hanya membaca hasil, dan deployment Docker/container. |
| Belum diputuskan | Penjadwal produksi, penempatan layanan, dan pengaturan operasional produksi. |

Rincian API HUBNET asli masih perlu diperiksa. Sasaran waktu muat dashboard kurang dari 10 detik juga perlu diuji saat ETL dan pengguna berjalan bersamaan. Simulasi lokal belum membuktikan kesiapan produksi.

## Menjalankan

**Yang dibutuhkan**

- Python dan pip.
- MySQL 8.4 yang sudah berjalan, dengan lima tabel dari `backend/src/db/schema.sql`. Server MySQL **tidak** ikut di `backend/requirements.txt`; `pip install` hanya memasang drivernya, `mysql-connector-python`. Tanpa server yang hidup, API gagal terhubung dan dashboard kosong.
- Kredensial `MYSQL_HOST`, `MYSQL_PORT`, `MYSQL_DATABASE`, `MYSQL_USER`, dan `MYSQL_PASSWORD` di `backend/.env`.
- Berkas ekspor di `backend/data/`, dipakai fake HUBNET sebagai sumber uji (karena ini masuk gitignore jadi harus taro manual)

Pasang dependensi Python:

```powershell
pip install -r backend/requirements.txt
```

Tiga terminal, semuanya dari akar repo.

Terminal 1, sumber uji:

```powershell
python backend/dev/fake_hubnet.py --port 8100 --month-file "2026-08=backend/data/dummy_passanger_airlines_export_202508.json"
```

Terminal 2, API dan halaman:

```powershell
uvicorn api.app:app --app-dir backend/src --port 8000
```

Terminal 3, terbitkan satu bulan:

```powershell
python backend/src/worker.py --month 2026-08 --hubnet
```

Buka `http://127.0.0.1:8000/`. Dashboard mengambil data melalui API; berkas JSON lokal hanya menjadi sumber server uji.

## Dokumentasi

| Dokumen | Isi |
| --- | --- |
| [Desain sistem](docs/design.md) | Proses yang berjalan, alur data bulanan, kontrak API, penyimpanan, status, dan keputusan yang masih terbuka. |
| [Aturan pemeriksaan](docs/requirements.md) | Dua penanda, duplikat, metrik, dan rumus skor. |
| [Panduan menjalankan](docs/runbook.md) | Persiapan lingkungan, perintah per langkah, dan penanganan kegagalan. |
| [Arsitektur C4](docs/c4-arsitektur-target.md) | Hubungan sistem sampai tingkat fungsi, dengan rujukan berkas kode. |
| [Panduan arsitektur dan cara kerja](docs/arsitektur-dan-cara-kerja-sistem-fix.html) | Penjelasan bergambar untuk pembaca yang belum mengenal sistem. |
