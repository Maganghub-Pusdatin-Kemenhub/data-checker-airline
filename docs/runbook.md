# Menjalankan dan memeriksa jalur bulanan

Panduan ini menjalankan simulasi lokal dari sumber HTTP sampai dashboard. Fake HUBNET menyajikan satu berkas bulan, layanan kendali ETL memulai worker, lalu worker menerbitkan hasil ke MySQL. Browser memuat berkas frontend terpisah dan meminta data dari API baca; browser tidak menghubungi database atau layanan ETL. Langkah ini membuktikan lingkungan lokal saja, bukan kesiapan produksi atau kontrak HUBNET asli.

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

Task Scheduler belum dipasang. CLI menerima bulan eksplisit sehingga dapat dipanggil oleh tugas yang nanti dikonfigurasi, tetapi jadwal, bulan, dan penanganan jadwal terlewat belum ditetapkan.

## 6. Periksa jalur sampai browser

1. Jalankan satu run dan simpan `run_id` yang dicetak CLI.
2. Di browser, buka dashboard dan pastikan `GET /api/months` mengembalikan `months`, `default_month`, dan `simulation_mode`.
3. Pastikan dashboard meminta satu `GET /api/overview` untuk bulan terpilih. Responsnya menetapkan `run_id`; semua permintaan temuan, grafik, filter, dan rincian berikutnya harus tetap membawa pasangan `month` dan `run_id` itu.
4. Minta `GET /api/runs/status?run_id=<UUID>` dan cocokkan `run_id`, bulan, serta status akhirnya dengan keluaran CLI. API membaca status tepat dari MySQL, bukan meneruskan permintaan status ke layanan ETL. `GET /api/runs/status?month=YYYY-MM` tetap mengembalikan status run terbaru untuk kompatibilitas.
5. Periksa tabel MySQL `runs`, `flights`, `flags`, `nationality_entries`, dan `summaries` untuk run tersebut. Cocokkan jumlah yang benar-benar disimpan dengan ringkasan run. Jangan mengubah atau menghapus versi lama.
6. Buka tab bulan atau filter dashboard dan pastikan hanya request baca ke API port 8000 yang terjadi. Data sumber fake HUBNET dan MySQL tidak boleh diakses browser secara langsung.

## Bukti uji lokal per 30 Oktober 2026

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

## 8. Backup dan migrasi payload

Migrasi schema menambah digest dan rujukan owner pada `runs`. Konsolidasi dapat menghapus payload duplikat, tetapi tidak menghapus baris `runs`. Buat backup penuh dan pulihkan backup ke schema clone sebelum migrasi. Terapkan perubahan ke schema kerja hanya setelah hasil clone, pembacaan API, dan restore rollback cocok.

### Buat backup SQL penuh

Backup ini mencakup schema dan semua versi run. Simpan file di `backend/results/backups/`, yang masuk gitignore. Jangan commit atau kirim file ini. Perintah PowerShell berikut membaca koneksi dari `backend/.env`; password hanya masuk ke environment proses dan tidak muncul di argumen atau output.

```powershell
$mysqlSettings = @{}
Get-Content backend/.env | ForEach-Object {
  if ($_ -match '^\s*(MYSQL_[A-Z_]+)=(.*)$') {
    $mysqlSettings[$Matches[1]] = $Matches[2].Trim()
  }
}
$mysqldumpPath = (Get-Command mysqldump -ErrorAction SilentlyContinue).Source
if (-not $mysqldumpPath) {
  $mysqldumpPath = 'C:\Program Files\MySQL\MySQL Server 8.4\bin\mysqldump.exe'
}
$backupDir = 'backend/results/backups'
New-Item -ItemType Directory -Path $backupDir -Force | Out-Null
$stamp = [DateTime]::UtcNow.ToString('yyyyMMddTHHmmssZ')
$backupPath = Join-Path $backupDir "database-$stamp.sql"
if (Test-Path -LiteralPath $backupPath) { throw 'Pilih nama backup baru.' }
$env:MYSQL_PWD = $mysqlSettings['MYSQL_PASSWORD']
try {
  $dumpArgs = @(
    "--host=$($mysqlSettings['MYSQL_HOST'])", "--port=$($mysqlSettings['MYSQL_PORT'])",
    "--user=$($mysqlSettings['MYSQL_USER'])", '--single-transaction', '--quick',
    '--skip-lock-tables', '--no-tablespaces', '--set-gtid-purged=OFF',
    '--default-character-set=utf8mb4', '--hex-blob', '--triggers', '--routines',
    '--events', '--skip-comments', '--skip-dump-date', '--order-by-primary',
    $mysqlSettings['MYSQL_DATABASE'], "--result-file=$backupPath"
  )
  & $mysqldumpPath @dumpArgs
  if ($LASTEXITCODE -ne 0) { throw "mysqldump gagal, exit code $LASTEXITCODE." }
} finally {
  Remove-Item Env:MYSQL_PWD -ErrorAction SilentlyContinue
}
Get-FileHash -LiteralPath $backupPath -Algorithm SHA256
```

`--single-transaction` membuat snapshot konsisten untuk tabel InnoDB. Hentikan API, ETL, worker, dan penjadwal sebelum maintenance. Jangan jalankan DDL selama dump berlangsung. Simpan path dan SHA-256 backup.

### Pulihkan ke schema clone

1. Pilih nama schema clone yang belum ada. Buat schema itu dengan charset dan collation yang sama seperti source.
2. Pulihkan file dengan MySQL client dan schema clone sebagai default database. Dump di atas tidak memakai `--databases`; dump tidak berpindah ke schema kerja.
3. Cocokkan jumlah baris dan isi bertipe untuk lima tabel. Bandingkan juga struktur `SHOW CREATE TABLE` setelah menormalkan nilai `AUTO_INCREMENT` dan tampilan charset kolom yang ekuivalen.
4. Jalankan API baca pada clone. Bandingkan JSON publik sebelum dan sesudah migrasi. Uji juga bahwa alias `run_id` lama tetap terbaca.

Jangan lanjut jika hitungan, isi, struktur, atau respons API berbeda. Pertahankan dump penuh dan schema clone sampai rollback lulus.

### Tambah kolom digest dan owner

Jalankan perintah berikut pada clone setelah API dan worker yang memakai clone berhenti:

```powershell
python backend/src/migrate_results.py --migrate-schema --api-offline
```

Perintah ini menambah `runs.input_digest`, `runs.processing_digest`, `runs.result_run_id`, index owner, check constraint, dan self foreign key. Perintah tidak mengisi digest untuk row lama. Operasi DDL MySQL dapat commit otomatis; `--api-offline` adalah konfirmasi operator, bukan pemeriksaan proses otomatis.

### Tinjau dan terapkan konsolidasi

Setelah schema berubah, jalankan CLI tanpa flag apply. Mode bawaan hanya menampilkan rencana dan tidak menulis:

```powershell
python backend/src/migrate_results.py
```

Rencana mengelompokkan run berhasil menurut bulan dan versi schema. Digest dan hitungan memilih calon. Program membandingkan seluruh kolom bertipe dalam `flights`, `flags`, `nationality_entries`, dan `summaries`. Nilai, tipe, urutan rincian, dan struktur JSON harus sama. Jika ada nilai beda, program tidak menghapus payload dari group itu.

Jika rencana benar, pilih nama file JSONL backup baru lalu terapkan:

```powershell
python backend/src/migrate_results.py --apply --backup "backend/results/backups/payloads-<nama-baru>.jsonl" --api-offline
```

Program menulis backup JSONL lengkap dan SHA-256 sebelum mengubah data. Program mengamankan ACL file dan menolak menimpa file yang ada. Program menghapus hanya payload redundan dari empat tabel data. Program mempertahankan setiap row `runs`, status, waktu, dan UUID.

### Pulihkan setelah konsolidasi

Untuk memulihkan payload hasil konsolidasi di clone, gunakan file JSONL yang dibuat oleh `--apply`:

```powershell
python backend/src/migrate_results.py --restore-backup "backend/results/backups/payloads-<nama-baru>.jsonl" --api-offline
```

Restore memeriksa footer SHA-256, jumlah row, dan owner sebelum menulis. Restore mengembalikan payload dan nilai `result_run_id` sebelumnya. Restore ini tidak menghapus kolom digest atau index; untuk kembali ke schema penuh sebelumnya, pulihkan backup SQL penuh ke schema clone.

Jalankan migrasi pada schema kerja hanya setelah restore clone, perbandingan API, konsolidasi, dan rollback berhasil. Hentikan API dan scheduler selama maintenance. Jangan hapus run atau backup untuk mengatasi kegagalan.

## 8. Backup dan migrasi hasil bersama

Migrasi ini menambah identitas input dan logika ke `runs`. Migrasi ini tidak menghapus row di `runs`. Konsolidasi hanya menghapus payload yang sama setelah perbandingan typed penuh. Pulihkan backup ke schema clone dan bandingkan data sebelum menyentuh schema kerja.

### Backup database penuh

Backup SQL mencakup kelima tabel dan semua versi run. Folder `backend/results/backups/` masuk gitignore. Jangan commit atau kirim dump ini. Jalankan dari akar repo di PowerShell:

```powershell
$settings = @{}
Get-Content backend/.env | ForEach-Object {
  if ($_ -match '^\s*(MYSQL_[A-Z_]+)=(.*)$') {
    $settings[$Matches[1]] = $Matches[2].Trim()
  }
}
$mysqldumpPath = (Get-Command mysqldump -ErrorAction SilentlyContinue).Source
if (-not $mysqldumpPath) {
  $mysqldumpPath = 'C:\Program Files\MySQL\MySQL Server 8.4\bin\mysqldump.exe'
}
$backupDir = 'backend/results/backups'
New-Item -ItemType Directory -Path $backupDir -Force | Out-Null
$stamp = [DateTime]::UtcNow.ToString('yyyyMMddTHHmmssZ')
$backupPath = Join-Path $backupDir "database-$stamp.sql"
if (Test-Path -LiteralPath $backupPath) { throw 'Pilih nama backup baru.' }
$env:MYSQL_PWD = $settings['MYSQL_PASSWORD']
try {
  $dumpArgs = @(
    "--host=$($settings['MYSQL_HOST'])", "--port=$($settings['MYSQL_PORT'])",
    "--user=$($settings['MYSQL_USER'])", '--single-transaction', '--quick',
    '--skip-lock-tables', '--no-tablespaces', '--set-gtid-purged=OFF',
    '--default-character-set=utf8mb4', '--hex-blob', '--triggers', '--routines',
    '--events', '--skip-comments', '--skip-dump-date', '--order-by-primary',
    $settings['MYSQL_DATABASE'], "--result-file=$backupPath"
  )
  & $mysqldumpPath @dumpArgs
  if ($LASTEXITCODE -ne 0) { throw "mysqldump gagal, exit code $LASTEXITCODE." }
} finally {
  Remove-Item Env:MYSQL_PWD -ErrorAction SilentlyContinue
}
Get-FileHash -LiteralPath $backupPath -Algorithm SHA256
```

Perintah membaca password dari `backend/.env` ke environment proses. Perintah tidak menaruh password di argumen program atau output terminal. Simpan nama dan SHA-256 backup. Jangan pakai `--databases`; dump harus dapat diarahkan ke schema clone saat restore.

### Clone dan bukti restore

1. Buat nama schema clone yang baru. Pakai charset dan collation source yang sama. Jangan pakai nama schema kerja.
2. Restore dump ke clone dengan `mysql` client dan `--database=<nama-clone>`. Karena dump tidak memilih schema, semua CREATE dan INSERT masuk ke clone.
3. Cocokkan `COUNT(*)` untuk `runs`, `flights`, `flags`, `nationality_entries`, dan `summaries`. Bandingkan juga isi bertipe setiap row, struktur tabel, dan respons API pada clone.
4. Catat SHA-256 dump dan hasil verifikasi. Pertahankan file backup dan clone sampai rollback test lulus.

Jangan lanjut jika jumlah atau isi salah. Jangan bersihkan data source untuk memaksa hasil cocok.

### Schema dan konsolidasi payload

Hentikan API baca, layanan ETL, CLI aktif, dan penjadwal sebelum operasi schema. `--api-offline` adalah konfirmasi operator; opsi ini tidak mematikan layanan. Worker memakai lock MySQL yang sama dan proses migrasi menolaknya saat lock tidak tersedia.

Jalankan schema migration pada clone terlebih dahulu:

```powershell
python backend/src/migrate_results.py --migrate-schema --api-offline
```

Perintah menambah tiga kolom nullable pada `runs`, satu index, satu check, dan satu foreign key. Perintah tidak mengisi digest legacy. DDL MySQL dapat commit otomatis, jadi backup penuh adalah rollback untuk struktur schema.

Setelah schema ada, perintah tanpa flag hanya membuat rencana. Perintah ini tidak menulis:

```powershell
python backend/src/migrate_results.py
```

Periksa bulan, versi schema, hitungan per tabel, owner pilihan, dan grup duplikat. Hitungan dan digest memilih kandidat. Sebelum konsolidasi, program membandingkan semua kolom typed dan JSON di `flights`, `flags`, `nationality_entries`, dan `summaries`. Jika satu nilai berbeda, grup tidak boleh dihapus.

Terapkan konsolidasi hanya setelah rencana dan backup clone diperiksa. Gunakan nama JSONL baru yang belum ada:

```powershell
python backend/src/migrate_results.py --apply --backup "backend/results/backups/payloads-<stempel-baru>.jsonl" --api-offline
```

Backup JSONL berisi payload redundant dan perubahan owner. Program menulis footer SHA-256 dan hitungan tabel, lalu mengamankan ACL file. Program menolak menimpa file yang ada. Program menghapus payload per grup dalam transaksi dan mempertahankan semua row `runs`. Program tidak menghapus run.

### Pulihkan payload dari backup migrasi

Jika konsolidasi harus dibatalkan, pulihkan payload dan owner dari JSONL:

```powershell
python backend/src/migrate_results.py --restore-backup "backend/results/backups/payloads-<stempel-baru>.jsonl" --api-offline
```

Restore memeriksa footer SHA-256, hitungan, dan owner sebelum menulis payload. Restore berjalan di transaksi MySQL. Restore JSONL membatalkan konsolidasi payload; restore ini tidak menghapus kolom schema. Untuk memulihkan schema penuh, gunakan backup SQL pada clone atau prosedur pemulihan database yang sudah disetujui.

Terapkan langkah yang sama ke schema kerja hanya setelah clone restore, API before/after, alias `run_id`, hitungan, dan rollback terbukti, lalu operator menyetujui jendela maintenance.
