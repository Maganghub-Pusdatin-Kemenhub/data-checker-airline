# data-checker-airline
Data Checker merupakan aplikasi berbasis website yang berfungsi sebagai processing dan analysis engine untuk melakukan pemeriksaan, pengolahan, dan analisis terhadap data penerbangan yang diterima dari sumber data tertentu.  Sistem tidak dirancang sebagai tempat penyimpanan atau pengelolaan data penerbangan. test

## Cara membangun data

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
