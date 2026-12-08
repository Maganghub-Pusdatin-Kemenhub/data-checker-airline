# Data Checker Airline

Laporan bulanan angkutan udara dari maskapai yang terintegrasi melalui HUBNET sering memuat ketidaklengkapan atribut, ketidaksesuaian format standar (kode rute, kebangsaan ISO, nomor penerbangan), anomali nilai operasional (jarak, kapasitas kursi, jumlah penumpang), serta duplikasi rekaman. **Data Checker Airline** mengotomatisasi verifikasi kualitas data tersebut dengan mengevaluasi setiap rekaman penerbangan terhadap empat dimensi aturan, yaitu kelengkapan (*completeness*), kesesuaian (*conformity*), kewajaran (*reasonableness*), dan keunikan (*uniqueness*), lalu mengagregasi temuan serta skor kualitas per maskapai dan per periode laporan. Hasil verifikasi disajikan melalui dashboard web interaktif dengan mode **Admin** (regulator) dan **Maskapai** untuk menelusuri rincian temuan tingkat penerbangan maupun mengekspor ringkasan evaluasi.

## Arsitektur Sistem

> **Catatan:** Penyimpanan dibagi menjadi dua database MySQL terpisah (Split 2-DB): **DB1 (`:3307`)** menyimpan JSON mentah hasil ingest, sedangkan **DB2 (`:3308`)** menyimpan hasil evaluasi siap baca untuk dashboard.

**Write / ETL**

```mermaid
flowchart LR
    hub["HUBNET"] -->|"ambil data bulanan"| wrk["etl-worker"]
    wrk -->|"1. simpan source data"| db1[("DB1 :3307<br/>airline_source")]
    db1 -.->|"baca source data jika rebuild DB2"| wrk
    wrk -->|"2. cek & simpan hasil"| db2[("DB2 :3308<br/>airline_dashboard")]
    etl["etl-api :8001"] -.->|"antrekan proses ETL"| db2
    db2 -.->|"ambil antrean ETL"| wrk

    style etl stroke:#d97706,stroke-width:2px,stroke-dasharray: 5 5
    linkStyle 4,5 stroke:#d97706,stroke-width:2px
```

**Read / Dashboard**

```mermaid
flowchart LR
    db2[("DB2 :3308<br/>airline_dashboard")] -.->|"SELECT"| api["read-api :8000"]
    api -->|"/api/*"| ui["frontend :8080"]
    ui --> user["Browser"]
```

| Komponen / Database | Host dan Port | Peran dan Koneksi Database |
| --- | --- | --- |
| **DB1 (`airline_source`)** | `127.0.0.1:3307` *(konfigurabel lewat `DB1_BIND` di Docker)* | Menyimpan JSON mentah pada `source_runs` dan `source_records` (payload bulan lama dipangkas setelah DB2 publish). |
| **DB2 (`airline_dashboard`)** | `127.0.0.1:3308` *(konfigurabel lewat `DB2_BIND` di Docker)* | Menyimpan hasil evaluasi pada `runs`, `flights`, dan `summaries`. |
| **`fake_hubnet`** | `127.0.0.1:8100` *(opsional via profil `fake-hubnet` di Docker)* | Mengirim file JSON bulanan melalui HTTP saat simulasi lokal. |
| **`etl-api` (`api/etl.py`)** | `127.0.0.1:8001` *(internal; opsional via profil `etl-queue` di Docker)* | Layanan kontrol bertoken Bearer (`POST /runs` menulis status `'queued'` ke tabel `runs` DB2 via `airline_etl_control`, `GET /runs/{run_id}`). **Tidak memegang kredensial HUBNET maupun DB1.** |
| **`etl-worker` (`worker.py`)** | Tidak ada port inbound (`run --rm` CLI / `etl-worker-queue --serve`) | Worker tanpa port: default berjalan one-shot via Cron/Scheduler (`docker compose run --rm etl-worker ...`), dan mode antrean `--serve` (`etl-worker-queue`, profil `etl-queue`): menarik HUBNET 1x, menulis DB1 (`airline_ingest`), evaluasi `checker` di memori, publish atomik ke DB2 (`airline_builder`), dan `--rebuild`. |
| **`read-api`** | `0.0.0.0:8000` *(konfigurabel lewat `READ_API_BIND`; `127.0.0.1:8000` di Opsi B/C)* | Layanan strictly read-only untuk API JSON dashboard via DB2 (`airline_dashboard_reader`); meneruskan `POST /api/runs` ke `etl-api` hanya saat `SIMULATION_MODE=true`. |
| **`frontend`** | `0.0.0.0:8080` *(konfigurabel lewat `FRONTEND_BIND`)* | Menyajikan halaman web statis yang meneruskan `/api/*` ke `READ_API_UPSTREAM` (`http://read-api:8000` secara default). |

[Kembali ke atas](#data-checker-airline)

---

## Daftar Isi

- [Arsitektur Sistem](#arsitektur-sistem)
- [Instalasi](#instalasi)
  - [Opsi A: Docker](#opsi-a-docker)
  - [Opsi B: Automatic Setup di Windows](#opsi-b-automatic-setup-di-windows)
  - [Opsi C: Manual Setup di Windows](#opsi-c-manual-setup-di-windows)
    - [Prasyarat](#prasyarat)
    - [Setup](#setup)
    - [Opsi GUI: DBeaver](#opsi-gui-dbeaver)
    - [Memulai Ulang](#memulai-ulang)
- [Task Scheduler (Simulasi ETL Otomatis)](#task-scheduler-simulasi-etl-otomatis)
- [Untuk Developer](#untuk-developer)
- [Panduan Tambahan](#panduan-tambahan)

[Kembali ke atas](#data-checker-airline)

---

## Instalasi

Pilih satu dari tiga opsi di bawah (**Opsi A**, **Opsi B**, atau **Opsi C**). Jalankan seluruh perintah memakai **Windows PowerShell**.

> **Catatan:** Seluruh contoh memakai `2026-08` karena hanya periode itu yang tersedia pada data sampel bawaan.
> **Penting:** Jangan jalankan **Opsi A (Docker)** bersamaan dengan **Opsi B/C (Windows)** — keduanya memakai port yang sama (`3307`, `3308`, `8000`, `8080`). Hentikan salah satunya lebih dulu (`docker compose stop` atau `Ctrl+C`).

### Opsi A: Docker

Prasyarat: [Git](https://git-scm.com/install/windows) dan [Docker Desktop](https://docs.docker.com/desktop/setup/install/windows-install/) (Linux containers, Compose 2.23.1+).

> **Catatan:** Mode Docker **tidak membaca `backend/.env`** (berkas itu khusus untuk Opsi B/C di host Windows). Seluruh konfigurasi Docker berada pada satu berkas `.env` yang disalin dari `.env.example` untuk satu `compose.yaml` terpadu (baik lokal maupun produksi).

1. Clone repo proyek.

   ```powershell
   git clone https://github.com/Maganghub-Pusdatin-Kemenhub/data-checker-airline.git
   ```

   Hasil: Git membuat folder `data-checker-airline` tanpa error.

2. Masuk ke folder proyek.

   ```powershell
   Set-Location data-checker-airline
   ```

   Hasil: Prompt terminal berakhir di `data-checker-airline>`.

3. Salin templat environment Docker (`.env` diabaikan Git), isi password DB (`DB1_ROOT_PASSWORD`, `DB2_ROOT_PASSWORD`, `SOURCE_DB_PASSWORD`, `DASHBOARD_DB_PASSWORD`, `DASHBOARD_DB_WRITER_PASSWORD`), kredensial HUBNET, serta setel mode (`SIMULATION_MODE` + `COMPOSE_PROFILES`).

   ```powershell
   Copy-Item .env.example .env
   ```

   Hasil: Berkas `.env` siap di akar proyek.

Mode operasional dikendalikan lewat `SIMULATION_MODE` dan `COMPOSE_PROFILES` di `.env`:

| Mode | `.env` (`SIMULATION_MODE` + `COMPOSE_PROFILES`) | Perintah | Container |
| --- | --- | --- | --- |
| **Produksi — Cron ETL (default)** | `SIMULATION_MODE=false`, `COMPOSE_PROFILES=` | `docker compose up -d --wait` | **4** (`db1`, `db2`, `read-api`, `frontend`) |
| **Button ON (pemicu manual)** | `SIMULATION_MODE=true`, `COMPOSE_PROFILES=etl-queue` | `docker compose up -d --wait` | **6** (+ `etl-api`, `etl-worker-queue`) |
| **Lokal tanpa button (Cron/CLI)** | `SIMULATION_MODE=false`, `COMPOSE_PROFILES=fake-hubnet` | `docker compose up -d --wait` | **5** (+ `fake-hubnet`) |
| **Lokal dengan button** | `SIMULATION_MODE=true`, `COMPOSE_PROFILES=etl-queue,fake-hubnet` | `docker compose up -d --wait` | **7** (+ `etl-api`, `etl-worker-queue`, `fake-hubnet`) |

> **Cara ganti mode di `.env`:** Untuk menyalakan profil tambahan (`etl-queue` atau `fake-hubnet`), ubah `.env` lalu jalankan `docker compose up -d --wait`. Untuk mematikan profil tanpa menghapus volume database (`db1-data`, `db2-data`), jalankan `docker compose --profile '*' down` lalu `docker compose up -d --wait`.

Setelah langkah 3, pilih **salah satu** (**Opsi A.1** atau **Opsi A.2**) — jangan jalankan keduanya:

<details open>
<summary><strong>Opsi A.1: Mode Lokal — PoC atau Demo (<code>compose.yaml</code> + <code>.env</code>)</strong></summary>

1. Pastikan di `.env`: `HUBNET_BASE_URL=http://fake-hubnet:8100`, `HUBNET_USER=demo-hubnet`, `HUBNET_PASS=demo-hubnet`, serta `SIMULATION_MODE=false` + `COMPOSE_PROFILES=fake-hubnet` *(atau `SIMULATION_MODE=true` + `COMPOSE_PROFILES=etl-queue,fake-hubnet` beserta `DASHBOARD_DB_CONTROL_PASSWORD` dan `ETL_CONTROL_TOKEN` jika ingin menyalakan tombol **Run Check**)*.

2. Build image aplikasi.

   ```powershell
   docker compose build
   ```

   Hasil: Image layanan runtime selesai dibangun tanpa error.

Setelah langkah 2, pilih **salah satu** jalur (**Opsi A.1a** atau **Opsi A.1b**):

<details>
<summary><strong>Opsi A.1a: Proof of Concept (tanpa berkas data tambahan)</strong></summary>

Cocok untuk sekadar mencoba alur sistem memakai 6 rekaman sintetis bawaan (`sample_records.json`).

1. Nyalakan container sesuai `.env`.

   ```powershell
   docker compose up -d --wait
   ```

   Hasil: Seluruh container termasuk `db1` dan `db2` mencapai status `healthy`.

   > **Catatan:** Jika ingin langsung build dan menyalakan container dalam satu perintah, gabungkan dengan `docker compose up -d --build --wait`.

2. Jalankan ETL satu kali untuk bulan sampel `2026-08`.

   ```powershell
   docker compose run --rm etl-worker python backend/src/worker.py --month 2026-08 --hubnet
   ```

   Hasil: Output berakhir dengan status `published` (`status=published`) lalu buka [http://localhost:8080/](http://localhost:8080/).

</details>

<details>
<summary><strong>Opsi A.1b: Demo Data Penuh (memiliki berkas di <code>backend/data/</code>)</strong></summary>

Cocok jika Anda sudah menaruh berkas JSON ekspor di `backend/data/`. Penamaan standar berkas lokal memakai format `hubnet_YYYY-MM.json` (misalnya `hubnet_2026-06.json`, `hubnet_2026-07.json`, `hubnet_2026-08.json`). Jika berkas lama (`dummy_passanger_airlines_export_202508.json` atau `simulation_YYYY-MM.json`) ada di `backend/data/`, sistem otomatis menyalinnya menjadi `hubnet_YYYY-MM.json`.

1. Salin templat override lokal (berkas hasil salinan diabaikan Git), lalu sesuaikan pasangan `--month-file YYYY-MM=/demo/data/hubnet_YYYY-MM.json` di `compose.override.yaml` bila perlu.

   ```powershell
   Copy-Item compose.override.example.yaml compose.override.yaml
   ```

2. Nyalakan container (Docker Compose membaca `compose.override.yaml` secara otomatis).

   ```powershell
   docker compose up -d --wait
   ```

   Hasil: Seluruh container mencapai status `healthy` dengan `fake-hubnet` membaca folder `backend/data/`.

3. Jalankan ETL untuk setiap bulan yang didaftarkan pada `compose.override.yaml`.

   ```powershell
   docker compose run --rm etl-worker python backend/src/worker.py --month 2026-06 --hubnet
   docker compose run --rm etl-worker python backend/src/worker.py --month 2026-07 --hubnet
   docker compose run --rm etl-worker python backend/src/worker.py --month 2026-08 --hubnet
   ```

   Hasil: Seluruh bulan berstatus `published` lalu buka [http://localhost:8080/](http://localhost:8080/).

   > **Ingin otomatis tanpa mengetik ulang per bulan?** Gunakan Windows Task Scheduler lewat `.\simulation.ps1 -Target Docker` — lihat bagian [Task Scheduler (Simulasi ETL Otomatis)](#task-scheduler-simulasi-etl-otomatis).

   > **Catatan:** Jika sebelumnya Anda sudah menjalankan **Opsi A.1a (PoC)** dan ingin beralih ke **Opsi A.1b (Demo)** dengan database bersih, jalankan `docker compose --profile '*' down -v` sebelum menyalakan ulang container.

</details>

**Menghentikan & Memulai Ulang (Opsi A.1a maupun Opsi A.1b):**

- Hentikan container saat selesai (data di volume tetap tersimpan): `docker compose stop`
- Mulai ulang setelah pernah setup: jalankan `docker compose up -d --wait` lalu buka [http://localhost:8080/](http://localhost:8080/).

**Melihat Isi Database (`db1` & `db2`):**

- **Via PowerShell** *(langsung masuk ke MySQL container; masukkan `DB1_ROOT_PASSWORD` / `DB2_ROOT_PASSWORD` dari `.env`)*:

  ```powershell
  # DB1 (JSON mentah)
  docker compose exec db1 mysql -uroot -p airline_source

  # DB2 (hasil evaluasi dashboard)
  docker compose exec db2 mysql -uroot -p airline_dashboard
  ```

- **Via DBeaver:** hubungkan langsung memakai tabel berikut *(setel `allowPublicKeyRetrieval=true` dan `useSSL=false` di **Driver Properties**)*:

  | Koneksi | Host | Port | Database | User | Password |
  | --- | --- | --- | --- | --- | --- |
  | **DB1** | `127.0.0.1` | `3307` | `airline_source` | `root` | Sesuai `DB1_ROOT_PASSWORD` di `.env` |
  | **DB2** | `127.0.0.1` | `3308` | `airline_dashboard` | `root` | Sesuai `DB2_ROOT_PASSWORD` di `.env` |

</details>

<details>
<summary><strong>Opsi A.2: Mode Produksi — HUBNET Asli (<code>compose.yaml</code> + <code>.env</code>)</strong></summary>

Mode ini memakai berkas `compose.yaml` dan `.env` yang sama, tanpa `fake-hubnet`, dengan `SIMULATION_MODE=false` dan `COMPOSE_PROFILES=` secara default, sementara ETL berjalan via Cron/Scheduler (`docker compose run --rm etl-worker ...`). Seluruh aset UI (`Tailwind`, `Poppins`, `Chart.js`, `XLSX`) sudah dibundel lokal di `frontend/assets/vendor/` sehingga berjalan offline/intranet.

**Dua tata letak database produksi yang didukung dengan `compose.yaml` yang sama:**

- **1 VM plug-and-play (memakai container `db1` & `db2` + volume `db1-data`/`db2-data`):** isi password DB + kredensial HUBNET di `.env`, biarkan `SOURCE_DB_HOST=db1`, `DASHBOARD_DB_HOST=db2`, `SIMULATION_MODE=false`, `COMPOSE_PROFILES=`, lalu langsung jalankan langkah 2. Skrip [`docker/init-mysql.sh`](docker/init-mysql.sh) otomatis membuat seluruh akun least-privilege setelah skema `010-*.sql` selesai.
- **Multi-VM atau server MySQL 8.4 eksternal yang sudah ada:** lewati container `db1`/`db2` di VM aplikasi, siapkan database & akun lewat langkah 1 di bawah, arahkan `SOURCE_DB_HOST`, `DASHBOARD_DB_HOST`, dan `READ_API_UPSTREAM` di `.env` ke IP/port VM tujuan, lalu nyalakan hanya layanan yang berjalan pada VM tersebut pada langkah 2.

1. *(Khusus server MySQL 8.4 eksternal yang sudah ada — lewati langkah ini jika memakai container `db1`/`db2`)* Siapkan database & akun (dapat memakai 1 server MySQL bersama dengan 2 database terpisah, atau 2 server DB1 & DB2 terpisah). Ganti `'IP_VM_APP'` dan `'GANTI_PASSWORD_KUAT'` lalu jalankan lewat **DBeaver** (`Alt+X`) atau **Terminal** (`mysql>`):

   <details>
   <summary>Setup database &amp; akun MySQL 8.4 produksi (DBeaver / Terminal)</summary>

   **A. Buat database `airline_source` &amp; `airline_dashboard` (DBeaver SQL Editor atau `mysql>`):**

   ```sql
   CREATE DATABASE IF NOT EXISTS airline_source
       CHARACTER SET utf8mb4
       COLLATE utf8mb4_bin;

   CREATE DATABASE IF NOT EXISTS airline_dashboard
       CHARACTER SET utf8mb4
       COLLATE utf8mb4_bin;
   ```

   **B. Terapkan tabel skema DB1 &amp; DB2** (wajib sebelum `GRANT` pada `airline_dashboard.runs`):

   - **Via DBeaver:** buka [`db1_source.sql`](backend/src/store/sql/split/db1_source.sql) pada database `airline_source` lalu jalankan (`Alt+X`), dan buka [`db2_dashboard.sql`](backend/src/store/sql/split/db2_dashboard.sql) pada database `airline_dashboard` lalu jalankan (`Alt+X`).
   - **Via Terminal:**

     ```bash
     mysql -h <HOST_DB1> -u root -p airline_source < backend/src/store/sql/split/db1_source.sql
     mysql -h <HOST_DB2> -u root -p airline_dashboard < backend/src/store/sql/split/db2_dashboard.sql
     ```

   **C. Buat akun peran MySQL 8.4 (DBeaver SQL Editor atau `mysql>`):**

   ```sql
   -- 1. Writer DB1 (dipakai Cron ETL etl-worker untuk source data & rebuild DB2)
   CREATE USER IF NOT EXISTS 'airline_ingest'@'IP_VM_APP' IDENTIFIED BY 'GANTI_PASSWORD_KUAT';
   GRANT SELECT, INSERT, UPDATE, DELETE ON airline_source.* TO 'airline_ingest'@'IP_VM_APP';

   -- 2. Writer DB2 (dipakai Cron ETL etl-worker untuk menulis hasil evaluasi)
   CREATE USER IF NOT EXISTS 'airline_builder'@'IP_VM_APP' IDENTIFIED BY 'GANTI_PASSWORD_KUAT';
   GRANT SELECT, INSERT, UPDATE, DELETE ON airline_dashboard.* TO 'airline_builder'@'IP_VM_APP';

   -- 3. Reader DB2 (dipakai dashboard read-api, SELECT saja)
   CREATE USER IF NOT EXISTS 'airline_dashboard_reader'@'IP_VM_APP' IDENTIFIED BY 'GANTI_PASSWORD_KUAT';
   GRANT SELECT ON airline_dashboard.* TO 'airline_dashboard_reader'@'IP_VM_APP';

   -- 4. Opsional: hanya diperlukan jika menyalakan `--profile etl-queue` (`etl-api :8001`).
   -- CREATE USER IF NOT EXISTS 'airline_etl_control'@'IP_VM_APP' IDENTIFIED BY 'GANTI_PASSWORD_KUAT';
   -- GRANT SELECT, INSERT ON airline_dashboard.runs TO 'airline_etl_control'@'IP_VM_APP';

   FLUSH PRIVILEGES;
   ```

   </details>

2. Build image dan jalankan layanan sesuai tata letak VM (memakai `.env` dari langkah 3 di atas):

   ```powershell
   # 1 VM plug-and-play (menjalankan db1, db2, read-api, frontend)
   docker compose up -d --build --wait

   # Multi-VM / DB eksternal (pilih sesuai peran VM):
   # - App + FE (terhubung ke MySQL eksternal): docker compose up -d --build --wait read-api frontend
   # - FE saja (tanpa kredensial DB/HUBNET):     docker compose up -d --build --wait frontend
   # - DB saja (atur DB1_BIND & DB2_BIND di .env): docker compose up -d --wait db1 db2
   ```

   Hasil: Layanan berjalan tanpa `fake-hubnet` maupun daemon polling (kecuali profil `etl-queue` diaktifkan di `.env`).

3. Container `frontend` sudah menyajikan UI dan meneruskan `/api/` ke `READ_API_UPSTREAM` (letakkan reverse proxy TLS organisasi di depan `FRONTEND_BIND` jika memakai HTTPS), lalu jadwalkan ETL lewat Cron/Scheduler:

   ```powershell
   docker compose run --rm etl-worker python backend/src/worker.py --month YYYY-MM --hubnet
   ```

   *(Opsional: jika menyalakan `COMPOSE_PROFILES=etl-queue` + `SIMULATION_MODE=true` di `.env`, tombol Run Check aktif di UI atau antrekan lewat `POST :8001/runs?month=YYYY-MM&run_id=<uuid>` ber-Bearer token.)*

> **Catatan Performa (`read-api`):** Secara default, `read-api` otomatis mengaktifkan kompresi GZip (`>= 500` byte), *connection pool* MySQL (`DASHBOARD_DB_POOL_SIZE=8`), dan 2 worker proses (`READ_API_WORKERS=2`) tanpa perlu pengaturan tambahan. Jika mengubah keduanya di `.env`, pastikan `READ_API_WORKERS × DASHBOARD_DB_POOL_SIZE` tetap jauh di bawah `max_connections` MySQL (default `151`).

</details>

### Opsi B: Automatic Setup di Windows

Prasyarat: [Python >= 3.12](https://www.python.org/downloads/windows/) *(diuji pada 3.12; versi di atas 3.12 tetap bisa dipakai, namun bug di luar 3.12 ditanggung pengguna)*, [MySQL 8.4](https://dev.mysql.com/downloads/mysql/8.4.html), dan [Git](https://git-scm.com/install/windows).

1. Clone repo proyek.

   ```powershell
   git clone https://github.com/Maganghub-Pusdatin-Kemenhub/data-checker-airline.git
   ```

   Hasil: Git membuat folder `data-checker-airline` tanpa error.

2. Masuk ke folder proyek.

   ```powershell
   Set-Location data-checker-airline
   ```

   Hasil: Prompt terminal berakhir di `data-checker-airline>`.

3. Jalankan skrip setup dan launcher Windows.

   ```powershell
   powershell -ExecutionPolicy Bypass -File .\start-windows.ps1
   ```

   Hasil: Skrip menyiapkan `.venv`, path MySQL 8.4, DB1 (`3307`), DB2 (`3308`), schema, `backend\.env`, ke-5 service, serta langsung memproses data sampel `2026-08`.

4. Buka [halaman pilihan dashboard](http://localhost:8080/) di browser, lalu tekan `Ctrl+C` di terminal saat selesai.

   Hasil: Mode **Admin** menampilkan **6 penerbangan**, maskapai **ZX** menampilkan **4 penerbangan**, dan `Ctrl+C` menghentikan ke-5 service beserta DB1 dan DB2.

Untuk memulai ulang setelah pernah setup: jalankan `powershell -ExecutionPolicy Bypass -File .\start-windows.ps1` lalu buka [http://localhost:8080/](http://localhost:8080/).

> **PoC vs. Data Penuh:** Tanpa parameter, `start-windows.ps1` memuat 6 rekaman PoC (`sample_records.json`). Untuk memakai data lokal di `backend/data/` (`hubnet_2026-06.json` s.d. `hubnet_2026-08.json`), jalankan:
>
> ```powershell
> powershell -ExecutionPolicy Bypass -Command "& .\start-windows.ps1 -MonthFile @('2026-06=backend/data/hubnet_2026-06.json','2026-07=backend/data/hubnet_2026-07.json','2026-08=backend/data/hubnet_2026-08.json')"
> ```

### Opsi C: Manual Setup di Windows

#### Prasyarat

- [Python >= 3.12](https://www.python.org/downloads/windows/) *(diuji pada 3.12; versi di atas 3.12 tetap bisa dipakai, namun bug di luar 3.12 ditanggung pengguna)*
- [MySQL 8.4](https://dev.mysql.com/downloads/mysql/8.4.html)
- [Git](https://git-scm.com/install/windows) (CLI atau GitHub Desktop)
- [DBeaver](https://dbeaver.io/download/) *(opsional, GUI untuk DB1/DB2)*

#### Setup

> **Catatan cepat:** Folder MySQL 8.4 harus memuat `bin\mysqld.exe`, `bin\mysql.exe`, dan `bin\mysqladmin.exe`. Jika sebelumnya pernah menjalankan **Opsi B**, hapus dulu `backend\results\mysql-demo` sebelum menjalankan langkah 9–10 (`--initialize-insecure`).

Buka satu tab **Windows PowerShell** pada folder tempat Anda menyimpan repo.

1. Clone repo proyek (atau pakai GitHub Desktop).

   ```powershell
   git clone https://github.com/Maganghub-Pusdatin-Kemenhub/data-checker-airline.git
   ```

   Hasil: Git membuat folder `data-checker-airline` tanpa error.

2. Masuk ke folder proyek.

   ```powershell
   Set-Location data-checker-airline
   ```

   Hasil: Prompt terminal berakhir di `data-checker-airline>`.

3. Periksa versi Python.

   ```powershell
   python --version
   ```

   Hasil: Terminal mencetak `Python 3.12.x` atau versi lebih baru (`>= 3.12`).

4. Buat virtual environment di folder `.venv`.

   ```powershell
   python -m venv .venv
   ```

   Hasil: Folder `.venv` muncul di akar proyek tanpa error.

5. Install paket runtime ke dalam `.venv`.

   ```powershell
   & .\.venv\Scripts\python.exe -m pip --isolated install --no-cache-dir --only-binary=:all: -r backend\requirements-runtime.txt
   ```

   Hasil: Pip memasang seluruh paket tanpa error *(jika memakai Python `> 3.12` dan versi pin wheel menolak, jalankan `& .\.venv\Scripts\python.exe -m pip install --only-binary=:all: fastapi uvicorn mysql-connector-python numpy pandas pycountry pydantic httpx`)*.

6. Verifikasi dependensi Python di `.venv`.

   ```powershell
   & .\.venv\Scripts\python.exe -m pip check
   ```

   Hasil: Terminal mencetak `No broken requirements found.`.

> **Peringatan:** Tempel path folder induk MySQL yang memuat sub-folder `bin`, misalnya `C:\mysql-8.4.13-winx64`.

7. Simpan path folder MySQL 8.4 ke variabel `$MySqlDir`.

   ```powershell
   $MySqlDir = (Read-Host 'Tempel path folder MySQL yang berisi bin').Trim('"')
   ```

   Hasil: Variabel `$MySqlDir` menyimpan path MySQL untuk sesi PowerShell ini.

8. Buat folder data kosong untuk DB1, DB2, dan file sementara.

   ```powershell
   New-Item -ItemType Directory -Force backend\results\mysql-demo\tmp, backend\results\mysql-demo\DB1\data, backend\results\mysql-demo\DB2\data | Out-Null
   ```

   Hasil: Ketiga folder muncul di bawah `backend\results\mysql-demo`.

> **Peringatan:** Jalankan inisialisasi ini satu kali saja saat folder data DB1 masih kosong.

9. Inisialisasi data awal server MySQL DB1.

   ```powershell
   & "$MySqlDir\bin\mysqld.exe" "--defaults-file=$PWD\demo-windows\DB1\my.ini" "--datadir=$PWD\backend\results\mysql-demo\DB1\data" "--log-error=$PWD\backend\results\mysql-demo\DB1\mysql.log" --initialize-insecure
   ```

   Hasil: Perintah selesai dan kembali ke prompt tanpa error.

> **Peringatan:** Jalankan inisialisasi ini satu kali saja saat folder data DB2 masih kosong.

10. Inisialisasi data awal server MySQL DB2.

    ```powershell
    & "$MySqlDir\bin\mysqld.exe" "--defaults-file=$PWD\demo-windows\DB2\my.ini" "--datadir=$PWD\backend\results\mysql-demo\DB2\data" "--log-error=$PWD\backend\results\mysql-demo\DB2\mysql.log" --initialize-insecure
    ```

    Hasil: Perintah selesai dan kembali ke prompt tanpa error.

11. Jalankan server MySQL DB1 pada port `3307`.

    ```powershell
    Start-Process "$MySqlDir\bin\mysqld.exe" ('--defaults-file="{0}\demo-windows\DB1\my.ini" --datadir="{0}\backend\results\mysql-demo\DB1\data" --log-error="{0}\backend\results\mysql-demo\DB1\mysql.log"' -f $PWD)
    ```

    Hasil: Satu window `mysqld.exe` terbuka dan tetap berjalan untuk DB1.

12. Jalankan server MySQL DB2 pada port `3308`.

    ```powershell
    Start-Process "$MySqlDir\bin\mysqld.exe" ('--defaults-file="{0}\demo-windows\DB2\my.ini" --datadir="{0}\backend\results\mysql-demo\DB2\data" --log-error="{0}\backend\results\mysql-demo\DB2\mysql.log"' -f $PWD)
    ```

    Hasil: Window `mysqld.exe` kedua terbuka dan tetap berjalan untuk DB2.

13. Buka prompt `mysql>` pada DB1 port `3307` lalu jalankan SQL berikut *(atau pakai [Opsi GUI: DBeaver](#opsi-gui-dbeaver))*.

    ```powershell
    & "$MySqlDir\bin\mysql.exe" --defaults-file=demo-windows\DB1\my.ini --no-login-paths --skip-password
    ```

    ```sql
    SELECT @@port, @@datadir;
    CREATE DATABASE airline_source CHARACTER SET utf8mb4 COLLATE utf8mb4_bin;
    USE airline_source;
    SOURCE backend/src/store/sql/split/db1_source.sql;
    CREATE USER 'airline_ingest'@'127.0.0.1' IDENTIFIED BY 'demo_ingest';
    CREATE USER 'airline_source_reader'@'127.0.0.1' IDENTIFIED BY 'demo_source_reader';
    GRANT SELECT, INSERT, UPDATE, DELETE ON airline_source.* TO 'airline_ingest'@'127.0.0.1';
    GRANT SELECT ON airline_source.* TO 'airline_source_reader'@'127.0.0.1';
    SHOW TABLES;
    exit
    ```

    Hasil: Output menampilkan port `3307`, tabel `source_records` dan `source_runs`, lalu kembali ke PowerShell.

14. Buka prompt `mysql>` pada DB2 port `3308` lalu jalankan SQL berikut *(atau pakai [Opsi GUI: DBeaver](#opsi-gui-dbeaver))*.

    ```powershell
    & "$MySqlDir\bin\mysql.exe" --defaults-file=demo-windows\DB2\my.ini --no-login-paths --skip-password
    ```

    ```sql
    SELECT @@port, @@datadir;
    CREATE DATABASE airline_dashboard CHARACTER SET utf8mb4 COLLATE utf8mb4_bin;
    USE airline_dashboard;
    SOURCE backend/src/store/sql/split/db2_dashboard.sql;
    CREATE USER 'airline_dashboard_reader'@'127.0.0.1' IDENTIFIED BY 'demo_dashboard_reader';
    CREATE USER 'airline_etl_control'@'127.0.0.1' IDENTIFIED BY 'demo_etl_control';
    CREATE USER 'airline_builder'@'127.0.0.1' IDENTIFIED BY 'demo_builder';
    GRANT SELECT ON airline_dashboard.* TO 'airline_dashboard_reader'@'127.0.0.1';
    GRANT SELECT, INSERT ON airline_dashboard.runs TO 'airline_etl_control'@'127.0.0.1';
    GRANT SELECT, INSERT, UPDATE, DELETE ON airline_dashboard.* TO 'airline_builder'@'127.0.0.1';
    SHOW TABLES;
    exit
    ```

    Hasil: Output menampilkan port `3308`, tabel `flights`, `runs`, dan `summaries`, lalu kembali ke PowerShell.

#### Opsi GUI: DBeaver

Gunakan [DBeaver](https://dbeaver.io/download/) sebagai pengganti langkah 13 dan 14 di atas atau untuk memeriksa data DB1 dan DB2.

| Koneksi DBeaver | Host & Port | User Awal | File Schema |
| --- | --- | --- | --- |
| **DB1 (`airline_source`)** | `127.0.0.1:3307` | `root` (password kosong) | [`db1_source.sql`](backend/src/store/sql/split/db1_source.sql) |
| **DB2 (`airline_dashboard`)** | `127.0.0.1:3308` | `root` (password kosong) | [`db2_dashboard.sql`](backend/src/store/sql/split/db2_dashboard.sql) |

1. Buat dua koneksi MySQL di DBeaver sesuai tabel di atas lalu tekan **Test Connection**.
2. Buka **SQL Editor** pada koneksi DB1, jalankan `CREATE DATABASE`, isi `db1_source.sql`, serta `CREATE USER`/`GRANT` dari langkah 13 (`Alt+X`).
3. Buka **SQL Editor** pada koneksi DB2, jalankan `CREATE DATABASE`, isi `db2_dashboard.sql`, serta `CREATE USER`/`GRANT` dari langkah 14 (`Alt+X`).
4. Cek hasil ingest pada DB1 memakai `SELECT run_id, period_month, status, record_count FROM source_runs ORDER BY started_at DESC;`.
5. Cek hasil publikasi pada DB2 memakai `SELECT run_id, period_month, status, published_at, record_count FROM runs WHERE status='published';`.

15. Buat token rahasia layanan ETL lalu salin output-nya.

    ```powershell
    & .\.venv\Scripts\python.exe -c "import secrets; print(secrets.token_hex(32))"
    ```

    Hasil: Terminal mencetak string heksadesimal 64 karakter untuk ditempel ke `ETL_CONTROL_TOKEN`.

> **Peringatan:** Blok ini satu-satunya bagian yang boleh Anda ubah jika mengganti password atau port; ganti seluruh isi `backend\.env` dengan blok di bawah lalu tempel token langkah 15 pada `ETL_CONTROL_TOKEN`.

16. Buka `backend\.env` di Notepad lalu simpan konfigurasi berikut.

    ```powershell
    notepad backend\.env
    ```

    ```dotenv
    SOURCE_DB_HOST=127.0.0.1
    SOURCE_DB_PORT=3307
    SOURCE_DB_DATABASE=airline_source
    SOURCE_DB_USER=airline_ingest
    SOURCE_DB_PASSWORD=demo_ingest
    SOURCE_DB_READER_USER=airline_source_reader
    SOURCE_DB_READER_PASSWORD=demo_source_reader

    DASHBOARD_DB_HOST=127.0.0.1
    DASHBOARD_DB_PORT=3308
    DASHBOARD_DB_DATABASE=airline_dashboard
    DASHBOARD_DB_USER=airline_dashboard_reader
    DASHBOARD_DB_PASSWORD=demo_dashboard_reader
    DASHBOARD_DB_CONTROL_USER=airline_etl_control
    DASHBOARD_DB_CONTROL_PASSWORD=demo_etl_control
    DASHBOARD_DB_WRITER_USER=airline_builder
    DASHBOARD_DB_WRITER_PASSWORD=demo_builder

    HUBNET_BASE_URL=http://127.0.0.1:8100
    HUBNET_USER=simulasi
    HUBNET_PASS=simulasi
    FRONTEND_ORIGINS=http://localhost:8080,http://127.0.0.1:8080
    SIMULATION_MODE=true
    ETL_BASE_URL=http://127.0.0.1:8001
    ETL_CONTROL_TOKEN=TEMPEL_TOKEN_DARI_LANGKAH_15
    ```

    Hasil: File `backend\.env` tersimpan dengan konfigurasi DB1 (`3307`), DB2 (`3308`), dan `ETL_CONTROL_TOKEN`.

17. Nyalakan seluruh service demo pada window PowerShell baru.

    ```powershell
    Start-Process powershell.exe '-NoExit -NoProfile -ExecutionPolicy Bypass -File start-local.ps1 -Python .\.venv\Scripts\python.exe -MonthFile 2026-08=backend/tests/fixtures/sample_records.json'
    ```

    Hasil: Window launcher mencetak `Local services are ready. Dashboard: http://127.0.0.1:8080/`.

18. Jalankan ETL single-pass untuk bulan `2026-08` dari terminal pertama.

    ```powershell
    & .\.venv\Scripts\python.exe backend\src\worker.py --month 2026-08 --hubnet
    ```

    Hasil: Terminal mencetak JSON dengan `"status": "published"`.

19. Buka [halaman pilihan dashboard](http://localhost:8080/) di browser.

    Hasil: Mode **Admin** menampilkan **6 penerbangan** dan maskapai **ZX** menampilkan **4 penerbangan**.

20. Tekan `Ctrl+C` pada window launcher lalu hentikan DB1.

    ```powershell
    & "$MySqlDir\bin\mysqladmin.exe" --defaults-file=demo-windows\DB1\my.ini --no-login-paths --skip-password shutdown
    ```

    Hasil: Window server MySQL DB1 menutup dengan aman.

21. Hentikan DB2.

    ```powershell
    & "$MySqlDir\bin\mysqladmin.exe" --defaults-file=demo-windows\DB2\my.ini --no-login-paths --skip-password shutdown
    ```

    Hasil: Window server MySQL DB2 menutup dengan aman.

#### Memulai Ulang

Jika setup sudah selesai, buka PowerShell di folder proyek lalu jalankan langkah berikut.

1. Setel path folder MySQL.

   ```powershell
   $MySqlDir = (Read-Host 'Tempel path folder MySQL yang berisi bin').Trim('"')
   ```

   Hasil: Variabel `$MySqlDir` aktif untuk sesi PowerShell ini.

2. Nyalakan DB1 pada port `3307`.

   ```powershell
   Start-Process "$MySqlDir\bin\mysqld.exe" ('--defaults-file="{0}\demo-windows\DB1\my.ini" --datadir="{0}\backend\results\mysql-demo\DB1\data" --log-error="{0}\backend\results\mysql-demo\DB1\mysql.log"' -f $PWD)
   ```

   Hasil: Window `mysqld.exe` DB1 terbuka dan berjalan.

3. Nyalakan DB2 pada port `3308`.

   ```powershell
   Start-Process "$MySqlDir\bin\mysqld.exe" ('--defaults-file="{0}\demo-windows\DB2\my.ini" --datadir="{0}\backend\results\mysql-demo\DB2\data" --log-error="{0}\backend\results\mysql-demo\DB2\mysql.log"' -f $PWD)
   ```

   Hasil: Window `mysqld.exe` DB2 terbuka dan berjalan.

4. Nyalakan layanan aplikasi.

   ```powershell
   Start-Process powershell.exe '-NoExit -NoProfile -ExecutionPolicy Bypass -File start-local.ps1 -Python .\.venv\Scripts\python.exe -MonthFile 2026-08=backend/tests/fixtures/sample_records.json'
   ```

   Hasil: Window launcher mencetak `Local services are ready. Dashboard: http://127.0.0.1:8080/`, lalu buka [http://localhost:8080/](http://localhost:8080/).

[Kembali ke atas](#data-checker-airline)

---

## Task Scheduler (Simulasi ETL Otomatis)

Gunakan [`simulation.ps1`](simulation.ps1) untuk menjalankan ETL otomatis setiap **5 menit** lewat Windows Task Scheduler — tersedia untuk **Docker** maupun **Lokal Windows**.

**Cara kerja:**
1. Windows Task Scheduler menjalankan `simulation.ps1` setiap **5 menit** (tidak akan bertumpuk karena `MultipleInstances IgnoreNew`).
2. Skrip membaca semua file `backend\data\hubnet_YYYY-MM.json` secara otomatis dan mengurutkannya naik (mis. `2026-06` → `2026-07` → `2026-08` → berulang di mode `rotate`; tersedia juga mode `latest` dan `custom`).
3. Setiap tick mengirim satu bulan ke alur single-pass: `worker.py` → `fake-hubnet` → **DB1** + `checker` → **DB2** → Dashboard (`http://localhost:8080/`).
4. Urutan rotasi hanya maju **jika run sukses (`exit 0`)**; kalau gagal, tick berikutnya mengulang bulan yang sama supaya tidak ada bulan yang terlewat.
5. Skrip `simulation.ps1` ikut ter-commit di Git, sedangkan state rotasi dan log runtime disimpan di `backend\results\simulation\` (diabaikan Git lewat `.gitignore`).

- **Mode Docker (`-Target Docker`, task `HUBNET-Docker-ETL`)** — pastikan container sudah berjalan (`docker compose up -d --wait` dengan `COMPOSE_PROFILES=fake-hubnet` di `.env`); tidak butuh Python lokal:

  ```powershell
  .\simulation.ps1 -Target Docker -Action Install
  .\simulation.ps1 -Target Docker -Action Mode -Mode rotate
  .\simulation.ps1 -Target Docker -Action Start
  ```

  Pantau log live: `Get-Content backend\results\simulation\docker-ticks.log -Wait` · Cek status: `.\simulation.ps1 -Target Docker -Action Status` · Stop: `.\simulation.ps1 -Target Docker -Action Stop` · Hapus task: `.\simulation.ps1 -Target Docker -Action Uninstall`.

- **Mode Lokal Windows (`-Target Local`, task `HUBNET-ETL-Simulation`)** — pastikan layanan Windows (`start-windows.ps1`) berjalan; `.venv\Scripts\python.exe` terdeteksi otomatis (parameter `-Python` opsional):

  ```powershell
  .\simulation.ps1 -Target Local -Action Install
  .\simulation.ps1 -Target Local -Action Mode -Mode rotate
  .\simulation.ps1 -Target Local -Action Start
  ```

  Cek status: `.\simulation.ps1 -Target Local -Action Status` · Log runtime: `backend\results\simulation\ticks.jsonl` · Stop: `.\simulation.ps1 -Target Local -Action Stop` · Hapus task: `.\simulation.ps1 -Target Local -Action Uninstall`.

> **Catatan produksi:** `simulation.ps1` hanya untuk simulasi/demo lokal. Di produksi (`compose.yaml`), penjadwal server menjalankan `docker compose run --rm etl-worker python backend/src/worker.py --month YYYY-MM --hubnet` memakai bulan kalender berjalan.

[Kembali ke atas](#data-checker-airline)

---

## Untuk Developer

| Folder / File | Fungsi |
| --- | --- |
| [`frontend/`](frontend/) | Halaman statis `index.html`, `admin.html`, `maskapai.html`, dan JS browser. |
| [`backend/src/api/`](backend/src/api/) | FastAPI `app.py` (port `8000`, read-only DB2) dan `etl.py` (port `8001`, pemicu internal Bearer-protected). |
| [`backend/src/worker.py`](backend/src/worker.py) | Worker CLI single-pass untuk Cron / Task Scheduler (fetch → DB1 → `checker` → DB2). |
| [`backend/src/ingest.py`](backend/src/ingest.py) | HTTP client HUBNET dan normalisasi JSON. |
| [`backend/src/checker/`](backend/src/checker/) | `rules.py` dan `reports.py` untuk kelengkapan, kesesuaian, kewajaran, duplikat, dan skor. |
| [`backend/src/store/`](backend/src/store/) | Schema SQL serta modul `db.py`, `source.py`, `write.py`, dan `read.py` untuk DB1 & DB2. |
| [`backend/dev/`](backend/dev/) | Simulator `fake_hubnet.py`, penjadwal simulasi, dan generator bulan. |

- Baca [Panduan Backend (`backend/README.md`)](backend/README.md) untuk peta 11 modul, alur single-pass, dan lokasi edit per fitur.
- Baca [Kamus Skema Database (`docs/database-schema.md`)](docs/database-schema.md) untuk rincian seluruh kolom dan peran 5 tabel pada DB1 & DB2.
- Baca [Panduan Infrastruktur & Onboarding (`docs/infrastructure-and-onboarding.md`)](docs/infrastructure-and-onboarding.md) untuk peta port, role MySQL, cara menjalankan, dan urutan membaca kode.

- Install dependensi dev di `.venv`:

  ```powershell
  & .\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
  ```

  Hasil: Pip memasang `pytest` dan paket dev tanpa error.

- Jalankan unit test dari akar proyek:

  ```powershell
  $env:PYTHONPATH='backend/src'; $env:SOURCE_DB_DATABASE=''; $env:DASHBOARD_DB_DATABASE=''; & .\.venv\Scripts\python.exe -m pytest -q
  ```

  Hasil: Seluruh unit test lulus dengan ringkasan `passed`.

- Tambahkan `$env:MYSQL_INTEGRATION='1'` (beserta `TEST_MYSQL_HOST`, `TEST_MYSQL_PORT`, `TEST_MYSQL_USER`, `TEST_MYSQL_PASSWORD`) sebelum `pytest` untuk menjalankan integration test MySQL penuh.
- `<meta name="api-base-url">` pada [`frontend/index.html`](frontend/index.html), [`frontend/admin.html`](frontend/admin.html), dan [`frontend/maskapai.html`](frontend/maskapai.html) default-nya kosong (`""`, same-origin `/api/*` via container Nginx); isi URL `read-api` secara eksplisit hanya jika `frontend/` disajikan tanpa reverse proxy `/api/`, lalu tambah origin baru ke `FRONTEND_ORIGINS`.
- Buka [OpenAPI docs lokal](http://127.0.0.1:8000/docs) saat `read-api` berjalan untuk meninjau seluruh endpoint.

[Kembali ke atas](#data-checker-airline)

---

## Panduan Tambahan

Buka bagian di bawah sesuai kebutuhan operasi atau pengujian lanjutan.

<details>
<summary>Menjalankan 4 service secara manual dan memakai file ekspor lain</summary>

- Untuk memakai file ekspor penuh bawaan (`backend/data/hubnet_2026-08.json`), jalankan launcher tanpa `-MonthFile`:

  ```powershell
  Start-Process powershell.exe '-NoExit -NoProfile -ExecutionPolicy Bypass -File start-local.ps1 -Python .\.venv\Scripts\python.exe'
  ```

  Hasil: Launcher memakai `2026-08=backend/data/hubnet_2026-08.json` secara otomatis (dan otomatis menyalin `dummy_passanger_airlines_export_202508.json` menjadi `hubnet_2026-08.json` jika file lama itu masih dipakai).

- Buka 4 tab PowerShell di akar proyek. Jalankan satu perintah berikut pada setiap tab:

  ```powershell
  & .\.venv\Scripts\python.exe backend\dev\fake_hubnet.py --port 8100 --month-file "2026-08=backend/data/hubnet_2026-08.json"
  ```

  ```powershell
  & .\.venv\Scripts\python.exe -m uvicorn api.etl:app --app-dir backend/src --host 127.0.0.1 --port 8001
  ```

  ```powershell
  & .\.venv\Scripts\python.exe -m uvicorn api.app:app --app-dir backend/src --host 127.0.0.1 --port 8000
  ```

  ```powershell
  & .\.venv\Scripts\python.exe -m http.server 8080 --bind 127.0.0.1 --directory frontend
  ```

  Hasil: Keempat service aktif dan melayani request pada port masing-masing; jalankan `worker.py --month YYYY-MM --hubnet` untuk mengeksekusi ETL.

</details>

<details>
<summary>Host terpisah dan koneksi HUBNET asli</summary>

1. Pastikan MySQL 8.4 aktif pada host DB1 dan DB2 dengan charset `utf8mb4` dan collation `utf8mb4_bin` (lihat blok SQL pada [Opsi A.2: Mode Produksi](#opsi-a-docker)).
2. Terapkan [`db1_source.sql`](backend/src/store/sql/split/db1_source.sql) ke `airline_source` di DB1, lalu buat akun `airline_ingest` dengan IP host aplikasi.
3. Terapkan [`db2_dashboard.sql`](backend/src/store/sql/split/db2_dashboard.sql) ke `airline_dashboard` di DB2, lalu buat akun `airline_dashboard_reader` dan `airline_builder` (serta `airline_etl_control` hanya bila mengaktifkan `--profile etl-queue`) dengan IP host aplikasi.
4. Isi `SOURCE_DB_HOST`, `DASHBOARD_DB_HOST`, `HUBNET_BASE_URL`, `HUBNET_USER`, `HUBNET_PASS`, lalu setel `SIMULATION_MODE=false` pada `backend\.env`.
5. **Jika memakai Docker di produksi** (`compose.yaml`, tanpa `fake-hubnet`): salin `.env.example` menjadi `.env`, isi kredensial layanan pada VM tersebut (`FRONTEND_BIND`/`READ_API_UPSTREAM` cukup untuk VM `frontend` tanpa DB/HUBNET), lalu jalankan:

   ```powershell
   docker compose up -d --build --wait read-api frontend
   ```

   Container `frontend` (Nginx) sudah menyajikan UI offline/intranet dan mem-proxy `/api/` ke `READ_API_UPSTREAM` (letakkan reverse proxy TLS di depan `FRONTEND_BIND` jika memakai HTTPS), dan jadwalkan ETL lewat `docker compose run --rm etl-worker python backend/src/worker.py --month YYYY-MM --hubnet`.

</details>

<details>
<summary>Generate data 3 bulan (2026-06 s.d. 2026-08), backup, dan rebuild DB2</summary>

- **Generate 2 bulan tambahan (`2026-06` dan `2026-07`) dari data `2026-08`:**
  File ekspor Agustus penuh (`backend/data/hubnet_2026-08.json`) tidak disertakan di Git; jika Anda menerimanya secara terpisah, letakkan dulu di folder `backend\data\` dengan format `hubnet_YYYY-MM.json` sebelum menjalankan langkah berikut (jika file lama `dummy_passanger_airlines_export_202508.json` diletakkan di `backend\data\`, skrip otomatis menyalinnya menjadi `hubnet_2026-08.json`). Skrip `shift_export_months.py` menyalin data Agustus tersebut dan menggeser tanggalnya mundur untuk membuat file dummy Juni (`backend/data/hubnet_2026-06.json`) dan Juli (`backend/data/hubnet_2026-07.json`) agar dropdown pilihan bulan di dashboard punya 3 bulan untuk diuji.

  1. Buat file `hubnet_2026-06.json` dan `hubnet_2026-07.json`:

     ```powershell
     & .\.venv\Scripts\python.exe backend\dev\shift_export_months.py
     ```

  2. Nyalakan launcher dengan memetakan ketiga bulan sekaligus memakai array PowerShell:

     ```powershell
     powershell -ExecutionPolicy Bypass -Command "& .\start-windows.ps1 -MonthFile @('2026-06=backend/data/hubnet_2026-06.json','2026-07=backend/data/hubnet_2026-07.json','2026-08=backend/data/hubnet_2026-08.json')"
     ```

  3. Untuk menjalankan rotasi ke-3 bulan tersebut otomatis setiap 5 menit lewat Windows Task Scheduler, ikuti bagian [Task Scheduler (Simulasi ETL Otomatis)](#task-scheduler-simulasi-etl-otomatis) di atas (`-Target Local`).

- **Rebuild DB2 dari DB1 (Disaster Recovery, tanpa memanggil HUBNET):** Jika DB2 kosong atau perlu dievaluasi ulang dari arsip mentah DB1, jalankan `--rebuild` (menjaga DB1 tidak berubah; gunakan `--force` jika ingin menimpa run yang sudah `published` di DB2):

  ```powershell
  # Lokal (.venv)
  & .\.venv\Scripts\python.exe backend\src\worker.py --rebuild --all-months

  # Docker (Lokal maupun Produksi)
  docker compose run --rm etl-worker python backend/src/worker.py --rebuild --all-months
  ```

</details>

<details>
<summary>Masalah umum (3 penyebab tersering)</summary>

| Gejala | Penyebab dan Solusi |
| --- | --- |
| **DB1 atau DB2 gagal jalan / koneksi error** | Cek window MySQL atau baca log error di `backend\results\mysql-demo\DB1\mysql.log` dan `DB2\mysql.log`. |
| **Error port `3307/3308/8000/8001/8080/8100` sedang aktif** | Tutup window launcher atau MySQL lama, atau cek proses pemilik port lewat `netstat -ano -p TCP`. |
| **Launcher berhenti karena `.env` atau token 401** | Pastikan `backend\.env` bebas kunci ganda, pastikan `ETL_CONTROL_TOKEN` terisi, lalu cek `backend\results\local-launcher\*.err.log`. |

</details>

[Kembali ke atas](#data-checker-airline)
