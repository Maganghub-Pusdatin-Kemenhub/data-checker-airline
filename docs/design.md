# Desain Sistem: Data Checker Airline

**Versi dokumen:** 1.0
**Status:** Perencanaan
**Sumber acuan aturan:** *Application Integration Guidelines for Airlines Version 7.1*, bagian 3.2 (Data Penumpang)

---

## 1. Ringkasan

Data Checker Airline adalah aplikasi berbasis web yang berfungsi sebagai mesin pemeriksaan (*checking*), pengolahan (*processing*), dan analisis data penerbangan yang diterima dari sumber data, yaitu HUBNET (API Kementerian Perhubungan).

Sistem ini **bukan tempat penyimpanan data penerbangan**. Yang disimpan di dalam sistem hanya *hasil pemeriksaan*: label mutu per record, daftar temuan, skor per maskapai, dan insight. Data penumpang mentah tetap berada di HUBNET atau di berkas ekspor.

Keluaran utama sistem ada dua:

1. **Dasbor** untuk melihat mutu data: KPI, skor, tren, temuan, dan insight otomatis.
2. **Berkas hasil** (CSV dan snapshot data) yang dapat dipakai untuk pelaporan lanjutan.

---

## 2. Tujuan dan Ruang Lingkup

### 2.1 Tujuan

1. Memeriksa kepatuhan data penumpang yang dikirim maskapai terhadap spesifikasi integrasi v7.1 bagian 3.2.
2. Memberi dua penanda mutu pada setiap record: **Kelengkapan** (Lengkap atau Tidak Lengkap) dan **Isi** (Valid, Tidak Sesuai, Warning, atau Tidak Dinilai untuk baris tidak lengkap); **Duplikat** dihitung terpisah.
3. Menghitung skor mutu per maskapai (*scorecard*) yang dapat dipertanggungjawabkan.
4. Menyajikan temuan dan insight otomatis dalam bahasa Indonesia pada dasbor.

### 2.2 Di Dalam Lingkup

- Pipeline pengambilan data (*ingest*): saat ini dari berkas ekspor JSON lokal. Penarikan langsung dari API HUBNET disiapkan sebagai mekanisme nanti: boleh dipakai atau tidak, keputusannya terpisah.
- Mesin aturan pemeriksaan, pelabelan, pembentukan temuan, dan pembentukan insight.
- Penyimpanan hasil pemeriksaan sebagai berkas JSON.
- API baca (*read-only*) untuk konsumsi dasbor, dan pekerjaan berkala (*jobs*).
- Dasbor web statis yang menampilkan hasil.

### 2.3 Di Luar Lingkup

- Penyimpanan data penumpang mentah dalam jangka panjang.
- Penggantian atau duplikasi fungsi HUBNET.
- Manajemen pengguna dan hak akses penuh (tahap awal bersifat internal).
- Perubahan pada sistem maskapai. Temuan sistem ini menjadi bahan komunikasi ke maskapai, bukan intervensi langsung.

---

## 3. Arsitektur Sistem

Prinsip utama: satu monorepo, backend Python untuk seluruh pemrosesan, frontend statis tanpa build, tanpa Docker, tanpa layanan infrastruktur tambahan.

```
Maskapai
   |
   v
HUBNET API (nanti, opsional)  /  berkas ekspor JSON (sumber saat ini)
   |
   v
Ingest  (hubnet_client.py / file_loader.py)
   |
   v
Pemeriksaan aturan  (spec_rules.py)  -->  flag per record
   |
   v
Pelabelan  (labels.py)  -->  Valid / Invalid / Warning / Duplikat
   |
   +----------------+----------------+----------------+
   v                v                v                v
Findings        Scorecard        Insight          Agregat KPI
(findings.py)   (scorecard.py)   (insights.py)    (per label, per hari, per maskapai)
   |                |                |                |
   +----------------+----------------+----------------+
                    v
           Hasil pemeriksaan  (berkas JSON)
                    |
        +-----------+-----------+
        v                       v
API  (FastAPI)            Ekspor snapshot
/api/kpis, /api/trends,   dashboard-data.js
/api/findings, dll
        |                       |
        +-----------+-----------+
                    v
       Frontend  (HTML + Tailwind + Chart.js via CDN)
```

Catatan arsitektur:

- Bagian `domain/` tidak bergantung pada FastAPI maupun penyimpanan. Semua aturan, pelabelan, temuan, dan insight adalah fungsi murni sehingga mudah diuji.
- API bersifat tipis: hanya membaca hasil yang tersimpan.
- Frontend tidak berubah strukturnya. Integrasi data berlangsung dalam dua tahap (lihat bagian 11).

---

## 4. Teknologi

### 4.1 Backend (Python)

| Komponen | Pilihan | Alasan |
|---|---|---|
| Bahasa | Python 3.12 | Sudah terpasang dan terbukti pada analisis awal |
| Kerangka API | FastAPI + uvicorn | Ringan, dokumentasi otomatis, ekosistem Python |
| Pengolahan data | pandas | Seluruh logika pemeriksaan awal sudah memakai pandas |
| Klien HTTP | httpx | Pemanggilan API HUBNET dengan Basic Auth dan paginasi; dipakai hanya bila mekanisme penarikan API diaktifkan nanti |
| Pemetaan kewarganegaraan | pycountry | Pemetaan ISO2/ISO3/nama negara |
| Penyimpanan hasil | Berkas JSON di `backend/results/` | Tanpa server dan tanpa skema; satu berkas per run |
| Validasi model | pydantic | Ikut terpasang bersama FastAPI dan memvalidasi request/response API |
| Pengujian | pytest | Uji unit dan integrasi |
| Lint dan format | ruff | Cepat, satu alat untuk lint dan format |

### 4.2 Frontend

- HTML, CSS, dan JavaScript murni, tanpa proses build dan tanpa npm.
- Tailwind CSS dan Chart.js 4.4.4 melalui CDN.
- Font Poppins.
- Salinan bahasa antarmuka: Bahasa Indonesia.

### 4.3 Operasional

- API dijalankan langsung dengan uvicorn pada mesin yang memiliki Python.
- Pekerjaan berkala dijalankan melalui Windows Task Scheduler.
- Tidak memakai Docker dan tidak memakai CD pipeline pada tahap ini.

---

## 5. Struktur Repositori (Monorepo)

Seluruh bagian sistem berada dalam satu repositori GitHub, yaitu repositori `data-checker-airline` yang sudah ada (organisasi Maganghub-Pusdatin-Kemenhub). Riwayat commit repositori dipertahankan; berkas frontend dipindahkan ke folder `frontend/` memakai `git mv`.

```text
data-checker-airline/                 akar repositori (branch main)
├── README.md                         gambaran proyek dan cara menjalankan server
├── .gitignore                        data/, hasil run, .env, cache
│
├── docs/
│   ├── requirements.md               definisi aturan dan label (sumber kebenaran)
│   ├── design.md                     dokumen ini (desain sistem)
│   └── runbook.md                    cara menjalankan API, jobs, dan frontend
│
├── backend/
│   ├── requirements.txt              fastapi, uvicorn, pandas, httpx, pycountry, pytest, ruff
│   ├── .env.example                  HUBNET_BASE_URL, HUBNET_USER, HUBNET_PASS
│   │
│   ├── src/
│   │   ├── config.py                 pembacaan env, path, konstanta
│   │   ├── storage.py                penyimpanan hasil: berkas JSON di backend/results
│   │   ├── domain/                   inti logika, tanpa ketergantungan framework
│   │   │   ├── spec_rules.py         aturan bagian 3.2 menjadi flag per record
│   │   │   ├── labels.py             flag menjadi label kelas record
│   │   │   ├── findings.py           record berlabel menjadi temuan siap tampil
│   │   │   ├── insights.py           metrik agregat menjadi kalimat insight
│   │   │   ├── nationalities.py      pemetaan ISO2/ISO3/nama negara
│   │   │   ├── scorecard.py          agregasi mutu per maskapai
│   │   │   └── models.py             konstanta label dan dataclass Finding
│   │   ├── ingest/
│   │   │   ├── hubnet_client.py      panggilan API penerimaan data pax, paginasi, Basic Auth
│   │   │   └── file_loader.py        pembacaan ekspor JSON dan penamaan ulang field
│   │   ├── services/
│   │   │   ├── check_service.py      alur: ingest, aturan, label, temuan, skor, simpan
│   │   │   └── report_service.py     kueri KPI, metrik, tren, temuan berhalaman, scorecard
│   │   ├── export/
│   │   │   └── dashboard_data.py     hasil menjadi dashboard-data.js untuk frontend
│   │   └── api/
│   │       └── app.py                aplikasi FastAPI: endpoint, CORS, frontend statis di /
│   │
│   ├── jobs/
│   │   ├── daily_ingest.py           ambil data satu tanggal, periksa, simpan
│   │   ├── backfill.py               pemeriksaan ulang untuk rentang tanggal
│   │   └── export_snapshot.py        periksa penuh dan tulis dashboard-data.js
│   │
│   ├── tests/                        kerangka kosong, belum ada uji (conftest.py, fixtures/)
│   ├── scripts/                      kerangka kosong (dev.ps1, backup_db.ps1)
│   ├── data/                         berkas ekspor HUBNET (diabaikan git)
│   └── results/                      hasil per run dan latest.json (diabaikan git)
│
├── frontend/
│   ├── index.html                    dasbor
│   └── assets/
│       ├── css/styles.css
│       ├── images/                   logo Pusdatin dan Kemenhub
│       └── js/
│           ├── app.js                logika dasbor: API-first, fallback snapshot
│           └── dashboard-data.js     snapshot hasil generate (sengaja di-commit)
│
└── analysis/                         kerangka kosong; skrip analisis asli berada
    │                                 di ruang kerja di luar repositori
    ├── analyze.py                    analisis lalu lintas penerbangan
    ├── validate.py                   validasi kepatuhan dan pelabelan versi awal
    └── analysis.ipynb                laporan analisis (output tertanam)

Catatan struktur:

- Berkas data mentah berukuran besar (berkas ekspor, sekitar 54 MB) berada di `backend/data/` dan diabaikan oleh git.
- `frontend/assets/js/dashboard-data.js` adalah hasil generate yang sengaja di-commit supaya clone baru bisa menampilkan dasbor dengan data nyata tanpa menjalankan backend; dibuat ulang lewat `jobs/export_snapshot.py`.
- Seluruh hasil generate lainnya (berkas run, CSV, PNG) diabaikan git karena selalu dapat dibuat ulang dari skrip.

---

## 6. Komponen Backend

### 6.1 `domain/` (inti logika)

| Modul | Tanggung jawab |
|---|---|
| `spec_rules.py` | Memeriksa setiap field terhadap aturan spesifikasi v7.1 bagian 3.2. Menghasilkan flag tiga keluarga: `MISS_*` (kelengkapan), `FORMAT_*` (pelanggaran aturan tertulis), `WARN_*` (kewajaran menurut penilaian kami). |
| `labels.py` | Menghitung dua penanda per rekaman memakai taksonomi dua dimensi (bagian 7): penanda `LENGKAP` dan penanda `ISI` (Tidak Sesuai menang atas Warning bila keduanya kena). |
| `findings.py` | Mengubah rekaman berpenanda menjadi baris siap tampil: judul, keterangan berbahasa Indonesia, kedua penanda (`lengkap` dan `isi`), dan SELURUH masalahnya (`problems` dan `flags`) ditulis setara tanpa peringkat. `build()` mengembalikan baris bermasalah, terurut deterministik (tanggal, lalu `id`); `build_valid()` mengembalikan seluruh baris penanda Isi "Valid"; `sample()` mengambil maksimal N baris per maskapai untuk snapshot dan berkas riwayat. |
| `insights.py` | Mengubah metrik agregat menjadi kalimat insight berbahasa Indonesia (bagian 8). |
| `nationalities.py` | Pemetaan kode dan nama negara ke ISO 3166-1 Alpha-2 memakai pycountry ditambah tabel koreksi manual. |
| `scorecard.py` | Menghitung mutu per maskapai: jumlah penerbangan, hitungan per penanda, empat metrik Rincian Skor, dan skor, ditambah `flag_counts` (jumlah rekaman per jenis flag) serta `nationality_top` (kode kebangsaan paling sering salah) untuk kartu maskapai di dasbor. |
| `models.py` | Konstanta label kelas dan dataclass `Finding`. |

### 6.2 `ingest/` (pengambilan data)

- **`hubnet_client.py`**: memanggil endpoint `get-data-pax-airlines` sesuai spesifikasi, memakai Basic Auth dan paginasi per tanggal penerbangan. Kredensial dibaca dari `.env`. Status: disiapkan untuk nanti; diaktifkan hanya bila nanti diputuskan memakai API dan kredensial tersedia. Sumber data saat ini adalah berkas ekspor JSON.
- **`file_loader.py`**: sumber data saat ini; membaca berkas ekspor JSON. Melakukan penamaan ulang field dari ejaan lama ke ejaan spesifikasi: `PASSANGER` menjadi `PASSENGER`, `PASSANGER_SEAT` menjadi `PASSENGER_SEAT`, `details` menjadi `PASSENGER_DETAIL`. Melakukan konversi tipe dan penguraian tanggal.

### 6.3 `services/`

- **`check_service.py`**: orkestrasi satu kali pemeriksaan: ambil data, jalankan aturan, hitung dua penanda, bentuk temuan dan daftar baris isi-Valid, hitung scorecard, hasilkan insight, hitung stempel isi data (waktu pengiriman terakhir dari `ref_id`) dan catatan berkas sumber, simpan semuanya sebagai berkas JSON hasil satu *run* beserta `schema` versinya.
- **`report_service.py`**: kueri untuk kebutuhan dasbor: KPI, tren harian/mingguan/bulanan, daftar temuan dengan filter, dan scorecard.

### 6.4 `storage.py`

- Hasil pemeriksaan disimpan sebagai berkas JSON di `backend/results/`: `runs/run-<waktu>.json` dan `latest.json` (hasil terakhir).
- Lokasi folder dapat ditimpa lewat `RESULTS_DIR` pada `.env`.
- Hasil pemeriksaan lama tetap tersimpan sehingga tren antar waktu dapat dihitung.

### 6.5 `api/`

- FastAPI, seluruh endpoint baca (*read-only*) kecuali pemicu pemeriksaan.
- CORS dibuka untuk frontend.
- Daftar endpoint pada bagian 10.

### 6.6 `export/`

- `dashboard_data.py` menulis berkas `dashboard-data.js` berisi objek `window.DASHBOARD_DATA` untuk dipakai frontend tanpa server (tahap 1 integrasi).

---

## 7. Aturan Pemeriksaan dan Pelabelan

### 7.1 Aturan dari Spesifikasi v7.1 Bagian 3.2

| Field | Aturan |
|---|---|
| FLT_NUMBER, FLT_DATE, ORI, DEST | Wajib diisi |
| DISTANCE | Wajib, numerik, satuan kilometer |
| AIRCRAFT_HOUR | Wajib, format `HH:MM` |
| PCF | Wajib, rata-rata berat penumpang dalam kg termasuk bagasi. Default ICAO 100 kg bila maskapai tidak punya angka sendiri |
| PASSENGER_SEAT | Wajib, numerik |
| PASSENGER | Wajib, numerik |
| NATIONALITY | Wajib per baris detail, kode ISO 3166-1 Alpha-2 (penegasan pada v7.1) |
| PAX_NATIONALITY | Wajib per baris detail, numerik |
| IS_INTERNATIONAL | Opsional, nilai 1 atau 0 |

Catatan format pada berkas ekspor saat ini: tanggal memakai format ISO8601 (dapat diurai), dan sebagian nilai `AIRCRAFT_HOUR` tidak sesuai format (misalnya `5:05`, `1:0`, atau nilai negatif seperti `-21:25`).

### 7.2 Taksonomi Penanda (Dua Dimensi)

Sejak rilis 13 Oktober 2026, sistem tidak lagi memakai kelas "Invalid". Pembacaan ulang pedoman v7.1 menunjukkan pedoman tidak pernah mendefinisikan nilai mustahil: remark DISTANCE hanya "Distance (Km)", tidak ada batas minimum untuk DISTANCE maupun PCF, dan kata "invalid" hanya muncul pada kode status HTTP. Karena itu tiap rekaman diberi DUA penanda terpisah, bukan satu kelas:

| Penanda | Nilai | Definisi (dasar) |
|---|---|---|
| **Kelengkapan** | Lengkap | Semua field wajib (Y) terisi. Tidak mengklaim kebenaran isi. |
| | Tidak Lengkap | Ada field wajib yang kosong (termasuk daftar rincian kebangsaan tidak dikirim) |
| **Isi** | Valid | LENGKAP dan bebas pelanggaran tertulis dan bebas masalah kewajaran. "Valid" menuntut kelengkapan: baris tidak lengkap tidak bisa berlabel Valid (menutup celah "lolos dengan mengosongkan data") |
| | Tidak Dinilai | Baris Tidak Lengkap yang TIDAK PUNYA pelanggaran terbaca. Verdikt yang sudah terbaca selalu ditampilkan; "Tidak Dinilai" hanya untuk yang benar-benar belum bisa disimpulkan |
| | Tidak Sesuai | Melanggar aturan TERTULIS pedoman (lengkap atau tidak; flag FORMAT_* hanya menyala saat inputnya ada): NATIONALITY bukan ISO2 (termasuk kosong/kode 3 huruf/nama), AIRCRAFT_HOUR bukan `HH:MM` (termasuk nilai negatif), field numerik terisi bukan angka |
| | Warning | Taat aturan tertulis (lengkap atau tidak), tetapi tidak wajar menurut penilaian kami: PCF 0 atau negatif, DISTANCE 0 km, PASSENGER melebihi PASSENGER_SEAT, jumlah kebangsaan tidak sama dengan total penumpang, jumlah per kebangsaan negatif |
| **Duplikat** | (counter terpisah) | Kunci `FLT_NUMBER + FLT_DATE + ORI + DEST` muncul lebih dari satu kali; tidak masuk penanda mana pun |

Catatan penting:

1. Dua penanda saling melengkapi: rekaman Lengkap bisa berisi isi yang penuh pelanggaran; rekaman Tidak Lengkap menampilkan verdikt isi yang sudah terbaca, dan hanya berisi "Tidak Dinilai" bila tidak ada pelanggaran terbaca. Kartu KPI dan rincian skor menuliskan cakupannya masing-masing.
2. "Warning" adalah penilaian kewajaran KAMI karena pedoman tidak menulis aturan apa pun untuk nilai-nilai itu. Jika Pusdatin nanti menetapkan aturan tertulis (misalnya PCF harus lebih dari 0), butir tersebut berpindah dari Warning ke Tidak Sesuai.
3. Kelengkapan tidak menilai tipe: field numerik yang terisi tetapi bukan angka dihitung ADA (pelanggarannya kelas Tidak Sesuai), sedangkan yang kosong kelas Tidak Lengkap.
4. Jarak yang tidak wajar tetapi bukan nol, misalnya 10.285 km, untuk sementara diabaikan.
5. Duplikat bersifat khusus: isinya bukan nilai yang salah, melainkan satu penerbangan yang tercatat dua kali; karena itu ia dihitung terpisah dari kedua penanda.

### 7.3 Alur Pelabelan

```
record
  |
  +--> spec_rules: hasilkan flag tiga keluarga
  |      MISS_*   (11 flag) -> penanda Kelengkapan
  |      FORMAT_* (7 flag)  -> penanda Isi: Tidak Sesuai
  |      WARN_*   (5 flag)  -> penanda Isi: Warning
  |
  +--> labels:
        LENGKAP = tidak ada MISS_*
        ISI     = "Tidak Sesuai" bila ada FORMAT_*
                  selain itu "Warning" bila ada WARN_*
                  selain itu "Valid" bila LENGKAP
                  selain itu "Tidak Dinilai"
  |
  +--> duplikasi kunci             --> Duplikat (terpisah)
```

Implementasi awal sudah ada pada `analysis/validate.py`. Logika ini yang dipindahkan ke `domain/spec_rules.py` dan `domain/labels.py`.

---

## 8. Modul Insight Otomatis

Tujuan: bagian "Insight Otomatis" dan "Analisis" pada dasbor terisi kalimat yang dihitung dari data, bukan kalimat tetap.

Cara kerja:

1. `report_service` menyediakan metrik agregat: KPI per label, tren harian, distribusi temuan per maskapai, dan indikator khusus.
2. `insights.py` berisi sekumpulan aturan pembentuk kalimat. Setiap aturan memeriksa kondisi metrik, lalu menghasilkan satu kalimat berbahasa Indonesia.
3. Hasilnya berupa daftar insight berurutan prioritas, disertai angka pendukungnya.

Contoh jenis insight yang dihasilkan:

- Kondisi kelengkapan: persentase record lengkap dan field yang paling sering kosong.
- Maskapai dominan pada suatu masalah: misalnya mayoritas temuan jarak kosong berasal dari satu maskapai tertentu.
- Pola waktu: perbedaan mutu data pada awal dan akhir bulan.
- Nilai mustahil: jumlah record dengan nilai yang tidak mungkin, misalnya berat 0 kg atau jarak 0 km.
- Konsistensi: jumlah record yang jumlah kebangsaannya tidak sama dengan total penumpang.

Setiap insight wajib menyertakan angka hasil hitungan agar dapat diverifikasi.

Catatan implementasi tampilan: sejak 10 Oktober 2026 teks pada dasbor berupa kesimpulan pendek yang dihitung di sisi klien untuk tampilan aktif (ikut filter waktu dan maskapai); modul `insights.py` tetap menghasilkan kalimat tingkat run untuk API dan berkas hasil.

---

## 9. Penyimpanan Hasil (JSON)

| Berkas | Isi |
|---|---|
| `backend/results/runs/run-<waktu>.json` | Hasil penuh satu pemeriksaan: kpis, metrik, deret harian, scorecard, temuan, baris valid, insight, `schema`, `sumber_stempel`, dan `sumber_meta` |
| `backend/results/latest.json` | Salinan hasil pemeriksaan terakhir; dibaca oleh API dan report service |

Prinsip: tidak ada data penumpang mentah yang disimpan. Temuan menyimpan referensi (nomor penerbangan, tanggal, rute) dan alasan, bukan salinan data.

---

## 10. API dan Kontrak Data

| Endpoint | Metode | Fungsi |
|---|---|---|
| `/api/kpis` | GET | Angka KPI untuk kartu ringkasan: total data, jumlah tiap label, total penumpang |
| `/api/metrics` | GET | Nilai 4 metrik Rincian Skor dan Skor Kualitas Data |
| `/api/trends?period=day\|week\|month` | GET | Deret waktu mutu data; agregasi mingguan/bulanan berbobot jumlah record |
| `/api/daily?airline=` | GET | Deret harian gabungan atau satu maskapai (dipakai saat maskapai dipilih); baris per maskapai ikut membawa jumlah rekaman per flag tiap hari (`flag_*`) untuk kartu kemunculan masalah per hari |
| `/api/findings?mark=&airline=&q=&from=&to=&offset=&limit=` | GET | Satu halaman temuan. Filter dijalankan atas daftar lengkap supaya `total` adalah angka sebenarnya, bukan jumlah sampel. `mark` menyaring per penanda: `lengkap`, `tidak-lengkap`, `valid`, `tidak-sesuai`, `warning` (`valid` membaca daftar `valid_rows`, yaitu baris bersih total: LENGKAP dan isi Valid). `q` mencari bagian teks pada judul, rute, dan kode maskapai. Tiap baris membawa `lengkap`, `isi`, `problems`, dan `flags` untuk panel detail. Bentuk respons: `{rows, total, offset, limit, pages}` |
| `/api/scorecard` | GET | Tabel mutu per maskapai |
| `/api/insights` | GET | Daftar insight otomatis |
| `/api/runs` | POST | Memicu pemeriksaan baru; tanpa parameter `source` berarti berkas lokal. `source` selain `file` belum diaktifkan dan dijawab HTTP 400. Bila pemeriksaan sudah berjalan, dijawab HTTP 409 |
| `/api/runs/status` | GET | Kemajuan pemeriksaan yang sedang berjalan: `{running, pct, fase, run_id, error}`; `pct` hanya bergerak saat satu tahap selesai |
| `/api/runs/{id}` | GET | Status dan ringkasan satu run (belum diimplementasikan) |

Contoh bentuk respons `/api/kpis`:

```json
{
  "run_id": 12,
  "periode": "2026-08",
  "total_record": 63284,
  "label": {
    "valid": 34445,
    "warning": 27119,
    "invalid": 1706,
    "duplikat": 1720
  },
  "total_penumpang": 8791159
}
```

Seluruh angka berasal dari hasil pemeriksaan yang tersimpan. Tidak ada angka yang ditulis manual.

---

## 11. Frontend dan Integrasi Data

Frontend yang ada dipertahankan apa adanya: HTML, Tailwind, dan Chart.js melalui CDN, tanpa build. Yang berubah hanya sumber datanya, dalam dua tahap.

### Tahap 1: snapshot tanpa server

- `jobs/export_snapshot.py` menulis `frontend/assets/js/dashboard-data.js` berisi `window.DASHBOARD_DATA`.
- Frontend memuat berkas itu dengan tag script, sehingga halaman tetap dapat dibuka langsung dari berkas.
- Cocok untuk penggunaan satu mesin dan pembaruan berkala.
- Snapshot deterministik: keluarannya murni fungsi dari isi data (stempel waktu diambil dari isi rekaman, urutan deterministik dengan `id` sebagai kunci sekunder, ditulis hanya bila isinya berubah, LF eksplisit). Membangun ulang dari data yang sama, di copy berkas mana pun dan urutan baris apa pun, menghasilkan byte yang identik. `meta.schema` menandai versi bentuk hasil.

### Tahap 2: API

- Frontend mengambil data dari endpoint FastAPI.
- Dasbor menjadi hidup: filter periode dan maskapai dihitung dari hasil pemeriksaan tersimpan.

Pemetaan bagian dasbor ke sumber data:

| Bagian dasbor | Sumber |
|---|---|
| Kartu KPI (Total, Lengkap, Valid, Warning, Duplikat) | `/api/kpis` |
| Skor Kualitas Data dan Rincian Skor | Metrik terukur dari hasil pemeriksaan |
| Tren Kualitas Data (4 garis metrik) | `/api/trends` |
| Tren Kualitas per Hari | `/api/trends?period=day` |
| Volume Penumpang per Maskapai | `/api/scorecard` |
| Detail Penerbangan (temuan) | `/api/findings` |
| Kartu Detail Kualitas Data Maskapai | `/api/scorecard` (baris maskapai, termasuk `flag_counts`) |
| Pesan untuk Maskapai | Dihitung di peramban dari baris scorecard maskapai terpilih |
| Insight Otomatis dan Analisis | Dihitung di peramban dari tampilan aktif (KPI, metrik, dan deret harian jendela) |

Bagian temuan (judul tampilan "Detail Penerbangan") memakai 6 tab: Semua, Lengkap, Tidak Lengkap, Valid, Tidak Sesuai, Warning. Semua, Lengkap, Tidak Lengkap, Tidak Sesuai, dan Warning menelusuri baris bermasalah; tab Valid menelusuri baris bersih total dari daftar `valid_rows` (LENGKAP dan penanda isi Valid; baris tidak lengkap tidak ikut karena Valid menuntut kelengkapan). Setiap baris menampilkan DUA pil penanda (kelengkapan dan isi; nilai isi keempat "Tidak Dinilai" tampil netral abu-abu); ikon info di ujung kanan tiap baris membuka panel detail (klik di bagian lain baris tidak membuka apa pun): jumlah masalah, rute dan maskapai, daftar seluruh masalah ditulis setara (tanpa peringkat kepentingan), serta rekomendasi tindakan untuk setiap masalah. Daftar dapat dicari lewat kotak "Cari penerbangan" (pencarian teks pada judul, rute, dan kode maskapai, digabung dengan tab, maskapai, dan rentang tanggal). Panel dan pencarian dihitung di peramban dari data baris; tanpa LLM. Bagian Rincian Skor menampilkan empat batang skor, masing-masing dengan rincian hitungan di bawahnya (Lengkap/Tidak Lengkap, Tidak Sesuai, Warning, Duplikat) supaya angka persen selalu punya konteks.

Kartu "Detail Kualitas Data Maskapai" muncul saat satu maskapai dipilih, berisi kesiapan pemberitahuan ke maskapai: **Breakdown Jenis Masalah** (grafik batang jumlah rekaman per jenis flag diurut menurut jumlah penerbangan terdampak, dengan daftar angka dan persentase di bawahnya), **Perbandingan dengan Rata-rata Semua Maskapai** (grafik batang berdampingan: nilai metrik maskapai terpilih di samping rata-rata semua maskapai, teks bawah menyebut selisih dalam poin), **Kemunculan Masalah per Hari** (grafik batang berapa hari dari periode masalah muncul pada maskapai ini, disertai rata-rata per hari; menandai kegagalan sistematis versus satu kali), **Kode Kebangsaan Paling Sering Salah** (grafik batang kode yang paling sering dikirim salah beserta jumlah entri dan persentasenya), dan di bagian bawah **Pesan untuk Maskapai** (teks templat berisi angka nyata: pembuka dengan total dan skor, lalu baris per jenis masalah dengan rekomendasinya). Semua angka dari run nyata; metrik yang tidak punya nilai (mis. Konsistensi untuk maskapai yang tidak pernah mengirim rincian) ditampilkan "tidak tersedia", bukan nol; data per hari diambil dari server saat hidup.

### 11.1 Definisi Metrik: Rincian Skor dan Skor Kualitas Data

Rincian Skor terdiri atas 4 metrik, satu metrik untuk satu sisi penanda:

| Metrik | Definisi |
|---|---|
| Kelengkapan | % rekaman (di luar duplikat) yang berpenanda Kelengkapan "Lengkap" |
| Kesesuaian | % rekaman yang DAPAT DIPERIKSA bebas pelanggaran aturan tertulis; "dapat diperiksa" = minimal satu input aturan tertulis ada (durasi, rincian kebangsaan, atau field numerik). Input kosong tidak bisa "lolos": rekaman tanpa input dikeluarkan dari penyebut, dan subset kosong berarti tidak tersedia |
| Kewajaran | % rekaman yang DAPAT DIPERIKSA bebas masalah kewajaran; "dapat diperiksa" = minimal satu input kewajaran ada (PCF, jarak, kursi dan penumpang, atau rincian) |
| Keunikan | % rekaman tanpa duplikat |

Skor Kualitas Data (angka pada gauge) = rata-rata keempat metrik dengan bobot sama:

```
Skor = (Kelengkapan + Kesesuaian + Kewajaran + Keunikan) / 4
```

Contoh dari ekspor Agustus 2026 (rilis 13 Oktober 2026, versi celah ditutup): (82,5 + 73,2 + 91,7 + 97,3) / 4 = **86,2**.
Catatan: metrik lama "Validitas" pensiun pada rilis ini karena mencampur aturan tertulis dan penilaian kewajaran; keduanya kini dipisah menjadi Kesesuaian dan Kewajaran, dan keduanya dihitung hanya dari rekaman yang dapat diperiksa. Nilai pembanding (rilis sebelumnya: kelengkapan 82,5, kesesuaian 73,2, kewajaran 91,7, skor 86,2; pra-rework: kelengkapan 79,9, validitas 57,9, konsistensi 98,1, unik 97,3, skor 83,3) disimpan di AGENTS.md. Kelengkapan naik dari 79,9 karena field numerik yang terisi tetapi bukan angka kini dihitung ada; Kewajaran dan Kesesuaian memakai penyebut "hanya yang dapat diperiksa" sehingga rekaman tanpa input tidak bisa lolos lewat penyebut.

---

## 12. Siklus Pengembangan (SDLC)

| Tahap | Artefak | Lokasi |
|---|---|---|
| Kebutuhan | Definisi aturan dan label | `docs/requirements.md` |
| Desain | Dokumen ini | `docs/design.md` |
| Pengembangan | Kode backend dan frontend | `backend/src`, `frontend/` |
| Pengujian | Uji unit dan integrasi | `backend/tests` |
| Integrasi berkelanjutan | GitHub Actions: ruff dan pytest | `.github/workflows/ci.yml` |
| Rilis | Tag versi, catatan rilis | repositori |
| Operasi | Runbook, backup, log | `docs/runbook.md`, `backend/scripts` |

Alur kerja harian: perubahan kode, lint dan uji lokal, commit, push, CI memverifikasi otomatis.

---

## 13. Strategi Pengujian

1. **Uji unit**: setiap aturan pada `spec_rules.py` (termasuk kasus batas: PCF nol, jarak nol, format jam rusak, kode negara tidak sesuai), pemetaan di `nationalities.py`, dan batas antar label di `labels.py`.
2. **Uji integrasi**: alur penuh dari berkas contoh sampai tersimpan sebagai berkas JSON, dan pengujian seluruh endpoint API memakai TestClient.
3. **Fixture**: berkas kecil berisi sekitar 50 baris anonim. Data asli tidak dipakai di pengujian.
4. **CI**: setiap push menjalankan ruff dan pytest.

---

## 14. Operasional

- **Menjalankan API**: `uvicorn api.app:app --app-dir backend/src --port 8000` (detail di `docs/runbook.md`). Saat start, server selalu membangun ulang hasil pemeriksaan dari berkas data sebelum melayani.
- **Pemeriksaan berkala**: jalankan ulang `jobs/export_snapshot.py` atas berkas data. `jobs/daily_ingest.py` (penarikan API HUBNET) hanya dipakai bila nanti diputuskan memakai API; dijadwalkan lewat Windows Task Scheduler pada saat itu.
- **Pemeriksaan ulang rentang waktu**: `jobs/backfill.py`.
- **Cadangan**: salin folder `backend/results/` (berkas JSON hasil pemeriksaan).
- **Log**: saat ini keluaran konsol uvicorn (termasuk ringkasan run saat startup); folder `backend/logs/` baru disiapkan di `.gitignore` bila nanti dipakai.
- **Kredensial**: kredensial HUBNET hanya berada di `.env`, tidak pernah masuk repositori.

---

## 15. Rencana Migrasi ke Monorepo

Repositori yang dipakai adalah repositori `data-checker-airline` yang sudah ada. Riwayat commit dipertahankan.

1. Pindahkan berkas frontend ke folder `frontend/` memakai `git mv` agar riwayat terjaga.
2. Tambahkan folder `backend/`, `docs/`, dan `analysis/` sesuai struktur bagian 5.
3. Salin dokumen desain ini ke `docs/design.md`.
4. Buat `.gitignore` untuk `data/`, hasil generate, `.env`, dan cache.
5. Pindahkan berkas analisis dari ruang kerja (di luar repositori) ke `analysis/`.
6. Berkas PHP yang ada dibiarkan; keputusan dihapus atau tidak ditunda.
7. Commit restrukturisasi, lalu jalankan CI pertama.

---

## 16. Keputusan yang Masih Terbuka

1. Manajemen dependensi: `requirements.txt` (usulan awal) atau `pyproject.toml`.
2. Ambang batas label kategori gauge (misalnya Baik, Cukup, Sedang, Rendah); rumus Skor sudah tetap: rata-rata 4 metrik (bagian 11.1). Ambang yang sudah dipakai: 0-10 Sangat Rendah, 10-30 Rendah, 30-85 Sedang, 85-100 Tinggi (batas atas tidak termasuk), dan zona warna busur gauge memakai ambang yang sama: merah 0-30, amber 30-85, hijau 85-100.
3. Penjadwalan: di dalam aplikasi atau lewat Task Scheduler (usulan awal: Task Scheduler).
4. Kebijakan penanganan temuan yang tidak dapat diperbaiki sendiri, misalnya kasus penumpang melebihi kursi: dibahas dengan Pusdatin.
5. Sumber data jangka lanjut: tetap berkas ekspor JSON atau menarik langsung dari API HUBNET (menunggu keputusan dan kredensial; boleh dipakai atau tidak).
