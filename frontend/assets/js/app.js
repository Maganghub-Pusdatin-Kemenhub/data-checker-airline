const D = window.DASHBOARD_DATA || null;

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

function renderKpis() {
  const k = D.kpis;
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

function renderGauge() {
  const v = D.kpis.valid / D.kpis.base * 100;
  setText('gaugeValue', `${v.toFixed(1).replace('.', ',')}%`);
  const deg = v / 100 * 180 - 90;
  const pointer = document.getElementById('gaugePointer');
  const arc = document.getElementById('gaugeArc');
  if (pointer) pointer.style.transform = `rotate(${deg.toFixed(1)}deg)`;
  if (arc) arc.style.transform = `rotate(${deg.toFixed(1)}deg)`;
}

function renderScoreRows() {
  document.querySelectorAll('.score-row').forEach(row => {
    const v = D.metrics[row.dataset.metric];
    if (v === undefined) return;
    const bar = row.querySelector('.score-line i');
    const b = row.querySelector('b');
    if (bar) bar.style.width = `${Math.max(2, Math.min(100, v))}%`;
    if (b) b.textContent = String(v).replace('.', ',');
  });
}

function isEmptyChart(canvas) {
  return !canvas || !D;
}

function renderCharts() {
  const labels = D.daily.map(r => {
    const d = new Date(r.tanggal + 'T00:00:00');
    return `${d.getDate()} ${BULAN_SINGKAT[d.getMonth() + 1]}`;
  });
  const validPct = D.daily.map(r => r.total ? +(r.valid / r.total * 100).toFixed(1) : 0);
  const lengkapPct = D.daily.map(r => r.kelengkapan);
  const konsistPct = D.daily.map(r => r.konsistensi);

  new Chart(document.getElementById('qualityTrend'), {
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

  new Chart(document.getElementById('dailyTrend'), {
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

  const top5 = [...D.scorecard].sort((a, b) => b.skor - a.skor).slice(0, 5);
  new Chart(document.getElementById('airlineVolume'), {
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
  wrap.innerHTML = D.findings.map(f => `
    <div class="finding-row" data-status="${f.status.toLowerCase()}">
      <div>
        <p class="text-base font-medium text-navy">${f.title} (${f.airline})</p>
        <p class="text-[11px] text-slate-500">${f.detail}</p>
      </div>
      <span class="status-pill ${f.status.toLowerCase()}">${f.status}</span>
    </div>`).join('');
  setText('findingCount', `Menampilkan ${fmt(D.findings.length)} dari ${fmt(D.total_findings)} temuan`);
}

function renderInsights() {
  setText('insightText', D.insights.slice(0, 3).join(' '));
  setText('analysisText', D.insights.slice(3).join(' ') || D.insights[D.insights.length - 1] || '');
}

function renderSelects() {
  const sel = document.getElementById('airlineSelect');
  if (!sel) return;
  D.scorecard.forEach(a => {
    const o = document.createElement('option');
    o.value = a.airline;
    o.textContent = a.airline;
    sel.appendChild(o);
  });
  const start = document.getElementById('startDate');
  const end = document.getElementById('endDate');
  const dates = D.daily.map(r => r.tanggal).sort();
  if (dates.length && start && end) {
    start.value = dates[0];
    end.value = dates[dates.length - 1];
  }
}

if (D) {
  renderKpis();
  renderGauge();
  renderScoreRows();
  renderCharts();
  renderFindings();
  renderInsights();
  renderSelects();
}

// Filter period
document.querySelectorAll('.filter-tab').forEach(btn => {
  btn.addEventListener('click', () => {
    document.querySelectorAll('.filter-tab').forEach(x => {
      x.classList.remove('active', 'bg-navy', 'text-white');
      x.classList.add('bg-white', 'text-navy');
    });
    btn.classList.add('active', 'bg-navy', 'text-white');
    btn.classList.remove('bg-white', 'text-navy');
  });
});

// Findings filter
// document.querySelectorAll('.finding-tab').forEach(btn => {
//   btn.addEventListener('click', () => {
//     document.querySelectorAll('.finding-tab').forEach(x => x.classList.remove('active'));
//     btn.classList.add('active');
//     const filter = btn.dataset.filter;
//     document.querySelectorAll('.finding-row').forEach(row => {
//       row.style.display = filter === 'all' || row.dataset.status === filter ? 'flex' : 'none';
//     });
//   });
// });

// Simulated checker progress
document.getElementById('runCheck').addEventListener('click', () => {
  const bar = document.getElementById('progressBar');
  const value = document.getElementById('processValue');
  const text = document.getElementById('processText');
  let p = 0;
  text.textContent = 'Memproses';
  value.textContent = '0%';
  bar.style.width = '0%';

  const timer = setInterval(() => {
    p += Math.floor(Math.random() * 12) + 8;
    if (p >= 100) {
      p = 100;
      clearInterval(timer);
      text.textContent = 'Selesai';
    }
    value.textContent = p + '%';
    bar.style.width = p + '%';
  }, 250);
});

const filterTabs = document.querySelectorAll('.filter-tab');

const startDateWrapper = document.getElementById('startDateWrapper');
const endDateWrapper = document.getElementById('endDateWrapper');

filterTabs.forEach(tab => {
  tab.addEventListener('click', () => {

    const period = tab.dataset.period;

    // Atur tombol aktif
    filterTabs.forEach(btn => {
      btn.classList.remove('active', 'bg-navy', 'text-white');
      btn.classList.add('bg-white', 'text-navy');
    });

    tab.classList.add('active', 'bg-navy', 'text-white');
    tab.classList.remove('bg-white', 'text-navy');

    // Jika pilih HARI
    if (period === 'Hari') {
      startDateWrapper.classList.remove('md:col-span-2');
      endDateWrapper.classList.add('hidden');

      startDateWrapper.classList.add('md:col-span-2');
    }

    // Jika pilih MINGGUAN
    else if (period === 'Mingguan') {
      startDateWrapper.classList.remove('md:col-span-2');
      endDateWrapper.classList.remove('hidden');
    }

    // Jika pilih BULAN
    else if (period === 'Bulan') {
      startDateWrapper.classList.remove('md:col-span-2');
      endDateWrapper.classList.remove('hidden');
    }

  });
});

document.addEventListener('DOMContentLoaded', function () {

  const findingContainer = document.getElementById('findings');
  const findingCount = document.getElementById('findingCount');
  const findingLimit = document.getElementById('findingLimit');

  // Ambil semua baris temuan
  const findingRows = Array.from(
    findingContainer.querySelectorAll('.finding-row')
  );

  // State
  let currentFilter = 'all';
  let currentLimit = 3;


  // =========================
  // RENDER FINDINGS
  // =========================
  function renderFindings() {

    // Filter berdasarkan status
    const filteredRows = findingRows.filter(row => {

      if (currentFilter === 'all') {
        return true;
      }

      return row.dataset.status === currentFilter;
    });


    // Tentukan jumlah yang ditampilkan
    let visibleRows;

    if (currentLimit === 'all') {
      visibleRows = filteredRows;
    } else {
      visibleRows = filteredRows.slice(0, Number(currentLimit));
    }


    // Sembunyikan semua baris
    findingRows.forEach(row => {
      row.classList.add('hidden');
    });


    // Tampilkan baris yang sesuai
    visibleRows.forEach(row => {
      row.classList.remove('hidden');
    });


    // Update jumlah temuan
    const total = filteredRows.length;
    const displayed = visibleRows.length;

    if (currentLimit === 'all') {

      findingCount.textContent =
        `Menampilkan semua ${total} temuan`;

    } else {

      findingCount.textContent =
        `Menampilkan ${displayed} dari ${total} temuan`;

    }
  }


  // =========================
  // FILTER BUTTON
  // =========================
  const findingTabs = document.querySelectorAll('.finding-tab');

  findingTabs.forEach(tab => {

    tab.addEventListener('click', function (event) {

      // Mencegah button melakukan submit jika berada dalam form
      event.preventDefault();

      // Ambil filter
      currentFilter = this.dataset.filter;

      // Hapus active dari semua button
      findingTabs.forEach(item => {
        item.classList.remove('active');
      });

      // Tambahkan active ke button yang diklik
      this.classList.add('active');

      // Render ulang
      renderFindings();
    });

  });


  // =========================
  // DROPDOWN JUMLAH BARIS
  // =========================
  if (findingLimit) {

    findingLimit.addEventListener('change', function () {

      currentLimit = this.value === 'all'
        ? 'all'
        : Number(this.value);

      renderFindings();

    });

  }


  // =========================
  // INITIAL RENDER
  // =========================
  renderFindings();

});