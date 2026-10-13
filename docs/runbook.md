# Runbook

Dokumentasi alur data (pola batch E T L, dari sumber hingga penyajian): `docs/data_pipeline.md`.

## Menjalankan Pemeriksaan (data lokal)

```
pip install -r backend/requirements.txt
python backend/jobs/export_snapshot.py
```

Menghasilkan berkas hasil JSON di `backend/results/` (`runs/run-*.json` dan `latest.json`) dan `frontend/assets/js/dashboard-data.js` (snapshot untuk dasbor), plus ringkasan angka di layar.

Sumber data diatur lewat `DATA_FILE` di `backend/.env` (contoh ada di `backend/.env.example`). Nantinya data dapat ditarik langsung dari HUBNET API lewat `backend/jobs/daily_ingest.py` begitu kredensial tersedia.

## Menjalankan API

```
uvicorn api.app:app --app-dir backend/src --port 8000
```

Endpoint: `/api/kpis`, `/api/metrics`, `/api/trends`, `/api/findings`, `/api/daily`, `/api/scorecard`, `/api/insights`, `POST /api/runs`, `GET /api/runs/status`.

Detail:
- Startup server memakai penjaga kesegaran: bila `latest.json` ada, versi skemanya cocok, dan catatan berkas sumber (mtime + ukuran) masih sama, build dilewati dan hasil lama langsung dilayani (tercatat di log). Bila data berubah atau skema naik, build penuh jalan; tanpa hasil sama sekali wajib build; berkas data hilang menolak start.
- `/api/findings?mark=&airline=&q=&from=&to=&offset=&limit=` mengembalikan satu halaman temuan beserta jumlah sebenarnya: `{rows, total, offset, limit, pages}`. Filter dijalankan atas daftar lengkap, jadi `total` bukan jumlah potongan sampel, dan Detail Temuan bisa dibaca berhalaman. `mark` menyaring per penanda: `lengkap`, `tidak-lengkap`, `valid`, `tidak-sesuai`, `warning` (`valid` membaca daftar `valid_rows`, yaitu baris bersih total (LENGKAP dan penanda isi Valid; baris tidak lengkap berpenanda "Tidak Dinilai" tidak ikut)); tiap baris membawa `lengkap`, `isi`, `problems`, dan `flags` untuk panel detail. `q` mencari bagian teks pada judul, rute, dan kode maskapai (pencarian kotak "Cari penerbangan"). `/api/scorecard` membawa `flag_counts` (jumlah rekaman per jenis flag) dan `nationality_top` (kode kebangsaan paling sering salah) per maskapai untuk kartu maskapai di dasbor.
- `/api/daily?airline=` mengembalikan deret harian satu maskapai (dipakai gauge, Rincian Skor, KPI, dan kedua tren saat maskapai dipilih; barisnya juga membawa jumlah rekaman per flag per hari `flag_*` untuk kartu kemunculan masalah per hari). Tanpa `airline` = deret seluruh maskapai.
- `GET /api/runs/{id}` belum diimplementasikan.
- `POST /api/runs` menjalankan pemeriksaan penuh atas berkas data (sumber bawaan). `source` selain `file` (misalnya API HUBNET) belum diaktifkan dan dijawab HTTP 400. Kemajuan live ada di `GET /api/runs/status` (`pct` bergerak per tahap, plus `fase`); permintaan saat pemeriksaan masih berjalan dijawab HTTP 409.

## Frontend

Buka `frontend/index.html` langsung di peramban. Snapshot dimuat otomatis; tanpa server dan tanpa build.

## Cadangan

Hasil pemeriksaan tersimpan sebagai berkas JSON di `backend/results/`. Cadangkan dengan menyalin folder tersebut.

## Kredensial

Kredensial HUBNET hanya disimpan di `backend/.env` (contoh ada di `backend/.env.example`). Jangan pernah di-commit.
