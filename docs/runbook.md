# Menjalankan dan memeriksa jalur bulanan

## Instalasi demo bersih

Demo memakai rekaman sintetis dari `backend/tests/fixtures/sample_records.json`.
Mulai dari salinan repo yang baru. Jalankan langkah Git di
[Ambil kode](../README.md#1-ambil-kode) dengan akun GitHub yang memiliki akses.
Gunakan internet untuk mengunduh paket. Browser juga memuat pustaka tampilan
yang dirujuk halaman frontend.

Browser memuat halaman dari port `8080` dan meminta JSON dari FastAPI pada
port `8000`. CLI mengirim perintah ke layanan kendali ETL pada port `8001`.
Worker menarik data fake HUBNET melalui HTTP pada port `8100` dan menulis
rekaman kiriman ke `source_records.payload` pada DB1. Builder membaca DB1 dan
menerbitkan hasil ke DB2. FastAPI membaca `runs`, `summaries`, dan `flights`
dari DB2.

### Windows 11 dengan Docker Desktop

1. Pasang [Git untuk Windows](https://git-scm.com/install/windows) dan
   [Docker Desktop](https://docs.docker.com/desktop/setup/install/windows-install/).
   Ikuti langkah resmi untuk mengaktifkan WSL 2. Mulai ulang Windows jika
   pemasang memintanya.
2. Buka Docker Desktop dan gunakan kontainer Linux. Jalankan
   `docker context show`, `docker version`, dan `docker compose version`.
   Pastikan bagian server tersedia dan menunjukkan Linux. Compose 2.23.1
   atau lebih baru diperlukan untuk konfigurasi inisialisasi MySQL.
3. Jalankan [quick start di README](../README.md#pilihan-a-instalasi-dengan-docker).
   Gunakan `docker compose ps` untuk memeriksa layanan. Buka
   `docker compose logs etl-control builder read-api db1 db2` jika publikasi
   gagal. Pemeriksaan `healthy` menandakan layanan siap menerima permintaan.
   CLI menampilkan hasil penerbitan tiap run.

### Ubuntu 24.04 WSL2 dengan Docker Engine

1. Unduh image WSL amd64 dari [rilis Ubuntu 24.04](https://releases.ubuntu.com/noble/).
   Cocokkan SHA-256 dengan `SHA256SUMS`. Gunakan nama dan direktori baru.
   Contoh perintah PowerShell berikut memakai WSL yang sudah terpasang.

   ```powershell
   $image = Read-Host 'Path lengkap berkas Ubuntu 24.04 amd64 dengan ekstensi .wsl'
   $namaUji = "Airline-Ubuntu-$([guid]::NewGuid().ToString('N').Substring(0,8))"
   $lokasi = Join-Path $env:LOCALAPPDATA $namaUji
   wsl --install --from-file $image --name $namaUji --location $lokasi --version 2 --no-launch
   wsl -l -v
   ```

2. Masuk ke distribusi baru dengan `wsl -d $namaUji`. Pada `/etc/wsl.conf`,
   aktifkan `systemd=true` di bagian `[boot]`. Isi bagian `[interop]`
   dengan `appendWindowsPath=false` supaya shell tidak mengambil CLI Docker
   dari Windows. Hentikan distribusi uji dengan `wsl --terminate $namaUji`,
   lalu buka lagi.
3. Biarkan Docker Desktop berhenti. Pasang paket dari
   [repositori resmi Docker Engine untuk Ubuntu](https://docs.docker.com/engine/install/ubuntu/#install-using-the-apt-repository)
   di dalam distribusi uji.

   ```bash
   sudo apt-get update
   sudo apt-get install -y ca-certificates curl git
   sudo install -m 0755 -d /etc/apt/keyrings
   sudo curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
   sudo chmod a+r /etc/apt/keyrings/docker.asc
   arch=$(dpkg --print-architecture)
   sudo tee /etc/apt/sources.list.d/docker.sources >/dev/null <<EOF
   Types: deb
   URIs: https://download.docker.com/linux/ubuntu
   Suites: noble
   Components: stable
   Architectures: $arch
   Signed-By: /etc/apt/keyrings/docker.asc
   EOF
   sudo apt-get update
   sudo apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
   sudo systemctl start docker
   sudo docker --host unix:///var/run/docker.sock version
   sudo docker --host unix:///var/run/docker.sock compose version
   systemctl show -p ActiveState -p MainPID docker.service
   sudo ss -xlpn | grep docker.sock
   sudo docker --host unix:///var/run/docker.sock info --format '{{.OperatingSystem}} {{.DockerRootDir}}'
   ```

4. Buka terminal Ubuntu dan biarkan terbuka selama demo. WSL dapat berhenti
   setelah terminal terakhir keluar, meskipun Docker berjalan sebagai layanan
   systemd. Tempatkan salinan proyek di direktori Linux. Jalankan perintah
   [quick start](../README.md#pilihan-a-instalasi-dengan-docker) dari terminal tersebut.
   Jika akun memerlukan sudo, ganti `docker compose` dengan
   `sudo docker --host unix:///var/run/docker.sock compose`.
   Buka dashboard dari browser Windows melalui localhost.
   [Masa hidup layanan systemd di WSL](https://learn.microsoft.com/en-us/windows/wsl/systemd)

### Windows 11 tanpa Docker

1. Pasang Git, [Python 3.12 x64](https://docs.python.org/3.12/using/windows.html),
   dan Visual C++ Redistributable yang diperlukan oleh
   [MySQL 8.4 untuk Windows](https://dev.mysql.com/doc/refman/8.4/en/windows-installation.html).
   Unduh dan ekstrak [ZIP MySQL 8.4.13 x64](https://dev.mysql.com/downloads/mysql/8.4.html).
   Satu salinan program MySQL dapat menjalankan dua proses dengan konfigurasi
   dan direktori data berbeda.
2. Dari salinan repo baru, buka PowerShell dan siapkan Python.
   Untuk mengulangi uji dengan Python privat, unduh paket
   [CPython 3.12.10 x64](https://www.nuget.org/packages/python/3.12.10)
   dan ekstrak isinya sebagai ZIP ke direktori baru. Gunakan
   `tools/python.exe` dari direktori tersebut sebagai `$basePython`.

   ```powershell
   $basePython = Read-Host 'Path lengkap python.exe versi 3.12'
   & $basePython -m venv .venv
   $python = (Resolve-Path '.venv\Scripts\python.exe').Path
   & $python -m pip --isolated install --no-cache-dir --only-binary=:all: -r backend/requirements-runtime.txt
   & $python -m pip check
   ```

3. Siapkan dua berkas opsi MySQL pada direktori demo. Gunakan contoh berikut
   untuk DB1. Untuk DB2, gunakan direktori data kosong lain dan port `3308`.
   Buat direktori data sebelum inisialisasi. Gunakan path absolut dengan
   garis miring ke depan pada berkas opsi.

   ```ini
   [mysqld]
   basedir="C:/path/mysql-8.4.13-winx64"
   datadir="C:/path/airline-demo/db1"
   bind-address=127.0.0.1
   port=3307
   character-set-server=utf8mb4
   collation-server=utf8mb4_bin
   mysqlx=OFF
   skip-log-bin
   ```

   Gunakan pengaturan ini pada direktori demo baru dengan koneksi loopback.
   Untuk setiap database, buka terminal PowerShell terpisah dan jalankan
   perintah berikut. Inisialisasi tiap direktori data satu kali.

   ```powershell
   $mysqlBin = Read-Host 'Path absolut folder bin dari ZIP MySQL'
   $mysqld = Join-Path $mysqlBin 'mysqld.exe'
   $ini = Read-Host 'Path absolut berkas opsi untuk instance demo ini'
   & $mysqld "--defaults-file=$ini" --initialize-insecure --console
   & $mysqld "--defaults-file=$ini" --console
   ```

4. Pada terminal ketiga, isi `$mysqlBin` dengan path folder `bin` dari ZIP.
   Buka klien DB1 dengan perintah berikut.

   ```powershell
   $mysqlBin = Read-Host 'Path absolut folder bin dari ZIP MySQL'
   & (Join-Path $mysqlBin 'mysql.exe') --no-defaults --protocol=TCP '--host=127.0.0.1' '--port=3307' --user=root --skip-password
   ```

   Jalankan
   [blok DB1](../README.md#db1-menyimpan-sumber) dan
   [blok DB2](../README.md#db2-menyimpan-hasil) pada port masing-masing.
   Keluar dari DB1 dengan `exit`. Buka DB2 memakai perintah yang sama
   dengan `'--port=3308'`.
   Gunakan `localhost` sebagai bagian host pada nama akun MySQL demo. Terapkan
   isi berkas skema pada tempat yang ditandai di setiap blok, lalu catat
   password akun demo.
5. Salin konfigurasi contoh dari akar repo. Lengkapi akun dari langkah
   sebelumnya dan gunakan pilihan berikut.

   ```powershell
   Copy-Item -LiteralPath 'backend/.env.example' -Destination 'backend/.env'
   ```

   | Pengaturan | Nilai demo |
   | --- | --- |
   | `SOURCE_DB_HOST` dan `DASHBOARD_DB_HOST` | `127.0.0.1` |
   | `SOURCE_DB_PORT` dan `DASHBOARD_DB_PORT` | `3307` dan `3308` |
   | `SOURCE_DB_DATABASE` dan `DASHBOARD_DB_DATABASE` | `airline_source` dan `airline_dashboard` |
   | Akun dan password | Akun dari kedua blok SQL, sesuai `SOURCE_DB_USER`, `SOURCE_DB_READER_USER`, `DASHBOARD_DB_USER`, dan `DASHBOARD_DB_WRITER_USER` |
   | `HUBNET_BASE_URL` | `http://127.0.0.1:8100` |
   | `HUBNET_USER` dan `HUBNET_PASS` | `simulasi` |
   | `ETL_BASE_URL` | `http://127.0.0.1:8001` |
   | `ETL_CONTROL_TOKEN` | Hasil dari `& $python -c "import secrets; print(secrets.token_hex(32))"` |
   | `SIMULATION_MODE` | `true` |

6. Mulai layanan aplikasi dari akar repo. Biarkan terminal launcher terbuka.
   Dari terminal kedua di akar repo, jalankan pemicu ETL.

   ```powershell
   powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\start-local.ps1 -Python $python -MonthFile '2026-08=backend/tests/fixtures/sample_records.json'
   ```

   ```powershell
   .\.venv\Scripts\python.exe backend/src/trigger_etl.py --month 2026-08
   ```

7. Buka [halaman pilihan dashboard](http://localhost:8080/mode.html) sesudah
   CLI menampilkan `published`. Saat selesai, hentikan launcher dengan
   Ctrl+C. Periksa port dan direktori data kedua instance demo melalui
   `SELECT @@port, @@datadir;` sebelum menghentikan MySQL.

   ```powershell
   & (Join-Path $mysqlBin 'mysqladmin.exe') --no-defaults '--host=127.0.0.1' '--port=3307' --user=root --skip-password shutdown
   & (Join-Path $mysqlBin 'mysqladmin.exe') --no-defaults '--host=127.0.0.1' '--port=3308' --user=root --skip-password shutdown
   ```

### Uji pemasang pada Windows bersih

Mulai dari Windows 11 yang baru dipasang untuk masing-masing jalur. Jika satu
perangkat uji dipakai bergantian, pulihkan snapshot awal sebelum pindah jalur.
Jalankan pemeriksaan ini sebelum memasang prasyarat atau menyalin repo.

```powershell
Get-ItemProperty -LiteralPath 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion' |
    Select-Object EditionID, DisplayVersion, CurrentBuild
Get-Command git.exe, py.exe, python.exe, docker.exe, mysqld.exe, wsl.exe -All -ErrorAction SilentlyContinue |
    Select-Object Name, Source
Get-Service -Name 'com.docker.service','MySQL*' -ErrorAction SilentlyContinue |
    Select-Object Name, Status
Get-ItemProperty -LiteralPath 'HKLM:\SOFTWARE\Microsoft\VisualStudio\14.0\VC\Runtimes\x64' -ErrorAction SilentlyContinue |
    Select-Object Installed, Version
netstat -ano -p TCP | Select-String ':(3306|3307|3308|8000|8001|8080|8100)\s+.*LISTEN'
```

Simpan identitas keadaan awal dan hasil pemeriksaan. Entri Python di
`WindowsApps` bisa berupa alias. Catat apakah interpreter benar-benar terpasang.
Catat tiap prasyarat sebagai sudah tersedia, dipasang saat uji, atau gagal
dipasang. Pada jalur Docker, simpan versi Engine dan Compose beserta daftar
image dan volume sebelum build dengan `docker image ls` dan
`docker volume ls`. Lanjutkan ke pemeriksaan browser di bawah.

### Pemeriksaan setelah instalasi

- Periksa bahwa katalog awal kosong. Setelah publikasi, Admin menampilkan
  enam penerbangan. Dashboard ZX menampilkan empat. Buka temuan dan rincian
  teknis. Muat ulang dan periksa bahwa maskapai tetap ZX.
- Hentikan DB1 setelah hasil terbit dan periksa bahwa browser tetap membaca
  versi yang sama. Jalankan DB1 kembali dan terbitkan bulan yang sama.
  Permintaan ke UUID hasil sebelumnya mendapat HTTP 410. Pilih
  **Muat hasil terbaru** dan periksa kode maskapai dan UUID baru.
- Untuk meninjau image, ukur image runtime dengan `docker image inspect`
  dan lihat penambahan ukuran tiap lapisan melalui `docker image history`.
  Gunakan `docker system df -v` untuk melihat ruang volume secara terpisah.
  Konteks build dibatasi oleh `.dockerignore` dan dependensi dibangun pada
  tahap terpisah. Bandingkan ukuran dari konfigurasi Docker Engine yang sama.
  [Panduan ukuran image Symflower](https://symflower.com/en/company/blog/2022/complete-guide-on-shrinking-container-images/)

## CQRS tahap 1

Mode ini memisahkan ingest sumber dari pembentukan hasil. Ingest hanya menulis
DB1. Builder membaca DB1 dengan akun SELECT dan menulis DB2. API hanya membaca
DB2. Kegagalan salah satu database tidak boleh menutup proses layanan lainnya.

Siapkan dua database kosong pada host berbeda. Terapkan
`backend/src/db/source_schema.sql` pada DB1. Terapkan
`backend/src/db/dashboard_schema.sql` lalu `backend/src/db/builder_schema.sql` pada DB2.
DDL ini tidak boleh diterapkan pada database kerja yang sudah berisi tabel.
Isi `SOURCE_DB_*`, `SOURCE_DB_READER_*`, `DASHBOARD_DB_*`, dan
`DASHBOARD_DB_WRITER_*` dari `.env.example`. Beri akun pembaca hanya SELECT.
Akun ingest boleh menulis registry dan record DB1. Akun builder boleh menulis
tabel hasil serta checkpoint DB2. Jangan berikan akun builder hak tulis DB1.

Jalankan `start-local.ps1` seperti biasa. Launcher juga menyalakan builder
pada mode dua DB. Untuk menjalankan komponennya sendiri, perintah builder
adalah `python backend/src/builder.py`. Ia mencoba lagi setiap lima detik.
Perintah operator tetap `python backend/src/trigger_etl.py --month YYYY-MM`.
CLI menunggu publikasi hasil. Worker ingest sendiri selesai saat DB1 commit.
Waktu tunggu CLI tidak membatalkan ingest atau builder. Periksa UUID yang sama
sebelum mencoba ulang.

DB2 mempertahankan kolom hasil, indeks, serta query jalur satu DB. Sumber JSON
dimiliki DB1 `source_records.payload`; salinan `flights.record_payload` tidak
disimpan pada DB2. Pemetaan informasi ada pada [desain](design.md#cqrs-tahap-1).
Semua scope ringkasan dipertahankan. Ingest tidak menjalankan pemeriksaan
kualitas. Registry memuat bulan permintaan, identitas UUID, status, waktu,
jumlah record, dan kelas error. Record serta penanda selesai disahkan bersama.
Registry lengkap tetap di DB1 dan dicerminkan ke checkpoint DB2. Run yang
benar-benar diproses juga muncul pada `runs` DB2. Sumber selesai yang dilewati
karena ada sumber lebih baru bukan kegagalan ingest. Status checkpoint-nya
`superseded`; pembacaan versi yang digantikan memberi HTTP 410.

Untuk membangun ulang DB2, arahkan konfigurasi dashboard ke tujuan kosong
yang sudah menerima kedua DDL. Jalankan kembali builder. DB1 tidak diubah.
Gunakan versi kode dan dependensi yang sama dengan pembentukan hasil asal.
Pemulihan lintas perubahan aturan belum membuktikan kesamaan hasil lama.
Migrasi seluruh database kerja lama ke registry sumber harus diverifikasi
sebelum pengalihan. Jangan menganggap jalur ingest baru sebagai migrasi data.

Hentikan scheduler dan layanan penulis lama sebelum migrasi awal. Pertahankan
`MYSQL_*` untuk sumber lama. Isi koneksi dua tujuan kosong tanpa mengganti
database kerja. Dari akar repo, jalankan:

```powershell
python backend/src/db/cqrs_migration.py --output backend/results/cqrs-initial-migration
```

Alat membaca sumber lama tanpa menulisnya. Alat menyimpan snapshot bertipe
dan receipt verifikasi. Ulangi perintah dengan path yang sama jika proses
terputus. Tujuan yang berisi data lain ditolak; tidak ada DROP atau penimpaan.
Seluruh run, hubungan pemilik hasil legacy, penanda payload yang sudah dihapus,
dan sumber yang masih tersedia diperiksa. Simpan snapshot dan backup.
Pengalihan bukan bagian dari perintah migrasi. Jangan mengalihkan layanan
sebelum semua syarat penerimaan lulus.

### Pengukuran dan penerimaan

Gunakan pengukuran baru untuk jalur satu DB dan kandidat dua DB. Jangan
menjalankan workload pembanding bersamaan. Samakan input, konfigurasi,
pemanasan, dan kondisi host. Ganti urutan percobaan pada pasangan berikutnya.
Ukur ingest terpisah dari builder. Catat juga waktu builder, latensi sampai
publikasi, CPU, RAM, dan perubahan saat volume bertambah.

Alat baca tanpa perubahan data:

```powershell
python backend/dev/benchmark_stage1.py --mode baseline --month 2026-08 --output backend/results/stage1-fresh/baseline-read.json
# Jalankan pada lingkungan kandidat setelah input yang sama selesai diterbitkan.
python backend/dev/benchmark_stage1.py --mode split --month 2026-08 --output backend/results/stage1-fresh/split-read.json
python backend/dev/benchmark_stage1.py --compare backend/results/stage1-fresh/baseline-read.json backend/results/stage1-fresh/split-read.json --output backend/results/stage1-fresh/comparison.json
```

Alat tersebut mengukur query dan alokasi data+indeks. Ia tidak mengukur ingest,
CPU, RAM, skala, atau latensi publikasi. Laporannya tidak menyatakan penerimaan
keseluruhan. Jalur lama menulis source dan hasil dalam INSERT yang sama;
baseline ingest yang setara belum terpisah. Waktu seluruh ETL bukan pengganti
baseline itu.

Pengukuran proses lengkap memakai `backend/dev/stage1_experiment.py` dengan
`--settings-file` yang berisi konfigurasi MySQL asli yang sudah dibaca.
Tidak ada nilai konfigurasi pengganti. Harness mengekspor kode `main`,
menyalin kode kandidat, lalu menjalankan pasangan secara bergantian pada
proses MySQL terpisah. PID server diperiksa melalui SQL, PID file, executable,
hubungan proses, dan port TCP. Tiap fase menyimpan CPU, RSS, memori private,
I/O, clock CPU, skema daya, status AC, kebijakan daya, dan identitas kode.
Kegagalan telemetry membatalkan hasil fase. Loopback pada satu laptop
tetap hanya simulasi proses, bukan bukti host produksi yang berbeda.

Query DB2 wajib lebih cepat. Ingest wajib berada pada 95 sampai 105 persen
dari baseline ingest yang setara. Total data+indeks kedua database wajib
tidak melebihi 110 persen baseline. Seluruh fitur, workflow operator, dan
pemulihan wajib cocok. Salah satu syarat gagal berarti kandidat tidak diterima.
Skema atau indeks tidak boleh dioptimasi diam-diam untuk melewati tahap ini.

Eksperimen yang selesai dengan pengukuran lengkap menyimpan hasil, pemantauan,
kode, dan identitas input. Harness menghentikan proses MySQL miliknya lalu
menghapus direktori data percobaan beserta binlog. Percobaan gagal menyimpan
direktori data untuk diagnosis. Gunakan pengaturan binlog, sinkronisasi, dan
kompresi yang sama pada pembanding, DB1, dan DB2.

Tes MySQL terarah memakai proses MySQL lokal terpisah. Setiap proses memakai
port sementara dan direktori data milik tes. Binlog dimatikan pada proses ini.
Fixture menghentikan proses dan membersihkan direktori data setelah tes.
Siapkan MySQL 8.4 dan paket Python `psutil` untuk menjalankan tes ini.
Setel `TEST_MYSQL_BIN` jika executable memakai lokasi selain instalasi Windows standar.

```powershell
python -m pip install psutil
$env:PYTHONPATH='backend/src'
$env:MYSQL_INTEGRATION='1'
$env:CQRS_MYSQL_INTEGRATION='1'
python -m pytest backend/tests/test_cqrs_mysql.py -q
```

Tes ini memeriksa perilaku beberapa proses MySQL pada satu laptop.

Panduan ini menjalankan simulasi lokal dari sumber HTTP sampai dashboard. Fake HUBNET menyajikan satu berkas bulan, layanan kendali ETL memulai worker, lalu worker menerbitkan hasil ke MySQL. Browser memuat berkas frontend terpisah dan meminta data dari API baca; browser tidak menghubungi database atau layanan ETL. Langkah ini membuktikan lingkungan lokal saja, bukan kesiapan produksi atau kontrak HUBNET asli.

<!-- stage1-final-evidence:start -->
### Pengukuran akhir kandidat CQRS tahap 1

VERIFIED: pembanding memakai kode asli `main` pada `5d65bb3`. Semua pasangan di bawah dijalankan baru dan berurutan. Ini simulasi proses MySQL pada satu laptop. Kandidat tidak diterima karena syarat kecepatan tidak lulus dan baseline ingest yang setara tidak tersedia.

Angka query adalah median 20 pengulangan setelah satu pemanasan per jenis. p95 adalah batas yang mencakup 95 persen sampel. Persentase negatif berarti kandidat lebih cepat. Angka setiap pasangan ada pada receipt JSON.

**1x original test input**. Input, kode, dan pengaturan ada pada `backend/results/stage1-experiment-005-final/manifest.json`.

| Pasangan | Data+indeks asli (byte) | DB1 (byte) | DB2 (byte) | Selisih gabungan |
| --- | ---: | ---: | ---: | ---: |
| 1 | 157515776 | 44810240 | 117571584 | +3.09% |
| 2 | 157515776 | 44810240 | 117571584 | +3.09% |
| 3 | 154370048 | 44810240 | 116506624 | +4.50% |

| Query | Asli median ms | DB2 median ms | Selisih median, % | Selisih p95, % |
| --- | ---: | ---: | ---: | ---: |
| overview | 83.75 sampai 85.47 | 82.19 sampai 86.57 | -3.84 sampai 3.37 | -4.24 sampai 4.87 |
| list | 176.64 sampai 178.60 | 170.72 sampai 172.01 | -3.95 sampai -2.93 | -2.83 sampai -0.46 |
| search | 217.74 sampai 219.68 | 212.04 sampai 218.50 | -2.62 sampai -0.13 | -4.90 sampai 2.23 |
| technical | 160.43 sampai 171.67 | 159.11 sampai 165.71 | -3.47 sampai -0.82 | -2.10 sampai -0.83 |
| detail | 79.14 sampai 82.42 | 81.53 sampai 85.82 | -0.86 sampai 8.44 | -1.56 sampai 5.93 |

| Fase | Durasi detik | CPU workload detik | RAM workload RSS MiB | RAM workload private MiB |
| --- | ---: | ---: | ---: | ---: |
| baseline | 53.68 sampai 54.28 | 54.83 sampai 56.14 | 1224.16 sampai 1229.68 | 1709.76 sampai 1713.10 |
| ingest | 4.87 sampai 5.23 | 4.84 sampai 5.23 | 940.12 sampai 960.92 | 1517.15 sampai 1539.26 |
| build | 47.97 sampai 48.78 | 49.81 sampai 50.34 | 1725.06 sampai 1739.77 | 2362.30 sampai 2371.88 |
| baseline_queries | 20.16 sampai 20.37 | 27.08 sampai 27.53 | 830.86 sampai 833.73 | 1330.18 sampai 1336.74 |
| split_queries | 19.58 sampai 19.82 | 26.22 sampai 26.45 | 791.97 sampai 795.87 | 1333.76 sampai 1340.97 |

Jejak overview dan detail mencatat koneksi dan snapshot MySQL 65.55 sampai 89.70 ms. Eksekusi SELECT pada jejak yang sama memakan 0.75 sampai 2.22 ms. Kedua jalur menjalankan perintah SELECT yang sama pada kasus profil.

**2x synthetic test input**. Input, kode, dan pengaturan ada pada `backend/results/stage1-experiment-006-final-scale2/manifest.json`.

| Pasangan | Data+indeks asli (byte) | DB1 (byte) | DB2 (byte) | Selisih gabungan |
| --- | ---: | ---: | ---: | ---: |
| 1 | 330153984 | 90046464 | 245071872 | +1.50% |
| 2 | 330153984 | 90046464 | 246120448 | +1.82% |
| 3 | 324894720 | 90046464 | 242958336 | +2.50% |

| Query | Asli median ms | DB2 median ms | Selisih median, % | Selisih p95, % |
| --- | ---: | ---: | ---: | ---: |
| overview | 111.85 sampai 117.29 | 87.94 sampai 90.16 | -23.88 sampai -19.39 | -21.79 sampai -11.11 |
| list | 1002.76 sampai 1194.47 | 252.47 sampai 259.80 | -78.25 sampai -74.76 | -77.23 sampai -76.02 |
| search | 1134.41 sampai 1301.09 | 346.14 sampai 357.06 | -72.56 sampai -69.49 | -71.99 sampai -70.77 |
| technical | 1015.86 sampai 1214.58 | 239.61 sampai 253.51 | -79.13 sampai -75.86 | -78.89 sampai -77.31 |
| detail | 76.05 sampai 84.28 | 80.19 sampai 82.86 | -4.84 sampai 8.96 | -4.16 sampai 3.60 |

| Fase | Durasi detik | CPU workload detik | RAM workload RSS MiB | RAM workload private MiB |
| --- | ---: | ---: | ---: | ---: |
| baseline | 105.39 sampai 110.69 | 108.05 sampai 113.09 | 1615.62 sampai 1618.77 | 2097.13 sampai 2099.03 |
| ingest | 8.72 sampai 9.54 | 9.41 sampai 9.73 | 1138.22 sampai 1155.85 | 1716.27 sampai 1726.46 |
| build | 97.52 sampai 102.49 | 100.64 sampai 105.67 | 2135.09 sampai 2143.83 | 2723.02 sampai 2728.84 |
| baseline_queries | 80.75 sampai 91.24 | 80.77 sampai 87.19 | 812.91 sampai 834.14 | 1330.81 sampai 1334.73 |
| split_queries | 28.67 sampai 29.59 | 42.05 sampai 44.05 | 832.99 sampai 834.39 | 1335.66 sampai 1337.20 |

Jejak overview dan detail mencatat koneksi dan snapshot MySQL 65.31 sampai 87.21 ms. Eksekusi SELECT pada jejak yang sama memakan 0.77 sampai 2.35 ms. Kedua jalur menjalankan perintah SELECT yang sama pada kasus profil.

CPU adalah waktu prosesor seluruh workload. RAM adalah puncak agregat pada sampel yang sama. RSS mencakup halaman bersama. Private mengukur alokasi privat proses. Waktu ETL asli dan waktu commit sumber adalah dua operasi berbeda.

**Publikasi dan pemulihan.**

Migrasi dan pembentukan ulang dari DB1 cocok untuk 5 run, 187825 flights, 871592 nationality_entries, 138394 flags, dan 6175 summaries. Seluruh 87 kasus HTTP memberi status dan JSON yang sama dengan kode asli. Kedua backup SQL berhasil dipulihkan dan diperiksa nilai serta struktur tabelnya. Penghentian proses DB1 membiarkan dashboard melayani hasil. Penghentian proses DB2 membiarkan ingest selesai pada DB1. Builder melanjutkan otomatis setelah DB2 hidup kembali.

Pada pengukuran alur lengkap yang terpisah, sumber selesai pada 5.10 detik dan hasil terlihat melalui HTTP pada 70.60 detik. Angka ini diukur dari input hingga hasil yang dapat dibaca. Ini bukan penjumlahan durasi fase. Polling pengamatan setiap 0,25 detik ikut dalam latensi tersebut.

**Ukuran setelah penggantian bulanan.** Kedua salinan dimulai dari lima run dan tiga bulan yang sama. Kode asli dan kandidat menerima dua input Agustus baru secara terpisah. Ukuran kandidat diambil setelah konfirmasi dan pemeliharaan sumber berjalan otomatis. Ini menguji riwayat dan penggantian, bukan hanya database kosong.

| Kasus | Asli data+indeks byte | DB1 byte | DB2 byte | Selisih gabungan |
| --- | ---: | ---: | ---: | ---: |
| Tiga bulan dan dua penggantian | 692158464 | 184991744 | 511885312 | +0.68% |

| Syarat | Keputusan |
| --- | --- |
| Data+indeks kedua DB maksimal 110% | PASS lokal |
| Semua query dashboard lebih cepat | FAIL, lihat regresi setiap pasangan |
| Ingest 95 sampai 105% dari ingest asli setara | TIDAK TERBUKTI. Asli menyimpan sumber dan hasil bersama. |
| Database pada host berbeda | TIDAK DIUKUR. Pengujian ini memakai satu laptop. |
| Migrasi, HTTP, outage proses, dan pemulihan | PASS lokal |
| Browser melalui API dan MySQL | Alur dashboard yang diperiksa lulus. Unduhan CSV belum terverifikasi. |
| Penerimaan tahap 1 | FAIL. Tidak ada pengalihan atau tahap 2. |

Seluruh CPU, I/O, RAM per proses, skema daya, AC, clock, sistem operasi, konfigurasi MySQL, identitas PID, dan puncak ukuran folder tersimpan pada `backend/results/stage1-acceptance.json` dan telemetry tiap fase. Puncak folder mencakup redo, binlog, tabel sistem dan schema percobaan yang dipertahankan; angka itu tidak disamakan dengan alokasi data+indeks. Suhu CPU tidak diukur langsung. Data 2x adalah data uji buatan, bukan kapasitas produksi.

<!-- stage1-final-evidence:end -->

### CQRS tahap 2 — perubahan 1

Mulai Tahap 2 Perubahan 1, `backend/src/db/dashboard_schema.sql` hanya membuat tiga tabel hasil pada DB2 (`runs`, `flights`, `summaries`) bersama `builder_checkpoints` (`builder_schema.sql`); `flags` dan `nationality_entries` tidak dibuat ataupun ditulis di DB2 (tanpa view kompatibilitas). Jalur satu DB (`schema.sql`) tetap mempertahankan lima tabel, dan seluruh bukti Tahap 1 di atas dibekukan sebagai baseline.

## 1. Siapkan lingkungan

Dari akar repo, pasang dependensi Python dan siapkan MySQL 8.4 LTS dengan skema `backend/src/db/schema.sql`. Salin atau isi konfigurasi `backend/.env` berdasarkan `backend/.env.example`; jangan tampilkan atau kirim nilai kredensial.

```powershell
pip install -r backend/requirements.txt
```

Isi koneksi MySQL (`MYSQL_HOST`, `MYSQL_PORT`, `MYSQL_DATABASE`, `MYSQL_USER`, `MYSQL_PASSWORD`). Untuk simulasi, setel `HUBNET_BASE_URL=http://127.0.0.1:8100`, `HUBNET_USER=simulasi`, dan `HUBNET_PASS=simulasi`. Pilih origin frontend yang diizinkan di `FRONTEND_ORIGINS`, misalnya `http://127.0.0.1:8080,http://localhost:8080`.

`ETL_CONTROL_TOKEN` harus memiliki nilai dan sama pada proses API, layanan ETL, serta CLI. Simpan hanya di `backend/.env`; token tidak digunakan oleh browser. `ETL_BASE_URL` menunjuk ke `http://127.0.0.1:8001`. Nilai contoh untuk layanan ETL adalah `ETL_LISTEN_HOST=127.0.0.1`, `ETL_LISTEN_PORT=8001`, `ETL_START_TIMEOUT_SECONDS=20`, `ETL_REQUEST_TIMEOUT_SECONDS=30`, `ETL_POLL_INTERVAL_SECONDS=1`, dan `ETL_RUN_TIMEOUT_SECONDS=3600`. `SIMULATION_MODE=false` adalah nilai bawaan.

Sediakan ekspor simulasi di `backend/data/`. Jangan memakai snapshot JSON sebagai sumber dashboard.

## 2. Jalankan sumber uji

Buka terminal pertama dari akar repo:

```powershell
python backend/dev/fake_hubnet.py --port 8100 --month-file "2026-08=backend/data/dummy_passanger_airlines_export_202508.json"
```

Pemetaan `--month-file YYYY-MM=PATH` wajib eksplisit dan dapat diulang untuk bulan lain. Tanggal di semua 63.284 rekaman sumber contoh adalah Agustus 2026, meskipun nama berkas memuat 202508. Fake HUBNET mengirim isi sumber tanpa menyaring tanggal baris.

## 3. Jalankan layanan ETL dan API baca

Buka terminal kedua dari akar repo untuk layanan ETL. Layanan ini hanya menerima kontrol privat bertoken dan mengatur proses worker.

```powershell
uvicorn api.etl_app:app --app-dir backend/src --host 127.0.0.1 --port 8001
```

Buka terminal ketiga dari akar repo untuk API baca. Proses ini membaca MySQL dan tidak menyajikan berkas frontend atau menjalankan worker.

```powershell
uvicorn api.app:app --app-dir backend/src --host 127.0.0.1 --port 8000
```

Kedua layanan memakai konfigurasi dari `backend/.env`. Untuk simulasi lokal, pertahankan bind loopback. Jangan menerbitkan layanan kendali ETL ke jaringan yang tidak dipercaya.

## 4. Layani frontend statis

Buka terminal keempat dari akar repo:

```powershell
python -m http.server 8080 --bind 127.0.0.1 --directory frontend
```

Buka `http://127.0.0.1:8080/`. Frontend meminta API pada `http://localhost:8000`; origin yang dipakai browser harus tercantum di `FRONTEND_ORIGINS`. Batas API dan waktu tunggu disetel di metadata `frontend/index.html`: request biasa 5.000 ms, penerimaan pemicu 35.000 ms, waktu tunggu run UI 300.000 ms, dan polling status 1.000 ms. Waktu tunggu UI tidak membatalkan worker; jika batas tercapai, lanjutkan pemeriksaan memakai `run_id`. Pada browser network panel, pastikan data berasal dari API baca dan tidak ada permintaan ke MySQL, fake HUBNET, atau layanan ETL.

## 5. Jalankan satu bulan

Di terminal kelima dari akar repo, pilih bulan secara eksplisit:

```powershell
python backend/src/trigger_etl.py --month 2026-08
```

CLI membuat satu UUID `run_id`, mengirim permintaan ke layanan ETL, lalu memeriksa run yang sama setiap satu detik hingga terminal. Jika jawaban POST hilang, CLI mengulang permintaan memakai UUID yang sama. Opsi `--timeout-seconds` dapat membatasi waktu tunggu; timeout tidak membatalkan worker, jadi simpan dan periksa `run_id`. Kode keluar 0 berarti status akhir `published` atau `superseded`; kegagalan atau timeout memberi kode keluar nonnol.

Layanan ETL menerima `POST /runs?month=YYYY-MM&run_id=<UUID>` dengan `Authorization: Bearer <ETL_CONTROL_TOKEN>`. HTTP 202 diberikan hanya setelah lock worker diperoleh dan row run `running` tersimpan di MySQL; jika run sudah selesai saat respons dibuat, layanan mengembalikan HTTP 200 beserta status akhirnya. `GET /runs/{run_id}` membaca status tepat untuk run tersebut. Rute privat ini tidak dipanggil browser.

Untuk tombol manual dashboard, setel `SIMULATION_MODE=true` sebelum memulai API baca. Tombol hanya muncul pada mode tersebut dan memiliki keterangan saat pointer berada di atas tombol atau saat tombol mendapat fokus keyboard. API menerima `POST /api/runs?month=YYYY-MM&run_id=<UUID>&source=hubnet` hanya pada mode simulasi, lalu memproxy permintaan ke layanan ETL. API menolak pemicu dengan HTTP 403 saat mode simulasi mati. Jangan gunakan tombol dan CLI bersamaan untuk memulai bulan yang sama.

Untuk pemicu lima menit, gunakan bagian Simulasi Task Scheduler di bawah. CLI juga menerima `--run-id <UUID>` untuk melanjutkan percobaan yang sama.

## 6. Periksa jalur sampai browser

1. Jalankan satu run dan simpan `run_id` yang dicetak CLI.
2. Di browser, buka dashboard dan pastikan `GET /api/months` mengembalikan `months`, `default_month`, dan `simulation_mode`.
3. Pastikan dashboard meminta satu `GET /api/overview` untuk bulan terpilih. Responsnya menetapkan `run_id`; semua permintaan temuan, grafik, filter, dan rincian berikutnya harus tetap membawa pasangan `month` dan `run_id` itu.
4. Minta `GET /api/runs/status?run_id=<UUID>` dan cocokkan `run_id`, bulan, serta status akhirnya dengan keluaran CLI. API membaca status tepat dari MySQL, bukan meneruskan permintaan status ke layanan ETL. `GET /api/runs/status?month=YYYY-MM` tetap mengembalikan status run terbaru untuk kompatibilitas.
5. Periksa tabel MySQL `runs`, `flights`, `flags`, `nationality_entries`, dan `summaries` untuk run tersebut. Cocokkan jumlah yang benar-benar disimpan dengan ringkasan run. Metadata run lama harus tetap ada. Hasil lama bulan yang diganti memiliki payload_deleted_at dan tidak menyimpan rincian lagi.
6. Buka tab bulan atau filter dashboard dan pastikan hanya request baca ke API port 8000 yang terjadi. Data sumber fake HUBNET dan MySQL tidak boleh diakses browser secara langsung.

## Bukti historis per 30 Oktober 2026

Bukti berikut merekam kebijakan penyimpanan pada saat uji. Kontrak penggantian bulanan sekarang dijelaskan dalam desain. Pembacaan versi lama pada bukti ini tidak menjadi jaminan retensi baru.

| Pemeriksaan | Hasil teramati |
| --- | --- |
| Suite backend biasa | 227 lulus, 1 dilewati. `MYSQL_INTEGRATION` tidak diaktifkan pada suite ini; run lokal terpisah di bawah memakai MySQL aktif tanpa membersihkan versi lama. |
| Pemeriksaan setelah guard respons | 63 lulus pada subset API dan kontrol ETL. `compileall` dan Ruff terarah lulus untuk `backend/src/api/etl_app.py`, `backend/src/trigger_etl.py`, `backend/tests/test_etl_control.py`, dan `backend/src/api/app.py`; ini bukan klaim bahwa seluruh repo bersih dari temuan Ruff. |
| Run jalur penuh | `trigger_etl.py --month 2026-08` memakai fake HUBNET lokal dan berstatus `published`, `run_id=6219185a-3912-41bd-9ea1-7cf21ff5528a`. API overview membaca 63.284 penerbangan, 8.791.159 penumpang, 50.760 lengkap, 32.211 valid, 5.128 warning, 1.720 duplikat, 16.490 tidak sesuai, 10.804 tidak lengkap, dan 31.073 temuan. Angka berasal dari ekspor lokal Agustus 2026. |
| Versi lama | `run_id=0e5450c6-936b-41a0-8d8f-130679561b35` berubah menjadi `superseded` dan tetap dapat dibaca dengan `run_id` tersebut; overview tanpa ID memilih run baru. |
| Penguncian dan replay | Pemicu UUID kedua saat worker berjalan mendapat HTTP 409; status ID kedua memberi 404. POST ulang ID yang sudah terbit mengembalikan 200 dan run yang sama. Menggunakan ID itu untuk bulan berbeda mendapat 409. |
| Proses dan browser | Server statis 8080, API baca 8000, layanan ETL 8001, fake HUBNET 8100, dan MySQL lokal dipakai bersama. API menyajikan JSON, bukan halaman frontend; endpoint root API memberi 404 dan permintaan ETL tanpa token memberi 401. Browser menampilkan semua maskapai, lalu filter JT setelah state pencarian direset. Request JT setelah run baru terbit tetap memakai ID run lama yang dipilih. |
| Tombol simulasi | Dengan mode bawaan mati, tombol tidak ditampilkan. Dengan `SIMULATION_MODE=true`, tombol muncul; tooltip terlihat saat fokus keyboard dan tersembunyi setelah Escape. Hover pointer tidak diverifikasi terpisah. |

Run ini membuktikan jalur lokal untuk ekspor tersebut, bukan kapasitas produksi. Tidak dilakukan benchmark performa; lingkungan sesi ini tidak dikendalikan untuk membentuk baseline waktu muat atau kapasitas.

## 7. Catatan ETL dan pemulihan

`backend/src/etl_trace.py` merekam aksi ETL dalam trace JSONL di `backend/results/etl-traces/`. Span berisi trace ID, parent span, run ID bila tersedia, bulan, waktu UTC, durasi monotonic, status, kelas error yang aman, dan hitungan/byte/batch sesuai operasi. Header `X-ETL-Trace-ID` mengaitkan worker dan fake HUBNET sampai seluruh body selesai dikirim.

Urutan aksi yang dicatat meliputi pemilihan konfigurasi, koneksi/lock/recovery/start run, HTTP dan body/JSON, normalisasi per kolom, kelompok aturan, pemetaan kebangsaan, label/duplikat, laporan, penyelarasan dan serialisasi payload, setiap batch dan kueri SQL, rekonsiliasi/publikasi/commit, serta rollback/unlock/close saat gagal. Loop rekaman dicatat sebagai aksi kelompok; setiap kejadian I/O dicatat terpisah. Trace gagal ditulis berarti run gagal, bukan kehilangan catatan diam-diam.

Log sumber memakai akhiran `-source-<id>.jsonl`. File trace gitignored, diagnostik saja, tidak memuat password, header Authorization, isi penumpang, atau parameter SQL, dan tidak dibaca dashboard. Tidak ada sampling atau penghapusan otomatis.

Jangan menjumlahkan `duration_ms` induk dan anak. Durasi total adalah rentang monotonic sampai koneksi ditutup; `self_ms` mengukur waktu di luar anak. `trace.complete` mencatat jumlah event dan biaya logging, tetapi tidak mencakup penulisan event penutup dan penutupan file.

- Fake HUBNET tidak menemukan bulan atau berkas: periksa mapping eksplisit; tidak ada baris yang diterbitkan sebagian.
- HTTP terputus, JSON rusak/bukan array objek, respons kosong, atau tanggal sumber berada di luar bulan: run gagal dan versi terbit lama tetap tersimpan.
- MySQL tidak tersedia: API mengembalikan HTTP 503 dan dashboard menampilkan galat atau data kosong, tanpa snapshot pengganti.
- API tidak dapat menghubungi ETL: periksa alamat `ETL_BASE_URL`, status proses port 8001, dan konfigurasi token. Tidak ada token yang harus dimasukkan ke browser.
- Run lain sedang memegang lock: pemicu menerima HTTP 409. Tunggu status run tersebut, lalu putuskan apakah akan memulai run baru.
- POST atau koneksi terputus sehingga hasil awal tidak diketahui: lanjutkan pemeriksaan pada `run_id` yang sama; jangan membuat versi baru secara buta. CLI mengulang POST dengan ID yang sama dalam satu proses.
- SQL gagal sebelum COMMIT: publikasi semua atau tidak sama sekali dan versi lama tetap aktif. Jika koneksi putus saat COMMIT, periksa status `run_id` di MySQL sebelum mencoba lagi.
- Trace tersedia di `backend/results/etl-traces/`; cocokkan trace ID worker/sumber dengan `run_id` MySQL. Jangan menghapus trace atau versi run untuk menutup kegagalan.

## 8. Backup dan migrasi penanda hasil

Hentikan pemicu otomatis dan tunggu worker selesai. Tutup launcher dengan Ctrl+C. Periksa tidak ada worker running dan layanan aplikasi telah berhenti. Jangan mematikan MySQL untuk backup.

```powershell
.\simulation.ps1 -Action Stop
python backend/dev/backup_simulation.py
```

Jika tugas belum dipasang, lewati perintah Stop. Backup SQL dan receipt `verification.json` berada di folder baru `backend/results/simulation-backups/<stempel-UTC>/`. Program tidak menampilkan password. Program memakai pengunci worker, membuat schema restore baru, dan membandingkan struktur serta seluruh row bertipe dalam urutan primary key. Charset eksplisit yang ekuivalen dinormalkan saat membandingkan teks DDL. SHA-256 pada receipt hanya memeriksa integritas backup.

Dalam mode dua DB, perintah yang sama mencadangkan DB1 dan DB2. Dump dan
schema restore masing-masing dipertahankan. DB1 mencakup `source_runs` dan
`source_records`. DB2 mencakup lima tabel hasil serta `builder_checkpoints`.
Pengunci ingest, publikasi, dan pemeliharaan sumber dipegang selama verifikasi.
Receipt gabungan hanya ditulis setelah kedua restore cocok. Akun administrasi
backup harus dapat membuat schema restore pada masing-masing host. Hak itu
tidak diperlukan oleh akun pembaca dashboard atau pembaca builder.

Pertahankan dump, receipt, dan schema restore. Kegagalan tidak menghapus artefak tersebut. Program berhenti jika masih ada run running; periksa status dan pemulihan worker sebelum mengulang. Jangan membersihkan database untuk memaksa backup lolos.

Untuk database lama yang sudah memiliki digest/owner, tambahkan penanda hasil. Ganti path receipt dengan hasil backup yang benar:

```powershell
python backend/src/db/replacement_migration.py --backup-verification "backend/results/simulation-backups/<stempel-UTC>/verification.json"
```

Uji migrasi pada schema restore terlebih dahulu dengan `MYSQL_DATABASE` sementara menunjuk clone, lalu bandingkan respons overview dan rincian terhadap database kerja. Pulihkan nilai environment sebelum migrasi database kerja. Migrasi hanya menambah `runs.payload_deleted_at DATETIME(6) NULL`; tidak menghapus hasil atau metadata. Database baru memakai schema.sql lengkap. Database yang belum memiliki digest/owner memerlukan migrasi legacy di bagian berikut sebelum migrasi penanda.

DDL MySQL dapat commit otomatis. Jika migrasi gagal, periksa struktur aktif sebelum mencoba lagi. Pemulihan struktur penuh memakai dump SQL yang sudah diuji pada schema restore. Jangan mengganti database kerja dari backup tanpa memastikan target dan penghentian layanan.

## 9. Alat konsolidasi legacy

Alat ini dipertahankan untuk kompatibilitas. Jalur worker aktif tidak memanggil konsolidasi, fingerprint, atau penggunaan ulang hasil. Jangan menjalankannya sebagai bagian jadwal simulasi. Semua operasi legacy memerlukan layanan offline dan backup penuh yang sudah diuji.

```powershell
python backend/src/migrate_results.py --migrate-schema --api-offline
python backend/src/migrate_results.py
```

Perintah pertama menambah kolom digest/owner pada database lama. Perintah kedua hanya menampilkan rencana. Penerapan konsolidasi lama memakai `--apply --backup <path-baru> --api-offline`. Pemulihan memakai `--restore-backup <path> --api-offline`. Alat membandingkan payload bertipe dan memverifikasi backup JSONL. Kebijakan penggantian bulanan sekarang dimiliki desain; konsolidasi legacy tidak menggantikannya.

## 10. Simulasi Task Scheduler lima menit

Simulasi memakai sumber Juni/Juli hasil turunan dari Agustus. Ini pengujian lokal, bukan data tiga bulan HUBNET asli. Jalankan semua perintah dari akar repo. Akun Windows yang memasang tugas harus sama dengan akun yang menjalankan launcher dan memiliki dependensi Python.

Buat sumber pengembangan:

```powershell
python backend/dev/generate_months.py
```

Generator mempertahankan sumber asli. Juni tidak memuat tanggal 31. Keluaran berbeda ditolak kecuali operator memilih `--replace`. Selanjutnya jalankan launcher di terminal pertama:

```powershell
.\start-local.ps1 -MonthFile @('2026-06=backend/data/simulation_2026-06.json','2026-07=backend/data/simulation_2026-07.json','2026-08=backend/data/dummy_passanger_airlines_export_202508.json')
```

Di terminal kedua, pasang tugas sekali lalu aktifkan:

```powershell
.\simulation.ps1 -Action Install
.\simulation.ps1 -Action Start
.\simulation.ps1 -Action Status
```

Install membuat tugas nonaktif dan menolak menimpa tugas yang sudah ada. Start menjadwalkan pemicu pertama pada batas lima menit berikutnya. Tugas `HUBNET-ETL-Simulation` berjalan tiap lima menit selama sesi login Windows. Tidak perlu login dashboard. Layanan tetap dinyalakan manual. Tugas tidak membangunkan laptop, tidak mengejar jadwal terlewat, tidak membatasi operasi ke daya listrik, dan tidak menumpuk instance.

Pilih satu mode:

```powershell
.\simulation.ps1 -Action Mode -Mode rotate
.\simulation.ps1 -Action Mode -Mode latest
.\simulation.ps1 -Action Mode -Mode custom -Month 2026-07
```

Rotate memulai lagi dari Juni saat dipilih, lalu Juli dan Agustus berulang. Latest mengulang Agustus berdasarkan daftar sumber. Custom mengulang satu bulan terpetakan. Mode baru berlaku sesudah UUID tertunda direkonsiliasi. Bulan custom yang belum dipetakan ditolak; tambahkan sumber dan pemetaan fake HUBNET secara eksplisit sebelum memperluas daftar.

Periksa `backend/results/simulation/config.json`, `state.json`, `ticks.jsonl`, dan `runner.log`. Config menyimpan mode/sumber; state menyimpan posisi dan UUID tertunda; ticks mencatat bulan, mode, UUID, hasil, waktu UTC, serta durasi. Runner menyimpan keluaran CLI. Tidak ada berkas tersebut yang dibaca dashboard.

Stop hanya menonaktifkan pemicu berikutnya:

```powershell
.\simulation.ps1 -Action Stop
```

Worker aktif dibiarkan selesai. Ctrl+C pada launcher menghentikan layanan milik launcher, tetapi tidak menonaktifkan tugas Windows. Untuk mengakhiri simulasi, gunakan Stop, tunggu worker selesai, lalu Ctrl+C pada launcher. Untuk melanjutkan, mulai launcher dan gunakan Start.

Jika layanan mati, state tidak maju. Jika hasil belum pasti, UUID yang sama diperiksa lagi. Run gagal memakai UUID baru pada interval berikutnya untuk bulan yang sama. Kode 267009 pada Task Scheduler berarti tugas masih berjalan; periksa status run dan trace sebelum menilai kegagalan. Durasi melebihi lima menit menyebabkan instance pemicu berikutnya dilewati, bukan ditambahkan ke antrean.

### Pemeriksaan DBeaver

Pakai koneksi localhost, lalu pilih database yang sama dengan MYSQL_DATABASE. Set as default memastikan editor SQL tidak melekat ke database lain. Buka Tables untuk lima tabel dan View Diagram untuk relasi. DBeaver adalah klien; MySQL Server tetap proses terpisah.

Jalankan kueri baca berikut untuk ringkasan operasi:

```sql
SELECT run_id, period_month, status, started_at, finished_at,
       record_count, result_run_id, payload_deleted_at
FROM runs ORDER BY started_at DESC;

SELECT DATE_FORMAT(r.period_month,'%Y-%m') AS month,
       r.run_id, r.record_count, COUNT(f.row_no) AS stored_flights
FROM runs r LEFT JOIN flights f ON f.run_id=COALESCE(r.result_run_id,r.run_id)
WHERE r.status='published'
GROUP BY r.period_month,r.run_id,r.record_count;
```

Metadata run lama tetap terlihat walau hasilnya sudah dihapus. Periksa detail dan ringkasan pada UUID published. Refresh DBeaver setelah ETL selesai. Jangan mengubah angka hasil melalui editor tabel.

### Bukti pengujian simulasi

Audit awal melalui MySQL 8.4.13 menemukan dua run Agustus dengan satu pemilik hasil: 63.284 flights, 46.584 flags, 293.739 nationality_entries, dan 2.080 summaries. Pemeriksaan dimensi ringkasan menemukan 0 kombinasi ganda dan 0 ketidaksesuaian summary_key. Ini baseline audit, bukan bukti 3NF.

#### Interval nyata, 4 November 2026

Delapan pemicu Windows Task Scheduler selesai dengan hasil published. Waktu mulai ETL berasal dari runs.started_at, ditampilkan dalam UTC+7. Durasi runner berasal dari jam monotonic pada ticks.jsonl dan mencakup permintaan/status HTTP. Angka ini berasal dari laptop dengan pekerjaan verifikasi lain berjalan, bukan baseline atau kapasitas produksi.

| Mode | Bulan | Mulai ETL (UTC+7) | UUID | Durasi runner (detik) | Kode CLI |
| --- | --- | --- | --- | ---: | ---: |
| rotate | 2026-06 | 13:35:09 | `57510a36-de90-489a-bc8f-76436c108be7` | 72.594 | 0 |
| rotate | 2026-07 | 13:40:05 | `fc65baea-b4fe-4054-b71a-5f457577be5c` | 76.031 | 0 |
| rotate | 2026-08 | 13:45:06 | `7e6138eb-391b-4b8a-a990-ef598b3fccf6` | 100.312 | 0 |
| rotate | 2026-06 | 13:50:06 | `6e8611b8-a49b-48fb-8818-c00738222578` | 102.812 | 0 |
| latest | 2026-08 | 13:55:13 | `9e4492b6-1786-4671-a922-02251a13d218` | 126.11 | 0 |
| latest | 2026-08 | 14:00:07 | `7e41f732-0968-432c-8858-2f90ae17da6d` | 118.0 | 0 |
| custom | 2026-07 | 14:05:05 | `aa17d857-5a3c-4ad0-969d-cb2dec514954` | 77.11 | 0 |
| custom | 2026-07 | 14:10:08 | `84a01bce-1972-478d-bd69-44b90d7eb54a` | 101.297 | 0 |

Keempat pemicu rotate membuktikan Juni → Juli → Agustus → Juni. Dua latest mengulang Agustus dan dua custom mengulang Juli. Seluruh trace worker memuat pemeriksaan, laporan, dan db.write.replace_month; tidak memuat fingerprint input/logika atau lookup penggunaan ulang. Metadata seluruh run awal tetap ada. Tidak ada payload tersisa pada UUID yang ditandai terhapus. Hasil aktif tiap bulan cocok dengan jumlah flights yang tersimpan.

Tes biasa: 265 lulus dan 1 integration opt-in dilewati. Subset opt-in MySQL: 6 lulus. Ruff file baru dan sintaks JavaScript lulus. Uji HTTP nyata memberi 410 dan Cache-Control no-store pada sembilan rute hasil lama; metadata run tetap dapat dibaca. Browser headless membuktikan pembersihan angka, pemuatan versi terbaru, pelepasan terminal UUID lama, dan perlindungan terhadap respons 410 terlambat.

Runner dengan layanan mati diuji pada state terpisah dalam dua proses; UUID dan posisi tetap. Stop diuji saat worker aktif: tugas Enabled=false tanpa membatalkan worker, lalu Enabled=true; UUID yang sama selesai published. Tidak ada run yang melampaui lima menit pada uji ini; perilaku penolakan overlap dibuktikan melalui pengunci MySQL dan konfigurasi IgnoreNew, bukan klaim uji durasi di atas lima menit.

Bukti lokal: backend/results/simulation/acceptance.json, ticks.jsonl, audit.json, api-verification.json, browser-verification.json, generator-verification.json, stop-test.json, offline-test/verification.json, dan trace ETL. Backup sebelum perubahan tetap ada di backend/results/simulation-backups/20261104T062423Z/; utility backup juga diuji pada clone dengan receipt 20261104T064617Z. DBeaver diatur ke airline_checker dan View Diagram dibuka; verifikasi GUI lanjutan dihentikan atas permintaan pengguna.

#### Uji database kosong, 5 November 2026

Uji ini mengukur pengisian awal dan penggantian hasil melalui HTTP, worker Python, MySQL, API, dan browser. Database kerja dikosongkan setelah backup berhasil dipulihkan dan diverifikasi. Aplikasi dimulai ulang melalui launcher manual, sedangkan MySQL tetap hidup. Sentinel memeriksa bukti pada tiap batas langkah dan memberi FINAL PASS. Ini uji simulasi lokal, bukan kapasitas produksi atau bukti cache dingin.

**Persiapan dan pemulihan.** Backup berada pada `backend/results/cold-start-20261105/20261105T025937Z/database.sql`. Ukurannya 324.307.387 byte. SHA-256 integritas backup adalah `2279f9eaa995cb85727072555436f840c0bb59faef62854b70fcee5f3ed0d8a2`. Dump berlangsung pukul 09:59:38 sampai 09:59:43 UTC+7. Restore memakai database benchmark yang sudah ada, `airline_perf_audit_20261105`. Tidak ada database baru. Seluruh nilai baris bertipe pada lima tabel, DDL, constraint, foreign key, hubungan pemilik hasil, dan respons API katalog/overview/KPI/status untuk tiga bulan cocok. Layanan API sementara dihentikan setelah pembandingan.

Reset database kerja dilakukan dengan semua atau tidak sama sekali. Urutannya: hapus flags, nationality_entries, flights, summaries; kosongkan result_run_id; hapus runs; pastikan lima tabel kosong; lalu selesaikan bersama. Tidak ada TRUNCATE, DROP, atau penonaktifan foreign key yang dieksekusi. Penghapusan 11 metadata run adalah pengecualian satu kali yang dipilih pengguna. Backup dan schema hasil restore mempertahankan catatan awal. Aturan ETL normal tetap mempertahankan metadata run. Restore kembali ke `airline_checker` tidak dilatih; pemulihan hanya dibuktikan pada database benchmark.

**Pengukuran.** CLI memicu layanan ETL HTTP yang menjalankan worker. Setiap percobaan memakai UUID baru. Setiap run menunggu status published dan PASS Sentinel sebelum run berikutnya. Tidak ada percobaan ulang. Waktu berikut berasal dari run nyata. Waktu mulai adalah awal pengamatan CLI. Durasi CLI mencakup startup, permintaan HTTP, dan polling. Durasi worker berasal dari trace, hingga pembersihan koneksi.

| Urutan | Bulan | Mulai CLI (UTC+7) | UUID | CLI (detik) | Worker (detik) | Flights | Kode keluar |
| --- | --- | --- | --- | ---: | ---: | ---: | ---: |
| 1 | 2026-06 | 10:10:25 | `aad34ae3-38a4-472a-b983-12ec6ae40b77` | 80,393 | 74,431 | 61.257 | 0 |
| 2 | 2026-07 | 10:13:31 | `32aa09e2-07bc-4a31-aac3-ff1e3218c6b0` | 80,481 | 74,682 | 63.284 | 0 |
| 3 | 2026-08 | 10:16:38 | `5127f72c-ba1a-49b7-b9da-55a43245156c` | 76,530 | 71,088 | 63.284 | 0 |
| 4 | 2026-08 | 10:19:51 | `3b85e8c7-5d5b-439c-9e70-311673d544a9` | 89,556 | 83,452 | 63.284 | 0 |

Tahap worker berikut tidak saling tumpang tindih. Kolom lain mencakup pekerjaan worker di luar tahap yang dipisahkan.

| Run | Pemeriksaan | Laporan | Payload | INSERT | Penggantian | Lain | Satuan |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| Juni | 1,913 | 20,204 | 20,025 | 28,097 | 0,004 | 4,188 | detik |
| Juli | 1,891 | 20,195 | 22,357 | 26,188 | 0,027 | 4,024 | detik |
| Agustus pertama | 2,234 | 19,501 | 18,242 | 26,650 | 0,055 | 4,405 | detik |
| Agustus pengganti | 2,492 | 19,716 | 19,512 | 27,090 | 9,337 | 5,306 | detik |

Agustus pengganti lebih lama 12,364 detik daripada Agustus pertama pada pasangan observasi ini. Tahap penggantian bertambah 9,281 detik. Tahap lain menjelaskan sisa selisih durasi yang terukur. Ini satu observasi per kondisi. Perbandingan ini tidak mengisolasi sebab seluruh perubahan performa dan tidak membandingkan versi kode lama dengan baru. Durasi historis 112,356 detik berasal dari trace.complete pada `backend/results/etl-traces/656f03cd-f4a1-4414-bc55-c7acc90a8d30.jsonl`: run `7e41f732-0968-432c-8858-2f90ae17da6d`, Agustus, 4 November 2026, duration_ms 112356.0384. Durasi tersebut tidak direproduksi dan penyebabnya belum terbukti. Tidak ada perubahan kode aplikasi untuk uji ini.

Prioritas semua worker adalah Normal (nilai Windows 32). Sampel CPU masing-masing 57,031; 58,359; 55,703; dan 57,594 detik. Puncak RSS yang teramati masing-masing 510.332.928; 521.121.792; 522.756.096; dan 522.366.976 byte. RSS adalah RAM proses yang teramati, bukan seluruh penggunaan RAM sistem. Penghitung MySQL berlaku untuk seluruh server, termasuk pembacaan API dan pengawasan. Pada run Agustus pertama/pengganti, selisih Innodb_data_reads adalah 14.620/34.625; Innodb_data_writes 41.459/69.487; Innodb_os_log_written 179.851.264/272.711.168 byte; Innodb_buffer_pool_wait_free 0/6; dan Innodb_row_lock_waits 0/0. Nilai ini bukan bukti bahwa seluruh aktivitas tersebut berasal dari worker saja.

**Integritas hasil.** Setiap trace memuat pemeriksaan, pembentukan laporan, penulisan payload penuh, dan publikasi. Tidak ada fingerprint input/logika atau lookup penggunaan ulang hasil. Run Agustus pengganti menulis 63.284 flights, 293.739 nationality_entries, 46.584 flags, serta 2.080 summaries. Metadata dan seluruh nilai payload Juni/Juli tidak berubah selama publikasi bulan lain. Pembandingan akhir seluruh nilai baris bertipe pada empat tabel payload untuk ketiga bulan cocok dengan hasil restore, setelah run_id dikecualikan. Jumlah akhir: 187.825 flights, 138.394 flags, 871.592 nationality_entries, serta 6.175 summaries. Empat metadata run terdiri dari tiga published dan satu superseded. Payload Agustus pertama habis terhapus dan payload_deleted_at terisi.

**API dan browser.** Selama penggantian, sampel overview dan pembacaan browser masih memberi hasil lengkap dari UUID Agustus pertama. Setelah publikasi, sembilan rute hasil lama memberi HTTP 410 dengan RESULT_REPLACED dan Cache-Control no-store: overview, flights/1, kpis, metrics, trends, daily, findings, scorecard, dan insights. Rute runs/status tetap memberi HTTP 200 dengan status superseded dan result_available=false. Katalog tetap memuat tepat Juni, Juli, serta Agustus. Browser headless menerima 410 pada findings, mengosongkan D dan angka KPI menjadi tanda minus, lalu menampilkan Muat hasil terbaru. Klik tombol tersebut mengambil katalog dan overview baru. Permintaan findings berikutnya terikat UUID Agustus pengganti. Angka kembali 63.284 dan pesan penggantian hilang. Sesi browser uji ditutup tanpa mengendalikan layar pengguna.

**Batas dan bukti.** Cache MySQL dan Windows tidak dikosongkan. Pengosongan tabel mempertahankan alokasi fisik. Agustus pertama berjalan setelah Juni dan Juli. Pengamat proses serta sampel API sekitar tiap lima sampai enam detik berjalan selama pengukuran. Browser juga membaca versi lama selama penggantian. Sentinel mendapat Access denied saat membaca tugas Windows; bukti Disabled berasal dari keluaran Get-ScheduledTask yang diarsipkan Forge, pemeriksaan akhir Forge, serta pemeriksaan wajib sebelum reset dalam reset.py. Uji ini bukan pengukuran proses yang terisolasi dan bukan uji interval lima menit.

API Agustus pada kedua run memberi skor 85,1; kelengkapan 82,5; kesesuaian 73,2; kewajaran 87,4; serta keunikan 97,3. Nilai ini berbeda dari ledger historis 13 Oktober untuk skor dan kewajaran. Payload sebelum reset dan hasil baru cocok, sehingga selisih tersebut sudah ada sebelum uji ini. Penyebab selisih ledger belum diperiksa dalam pekerjaan ini.

Bukti lokal berada dalam direktori backup yang sama: `verification.json`, `before.json`, `restored.json`, `api-comparison.json`, `reset-receipt.json`, `readiness.json`, `runs/1/` sampai `runs/4/`, `final-verification.json`, `browser-*.json`, `summary.json`, serta `evidence-index.md`. Trace worker asli berada di `backend/results/etl-traces/`; salinannya ada pada setiap folder run. Keputusan pengawasan tersimpan dalam `sentinel-history.json`. Direktori results tidak dilacak Git dan tidak menjadi sumber dashboard.
