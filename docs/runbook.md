# Menjalankan dan memeriksa jalur bulanan

Fake HUBNET menyajikan berkas bulanan asli lewat HTTP. Worker mengambilnya, memeriksa data, lalu menyimpan hasil ke MySQL; API melayani hasil itu ke browser. Jalankan sumber dan API sebagai dua proses, kemudian jalankan worker sekali atau gunakan tombol pemeriksaan. Jika salah satunya gagal, baca status dan trace; tidak ada fallback JSON.

## Konfigurasi dan proses

Dari akar repo, pasang `backend/requirements.txt`. Siapkan MySQL 8.4 LTS dengan lima tabel `backend/src/db/schema.sql`. Isi `MYSQL_HOST`, `MYSQL_PORT`, `MYSQL_DATABASE`, `MYSQL_USER`, `MYSQL_PASSWORD` di `backend/.env`, jangan commit atau kirim sandi ke chat. Untuk sumber lokal: `HUBNET_BASE_URL=http://127.0.0.1:8100`, `HUBNET_USER=simulasi`, `HUBNET_PASS=simulasi`.

Terminal sumber:

```powershell
python backend/dev/fake_hubnet.py --port 8100 --month-file "2026-08=backend/data/dummy_passanger_airlines_export_202508.json"
```

Tanggal di seluruh 63.284 rekaman sumber ini adalah Agustus 2026, meskipun nama berkas berisi 202508. Pemetaan bersifat eksplisit; jangan menebak bulan dari nama atau memperbaiki isinya. Argumen --month-file dapat diulang untuk berkas bulan lain. Startup memeriksa format/duplikasi pemetaan dan keberadaan berkas; isi berkas dibaca saat diminta. Satu respons adalah array JSON asli, bukan objek pagination. Sumber tidak membuang baris bertanggal rusak.

Terminal API:

```powershell
uvicorn api.app:app --app-dir backend/src --port 8000
```

Buka `http://127.0.0.1:8000/`. Dasbor membuka bulan kalender terbaru yang berhasil terbit. Pilih Bulan data dalam popup, lalu Terapkan. Batal tidak mengganti hasil. Bulan belum terbit tampil kosong dan tetap dapat diminta lewat Jalankan Pengecekan. Hari/minggu/rentang dibatasi bulan terpilih; minggu yang menyeberang bulan dipotong sesuai tanggal yang ditampilkan. Filter maskapai/tanggal hanya memengaruhi tampilan; tombol selalu memeriksa seluruh bulan.

Alternatif satu pemeriksaan lewat CLI:

```powershell
python backend/src/worker.py --month 2026-08 --hubnet
```

Jangan menekan tombol dan CLI sekaligus untuk satu pengujian. GET_LOCK menolak proses kedua dengan kode CLI 2 / HTTP 409. CLI mencetak Started run sebelum memuat sumber dan Published run setelah publikasi. `--file PATH` tetap tersedia untuk pemeriksaan file langsung, tetapi bukan bukti jalur HTTP.

## API dan konsistensi versi

| Endpoint | Konteks dan keluaran |
|---|---|
| GET /api/months | months terbit menurun, default_month kalender terbaru; kosong berarti []/null |
| GET /api/overview?month=2026-08 | meta {month,run_id,published_at,source_stamp}, kpis, metrics/metric_counts, daily, scorecard, insights |
| GET /api/findings?month=...&run_id=... | Filter mark/airline/q/from_date/to_date, offset/limit. Ringkasan tanpa teknis atau anggota duplikat; row_no disertakan |
| GET /api/findings?...&view=technical | Detail teknis satu halaman sekaligus |
| GET /api/flights/{row_no}?month=...&run_id=... | Satu rincian penuh untuk panel terbuka |
| GET /api/daily?month=...&run_id=...&airline=GA | Hanya deret harian GA |
| POST /api/runs?month=2026-08 | Worker subprocess untuk seluruh bulan; permintaan menunggu selesai |
| GET /api/runs/status?month=2026-08 | Status usaha terakhir bulan itu, bukan angka progress buatan |

Endpoint kpis/metrics/trends/scorecard/insights tetap tersedia dengan konteks month/run_id opsional; pembacaannya dibatasi scope yang diperlukan. Tanpa konteks, kompatibilitas memakai bulan kalender terbit terbaru. Frontend baru selalu meneruskan month/run_id overview. Run superseded tetap sah untuk pembaca yang sudah terikat padanya; month dan ID harus cocok. Semua respons API memakai Cache-Control: no-store.

## Membaca waktu dan menangani gagal

Lihat `backend/results/etl-traces/` dan [katalog aksi](etl-actions.md). Cocokkan trace_id worker/sumber dan run_id MySQL. duration_ms mencakup anak, self_ms tidak; jangan jumlahkan keduanya. trace.complete mencatat waktu sampai cleanup, jumlah event dan biaya logging. Log tidak memuat password/isi rekaman dan tidak dipakai browser. Pemanggil worker.run langsung harus membuka Trace sendiri; CLI sudah melakukannya.

- HTTP terputus, JSON rusak/bukan array objek, kosong, atau bulan salah: usaha gagal, tidak menerbitkan sebagian.
- Kegagalan SQL sebelum COMMIT: semua atau tidak sama sekali, versi lama tetap publik. Jika putus ketika COMMIT, periksa status run_id pada MySQL sebelum mencoba lagi; hasil commit bisa belum diketahui.
- Run terputus dipulihkan di bawah lock oleh worker berikutnya. Semua versi disimpan; tidak ada retensi/penghapusan otomatis.
- Bulan/versi/detail tidak ada: 404. Parameter bulan salah: 422. MySQL tidak tersedia: 503 dan tampilan kosong/galat. Jangan memakai latest.json atau snapshot untuk menyembunyikan kegagalan.

Kontrak sumber ini masih kontrak pengembangan. Sebelum memakai HUBNET asli, verifikasi bentuk respons dan file bulanan, autentikasi, kelengkapan, batas transfer dan aturan kiriman ulang. Angka kinerja lokal dicatat di [testing.md](testing.md); belum menjadi SLA produksi.
