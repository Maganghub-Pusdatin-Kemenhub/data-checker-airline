const chartFont = {
  family: 'Poppins',
  size: 11
};

const commonGrid = {
  color: 'rgba(24,59,104,.12)',
  drawBorder: false
};

// Main quality trend
new Chart(document.getElementById('qualityTrend'), {
  type: 'line',
  data: {
    labels: ['Mar 1','Mar 3','Mar 5','Mar 7','Mar 9','Mar 11','Mar 13','Mar 15','Mar 17','Mar 19','Mar 21','Mar 23','Mar 25','Mar 27','Mar 29','Mar 31'],
    datasets: [
      {
        label: 'Akurasi Data',
        data: [66,69,72,67,74,66,64,69,62,60,65,57,56,53,52,54],
        borderColor: '#39737a',
        tension: .35,
        pointRadius: 0,
        borderWidth: 3
      },
      {
        label: 'Kelengkapan Data',
        data: [52,48,50,45,54,52,46,51,53,49,45,47,44,42,40,40],
        borderColor: '#cf8c48',
        tension: .35,
        pointRadius: 0,
        borderWidth: 3
      },
      {
        label: 'Konsistensi Data',
        data: [32,29,34,36,32,37,33,39,43,50,60,72,75,74,80,87],
        borderColor: '#4f83b6',
        tension: .35,
        pointRadius: 0,
        borderWidth: 3
      }
    ]
  },
  options: {
    responsive: true,
    plugins: { legend: { display:false } },
    scales: {
      x: { grid: { display:false }, ticks: { color:'#52657a', font:chartFont } },
      y: { min:20, max:100, ticks:{ stepSize:20, callback:v => v+'%', color:'#52657a', font:chartFont }, grid:commonGrid }
    }
  }
});

// Daily quality
new Chart(document.getElementById('dailyTrend'), {
  type: 'line',
  data: {
    labels: ['01 Mar','03','05','07','09','11','13','15','17','19','21','23','25','27','29','31 Mar'],
    datasets: [{
      data: [94,95,94,93,92,94,93,89,91,92,94,95,94,94,94,94],
      borderColor:'#4f83b6',
      backgroundColor:'rgba(79,131,182,.08)',
      fill:true,
      tension:.25,
      pointRadius:0,
      borderWidth:3
    }]
  },
  options: {
    responsive:true,
    plugins:{legend:{display:false}},
    scales:{
      x:{grid:{display:false}, ticks:{maxTicksLimit:3,color:'#64748b',font:chartFont}},
      y:{min:88,max:96,ticks:{stepSize:4,color:'#64748b',font:chartFont},grid:commonGrid}
    }
  }
});

// Airline volume
new Chart(document.getElementById('airlineVolume'), {
  type: 'bar',
  data: {
    labels: ['Garuda Indonesia (GA)','Emirates (EK)','Batik Air (ID)','Lion Air (JT)','Qatar Airways (QR)'],
    datasets: [{
      data:[1080,950,780,720,680],
      backgroundColor:['#1b2032','#0876bf','#4289b4','#d8ae2f','#655bd5'],
      borderRadius:5,
      borderSkipped:false
    }]
  },
  options: {
    responsive:true,
    plugins:{legend:{display:false}},
    scales:{
      x:{grid:{display:false},ticks:{color:'#64748b',font:{family:'Poppins',size:8},maxRotation:15,minRotation:15}},
      y:{beginAtZero:true,max:1200,ticks:{stepSize:200,color:'#64748b',font:chartFont},grid:commonGrid}
    }
  }
});

// Filter period
document.querySelectorAll('.filter-tab').forEach(btn => {
  btn.addEventListener('click', () => {
    document.querySelectorAll('.filter-tab').forEach(x => {
      x.classList.remove('active','bg-navy','text-white');
      x.classList.add('bg-white','text-navy');
    });
    btn.classList.add('active','bg-navy','text-white');
    btn.classList.remove('bg-white','text-navy');
  });
});

// Findings filter
document.querySelectorAll('.finding-tab').forEach(btn => {
  btn.addEventListener('click', () => {
    document.querySelectorAll('.finding-tab').forEach(x => x.classList.remove('active'));
    btn.classList.add('active');
    const filter = btn.dataset.filter;
    document.querySelectorAll('.finding-row').forEach(row => {
      row.style.display = filter === 'all' || row.dataset.status === filter ? 'flex' : 'none';
    });
  });
});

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

  const startDate = document.getElementById('startDate');
  const endDate = document.getElementById('endDate');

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