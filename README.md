# Data Checker Airline

Data Checker Airline membantu petugas meninjau kualitas laporan bulanan penumpang penerbangan.

- Lihat penanda kelengkapan dan penanda isi pada setiap rekaman.
- Tinjau skor kualitas dan jumlah duplikat per bulan.
- Cari penerbangan. Saring hasil menurut maskapai, tanggal, atau status.
- Buka rincian penerbangan untuk melihat nilai kiriman dan alasan temuan.

<table>
  <tr><th colspan="2">Sudah bisa buka dashboard?</th></tr>
  <tr>
    <td>
      <strong>Ya</strong><br>
      <a href="#gunakan-dashboard">Gunakan dashboard</a><br>
      Pilih bulan.<br>
      Saring hasil. Buka rincian.
    </td>
    <td>
      <strong>Belum, mau instal</strong><br>
      <a href="#instalasi-dari-sumber">Siapkan aplikasi</a><br>
      <a href="#jalankan-dengan-data-contoh">Coba data contoh</a>.
    </td>
  </tr>
</table>

## Daftar isi

- [Gunakan dashboard](#gunakan-dashboard)
- [Instalasi dari sumber](#instalasi-dari-sumber)
  - [Siapkan DB1 dan DB2](#2-siapkan-db1-dan-db2)
    - [Cara A. DBeaver](#cara-a-dbeaver-disarankan)
    - [Cara B. Klien MySQL di terminal](#cara-b-klien-mysql-di-terminal)
  - [Atur koneksi aplikasi](#3-atur-koneksi-aplikasi)
- [Jalankan dengan data contoh](#jalankan-dengan-data-contoh)
- [Hubungkan layanan sumber](#hubungkan-layanan-sumber)
- [Mulai layanan satu per satu](#mulai-layanan-satu-per-satu)
- [Periksa publikasi](#periksa-publikasi)
- [Jadwalkan simulasi tiga bulan](#jadwalkan-simulasi-tiga-bulan)
- [Backup dan pemulihan](#backup-dan-pemulihan)
- [Pindahkan instalasi lama](#pindahkan-instalasi-lama)
- [Periksa masalah](#periksa-masalah)
- [Untuk pengembang](#untuk-pengembang)

## Gunakan dashboard

Jika aplikasi sudah berjalan, buka link dashboard dari pengelola aplikasi.

1. Pilih bulan pada **Bulan data**.
2. Pilih rentang tanggal atau maskapai untuk mempersempit tampilan.
3. Lihat skor kualitas dan jumlah duplikat pada dashboard.
4. Cari kode penerbangan pada **Detail Penerbangan**.
5. Pilih **Lihat detail penerbangan** pada baris yang ingin Anda periksa.
6. Buka **Rincian Teknis** untuk melihat nilai kiriman.

Jika Anda ingin mengekspor tabel **Skor Kualitas Data per Maskapai**, pilih **Save As**.
Pilih format CSV atau XLSX.

## Instalasi dari sumber

### 1. Ambil kode

Siapkan Git dan Python 3.12 pada komputer aplikasi. Gunakan akun GitHub yang
memiliki akses ke repo.

```powershell
git clone https://github.com/Maganghub-Pusdatin-Kemenhub/data-checker-airline.git
cd data-checker-airline
python -m pip install -r backend/requirements.txt
```

### 2. Siapkan DB1 dan DB2

DB1 menyimpan JSON sumber. Builder membaca DB1 dan menerbitkan hasil ke DB2.
Dashboard membaca hasil dari DB2.

Jalankan MySQL Server 8.4 LTS pada dua host yang berbeda. **Host** adalah
komputer yang menjalankan MySQL. Di DBeaver, isi kolom **Host** dengan alamat
komputer tersebut. Alamat `127.0.0.1` menunjuk ke komputer tempat DBeaver berjalan.

Jika host memakai Windows, buka **Services** pada host tersebut.
Jika layanan MySQL berhenti, pilih **Start**.

Jika Anda memindahkan instalasi lama, ikuti [langkah migrasi](#pindahkan-instalasi-lama).

**Pilih satu cara untuk menyiapkan kedua database.**

| Cara | Pilih jika Anda ingin |
| --- | --- |
| [A. DBeaver (disarankan)](#cara-a-dbeaver-disarankan) | Menjalankan SQL di editor DBeaver. |
| [B. Klien MySQL di terminal](#cara-b-klien-mysql-di-terminal) | Menjalankan SQL di prompt `mysql>`. |

Kedua cara membuat database dan akun yang sama. Setelah DB1 dan DB2 siap,
lanjutkan ke [pengaturan koneksi aplikasi](#3-atur-koneksi-aplikasi).

| Koneksi | Server yang dituju | Database yang dibuat |
| --- | --- | --- |
| DB1 | Host sumber | `airline_source` |
| DB2 | Host dashboard | `airline_dashboard` |

#### Cara A. DBeaver (disarankan)

1. [Buat koneksi MySQL](https://dbeaver.com/docs/dbeaver/Create-Connection/) untuk masing-masing host.
2. Isi port MySQL dan kredensial administrator untuk host tersebut.
3. Pilih **Test Connection** untuk setiap koneksi.
4. Buka **SQL Editor** untuk koneksi yang akan Anda siapkan.
5. Periksa nama koneksi pada **Active datasource** di toolbar.

Gunakan [blok DB1](#db1-menyimpan-sumber) dan [blok DB2](#db2-menyimpan-hasil).

1. Salin blok ke **SQL Editor** pada koneksi yang sesuai.
2. Ganti setiap komentar `Tempel isi` dengan isi berkas SQL yang disebutkan.
3. Jalankan seluruh blok dengan [**Execute SQL Script**](https://dbeaver.com/docs/dbeaver/SQL-Execution/) (`Alt+X` di Windows).

#### Cara B. Klien MySQL di terminal

Buka terminal di akar repo. Masuk ke host DB1.

```powershell
mysql -h host-db1 -P 3306 -u admin_db1 -p
```

Di prompt `mysql>`, gunakan [blok DB1](#db1-menyimpan-sumber).
Ganti komentar `Tempel isi` dengan perintah ini.

```sql
SOURCE backend/src/db/source_schema.sql;
```

Setelah selesai pada DB1, buka koneksi ke host DB2 dari akar repo.

```powershell
mysql -h host-db2 -P 3306 -u admin_db2 -p
```

Di prompt `mysql>`, gunakan [blok DB2](#db2-menyimpan-hasil).
Ganti kedua komentar `Tempel isi` dengan perintah berikut.

```sql
SOURCE backend/src/db/dashboard_schema.sql;
SOURCE backend/src/db/builder_schema.sql;
```

#### Blok SQL untuk kedua cara

Sebelum menjalankan blok, ganti `ip_aplikasi` dengan IP komputer aplikasi sebagaimana terlihat oleh host MySQL.
Ganti contoh password dengan password untuk setiap akun.

##### DB1 menyimpan sumber

Gunakan koneksi **DB1**.
Ambil skema dari [`source_schema.sql`](backend/src/db/source_schema.sql).

```sql
CREATE DATABASE airline_source CHARACTER SET utf8mb4 COLLATE utf8mb4_bin;
USE airline_source;
-- Tempel isi backend/src/db/source_schema.sql di sini.

CREATE USER 'airline_ingest'@'ip_aplikasi' IDENTIFIED BY 'ganti_password_ingest';
CREATE USER 'airline_source_reader'@'ip_aplikasi' IDENTIFIED BY 'ganti_password_source_reader';
GRANT SELECT, INSERT, UPDATE, DELETE ON airline_source.* TO 'airline_ingest'@'ip_aplikasi';
GRANT SELECT ON airline_source.* TO 'airline_source_reader'@'ip_aplikasi';

SHOW TABLES;
```

Periksa bahwa `source_runs` dan `source_records` muncul.

##### DB2 menyimpan hasil

Gunakan koneksi **DB2**.
Ambil skema hasil dari [`dashboard_schema.sql`](backend/src/db/dashboard_schema.sql).
Ambil skema catatan builder dari [`builder_schema.sql`](backend/src/db/builder_schema.sql).

```sql
CREATE DATABASE airline_dashboard CHARACTER SET utf8mb4 COLLATE utf8mb4_bin;
USE airline_dashboard;
-- Tempel isi backend/src/db/dashboard_schema.sql di sini.
-- Tempel isi backend/src/db/builder_schema.sql setelahnya.

CREATE USER 'airline_dashboard_reader'@'ip_aplikasi' IDENTIFIED BY 'ganti_password_dashboard_reader';
CREATE USER 'airline_builder'@'ip_aplikasi' IDENTIFIED BY 'ganti_password_builder';
GRANT SELECT ON airline_dashboard.* TO 'airline_dashboard_reader'@'ip_aplikasi';
GRANT SELECT, INSERT, UPDATE, DELETE ON airline_dashboard.* TO 'airline_builder'@'ip_aplikasi';

SHOW TABLES;
```

Periksa bahwa `runs`, `flights`, `flags`, `nationality_entries`,
`summaries`, dan `builder_checkpoints` muncul.

Jika semua tabel sudah muncul, lanjutkan ke [pengaturan koneksi aplikasi](#3-atur-koneksi-aplikasi).

### 3. Atur koneksi aplikasi

Jika `backend/.env` belum ada, salin berkas contoh.

```powershell
Copy-Item backend/.env.example backend/.env
```

Buka `backend/.env` di editor teks. Ganti alamat host dan port sesuai instalasi.
Isi setiap password dengan nilai yang Anda gunakan pada perintah `CREATE USER`.

```dotenv
SOURCE_DB_HOST=host-db1
SOURCE_DB_PORT=3306
SOURCE_DB_DATABASE=airline_source
SOURCE_DB_USER=airline_ingest
SOURCE_DB_PASSWORD=ganti_password_ingest
SOURCE_DB_READER_USER=airline_source_reader
SOURCE_DB_READER_PASSWORD=ganti_password_source_reader

DASHBOARD_DB_HOST=host-db2
DASHBOARD_DB_PORT=3306
DASHBOARD_DB_DATABASE=airline_dashboard
DASHBOARD_DB_USER=airline_dashboard_reader
DASHBOARD_DB_PASSWORD=ganti_password_dashboard_reader
DASHBOARD_DB_WRITER_USER=airline_builder
DASHBOARD_DB_WRITER_PASSWORD=ganti_password_builder

SIMULATION_MODE=false
```

Jika `ETL_CONTROL_TOKEN` kosong, buat token pada komputer aplikasi.

```powershell
python -c "import secrets; print(secrets.token_hex(32))"
```

Salin hasilnya ke `ETL_CONTROL_TOKEN` di `backend/.env`.

Pertahankan nilai lain dari [contoh konfigurasi](backend/.env.example) untuk menjalankan aplikasi secara lokal.
Jika alamat frontend berubah, masukkan alamat asal frontend pada `FRONTEND_ORIGINS`.
Jika alamat API berubah, setel metadata `api-base-url` di [`frontend/index.html`](frontend/index.html).

## Jalankan dengan data contoh

```mermaid
---
config:
  themeVariables:
    fontSize: "22px"
  architecture:
    iconSize: 92
    padding: 12
    idealEdgeLengthMultiplier: 1.1
---
architecture-beta
    service file(disk)[1 Berkas contoh]
    service test(server)[2 Server uji HTTP]
    service input(server)[3 Penerima data]
    service db1(database)[4 DB1 host sumber]
    service build(server)[5 Buat hasil]
    service db2(database)[6 DB2 host hasil]
    service api(server)[7 API baca]
    service view(internet)[8 Dashboard]

    junction rTop
    junction rMid
    junction m3
    junction m2
    junction m1
    junction m0
    junction lMid
    junction lBottom

    file:R --> L:test
    test:R --> L:input
    input:R --> L:db1

    db1:R -- L:rTop
    rTop:B -- T:rMid
    rMid:L -- R:m3
    m3:L -- R:m2
    m2:L -- R:m1
    m1:L -- R:m0
    m0:L -- R:lMid
    lMid:B -- T:lBottom
    lBottom:R --> L:build

    build:R --> L:db2
    db2:R --> L:api
    api:R --> L:view
```

Launcher menyalakan server uji di komputer aplikasi.
Saat aplikasi meminta satu bulan melalui HTTP, server uji mengirim berkas contoh untuk bulan itu.
Untuk contoh bawaan, siapkan `backend/data/dummy_passanger_airlines_export_202508.json`.
Isi berkas contoh berasal dari Agustus 2026.
Jika nama berkas berbeda, atur [pemetaan bulan](#gunakan-berkas-lain).

### Launcher PowerShell

1. Pastikan MySQL berjalan pada kedua host.
2. Jalankan launcher dari akar repo.

   ```powershell
   powershell -ExecutionPolicy Bypass -File .\start-local.ps1
   ```

3. Setelah launcher siap, jalankan perintah berikut dari terminal kedua.

   ```powershell
   python backend/src/trigger_etl.py --month 2026-08
   ```

4. Tunggu sampai CLI menampilkan status `published`.
5. Buka [dashboard](http://127.0.0.1:8080/).
6. Periksa bahwa dashboard menampilkan data Agustus 2026.

Launcher memulai sumber uji, layanan ETL, builder, API, dan frontend.
Untuk menghentikan layanan aplikasi, tekan `Ctrl+C` di terminal launcher.

### Gunakan berkas lain

Jika nama berkas berbeda, gunakan `-MonthFile YYYY-MM=PATH`.
Isi bulan sesuai tanggal data di dalam berkas.

```powershell
.\start-local.ps1 -MonthFile '2026-08=backend/data/ekspor-agustus.json'
```

### Jalankan server uji secara manual

Jika Anda ingin melihat log simulator langsung, isi pengaturan berikut di `backend/.env`.

```dotenv
HUBNET_BASE_URL=http://127.0.0.1:8100
HUBNET_USER=simulasi
HUBNET_PASS=simulasi
```

Jalankan sumber uji dari akar repo.

```powershell
python backend/dev/fake_hubnet.py --port 8100 --month-file '2026-08=backend/data/dummy_passanger_airlines_export_202508.json'
```

Kemudian [mulai layanan aplikasi](#mulai-layanan-satu-per-satu).
Jalankan pemicu CLI dari langkah 3 di bagian [launcher](#launcher-powershell).

### Terbitkan dari dashboard

Jika Anda ingin memicu pemeriksaan lewat browser, setel `SIMULATION_MODE=true` sebelum memulai aplikasi.

1. Buka [dashboard](http://127.0.0.1:8080/).
2. Pilih bulan yang memiliki berkas sumber.
3. Pilih **Jalankan Pengecekan**.
4. Konfirmasikan pilihan bulan.
5. Periksa hasil setelah dashboard selesai memuatnya.

## Hubungkan layanan sumber

[Klien HTTP](backend/src/ingest/hubnet_client.py) mengirim `POST` dengan parameter formulir `month` dan membaca array JSON.
Server uji menjalankan kontrak ini. Koneksi ke HUBNET asli belum terverifikasi.
Sebelum menghubungkan HUBNET, periksa alamat, autentikasi, dan format respons dengan pengelola layanan.

Setelah layanan tujuan terverifikasi, isi `HUBNET_BASE_URL`, `HUBNET_USER`, dan `HUBNET_PASS` di `backend/.env`.
[Mulai layanan aplikasi](#mulai-layanan-satu-per-satu) agar ETL memakai alamat tersebut.
Ganti bulan contoh pada perintah berikut.

```powershell
python backend/src/trigger_etl.py --month 2026-08
```

[Periksa publikasi](#periksa-publikasi) untuk run yang dilaporkan CLI.

## Mulai layanan satu per satu

Pakai cara ini jika Anda mengatur sendiri layanan sumber atau server uji.
Buka satu terminal untuk setiap perintah. Jalankan perintah dari akar repo.

1. Jalankan layanan pemicu ETL.

   ```powershell
   python -m uvicorn api.etl_app:app --app-dir backend/src --host 127.0.0.1 --port 8001
   ```

2. Jalankan builder.

   ```powershell
   python backend/src/builder.py
   ```

3. Jalankan API baca.

   ```powershell
   python -m uvicorn api.app:app --app-dir backend/src --host 127.0.0.1 --port 8000
   ```

4. Jalankan server frontend.

   ```powershell
   python -m http.server 8080 --bind 127.0.0.1 --directory frontend
   ```

Setelah layanan siap, jalankan pemicu untuk [server uji](#jalankan-server-uji-secara-manual)
atau [layanan sumber yang terverifikasi](#hubungkan-layanan-sumber).

## Periksa publikasi

Buka [dashboard lokal](http://127.0.0.1:8080/) setelah layanan siap.
Periksa apakah bulan yang Anda minta muncul pada **Bulan data**.
Untuk run baru, periksa status dengan `run_id` yang tercetak di terminal.
Ganti `UUID_ASLI` dan bulan pada contoh berikut.

```powershell
Invoke-RestMethod 'http://127.0.0.1:8000/api/runs/status?month=2026-08&run_id=UUID_ASLI'
```

Status `published` berarti hasil run tersebut sudah terbit di DB2.

### Periksa data di DBeaver

Jika Anda ingin melihat data sumber, pilih DB1 dan aktifkan `airline_source`.
Jalankan kueri berikut pada koneksi DB1.

```sql
SELECT run_id, period_month, status, record_count
FROM source_runs
ORDER BY started_at DESC;
```

Jika Anda ingin memeriksa publikasi, pilih DB2 dan aktifkan `airline_dashboard`.
Jalankan kueri berikut pada koneksi DB2.

```sql
SELECT run_id, period_month, status, published_at, record_count
FROM runs
WHERE status = 'published'
ORDER BY period_month DESC;
```

## Jadwalkan simulasi tiga bulan

Task Scheduler memicu satu bulan setiap lima menit selama akun Windows Anda masih login.
Jalankan semua perintah dari akar repo dengan akun Windows yang sama.

### Siapkan berkas sumber

Jalankan generator untuk membuat contoh Juni dan Juli dari ekspor Agustus.

```powershell
python backend/dev/generate_months.py
```

Jika launcher sudah berjalan, hentikan dengan `Ctrl+C`.
Mulai launcher dengan tiga pemetaan berikut.

```powershell
.\start-local.ps1 -MonthFile @(
    '2026-06=backend/data/simulation_2026-06.json',
    '2026-07=backend/data/simulation_2026-07.json',
    '2026-08=backend/data/dummy_passanger_airlines_export_202508.json'
)
```

### Pilih mode

Pilih satu perintah mode dari tabel.

| Mode | Bulan yang diproses | Perintah |
| --- | --- | --- |
| Rotate | Juni, Juli, dan Agustus secara berurutan. | `.\simulation.ps1 -Action Mode -Mode rotate` |
| Latest | Bulan terbesar dari daftar sumber. | `.\simulation.ps1 -Action Mode -Mode latest` |
| Custom | Satu bulan dari daftar sumber. | `.\simulation.ps1 -Action Mode -Mode custom -Month 2026-07` |

### Pasang, mulai, dan hentikan tugas

Jika tugas belum terpasang, jalankan `Install` sekali dari terminal kedua.
Jalankan `Start` untuk mengaktifkan tugas. Jalankan `Status` untuk memeriksa tugas.

```powershell
.\simulation.ps1 -Action Install
.\simulation.ps1 -Action Start
.\simulation.ps1 -Action Status
```

Untuk menghentikan pemicu berikutnya, jalankan perintah ini.

```powershell
.\simulation.ps1 -Action Stop
```

Tunggu pekerjaan aktif selesai. Tekan `Ctrl+C` pada terminal launcher.
Periksa log penjadwal di `backend/results/simulation/`.

## Backup dan pemulihan

### Buat backup kedua database

1. Jika penjadwal aktif, jalankan [perintah Stop](#pasang-mulai-dan-hentikan-tugas).
2. Tunggu pekerjaan aktif selesai.
3. Hentikan launcher dengan `Ctrl+C`.
4. Pastikan kedua server MySQL tetap berjalan.
5. Gunakan akun administrator backup pada `SOURCE_DB_USER` dan `DASHBOARD_DB_WRITER_USER` untuk sesi backup.
6. Jalankan perintah berikut dari akar repo.

   ```powershell
   python backend/dev/backup_simulation.py
   ```

Program memerlukan `mysql.exe` dan `mysqldump.exe`. Jika program berada di folder lain, tambahkan `--mysql-bin` dengan path foldernya.
Simpan dump SQL dan `verification.json` dari `backend/results/simulation-backups/`.
Periksa bahwa catatan verifikasi menyatakan kesamaan data dan struktur.
Gunakan kembali kredensial akun aplikasi sebelum memulai launcher.

### Pulihkan DB2 dari DB1

Jika MySQL pada host DB2 berhenti, nyalakan kembali layanan itu. Builder mencoba koneksi lagi setiap lima detik.

Jika data DB2 hilang, lakukan langkah berikut.

1. Hentikan launcher sebelum mengubah tujuan DB2.
2. Buat database kosong pada host DB2 dengan nama baru.
3. Terapkan kedua berkas skema dari [bagian DB2](#db2-menyimpan-hasil) pada database baru.
4. Beri akun baca dan akun builder hak akses ke database baru.
5. Isi `DASHBOARD_DB_DATABASE` dengan nama database baru.
6. Mulai kembali layanan aplikasi dengan pengaturan sumber sebelumnya.
7. Periksa bulan dan hasil yang terbit pada dashboard.

Gunakan versi kode dan dependensi yang sama dengan versi pembuat hasil sebelumnya.
Builder membaca DB1 untuk membentuk kembali DB2.

### Pulihkan data dari backup

Jika Anda akan memakai hasil restore, pilih dua schema dari `verification.json`.
Periksa nama `restore_schema` untuk DB1 dan DB2.
Lakukan perpindahan koneksi saat aplikasi berhenti.
Beri akun aplikasi hak akses pada schema restore sesuai blok [DB1](#db1-menyimpan-sumber) dan [DB2](#db2-menyimpan-hasil).
Gunakan nama schema restore pada `SOURCE_DB_DATABASE` dan `DASHBOARD_DB_DATABASE`.
Mulai kembali layanan aplikasi dengan pengaturan sumber sebelumnya.
Periksa bulan dan hasil sebelum mengaktifkan penjadwal.

## Pindahkan instalasi lama

Alat migrasi membaca database lama dan menyalin sumber serta hasil ke dua tujuan kosong.

1. Hentikan penjadwal dan layanan penulis lama.
2. Jalankan backup dengan konfigurasi `MYSQL_*` lama sebelum mengisi pengaturan DB1 dan DB2.

   ```powershell
   python backend/dev/backup_simulation.py
   ```

3. Buat database kosong pada kedua host. Jalankan hanya perintah `CREATE DATABASE` dari blok [DB1](#db1-menyimpan-sumber) dan [DB2](#db2-menyimpan-hasil).
4. Pertahankan nilai `MYSQL_*` untuk database lama.
5. Isi pengaturan DB1 dan DB2 untuk kedua tujuan.
6. Gunakan akun administrator pada kedua tujuan selama migrasi.
7. Jalankan perintah berikut dari akar repo.

   ```powershell
   python backend/src/db/cqrs_migration.py --output backend/results/cqrs-initial-migration
   ```

8. Periksa `verification.json` pada folder keluaran. Pastikan nilai `verified` adalah `true`.
9. Atur kembali akun aplikasi sesuai blok [DB1](#db1-menyimpan-sumber) dan [DB2](#db2-menyimpan-hasil).

Jika migrasi terputus setelah snapshot tersimpan, ulangi perintah dengan folder keluaran yang sama.
Simpan snapshot dan backup lama sebelum mengganti koneksi aplikasi.

## Periksa masalah

| Gejala | Tindakan |
| --- | --- |
| DBeaver gagal terhubung | Periksa alamat host dan port. Pastikan layanan MySQL pada host itu berjalan. |
| Pesan menyebut port sudah dipakai | Periksa terminal launcher yang sudah terbuka. Jalankan satu launcher untuk port yang sama. |
| Layanan ETL menjawab 401 | Samakan `ETL_CONTROL_TOKEN` pada API, layanan ETL, dan CLI. |
| CLI kehabisan waktu | Catat `run_id`. Pakai perintah di bawah untuk memeriksa run yang sama. |
| Dashboard belum menampilkan bulan | Periksa status publikasi. Buka log builder di `backend/results/local-launcher/`. |
| Dashboard meminta hasil terbaru | Pilih **Muat hasil terbaru**. Publikasi baru mengganti hasil lama untuk bulan yang sama. |

Untuk memeriksa run setelah waktu tunggu habis, ganti `UUID_ASLI` dengan nilai `run_id` dari CLI.
Gunakan bulan yang sama.

```powershell
python backend/src/trigger_etl.py --month 2026-08 --run-id UUID_ASLI
```

## Untuk pengembang

| Bagian repo | Isi |
| --- | --- |
| [`frontend/`](frontend/) | Halaman dashboard dan kode browser. |
| [`backend/src/api/`](backend/src/api/) | API baca dan layanan pemicu ETL. |
| [`backend/src/ingest/`](backend/src/ingest/) | Pembacaan sumber dan normalisasi. |
| [`backend/src/domain/`](backend/src/domain/) | Aturan kualitas data dan skor. |
| [`backend/src/db/`](backend/src/db/) | Penyimpanan, query, dan migrasi MySQL. |
| [`backend/dev/`](backend/dev/) | Alat simulasi, backup, dan pengukuran lokal. |

Jalankan tes dari akar repo dengan dependensi yang sudah terpasang.

```powershell
python -m pytest -q
```

Untuk melihat rute yang tersedia, buka [dokumentasi API lokal](http://127.0.0.1:8000/docs) setelah API baca berjalan.
