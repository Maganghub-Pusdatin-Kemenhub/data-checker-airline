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
- `/api/findings?status=&airline=&q=&from=&to=&offset=&limit=` mengembalikan satu halaman temuan beserta jumlah sebenarnya: `{rows, total, offset, limit, pages}`. Filter dijalankan atas daftar lengkap, jadi `total` bukan jumlah potongan sampel (QG: 7.926), dan Detail Temuan bisa dibaca berhalaman dengan tombol Sebelumnya/Berikutnya. `status=valid` menelusuri baris bersih dari daftar `valid_rows` (bukan daftar masalah) dengan filter dan paging yang sama; tiap baris membawa daftar `problems` dan `flags` untuk panel detail. `q` mencari bagian teks pada judul, rute, dan kode maskapai (pencarian kotak "Cari penerbangan"). `/api/scorecard` kini membawa `flag_counts` per maskapai (jumlah rekaman per jenis flag) untuk breakdown jenis masalah dan pesan maskapai pada dasbor.
- `/api/daily?airline=` mengembalikan deret harian satu maskapai (dipakai gauge, Rincian Skor, KPI, dan kedua tren saat maskapai dipilih; barisnya juga membawa jumlah rekaman per flag per hari `flag_*` untuk kartu kemunculan masalah per hari). Tanpa `airline` = deret gabungan seluruh maskapai.
- `GET /api/runs/{id}` belum diimplementasikan.
- `POST /api/runs` menjalankan pemeriksaan penuh atas berkas data (sumber bawaan). `source` selain `file` (misalnya API HUBNET) belum diaktifkan dan dijawab HTTP 400. Kemajuan live ada di `GET /api/runs/status` (`pct` bergerak per tahap, plus `fase`); permintaan saat pemeriksaan masih berjalan dijawab HTTP 409.

## Frontend

Buka `frontend/index.html` langsung di peramban. Snapshot dimuat otomatis; tanpa server dan tanpa build.

## Cadangan

Hasil pemeriksaan tersimpan sebagai berkas JSON di `backend/results/`. Cadangkan dengan menyalin folder tersebut.

## Kredensial

Kredensial HUBNET hanya disimpan di `backend/.env` (contoh ada di `backend/.env.example`). Jangan pernah di-commit.
