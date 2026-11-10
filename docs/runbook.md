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

## 11. Uji pemisahan MySQL

1. Siapkan dua proses MySQL 8.4 dengan direktori data dan port terpisah. Contoh port lokal adalah 13307 untuk pemeriksaan dan 13308 untuk dashboard. Gunakan alamat loopback untuk uji lokal.
2. Buat dua database kosong. Terapkan `backend/src/db/check_schema.sql` pada database pemeriksaan dan `backend/src/db/read_schema.sql` pada database dashboard.
3. Siapkan akun pemeriksaan dan akun penerbit dengan hak `SELECT, INSERT, UPDATE, DELETE` pada database masing-masing. Siapkan akun API dengan hak `SELECT` pada database dashboard.
4. Isi `CHECK_DB_*`, `READ_DB_*`, dan `READ_DB_WRITER_*` mengikuti `backend/.env.example`. Simpan koneksi database lama sebagai `MYSQL_*` untuk migrasi dan pembandingan.
5. Hentikan penulisan pada salinan lama. Jalankan migrasi dengan kedua tujuan kosong.

```powershell
$env:PYTHONPATH = "backend/src"
python -m db.split_migration
```

Migrasi membaca sumber dalam snapshot baca-saja dan mempertahankan UUID serta nomor baris. Setiap database tujuan punya commit sendiri. Jika migrasi gagal setelah salah satu commit, pertahankan salinan untuk diagnosis dan pilih dua tujuan kosong sebelum mengulang.

6. Jalankan `start-local.ps1` dengan pemetaan sumber bulanan yang sesuai. Launcher memeriksa ketiga akun dan identitas kedua instance.
7. Bandingkan overview, hasil filter, urutan, pagination, mode teknis, dan detail terhadap salinan lama. Jalankan satu bulan menggunakan CLI seperti pada bagian 5.
8. Pada instance uji, matikan proses MySQL pemeriksaan. Ulangi baca dashboard dan periksa hasil pada versi yang sama. Hidupkan kembali proses pemeriksaan.
9. Jika pengiriman belum selesai, jalankan kembali CLI untuk bulan dan UUID yang sama. Periksa status dan trace sebelum memulai run baru.

Trace `db.split.prepare` mencakup penyimpanan hasil pemeriksaan. `db.split.project` mengukur pembentukan data dashboard. `db.split.dashboard.commit` dan `db.split.check.finalize` menandai pengesahan hasil dan penyelesaian retensi.

Untuk memulihkan database dashboard, siapkan database dashboard kosong pada instance tujuan. Arahkan `READ_DB_*` ke tujuan tersebut. Jalankan `python -m db.split_migration --rebuild-dashboard` dengan `PYTHONPATH` seperti di atas. Periksa API sebelum membuka akses pengguna. Jika ada hasil berstatus `ready`, lanjutkan pengiriman dengan UUID yang sama setelah pemulihan selesai.

### Hasil uji lokal 10 November 2026

Lima pasangan uji memakai input Juni, Juli, dan Agustus, 10 pengguna simulasi, dan satu ETL per percobaan. MySQL 8.4.13 memakai buffer pool 128 MiB pada baseline dan 64 MiB per instance pada rancangan terpisah. Penggunaan RAM proses diukur terpisah.

| Metrik saat ETL | Baseline | Dua instance | Perubahan |
| --- | ---: | ---: | ---: |
| p95 daftar | 1.659 ms | 1.377 ms | -17,0% |
| p95 pencarian | 1.457 ms | 1.363 ms | -6,4% |
| p95 overview | 1.343 ms | 1.422 ms | +5,9% |
| p95 detail | 1.099 ms | 1.087 ms | -1,1% |
| Median ETL dari permintaan HTTP sumber sampai commit publikasi | 74,78 s | 83,76 s | +12,0% |

Pada pengukuran akhir, data dan indeks baseline memakai sekitar 681 MiB. Database pemeriksaan memakai 521 MiB dan database dashboard 333 MiB. Total baru sekitar 854 MiB. Puncak ukuran berkas tabel naik dari 721 MiB menjadi 963 MiB. Angka ini mencakup database uji, dengan log dan backup dihitung terpisah.

Backup logis gzip memakai 42,8 MiB pada baseline dan 103,6 MiB untuk kedua database baru. Ruang redo yang dicadangkan naik dari 100 MiB menjadi 200 MiB. Berkas undo memakai 208 MiB pada baseline dan 192 MiB untuk kedua database baru. Puncak RAM proses MySQL naik dari 695 MiB menjadi 1.228 MiB meski alokasi buffer pool sama. Pengujian memakai konfigurasi buffer pool setara tanpa batas RAM pada tingkat sistem operasi.

Perbandingan respons HTTP lulus pada 165 kasus. Browser tetap membuka overview, enam tab temuan, filter maskapai, pencarian, pagination, mode teknis, dan detail ketika MySQL pemeriksaan berhenti. Injeksi gangguan sebelum commit, saat konfirmasi commit hilang, dan sesudah commit dashboard berhasil dipulihkan dengan UUID yang sama. HTTP 410 pada versi lama tetap muncul saat versi diganti.

Seluruh 187.825 detail hasil untuk Juni, Juli, dan Agustus cocok setelah disusun kembali dari tabel dashboard. Hash isi penerbangan, kewarganegaraan, flag, dan ringkasan juga cocok. Pembangunan ulang database dashboard kosong dari database pemeriksaan menghasilkan overview dan daftar teknis yang sama pada salinan uji pemulihan.

Syarat percepatan daftar, pencarian, dan durasi ETL belum terpenuhi. Lanjutkan uji dengan memisahkan biaya membuka koneksi SQL dari biaya query pencarian. Profilkan pembentukan dan penulisan proyeksi dashboard agar pekerjaan yang sama tidak diulang pada jalur publikasi normal. Ulangi pembandingan sebelum mengalihkan database kerja.
