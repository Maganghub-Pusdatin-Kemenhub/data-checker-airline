# Menjalankan dan memeriksa jalur bulanan

Panduan ini menjalankan jalur pengembangan dari sumber HTTP sampai browser. Fake HUBNET adalah server uji yang menyajikan berkas ekspor bulanan; worker memeriksa data dan menerbitkan hasil ke MySQL. API membaca hasil tersebut dan juga menyajikan frontend. Penjadwal produksi belum tersedia; langkah di bawah menjalankan worker secara manual untuk simulasi.

## 1. Siapkan lingkungan

Dari akar repo, pasang `backend/requirements.txt`. Siapkan MySQL 8.4 LTS dengan lima tabel `backend/src/db/schema.sql`. Isi `MYSQL_HOST`, `MYSQL_PORT`, `MYSQL_DATABASE`, `MYSQL_USER`, `MYSQL_PASSWORD` di `backend/.env`, jangan commit atau kirim sandi ke chat. Untuk sumber lokal: `HUBNET_BASE_URL=http://127.0.0.1:8100`, `HUBNET_USER=simulasi`, `HUBNET_PASS=simulasi`.

```powershell
pip install -r backend/requirements.txt
```

## 2. Jalankan sumber uji

Buka terminal pertama dari akar repo:

```powershell
python backend/dev/fake_hubnet.py --port 8100 --month-file "2026-08=backend/data/dummy_passanger_airlines_export_202508.json"
```

Tanggal di seluruh 63.284 rekaman sumber ini adalah Agustus 2026, meskipun nama berkas berisi 202508. Pemetaan bersifat eksplisit; jangan menebak bulan dari nama atau memperbaiki isinya. Argumen --month-file dapat diulang untuk berkas bulan lain. Startup memeriksa format/duplikasi pemetaan dan keberadaan berkas; isi berkas dibaca saat diminta. Satu respons adalah array JSON asli, bukan objek pagination. Sumber tidak membuang baris bertanggal rusak.

## 3. Jalankan API dan halaman

Buka terminal kedua dari akar repo:

```powershell
uvicorn api.app:app --app-dir backend/src --port 8000
```

Buka `http://127.0.0.1:8000/`. Dashboard membuka bulan kalender terbaru yang berhasil terbit. Pilih Bulan data dalam popup, lalu Terapkan. Batal tidak mengganti hasil. Bulan belum terbit tampil kosong dan tetap dapat diminta lewat Jalankan Pengecekan. Hari/minggu/rentang dibatasi bulan terpilih; minggu yang menyeberang bulan dipotong sesuai tanggal yang ditampilkan. Filter maskapai/tanggal hanya memengaruhi tampilan; tombol selalu memeriksa seluruh bulan.

## 4. Terbitkan hasil satu bulan

Buka terminal ketiga dari akar repo dan jalankan:

```powershell
python backend/src/worker.py --month 2026-08 --hubnet
```

Jangan menekan tombol dan CLI sekaligus untuk satu pengujian. GET_LOCK menolak proses kedua dengan kode CLI 2 / HTTP 409. CLI mencetak Started run sebelum memuat sumber dan Published run setelah publikasi. `--file PATH` tetap tersedia untuk pemeriksaan file langsung, tetapi bukan bukti jalur HTTP.

## 5. Periksa hasil

Setelah worker mencetak `Published run`, buka atau muat ulang `http://127.0.0.1:8000/`. Pastikan bulan yang dipilih memiliki hasil. Browser meminta katalog bulan melalui `/api/months`, kemudian overview untuk bulan tersebut. Permintaan berikutnya memakai `month` dan `run_id` dari overview agar ringkasan serta detail berasal dari versi yang sama.

Rincian rute, parameter, dan hasil tersedia di [dokumentasi API](design.md). `POST /api/runs` masih dapat dipakai untuk pengujian manual pada implementasi sekarang; target operasi menggunakan penjadwal yang memulai worker langsung dan API yang hanya membaca hasil.

## 6. Periksa catatan dan kegagalan

Lihat `backend/results/etl-traces/`. Cocokkan trace_id worker/sumber dan run_id MySQL. duration_ms mencakup anak, self_ms tidak; jangan jumlahkan keduanya. trace.complete mencatat waktu sampai cleanup, jumlah event dan biaya logging. Log tidak memuat password/isi rekaman dan tidak dipakai browser. Pemanggil worker.run langsung harus membuka Trace sendiri; CLI sudah melakukannya.

- HTTP terputus, JSON rusak/bukan array objek, kosong, atau bulan salah: usaha gagal, tidak menerbitkan sebagian.
- Kegagalan SQL sebelum COMMIT: semua atau tidak sama sekali, versi lama tetap publik. Jika putus ketika COMMIT, periksa status run_id pada MySQL sebelum mencoba lagi; hasil commit bisa belum diketahui.
- Run terputus dipulihkan di bawah lock oleh worker berikutnya. Semua versi disimpan; tidak ada retensi/penghapusan otomatis.
- Bulan/versi/detail tidak ada: 404. Parameter bulan salah: 422. MySQL tidak tersedia: 503 dan tampilan kosong/galat. Jangan memakai latest.json atau snapshot untuk menyembunyikan kegagalan.

Kontrak sumber ini masih kontrak pengembangan. Sebelum memakai HUBNET asli, verifikasi bentuk respons dan file bulanan, autentikasi, kelengkapan, batas transfer dan aturan kiriman ulang. Angka kinerja lokal dicatat di [testing.md](testing.md); belum menjadi SLA produksi.
