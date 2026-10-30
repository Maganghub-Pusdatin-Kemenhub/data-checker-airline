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
