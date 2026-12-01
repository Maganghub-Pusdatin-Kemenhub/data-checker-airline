// Dashboard data comes only from the API backed by MySQL.
const API_BASE = (document.querySelector('meta[name="api-base-url"]')?.content || '').trim().replace(/\/+$/, '');
const API_REQUEST_TIMEOUT_MS = readPositiveMeta('api-request-timeout-ms', 15000);
const RUN_SUBMIT_TIMEOUT_MS = readPositiveMeta('run-submit-timeout-ms', 35000);
const RUN_TIMEOUT_MS = readPositiveMeta('run-timeout-ms', 300000);
const RUN_POLL_INTERVAL_MS = readPositiveMeta('run-poll-interval-ms', 1000);
const DASHBOARD_BOOT_MS = performance.now();
const IS_AIRLINE_VIEW = document.body.hasAttribute('data-airline-view');
const PAGE_AIRLINE = IS_AIRLINE_VIEW ? airlineFromQuery(window.location.search) : null;
let D = null;
let activeMonth = null;
let simulationMode = false;
let pendingRun = null;
let activeDates = { start: null, end: null };
let overviewToken = 0;
let scopeToken = 0;
const activeRequests = new Map();

function airlineFromQuery(search) {
  const codes = new URLSearchParams(search).getAll('airline');
  if (codes.length !== 1) return null;
  const code = codes[0].trim();
  return code && code.toLowerCase() !== 'semua maskapai' ? codes[0] : null;
}

function readPositiveMeta(name, fallback) {
  const raw = document.querySelector(`meta[name="${name}"]`)?.content;
  const value = Number(raw);
  return Number.isFinite(value) && value > 0 ? value : fallback;
}

function setSimulationMode(enabled) {
  simulationMode = !IS_AIRLINE_VIEW && enabled === true;
  const control = document.getElementById('runCheckControl');
  if (control) control.classList.toggle('hidden', !simulationMode);
}

function setRunButtonLabel(text) {
  const label = document.querySelector('#runCheck span');
  if (label) label.textContent = text;
}
function versionQuery() {
  return new URLSearchParams({ month: activeMonth, run_id: D.meta.run_id });
}
function monthBounds(month) {
  const [year, number] = month.split('-').map(Number);
  const last = new Date(year, number, 0).getDate();
  return { start: month + '-01', end: month + '-' + String(last).padStart(2, '0') };
}

const chartFont = {
  family: 'Poppins',
  size: 11
};

const commonGrid = {
  color: 'rgba(24,59,104,.12)',
  drawBorder: false
};

const fmt = (n) => Number(n).toLocaleString('en-US');
const pct = (n) => `${Number(n).toLocaleString('en-US', { maximumFractionDigits: 1 })}%`;

function formatRate(percent) {
  if (!Number.isFinite(percent)) return '-';
  if (percent > 0 && percent < 0.01) return '<0,01%';
  if (percent > 0 && percent < 0.1) {
    return `${percent.toLocaleString('id-ID', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}%`;
  }
  return pct(percent);
}

const formatRateHtml = (percent) => formatRate(percent).replace('<', '&lt;');
const BULAN_SINGKAT = ['', 'Jan', 'Feb', 'Mar', 'Apr', 'Mei', 'Jun', 'Jul', 'Agu', 'Sep', 'Okt', 'Nov', 'Des'];

// Label nilai di atas batang (plugin kecil, tanpa pustaka tambahan)
const barValueLabels = {
  id: 'barValueLabels',
  afterDatasetsDraw(chart) {
    const { ctx } = chart;
    chart.data.datasets.forEach((ds, di) => {
      chart.getDatasetMeta(di).data.forEach((bar, i) => {
        const v = ds.data[i];
        if (v === null || v === undefined || Number.isNaN(v)) return;
        ctx.save();
        ctx.fillStyle = '#26364a';
        ctx.font = 'bold 11px Poppins, sans-serif';
        ctx.textAlign = 'center';
        ctx.fillText(pct(v), bar.x, bar.y - 6);
        ctx.restore();
      });
    });
  }
};

function setText(id, txt) {
  const el = document.getElementById(id);
  if (el) el.textContent = txt;
}

function getGrain() {
  return appliedPeriod;
}

// Rentang tanggal sesuai grain: Hari = tanggal mulai saja,
// Mingguan = mulai..min(akhir, mulai+6), Bulan = mulai..akhir
function windowRange() {
  const grain = getGrain();
  const start = activeDates.start;
  let end = activeDates.end;
  if (grain === 'Hari') {
    end = start;
  } else if (grain === 'Mingguan' && start) {
    const d = new Date(start + 'T00:00:00');
    d.setDate(d.getDate() + 6);
    // Format dari komponen tanggal lokal: toISOString (UTC) menggeser tengah
    // malam WIB mundur sehari, jadi jendela mingguan kurang 1 hari.
    const p = (n) => String(n).padStart(2, '0');
    const hi = `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`;
    end = end && end < hi ? end : hi;
  }
  return { start, end };
}

function windowRows() {
  const { rows: pool } = scopedDaily();
  if (!pool.length) return [];
  const { start, end } = windowRange();
  return [...pool]
    .sort((a, b) => a.tanggal.localeCompare(b.tanggal))
    .filter(r => (!start || r.tanggal >= start) && (!end || r.tanggal <= end));
}

const METRIC_KEYS = ['kelengkapan', 'kesesuaian', 'kewajaran', 'keunikan'];

function sumMetricCounts(rows) {
  return Object.fromEntries(METRIC_KEYS.map((key) => {
    let passed = 0, eligible = 0;
    for (const row of rows) {
      const count = row.metric_counts?.[key];
      if (!count || !Number.isFinite(Number(count.passed)) || !Number.isFinite(Number(count.eligible))) {
        return [key, null];
      }
      passed += Number(count.passed);
      eligible += Number(count.eligible);
    }
    return [key, { passed, eligible }];
  }));
}

function roundMetricRatio(numerator, denominator) {
  const quotient = Math.floor(numerator / denominator);
  const remainder = numerator % denominator;
  return quotient + (remainder * 2 > denominator || (remainder * 2 === denominator && quotient % 2) ? 1 : 0);
}

function metricPercent(count) {
  return count && Number(count.eligible) > 0
    ? roundMetricRatio(Number(count.passed) * 1000, Number(count.eligible)) / 10
    : null;
}

function metricsFromCounts(metricCounts) {
  const metrics = Object.fromEntries(METRIC_KEYS.map((key) => [key, metricPercent(metricCounts[key])]));
  const available = Object.values(metrics).filter(value => value !== null);
  metrics.skor = available.length
    ? roundMetricRatio(available.reduce((sum, value) => sum + Math.round(value * 10), 0), available.length) / 10
    : null;
  metrics.metric_counts = metricCounts;
  return metrics;
}

function hasMetricCounts(metricCounts) {
  return METRIC_KEYS.every((key) => metricCounts?.[key]
    && Number.isFinite(Number(metricCounts[key].passed))
    && Number.isFinite(Number(metricCounts[key].eligible)));
}

// Tampilan terfilter: KPI/metrik dari ringkasan harian pada rentang terpilih,
function windowView() {
  const scope = scopedDaily();
  const rows = windowRows();
  if (!rows.length) return null;

  const flightDays = scope.rows.filter(r => Number(r.total) > 0).length;
  const fullRange = rows.length === flightDays;
  const metric_counts = sumMetricCounts(rows);
  if (!scope.scoped && fullRange) {
    if (hasMetricCounts(D.metrics?.metric_counts)) return D;
    return { ...D, metrics: metricsFromCounts(metric_counts), daily: rows };
  }
  if (scope.scoped && fullRange) {
    const sum = (k) => rows.reduce((s, r) => s + (Number(r[k]) || 0), 0);
    const total = sum('total'), dup = sum('duplikat');
    return {
      kpis: {
        total, base: Math.max(0, total - dup), pax: sum('pax'),
        lengkap: sum('lengkap'), tidak_lengkap: sum('tidak_lengkap'),
        valid: sum('valid'), tidak_sesuai: sum('tidak_sesuai'),
        warning: sum('warning'), duplikat: dup,
        metric_counts,
        periode: 'seluruh periode'
      },
      metrics: metricsFromCounts(metric_counts),
      daily: rows
    };
  }
  const sum = (k) => rows.reduce((s, r) => s + (Number(r[k]) || 0), 0);
  const total = sum('total'), pax = sum('pax');
  const lengkap = sum('lengkap'), tidakLengkap = sum('tidak_lengkap');
  const valid = sum('valid'), tidakSesuai = sum('tidak_sesuai'), warning = sum('warning');
  const dup = sum('duplikat');
  const base = Math.max(0, total - dup);
  const metrics = metricsFromCounts(metric_counts);
  return {
    kpis: {
      total, base, pax, lengkap, tidak_lengkap: tidakLengkap,
      valid, tidak_sesuai: tidakSesuai, warning, duplikat: dup,
      metric_counts,
      periode: `${rows[0].tanggal} s.d. ${rows[rows.length - 1].tanggal}`
    },
    metrics,
    daily: rows
  };
}

let SCOPE_KPIS = null;

function renderKpis(k = D?.kpis) {
  if (!k) return;
  SCOPE_KPIS = k;
  const basis = Math.max(1, k.base);
  setText('kpiTotal', fmt(k.total));
  setText('kpiLengkap', fmt(k.lengkap));
  setText('kpiLengkapPct', `${pct(k.lengkap / basis * 100)} dari data unik`);
  setText('kpiValid', fmt(k.valid));
  setText('kpiValidPct', `${pct(k.valid / basis * 100)} dari data unik`);
  setText('kpiWarning', fmt(k.warning));
  setText('kpiWarningPct', `${formatRate(k.warning / basis * 100)} dari data unik`);
  setText('kpiDup', fmt(k.duplikat));
  setText('kpiDupPct', k.total > 0 ? `${formatRate(k.duplikat / k.total * 100)} dari total` : '');
}

// Label tier gauge (sementara, bisa berubah): batas atas tidak termasuk;
// nilai di batas masuk ke tier di atasnya. Zona warna gauge memakai ambang yang
// sama, jadi warna dan teks tidak bisa berbeda pendapat.
function bandLabel(v) {
  if (v < 10) return 'Sangat Rendah';
  if (v < 30) return 'Rendah';
  if (v < 85) return 'Sedang';
  return 'Tinggi';
}

function bandColor(v) {
  if (v < 30) return 'var(--gauge-bad)';
  if (v < 85) return 'var(--gauge-mid)';
  return 'var(--gauge-good)';
}

function renderGauge(m = D?.metrics) {
  if (!m || m.skor === undefined || m.skor === null) {
    setText('gaugeValue', '-');
    setText('gaugeLabel', 'Jalankan ulang pengecekan');
    const pointer = document.getElementById('gaugePointer');
    if (pointer) pointer.style.transform = 'rotate(-90deg)';
    return;
  }
  const v = m.skor;
  setText('gaugeValue', `${v.toFixed(1)}%`);
  const label = document.getElementById('gaugeLabel');
  if (label) {
    label.textContent = bandLabel(v);
    label.style.color = bandColor(v);
  }
  const deg = v / 100 * 180 - 90;
  const pointer = document.getElementById('gaugePointer');
  if (pointer) pointer.style.transform = `rotate(${deg.toFixed(1)}deg)`;
}

function renderScoreRows(m = D?.metrics) {
  if (!m) return;
  document.querySelectorAll('.score-row').forEach(row => {
    const v = m[row.dataset.metric];
    const bar = row.querySelector('.score-line i');
    const b = row.querySelector('b');
    // null = metrik tidak terdefinisi (mis. tanpa rincian kebangsaan):
    // tampilkan "-", bukan batang kosong dari nilai lama.
    if (v === undefined || v === null) {
      if (bar) bar.style.width = '0%';
      if (b) b.textContent = '-';
    } else {
      if (bar) bar.style.width = `${Math.max(2, Math.min(100, v))}%`;
      if (b) b.textContent = `${v}%`;
    }
  });
  // Tampilkan pembilang dan penyebut yang benar-benar membentuk metrik.
  const label = {
    kelengkapan: ['Isian wajib terisi', 'data unik'],
    kesesuaian: ['Format sesuai aturan', 'data diperiksa'],
    kewajaran: ['Angka masuk akal', 'data diperiksa'],
    keunikan: ['Tidak tercatat ganda', 'total data']
  };
  METRIC_KEYS.forEach((key) => {
    const count = m.metric_counts?.[key];
    const [judul, satuan] = label[key];
    const text = !count
      ? 'Hitungan metrik belum tersedia; jalankan ulang pengecekan.'
      : Number(count.eligible) === 0
        ? 'Tidak tersedia karena tidak ada rekaman yang dapat diperiksa.'
        : `${judul}: ${fmt(count.passed)} dari ${fmt(count.eligible)} ${satuan}`;
    setText(`info${key[0].toUpperCase()}${key.slice(1)}`, text);
  });
}

let charts = {};
const REDUCED_MOTION = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
const CHART_ANIM = REDUCED_MOTION ? { duration: 0 } : { duration: 200, easing: 'easeOutQuart' };

function renderCharts(rows = null) {
  const data = (rows ?? scopedDaily().rows).filter(r => Number(r.total) > 0);
  ['quality', 'harian', 'maskapai'].forEach(k => {
    if (charts[k]) { charts[k].destroy(); delete charts[k]; }
  });
  if (!data.length || !D) return;

  const labels = data.map(r => {
    const d = new Date(r.tanggal + 'T00:00:00');
    return `${d.getDate()} ${BULAN_SINGKAT[d.getMonth() + 1]}`;
  });
  const lengkapPct = data.map(r => metricPercent(r.metric_counts?.kelengkapan));
  const kesesuaianPct = data.map(r => metricPercent(r.metric_counts?.kesesuaian));
  const kewajaranPct = data.map(r => metricPercent(r.metric_counts?.kewajaran));
  const unikPct = data.map(r => metricPercent(r.metric_counts?.keunikan));

  charts.quality = new Chart(document.getElementById('qualityTrend'), {
    type: 'line',
    data: {
      labels,
      datasets: [
        { label: 'Kelengkapan Data', data: lengkapPct, borderColor: '#cf8c48', tension: .35, pointRadius: 0, borderWidth: 3,
          pointHitRadius: 48, pointHoverRadius: 4, pointHoverBorderWidth: 2, pointHoverBackgroundColor: '#fff', pointHoverBorderColor: '#cf8c48' },
        { label: 'Kesesuaian Data', data: kesesuaianPct, borderColor: '#39737a', tension: .35, pointRadius: 0, borderWidth: 3,
          pointHitRadius: 48, pointHoverRadius: 4, pointHoverBorderWidth: 2, pointHoverBackgroundColor: '#fff', pointHoverBorderColor: '#39737a' },
        { label: 'Kewajaran Data', data: kewajaranPct, borderColor: '#9c92a3', tension: .35, pointRadius: 0, borderWidth: 3,
          pointHitRadius: 48, pointHoverRadius: 4, pointHoverBorderWidth: 2, pointHoverBackgroundColor: '#fff', pointHoverBorderColor: '#9c92a3' },
        { label: 'Keunikan Data', data: unikPct, borderColor: '#1e152a', tension: .35, pointRadius: 0, borderWidth: 3,
          pointHitRadius: 48, pointHoverRadius: 4, pointHoverBorderWidth: 2, pointHoverBackgroundColor: '#fff', pointHoverBorderColor: '#1e152a' }
      ]
    },
    options: {
      responsive: true,
      animation: CHART_ANIM,
      interaction: { mode: 'index', intersect: false },
      hover: { mode: 'index', intersect: false },
      plugins: {
        legend: { display: false },
        tooltip: { callbacks: { label: (c) => `${c.dataset.label}: ${pct(c.parsed.y)}` } }
      },
      scales: {
        x: { grid: { display: false }, ticks: { color: '#52657a', font: chartFont, maxTicksLimit: 8 } },
        y: { suggestedMin: 40, suggestedMax: 100, ticks: { callback: v => pct(v), color: '#52657a', font: chartFont }, grid: commonGrid }
      }
    }
  });

  charts.harian = new Chart(document.getElementById('dailyTrend'), {
    type: 'line',
    data: {
      labels,
      datasets: [{
        label: 'Skor Kualitas',
        data: data.map(skorHari),
        borderColor: '#4f83b6',
        backgroundColor: 'rgba(79,131,182,.08)',
        fill: true,
        tension: .25,
        pointRadius: 0,
        borderWidth: 3,
        pointHitRadius: 48,
        pointHoverRadius: 4,
        pointHoverBorderWidth: 2,
        pointHoverBackgroundColor: '#fff',
        pointHoverBorderColor: '#4f83b6'
      }]
    },
    options: {
      responsive: true,
      animation: CHART_ANIM,
      plugins: {
        legend: { display: false },
        tooltip: { callbacks: { label: (c) => `Skor Kualitas: ${pct(c.parsed.y)}` } }
      },
      scales: {
        x: { grid: { display: false }, ticks: { maxTicksLimit: 5, color: '#64748b', font: chartFont } },
        y: { suggestedMin: 50, suggestedMax: 100, ticks: { callback: v => pct(v), color: '#64748b', font: chartFont }, grid: commonGrid }
      }
    }
  });

  // Peringkat maskapai: selalu dari run penuh terakhir, bukan irisan rentang
  const top5 = [...D.scorecard].sort((a, b) => b.skor - a.skor).slice(0, 5);
  if (document.getElementById('airlineVolume')) charts.maskapai = new Chart(document.getElementById('airlineVolume'), {
    type: 'bar',
    data: {
      labels: top5.map(a => a.airline),
      datasets: [{
        data: top5.map(a => a.skor),
        backgroundColor: ['#273c45', '#1c4a69', '#366b8b', '#6da1b2', '#95cae1'],
        borderRadius: 5,
        borderSkipped: false
      }]
    },
    options: {
      responsive: true,
      animation: CHART_ANIM,
      layout: { padding: { top: 18 } },
      plugins: {
        legend: { display: false },
        tooltip: { callbacks: { label: (c) => {
          const a = top5[c.dataIndex];
          const m = (v) => (v === null || v === undefined || Number.isNaN(v)) ? '-' : pct(v);
          return [
            `Skor ${m(a.skor)}`,
            `Kelengkapan ${m(a.kelengkapan)}`,
            `Kesesuaian ${m(a.kesesuaian)}`,
            `Kewajaran ${m(a.kewajaran)}`,
            `Keunikan ${m(a.keunikan)}`
          ];
        } } }
      },
      scales: {
        x: { grid: { display: false }, ticks: { color: '#64748b', font: { family: 'Poppins', size: 9 }, maxRotation: 40, minRotation: 40 } },
        y: {
          beginAtZero: true,
          max: 100,
          ticks: { stepSize: 20, color: '#64748b', font: chartFont, callback: (v) => pct(v) },
          grid: commonGrid
        }
      }
    },
    plugins: [barValueLabels]
  });
}

// Maskapai terpilih: gauge, rincian skor, KPI, dan tren ikut terpilih.
// Tanggal tetap berlaku di atasnya, jadi bersifat gabungan (maskapai x rentang).
function currentAirline() {
  return IS_AIRLINE_VIEW ? PAGE_AIRLINE : document.getElementById('airlineSelect')?.value || 'Semua Maskapai';
}

// Baris harian sesuai maskapai terpilih. Kegagalan memuatnya tidak boleh
// diam-diam menampilkan angka semua maskapai sebagai angka maskapai terpilih.
function scopedDaily() {
  const code = currentAirline();
  if (!code) return { rows: [], scoped: false, unavailable: false };
  if (code === 'Semua Maskapai') {
    return { rows: D?.daily || [], scoped: false, unavailable: false };
  }
  const rows = D?.daily_by_airline?.[code];
  if (rows && rows.length) return { rows, scoped: true, unavailable: false };
  return { rows: [], scoped: true, unavailable: Boolean(D) };
}

function renderScopeLabels() {
  const { scoped, unavailable } = scopedDaily();
  const code = currentAirline();
  const label = IS_AIRLINE_VIEW ? '' : 'Semua maskapai';
  setText('gaugeScope', scoped ? `Maskapai ${code}` : label);
  setText('scoreScope', scoped ? `maskapai ${code}` : label.toLowerCase());
  setText('kualitasScope', scoped ? `Maskapai ${code}` : label);
  setText('harianScope', scoped ? `Maskapai ${code}` : label);
  const note = document.getElementById('trendNote');
  if (note) {
    if (unavailable) {
      note.textContent = `Data tren harian maskapai ${code} belum bisa dimuat.`;
      note.classList.remove('hidden');
    } else {
      note.textContent = '';
      note.classList.add('hidden');
    }
  }
}

// --- Detail Temuan: satu halaman per tampilan, filter dan halaman di server ---
// Halaman diambil per permintaan, jadi daftar 7.926 temuan QG bisa dibaca
// berurutan tanpa pernah memuat semuanya ke halaman.
// Wording panel detail per temuan: kesimpulan pendek dari kode flag yang
// dibawa tiap baris; tanpa LLM, tanpa angka buatan.
const REKOMENDASI = {
  MISS_FLT_NUMBER: 'Lengkapi nomor penerbangan pada data sumber.',
  MISS_FLT_DATE: 'Lengkapi tanggal penerbangan pada data sumber.',
  MISS_ORI: 'Lengkapi kode bandara asal pada data sumber.',
  MISS_DEST: 'Lengkapi kode bandara tujuan pada data sumber.',
  MISS_DIST: 'Lengkapi kolom jarak penerbangan (DISTANCE) pada data sumber.',
  MISS_PCF: 'Lengkapi kolom bobot penumpang (PCF) pada data sumber.',
  MISS_HOUR: 'Lengkapi durasi penerbangan (AIRCRAFT_HOUR) dengan format HH:MM.',
  MISS_SEAT: 'Lengkapi jumlah kursi (PASSENGER_SEAT) pada data sumber.',
  MISS_PAX: 'Lengkapi jumlah penumpang (PASSENGER) pada data sumber.',
  MISS_DETAIL: 'Kirim rincian kebangsaan penumpang yang lengkap pada pengiriman berikutnya.',
  MISS_PAXNAT: 'Lengkapi jumlah penumpang per kebangsaan pada rincian pengiriman.',
  FORMAT_NAT: 'Ganti kode kebangsaan dengan kode ISO 3166-1 Alpha-2 yang sesuai.',
  FORMAT_HOUR: 'Perbaiki durasi penerbangan menjadi format HH:MM.',
  FORMAT_NUM_DIST: 'Perbaiki jarak penerbangan; isi dengan angka, bukan teks.',
  FORMAT_NUM_PCF: 'Perbaiki bobot penumpang (PCF); isi dengan angka, bukan teks.',
  FORMAT_NUM_SEAT: 'Perbaiki jumlah kursi; isi dengan angka, bukan teks.',
  FORMAT_NUM_PAX: 'Perbaiki jumlah penumpang; isi dengan angka, bukan teks.',
  FORMAT_NUM_PAXNAT: 'Perbaiki jumlah penumpang per kebangsaan; isi dengan angka, bukan teks.',
  WARN_PCF_ZERO: 'Periksa bobot rata-rata penumpang pada sumber data; nilai 0 atau negatif tidak wajar.',
  WARN_DIST_ZERO: 'Periksa jarak penerbangan pada sumber data; jarak 0 km tidak wajar.',
  WARN_PAX_OVER_SEAT: 'Cocokkan jumlah penumpang dengan kapasitas kursi pada sumber data.',
  WARN_SUM_MISMATCH: 'Cocokkan jumlah penumpang per kebangsaan dengan total penumpang pada data sumber.',
  WARN_PAXNAT_NEG: 'Periksa jumlah penumpang per kebangsaan; nilai negatif tidak wajar.'
};
const REKOMENDASI_ISI = {
  'Tidak Sesuai': 'Perbaiki isi yang ditandai agar sesuai aturan tertulis, lalu kirim ulang.',
  Warning: 'Konfirmasi atau perbaiki isi yang tidak wajar, lalu kirim ulang.',
  'Tidak Dinilai': 'Lengkapi field yang kosong terlebih dahulu; pemeriksaan isi menyusul setelah data lengkap.',
  Valid: 'Tidak ada tindakan yang diperlukan.'
};
const IKON_PANEL = {
  'Tidak Sesuai': 'bg-sky-100 text-sky-700',
  Warning: 'bg-amber-100 text-amber-600',
  'Tidak Dinilai': 'bg-slate-100 text-slate-500',
  Valid: 'bg-green-100 text-green-600'
};

// --- Rincian Teknis: nilai kiriman apa adanya, kode aturan, kiriman ganda ---
// Lapisan lanjutan di dalam panel (tertutup secara bawaan) dan Mode teknis
// yang mengganti kolom Ringkasan dengan pasangan field=nilai untuk dipindai.
const KIRIM_KOSONG = '(kosong)';
const FLAG_FIELD = {
  MISS_FLT_NUMBER: ['FLT_NUMBER'], MISS_FLT_DATE: ['FLT_DATE'],
  MISS_ORI: ['ORI'], MISS_DEST: ['DEST'],
  MISS_HOUR: ['AIRCRAFT_HOUR'], FORMAT_HOUR: ['AIRCRAFT_HOUR'],
  MISS_DIST: ['DISTANCE'], FORMAT_NUM_DIST: ['DISTANCE'], WARN_DIST_ZERO: ['DISTANCE'],
  MISS_PCF: ['PCF'], FORMAT_NUM_PCF: ['PCF'], WARN_PCF_ZERO: ['PCF'],
  MISS_SEAT: ['PASSENGER_SEAT'], FORMAT_NUM_SEAT: ['PASSENGER_SEAT'],
  MISS_PAX: ['PASSENGER'], FORMAT_NUM_PAX: ['PASSENGER'],
  MISS_DETAIL: ['PASSENGER_DETAIL'], MISS_PAXNAT: ['PASSENGER_DETAIL'],
  FORMAT_NAT: ['PASSENGER_DETAIL'], FORMAT_NUM_PAXNAT: ['PASSENGER_DETAIL'],
  WARN_PAXNAT_NEG: ['PASSENGER_DETAIL'],
  WARN_PAX_OVER_SEAT: ['PASSENGER', 'PASSENGER_SEAT'],
  WARN_SUM_MISMATCH: ['PASSENGER', 'PASSENGER_DETAIL']
};

function nilaiKiriman(t, k) {
  const v = t && t.nilai ? t.nilai[k] : '';
  return v === null || v === undefined || v === '' ? KIRIM_KOSONG : v;
}

function kodeKebangsaan(nat, uji) {
  return nat
    .filter((pasangan) => uji(String(pasangan[1])))
    .map(([k, v]) => (k || '(kosong)') + '=' + (v === '' ? KIRIM_KOSONG : v))
    .join(', ');
}

function segmenTeknis(f) {
  const t = f.teknis || {};
  const nat = Array.isArray(t.nat) ? t.nat : [];
  const peta = {
    MISS_FLT_NUMBER: () => 'FLT_NUMBER=' + nilaiKiriman(t, 'FLT_NUMBER'),
    MISS_FLT_DATE: () => 'FLT_DATE=' + nilaiKiriman(t, 'FLT_DATE'),
    MISS_ORI: () => 'ORI=' + nilaiKiriman(t, 'ORI'),
    MISS_DEST: () => 'DEST=' + nilaiKiriman(t, 'DEST'),
    MISS_HOUR: () => 'AIRCRAFT_HOUR=' + nilaiKiriman(t, 'AIRCRAFT_HOUR'),
    FORMAT_HOUR: () => 'AIRCRAFT_HOUR=' + nilaiKiriman(t, 'AIRCRAFT_HOUR'),
    MISS_DIST: () => 'DISTANCE=' + nilaiKiriman(t, 'DISTANCE'),
    FORMAT_NUM_DIST: () => 'DISTANCE=' + nilaiKiriman(t, 'DISTANCE'),
    WARN_DIST_ZERO: () => 'DISTANCE=' + nilaiKiriman(t, 'DISTANCE'),
    MISS_PCF: () => 'PCF=' + nilaiKiriman(t, 'PCF'),
    FORMAT_NUM_PCF: () => 'PCF=' + nilaiKiriman(t, 'PCF'),
    WARN_PCF_ZERO: () => 'PCF=' + nilaiKiriman(t, 'PCF'),
    MISS_SEAT: () => 'PASSENGER_SEAT=' + nilaiKiriman(t, 'PASSENGER_SEAT'),
    FORMAT_NUM_SEAT: () => 'PASSENGER_SEAT=' + nilaiKiriman(t, 'PASSENGER_SEAT'),
    MISS_PAX: () => 'PASSENGER=' + nilaiKiriman(t, 'PASSENGER'),
    FORMAT_NUM_PAX: () => 'PASSENGER=' + nilaiKiriman(t, 'PASSENGER'),
    MISS_DETAIL: () => 'PASSENGER_DETAIL=' + (nat.length ? nat.length + ' entri' : KIRIM_KOSONG),
    MISS_PAXNAT: () => 'PAX_NATIONALITY=' + (kodeKebangsaan(nat, (v) => v.trim() === '') || KIRIM_KOSONG),
    FORMAT_NAT: () => 'NATIONALITY=' + ((t.nat_bad || []).join(', ') || KIRIM_KOSONG),
    FORMAT_NUM_PAXNAT: () => 'PAX_NATIONALITY=' + (kodeKebangsaan(nat, (v) => v !== '' && Number.isNaN(Number(v))) || KIRIM_KOSONG),
    WARN_PAXNAT_NEG: () => 'PAX_NATIONALITY=' + (kodeKebangsaan(nat, (v) => v !== '' && Number(v) < 0) || KIRIM_KOSONG),
    WARN_PAX_OVER_SEAT: () => 'PASSENGER=' + nilaiKiriman(t, 'PASSENGER') + ' > PASSENGER_SEAT=' + nilaiKiriman(t, 'PASSENGER_SEAT'),
    WARN_SUM_MISMATCH: () => 'jumlah rincian=' + (t.nat_total === null || t.nat_total === undefined ? KIRIM_KOSONG : fmt(t.nat_total)) + ' vs PASSENGER=' + nilaiKiriman(t, 'PASSENGER')
  };
  const segs = (Array.isArray(f.flags) ? f.flags : []).map((k) => (peta[k] ? peta[k]() : k));
  if (f.dup) segs.push('GANDA ×' + f.dup.jumlah);
  return segs;
}

function statusField(f, kode) {
  const fl = Array.isArray(f.flags) ? f.flags : [];
  const cocok = fl.filter((k) => (FLAG_FIELD[k] || []).includes(kode));
  if (!cocok.length) return '<span class="text-[10px] text-slate-400">OK</span>';
  return cocok.map((k) => {
    const warna = k.startsWith('WARN') ? 'text-amber-700' : k.startsWith('FORMAT') ? 'text-sky-700' : 'text-slate-600';
    return `<span class="font-mono text-[10px] ${warna}" title="${ALASAN_FLAG[k] || k}">${k}</span>`;
  }).join('<br>');
}

const FIELD_HINT = {
  FLT_NUMBER: 'Nomor penerbangan',
  FLT_DATE: 'Tanggal penerbangan',
  ORI: 'Kode bandara asal',
  DEST: 'Kode bandara tujuan',
  AIRCRAFT_HOUR: 'Durasi penerbangan (HH:MM)',
  DISTANCE: 'Jarak penerbangan (km)',
  PCF: 'Bobot rata-rata penumpang (kg)',
  PASSENGER_SEAT: 'Kapasitas kursi',
  PASSENGER: 'Jumlah penumpang',
  IS_INTERNATIONAL: 'Status rute internasional (0/1)',
  PASSENGER_DETAIL: 'Rincian jumlah penumpang per kebangsaan'
};

function blokTeknisPanel(f) {
  const t = f.teknis || {};
  const nat = Array.isArray(t.nat) ? t.nat : [];
  const bad = new Set(Array.isArray(t.nat_bad) ? t.nat_bad : []);
  const nilai = (k) => {
    const v = t.nilai ? t.nilai[k] : '';
    const kosong = v === null || v === undefined || v === '';
    return `<span class="font-mono text-[11px] tabular-nums ${kosong ? 'italic text-slate-400' : 'text-slate-800'}">${kosong ? '(kosong)' : v}</span>`;
  };
  const baris = (label, isi, kode) => `
            <tr class="border-t border-slate-200/80 align-top">
              <td class="whitespace-nowrap py-1 pr-3 font-mono text-[10px] text-slate-500" title="${FIELD_HINT[kode] || ''}">${label}</td>
              <td class="py-1 pr-3">${isi}</td>
              <td class="whitespace-nowrap py-1">${statusField(f, kode)}</td>
            </tr>`;
  const rincian = nat.length
    ? `<div class="mt-1 flex flex-wrap gap-1">${nat.map(([k, v]) => {
        const kelas = bad.has(k) ? 'bg-red-50 text-red-700 ring-red-200' : 'bg-white text-slate-600 ring-slate-200';
        return `<span class="rounded px-1.5 py-0.5 font-mono text-[10px] tabular-nums ring-1 ${kelas}">${k || '(kosong)'}${v === '' ? '' : ' ' + v}</span>`;
      }).join('')}</div>`
    : '<div class="mt-1 text-[11px] italic text-slate-400">(kosong)</div>';
  const total = t.nat_total === null || t.nat_total === undefined ? '-' : fmt(t.nat_total);
  return `
          <div class="mt-4 rounded-lg border border-slate-200 bg-slate-50/80">
            <button type="button" class="finding-teknis-btn flex w-full items-center justify-between gap-2 rounded-lg px-3 py-2 text-left transition-colors hover:bg-slate-100/70 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-200" aria-expanded="false">
              <span class="text-sm font-semibold text-navy">Rincian Teknis</span>
              <svg aria-hidden="true" xmlns="http://www.w3.org/2000/svg" class="finding-teknis-chev h-4 w-4 shrink-0 text-slate-400 transition-transform duration-300 ease-out motion-reduce:transition-none" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="1.8">
                <path stroke-linecap="round" stroke-linejoin="round" d="m6 9 6 6 6-6" />
              </svg>
            </button>
            <div class="finding-teknis-isi grid grid-rows-[0fr] transition-[grid-template-rows] duration-300 ease-out motion-reduce:transition-none">
              <div class="overflow-hidden">
                <div class="border-t border-slate-200 px-3 pb-3 pt-2.5">
                  <div class="flex flex-wrap gap-x-5 gap-y-1 text-[11px] text-slate-500">
                    <span>ID rekaman <span class="font-mono text-slate-700">${t.id || '-'}</span></span>
                    <span>Dikirim ke HUBNET <span class="font-mono text-slate-700">${t.kirim || '-'}</span></span>
                  </div>
                  <table class="mt-2 w-full border-collapse text-left">
                    <tbody>
                      ${baris('FLT_NUMBER', nilai('FLT_NUMBER'), 'FLT_NUMBER')}
                      ${baris('FLT_DATE', nilai('FLT_DATE'), 'FLT_DATE')}
                      ${baris('ORI', nilai('ORI'), 'ORI')}
                      ${baris('DEST', nilai('DEST'), 'DEST')}
                      ${baris('AIRCRAFT_HOUR', nilai('AIRCRAFT_HOUR'), 'AIRCRAFT_HOUR')}
                      ${baris('DISTANCE', nilai('DISTANCE'), 'DISTANCE')}
                      ${baris('PCF', nilai('PCF'), 'PCF')}
                      ${baris('PASSENGER_SEAT', nilai('PASSENGER_SEAT'), 'PASSENGER_SEAT')}
                      ${baris('PASSENGER', nilai('PASSENGER'), 'PASSENGER')}
                      ${baris('IS_INTERNATIONAL', nilai('IS_INTERNATIONAL'), 'IS_INTERNATIONAL')}
                    </tbody>
                  </table>
                  <div class="mt-2">
                    <div class="flex flex-wrap items-center justify-between gap-2">
                      <span class="font-mono text-[10px] text-slate-500" title="${FIELD_HINT.PASSENGER_DETAIL}">PASSENGER_DETAIL</span>
                      <span class="flex items-center gap-2 text-[10px] text-slate-500">${nat.length} entri, jumlah terurai <span class="font-mono tabular-nums">${total}</span> ${statusField(f, 'PASSENGER_DETAIL')}</span>
                    </div>
                    ${rincian}
                  </div>
                  <button type="button" class="finding-salin-btn mt-3 inline-flex items-center gap-1.5 rounded-md border border-slate-300 bg-white px-2.5 py-1 text-[11px] font-medium text-slate-600 transition hover:border-slate-400 hover:text-slate-800 active:scale-[0.97] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-200">
                    <svg aria-hidden="true" xmlns="http://www.w3.org/2000/svg" class="h-3.5 w-3.5" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="1.8">
                      <path stroke-linecap="round" stroke-linejoin="round" d="M8 8V5.5A1.5 1.5 0 0 1 9.5 4h9A1.5 1.5 0 0 1 20 5.5v9a1.5 1.5 0 0 1-1.5 1.5H16M5.5 8h9A1.5 1.5 0 0 1 16 9.5v9a1.5 1.5 0 0 1-1.5 1.5h-9A1.5 1.5 0 0 1 4 18.5v-9A1.5 1.5 0 0 1 5.5 8Z" />
                    </svg>
                    <span>Salin rincian</span>
                  </button>
                </div>
              </div>
            </div>
          </div>`;
}

function blokDupPanel(f) {
  const d = f.dup || {};
  const anggota = Array.isArray(d.anggota) ? d.anggota : [];
  const field = ['PASSENGER', 'PASSENGER_SEAT', 'PCF', 'AIRCRAFT_HOUR', 'DISTANCE'];
  const beda = {};
  field.forEach((k) => { beda[k] = new Set(anggota.map((a) => a[k])).size > 1; });
  const adaBeda = Object.values(beda).some(Boolean);
  const hasilBanding = !anggota.length ? '' : adaBeda
    ? 'Nilai yang berbeda antar kiriman ditandai kuning. '
    : 'Muatan identik, hanya waktu kirim yang berbeda. ';
  const kartu = anggota.map((a, i) => `
            <div class="rounded-md bg-white px-2 py-1.5 ring-1 ring-amber-200/70">
              <div class="flex flex-wrap items-center justify-between gap-2 text-[10px] text-slate-500">
                <span class="font-semibold text-amber-900">Kiriman ${i + 1}</span>
                <span class="font-mono">${a.kirim || '-'}</span>
              </div>
              <div class="mt-1 font-mono text-[11px] tabular-nums text-slate-700">${field.map((k) => {
                const v = a[k] === null || a[k] === undefined || a[k] === '' ? '(kosong)' : a[k];
                return `<span class="${beda[k] ? 'text-amber-700' : ''}">${k}=${v}</span>`;
              }).join(' · ')}</div>
              <div class="mt-0.5 font-mono text-[10px] text-slate-400">${a.id || '-'}</div>
            </div>`).join('');
  return `
          <div class="mt-3 rounded-lg border border-amber-200 bg-amber-50/70 p-2.5">
            <p class="text-[11px] font-semibold text-amber-900">Pencatatan Ganda: penerbangan ini tercatat ${d.jumlah} kali untuk kode dan tanggal yang sama.</p>
            <div class="mt-1.5 flex flex-col gap-1.5">${kartu}</div>
            <p class="mt-1.5 text-[10px] leading-relaxed text-amber-800/90">${hasilBanding}Pedoman v7.1 mengatur penggantian kiriman hanya untuk data kargo; untuk data penumpang tidak ada aturan penggantian.</p>
          </div>`;
}

function teksRincian(f) {
  const t = f.teknis || {};
  const n = t.nilai || {};
  const field = ['FLT_NUMBER', 'FLT_DATE', 'ORI', 'DEST', 'AIRCRAFT_HOUR', 'DISTANCE', 'PCF', 'PASSENGER_SEAT', 'PASSENGER', 'IS_INTERNATIONAL'];
  const nat = Array.isArray(t.nat) ? t.nat : [];
  const baris = field.map((k) => k + '=' + (n[k] === null || n[k] === undefined || n[k] === '' ? '(kosong)' : n[k]));
  const isi = [
    `Rekaman ${f.title || '-'} (${f.airline || '-'}) ${f.route || '-'}`,
    'ID rekaman: ' + (t.id || '-'),
    'Dikirim ke HUBNET: ' + (t.kirim || '-'),
    baris.join('  '),
    'NATIONALITY: ' + (nat.length ? nat.map(([k, v]) => (k || '(kosong)') + '=' + (v === '' ? '(kosong)' : v)).join(', ') : '(kosong)'),
    'Jumlah terurai: ' + (t.nat_total === null || t.nat_total === undefined ? '-' : t.nat_total),
    'Temuan: ' + ((Array.isArray(f.problems) && f.problems.length ? f.problems.join('; ') : f.detail) || '-'),
    'Kode: ' + (Array.isArray(f.flags) && f.flags.length ? f.flags.join(', ') : '-')
  ];
  if (f.dup) {
    isi.push('Pencatatan ganda: ' + f.dup.jumlah + ' kiriman');
    (f.dup.anggota || []).forEach((a, i) => isi.push(
      `  ${i + 1}) ${a.kirim || '-'} | ${a.id || '-'} | PASSENGER=${a.PASSENGER || '(kosong)'} PASSENGER_SEAT=${a.PASSENGER_SEAT || '(kosong)'} PCF=${a.PCF || '(kosong)'} AIRCRAFT_HOUR=${a.AIRCRAFT_HOUR || '(kosong)'} DISTANCE=${a.DISTANCE || '(kosong)'}`
    ));
  }
  return isi.join('\n');
}

function salinRincianTeknis(btn) {
  const panelRow = btn.closest('.finding-panel-row');
  const data = panelRow ? findingsRowsSaatIni[Number(panelRow.dataset.row)] : null;
  const label = btn.querySelector('span') || btn;
  const balik = (pesan) => {
    const lama = label.textContent;
    label.textContent = pesan;
    setTimeout(() => { label.textContent = lama; }, 1600);
  };
  if (!data) {
    balik('Tidak ada data');
    return;
  }
  if (!navigator.clipboard || !navigator.clipboard.writeText) {
    balik('Gagal menyalin');
    return;
  }
  navigator.clipboard.writeText(teksRincian(data)).then(() => balik('Tersalin')).catch(() => balik('Gagal menyalin'));
}
const findingsState = { offset: 0, limit: 20, total: 0, pages: 1, filterKey: '', token: 0, q: '', teknis: false };
// Baris halaman aktif untuk tombol salin rincian pada panel.
let findingsRowsSaatIni = [];

async function loadFindings() {
  const wrap = document.getElementById('findings');
  if (!wrap || !D) return;
  const token = ++findingsState.token;
  const { start, end } = windowRange();
  const airline = currentAirline();
  const statusTab = document.getElementById('findingStatus')?.value || 'all';

  // Ganti filter = kembali ke halaman pertama, bukan lanjut dari halaman lama.
  const key = `${D.meta.run_id}|${airline}|${statusTab}|${findingsState.q}|${start || ''}|${end || ''}`;
  if (findingsState.filterKey !== key) {
    findingsState.filterKey = key;
    findingsState.offset = 0;
  }

  const params = new URLSearchParams({
    month: activeMonth, run_id: D.meta.run_id, view: findingsState.teknis ? 'technical' : 'summary',
    offset: String(findingsState.offset),
    limit: String(findingsState.limit)
  });
  if (statusTab !== 'all') params.set('mark', statusTab);
  if (airline !== 'Semua Maskapai') params.set('airline', airline);
  if (IS_AIRLINE_VIEW) params.set('airline_view', 'true');
  if (findingsState.q) params.set('q', findingsState.q);
  if (start) params.set('from_date', start);
  if (end) params.set('to_date', end);

  let page;
  try {
    page = await fetchJson(`/api/findings?${params.toString()}`);
  } catch (e) {
    if (e?.isCancelled || token !== findingsState.token) return;
    const msg = e?.isTimeout ? 'Permintaan melebihi batas waktu.' : 'Gagal memuat daftar temuan.';
    wrap.innerHTML = `<tr><td colspan="6" class="py-4 text-center text-sm text-red-700">${msg} <button type="button" data-retry-findings class="ml-2 font-medium text-navy underline hover:text-blue-700">Coba Lagi</button></td></tr>`;
    setText('findingCount', msg);
    return;
  }
  if (token !== findingsState.token) return; // permintaan lebih baru sudah jalan

  const rows = page.rows;
  const total = page.total;
  const pages = page.pages || 1;
  findingsState.offset = page.offset || 0;
  findingsState.total = total;
  findingsState.pages = pages;

  if (!document.documentElement.dataset.dashboardReadyMs) {
    requestAnimationFrame(() => requestAnimationFrame(() => {
      document.documentElement.dataset.dashboardReadyMs = (performance.now() - DASHBOARD_BOOT_MS).toFixed(1);
      document.documentElement.dataset.dashboardNavigationMs = performance.now().toFixed(1);
    }));
  }
  findingsRowsSaatIni = rows;
  wrap.innerHTML = rows.map(findingMarkup).join('') || '<tr><td colspan="6">Tidak ada temuan untuk filter ini.</td></tr>';
  renderFindingsMeta(airline);
  renderFindingsPager();
}

function renderFindingsMeta(airline) {
  const { offset, limit, total } = findingsState;
  const scope = airline === 'Semua Maskapai' ? 'semua maskapai' : `maskapai ${airline}`;
  if (!total) {
    setText('findingCount', `Tidak ada temuan untuk ${scope}.`);
    return;
  }
  const from = offset + 1, to = Math.min(offset + limit, total);
  const kataCari = findingsState.q ? ` dengan pencarian "${findingsState.q}"` : '';
  setText('findingCount',
    `Menampilkan baris ${fmt(from)}-${fmt(to)} dari ${fmt(total)} temuan untuk ${scope}${kataCari}.`);
}

function renderFindingsPager() {
  const { offset, limit, total, pages } = findingsState;
  const page = total ? Math.floor(offset / limit) + 1 : 1;
  setText('findPage', fmt(page));
  const totalEl = document.getElementById('findPageTotal');
  if (totalEl) totalEl.textContent = `dari ${fmt(pages)}`;
  const pageInput = document.getElementById('findPageInput');
  if (pageInput) { pageInput.value = String(page); pageInput.max = String(pages); }
  const diAwal = !total || page <= 1;
  const diAkhir = !total || page >= pages;
  const set = (id, mati) => {
    const el = document.getElementById(id);
    if (el) { el.disabled = mati; el.classList.toggle('opacity-30', mati); el.classList.toggle('cursor-not-allowed', mati); }
  };
  set('findPrev', diAwal);
  set('findFirst', diAwal);
  set('findNext', diAkhir);
  set('findLast', diAkhir);
}

// Insight dan analisis: kesimpulan pendek dari tampilan aktif (bukan pembacaan
// angka). Dihitung ulang dari windowView() setiap filter berubah; tanpa LLM.
const BULAN_PENUH = ["", "Januari", "Februari", "Maret", "April", "Mei", "Juni",
  "Juli", "Agustus", "September", "Oktober", "November", "Desember"];
const NAMA_METRIK = {
  kelengkapan: 'kelengkapan data',
  kesesuaian: 'kesesuaian format dan kode',
  kewajaran: 'kewajaran isi data',
  keunikan: 'pencatatan ganda'
};
const METRIK_KOSONG = { kelengkapan: null, kesesuaian: null, kewajaran: null, keunikan: null, skor: null };

function skorHari(r) {
  const parts = METRIC_KEYS.map(key => metricPercent(r.metric_counts?.[key]))
    .filter(x => x !== null);
  return parts.length
    ? roundMetricRatio(parts.reduce((sum, value) => sum + Math.round(value * 10), 0), parts.length) / 10
    : null;
}

function tingkatSkor(skor) {
  // Ambang sama dengan gauge: batas atas eksklusif.
  return skor < 10 ? 'Sangat Rendah' : skor < 30 ? 'Rendah' : skor < 85 ? 'Sedang' : 'Tinggi';
}

function renderInsights() {
  if (!D) return;
  const v = windowView();
  if (!v || !v.kpis) {
    setText('insightText', 'Tidak ada data pada rentang ini.');
    setText('analysisText', '');
    return;
  }
  const scoped = scopedDaily().scoped; // subjek dari data aktual, bukan dari dropdown
  const subjek = scoped ? `maskapai ${currentAirline()}` : 'periode ini';
  const skor = v.metrics ? v.metrics.skor : null;

  let insight;
  if (skor === null || skor === undefined) {
    insight = `Kualitas data ${subjek} tidak dapat dinilai pada rentang ini.`;
  } else {
    const skorTeks = ` (skor ${skor.toFixed(1)})`;
    insight = `Kualitas data ${subjek} tergolong ${tingkatSkor(skor)}${skorTeks}.`;
  }
  // Hambatan utama: metrik terendah dari 4 metrik jendela.
  if (v.metrics) {
    // Angka selalu disertakan; dilewati hanya bila metrik terendah sudah 100
    // (sempurna, tidak ada yang perlu diperbaiki).
    const terendah = Object.entries(NAMA_METRIK)
      .map(([k, nama]) => ({ nama, nilai: v.metrics[k] }))
      .filter(x => x.nilai !== null && x.nilai !== undefined && !Number.isNaN(x.nilai) && x.nilai < 100)
      .sort((a, b) => a.nilai - b.nilai)[0];
    if (terendah) insight += ` Hambatan utama: ${terendah.nama} (${terendah.nilai.toFixed(1)}%).`;
  }
  setText('insightText', insight);

  // Analisis: tren paruh pertama vs paruh kedua, titik terendah, duplikat.
  const kalimat = [];
  const skors = (v.daily || []).map(skorHari).filter(x => x !== null);
  if (skors.length >= 2) {
    const mid = Math.ceil(skors.length / 2);
    const rata = (arr) => arr.reduce((a, b) => a + b, 0) / arr.length;
    const delta = rata(skors.slice(mid)) - rata(skors.slice(0, mid));
    if (Math.abs(delta) < 1) kalimat.push('Kualitas cenderung stabil sepanjang periode.');
    else if (delta > 0) kalimat.push('Kualitas cenderung membaik menjelang akhir periode.');
    else kalimat.push('Kualitas cenderung menurun menjelang akhir periode.');
  }
  if (skors.length > 1) {
    let terburuk = null;
    for (const r of (v.daily || [])) {
      const s = skorHari(r);
      if (s !== null && (terburuk === null || s < terburuk.s)) terburuk = { s, r };
    }
    if (terburuk) {
      const bagian = terburuk.r.tanggal.split('-').map(Number);
      kalimat.push(`Titik terendah terjadi pada ${bagian[2]} ${BULAN_PENUH[bagian[1]]}.`);
    }
  }
  const dup = v.kpis.duplikat || 0;
  if (dup > 0) {
    kalimat.push(scoped
      ? 'Penerbangan ganda maskapai ini perlu dikonfirmasi.'
      : 'Penerbangan ganda masih ditemukan dan perlu dikonfirmasi ke maskapai terkait.');
  }
  setText('analysisText', kalimat.join(' '));
}

function renderSelects() {
  const sel = document.getElementById('airlineSelect');
  if (sel) {
    const selected = sel.value;
    sel.replaceChildren();
    const all = document.createElement('option');
    all.value = 'Semua Maskapai';
    all.textContent = 'Semua Maskapai';
    sel.appendChild(all);
    D.scorecard.forEach(a => {
      const o = document.createElement('option');
      o.value = a.airline;
      o.textContent = a.airline;
      sel.appendChild(o);
    });
    if ([...sel.options].some(option => option.value === selected)) sel.value = selected;
  }
  const start = document.getElementById('startDate');
  const end = document.getElementById('endDate');
  if (activeMonth && start && end) {
    const bounds = monthBounds(activeMonth);
    start.value = bounds.start;
    end.value = bounds.end;
    activeDates = { ...bounds };
    setMonthBounds(activeMonth);
    updateDateLabel();
  }
}

// Fetch the selected scope on every request; retain only the displayed scope.
async function ensureScopeRows() {
  const code = currentAirline();
  if (!D || code === 'Semua Maskapai') return;
  const data = D;
  D.daily_by_airline = Object.create(null);
  try {
    const rows = await fetchJson(`/api/daily?${versionQuery()}&airline=${encodeURIComponent(code)}`);
    if (D === data && code === currentAirline()) D.daily_by_airline[code] = rows;
  } catch (e) { /* scopedDaily shows no figures if this request fails. */ }
}

// Papan kosong untuk jendela tanpa data: semua angka dibersihkan, bukan
// ditinggalkan dari filter sebelumnya.
function renderEmptyBoard() {
  ['kpiTotal', 'kpiLengkap', 'kpiValid', 'kpiWarning', 'kpiDup'].forEach(id => setText(id, '-'));
  ['kpiLengkapPct', 'kpiValidPct', 'kpiWarningPct', 'kpiDupPct'].forEach(id => setText(id, ''));
  ['infoKelengkapan', 'infoKesesuaian', 'infoKewajaran', 'infoKeunikan'].forEach(id => setText(id, ''));
  SCOPE_KPIS = null;
  setText('gaugeValue', '-');
  setText('gaugeLabel', '');
  const pointer = document.getElementById('gaugePointer');
  if (pointer) pointer.style.transform = 'rotate(-90deg)';
  renderScoreRows(METRIK_KOSONG);
  renderCharts([]);
  renderScopeLabels();
}

async function applyFilter() {
  const token = ++scopeToken;
  ++findingsState.token;
  activeRequests.get("/api/findings")?.abort();
  const wrap = document.getElementById("findings");
  if (wrap) wrap.innerHTML = '<tr><td colspan="6">Memuat temuan...</td></tr>';
  setText("findingCount", "Memuat temuan...");
  renderEmptyBoard();
  await ensureScopeRows();
  if (token !== scopeToken || !D) return;
  renderInsights(); // kesimpulan ikut filter; jendela kosong diberi tahu
  const v = windowView();
  if (!v) {
    renderEmptyBoard();
    renderAirlineDetail(); // lingkup kartu: penuh run, tetap sah saat jendela kosong
    loadFindings();
    return;
  }
  renderKpis(v.kpis);
  renderGauge(v.metrics);
  renderScoreRows(v.metrics);
  renderCharts(v.daily);
  renderScopeLabels();
  renderAirlineDetail(); // kartu maskapai satu lingkup penuh run, bukan jendela
  loadFindings();
}

function renderAll() {
  findingsState.filterKey = ''; // data baru: mulai dari halaman pertama
  if (IS_AIRLINE_VIEW) return; // applyFilter renders only the selected airline.
  renderKpis();
  renderGauge();
  renderScoreRows();
  renderCharts();
  // Tabel Skor Kualitas per Maskapai ikut menyegarkan isi dari scorecard terbaru.
  if (window.airlineScoreRefresh) window.airlineScoreRefresh();
  renderInsights();
}

// The API backed by MySQL is the dashboard's only data source.
class ApiRequestError extends Error {
  constructor(status, message) {
    super(message || `API mengembalikan HTTP ${status}.`);
    this.name = 'ApiRequestError';
    this.status = status;
  }
}

async function errorMessage(response) {
  const raw = await response.text();
  if (raw) {
    try {
      const body = JSON.parse(raw);
      const detail = body?.detail ?? body?.error ?? body?.message;
      if (detail) return typeof detail === 'string' ? detail : JSON.stringify(detail);
    } catch (e) {
      return raw.trim();
    }
    return raw.trim();
  }
  return response.status === 403
    ? 'API menolak permintaan ini (HTTP 403). Mode simulasi pada server mungkin tidak aktif.'
    : `API mengembalikan HTTP ${response.status}.`;
}

async function fetchJson(path, options = {}, timeoutMs = API_REQUEST_TIMEOUT_MS) {
  const generation = overviewToken;
  const requestedRun = new URL(path, window.location.href).searchParams.get('run_id');
  const key = path.startsWith('/api/flights/') ? '/api/flights' : path.split('?')[0];
  if (key !== '/api/runs' && key !== '/api/runs/status') activeRequests.get(key)?.abort();
  const ctrl = new AbortController();
  activeRequests.set(key, ctrl);
  let timedOut = false;
  const timer = setTimeout(() => {
    timedOut = true;
    ctrl.abort();
  }, timeoutMs);
  try {
    const r = await fetch(`${API_BASE}${path}`, { ...options, cache: 'no-store', signal: ctrl.signal });
    if (r.status === 410 && generation === overviewToken
        && (!requestedRun || !D || D.meta.run_id === requestedRun)) {
      ++overviewToken; ++scopeToken; ++findingsState.token;
      for (const [requestKey, request] of activeRequests) {
        if (requestKey !== '/api/runs' && requestKey !== '/api/runs/status') request.abort();
      }
      D = null;
      tampilkanDataKosong();
      if (pendingRun?.terminalStatus && pendingRun.runId === requestedRun) {
        pendingRun = null;
        setRunButtonLabel('Jalankan Pengecekan');
      }
      document.getElementById('resultReplaced')?.classList.remove('hidden');
    }
    if (!r.ok) throw new ApiRequestError(r.status, await errorMessage(r));
    return await r.json();
  } catch (e) {
    if (timedOut) {
      const err = new Error('Permintaan melebihi batas waktu.');
      err.isTimeout = true;
      throw err;
    }
    if (e && e.name === 'AbortError') {
      e.isCancelled = true;
    }
    throw e;
  } finally {
    clearTimeout(timer);
    if (activeRequests.get(key) === ctrl) activeRequests.delete(key);
  }
}

async function loadData(month = activeMonth, runId = null, refreshCatalog = false) {
  if (IS_AIRLINE_VIEW && !PAGE_AIRLINE) return false;
  document.getElementById('resultReplaced')?.classList.add('hidden');
  const runButton = document.getElementById('runCheck');
  const choosingInitialMonth = !month;
  if (choosingInitialMonth) runButton.disabled = true;
  const token = ++overviewToken;
  ++scopeToken;
  ++findingsState.token;
  for (const [key, ctrl] of activeRequests) if (key !== '/api/runs') ctrl.abort();
  D = null;
  const airlines = document.getElementById('airlineSelect');
  if (airlines) {
    airlines.value = 'Semua Maskapai';
    while (airlines.options.length > 1) airlines.remove(1);
  }
  tampilkanDataKosong();
  try {
    if (!month || refreshCatalog) {
      const catalog = await fetchJson('/api/months');
      if (token !== overviewToken) return false;
      setSimulationMode(catalog.simulation_mode === true);
      month = month || catalog.default_month;
      const months = Array.isArray(catalog.months) ? catalog.months : [];
      publishedMonthValues = months.map(item => item.month).filter(Boolean);
      renderMonthDropdown();
    }
    if (token !== overviewToken) return false;
    activeMonth = month;
    if (choosingInitialMonth) runButton.disabled = false;
    if (!month) return false;
    document.getElementById('dataMonth').value = month;
    syncDateDisplays();
    activeDates = monthBounds(month);
    setMonthBounds(month);
    const params = new URLSearchParams({ month });
    if (runId) params.set('run_id', runId);
    if (IS_AIRLINE_VIEW) params.set('airline', PAGE_AIRLINE);
    const overview = await fetchJson('/api/overview?' + params);
    if (token !== overviewToken) return false;
    if (IS_AIRLINE_VIEW && (overview.scorecard?.length !== 1 || overview.scorecard[0].airline !== PAGE_AIRLINE)) {
      updateDateLabel();
      return false;
    }
    D = { ...overview, daily_by_airline: Object.create(null) };
    document.getElementById('dataKosong')?.classList.add('hidden');
    return true;
  } catch (e) {
    if (token === overviewToken) {
      if (choosingInitialMonth) runButton.disabled = false;
      D = null; tampilkanDataKosong();
    }
    return false;
  }
}

document.getElementById('reloadResult')?.addEventListener('click', async () => {
  const button = document.getElementById('reloadResult');
  button.disabled = true;
  try {
    if (await loadData(activeMonth, null, true)) { renderSelects(); renderAll(); await applyFilter(); }
  } finally { button.disabled = false; }
});

// Pilih maskapai: gauge, rincian skor, KPI, dan tren ikut berubah.
// Baris harian maskapai dimuat otomatis oleh applyFilter (ensureScopeRows).
document.getElementById('airlineSelect')?.addEventListener('change', () => {
  applyFilter();
});
document.getElementById('findingLimit')?.addEventListener('change', (e) => {
  findingsState.limit = Number(e.target.value) || 20;
  findingsState.offset = 0;
  loadFindings();
});

// --- Halaman temuan ---
document.getElementById('findPrev')?.addEventListener('click', () => {
  findingsState.offset = Math.max(0, findingsState.offset - findingsState.limit);
  loadFindings();
});
document.getElementById('findNext')?.addEventListener('click', () => {
  if (findingsState.offset + findingsState.limit < findingsState.total) {
    findingsState.offset += findingsState.limit;
    loadFindings();
  }
});

// --- Halaman temuan: pertama / terakhir / nomor halaman manual ---
document.getElementById('findFirst')?.addEventListener('click', () => {
  findingsState.offset = 0;
  loadFindings();
});
document.getElementById('findLast')?.addEventListener('click', () => {
  findingsState.offset = Math.max(0, (findingsState.pages - 1) * findingsState.limit);
  loadFindings();
});
document.getElementById('findPageInput')?.addEventListener('change', (e) => {
  const hal = Math.min(Math.max(1, Number(e.target.value) || 1), Math.max(1, findingsState.pages));
  findingsState.offset = Math.max(0, (hal - 1) * findingsState.limit);
  loadFindings();
});

// --- Filter status temuan ---
document.getElementById('findingStatus')?.addEventListener('change', () => {
  findingsState.offset = 0;
  loadFindings();
});

// --- Tombol Jalankan Pengecekan: simulasi yang diizinkan API ---
// Setiap permintaan dan rekonsiliasi timeout memakai UUID yang sama.
function runStatusPath(month, runId) {
  return `/api/runs/status?${new URLSearchParams({ month, run_id: runId })}`;
}

function isDefinitiveClientError(error) {
  return error instanceof ApiRequestError
    && error.status >= 400 && error.status < 500
    && ![408, 409, 425, 429].includes(error.status);
}

function isDefinitiveStatusError(error) {
  return error instanceof ApiRequestError
    && error.status >= 400 && error.status < 500
    && ![404, 408, 425, 429].includes(error.status);
}

function validateRunStatus(status, job) {
  if (!status || typeof status !== 'object' || Array.isArray(status)) {
    throw new Error('API mengembalikan format status run yang tidak sah.');
  }
  if (status.run_id !== job.runId) throw new Error('API mengembalikan status untuk ID run yang berbeda.');
  if (status.month !== job.month) throw new Error('API mengembalikan status untuk bulan yang berbeda.');
}

function normalizedRunStatus(status) {
  return String(status?.status || '').toLowerCase();
}

function updateRunProgress(status) {
  const value = document.getElementById('processValue');
  const bar = document.getElementById('progressBar');
  const text = document.getElementById('processText');
  const rawPct = Number(status.pct);
  if (Number.isFinite(rawPct)) {
    const progress = Math.max(0, Math.min(100, rawPct));
    value.textContent = `${progress}%`;
    bar.style.transform = `scaleX(${progress / 100})`;
  }
  text.textContent = status.fase || status.error || 'Pemeriksaan sedang berjalan.';
}

async function requestRunStatus(job, deadline) {
  const remaining = Math.max(1, deadline - Date.now());
  return fetchJson(runStatusPath(job.month, job.runId), {}, Math.min(API_REQUEST_TIMEOUT_MS, remaining));
}

async function refreshCompletedRun(job) {
  const loaded = await loadData(job.month, job.runId);
  if (!loaded) throw new Error(`Run ${job.runId} berstatus ${job.terminalStatus}, tetapi overview API belum dapat dimuat.`);
  renderSelects();
  if (D) { renderAll(); await applyFilter(); }
  pendingRun = null;
  setRunButtonLabel('Jalankan Pengecekan');
}

async function startRunCheck() {
  const bar = document.getElementById('progressBar');
  const value = document.getElementById('processValue');
  const text = document.getElementById('processText');
  const btn = document.getElementById('runCheck');
  const month = activeMonth;
  if (!simulationMode) return;
  if (!month) {
    text.textContent = 'Pilih tanggal pada bulan yang akan diperiksa.';
    return;
  }
  if (pendingRun && pendingRun.month !== month) {
    text.textContent = `Run ${pendingRun.month} belum berstatus akhir. Pilih bulan tersebut untuk melanjutkan pemeriksaan ID ${pendingRun.runId}.`;
    return;
  }

  let job = pendingRun;
  if (!job) {
    if (!window.crypto?.randomUUID) {
      text.textContent = 'Browser ini tidak dapat membuat UUID untuk pemeriksaan. Buka dashboard di browser yang mendukung crypto.randomUUID.';
      return;
    }
    job = { month, runId: window.crypto.randomUUID(), accepted: false, terminalStatus: null };
    pendingRun = job;
  }

  btn.disabled = true;
  value.textContent = '0%';
  bar.style.transform = 'scaleX(0)';
  setRunButtonLabel(job.terminalStatus ? 'Muat Ulang Hasil' : 'Periksa Status Pengecekan');
  text.textContent = job.terminalStatus
    ? `Memuat ulang hasil run ${job.runId}.`
    : `Memproses bulan ${month}; ID run ${job.runId}.`;

  const deadline = Date.now() + RUN_TIMEOUT_MS;
  let status = null;
  try {
    if (job.terminalStatus) {
      await refreshCompletedRun(job);
      value.textContent = '100%';
      bar.style.transform = 'scaleX(1)';
      text.textContent = 'Hasil berhasil dimuat.';
      return;
    }

    if (!job.accepted && !job.submitRejected) {
      const params = new URLSearchParams({ month, run_id: job.runId });
      for (let attempt = 0; attempt < 2 && Date.now() < deadline && !job.accepted; attempt += 1) {
        try {
          const remaining = Math.max(1, deadline - Date.now());
          const accepted = await fetchJson(`/api/runs?${params}`, { method: 'POST' }, Math.min(RUN_SUBMIT_TIMEOUT_MS, remaining));
          if (accepted.run_id && accepted.run_id !== job.runId) {
            throw new Error('API mengembalikan ID run yang berbeda dari ID permintaan.');
          }
          job.accepted = true;
        } catch (postError) {
          if (postError instanceof ApiRequestError && postError.status === 409) {
            job.submitRejected = true;
            try {
              status = await requestRunStatus(job, deadline);
              validateRunStatus(status, job);
              job.accepted = true;
            } catch (statusError) {
              if (statusError instanceof ApiRequestError && statusError.status === 404) {
                pendingRun = null;
                setRunButtonLabel('Jalankan Pengecekan');
                throw postError;
              }
              if (isDefinitiveStatusError(statusError)) throw statusError;
              status = null;
            }
            break;
          }
          if (isDefinitiveClientError(postError)) {
            pendingRun = null;
            setRunButtonLabel('Jalankan Pengecekan');
            throw postError;
          }
          try {
            status = await requestRunStatus(job, deadline);
            validateRunStatus(status, job);
            job.accepted = true;
          } catch (statusError) {
            if (isDefinitiveStatusError(statusError)) throw statusError;
            status = null;
          }
          if (!job.accepted && attempt === 0 && Date.now() < deadline) {
            text.textContent = `Belum ada konfirmasi dari API. Mencoba kembali dengan ID run yang sama (${job.runId}).`;
            await new Promise(resolve => setTimeout(resolve, Math.min(RUN_POLL_INTERVAL_MS, Math.max(0, deadline - Date.now()))));
          }
        }
      }
    }

    while (Date.now() < deadline) {
      if (!status) {
        try {
          status = await requestRunStatus(job, deadline);
        } catch (statusError) {
          if (isDefinitiveStatusError(statusError)) throw statusError;
          if (statusError instanceof ApiRequestError && statusError.status === 404
              && job.submitRejected && !job.accepted) {
            pendingRun = null;
            setRunButtonLabel('Jalankan Pengecekan');
            throw new Error('API menolak run karena konflik (HTTP 409), dan ID run tersebut tidak ditemukan. Tidak ada run yang dijadwalkan.');
          }
          status = null;
          await new Promise(resolve => setTimeout(resolve, Math.min(RUN_POLL_INTERVAL_MS, Math.max(0, deadline - Date.now()))));
          continue;
        }
      }

      validateRunStatus(status, job);
      const state = normalizedRunStatus(status);
      if (state === 'failed') {
        pendingRun = null;
        setRunButtonLabel('Jalankan Pengecekan');
        throw new Error(status.error || `Pemeriksaan bulan ${month} gagal.`);
      }
      if (state === 'published' || state === 'superseded') {
        job.accepted = true;
        job.terminalStatus = state;
        updateRunProgress({ ...status, fase: state === 'published' ? 'Hasil diterbitkan; memuat hasil.' : 'Run digantikan; memuat versi yang lebih baru.' });
        await refreshCompletedRun(job);
        value.textContent = '100%';
        bar.style.transform = 'scaleX(1)';
        text.textContent = state === 'published' ? 'Selesai' : 'Selesai; hasil terbaru dimuat.';
        return;
      }

      if (state === 'ingested') {
        job.accepted = true;
        updateRunProgress({
          ...status,
          pct: 5,
          fase: 'Sumber tersimpan; menunggu pemeriksaan.',
        });
        status = null;
        await new Promise(resolve => setTimeout(resolve, Math.min(RUN_POLL_INTERVAL_MS, Math.max(0, deadline - Date.now()))));
        continue;
      }

      job.accepted = job.accepted || status.running === true || state === 'running' || state === 'queued' || state === 'accepted';
      updateRunProgress(status);
      status = null;
      await new Promise(resolve => setTimeout(resolve, Math.min(RUN_POLL_INTERVAL_MS, Math.max(0, deadline - Date.now()))));
    }

    setRunButtonLabel(job.terminalStatus ? 'Muat Ulang Hasil' : 'Periksa Status Pengecekan');
    throw new Error(`Waktu tunggu habis. ID run ${job.runId} tetap disimpan di sesi ini; klik tombol untuk memeriksa ID yang sama.`);
  } catch (e) {
    value.textContent = '0%';
    bar.style.transform = 'scaleX(0)';
    text.textContent = e?.message || 'Pemeriksaan gagal. Periksa status worker dan koneksi API.';
    if (pendingRun === job) {
      setRunButtonLabel(job.terminalStatus ? 'Muat Ulang Hasil' : 'Periksa Status Pengecekan');
    } else {
      setRunButtonLabel('Jalankan Pengecekan');
    }
    if (!D) tampilkanDataKosong();
  } finally {
    btn.disabled = false;
  }
}

// Klik tombol pengecekan hanya membuka pop up; run dimulai dari tombol konfirmasi.
// Run yang sudah berstatus akhir cukup dimuat ulang, jadi tidak perlu konfirmasi.
document.getElementById('runCheck').addEventListener('click', () => {
  if (!simulationMode) return;
  if (pendingRun?.terminalStatus) {
    startRunCheck();
    return;
  }
  openConfirmCheck();
});

const runCheckControl = document.getElementById('runCheckControl');
runCheckControl?.addEventListener('keydown', event => {
  if (event.key === 'Escape') {
    runCheckControl.dataset.tooltipDismissed = 'true';
    event.preventDefault();
  }
});
runCheckControl?.addEventListener('pointerleave', () => {
  delete runCheckControl.dataset.tooltipDismissed;
});
runCheckControl?.addEventListener('focusout', event => {
  if (!runCheckControl.contains(event.relatedTarget)) delete runCheckControl.dataset.tooltipDismissed;
});

// No published MySQL result: show an explicit empty state.
function tampilkanDataKosong() {
  const banner = document.getElementById('dataKosong');
  banner?.classList.remove('hidden');
  if (IS_AIRLINE_VIEW && banner) {
    if (PAGE_AIRLINE) {
      banner.textContent = `Data maskapai ${PAGE_AIRLINE} belum tersedia untuk bulan yang dipilih.`;
    } else {
      const link = document.createElement('a');
      link.href = 'index.html';
      link.className = 'font-semibold underline';
      link.textContent = 'Pilih maskapai';
      banner.replaceChildren(link, ' untuk membuka dashboard.');
    }
  }
  renderEmptyBoard();
  renderAirlineDetail();
  if (window.airlineScoreRefresh) window.airlineScoreRefresh();
  const findings = document.getElementById('findings');
  if (findings) findings.innerHTML = '<tr><td colspan="6" class="py-4 text-center text-sm">Data belum tersedia.</td></tr>';
  setText('findingCount', 'Data belum tersedia.');
  setText('analysisText', 'Data belum tersedia.');
  setText('insightText', 'Data belum tersedia.');
}

// --- Start: load the live API only ---
(async () => {
  await loadData();
  if (D) {
    renderSelects();
    if (D) { renderAll(); await applyFilter(); }
  } else {
    tampilkanDataKosong();
  }
  // Data pertama "tiba", bukan tergantikan: cross-fade halus sekali di boot.
  if (!REDUCED_MOTION) {
    document.querySelectorAll('section').forEach((el, i) => {
      el.animate([{ opacity: 0.4 }, { opacity: 1 }],
        { duration: 180, easing: 'ease-out', delay: i * 30, fill: 'backwards' });
    });
  }
})();



const findingsContainer = document.getElementById('findings');

async function loadFlightDetail(detail, row, index, token) {
  detail.textContent = 'Memuat rincian penerbangan...';
  try {
    const params = versionQuery();
    if (IS_AIRLINE_VIEW) params.set('airline', PAGE_AIRLINE);
    const full = await fetchJson(`/api/flights/${row.row_no}?${params}`);
    if (token !== findingsState.token || !detail.isConnected) return;
    findingsRowsSaatIni[index] = full;
    const table = document.createElement('tbody');
    table.innerHTML = findingMarkup(full, index);
    detail.innerHTML = table.querySelector('.finding-panel').innerHTML;
  } catch (e) {
    if (e?.isCancelled || token !== findingsState.token || !detail.isConnected) return;
    const msg = e?.isTimeout ? 'Permintaan melebihi batas waktu.' : 'Gagal memuat rincian penerbangan.';
    detail.innerHTML = `<div class="py-2 text-sm text-red-700">${msg} <button type="button" data-retry-detail="${index}" class="ml-2 font-medium text-navy underline hover:text-blue-700">Coba Lagi</button></div>`;
  }
}

// Detail hanya terbuka lewat tombol ikon info di kolom Aksi baris tabel;
// klik di bagian lain baris tidak membuka apa pun. Satu panel terbuka.
findingsContainer.addEventListener('click', async function (event) {
  const retryFindingsBtn = event.target.closest('[data-retry-findings]');
  if (retryFindingsBtn && findingsContainer.contains(retryFindingsBtn)) {
    loadFindings();
    return;
  }

  const retryDetailBtn = event.target.closest('[data-retry-detail]');
  if (retryDetailBtn && findingsContainer.contains(retryDetailBtn)) {
    const index = Number(retryDetailBtn.dataset.retryDetail);
    const row = findingsRowsSaatIni[index];
    const detail = retryDetailBtn.closest('.finding-panel');
    if (detail && row) await loadFlightDetail(detail, row, index, findingsState.token);
    return;
  }

  // Tombol blok Rincian Teknis: buka tutup isinya tanpa menutup panel.
  const teknisBtn = event.target.closest('.finding-teknis-btn');
  if (teknisBtn && findingsContainer.contains(teknisBtn)) {
    const kotak = teknisBtn.parentElement.querySelector('.finding-teknis-isi');
    if (kotak) {
      const akanTerbuka = kotak.classList.contains('grid-rows-[0fr]');
      kotak.classList.toggle('grid-rows-[0fr]', !akanTerbuka);
      kotak.classList.toggle('grid-rows-[1fr]', akanTerbuka);
      teknisBtn.setAttribute('aria-expanded', String(akanTerbuka));
      const chev = teknisBtn.querySelector('.finding-teknis-chev');
      if (chev) chev.classList.toggle('rotate-180', akanTerbuka);
    }
    return;
  }

  // Tombol salin rincian: teks teknis rekaman ke papan klip.
  const salinBtn = event.target.closest('.finding-salin-btn');
  if (salinBtn && findingsContainer.contains(salinBtn)) {
    salinRincianTeknis(salinBtn);
    return;
  }

  const button = event.target.closest('.finding-detail-btn');

  if (!button || !findingsContainer.contains(button)) {
    return;
  }

  const baris = button.closest('.finding-item');
  const panelRow = baris ? baris.nextElementSibling : null;
  const detail = panelRow && panelRow.classList.contains('finding-panel-row')
    ? panelRow.querySelector('.finding-panel')
    : null;
  if (!detail) return;

  // Periksa apakah baris yang diklik sudah terbuka
  const isAlreadyOpen = !detail.classList.contains('hidden');

  // Tutup seluruh panel yang sedang terbuka
  findingsContainer
    .querySelectorAll('.finding-panel')
    .forEach(p => p.classList.add('hidden'));
  findingsContainer
    .querySelectorAll('.finding-detail-btn')
    .forEach(b => b.setAttribute('aria-expanded', 'false'));

  // Buka panel baru jika sebelumnya belum terbuka
  if (!isAlreadyOpen) {
    detail.classList.remove('hidden');
    button.setAttribute('aria-expanded', 'true');
    const index = Number(panelRow.dataset.row);
    const row = findingsRowsSaatIni[index];
    await loadFlightDetail(detail, row, index, findingsState.token);
  }
});

// --- Pencarian Detail Penerbangan: benar-benar memotong daftar ---
// Ketik langsung (debounce 300ms) atau Enter di kotak cari; kosong berarti
// tanpa pencarian. Pencarian ikut dinilai bersama status, maskapai, dan tanggal.
function cariTemuanBox() {
  // id findingSearch juga dipakai input lain di halaman; ambil yang di section ini.
  return document.getElementById('findings')
    ? document.getElementById('findings').closest('section').querySelector('#findingSearch')
    : null;
}
let cariTemuanTimer = null;
function jalankanCariTemuan() {
  clearTimeout(cariTemuanTimer);
  const box = cariTemuanBox();
  findingsState.q = (box?.value || '').trim().toLowerCase();
  findingsState.offset = 0;
  loadFindings();
}
const cariTemuanInput = cariTemuanBox();
cariTemuanInput?.addEventListener('input', () => {
  clearTimeout(cariTemuanTimer);
  cariTemuanTimer = setTimeout(jalankanCariTemuan, 300);
});
cariTemuanInput?.addEventListener('search', jalankanCariTemuan);
cariTemuanInput?.addEventListener('keydown', (e) => {
  if (e.key === 'Enter') {
    e.preventDefault();
    jalankanCariTemuan();
  }
});

// --- Cara membaca: penjelasan dua penanda di bawah judul Detail Penerbangan ---
document.getElementById('caraMembacaToggle')?.addEventListener('click', () => {
  const isi = document.getElementById('caraMembacaIsi');
  const toggle = document.getElementById('caraMembacaToggle');
  const akanTerbuka = isi.classList.contains('hidden');
  isi.classList.toggle('hidden', !akanTerbuka);
  toggle.setAttribute('aria-expanded', String(akanTerbuka));
  document.getElementById('caraMembacaChev')?.classList.toggle('rotate-180', akanTerbuka);
});

// --- Mode teknis: kolom Ringkasan menampilkan nilai kiriman dan kode temuan ---
document.getElementById('modeTeknis')?.addEventListener('click', () => {
  findingsState.teknis = !findingsState.teknis;
  const btn = document.getElementById('modeTeknis');
  const track = document.getElementById('modeTeknisTrack');
  const knob = document.getElementById('modeTeknisKnob');
  btn.setAttribute('aria-checked', String(findingsState.teknis));
  track.classList.toggle('bg-slate-300', !findingsState.teknis);
  track.classList.toggle('bg-navy', findingsState.teknis);
  knob.classList.toggle('translate-x-[2px]', !findingsState.teknis);
  knob.classList.toggle('translate-x-[14px]', findingsState.teknis);
  loadFindings();
});

// --- Detail Kualitas Data Maskapai: kartu yang muncul saat maskapai dipilih ---
// Seluruh angka nyata dari run terbaru: breakdown per jenis masalah dari
// flag per maskapai, bar dari skor metrik, perbandingan dengan gabungan
// maskapai, tren harian saat server hidup, dan pesan perangkum di bawah.

const ALASAN_FLAG = {
  MISS_FLT_NUMBER: 'Nomor penerbangan kosong',
  MISS_FLT_DATE: 'Tanggal penerbangan kosong atau tidak terbaca',
  MISS_ORI: 'Kode bandara asal kosong',
  MISS_DEST: 'Kode bandara tujuan kosong',
  MISS_DIST: 'Jarak penerbangan kosong',
  MISS_PCF: 'Bobot penumpang (PCF) kosong',
  MISS_HOUR: 'Durasi penerbangan kosong',
  MISS_SEAT: 'Jumlah kursi kosong',
  MISS_PAX: 'Jumlah penumpang kosong',
  MISS_DETAIL: 'Rincian kebangsaan penumpang tidak dikirim',
  MISS_PAXNAT: 'Jumlah penumpang per kebangsaan kosong',
  FORMAT_NAT: 'Kode kebangsaan tidak sesuai standar ISO2',
  FORMAT_HOUR: 'Format durasi penerbangan tidak sesuai HH:MM',
  FORMAT_NUM_DIST: 'Jarak penerbangan terisi tetapi bukan angka',
  FORMAT_NUM_PCF: 'Bobot penumpang (PCF) terisi tetapi bukan angka',
  FORMAT_NUM_SEAT: 'Jumlah kursi terisi tetapi bukan angka',
  FORMAT_NUM_PAX: 'Jumlah penumpang terisi tetapi bukan angka',
  FORMAT_NUM_PAXNAT: 'Jumlah penumpang per kebangsaan bukan angka',
  WARN_PCF_ZERO: 'Bobot rata-rata penumpang 0 kg atau negatif (tidak wajar)',
  WARN_DIST_ZERO: 'Jarak penerbangan 0 km (tidak wajar)',
  WARN_PAX_OVER_SEAT: 'Jumlah penumpang melebihi kapasitas kursi',
  WARN_SUM_MISMATCH: 'Jumlah kebangsaan tidak sama dengan total penumpang',
  WARN_PAXNAT_NEG: 'Jumlah penumpang per kebangsaan negatif'
};

// Label pendek untuk sumbu grafik (label penuh ditulis di teks bawah).
const SINGKAT_FLAG = {
  MISS_FLT_NUMBER: 'Nomor penerbangan',
  MISS_FLT_DATE: 'Tanggal',
  MISS_ORI: 'Asal kosong',
  MISS_DEST: 'Tujuan kosong',
  MISS_DIST: 'Jarak kosong',
  MISS_PCF: 'PCF kosong',
  MISS_HOUR: 'Durasi kosong',
  MISS_SEAT: 'Kursi kosong',
  MISS_PAX: 'Penumpang kosong',
  MISS_DETAIL: 'Rincian kebangsaan',
  MISS_PAXNAT: 'PAX kebangsaan kosong',
  FORMAT_NAT: 'Kode bukan ISO2',
  FORMAT_HOUR: 'Durasi tak sesuai',
  FORMAT_NUM_DIST: 'Jarak bukan angka',
  FORMAT_NUM_PCF: 'PCF bukan angka',
  FORMAT_NUM_SEAT: 'Kursi bukan angka',
  FORMAT_NUM_PAX: 'Penumpang bukan angka',
  FORMAT_NUM_PAXNAT: 'PAX keb. bukan angka',
  WARN_PCF_ZERO: 'PCF 0/negatif',
  WARN_DIST_ZERO: 'Jarak 0',
  WARN_PAX_OVER_SEAT: 'PAX > kursi',
  WARN_SUM_MISMATCH: 'Jumlah tak cocok',
  WARN_PAXNAT_NEG: 'PAX keb. negatif'
};

const FLAG_DAFTAR = [
  'MISS_FLT_NUMBER', 'MISS_FLT_DATE', 'MISS_ORI', 'MISS_DEST', 'MISS_DIST',
  'MISS_PCF', 'MISS_HOUR', 'MISS_SEAT', 'MISS_PAX', 'MISS_DETAIL', 'MISS_PAXNAT',
  'FORMAT_NAT', 'FORMAT_HOUR', 'FORMAT_NUM_DIST', 'FORMAT_NUM_PCF',
  'FORMAT_NUM_SEAT', 'FORMAT_NUM_PAX', 'FORMAT_NUM_PAXNAT',
  'WARN_PCF_ZERO', 'WARN_DIST_ZERO', 'WARN_PAX_OVER_SEAT',
  'WARN_SUM_MISMATCH', 'WARN_PAXNAT_NEG'
];

// Grafik bantu: batang horizontal sederhana, satu warna, tanpa legenda.
// Tinggi kotak menyesuaikan jumlah baris supaya label tidak bertumpuk.
const grafikMaskapai = {};

function gambarBatang(canvasId, boxId, labels, values, warna, satuan) {
  const cvs = document.getElementById(canvasId);
  const box = document.getElementById(boxId);
  if (!cvs || !box || typeof Chart === 'undefined') return;
  if (grafikMaskapai[canvasId]) grafikMaskapai[canvasId].destroy();
  box.style.height = Math.max(90, 26 + labels.length * 26) + 'px';
  grafikMaskapai[canvasId] = new Chart(cvs, {
    type: 'bar',
    data: {
      labels,
      datasets: [{ data: values, backgroundColor: warna, borderRadius: 4 }]
    },
    options: {
      indexAxis: 'y',
      responsive: true,
      maintainAspectRatio: false,
      plugins: {
        legend: { display: false },
        tooltip: {
          callbacks: {
            label: (ctx) => `${fmt(ctx.raw)} ${satuan}`
          }
        }
      },
      scales: {
        x: { beginAtZero: true, ticks: { font: { size: 9 } }, grid: { color: '#e9edf2' } },
        y: { ticks: { font: { size: 10 } }, grid: { display: false } }
      },
      animation: CHART_ANIM
    }
  });
}

function renderAirlineDetail() {
  const card = document.getElementById('airlineDetailCard');
  if (!card) return;
  const kode = currentAirline();
  if (!D || kode === 'Semua Maskapai') {
    card.classList.add('hidden');
    return;
  }
  const row = Array.isArray(D.scorecard) ? D.scorecard.find((r) => r.airline === kode) : null;
  if (!row) {
    card.classList.add('hidden');
    return;
  }
  card.classList.remove('hidden');
  setText('airlineDetailSubtitle', 'Analisis kualitas data maskapai ' + kode);
  renderBreakdownMaskapai(row);
  renderVsArmada(row, kode);
  renderCadenceMaskapai(kode);
  renderNationalityMaskapai(row);
  renderPesanMaskapai(row, kode);
}

function terdampak(row) {
  const fc = row.flag_counts || {};
  return Object.entries(fc)
    .filter(([, n]) => n > 0)
    .sort((a, b) => b[1] - a[1]);
}

function renderBreakdownMaskapai(row) {
  const box = document.getElementById('airlineBreakdown');
  if (!box) return;
  const daftar = terdampak(row);
  const judul = '<p class="text-[11px] text-slate-400">Diurut menurut jumlah penerbangan terdampak dari ' + fmt(row.flights) + ' penerbangan.</p>';
  if (!daftar.length) {
    const chartBox = document.getElementById('airlineBreakdownChartBox');
    if (chartBox) chartBox.classList.add('hidden');
    if (grafikMaskapai['airlineBreakdownChart']) {
      grafikMaskapai['airlineBreakdownChart'].destroy();
      delete grafikMaskapai['airlineBreakdownChart'];
    }
    box.innerHTML = judul + '<p class="text-xs text-slate-500">Tidak ada masalah berflag pada maskapai ini.</p>';
    return;
  }
  const chartBox = document.getElementById('airlineBreakdownChartBox');
  if (chartBox) chartBox.classList.remove('hidden');
  gambarBatang('airlineBreakdownChart', 'airlineBreakdownChartBox',
    daftar.map(([flag]) => SINGKAT_FLAG[flag] || flag),
    daftar.map(([, n]) => n), '#273c45', 'penerbangan');
  box.innerHTML = judul + daftar.map(([flag, n]) => {
    const bagian = row.flights ? (n / row.flights) * 100 : null;
    return '<div class="flex items-center justify-between gap-2 text-xs text-slate-600">' +
      '<span>' + (ALASAN_FLAG[flag] || flag) + '</span>' +
      '<span class="shrink-0 font-semibold text-navy">' + fmt(n) +
      (bagian == null ? '' : ' (' + formatRateHtml(bagian) + ')') + '</span></div>';
  }).join('');
}

function renderVsArmada(row, kode) {
  const box = document.getElementById('airlineVsFleet');
  if (!box) return;
  const armada = (D && D.metrics) || {};
  const pasangan = [
    ['Kelengkapan', row.kelengkapan, armada.kelengkapan],
    ['Kesesuaian', row.kesesuaian, armada.kesesuaian],
    ['Kewajaran', row.kewajaran, armada.kewajaran],
    ['Keunikan', row.keunikan, armada.keunikan]
  ];
  const cvs = document.getElementById('airlineVsFleetChart');
  const chartBox = document.getElementById('airlineVsFleetChartBox');
  if (cvs && chartBox && typeof Chart !== 'undefined') {
    if (grafikMaskapai['airlineVsFleetChart']) grafikMaskapai['airlineVsFleetChart'].destroy();
    chartBox.style.height = '190px';
    grafikMaskapai['airlineVsFleetChart'] = new Chart(cvs, {
      type: 'bar',
      data: {
        labels: pasangan.map(([nama]) => nama),
        datasets: [
          { label: kode, data: pasangan.map(([, a]) => a), backgroundColor: '#39737a', borderRadius: 4 },
          { label: 'Rata-rata semua maskapai', data: pasangan.map(([, , b]) => b), backgroundColor: '#cf8c48', borderRadius: 4 }
        ]
      },
      options: {
        indexAxis: 'y',
        responsive: true,
        maintainAspectRatio: false,
        plugins: {
          legend: { position: 'bottom', labels: { boxWidth: 10, font: { size: 10 } } },
          tooltip: {
            callbacks: {
              label: (ctx) => (ctx.raw == null ? ctx.dataset.label + ': tidak tersedia'
                : ctx.dataset.label + ': ' + pct(ctx.raw))
            }
          }
        },
        scales: {
          x: { beginAtZero: true, max: 100, ticks: { font: { size: 9 }, callback: (v) => pct(v) }, grid: { color: '#e9edf2' } },
          y: { ticks: { font: { size: 10 } }, grid: { display: false } }
        },
        animation: CHART_ANIM
      }
    });
  }
  box.innerHTML = pasangan.map(([nama, a, b]) => {
    const teksA = a == null ? 'tidak tersedia' : pct(a);
    const teksB = b == null ? 'tidak tersedia' : pct(b);
    let teksBeda = '';
    if (a != null && b != null) {
      const beda = Math.round((a - b) * 10) / 10;
      const tanda = beda > 0 ? '+' : (beda < 0 ? '-' : '');
      const teks = Math.abs(beda).toFixed(1);
      teksBeda = 'selisih ' + tanda + teks + ' poin';
    }
    return '<div class="grid grid-cols-[104px_1fr] items-baseline gap-x-3 border-t border-slate-100 py-1.5 text-xs text-slate-600 first:border-t-0">' +
      '<span>' + nama + '</span>' +
      '<span>' + kode + ' ' + teksA + ' <span class="text-slate-400">· rata-rata semua maskapai ' + teksB +
      (teksBeda ? ' · ' + teksBeda : '') + '</span></span></div>';
  }).join('');
}

function renderCadenceMaskapai(kode) {
  const box = document.getElementById('airlineCadence');
  const note = document.getElementById('airlineCadenceNote');
  const chartBox = document.getElementById('airlineCadenceChartBox');
  if (!box || !note || !chartBox) return;
  const rows = (D && D.daily_by_airline && D.daily_by_airline[kode]) || null;
  if (!rows || !rows.length) {
    chartBox.classList.add('hidden');
    note.classList.remove('hidden');
    box.innerHTML = '';
    return;
  }
  note.classList.add('hidden');
  chartBox.classList.remove('hidden');
  const totalHari = rows.length;
  const daftar = FLAG_DAFTAR.map((flag) => {
    const kolom = 'flag_' + flag.toLowerCase();
    const jumlah = rows.map((r) => Number(r[kolom]) || 0);
    const hari = jumlah.filter((n) => n > 0).length;
    const rata = jumlah.reduce((s, n) => s + n, 0) / totalHari;
    return { flag, hari, rata };
  }).filter((d) => d.hari > 0).sort((a, b) => b.hari - a.hari);
  if (!daftar.length) {
    chartBox.classList.add('hidden');
    box.innerHTML = '<p class="text-xs text-slate-500">Tidak ada kemunculan masalah per hari pada maskapai ini.</p>';
    return;
  }
  gambarBatang('airlineCadenceChart', 'airlineCadenceChartBox',
    daftar.map((d) => SINGKAT_FLAG[d.flag] || d.flag),
    daftar.map((d) => d.hari), '#366b8b', 'hari');
  box.innerHTML = daftar.map((d) => {
    const rata = (Math.round(d.rata * 10) / 10).toString();
    return '<div class="flex items-center justify-between gap-2 text-xs text-slate-600">' +
      '<span>' + (ALASAN_FLAG[d.flag] || d.flag) + '</span>' +
      '<span class="shrink-0 font-semibold text-navy">' + d.hari + ' dari ' + totalHari +
      ' hari <span class="font-normal text-slate-400">(rata-rata ' + rata + '/hari)</span></span></div>';
  }).join('');
}

function renderNationalityMaskapai(row) {
  const box = document.getElementById('airlineNat');
  const chartBox = document.getElementById('airlineNatChartBox');
  if (!box || !chartBox) return;
  const daftar = Array.isArray(row.nationality_top) ? row.nationality_top : [];
  if (!daftar.length) {
    chartBox.classList.add('hidden');
    box.innerHTML = '<p class="text-xs text-slate-500">Tidak ada kode kebangsaan yang salah pada maskapai ini.</p>';
    return;
  }
  chartBox.classList.remove('hidden');
  gambarBatang('airlineNatChart', 'airlineNatChartBox',
    daftar.map((d) => d.code), daftar.map((d) => d.entries), '#cf8c48', 'entri');
  const total = Number(row.nationality_bad_total) || 0;
  box.innerHTML = daftar.map((d) => {
    const bagian = total ? (d.entries / total) * 100 : null;
    return '<div class="flex items-center justify-between gap-2 text-xs text-slate-600">' +
      '<span>Kode "' + d.code + '"</span>' +
      '<span class="shrink-0 font-semibold text-navy">' + fmt(d.entries) + ' entri' +
      (bagian == null ? '' : ' (' + formatRateHtml(bagian) + ')') + '</span></div>';
  }).join('');
}

function renderPesanMaskapai(row, kode) {
  const box = document.getElementById('airlineMessage');
  if (!box) return;
  // Periode berasal dari hasil API.
  const periode = D.meta.month.split('-');
  const namaBulan = BULAN_PENUH[Number(periode[1])] || periode[1] || '';
  const buka = 'Periode ' + namaBulan + ' ' + (periode[0] || '') + ': ' + fmt(row.flights) +
    ' penerbangan tercatat dari maskapai ' + kode + ', skor kualitas data ' +
    Number(row.skor).toFixed(1) + '.';
  const daftar = terdampak(row);
  if (!daftar.length) {
    box.innerHTML = '<p>' + buka + '</p><p class="mt-2">Tidak ada pesan perbaikan: tidak ada masalah berflag pada maskapai ini.</p>';
    return;
  }
  const butir = daftar.map(([flag, n]) => {
    const bagian = row.flights ? (n / row.flights) * 100 : null;
    const rek = REKOMENDASI[flag] || REKOMENDASI_ISI.Warning || '';
    return fmt(n) + ' penerbangan' + (bagian == null ? '' : ' (' + formatRateHtml(bagian) + ')') + ': ' +
      (ALASAN_FLAG[flag] || flag) + '.' + (rek ? ' ' + rek : '');
  });
  box.innerHTML = '<p>' + buka + '</p><ul class="mt-2 space-y-1 list-disc pl-5">' +
    butir.map((b) => '<li>' + b + '</li>').join('') + '</ul>';
}

// Kartu detail maskapai dirender bersama seluruh papan lewat applyFilter()
// bersama hasil API untuk maskapai yang sedang ditampilkan.



const dateTrigger = document.getElementById("datePickerTrigger");
const datePopup = document.getElementById("datePickerPopup");
const dateLabel = document.getElementById("dateRangeLabel");
const monthPickerWrap = document.getElementById("monthPickerWrap");
const dataMonthTrigger = document.getElementById("dataMonthTrigger");
const monthDropdown = document.getElementById("monthDropdown");
const dataMonthInput = document.getElementById("dataMonth");
const startDate = document.getElementById("startDate");
const endDate = document.getElementById("endDate");
const dataMonthDisplay = document.getElementById("dataMonthDisplay");
const startDateDisplay = document.getElementById("startDateDisplay");
const endDateDisplay = document.getElementById("endDateDisplay");

const periodOptions = document.querySelectorAll(".period-option");
const dateHint = document.getElementById("datePickerHint");

let selectedPeriod = "Bulan";
let appliedPeriod = "Bulan";
let publishedMonthValues = [];

let previousDates = {
  start: startDate.value,
  end: endDate.value,
  month: dataMonthInput.value
};

const INDO_MONTH_FORMATTER = new Intl.DateTimeFormat("id-ID", {
  month: "long",
  year: "numeric"
});

function formatMonthIndo(value) {
  if (!value) return "Pilih bulan";
  const [year, month] = value.split("-").map(Number);
  if (!year || !month) return value;
  return INDO_MONTH_FORMATTER.format(new Date(year, month - 1, 1));
}

function formatDate(value) {
  if (!value) return "";
  const [year, month, day] = value.split("-");
  return `${day}/${month}/${year}`;
}

function syncDateDisplays() {
  if (dataMonthDisplay) dataMonthDisplay.textContent = formatMonthIndo(dataMonthInput?.value);
  if (startDateDisplay) startDateDisplay.textContent = startDate.value ? formatDate(startDate.value) : "Pilih tanggal";
  if (endDateDisplay) endDateDisplay.textContent = endDate.value ? formatDate(endDate.value) : "Pilih tanggal";
}

function closeMonthDropdown() {
  monthDropdown?.classList.add("hidden");
  dataMonthTrigger?.setAttribute("aria-expanded", "false");
}

function renderMonthDropdown() {
  if (!monthDropdown) return;
  const items = [];
  for (const month of publishedMonthValues) {
    const active = dataMonthInput?.value === month;
    const option = document.createElement("button");
    option.type = "button";
    option.setAttribute("role", "option");
    option.setAttribute("aria-selected", String(active));
    option.className = `flex w-full cursor-pointer items-center justify-between px-3 py-2 text-left text-sm transition ${
      active
        ? "bg-blue-50 font-semibold text-blue-700"
        : "text-navy hover:bg-blue-50 hover:text-blue-700"
    }`;
    option.textContent = formatMonthIndo(month);
    option.addEventListener("click", () => {
      dataMonthInput.value = month;
      setMonthBounds(month);
      setActivePeriod(selectedPeriod);
      syncDateDisplays();
      closeMonthDropdown();
    });
    items.push(option);
  }
  const otherBtn = document.createElement("button");
  otherBtn.type = "button";
  otherBtn.className = `w-full cursor-pointer px-3 py-2 text-left text-sm text-slate-600 transition hover:bg-blue-50 hover:text-blue-700 ${
    items.length ? "border-t border-gray-100" : ""
  }`;
  otherBtn.textContent = "Pilih bulan lain...";
  otherBtn.addEventListener("click", () => {
    closeMonthDropdown();
    try {
      dataMonthInput?.showPicker?.();
    } catch {
      dataMonthInput?.click();
    }
  });
  items.push(otherBtn);
  monthDropdown.replaceChildren(...items);
}

dataMonthTrigger?.addEventListener("click", () => {
  const opening = monthDropdown?.classList.contains("hidden");
  if (!opening) {
    closeMonthDropdown();
    return;
  }
  renderMonthDropdown();
  monthDropdown.classList.remove("hidden");
  dataMonthTrigger.setAttribute("aria-expanded", "true");
});

document.addEventListener("click", event => {
  if (!monthPickerWrap?.contains(event.target)) {
    closeMonthDropdown();
  }
});

function bindCardPickerOpen(input) {
  if (!input) return;
  let isOpen = false;
  input.addEventListener("click", event => {
    if (isOpen) {
      event.preventDefault();
      isOpen = false;
      return;
    }
    try {
      if (input.showPicker) {
        input.showPicker();
        isOpen = true;
      }
    } catch {
      isOpen = false;
    }
  });
  input.addEventListener("change", () => { isOpen = false; });
  document.addEventListener("pointerdown", event => {
    if (!input.parentElement?.contains(event.target)) isOpen = false;
  });
  document.addEventListener("keydown", event => {
    if (event.key === "Escape") isOpen = false;
  });
}

bindCardPickerOpen(startDate);
bindCardPickerOpen(endDate);
syncDateDisplays();

function updateDateLabel() {
  if (startDate.value && endDate.value) {
    dateLabel.textContent =
      `${formatDate(startDate.value)} - ${formatDate(endDate.value)}`;
  } else if (startDate.value) {
    dateLabel.textContent = formatDate(startDate.value);
  } else {
    dateLabel.textContent = "Pilih Rentang Tanggal";
  }
}

function setActivePeriod(period) {
  selectedPeriod = period;

  periodOptions.forEach(button => {
    const active = button.dataset.period === period;

    button.classList.toggle("bg-navy", active);
    button.classList.toggle("border-navy", active);
    button.classList.toggle("text-white", active);
    button.classList.toggle("bg-white", !active);
    button.classList.toggle("border-gray-200", !active);
    button.classList.toggle("text-navy", !active);
    button.classList.toggle("hover:border-blue-400", !active);
    button.classList.toggle("hover:bg-blue-50/50", !active);
    button.setAttribute("aria-pressed", String(active));
  });

  const start = new Date(startDate.value + "T12:00:00");
  const end = new Date(startDate.value + "T12:00:00");

  if (!startDate.value) {
    syncDateDisplays();
    return;
  }

  if (period === "Hari") {
    endDate.value = startDate.value;
    dateHint.textContent = "Pilih satu tanggal.";
  }

  if (period === "Mingguan") {
    const day = start.getDay();
    const mondayOffset = day === 0 ? -6 : 1 - day;

    start.setDate(start.getDate() + mondayOffset);
    end.setTime(start.getTime());
    end.setDate(end.getDate() + 6);

    startDate.value = toLocalISODate(start);
    endDate.value = toLocalISODate(end);

    const bounds = monthBounds(dataMonthInput.value);
    startDate.value = startDate.value < bounds.start ? bounds.start : startDate.value;
    endDate.value = endDate.value > bounds.end ? bounds.end : endDate.value;
    dateHint.textContent = 'Minggu dibatasi bulan terpilih: ' + formatDate(startDate.value) + ' - ' + formatDate(endDate.value);
  }

  if (period === "Bulan") {
    start.setDate(1);
    end.setFullYear(start.getFullYear(), start.getMonth() + 1, 0);

    startDate.value = toLocalISODate(start);
    endDate.value = toLocalISODate(end);

    dateHint.textContent = "Pilih satu bulan kalender.";
  }

  syncDateDisplays();
}

function toLocalISODate(date) {
  const year = date.getFullYear();
  const month = String(date.getMonth() + 1).padStart(2, "0");
  const day = String(date.getDate()).padStart(2, "0");

  return `${year}-${month}-${day}`;
}

dateTrigger.addEventListener("click", () => {
  // Klik ulang tombol tanggal = tutup sekaligus batalkan, sama seperti X dan Batal.
  if (!datePopup.classList.contains("hidden")) {
    closePopup();
    return;
  }

  previousDates = {
    start: startDate.value,
    end: endDate.value,
    month: dataMonthInput.value
  };

  setActivePeriod(appliedPeriod);
  startDate.value = previousDates.start; endDate.value = previousDates.end;
  syncDateDisplays();
  datePopup.classList.remove("hidden");
  dateTrigger.setAttribute("aria-expanded", "true");
});

document.getElementById("closeDatePicker").addEventListener("click", closePopup);
document.getElementById("cancelDatePicker").addEventListener("click", closePopup);

function closePopup() {
  closeMonthDropdown();
  startDate.value = previousDates.start;
  endDate.value = previousDates.end;
  dataMonthInput.value = previousDates.month;
  if (previousDates.month) setMonthBounds(previousDates.month, false);
  syncDateDisplays();

  datePopup.classList.add("hidden");
  dateTrigger.setAttribute("aria-expanded", "false");
}

periodOptions.forEach(button => {
  button.addEventListener("click", () => {
    setActivePeriod(button.dataset.period);
  });
});

startDate.addEventListener("change", () => {
  if (selectedPeriod === "Hari") {
    endDate.value = startDate.value;
  }

  if (selectedPeriod === "Mingguan" || selectedPeriod === "Bulan") {
    setActivePeriod(selectedPeriod);
  }
  syncDateDisplays();
});

endDate.addEventListener("change", () => {
  // Saat memilih rentang manual, validasi tanggal saat diterapkan.
  if (selectedPeriod === "Hari") {
    startDate.value = endDate.value;
  }
  syncDateDisplays();
});

document.getElementById("applyDatePicker").addEventListener("click", async () => {
  if (!startDate.value || !endDate.value) {
    alert("Silakan pilih tanggal mulai dan tanggal selesai.");
    return;
  }

  if (startDate.value > endDate.value) {
    alert("Tanggal mulai tidak boleh melebihi tanggal selesai.");
    return;
  }

  const month = document.getElementById('dataMonth').value;
  if (!/^\d{4}-\d{2}$/.test(month)) { alert('Pilih bulan data.'); return; }
  const bounds = monthBounds(month);
  if (startDate.value < bounds.start || endDate.value > bounds.end) {
    alert('Rentang harus berada pada bulan terpilih.'); return;
  }
  const dates = { start: startDate.value, end: endDate.value };
  const changed = month !== activeMonth;
  appliedPeriod = selectedPeriod;
  if (changed) {
    const pending = loadData(month);
    const requestToken = overviewToken;
    const loaded = await pending;
    if (requestToken !== overviewToken) return;
    if (loaded) renderSelects();
  }
  activeMonth = month;
  activeDates = dates;
  startDate.value = dates.start; endDate.value = dates.end;
  updateDateLabel();
  if (D) { renderAll(); await applyFilter(); }

  datePopup.classList.add("hidden");
  dateTrigger.setAttribute("aria-expanded", "false");


});

updateDateLabel();
setActivePeriod("Bulan");

// Catatan: UI periode lama (#periodFilter dan wrapper #startDateWrapper /
// #endDateWrapper) sudah diganti dengan pemilih tanggal berbasis popup
// (datePickerTrigger/Popup + tombol .period-option). Blok pengalih rentang
// versi lama yang memakai ID itu sudah tidak ada di HTML; memanggilnya
// melempar TypeError saat load dan menghentikan inisialisasi fitur lain
// (termasuk tabel Skor Kualitas), jadi sudah dihapus.



// Menu "Save As" tabel Skor Kualitas: tutup dipanggil dari handler export.
function closeSaveAsMenu() {
  const menu = document.getElementById("saveAsMenu");
  if (menu) menu.style.display = "none";
}
// Klik di luar menu menutupnya; klik tombol/isi menu tidak (menggantung toggle inline).
document.addEventListener("click", (event) => {
  const menu = document.getElementById("saveAsMenu");
  const wrapper = menu ? menu.closest(".relative") : null;
  if (menu && menu.style.display === "block" && wrapper && !wrapper.contains(event.target)) {
    menu.style.display = "none";
  }
});


document.addEventListener("DOMContentLoaded", () => {
  const table = document.getElementById("airlineScoreTable");
  if (!table) return;
  const tbody = document.getElementById("airlineScoreBody");
  const searchInput = document.getElementById("airlineScoreSearch");
  const rowsSelect = document.getElementById("airlineRowsPerPage");
  const pageInput = document.getElementById("airlinePageInput");
  const pageInfo = document.getElementById("airlinePageInfo");
  const emptyMessage = document.getElementById("airlineScoreEmpty");

  // const saveAsButton = document.getElementById("saveAsButton");
  // const saveAsMenu = document.getElementById("saveAsMenu");

  const firstButton = document.getElementById("airlineFirstPage");
  const prevButton = document.getElementById("airlinePrevPage");
  const nextButton = document.getElementById("airlineNextPage");
  const lastButton = document.getElementById("airlineLastPage");

  const exportCSVButton = document.getElementById("exportCSV");
  const exportXLSXButton = document.getElementById("exportXLSX");

  // Validasi elemen HTML.
  const requiredElements = [
    table, tbody, searchInput, rowsSelect, pageInput,
    pageInfo, emptyMessage,
    firstButton, prevButton, nextButton, lastButton,
    exportCSVButton, exportXLSXButton
  ];

  if (requiredElements.some(element => !element)) {
    console.error(
      "Airline Score: Ada elemen HTML yang belum tersedia. Periksa kembali ID elemen."
    );
    return;
  }

  let currentPage = 1;
  let allRows = [];
  let barisData = [];

  // Keadaan menu: Urutkan = arah (selalu aktif, bawaan Tertinggi);
  // Filter = kolom dasar urutan (bawaan Skor). Tidak ada baris yang
  // disembunyikan: semua maskapai selalu tampil.
  let sortAktif = "desc";
  let filterAktif = "skor";

  const NAMA_KUNCI_FILTER = {
    skor: "Skor Keseluruhan", total: "Total Data", completeness: "Kelengkapan",
    conformity: "Kesesuaian", reasonableness: "Kewajaran",
    uniqueness: "Keunikan", validity: "Valid"
  };
  const NAMA_SORT = { desc: "Tertinggi", asc: "Terendah", az: "A-Z", za: "Z-A" };

  const angkaDari = (x) => {
    const n = Number(x);
    return (x == null || Number.isNaN(n)) ? -Infinity : n;
  };
  function dasarBersih(r) {
    return Math.max(0, (Number(r.flights) || 0) - (Number(r.dup_rows) || 0));
  }

  // Nilai tiap kolom yang dipakai sebagai dasar urutan.
  const NILAI_KOLOM = {
    skor: (r) => hasMetricCounts(r.metric_counts) ? angkaDari(r.skor) : -Infinity,
    total: (r) => angkaDari(r.flights),
    completeness: (r) => hasMetricCounts(r.metric_counts) ? angkaDari(r.kelengkapan) : -Infinity,
    conformity: (r) => hasMetricCounts(r.metric_counts) ? angkaDari(r.kesesuaian) : -Infinity,
    reasonableness: (r) => hasMetricCounts(r.metric_counts) ? angkaDari(r.kewajaran) : -Infinity,
    uniqueness: (r) => hasMetricCounts(r.metric_counts) ? angkaDari(r.keunikan) : -Infinity,
    validity: (r) => {
      const d = dasarBersih(r);
      return d > 0 ? (Number(r.valid) || 0) / d * 100 : -Infinity;
    }
  };

  function bandingkan(a, b) {
    if (sortAktif === "az") return String(a.airline ?? "").localeCompare(String(b.airline ?? ""));
    if (sortAktif === "za") return String(b.airline ?? "").localeCompare(String(a.airline ?? ""));
    const nilai = NILAI_KOLOM[filterAktif] || NILAI_KOLOM.skor;
    const va = nilai(a), vb = nilai(b);
    return sortAktif === "asc" ? va - vb : vb - va;
  }

  // "-" bila metrik tidak tersedia.
  const cellPct = (v) =>
    (v === null || v === undefined || Number.isNaN(v))
      ? "-"
      : `${String(v)}%`;

  const angkaNum = (x) => {
    if (x === null || x === undefined) return "-";
    const n = Number(x);
    return Number.isFinite(n) ? fmt(n) : "-";
  };
  const persenSatu = (v) => {
    if (v === null || v === undefined) return "-";
    const n = Number(v);
    return Number.isFinite(n) ? `${n.toFixed(1)}%` : "-";
  };
  const selMetrik = (row, key) => {
    const count = row.metric_counts?.[key];
    if (!count) return "-";
    return `${angkaNum(count.passed)}/${angkaNum(count.eligible)} (${persenSatu(metricPercent(count))})`;
  };

  function buildRows() {
    const rows = ((D && Array.isArray(D.scorecard)) ? D.scorecard : []).slice().sort(bandingkan);
    const note = document.getElementById('airlineScoreMetricNote');
    if (note) note.classList.toggle('hidden', !rows.length || rows.every(r => hasMetricCounts(r.metric_counts)));
    tbody.innerHTML = rows.map(r => {
      const flights = Number(r.flights) || 0;
      const dup = Number(r.dup_rows) || 0;
      const dasar = dasarBersih(r);
      const validPct = dasar > 0 ? (Number(r.valid) || 0) / dasar * 100 : null;
      const skor = hasMetricCounts(r.metric_counts) ? r.skor : null;
      return `
      <tr class="border-b border-gray-300 text-center hover:bg-slate-50" data-airline="${r.airline ?? ""}">
        <td class="px-3 py-3"></td>
        <td class="whitespace-nowrap px-3 py-3 font-medium">${r.airline ?? "-"}</td>
        <td class="whitespace-nowrap px-3 py-3 text-right tabular-nums">${angkaNum(flights)}</td>
        <td class="whitespace-nowrap px-3 py-3 text-right tabular-nums">${selMetrik(r, 'kelengkapan')}</td>
        <td class="whitespace-nowrap px-3 py-3 text-right tabular-nums">${selMetrik(r, 'kesesuaian')}</td>
        <td class="whitespace-nowrap px-3 py-3 text-right tabular-nums">${selMetrik(r, 'kewajaran')}</td>
        <td class="whitespace-nowrap px-3 py-3 text-right tabular-nums">${selMetrik(r, 'keunikan')}</td>
        <td class="whitespace-nowrap px-3 py-3 text-right tabular-nums">${angkaNum(r.valid)} (${persenSatu(validPct)})</td>
        <td class="whitespace-nowrap px-3 py-3 text-right tabular-nums">${cellPct(skor)}</td>
      </tr>`;
    }).join("");
    allRows = Array.from(tbody.querySelectorAll("tr"));
    barisData = rows;
  }

  // Menu menandai keadaan: item aktip dapat tanda centang dan latar terang,
  // label tombol menyebut keadaannya ("Urutkan: Tertinggi", "Filter: Total").
  // Filter = pilih kolom dasar urutan; A-Z/Z-A mengabaikan kolom sehingga
  // kontrol Filter disembunyikan saat itu.
  function perbaruiTanda() {
    document.querySelectorAll("#sortMenu [data-sort], #filterMenu [data-field]").forEach(b => {
      if (!b.dataset.label) b.dataset.label = b.textContent.trim();
      const kunci = b.dataset.sort !== undefined ? b.dataset.sort : b.dataset.field;
      const keadaan = b.dataset.sort !== undefined ? sortAktif : filterAktif;
      const aktip = kunci === keadaan;
      b.classList.toggle("bg-slate-100", aktip);
      b.classList.toggle("font-semibold", aktip);
      b.classList.toggle("text-navy", aktip);
      b.textContent = (aktip ? "✓ " : "") + b.dataset.label;
    });
    const set = (id, teks) => { const el = document.getElementById(id); if (el) el.textContent = teks; };
    set("sortText", `Urutkan: ${NAMA_SORT[sortAktif]}`);
    set("filterText", `Filter: ${NAMA_KUNCI_FILTER[filterAktif] || "Skor"}`);
    const filterWrap = document.getElementById("filterWrap");
    if (filterWrap) filterWrap.style.display = (sortAktif === "az" || sortAktif === "za") ? "none" : "";
    if (filterWrap && (sortAktif === "az" || sortAktif === "za")) {
      const menu = document.getElementById("filterMenu");
      if (menu) menu.classList.add("hidden");
    }
  }

  buildRows();
  perbaruiTanda();

  // Segarkan tabel setelah "Jalankan Pengecekan" selesai (scorecard diperbarui).
  window.airlineScoreRefresh = () => {
    buildRows();
    currentPage = 1;
    renderTable();
  };

  // Jembatan untuk handler menu yang berada di luar closure ini.
  window.urutTabelSkor = (mode) => {
    const sebelumnyaKode = (sortAktif === "az" || sortAktif === "za");
    sortAktif = mode || "desc";
    // Kolom hanya kembali ke Skor (bawaan) saat Urutkan balik dari A-Z/Z-A,
    // bukan setiap kali arah berganti.
    if (sebelumnyaKode && sortAktif !== "az" && sortAktif !== "za") filterAktif = "skor";
    perbaruiTanda();
    buildRows();
    currentPage = 1;
    renderTable();
  };
  window.saringTabelSkor = (kunci) => {
    filterAktif = kunci || "skor";
    perbaruiTanda();
    buildRows();
    currentPage = 1;
    renderTable();
  };

  // Ambil data sesuai kata kunci pencarian.
  function getFilteredRows() {
    const keyword = searchInput.value.trim().toLowerCase();

    return allRows.filter(row =>
      row.textContent.toLowerCase().includes(keyword)
    );
  }

  // Render tabel dan pagination.
  function renderTable() {
    const filteredRows = getFilteredRows();
    const rowsPerPage = Math.max(1, Number(rowsSelect.value) || 3);

    const totalPages = Math.max(
      1,
      Math.ceil(filteredRows.length / rowsPerPage)
    );

    currentPage = Math.min(
      Math.max(1, currentPage),
      totalPages
    );

    const startIndex = (currentPage - 1) * rowsPerPage;
    const visibleRows = filteredRows.slice(
      startIndex,
      startIndex + rowsPerPage
    );

    // Sembunyikan semua baris.
    allRows.forEach(row => {
      row.classList.add("hidden");
    });

    // Tampilkan baris sesuai halaman.
    visibleRows.forEach((row, index) => {
      row.classList.remove("hidden");
      row.cells[0].textContent = startIndex + index + 1;
    });

    // Pesan jika data tidak ditemukan.
    emptyMessage.classList.toggle(
      "hidden",
      filteredRows.length > 0
    );

    table.classList.toggle(
      "hidden",
      filteredRows.length === 0
    );

    // Informasi halaman.
    pageInput.value = currentPage;
    pageInput.max = totalPages;
    pageInfo.textContent = `dari ${totalPages}`;

    // Status tombol navigasi.
    firstButton.disabled = currentPage === 1;
    prevButton.disabled = currentPage === 1;
    nextButton.disabled = currentPage === totalPages;
    lastButton.disabled = currentPage === totalPages;

    [firstButton, prevButton, nextButton, lastButton].forEach(button => {
      button.classList.toggle("opacity-30", button.disabled);
      button.classList.toggle("cursor-not-allowed", button.disabled);
    });
  }

  // Pencarian maskapai.
  searchInput.addEventListener("input", () => {
    currentPage = 1;
    renderTable();
  });

  // Jumlah baris per halaman.
  rowsSelect.addEventListener("change", () => {
    currentPage = 1;
    renderTable();
  });

  // Navigasi halaman.
  firstButton.addEventListener("click", () => {
    currentPage = 1;
    renderTable();
  });

  prevButton.addEventListener("click", () => {
    if (currentPage > 1) currentPage--;
    renderTable();
  });

  nextButton.addEventListener("click", () => {
    currentPage++;
    renderTable();
  });

  lastButton.addEventListener("click", () => {
    currentPage = Math.ceil(
      getFilteredRows().length / Number(rowsSelect.value)
    );
    renderTable();
  });

  // Input nomor halaman secara manual.
  pageInput.addEventListener("change", () => {
    const totalPages = Math.max(
      1,
      Math.ceil(
        getFilteredRows().length / Number(rowsSelect.value)
      )
    );

    const requestedPage = Number(pageInput.value);

    currentPage = Number.isFinite(requestedPage)
      ? Math.min(Math.max(1, Math.floor(requestedPage)), totalPages)
      : 1;

    renderTable();
  });



  // Ekspor angka murni desimal TITIK (konvensi US), tanpa tanda %; kolom
  // mengikuti tabel; mencakup filter, urutan, dan pencarian aktif.
  function getExportData() {
    const angka = (x) => {
      if (x === null || x === undefined) return "";
      const n = Number(x);
      return Number.isFinite(n) ? n : "";
    };
    const satu = (v) => v !== null && v !== undefined && Number.isFinite(Number(v))
      ? Number(Number(v).toFixed(1)) : "";
    const hitunganMetrik = (r, key) => {
      const count = r.metric_counts?.[key];
      return count ? [angka(count.passed), angka(count.eligible), satu(metricPercent(count))] : ["", "", ""];
    };
    const rows = barisData.map((r, i) => {
      const flights = angka(r.flights);
      const dasar = Math.max(0, Number(r.flights || 0) - Number(r.dup_rows || 0));
      const validPct = dasar > 0 ? Number(r.valid || 0) / dasar * 100 : null;
      return [
        i + 1,
        String(r.airline ?? ""),
        flights,
        ...hitunganMetrik(r, 'kelengkapan'),
        ...hitunganMetrik(r, 'kesesuaian'),
        ...hitunganMetrik(r, 'kewajaran'),
        ...hitunganMetrik(r, 'keunikan'),
        angka(r.valid), satu(validPct),
        hasMetricCounts(r.metric_counts) ? angka(r.skor) : ""
      ];
    });
    const headers = [
      "No.", "Kode Maskapai", "Total",
      "Kelengkapan (lolos)", "Kelengkapan (diperiksa)", "Kelengkapan (%)",
      "Kesesuaian (lolos)", "Kesesuaian (diperiksa)", "Kesesuaian (%)",
      "Kewajaran (lolos)", "Kewajaran (diperiksa)", "Kewajaran (%)",
      "Keunikan (lolos)", "Keunikan (total)", "Keunikan (%)",
      "Valid (jumlah)", "Valid (%)",
      "Skor"
    ];
    return [headers, ...rows];
  }

  // Unduh file melalui browser.
  function downloadBlob(blob, filename) {
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");

    link.href = url;
    link.download = filename;

    document.body.appendChild(link);
    link.click();
    link.remove();

    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  // EKSPOR CSV.
  exportCSVButton.addEventListener("click", () => {
    const data = getExportData();

    if (data.length <= 1) {
      alert("Tidak ada data maskapai untuk diekspor.");
      return;
    }

    const csv = data.map(row =>
      row.map(value =>
        `"${String(value).replace(/"/g, '""')}"`
      ).join(",")
    ).join("\r\n");

    const blob = new Blob(
      ["\uFEFF" + csv],
      { type: "text/csv;charset=utf-8;" }
    );

    downloadBlob(
      blob,
      "skor_kualitas_data_maskapai.csv"
    );

    closeSaveAsMenu();
  });

  // EKSPOR XLSX.
  exportXLSXButton.addEventListener("click", () => {
    if (typeof XLSX === "undefined") {
      alert(
        "Library SheetJS belum dimuat. Periksa koneksi internet atau konfigurasi library."
      );
      return;
    }

    const data = getExportData();

    if (data.length <= 1) {
      alert("Tidak ada data maskapai untuk diekspor.");
      return;
    }

    const worksheet = XLSX.utils.aoa_to_sheet(data);

    worksheet["!cols"] = [
      { wch: 6 },
      { wch: 15 },
      { wch: 9 },
      { wch: 16 }, { wch: 14 },
      { wch: 16 }, { wch: 14 },
      { wch: 16 }, { wch: 14 },
      { wch: 15 }, { wch: 13 },
      { wch: 12 }, { wch: 10 },
      { wch: 8 }
    ];

    const workbook = XLSX.utils.book_new();

    XLSX.utils.book_append_sheet(
      workbook,
      worksheet,
      "Skor Kualitas Data"
    );

    XLSX.writeFile(
      workbook,
      "skor_kualitas_data_maskapai.xlsx"
    );

    closeSaveAsMenu();
  });

  // Render pertama kali.
  renderTable();
});




const sortButton = document.getElementById("sortButton");
const filterButton = document.getElementById("filterButton");
const sortMenu = document.getElementById("sortMenu");
const filterMenu = document.getElementById("filterMenu");

function toggleMenu(menu) {
  if (!menu) return;
  const isHidden = menu.classList.contains("hidden");
  sortMenu?.classList.add("hidden");
  filterMenu?.classList.add("hidden");
  if (isHidden) menu.classList.remove("hidden");
}

sortButton?.addEventListener("click", () => toggleMenu(sortMenu));
filterButton?.addEventListener("click", () => toggleMenu(filterMenu));

// Didelegasikan ke bridge yang dipasang saat init tabel skor di atas.
function sortAirlineTable(mode) {
  window.urutTabelSkor?.(mode);
}
function sortAirlineByField(field) {
  window.saringTabelSkor?.(field);
}

document.querySelectorAll("[data-sort]").forEach(button => {
  button.addEventListener("click", () => {
    sortMenu?.classList.add("hidden");
    sortAirlineTable(button.dataset.sort);
  });
});

document.querySelectorAll("[data-field]").forEach(button => {
  button.addEventListener("click", () => {
    filterMenu?.classList.add("hidden");
    sortAirlineByField(button.dataset.field);
  });
});

// Tutup dropdown jika klik di luar
document.addEventListener("click", event => {
  if (!event.target.closest("#sortButton") &&
      !event.target.closest("#filterButton") &&
      !event.target.closest("#sortMenu") &&
      !event.target.closest("#filterMenu")) {
    sortMenu?.classList.add("hidden");
    filterMenu?.classList.add("hidden");
  }
});

function setMonthBounds(month, reset = true) {
  const bounds = monthBounds(month);
  startDate.min = endDate.min = bounds.start;
  startDate.max = endDate.max = bounds.end;
  if (reset) { startDate.value = bounds.start; endDate.value = bounds.end; }
  syncDateDisplays();
}
dataMonthInput.addEventListener('change', event => {
  if (event.target.value) { setMonthBounds(event.target.value); setActivePeriod(selectedPeriod); }
  syncDateDisplays();
});

function findingMarkup(f, i) {
    // Dua penanda: kelengkapan (netral/merah) dan isi (hijau/biru/amber).
    // Semua masalah setara: dijalankan sebagai daftar, tanpa yang disebut utama.
    const masalah = Array.isArray(f.problems) && f.problems.length ? f.problems : [String(f.detail || f.isi || '')];
    const reks = (Array.isArray(f.flags) ? f.flags : []).map(k => REKOMENDASI[k]).filter(Boolean);
    const daftarRek = reks.length ? reks : (REKOMENDASI_ISI[f.isi] ? [REKOMENDASI_ISI[f.isi]] : []);
    const jumlah = masalah.length === 1 ? '1 masalah' : `${masalah.length} masalah`;
    const bersihTotal = !!f.lengkap && f.isi === 'Valid' && !f.dup;
    const pilKel = f.lengkap ? 'lengkap' : 'tidak-lengkap';
    const pilIsi = { 'Valid': 'valid', 'Tidak Sesuai': 'tidak-sesuai', 'Warning': 'warning', 'Tidak Dinilai': 'tidak-dinilai' }[f.isi] || 'valid';
    const ikon = IKON_PANEL[f.isi] || IKON_PANEL.Warning;
    const [kode = '-', tgl = '-'] = String(f.title || '-').split(' - ').map(s => s.trim());
    const pil = (cls, teks) => `<span class="status-pill ${cls} block w-full text-center">${teks}</span>`;
    const segs = findingsState.teknis && f.teknis ? segmenTeknis(f) : null;
    return `
    <tr class="finding-item hover:bg-slate-50" data-lengkap="${!!f.lengkap}" data-isi="${f.isi || 'Valid'}">
      <td class="px-2 py-2.5 text-sm font-medium text-navy">${kode}</td>
      <td class="px-2 py-2.5 text-sm">${tgl}</td>
      <td class="px-2 py-2.5 text-sm">${f.airline || '-'}</td>
      <td class="px-2 py-2 text-left text-[12px] leading-relaxed">${segs
        ? `<span class="font-mono text-[11px] tabular-nums text-slate-600">${segs.length ? segs.join(' · ') : 'bersih'}</span>`
        : (f.detail || '-')}</td>
      <td class="px-2 py-2">
        <span class="flex flex-col gap-1 px-2">
          ${pil(pilKel, f.lengkap ? 'Lengkap' : 'Tidak Lengkap')}
          ${pil(pilIsi, f.isi || 'Valid')}
        </span>
      </td>
      <td class="px-2 py-2">
        <button type="button" class="finding-detail-btn flex h-8 w-8 mx-auto items-center justify-center rounded-full text-blue-500 transition hover:bg-blue-50 hover:text-blue-700 active:scale-90" aria-expanded="false" title="Lihat detail penerbangan">
          <svg aria-hidden="true" xmlns="http://www.w3.org/2000/svg" class="h-6 w-6" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="2">
            <circle cx="12" cy="12" r="9"></circle>
            <path stroke-linecap="round" stroke-linejoin="round" d="M12 11v5m0-8h.01"></path>
          </svg>
        </button>
      </td>
    </tr>
    <tr class="finding-panel-row" data-row="${i}">
      <td colspan="6" class="p-0">
        <div class="finding-panel hidden mb-2 rounded-xl border border-slate-200 bg-white p-4 text-left">
        <div class="flex flex-wrap items-start justify-between gap-3">
          <div>
            <h3 class="text-base font-semibold text-navy">Kesimpulan Analisis Data</h3>
            <p class="mt-1 text-xs text-slate-500">Ringkasan hasil pemeriksaan data penerbangan</p>
          </div>
          <span class="flex shrink-0 items-center gap-2">
            <span class="status-pill ${pilKel} w-28 text-center whitespace-nowrap">${f.lengkap ? 'Lengkap' : 'Tidak Lengkap'}</span>
            <span class="status-pill ${pilIsi} w-28 text-center whitespace-nowrap">${f.isi || 'Valid'}</span>
          </span>
        </div>
        <div class="mt-4 grid grid-cols-1 gap-3 sm:grid-cols-2">
          <div class="flex items-center gap-3 rounded-lg border border-slate-200 bg-slate-50 p-3">
            <div class="flex h-11 w-11 shrink-0 items-center justify-center rounded-lg ${ikon}">
              <svg xmlns="http://www.w3.org/2000/svg" class="h-5 w-5" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="1.8">
                <path stroke-linecap="round" stroke-linejoin="round" d="M12 9v4m0 4h.01M10.3 3.86 1.82 18.5A1.75 1.75 0 0 0 3.34 21h17.32a1.75 1.75 0 0 0 1.52-2.5L13.7 3.86a1.96 1.96 0 0 0-3.4 0Z"/>
              </svg>
            </div>
            <div>
              <p class="text-base font-semibold leading-tight text-navy">${bersihTotal ? 'Tidak ada masalah' : jumlah}</p>
              <p class="mt-1 text-xs text-slate-500">${bersihTotal ? 'Hasil pemeriksaan' : 'Temuan tercatat'}</p>
            </div>
          </div>
          <div class="flex items-center gap-3 rounded-lg border border-slate-200 bg-slate-50 p-3">
            <div class="flex h-11 w-11 shrink-0 items-center justify-center rounded-lg ${ikon}">
              <svg xmlns="http://www.w3.org/2000/svg" class="h-5 w-5" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="1.8">
                <path stroke-linecap="round" stroke-linejoin="round" d="M12 3v18m-7-5 7 5 7-5M5 8l7-5 7 5"/>
              </svg>
            </div>
            <div>
              <p class="text-base font-semibold text-navy">${f.route}</p>
              <p class="mt-1 text-xs text-slate-500">Maskapai ${f.airline}</p>
            </div>
          </div>
        </div>
        <div class="mt-4">
          <h4 class="text-sm font-semibold text-navy">Ringkasan</h4>
          ${bersihTotal
            ? `<p class="mt-1.5 text-sm leading-relaxed text-slate-600">${masalah[0]}</p>`
            : `<ul class="mt-1.5 space-y-1 list-disc pl-5 text-sm leading-relaxed text-slate-600">${masalah.map(m => `<li>${m}</li>`).join('')}</ul>`}
          ${f.isi === 'Tidak Dinilai' ? '<p class="mt-2 text-xs text-slate-500">Catatan: sebagian pemeriksaan isi belum bisa dijalankan karena field yang kosong; lengkapi dulu, penilaian isi menyusul.</p>' : ''}
        </div>
        ${daftarRek.length ? `
        <div class="mt-4 rounded-lg border border-blue-100 bg-blue-50/70 p-3">
          <div class="flex items-center gap-2">
            <svg xmlns="http://www.w3.org/2000/svg" class="h-5 w-5 shrink-0 text-blue-700" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="1.8">
              <path stroke-linecap="round" stroke-linejoin="round" d="M9 12.75 11.25 15 15 9.75M12 3l2.1 2.1 2.97-.03.03 2.97L19.2 10.2l-1.5 2.57 1.5 2.58-2.1 2.1.03 2.97-2.97-.03L12 22.5l-2.1-2.1-2.97.03-.03-2.97-2.1-2.1 1.5-2.58-1.5-2.57 2.1-2.1-.03-2.97 2.97.03L12 3Z"/>
            </svg>
            <h4 class="text-sm font-semibold text-blue-900">Rekomendasi Tindakan</h4>
          </div>
          <ul class="mt-2 space-y-1 list-disc pl-5 text-sm leading-relaxed text-slate-700">${daftarRek.map(r => `<li>${r}</li>`).join('')}</ul>
        </div>` : ''}
        ${f.dup ? blokDupPanel(f) : ''}
        ${f.teknis ? blokTeknisPanel(f) : ''}
        </div>
      </td>
    </tr>`;
}


// --- Pop up konfirmasi pengecekan ---
const runCheckButton = document.getElementById("runCheck");
const confirmCheckModal = document.getElementById("confirmCheckModal");
const confirmCheckButton = document.getElementById("confirmCheck");
const cancelCheckButton = document.getElementById("cancelCheck");

function openConfirmCheck() {
  if (!confirmCheckModal) return;
  const desc = document.getElementById("confirmCheckDesc");
  if (desc) {
    const monthVal = document.getElementById("dataMonth")?.value || activeMonth;
    const periode = monthVal ? formatMonthIndo(monthVal) : "terpilih";
    desc.textContent = `Pengecekan simulasi akan memproses ulang data periode ${periode} dan memperbarui hasil di dashboard. Operasi rutin tetap dijalankan otomatis oleh Task Scheduler.`;
  }
  confirmCheckModal.classList.remove("hidden");
  confirmCheckModal.classList.add("flex");
  cancelCheckButton?.focus();
}

function closeConfirmCheck({ restoreFocus = true } = {}) {
  if (!confirmCheckModal) return;
  confirmCheckModal.classList.add("hidden");
  confirmCheckModal.classList.remove("flex");
  if (restoreFocus) runCheckButton?.focus();
}

cancelCheckButton?.addEventListener("click", () => closeConfirmCheck());

confirmCheckButton?.addEventListener("click", () => {
  closeConfirmCheck({ restoreFocus: false });
  startRunCheck();
});

confirmCheckModal?.addEventListener("click", (event) => {
  if (event.target === confirmCheckModal) closeConfirmCheck();
});

document.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && confirmCheckModal && !confirmCheckModal.classList.contains("hidden")) {
    closeConfirmCheck();
  }
});

const airlineBreakdownChart = new Chart(ctx, {
  type: "bar",

  data: {
    // Pertahankan konfigurasi data yang sudah ada
  },

  options: {
    responsive: true,
    maintainAspectRatio: false,

    // Pertahankan scales dan plugins yang sudah ada
  }
});     

new Chart(document.getElementById("qualityTrend"), {
  type: "line",
  data: {
    labels: labels,
    datasets: datasets
  },
    
options: {
  responsive: true,
  maintainAspectRatio: false,
  resizeDelay: 100,
  interaction: { mode: "index", intersect: false },
  plugins: {
    legend: {
      position: "bottom",
      labels: {
        usePointStyle: true,
        boxWidth: 18,
        padding: 10,
        font: { size: 10 }
      }
    },
    tooltip: { mode: "index", intersect: false }
  },
  scales: {
    x: {
      grid: { display: false },
      ticks: { maxTicksLimit: 7, maxRotation: 35, font: { size: 10 } }
    },
    y: {
      min: 0,
      max: 100,
      ticks: {
        stepSize: 20,
        callback: value => value + "%",
        font: { size: 10 }
      },
      grid: { color: "rgba(148,163,184,0.15)" }
    }
  }
}

  }
);


const qualityTrend = new Chart(document.getElementById("qualityTrend"), {
  type: "line",
  data: {
    labels: labels,
    datasets: datasets
  },
  options: {
    responsive: true,
    maintainAspectRatio: false,
    resizeDelay: 100,
    interaction: { mode: "index", intersect: false },
    plugins: {
      legend: {
        position: "bottom",
        labels: { usePointStyle: true, boxWidth: 18, padding: 10, font: { size: 10 } }
      },
      tooltip: { mode: "index", intersect: false }
    },
    scales: {
      x: {
        grid: { display: false },
        ticks: { maxTicksLimit: 7, maxRotation: 35, font: { size: 10 } }
      },
      y: {
        min: 0, max: 100,
        ticks: { stepSize: 20, callback: value => value + "%", font: { size: 10 } },
        grid: { color: "rgba(148,163,184,0.15)" }
      }
    }
  }
});
