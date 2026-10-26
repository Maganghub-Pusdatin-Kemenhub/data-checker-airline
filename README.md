# data-checker-airline
Data Checker merupakan aplikasi berbasis website yang berfungsi sebagai processing dan analysis engine untuk melakukan pemeriksaan, pengolahan, dan analisis terhadap data penerbangan yang diterima dari sumber data tertentu.  Sistem tidak dirancang sebagai tempat penyimpanan atau pengelolaan data penerbangan. test

## Cara menjalankan server

1. Pasang dependensi:
   `pip install -r backend/requirements.txt`
2. Pastikan berkas ekspor JSON sudah ada di folder `backend/data/`.
3. Jalankan server:
   `uvicorn api.app:app --app-dir backend/src --port 8000` atau `python -m uvicorn api.app:app --app-dir backend/src --port 8000`
4. Buka `http://localhost:8000` di peramban.

Server menyatukan dasbor dan API dalam satu alamat. Saat mulai, server selalu
membangun data terlebih dahulu (kurang lebih 1 menit), jadi tunggu sebentar
sebelum membuka alamatnya. Tombol Jalankan Pengecekan
menjalankan pemeriksaan nyata melalui server dan teks Insight Otomatis serta
Analisis diperbarui setiap kali dijalankan. Jika server tidak berjalan, dasbor
tetap tampil memakai snapshot terakhir yang tersimpan di repositori.

## Cara membangun data (opsional)

Bagian ini tidak wajib; server sudah membangun data sendiri saat dijalankan.

Prasyarat: Python dan pip.

1. Pasang dependensi:
   `pip install -r backend/requirements.txt`
2. Letakkan berkas ekspor JSON dari HUBNET di folder `backend/data/`,
   atau arahkan `DATA_FILE` di `backend/.env` ke lokasi berkas tersebut.
3. Bangun hasil dan snapshot dasbor:
   `python backend/jobs/export_snapshot.py`
4. Buka `frontend/index.html` di peramban.

Langkah 3 memeriksa data, menyimpan hasil ke `backend/results/`, dan memperbarui
snapshot dasbor di `frontend/assets/js/dashboard-data.js`. Snapshot terbaru sudah
disertakan di repositori, jadi untuk sekadar melihat dasbor cukup buka
`frontend/index.html` tanpa menjalankan Python.
 gua uji coba