# Runbook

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

Endpoint: `/api/kpis`, `/api/trends`, `/api/findings`, `/api/scorecard`, `/api/insights`, `POST /api/runs`, `GET /api/runs/{id}`.

## Frontend

Buka `frontend/index.html` langsung di peramban. Snapshot dimuat otomatis; tanpa server dan tanpa build.

## Cadangan

Hasil pemeriksaan tersimpan sebagai berkas JSON di `backend/results/`. Cadangkan dengan menyalin folder tersebut.

## Kredensial

Kredensial HUBNET hanya disimpan di `backend/.env` (contoh ada di `backend/.env.example`). Jangan pernah di-commit.
