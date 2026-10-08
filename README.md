# data-checker-airline
Data Checker merupakan aplikasi berbasis website yang berfungsi sebagai processing dan analysis engine untuk melakukan pemeriksaan, pengolahan, dan analisis terhadap data penerbangan yang diterima dari sumber data tertentu.  Sistem tidak dirancang sebagai tempat penyimpanan atau pengelolaan data penerbangan. test

## Cara membangun data

Prasyarat: Python dan pip.

0. Pasang dependensi:
   `pip install -r backend/requirements.txt`
1. Pastikan berkas ekspor JSON dari HUBNET di folder `backend/data/`,
   atau arahkan `DATA_FILE` di `backend/.env` ke lokasi berkas tersebut.
2. Bangun hasil dan snapshot dasbor:
   `python backend/jobs/export_snapshot.py`
3. Buka `frontend/index.html` di peramban.

Langkah 3 memeriksa data, menyimpan hasil ke `backend/results/`, dan memperbarui
snapshot dasbor di `frontend/assets/js/dashboard-data.js`. Snapshot terbaru sudah
disertakan di repositori, jadi untuk sekadar melihat dasbor cukup buka
`frontend/index.html` tanpa menjalankan Python.

## Cara menjalankan server

0. Pasang dependensi:
   `pip install -r backend/requirements.txt`
1. Pastikan berkas ekspor JSON sudah ada di folder `backend/data/`.
2. Jalankan server:
   `uvicorn api.app:app --app-dir backend/src --port 8000` atau `python -m uvicorn api.app:app --app-dir backend/src --port 8000`
3. Buka `http://localhost:8000` di peramban.

Server menyatukan dasbor dan API dalam satu alamat. Tombol Jalankan Pengecekan
menjalankan pemeriksaan nyata melalui server dan teks Insight Otomatis serta
Analisis diperbarui setiap kali dijalankan. Jika server tidak berjalan, dasbor
tetap tampil memakai snapshot terakhir yang tersimpan di repositori.
