# Kebutuhan: Aturan Pemeriksaan dan Pelabelan

Sumber acuan: Application Integration Guidelines for Airlines v7.1, bagian 3.2.

## Aturan Field

| Field | Aturan |
|---|---|
| FLT_NUMBER, FLT_DATE, ORI, DEST | wajib diisi |
| DISTANCE | wajib, numerik, satuan km |
| AIRCRAFT_HOUR | wajib, format `HH:MM` |
| PCF | wajib, rata-rata berat penumpang kg termasuk bagasi; default ICAO 100 |
| PASSENGER_SEAT, PASSENGER | wajib, numerik |
| NATIONALITY | wajib per baris detail, ISO 3166-1 Alpha-2 |
| PAX_NATIONALITY | wajib per baris detail, numerik |
| IS_INTERNATIONAL | opsional, nilai 1 atau 0 |

## Taksonomi Label (3,5 kelas)

| Label | Definisi | Pemicu |
|---|---|---|
| Invalid | nilai mustahil secara fisik | `PCF <= 0`; `DISTANCE == 0` |
| Warning | data tidak lengkap | field wajib kosong; jam rusak termasuk negatif; nationality bukan ISO2 |
| Valid | tidak termasuk kedua di atas | |
| Duplikat | kunci `FLT_NUMBER+FLT_DATE+ORI+DEST` muncul lebih dari sekali | dicatat terpisah dari diagram kelas |

Catatan: `PASSENGER > PASSENGER_SEAT` bukan Invalid (contoh pada spesifikasi sendiri, halaman 14). Invalid dan Warning dapat terjadi bersamaan pada satu record.
