// Data: API langsung bila hidup, fallback snapshot (window.DASHBOARD_DATA)
const API_BASE = location.protocol.startsWith('http') ? '' : 'http://localhost:8000';
let D = window.DASHBOARD_DATA || null;

const chartFont = {
  family: 'Poppins',
  size: 11
};

const commonGrid = {
  color: 'rgba(24,59,104,.12)',
  drawBorder: false
};

const fmt = (n) => Number(n).toLocaleString('id-ID');
const pct = (n) => `${Number(n).toLocaleString('id-ID', { maximumFractionDigits: 1 })}%`;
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
  const t = document.querySelector('.filter-tab.active');
  return t ? t.dataset.period : 'Bulan';
}

// Rentang tanggal sesuai grain: Hari = tanggal mulai saja,
// Mingguan = mulai..min(akhir, mulai+6), Bulan = mulai..akhir
function windowRange() {
  const grain = getGrain();
  const start = document.getElementById('startDate')?.value || null;
  let end = document.getElementById('endDate')?.value || null;
  if (grain === 'Hari') {
    end = start;
  } else if (grain === 'Mingguan' && start) {
    const d = new Date(start + 'T00:00:00');
    d.setDate(d.getDate() + 6);
    const hi = d.toISOString().slice(0, 10);
    end = end && end < hi ? end : hi;
  }
  return { start, end };
}

function windowRows() {
  if (!D) return [];
  const { start, end } = windowRange();
  return [...D.daily]
    .sort((a, b) => a.tanggal.localeCompare(b.tanggal))
    .filter(r => (!start || r.tanggal >= start) && (!end || r.tanggal <= end));
}

// Tampilan terfilter: KPI/metrik dari ringkasan harian pada rentang terpilih.
// Rentang penuh = data utuh apa adanya.
function windowView() {
  const rows = windowRows();
  if (!rows.length) return null;
  if (rows.length === D.daily.length) return D;
  const sum = (k) => rows.reduce((s, r) => s + (Number(r[k]) || 0), 0);
  const total = sum('total'), pax = sum('pax');
  const valid = sum('valid'), warning = sum('warning'), invalid = sum('invalid');
  const dup = sum('duplikat');
  const base = Math.max(0, total - dup);
  const wavg = (k) => rows.reduce((s, r) => s + (Number(r[k]) || 0) * r.total, 0) / (total || 1);
  const kelengkapan = +wavg('kelengkapan').toFixed(1);
  const validitas = +wavg('validitas').toFixed(1);
  const konsistensi = +wavg('konsistensi').toFixed(1);
  const keunikan = +wavg('keunikan').toFixed(1);
  const skor = +((kelengkapan + validitas + konsistensi + keunikan) / 4).toFixed(1);
  return {
    kpis: {
      total, base, pax, valid, warning, invalid, duplikat: dup,
      periode: `${rows[0].tanggal} s.d. ${rows[rows.length - 1].tanggal}`,
      total_findings: D.total_findings
    },
    metrics: { kelengkapan, validitas, konsistensi, keunikan, skor },
    daily: rows
  };
}

function renderKpis(k = D?.kpis) {
  if (!k) return;
  const p = (v) => Number(v).toLocaleString('id-ID', { maximumFractionDigits: 1 });
  setText('kpiTotal', fmt(k.total));
  setText('kpiValid', fmt(k.valid));
  setText('kpiValidPct', `${p(k.valid / k.base * 100)}%`);
  setText('kpiInvalid', fmt(k.invalid));
  setText('kpiInvalidPct', `${p(k.invalid / k.base * 100)}%`);
  setText('kpiWarning', fmt(k.warning));
  setText('kpiWarningPct', `${p(k.warning / k.base * 100)}%`);
  setText('kpiDup', fmt(k.duplikat));
  setText('kpiDupPct', `${p(k.duplikat / k.total * 100)}% dari total`);
}

// Label tier gauge (sementara, bisa berubah): batas atas tidak termasuk;
// nilai di batas masuk ke tier di atasnya
function bandLabel(v) {
  if (v < 10) return 'Sangat Rendah';
  if (v < 30) return 'Rendah';
  if (v < 85) return 'Sedang';
  return 'Tinggi';
}

function renderGauge(m = D?.metrics) {
  if (!m || m.skor === undefined || m.skor === null) return;
  const v = m.skor;
  setText('gaugeValue', `${v.toFixed(1).replace('.', ',')}%`);
  setText('gaugeLabel', bandLabel(v));
  const deg = v / 100 * 180 - 90;
  const pointer = document.getElementById('gaugePointer');
  const arc = document.getElementById('gaugeArc');
  if (pointer) pointer.style.transform = `rotate(${deg.toFixed(1)}deg)`;
  if (arc) arc.style.transform = `rotate(${deg.toFixed(1)}deg)`;
}

function renderScoreRows(m = D?.metrics) {
  if (!m) return;
  document.querySelectorAll('.score-row').forEach(row => {
    const v = m[row.dataset.metric];
    if (v === undefined || v === null) return;
    const bar = row.querySelector('.score-line i');
    const b = row.querySelector('b');
    if (bar) bar.style.width = `${Math.max(2, Math.min(100, v))}%`;
    if (b) b.textContent = String(v).replace('.', ',');
  });
}

let charts = {};

function renderCharts(rows = D?.daily || []) {
  ['quality', 'harian', 'maskapai'].forEach(k => {
    if (charts[k]) { charts[k].destroy(); delete charts[k]; }
  });
  if (!rows.length || !D) return;

  const labels = rows.map(r => {
    const d = new Date(r.tanggal + 'T00:00:00');
    return `${d.getDate()} ${BULAN_SINGKAT[d.getMonth() + 1]}`;
  });
  const validPct = rows.map(r => r.total ? +(r.valid / r.total * 100).toFixed(1) : 0);
  const lengkapPct = rows.map(r => r.kelengkapan);
  const konsistPct = rows.map(r => r.konsistensi);

  charts.quality = new Chart(document.getElementById('qualityTrend'), {
    type: 'line',
    data: {
      labels,
      datasets: [
        { label: 'Akurasi Data', data: validPct, borderColor: '#39737a', tension: .35, pointRadius: 0, borderWidth: 3 },
        { label: 'Kelengkapan Data', data: lengkapPct, borderColor: '#cf8c48', tension: .35, pointRadius: 0, borderWidth: 3 },
        { label: 'Konsistensi Data', data: konsistPct, borderColor: '#4f83b6', tension: .35, pointRadius: 0, borderWidth: 3 }
      ]
    },
    options: {
      responsive: true,
      plugins: { legend: { display: false } },
      scales: {
        x: { grid: { display: false }, ticks: { color: '#52657a', font: chartFont, maxTicksLimit: 8 } },
        y: { suggestedMin: 40, suggestedMax: 100, ticks: { callback: v => v + '%', color: '#52657a', font: chartFont }, grid: commonGrid }
      }
    }
  });

  charts.harian = new Chart(document.getElementById('dailyTrend'), {
    type: 'line',
    data: {
      labels,
      datasets: [{
        data: validPct,
        borderColor: '#4f83b6',
        backgroundColor: 'rgba(79,131,182,.08)',
        fill: true,
        tension: .25,
        pointRadius: 0,
        borderWidth: 3
      }]
    },
    options: {
      responsive: true,
      plugins: { legend: { display: false } },
      scales: {
        x: { grid: { display: false }, ticks: { maxTicksLimit: 5, color: '#64748b', font: chartFont } },
        y: { suggestedMin: 40, suggestedMax: 70, ticks: { callback: v => v + '%', color: '#64748b', font: chartFont }, grid: commonGrid }
      }
    }
  });

  // Peringkat maskapai: selalu dari run penuh terakhir, bukan irisan rentang
  const top5 = [...D.scorecard].sort((a, b) => b.skor - a.skor).slice(0, 5);
  charts.maskapai = new Chart(document.getElementById('airlineVolume'), {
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
      layout: { padding: { top: 18 } },
      plugins: {
        legend: { display: false },
        tooltip: { callbacks: { label: (c) => {
          const a = top5[c.dataIndex];
          const m = (v) => (v === null || v === undefined || Number.isNaN(v)) ? '-' : pct(v);
          return [
            `Skor ${m(a.skor)}`,
            `Kelengkapan ${m(a.lengkap_pct)}`,
            `Validitas ${m(a.validitas_pct)}`,
            `Konsistensi ${m(a.konsisten_pct)}`,
            `Keunikan ${m(a.unik_pct)}`
          ];
        } } }
      },
      scales: {
        x: { grid: { display: false }, ticks: { color: '#64748b', font: { family: 'Poppins', size: 9 }, maxRotation: 40, minRotation: 40 } },
        y: {
          beginAtZero: true,
          max: 100,
          ticks: { stepSize: 20, color: '#64748b', font: chartFont, callback: (v) => v + '%' },
          grid: commonGrid
        }
      }
    },
    plugins: [barValueLabels]
  });
}

function renderFindings() {
  const wrap = document.getElementById('findings');
  if (!wrap || !D) return;
  const { start, end } = windowRange();
  const airline = document.getElementById('airlineSelect')?.value || 'Semua Maskapai';
  const statusTab = document.querySelector('.finding-tab.active')?.dataset.filter || 'all';
  const rows = D.findings.filter(f => {
    if (airline !== 'Semua Maskapai' && f.airline !== airline) return false;
    if (f.flt_date && start && f.flt_date < start) return false;
    if (f.flt_date && end && f.flt_date > end) return false;
    if (statusTab !== 'all' && f.status.toLowerCase() !== statusTab) return false;
    return true;
  });
  const limitRaw = document.getElementById('findingLimit')?.value || '3';
  const visible = limitRaw === 'all' ? rows : rows.slice(0, Number(limitRaw));
  wrap.innerHTML = visible.map(f => `
    <div class="finding-row" data-status="${f.status.toLowerCase()}">
      <div>
        <p class="text-base font-medium text-navy">${f.title} (${f.airline})</p>
        <p class="text-[11px] text-slate-500">${f.detail}</p>
      </div>
      <span class="status-pill ${f.status.toLowerCase()}">${f.status}</span>
    </div>`).join('');
  setText('findingCount', limitRaw === 'all'
    ? `Menampilkan semua ${fmt(rows.length)} temuan (dari ${fmt(D.total_findings)} record)`
    : `Menampilkan ${fmt(visible.length)} dari ${fmt(rows.length)} temuan (dari ${fmt(D.total_findings)} record)`);
}

// Insight dan analisis tetap level-run: tergantikan setiap pemeriksaan, bukan per filter
function renderInsights() {
  if (!D) return;
  setText('insightText', D.insights.slice(0, 3).join(' '));
  setText('analysisText', D.insights.slice(3).join(' ') || D.insights[D.insights.length - 1] || '');
}

function renderSelects() {
  const sel = document.getElementById('airlineSelect');
  if (sel) {
    D.scorecard.forEach(a => {
      const o = document.createElement('option');
      o.value = a.airline;
      o.textContent = a.airline;
      sel.appendChild(o);
    });
  }
  const start = document.getElementById('startDate');
  const end = document.getElementById('endDate');
  const dates = D.daily.map(r => r.tanggal).sort();
  if (dates.length && start && end) {
    start.value = dates[0];
    end.value = dates[dates.length - 1];
  }
}

function applyFilter() {
  const v = windowView();
  if (!v) return;
  renderKpis(v.kpis);
  renderGauge(v.metrics);
  renderScoreRows(v.metrics);
  renderCharts(v.daily);
  renderFindings();
}

function renderAll() {
  renderKpis();
  renderGauge();
  renderScoreRows();
  renderCharts();
  renderFindings();
  renderInsights();
}

// --- Lapisan API: coba hidupkan data live, gagal = snapshot ---
async function fetchJson(path) {
  const r = await fetch(`${API_BASE}${path}`);
  if (!r.ok) throw new Error(r.status);
  return r.json();
}

function normalizeFinding(f) {
  if (f.title) return f;
  return {
    title: `${f.flight_number || ''} - ${f.flt_date || ''}`,
    flt_date: f.flt_date || '',
    detail: f.detail,
    status: f.status,
    airline: f.airline,
    route: f.route,
    flag: ''
  };
}

async function loadData() {
  try {
    const [kpis, metrics, trends, scorecard, findings, insights] = await Promise.all([
      fetchJson('/api/kpis'),
      fetchJson('/api/metrics'),
      fetchJson('/api/trends'),
      fetchJson('/api/scorecard'),
      fetchJson('/api/findings?limit=200'),
      fetchJson('/api/insights')
    ]);
    if (!kpis || !kpis.total) throw new Error('belum ada hasil pemeriksaan');
    D = {
      meta: { periode: kpis.periode, sumber: 'API langsung' },
      kpis, metrics, daily: trends, scorecard,
      findings: findings.map(normalizeFinding),
      insights,
      total_findings: kpis.total_findings
    };
    return true;
  } catch (e) {
    return false; // API tidak hidup: tetap memakai snapshot
  }
}

// --- Filter period (tampilan tombol + irisan rentang) ---
document.querySelectorAll('.filter-tab').forEach(btn => {
  btn.addEventListener('click', () => {
    document.querySelectorAll('.filter-tab').forEach(x => {
      x.classList.remove('active', 'bg-navy', 'text-white');
      x.classList.add('bg-white', 'text-navy');
    });
    btn.classList.add('active', 'bg-navy', 'text-white');
    btn.classList.remove('bg-white', 'text-navy');

    const startDateWrapper = document.getElementById('startDateWrapper');
    const endDateWrapper = document.getElementById('endDateWrapper');
    if (btn.dataset.period === 'Hari') {
      startDateWrapper.classList.remove('md:col-span-2');
      endDateWrapper.classList.add('hidden');
      startDateWrapper.classList.add('md:col-span-2');
    } else {
      startDateWrapper.classList.remove('md:col-span-2');
      endDateWrapper.classList.remove('hidden');
    }
    applyFilter();
  });
});

// --- Filter tanggal & maskapai ---
['startDate', 'endDate'].forEach(id => {
  document.getElementById(id)?.addEventListener('change', applyFilter);
});
document.getElementById('airlineSelect')?.addEventListener('change', renderFindings);
document.getElementById('findingLimit')?.addEventListener('change', renderFindings);

// --- Tab temuan ---
document.querySelectorAll('.finding-tab').forEach(btn => {
  btn.addEventListener('click', () => {
    document.querySelectorAll('.finding-tab').forEach(x => x.classList.remove('active'));
    btn.classList.add('active');
    renderFindings();
  });
});

// --- Tombol Jalankan Pengecekan: pemeriksaan nyata lewat API, gagal = simulasi ---
document.getElementById('runCheck').addEventListener('click', async () => {
  const bar = document.getElementById('progressBar');
  const value = document.getElementById('processValue');
  const text = document.getElementById('processText');
  let p = 0;
  text.textContent = 'Memproses';
  value.textContent = '0%';
  bar.style.width = '0%';

  const timer = setInterval(() => {
    p = Math.min(95, p + Math.floor(Math.random() * 12) + 8);
    value.textContent = p + '%';
    bar.style.width = p + '%';
  }, 250);

  let ok = false;
  try {
    const r = await fetch(`${API_BASE}/api/runs`, { method: 'POST' });
    if (!r.ok) throw new Error(r.status);
    await r.json();
    await loadData();
    ok = true;
  } catch (e) {
    ok = false; // server mati atau gagal: fallback snapshot tetap tayang
  }
  clearInterval(timer);
  p = 100;
  value.textContent = '100%';
  bar.style.width = '100%';
  text.textContent = ok ? 'Selesai' : 'Selesai (memakai snapshot)';
  if (ok) {
    renderAll();
    applyFilter();
  }
});

// --- Start: render instan dari snapshot, lalu tarik data live bila API hidup ---
(async () => {
  if (D) {
    renderAll();
    renderSelects();
  }
  await loadData();
  if (D) {
    renderAll();
    applyFilter();
  }
})();
