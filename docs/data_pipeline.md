# Pipeline Data Pemeriksaan

Dokumen ini menjelaskan pola kerja data pada sistem HUBNET Data Checker Airline: bagaimana data masuk, diolah, disimpan, hingga disajikan pada dasbor. Ditulis sebagai rujukan formal untuk anggota tim baru dan pengembang yang melanjutkan sistem. Sumber kebenaran prinsip sistem tetap pada `design.md`; dokumen ini memperinci satu bagian penting di dalamnya, yaitu alur datanya.

## 1. Gambar Umum

Sistem memakai pola **batch E T L**:

- **E (Extract) / pengambilan**: membaca sumber data mentah dan menyiapkan tabel kerja.
- **T (Transform) / pengolahan**: menjalankan seluruh pemeriksaan kualitas atas tabel kerja.
- **L (Load) / penyimpanan**: menulis hasil pemeriksaan ke berkas JSON hasil.

Empat sifat yang membedakannya dari ETL buku teks:

1. **Tanpa gudang data dan tanpa basis data.** Hasil disimpan sebagai berkas JSON di `backend/results/`.
2. **Satu arah.** Data mentah tidak pernah ditulis, diubah, atau dihapus oleh sistem; sistem hanya membaca.
3. **Batch, bukan real time.** Seluruh rekaman dibangun ulang setiap kali pemeriksaan dijalankan; saat ini tidak ada pemrosesan inkremental.
4. **Satu proses pekerja.** Pemeriksaan berjalan di dalam proses API; permintaan pemeriksaan ketika masih berjalan ditolak dengan HTTP 409.

Rangkaian lengkapnya:

```text
SUMBER                       TAHAP T (olah)                    TAHAP L (simpan)           PENYAJI
ekspor JSON HUBNET      ->   check_service:                ->   storage:               FastAPI (api/app.py)
(ingest/file_loader.py)      spec_rules, labels,                results/latest.json    membaca results/
atau                         scorecard, findings,               + runs/run-*.json      dan melayani dasbor;
HUBNET API                   insights                           + snapshot             frontend API-first
(siap, belum aktif)          (kemajuan per fase)                dashboard-data.js      dengan fallback snapshot
```

## 2. Tahap E: Pengambilan

- **`backend/src/ingest/file_loader.py`** adalah sumber yang aktif saat ini. Yang dilakukannya: membaca berkas ekspor JSON HUBNET, mengganti nama field dari ejaan lama ke ejaan spesifikasi (`PASSANGER` menjadi `PASSENGER`, `PASSANGER_SEAT` menjadi `PASSENGER_SEAT`, `details` menjadi `PASSENGER_DETAIL`), mengonversi kolom numerik, dan menguraikan `FLT_DATE`. Lokasi berkas diatur oleh `DATA_FILE` (variabel lingkungan atau isi `backend/.env`). Berkas sumber sendiri gitignored dan tidak pernah disunting oleh sistem.
- **`backend/src/ingest/hubnet_client.py`** adalah alternatif yang siap pakai namun belum diaktifkan: menarik data per tanggal dengan `POST /nle-udara/get-data-pax-airlines` sesuai bagian 3.4 pedoman integrasi v7.1 (Basic Auth, paginasi `page` dan `per_page` maksimum 100, `FLT_DATE` wajib). Status: menunggu kredensial di `backend/.env`, dan menunggu konfirmasi bahwa respons `get-data-pax-airlines` benar-benar memuat `PASSENGER_DETAIL` sebelum dipercaya sebagai sumber.

## 3. Tahap T: Pengolahan

Orkestratornya adalah `backend/src/services/check_service.py` (fungsi `run_check`): satu kali pemeriksaan berjalan berurutan dengan kemajuan yang dilaporkan nyata per fase ke `RUN_STATE` dan dapat dibaca lewat `GET /api/runs/status`. Angka persen hanya bergerak saat satu tahap benar-benar selesai: memuat 0, aturan 15, label 45, skor 55, temuan 70, insight 85, simpan 90, selesai 100. Isi tiap tahap:

1. **Memuat (0)**: berkas ekspor dibaca penuh (tahap E di atas).
2. **Aturan spesifikasi (15)**: `domain/spec_rules.py` menghasilkan flag per aturan untuk setiap rekaman: field wajib kosong, format `AIRCRAFT_HOUR`, `NATIONALITY` bukan ISO 3166-1 Alpha-2, nilai mustahil (`DISTANCE == 0`, `PCF <= 0`), jumlah penumpang per kebangsaan, dan lainnya.
3. **Pelabelan (45)**: `domain/labels.py` menghitung DUA penanda mutu tiap rekaman sesuai taksonomi pada `design.md` bagian 7: penanda **Kelengkapan** (Lengkap atau Tidak Lengkap) dan penanda **Isi** (Valid, Tidak Sesuai, atau Warning); **Duplikat** (kunci penerbangan muncul lebih dari satu kali) dihitung terpisah dan tidak masuk penanda mana pun.
4. **Skor dan tren (55)**: `domain/scorecard.py` menghitung 4 metrik Rincian Skor (Kelengkapan, Validitas, Konsistensi, Keunikan), Skor Kualitas Data (rata-rata sama berat dari 4 metrik), tabel mutu per maskapai, dan deret harian (gabungan serta per maskapai).
5. **Temuan (70)**: `domain/findings.py`, fungsi `build()` dan `build_valid()`, mengubah rekaman berlabel menjadi baris siap tampil. Setiap baris membawa **seluruh masalahnya** (`problems` dan `flags`) yang ditulis setara tanpa peringkat; status baris adalah kelas taksonomi, bukan hasil penilaian kepentingan. Rekaman Valid dikumpulkan terpisah sebagai `valid_rows` untuk tab Valid di Detail Temuan.
6. **Insight (85)**: `domain/insights.py` menyusun kalimat ringkasan tingkat run. Saat ini teks kesimpulan pada dasbor dihitung ulang di peramban dari tampilan aktif dan tidak memakai modul ini; modul tetap dipelihara untuk kelengkapan hasil run.
7. **Simpan (90)** dan **selesai (100)**: lanjut ke Tahap L.

Bila satu tahap gagal, pemeriksaan berhenti dengan pesan yang jelas, hasil lama tetap tersaji, dan bar kemajuan kembali ke 0%.

## 4. Tahap L: Penyimpanan

`backend/src/storage.py` (`save_result`) menulis:

- **`backend/results/latest.json`**: hasil pemeriksaan terkini secara lengkap (kpis, metrik, deret harian, scorecard, daftar temuan penuh, daftar baris valid, insight). Berkas inilah yang dibaca API untuk menghalaman Detail Temuan dengan `total` yang sebenarnya.
- **`backend/results/runs/run-<waktu>.json`**: arsip per pemeriksaan yang menyimpan sampel ringan (paling banyak N baris per maskapai) supaya folder arsip tidak menggembung.
- Seluruh folder `backend/results/` gitignored; cadangan cukup dengan menyalin folder tersebut (lihat `runbook.md`).

Selanjutnya `backend/src/export/dashboard_data.py` menulis **snapshot** `frontend/assets/js/dashboard-data.js` (`window.DASHBOARD_DATA`): hasil ringkas untuk dasbor. Snapshot ini di-commit dengan sengaja supaya klon baru tetap menampilkan data nyata tanpa menjalankan backend. Jika data sumber berubah, snapshot dibuat ulang dengan `python backend/jobs/export_snapshot.py`, dan tidak pernah disunting manual. Sejak rilis taksonomi, keluarannya deterministik (murni fungsi isi data: stempel waktu dari isi rekaman, urutan dengan `id` sebagai kunci sekunder, ditulis hanya bila berubah, LF eksplisit) dan membawa `meta.schema`.

## 5. Penyajian Hasil

- **`backend/src/api/app.py`** melayani satu URL: endpoint `/api/kpis`, `/api/metrics`, `/api/trends`, `/api/daily`, `/api/findings`, `/api/scorecard`, `/api/insights`, `POST /api/runs` (sumber selain `file` dijawab HTTP 400; pemeriksaan ganda dijawab HTTP 409), `GET /api/runs/status`, ditambah frontend statis di `/`.
- **`backend/src/services/report_service.py`** membaca `latest.json` dengan cache memori berkunci mtime: pembacaan berkas diulang hanya bila berkasnya berubah, sehingga klik halaman temuan tetap ringan.
- **Frontend** bekerja API-first lewat `app.js`: memakai endpoint hidup bila tersedia, dan otomatis jatuh ke snapshot bila server tidak merespons.

## 6. Pemicu Pemeriksaan

1. **Tombol "Jalankan Pengecekan"** pada dasbor: memanggil `POST /api/runs`, menampilkan persentase nyata sesuai `GET /api/runs/status`, dan memperbarui papan hanya setelah pemeriksaan benar-benar selesai.
2. **Terminal**: `python backend/jobs/export_snapshot.py` menjalankan pemeriksaan penuh, menulis snapshot, dan mencetak ringkasan angka ke layar.
3. **Server start**: FastAPI menjalankan satu pemeriksaan penuh pada lifespan sebelum melayani; tanpa data sumber, server menolak berjalan dengan pesan yang jelas.
4. **Tersedia namun menunggu keputusan**: `backend/jobs/daily_ingest.py` (pemeriksaan dari API HUBNET per tanggal) dan `backend/jobs/backfill.py` (pemeriksaan ulang rentang tanggal dari berkas ekspor). Penjadwalan otomatis (di dalam aplikasi atau Windows Task Scheduler) masih keputusan terbuka.

## 7. Ciri Kerja dan Batas Saat Ini

- Satu pemeriksaan membangun ulang seluruh hasil dari seluruh berkas sumber; tidak ada perhitungan parsial.
- Satu proses pekerja; HTTP 409 melindungi dari pemeriksaan ganda.
- Hasil disimpan sebagai JSON, bukan basis data.
- Tidak ada antrian pekerjaan maupun retensi berlapis. Lapisan kesegaran sumber sudah berjalan untuk sumber berkas: startup server melewati build bila `latest.json` ada, skema cocok, dan catatan berkas sumber (mtime + ukuran) tidak berubah; probe HUBNET menyusul saat sumber API aktif.

## 8. Catatan Kesiapan Naik Skala

Daftar ini sengaja ringkas: rujukan arah, bukan rencana eksekusi. Bila volume data atau frekuensi pemeriksaan naik, pertimbangkan:

1. **Pindah sumber ke penarikan harian** lewat `daily_ingest`: satu tanggal penerbangan per penarikan (`FLT_DATE`), sehingga tidak perlu memuat seluruh ekspor setiap pemeriksaan. Prasyaratnya kredensial di `backend/.env` dan konfirmasi bahwa GET memuat `PASSENGER_DETAIL`.
2. **Gabungkan hasil per tanggal** menjadi ringkasan tren, sehingga beban pemeriksaan harian sebanding dengan data hari itu saja, bukan seluruh periode.
3. **Pasang retensi arsip `runs/`** (simpan arsip berapa lama, kapan pembersihan) bila frekuensi pemeriksaan dipercepat.
4. **Pisahkan proses pekerja pemeriksaan dari proses API** bila pemeriksaan perlu berjalan tanpa berbagi proses dengan penyajian dasbor.
5. **Tambah lapisan kesegaran sumber**: bagian berkas sudah jalan (penjaga startup memakai mtime + ukuran; stempel isi data tersimpan di hasil); bagian probe HUBNET menyusul saat sumber API aktif.

## 9. Batas

Alur ini satu arah: E, T, L, lalu penyajian. Sistem tidak pernah menulis balik ke sumber data, dan snapshot dasbor adalah artefak yang dihasilkan ulang lewat skrip, bukan hasil suntingan tangan.
