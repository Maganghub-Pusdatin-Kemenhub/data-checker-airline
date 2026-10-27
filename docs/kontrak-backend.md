# Kontrak antarbagian backend

**Status snapshot: 27 Oktober 2026.** Dokumen ini menjelaskan batas komponen yang berjalan pada jalur HTTP bulanan → ETL → MySQL → API. Ini menggantikan pembagian tugas awal Alief dan Saepul; kontrak HUBNET asli dan penempatan produksi masih terbuka. Panduan operasi ada di [runbook](runbook.md), arsitektur menyeluruh di [desain](design.md), dan urutan span di [katalog aksi ETL](etl-actions.md).

## Jalur bulanan

| Komponen | Masukan | Keluaran / jaminan |
|---|---|---|
| `backend/dev/fake_hubnet.py` | Mapping eksplisit `--month-file YYYY-MM=PATH` | Menyajikan byte sumber melalui HTTP. Tidak menormalkan, membersihkan, atau menghapus baris. |
| `ingest/hubnet_client.fetch_month(month)` | Bulan `date` dari worker | Satu respons HTTP lengkap sebagai daftar objek. Error HTTP, JSON tidak sah, bentuk salah, dan array kosong menggagalkan run. Tidak fallback ke pagination lama. |
| `ingest/file_loader.normalize(records)` | Respons array sumber | DataFrame dengan nama kolom dan kolom bantu numerik; nilai mentah tetap ada. Tanggal tidak terbaca menjadi `NaT`, tidak dibuang. |
| `pipeline.rows.build(frame, progress=None)` | DataFrame ternormalisasi dengan indeks unik | `CheckedRows(frame, flags, nationalities)`. Indeks mengaitkan rincian ke baris sumber. Fungsi tidak menyimpan data atau mengubah input pemanggil. |
| `pipeline.reports.build(checked, progress=None)` | `CheckedRows` | Laporan KPI, metrik dan hitungannya, harian, scorecard, temuan, insight, dan daftar Valid. Tidak membaca file atau MySQL. |
| `db.write` dan `worker.run(month, load_frame, source, connect)` | Bulan, pemuat frame, sumber, koneksi | Membuat run, mengunci worker, memvalidasi bulan, menulis semua tabel, dan menerbitkan satu versi secara utuh. |
| `db.read` | Bulan dan opsional `run_id` | Membaca bulan/run yang konsisten; menjalankan filter, hitungan, halaman, dan detail dalam SQL. Tidak membaca file JSON. |
| `api.app` | Parameter HTTP | Memvalidasi request dan meneruskan ke pembaca atau worker subprocess. Mengubah error domain/database menjadi status HTTP. |
| `frontend/assets/js/app.js` | API dan state bulan/run aktif | Menampilkan hasil satu versi; tidak berbicara langsung ke MySQL atau file sumber. |

## Bentuk pipeline pemeriksaan

```python
checked = rows.build(frame, progress)
report = reports.build(checked, progress)
write.publish(conn, run_id, checked, report)
```

Pipeline mempertahankan dua penanda per baris: Kelengkapan dan Isi. Flag format dan kewajaran disimpan terpisah walaupun label akhir Isi mengutamakan Tidak Sesuai. Metrik memiliki `passed` dan `eligible`; gabungan lintas hari/maskapai menjumlahkan hitungan sebelum menghitung persentase. Lihat [aturan pemeriksaan](requirements.md) untuk definisi normatif.

## Kunci penyimpanan dan publikasi

Skema memiliki tabel `runs`, `flights`, `flags`, `nationality_entries`, dan `summaries`. `flights` memakai primary key `(run_id,row_no)`; rincian flags dan kebangsaan memiliki foreign key ke baris tersebut. Dua baris sumber yang sama tetap dua bukti. `summaries` menyimpan cakupan global, maskapai, hari, dan hari-maskapai.

Untuk satu bulan, hanya satu run berstatus `published`; versi berhasil sebelumnya menjadi `superseded` dan tetap tersimpan. Worker memakai `GET_LOCK`. Publikasi menggunakan transaksi lengkap walaupun perintah insert dikelompokkan menjadi batch. Kesalahan sebelum commit tidak meninggalkan hasil parsial publik. Jika klien kehilangan koneksi ketika commit berlangsung, periksa `run_id` sebelum mengulang karena hasil commit belum diketahui.

## API yang digunakan frontend

| Rute | Kontrak ringkas |
|---|---|
| `GET /api/months` | Bulan yang sudah terbit dan bulan default. |
| `GET /api/overview?month=YYYY-MM` | Ringkasan awal, termasuk `run_id` yang mengikat permintaan selanjutnya. |
| `GET /api/findings?month=...&run_id=...` | Filter dan halaman ringkasan temuan. `view=technical` meminta satu halaman detail teknis. |
| `GET /api/flights/{row_no}?month=...&run_id=...` | Detail satu baris saat panel dibuka. |
| `GET /api/daily?month=...&run_id=...&airline=...` | Data harian untuk cakupan yang diminta. |
| `POST /api/runs?month=YYYY-MM` | Jalur uji/manual lokal; API memulai subprocess worker dan menunggu. Bukan otomatisasi operasi rutin sasaran. |
| `GET /api/runs/status?month=...` | Status proses dari MySQL. |

Endpoint baca kompatibilitas seperti `/api/kpis`, `/api/metrics`, `/api/trends`, `/api/scorecard`, dan `/api/insights` tetap tersedia. Respons dashboard tidak memakai fallback saat MySQL tidak tersedia. Tidak ada ORM; kueri dijalankan langsung dengan MySQL Connector/Python.

## Hal yang belum menjadi kontrak produksi

- Endpoint, autentikasi, respons, kelengkapan `PASSENGER_DETAIL`, dan aturan kirim ulang HUBNET asli.
- Bulan yang dipilih Windows Task Scheduler setiap lima menit; Scheduler belum dipasang.
- Lokasi dan jumlah mesin, OS produksi, alamat jaringan, perlindungan API, backup, retensi, kapasitas, dan SLA.
- Kebijakan agar dashboard memperbarui tampilan setelah run baru terbit tanpa tindakan pengguna.

Saat otomatisasi rutin disiapkan, Scheduler memanggil worker langsung. Dashboard hanya membaca hasil yang sudah terbit; ia tidak menjadi penjadwal pekerjaan produksi.
