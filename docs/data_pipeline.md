# Pipeline bulanan: HTTP, pemeriksaan, MySQL, dasbor

Status: diimplementasikan lokal, 27 Oktober 2026. Fake HUBNET menyajikan satu berkas asli untuk satu bulan lewat HTTP. Worker adalah proses Python yang mengambil berkas itu, mengubahnya menjadi tabel kerja, memeriksa data, lalu menerbitkan hasil ke MySQL. Dasbor meminta ringkasan bulan dan halaman penerbangan dari API; ia tidak membaca berkas ekspor atau hasil JSON lama. Mulai dari [runbook](runbook.md), lalu gunakan [katalog aksi](etl-actions.md) untuk menelusuri waktu dan kode.

## Proses dan sambungan yang benar-benar berjalan

```text
Disk sumber (ekspor JSON bulanan yang tidak diubah)
  -> fake_hubnet.py, proses HTTP lokal port 8100
  -> HTTP POST /nle-udara/get-data-pax-airlines, Basic Auth, form month=YYYY-MM
  -> worker.py --month YYYY-MM --hubnet, proses Python terpisah
       Extract: satu body HTTP lengkap, JSON array
       Transform: file_loader.normalize -> pipeline.rows -> pipeline.reports
       Load: db.write -> koneksi MySQL -> lima tabel
  -> MySQL 8.4 LTS, satu versi publik per bulan dan semua versi lama disimpan
  -> api.app, proses FastAPI port 8000, koneksi MySQL melalui db.read
  -> HTTP /api/months -> /api/overview -> /api/findings
  -> browser; detail penuh diambil ketika panel dibuka
```

Port contoh dapat diganti. Tidak ada sambungan langsung browser ke MySQL atau fake HUBNET. API memulai worker subprocess saat tombol ditekan; statusnya dibaca dari MySQL. Ketiga proses dapat berjalan pada laptop yang sama, tetapi dua batas HTTP dan sambungan database tetap nyata.

| Lokasi aktual | Masukan dan pekerjaan | Keluaran dan kondisi gagal |
|---|---|---|
| `backend/dev/fake_hubnet.py` | Pemetaan eksplisit `--month-file YYYY-MM=PATH`; buka dan kirim berkas terpilih per chunk | Array JSON asli lewat HTTP. Bulan salah 422, tidak tersedia 404, autentikasi salah 401. Tidak menyaring tanggal baris atau mengubah isi |
| `backend/src/ingest/hubnet_client.py:fetch_month` | Satu POST, baca body lengkap, periksa status, uraikan JSON dan bentuk array objek | Seluruh rekaman; putus, JSON rusak, bentuk salah, dan kosong menggagalkan usaha. Tidak mencoba kontrak tanggal/pagination sebagai fallback |
| `backend/src/ingest/file_loader.py:normalize` | Ejaan lama dipetakan, kolom diperiksa, FLT_DATE diurai, setiap kolom numerik dikonversi ke kolom bantu | DataFrame dengan indeks sejajar. Nilai mentah numerik tidak ditimpa. Tanggal rusak menjadi NaT, tetap dibawa ke pemeriksaan |
| `backend/src/pipeline/rows.py:build` | Salin tabel, aturan `domain/spec_rules.py`, kebangsaan, label dua penanda, duplikat | CheckedRows: frame, flags, nationalities. Indeks tidak unik ditolak |
| `backend/src/pipeline/reports.py:build` | Skor global/maskapai/hari/hari-maskapai, temuan dan baris bersih, insight, stempel isi sumber | Laporan dalam memori; empat metrik sama berat, metric_counts dan pembulatan setengah ke genap tetap berlaku |
| `backend/src/db/write.py:payloads` | Selaraskan rincian dengan indeks input; susun dan serialisasikan payload flights, flag, kebangsaan dan ringkasan | Daftar parameter untuk batch SQL. Identitas sumber yang sama tidak menggabungkan dua baris |
| `backend/src/db/write.py:publish` | Periksa lock/status/bulan, INSERT per 250 baris, rekonsiliasi hitungan, ganti status versi, COMMIT | Semua atau tidak sama sekali. Versi publik sebelumnya tetap jika gagal sebelum commit. Putus saat COMMIT berarti hasil belum pasti; periksa run_id |
| `backend/src/db/read.py` | Pilih bulan dan versi lalu baca hanya scope yang diminta; filter/count/pagination di SQL | Overview tidak membaca day_airline atau flights. Detail memuat satu row_result. Database gagal tidak diganti sumber lain |
| `frontend/assets/js/app.js` | Katalog bulan, overview, satu halaman temuan; state aktif, token/abort untuk respons terlambat | Satu bulan dan run_id konsisten. Draft tanggal baru berlaku setelah Terapkan. Batal tidak mengambil data |

## Penyimpanan dan alasannya

MySQL menyimpan `runs` (usaha/status/bulan), `flights` (rekaman dan hasil per baris), `nationality_entries` (rincian kebangsaan), `flags` (pelanggaran), dan `summaries` (hasil per cakupan). Kunci `(run_id,row_no)` menjaga dua kiriman yang terlihat sama tetap menjadi dua bukti. Foreign key menjaga rincian tidak terlepas dari penerbangannya. JSON pada kolom `record_payload`, `row_result`, dan `payload` adalah bagian database, bukan fallback berkas.

Pemeriksaan dilakukan sebagai batch bulanan di worker supaya membuka atau memfilter dasbor tidak mengulang aturan atas puluhan ribu rekaman. Ringkasan disimpan karena ukuran tampilan jauh lebih kecil dari data mentah. Skema tetap lima tabel; tidak ada ORM, pool, indeks baru, cache hasil, scheduler, atau database lain pada perubahan ini. Semua data satu bulan masih ditahan worker dalam memori; konsumsi RAM worker bukan kapasitas yang sudah dibuktikan untuk bulan jauh lebih besar.

Pada ekspor asli Agustus 2026: 63.284 flights dan 2.080 summaries. Overview membaca 96 summaries (global 1, hari 31, maskapai 64), 81.616 byte teks payload MySQL. Deret satu maskapai membaca 31 baris day_airline, bukan seluruh 1.984. Ini ukuran dataset lokal, bukan batas produksi.

## Bulan, versi, dan kegagalan

Default adalah bulan kalender terbesar yang berstatus published, sehingga memeriksa ulang Agustus sesudah September tidak memindahkan default. Overview memilih run_id sekali. Semua halaman, filter, deret maskapai dan detail memakai pasangan month/run_id tersebut; versi superseded tetap dapat diselesaikan pembaca. Tidak menerima running/failed sebagai sumber tampilan.

Worker memperoleh pengunci sesi `GET_LOCK`, memulihkan usaha yang terputus, menyimpan ID run dan progress sebelum mengambil sumber. Ia menolak bulan kosong, seluruh tanggal tak terbaca, atau tanggal terbaca di luar bulan yang diminta. Tanggal rusak pada sebagian baris tidak dibuang. Kelengkapan unduhan tidak sama dengan kualitas isian: data buruk tetap perlu dinilai, transfer sebagian harus ditolak.

Tombol tetap memeriksa SELURUH bulan terpilih. API menunggu subprocess selesai; belum ada antrean yang bertahan setelah restart. Hasil publik lama boleh terlihat dengan keterangan run baru berjalan. Setelah berhasil, tampilan mengambil versi baru untuk bulan itu. Gagal berarti tidak menampilkan hasil sebagian. Worker lain memegang lock: 409. MySQL tidak tersedia: 503. Parameter bulan salah: 422; bulan/versi/rekaman belum ada: 404.

## Seluruh aksi dan waktu ETL

`backend/src/etl_trace.py` menyediakan Trace dan span: rentang waktu bernama dengan trace_id, span_id, parent_span_id, run_id setelah tersedia, month, UTC mulai/selesai, duration_ms, self_ms, status, error class aman, serta count/bytes/batch_no sesuai operasi. Durasi memakai perf_counter_ns agar tidak bergantung penyesuaian jam sistem. Kegagalan sebelum ID run tetap mempunyai trace_id. Header X-ETL-Trace-ID menghubungkan worker dan fake server sampai pengiriman body selesai, bukan hanya saat handler mengembalikan respons.

Urutan yang dicatat: argumen dan pemilihan konfigurasi, koneksi/lock/recovery/start run, HTTP dan body/JSON, normalisasi per kolom, setiap aturan flag dan pemetaan kebangsaan, label/duplikat, setiap kelompok skor/laporan, penyelarasan dan serialisasi payload, setiap batch dan kueri SQL, rekonsiliasi/status/COMMIT, lalu failure/ROLLBACK/unlock/close. Loop rekaman dalam memori dicatat sebagai aksi kelompok; setiap kejadian I/O terpisah. [Katalog aksi](etl-actions.md) mencantumkan kode dan batas tiap operasi. Import interpreter/modul sebelum usaha CLI belum diprofilkan; `.env` dimuat pada tahap import.

Log lengkap berada di `backend/results/etl-traces/<trace_id>.jsonl`. Sumber memakai `<trace_id>-source-<id>.jsonl`. File ini gitignored, diagnostik saja, tanpa password, header Authorization, isi penumpang, atau parameter SQL. Tidak ada sampling, penghapusan otomatis, atau pembacaan file ini oleh dasbor. I/O pencatatan gagal akan menggagalkan usaha, bukan diam-diam menghilangkan bukti.

Jangan menjumlahkan duration_ms induk dan anak. Total usaha adalah durasi monotonic sampai koneksi ditutup; self_ms adalah durasi di luar anak. trace.complete mencatat jumlah kejadian dan logging_ms (serialisasi/penulisan event), tidak termasuk penulisan event penutup dan close file sendiri. Ini biaya instrumentasi yang terukur, bukan eksperimen pembanding tracing mati vs hidup.

## Kontrak yang masih belum terbukti

Satu file per bulan adalah kontrak pengembangan yang disetujui. Endpoint/bentuk file, autentikasi, kelengkapan dan pengiriman ulang HUBNET asli tetap harus diperiksa sebelum menyatakan cukup mengganti URL/kredensial. Klien tanggal/pagination lama tetap ada untuk kontraknya sendiri; tidak dipakai sebagai fallback. Tidak ada klaim SLA produksi dari satu laptop.

`storage.py`, `check_service.py`, `jobs/export_snapshot.py`, `jobs/daily_ingest.py`, dan snapshot lama tetap tersimpan tetapi tidak dipanggil API/dasbor. Tidak ada fallback JSON, angka contoh, cache hasil baru, atau penghapusan run. [Catatan pengujian](testing.md) membedakan bukti nyata, fixture buatan, dan batas yang tersisa.
