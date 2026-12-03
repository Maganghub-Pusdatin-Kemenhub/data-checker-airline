// Nama maskapai untuk label di dashboard. Kunci = kode IATA pada data HUBNET
// (kolom airlines_id), nilai = nama yang ditampilkan.
//
// Nama dicek silang dengan daftar referensi `airlines dunia.dat` (kolom IATA).
// Sepuluh entri memakai nama lengkap dari daftar itu: AI, HO, JQ, JT, KL, MF,
// QG, SU, SV, TG. Kode lain sengaja tidak diikuti karena daftar itu masih
// memakai pemilik kode yang lama, sedangkan data ini memakai maskapai sekarang;
// buktinya dari rute pada data, misalnya ID (UPG-CGK, Batik Air), IL (DJJ-WMX,
// Trigana), IP (CGK-DPS, Pelita Air), JX (CGK-TPE, Starlux), KS (JOG-HLP,
// Flyjaya), TR (SIN-DPS, Scoot), VJ (SGN-DPS, VietJet), 8B (KUL-CGK, TransNusa).
//
// Berkas ini hanya kosmetik: nilainya tidak dipakai aturan pemeriksaan, skor,
// atau filter. Filter tetap memakai kode, jadi menambah atau mengubah nama tidak
// mengubah hasil apa pun. Kode yang belum ada di peta ditampilkan apa adanya
// supaya kode baru dari sumber tidak hilang dari daftar.
//
// 8G = Aero Dili (Timor-Leste), sesuai rute DIL-DPS pada data. Kode ini tidak
// ada di daftar referensi, jadi namanya tidak diambil dari sana.
(function () {
  const NAMA = {
    '3U': 'Sichuan Airlines',
    '5J': 'Cebu Pacific',
    '7C': 'Jeju Air',
    '8B': 'TransNusa',
    '8G': 'Aero Dili',
    AI: 'Air India Limited',
    AK: 'AirAsia',
    BI: 'Royal Brunei Airlines',
    BR: 'EVA Air',
    BX: 'Air Busan',
    CA: 'Air China',
    CI: 'China Airlines',
    CX: 'Cathay Pacific',
    CZ: 'China Southern Airlines',
    EK: 'Emirates',
    ET: 'Ethiopian Airlines',
    EY: 'Etihad Airways',
    FD: 'Thai AirAsia',
    FY: 'Firefly',
    GA: 'Garuda Indonesia',
    HO: 'Juneyao Airlines',
    HU: 'Hainan Airlines',
    HX: 'Hong Kong Airlines',
    ID: 'Batik Air',
    IL: 'Trigana Air',
    IN: 'Nam Air',
    IP: 'Pelita Air',
    IU: 'Super Air Jet',
    IW: 'Wings Air',
    JL: 'Japan Airlines',
    JQ: 'Jetstar Airways',
    JT: 'Lion Mentari Airlines',
    JX: 'Starlux Airlines',
    KE: 'Korean Air',
    KL: 'KLM Royal Dutch Airlines',
    KS: 'Flyjaya',
    MF: 'Xiamen Airlines',
    MH: 'Malaysia Airlines',
    MS: 'EgyptAir',
    MU: 'China Eastern Airlines',
    NH: 'All Nippon Airways',
    NZ: 'Air New Zealand',
    OD: 'Batik Air Malaysia',
    OZ: 'Asiana Airlines',
    PR: 'Philippine Airlines',
    QF: 'Qantas',
    QG: 'Citilink Indonesia',
    QR: 'Qatar Airways',
    QZ: 'Indonesia AirAsia',
    SC: 'Shandong Airlines',
    SJ: 'Sriwijaya Air',
    SL: 'Thai Lion Air',
    SQ: 'Singapore Airlines',
    SU: 'Aeroflot Russian Airlines',
    SV: 'Saudi Arabian Airlines',
    TG: 'Thai Airways International',
    TK: 'Turkish Airlines',
    TR: 'Scoot',
    TW: "T'way Air",
    UL: 'SriLankan Airlines',
    VA: 'Virgin Australia',
    VJ: 'VietJet Air',
    VN: 'Vietnam Airlines',
    WY: 'Oman Air'
  };

  window.AIRLINE_NAMES = Object.freeze(NAMA);

  // "Garuda Indonesia (GA)"; kode tanpa nama tetap tampil sebagai "8G".
  window.airlineLabel = function airlineLabel(code) {
    const kode = String(code == null ? '' : code).trim();
    if (!kode) return '';
    const nama = NAMA[kode.toUpperCase()];
    return nama ? `${nama} (${kode})` : kode;
  };
})();
