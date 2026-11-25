# Aturan Pemeriksaan dan Pelabelan

Dokumen ini menjadi satu-satunya rujukan definisi penanda, metrik, dan rumus skor. Setiap rekaman memiliki penanda Kelengkapan dan Isi; duplikat dihitung terpisah. Istilah Valid, Tidak Sesuai, Warning, dan Tidak Dinilai mengikuti definisi di bawah, bukan penilaian bebas pembaca.

Sumber aturan resmi adalah *Application Integration Guidelines for Airlines Version 7.1*, bagian 3.2 (Data Penumpang). Warning kewajaran dibedakan dari pelanggaran yang memang tertulis dalam pedoman. Aturan di bawah berlaku pada kode saat ini; rancangan sistem dan target operasi dicatat di [arsitektur C4](c4-arsitektur-target.md), dan cara memverifikasi aturan ada di [panduan verifikasi backend](../backend/README.md#verification).

## Field dan aturan tertulis

| Field | Aturan |
|---|---|
| `FLT_NUMBER`, `FLT_DATE`, `ORI`, `DEST` | Wajib terisi. |
| `DISTANCE` | Wajib dan numerik; satuan km. Tidak ditetapkan batas minimum positif dalam pedoman. |
| `AIRCRAFT_HOUR` | Wajib dan berformat `HH:MM`. |
| `PCF` | Wajib dan numerik; berat rata-rata penumpang dalam kg termasuk bagasi. Default ICAO yang disebut pedoman adalah 100 kg. |
| `PASSENGER_SEAT`, `PASSENGER` | Wajib dan numerik. |
| `NATIONALITY` | Wajib untuk setiap rincian kebangsaan; ISO 3166-1 Alpha-2. |
| `PAX_NATIONALITY` | Wajib untuk setiap rincian kebangsaan dan numerik. |
| `IS_INTERNATIONAL` | Opsional; nilai 1 atau 0. |

Nilai kosong ditandai Tidak Lengkap. Nilai numerik yang terisi tetapi bukan angka tetap dihitung terisi untuk dimensi Kelengkapan, lalu mendapat temuan kesesuaian format. Baris sumber tidak diperbaiki diam-diam.

## Dua penanda per penerbangan

Kelengkapan dan Isi adalah dimensi terpisah. Keduanya tidak boleh digabung menjadi satu kelas:

| Dimensi | Nilai | Definisi |
|---|---|---|
| Kelengkapan | **Lengkap** | Semua field wajib terisi. |
| Kelengkapan | **Tidak Lengkap** | Ada field wajib yang kosong. |
| Isi | **Tidak Sesuai** | Ada pelanggaran aturan tertulis yang sudah terbaca, seperti format field salah atau nilai numerik terisi bukan angka. |
| Isi | **Warning** | Baris lengkap dan lolos aturan tertulis, tetapi kena pemeriksaan kewajaran internal di bawah. |
| Isi | **Valid** | Baris lengkap, tanpa pelanggaran tertulis dan tanpa warning kewajaran. |
| Isi | **Tidak Dinilai** | Baris tidak lengkap dan tidak memiliki pelanggaran isi yang bisa dibaca. |

Jika satu baris sekaligus memiliki kesalahan format dan warning kewajaran, label isinya **Tidak Sesuai**, sementara kedua flag tetap dihitung dan disimpan. Verdict yang terbaca tidak disembunyikan hanya karena baris juga tidak lengkap. Penanda ini adalah klasifikasi mutu input, bukan keputusan sanksi atau klaim sertifikasi.

## Warning kewajaran

Flag `WARN_*` menandai hal yang dinilai tidak wajar oleh pemeriksa. Warning bukan batas yang tertulis di pedoman:

- PCF nol atau negatif.
- DISTANCE nol.
- PASSENGER melebihi PASSENGER_SEAT.
- Total rincian penumpang menurut kebangsaan tidak cocok dengan PASSENGER.
- Jumlah penumpang pada rincian kebangsaan bernilai negatif.

Keanehan ini dilaporkan untuk ditinjau. Kode tidak menyebutnya pelanggaran HUBNET kecuali dikonfirmasi sebagai aturan resmi.

## Flag dan hitungan

- `MISS_*`: field wajib kosong; berkontribusi pada Kelengkapan.
- `FORMAT_*`: aturan format/nilai tertulis dilanggar; berkontribusi pada Kesesuaian.
- `WARN_*`: pemeriksaan kewajaran di atas; berkontribusi pada Kewajaran.
- `INV_*` dan `HOUR_NEGATIVE` telah dipensiunkan dan bukan bagian taksonomi aktif.
- Duplikat dihitung terpisah dari kedua penanda. Kunci deteksinya adalah `FLT_NUMBER + FLT_DATE + ORI + DEST`.

## Metrik skor

Rincian Skor memuat empat metrik berbobot sama:

1. **Kelengkapan**: proporsi field wajib yang terisi.
2. **Kesesuaian**: proporsi pemeriksaan format tertulis yang lolos di antara rekaman yang dapat diperiksa.
3. **Kewajaran**: proporsi pemeriksaan kewajaran yang lolos di antara rekaman yang dapat diperiksa.
4. **Keunikan**: proporsi rekaman yang tidak ditandai duplikat.

Kesesuaian dan Kewajaran hanya memakai rekaman yang memiliki setidaknya satu input terkait untuk diperiksa. Subset kosong berarti nilai tidak tersedia, bukan nol atau 100. Setiap metrik menyimpan jumlah `passed` dan `eligible`. Saat menggabungkan hari atau maskapai, jumlah itu dijumlahkan dahulu, baru persentasenya dihitung. Pembulatan memakai half-to-even sesuai perilaku Pandas. Skor kualitas adalah rata-rata empat persentase yang tersedia dengan bobot sama; bila suatu metrik tidak tersedia, ia tidak menyumbang persentase. Kebutuhan cakupan minimum untuk skor gabungan masih menjadi keputusan terbuka.

## Cakupan bukti

Lolos tes berarti implementasi sesuai perilaku yang diuji; itu bukan bukti bahwa warning merupakan aturan resmi, seluruh kontrak HUBNET sudah diketahui, atau sistem layak untuk kapasitas produksi. Arsitektur penyimpanan, API, dan batas pengujian dijelaskan di [arsitektur C4](c4-arsitektur-target.md) dan [panduan verifikasi backend](../backend/README.md#verification).
