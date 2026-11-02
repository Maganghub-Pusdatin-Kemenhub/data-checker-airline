# Data Checker Airline

Data Checker Airline memeriksa kualitas data penumpang penerbangan setiap bulan.
Worker menarik data satu bulan dari HUBNET, memeriksa setiap rekaman, lalu
menerbitkan satu versi hasil ke MySQL. Browser memuat berkas frontend, lalu
membaca hasil itu melalui API baca. Filter di dashboard hanya membaca hasil yang
sudah terbit; filter tidak menjalankan pemeriksaan ulang. Sistem memakai baris
hasil yang sama untuk input dan logika yang sama, tetapi tetap membuat catatan
run baru.

Berkas frontend hanya berisi HTML, CSS, dan JavaScript tanpa build step. Berkas
itu tidak menyimpan data. Setiap angka diambil dari API saat halaman dibuka.

Setiap rekaman mendapat dua penanda: Kelengkapan dan Isi. Duplikat dihitung
terpisah. Skor merangkum empat metrik: Kelengkapan, Kesesuaian, Kewajaran, dan
Keunikan. Aturan lengkapnya ada di [aturan pemeriksaan](docs/requirements.md).

## Menjalankan di laptop

Panduan ini menjalankan satu bulan penuh di satu laptop. Panduan ini memakai
ekspor contoh, bukan HUBNET asli.

### Yang dibutuhkan

- Python 3.12 dan pip.
- MySQL 8.4 LTS yang berjalan, dengan lima tabel dari `backend/src/db/schema.sql`:
  `runs`, `flights`, `flags`, `nationality_entries`, `summaries`. Server MySQL
  tidak termasuk `backend/requirements.txt`; pip hanya memasang drivernya.
- Berkas `backend/.env`, disalin dari `backend/.env.example`. Untuk simulasi, isi
  `MYSQL_*`, lalu setel `HUBNET_BASE_URL=http://127.0.0.1:8100`,
  `HUBNET_USER=simulasi`, dan `HUBNET_PASS=simulasi`. Biarkan
  `SIMULATION_MODE=false`.
- Berkas ekspor di `backend/data/`. Berkas ini masuk gitignore, jadi taruh manual.

Pasang dependensi:

```powershell
pip install -r backend/requirements.txt
```

### Menyalakan MySQL dan membuat database pertama

Lakukan langkah ini di komputer yang menjalankan MySQL. `127.0.0.1` menunjuk
komputer sendiri. Database dan `backend/.env` tidak ikut terunduh dari GitHub.
Pasang MySQL Server terlebih dahulu; MySQL Workbench saja tidak menyediakan server.

Buka PowerShell sebagai Administrator untuk memeriksa dan menyalakan layanan:

```powershell
Get-Service *mysql*
Start-Service MySQL84
```

Ganti `MySQL84` dengan nama layanan yang ditemukan. Jika statusnya `Running`,
lewati `Start-Service`. Jika tidak ada layanan, selesaikan instalasi dan
konfigurasi MySQL Server terlebih dahulu.

Selanjutnya, buka PowerShell dari akar repo. Masuk dengan akun administrator
MySQL yang dibuat saat instalasi. Password diminta setelah perintah dijalankan:

```powershell
mysql -u root -p
```

Jika `mysql` tidak dikenali, gunakan lokasi program sesuai instalasi Anda:

```powershell
& "C:\Program Files\MySQL\MySQL Server 8.4\bin\mysql.exe" -u root -p
```

Untuk database baru yang kosong, jalankan perintah berikut di prompt `mysql>`:

```sql
CREATE DATABASE airline_checker CHARACTER SET utf8mb4 COLLATE utf8mb4_bin;
USE airline_checker;
SOURCE backend/src/db/schema.sql;
SHOW TABLES;
EXIT;
```

Pastikan lima tabel muncul: `runs`, `flights`, `flags`, `nationality_entries`,
dan `summaries`. Jangan jalankan `schema.sql` pada database yang sudah memiliki
tabel proyek. Untuk upgrade database lama, ikuti migrasi di
[panduan menjalankan](docs/runbook.md).

Jika `backend/.env` belum ada, salin `backend/.env.example` menjadi
`backend/.env`. Jangan timpa konfigurasi yang sudah ada. Untuk percobaan lokal,
isi koneksi berikut dengan akun dan password MySQL Anda:

```dotenv
MYSQL_HOST=127.0.0.1
MYSQL_PORT=3306
MYSQL_DATABASE=airline_checker
MYSQL_USER=root
MYSQL_PASSWORD=ganti_dengan_password_mysql_anda
```

Pemakaian `root` di atas hanya untuk percobaan lokal. Jangan kirim atau commit
password. Setelah itu, buat token ETL dan jalankan launcher sesuai bagian berikut.
Database baru belum berisi hasil. Setelah layanan siap, jalankan
`python backend/src/trigger_etl.py --month 2026-08` dari terminal kedua untuk
mengisi hasil dari sumber contoh. Launcher tidak menyalakan MySQL dan tidak
menjalankan pemeriksaan ETL secara otomatis.

### Arti variabel layanan ETL

Panduan ini hanya menjelaskan variabel `ETL_*`, karena kelompok itu yang mengatur
layanan pemicu ETL dan paling mudah salah setel. Kelompok lain (`HUBNET_*`,
`MYSQL_*`, `DATA_FILE`, `FRONTEND_ORIGINS`, `SIMULATION_MODE`) mengacu pada
`backend/.env.example`. Isi `MYSQL_*` sesuai instalasi Anda; kredensial database
tidak memiliki nilai bawaan yang dapat langsung dipakai.

| Variabel | Arti | Nilai simulasi |
| --- | --- | --- |
| `ETL_BASE_URL` | Alamat layanan ETL yang dipanggil CLI dan API baca. | `http://127.0.0.1:8001` |
| `ETL_CONTROL_TOKEN` | Token bersama untuk perintah ETL. Cara membuatnya ada di bawah. | hasil `token_hex` |
| `ETL_LISTEN_HOST`, `ETL_LISTEN_PORT` | Alamat bind layanan ETL. | `127.0.0.1`, `8001` |
| `ETL_START_TIMEOUT_SECONDS` | Lama layanan ETL menunggu worker mengonfirmasi run. Lewat batas ini layanan menjawab HTTP 504. | `20` |
| `ETL_REQUEST_TIMEOUT_SECONDS` | Batas waktu satu permintaan HTTP dari CLI dan API baca. | `30` |
| `ETL_POLL_INTERVAL_SECONDS` | Jeda antar pemeriksaan status run di CLI. | `1` |
| `ETL_RUN_TIMEOUT_SECONDS` | Batas total tunggu satu run di CLI. Timeout tidak membatalkan worker. | `3600` |

### Membuat token ETL

`backend/.env.example` sengaja mengosongkan `ETL_CONTROL_TOKEN`. Buat satu nilai
acak dengan perintah ini:

```powershell
python -c "import secrets; print(secrets.token_hex(32))"
```

Perintah ini mencetak 64 karakter heksadesimal. Salin hasilnya ke
`ETL_CONTROL_TOKEN` di `backend/.env`.

Pakai nilai yang sama pada API baca, layanan ETL, dan CLI. Token hanya dibaca
proses backend; browser tidak pernah menerimanya.

Untuk mengganti token, buat nilai baru, ganti di `backend/.env`, lalu jalankan
ulang API baca, layanan ETL, dan CLI. Ketiga proses membaca token saat mulai.

Kalau token kosong, layanan ETL menolak setiap perintah dengan HTTP 503 dan CLI
berhenti dengan kode keluar 2. Kalau token tidak cocok, layanan ETL menjawab
HTTP 401.

### Start cepat dengan terminal (recommended)

Ini cara tercepat untuk memulai. Satu perintah menjalankan fake HUBNET, layanan
pemicu ETL, API baca, dan frontend sekaligus. Anda tidak perlu membuka lima terminal
dan mengetik lima perintah.

Dari akar repo, jalankan:

```powershell
powershell -ExecutionPolicy Bypass -File .\start-local.ps1
```

Launcher memeriksa koneksi MySQL, lalu menjalankan keempat proses. Launcher tidak
memulai MySQL dan tidak menerbitkan bulan. Biarkan terminal terbuka. Tekan Ctrl+C
untuk menghentikan proses yang dimulai launcher. Log ada di
`backend/results/local-launcher/`. Port fake HUBNET, layanan pemicu ETL, dan frontend
serta pemetaan bulan dapat diatur dengan parameter script. API baca tetap di port
8000.

### Start manual

Bagian ini hanya perlu jika Anda ingin menjalankan satu proses sendiri atau membaca
lognya langsung. Jalur ini memakai lima terminal. Jalankan semua perintah dari akar
repo.

**Terminal 1, sumber uji:**

```powershell
python backend/dev/fake_hubnet.py --port 8100 --month-file "2026-08=backend/data/dummy_passanger_airlines_export_202508.json"
```

Pemetaan `--month-file YYYY-MM=PATH` harus eksplisit. Semua tanggal di ekspor
contoh adalah Agustus 2026, walaupun nama berkas memuat 202508.

**Terminal 2, layanan pemicu ETL:**

```powershell
uvicorn api.etl_app:app --app-dir backend/src --host 127.0.0.1 --port 8001
```

**Terminal 3, API baca:**

```powershell
uvicorn api.app:app --app-dir backend/src --host 127.0.0.1 --port 8000
```

**Terminal 4, server berkas frontend:**

```powershell
python -m http.server 8080 --bind 127.0.0.1 --directory frontend
```

**Terminal 5, terbitkan satu bulan:**

```powershell
python backend/src/trigger_etl.py --month 2026-08
```

Buka `http://127.0.0.1:8080/`. Dashboard meminta data ke
`http://localhost:8000`. Origin itu harus tercantum di `FRONTEND_ORIGINS`.

Kalau satu langkah gagal, lihat [panduan menjalankan](docs/runbook.md). Panduan
itu memuat arti kode keluar dan cara pemulihan.

## Status

Status komponen, keputusan yang belum diambil, dan batas bukti produksi ada di
[desain sistem](docs/design.md). Langkah uji dan bukti run ada di
[panduan menjalankan](docs/runbook.md).

## Dokumentasi

| Dokumen | Isi |
| --- | --- |
| [Desain sistem](docs/design.md) | Batas proses, alur data bulanan, kontrak API, penyimpanan, status, dan keputusan terbuka. |
| [Aturan pemeriksaan](docs/requirements.md) | Dua penanda, duplikat, metrik, dan rumus skor. |
| [Panduan menjalankan](docs/runbook.md) | Arti kode keluar, bukti uji, trace ETL, dan pemulihan. |
| [Arsitektur C4](docs/c4-arsitektur-target.md) | Hubungan sistem sampai tingkat fungsi, dengan rujukan berkas kode. |
| [Panduan arsitektur dan cara kerja](docs/arsitektur-dan-cara-kerja-sistem-fix.html) | Penjelasan bergambar untuk pembaca yang belum mengenal sistem. |
