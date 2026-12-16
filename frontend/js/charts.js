/**
 * SmartZone-R - Charts Module
 * Chart.js wrapper functions for building airport-themed charts
 */

// Color palette matching new warm charcoal ATC aesthetic
const COLORS = {
  amber: '#c8a800',
  olive: '#7ab800',
  red: '#ff2200',
  orange: '#ff6600',
  teal: '#00aa88',
  critical: '#ff2200',
};

const ZONE_COLORS = [
  '#c8a800', // amber (Z1)
  '#7ab800', // olive (Z2)
  '#a09870', // warm grey (Z3)
  '#d4b857', // light amber (Z4)
  '#9aab00', // lime-olive (Z5)
  '#b8a800', // muted amber (Z6)
  '#6a9800', // muted olive (Z7)
  '#c09500', // dark amber (Z8)
  '#8aa000', // med olive (Z9)
  '#aa9800', // tan-amber (Z10)
];

// Chart.js configuration defaults
const defaultOptions = {
  responsive: true,
  maintainAspectRatio: false,
  layout: {
    padding: 10,
  },
  plugins: {
    legend: {
      labels: {
        color: '#a09870',
        font: {
          family: "'B612 Mono', monospace",
          size: 11,
        },
      },
    },
    filler: {
      propagate: true,
    },
  },
  scales: {
    x: {
      grid: {
        color: '#2a2820',
        drawBorder: false,
      },
      ticks: {
        color: '#a09870',
        font: {
          family: "'B612 Mono', monospace",
          size: 10,
        },
        maxRotation: 45,
      },
    },
    y: {
      grid: {
        color: '#2a2820',
        drawBorder: false,
      },
      ticks: {
        color: '#a09870',
        font: {
          family: "'B612 Mono', monospace",
          size: 10,
        },
      },
    },
  },
};

function renderChart(canvas, config) {
  const existingChart = Chart.getChart(canvas);
  if (existingChart && existingChart.config.type === config.type) {
    existingChart.data = config.data;
    existingChart.options = config.options;
    existingChart.update();
    return existingChart;
  }

  if (existingChart) {
    existingChart.destroy();
  }

  return new Chart(canvas, config);
}

/**
 * Build stress time series chart
 * @param {string} canvasId - Canvas element ID
 * @param {Object} data - Chart data from API
 */
export function buildStressTimeChart(canvasId, data) {
  const ctx = document.getElementById(canvasId);
  if (!ctx) {
    console.error(`Canvas element not found: ${canvasId}`);
    return null;
  }

  if (!data || !Array.isArray(data.datasets)) {
    data = { labels: [], datasets: [] };
  }

  data.labels = Array.isArray(data.labels)
    ? data.labels.map(label => {
        if (typeof label !== 'string') return label;
        const date = new Date(label);
        return Number.isFinite(date.getTime())
          ? date.toLocaleString(undefined, {
              timeZone: 'UTC',
              month: 'short',
              day: '2-digit',
              hour: '2-digit',
              minute: '2-digit',
              timeZoneName: 'short',
            })
          : label;
      })
    : [];
  data.datasets = data.datasets.map(dataset => ({
    ...dataset,
    data: Array.isArray(dataset.data)
      ? dataset.data.map(value =>
          typeof value === 'number' && Number.isFinite(value) ? value : null)
      : [],
  }));

  // Color datasets
  data.datasets = data.datasets.map((dataset, idx) => ({
    ...dataset,
    borderColor: ZONE_COLORS[idx % ZONE_COLORS.length],
    backgroundColor: `${ZONE_COLORS[idx % ZONE_COLORS.length]}20`,
    borderWidth: 2,
    pointRadius: 3,
    pointBackgroundColor: ZONE_COLORS[idx % ZONE_COLORS.length],
    fill: true,
    tension: 0.4,
  }));

  return renderChart(ctx, {
    type: 'line',
    data: data,
    options: {
      ...defaultOptions,
      plugins: {
        ...defaultOptions.plugins,
        tooltip: {
          backgroundColor: '#1a1a0e',
          borderColor: '#c8a800',
          borderWidth: 1,
          titleFont: {
            family: "'B612 Mono', monospace",
          },
          bodyFont: {
            family: "'B612 Mono', monospace",
          },
        },
      },
    },
  });
}

export function buildTimeSeriesChart(canvasId, data) {
  return buildStressTimeChart(canvasId, data);
}

/**
 * Build rubber depth bar chart
 * @param {string} canvasId - Canvas element ID
 * @param {Object} data - Chart data
 */
export function buildRubberDepthChart(canvasId, data) {
  const ctx = document.getElementById(canvasId);
  if (!ctx) return null;

  if (Array.isArray(data?.datasets)) {
    return buildStressTimeChart(canvasId, data);
  }

  if (!data || !Array.isArray(data.data)) data = { labels: [], data: [] };

  return renderChart(ctx, {
    type: 'bar',
    data: {
      labels: data.labels || [],
      datasets: [
        {
          label: 'Rubber Depth (mm)',
          data: data.data || [],
          backgroundColor: data.data?.map(val => {
            if (val > 5) return COLORS.critical;
            if (val > 3) return COLORS.amber;
            return COLORS.olive;
          }) || COLORS.amber,
          borderColor: COLORS.amber,
          borderWidth: 1,
        },
      ],
    },
    options: {
      ...defaultOptions,
      indexAxis: 'x',
      plugins: {
        ...defaultOptions.plugins,
        tooltip: {
          backgroundColor: '#1a1a0e',
          borderColor: '#c8a800',
          borderWidth: 1,
        },
      },
    },
  });
}

/**
 * Build alert severity pie chart
 * @param {string} canvasId - Canvas element ID
 * @param {Object} data - Chart data with critical, high, medium, normal counts
 */
export function buildAlertSeverityPie(canvasId, data) {
  const ctx = document.getElementById(canvasId);
  if (!ctx) return null;

  const total = data.critical + data.high + data.medium + data.normal;

  return renderChart(ctx, {
    type: 'doughnut',
    data: {
      labels: ['Critical', 'High', 'Medium', 'Normal'],
      datasets: [
        {
          data: [data.critical, data.high, data.medium, data.normal],
          backgroundColor: [COLORS.critical, COLORS.orange, COLORS.amber, COLORS.olive],
          borderColor: '#1a1a0e',
          borderWidth: 2,
        },
      ],
    },
    options: {
      ...defaultOptions,
      plugins: {
        ...defaultOptions.plugins,
        legend: {
          ...defaultOptions.plugins.legend,
          position: 'bottom',
        },
        tooltip: {
          backgroundColor: '#1a1a0e',
          borderColor: '#c8a800',
          borderWidth: 1,
          callbacks: {
            label: function (context) {
              const label = context.label || '';
              const value = context.parsed || 0;
              const percent = total > 0 ? ((value / total) * 100).toFixed(1) : 0;
              return `${label}: ${value} (${percent}%)`;
            },
          },
        },
      },
    },
  });
}

/**
 * Build FOD trend area chart
 * @param {string} canvasId - Canvas element ID
 * @param {Object} data - Time series data
 */
export function buildFODTrendChart(canvasId, data) {
  const ctx = document.getElementById(canvasId);
  if (!ctx) return null;

  if (!data.datasets) data.datasets = [];

  data.datasets = data.datasets.map(dataset => ({
    ...dataset,
    borderColor: COLORS.amber,
    backgroundColor: `${COLORS.amber}30`,
    borderWidth: 2,
    fill: true,
    tension: 0.4,
    pointRadius: 3,
    pointBackgroundColor: COLORS.amber,
  }));

  return renderChart(ctx, {
    type: 'line',
    data: data,
    options: {
      ...defaultOptions,
      plugins: {
        ...defaultOptions.plugins,
        filler: {
          propagate: true,
        },
      },
    },
  });
}

/**
 * Build aircraft impact bar chart
 * @param {string} canvasId - Canvas element ID
 * @param {Object} data - Chart data
 */
export function buildAircraftImpactChart(canvasId, data) {
  const ctx = document.getElementById(canvasId);
  if (!ctx) return null;

  return renderChart(ctx, {
    type: 'bar',
    data: {
      labels: data.labels || [],
      datasets: [
        {
          label: data.label || 'Flight Records',
          data: data.data || [],
          backgroundColor: COLORS.amber,
          borderColor: COLORS.amber,
          borderWidth: 1,
        },
      ],
    },
    options: {
      ...defaultOptions,
      indexAxis: 'y',
      plugins: {
        ...defaultOptions.plugins,
        tooltip: {
          backgroundColor: '#1a1a0e',
          borderColor: '#c8a800',
          borderWidth: 1,
        },
      },
    },
  });
}

/**
 * Build zone heatmap (custom)
 * Note: Chart.js doesn't have built-in heatmap, so we use a matrix chart
 * @param {string} containerId - Container div ID
 * @param {Object} data - Heatmap data with zones, metrics, and values
 */
export function buildZoneHeatmap(containerId, data) {
  const container = document.getElementById(containerId);
  if (!container) return null;

  const zones = Array.isArray(data?.zones) ? data.zones : [];
  const metrics = Array.isArray(data?.metrics) ? data.metrics : [];
  const heatmapData = Array.isArray(data?.data) ? data.data : [];

  container.replaceChildren();
  const table = document.createElement('table');
  table.className = 'heatmap-table';

  const header = document.createElement('tr');
  const corner = document.createElement('th');
  header.appendChild(corner);
  zones.forEach(zone => {
    const headerCell = document.createElement('th');
    headerCell.className = 'heatmap-zone-header';
    headerCell.textContent =
      Number.isSafeInteger(zone) && zone > 0
        ? `Zone ${String(zone).padStart(2, '0')}`
        : 'N/A';
    header.appendChild(headerCell);
  });
  table.appendChild(header);

  heatmapData.forEach((row, metricIdx) => {
    const tableRow = document.createElement('tr');
    const metricLabel = document.createElement('td');
    metricLabel.className = 'heatmap-metric-label';
    metricLabel.textContent = typeof metrics[metricIdx] === 'string'
      ? metrics[metricIdx]
      : 'Unavailable';
    tableRow.appendChild(metricLabel);

    (Array.isArray(row) ? row : []).forEach(value => {
      const cell = document.createElement('td');
      cell.className = 'heatmap-cell';
      if (typeof value !== 'number' || !Number.isFinite(value)) {
        cell.textContent = 'N/A';
        cell.style.backgroundColor = '#605840';
      } else {
        cell.textContent = value.toFixed(1);
        cell.style.backgroundColor =
          getHeatmapColor(value, metricIdx, heatmapData);
      }
      tableRow.appendChild(cell);
    });
    table.appendChild(tableRow);
  });

  container.appendChild(table);
  return container;
}

/**
 * Get a non-risk visual color for a raw heatmap value.
 */
function getHeatmapColor(value, metricIdx, heatmapData) {
  if (typeof value !== 'number' || !Number.isFinite(value)) {
    return '#605840';
  }

  const metricValues = Array.isArray(heatmapData[metricIdx])
    ? heatmapData[metricIdx].filter(candidate =>
        typeof candidate === 'number' && Number.isFinite(candidate))
    : [];
  if (metricValues.length === 0) return '#605840';

  const min = Math.min(...metricValues);
  const max = Math.max(...metricValues);
  if (min === max) return value === 0 ? '#605840' : COLORS.olive;

  const relative = (value - min) / (max - min);
  if (relative >= 0.8) return COLORS.critical;
  if (relative >= 0.6) return COLORS.orange;
  if (relative >= 0.35) return COLORS.amber;
  if (relative >= 0.1) return COLORS.olive;
  return '#605840';
}

/**
 * Build metric gauge (SVG-based)
 * @param {string} containerId - Container div ID
 * @param {number} value - Current value (0-100)
 * @param {string} label - Metric label
 * @param {string} unit - Unit of measurement
 */
export function buildMetricGauge(containerId, value, label, unit = '') {
  const container = document.getElementById(containerId);
  if (!container) return null;

  const size = 140;
  const radius = 60;
  const circumference = 2 * Math.PI * radius;
  const offset = circumference - (value / 100) * circumference;

  const color = value >= 80 ? COLORS.critical : value >= 60 ? COLORS.amber : COLORS.olive;

  const svg = `
    <svg width="${size}" height="${size / 2 + 30}" viewBox="0 0 140 100" class="gauge-svg">
      <!-- Background arc -->
      <circle cx="70" cy="70" r="${radius}" fill="none" stroke="#2a2820" stroke-width="8" stroke-dasharray="${circumference}" />
      
      <!-- Value arc -->
      <circle 
        cx="70" 
        cy="70" 
        r="${radius}" 
        fill="none" 
        stroke="${color}" 
        stroke-width="8" 
        stroke-dasharray="${circumference}" 
        stroke-dashoffset="${offset}"
        stroke-linecap="round"
        style="transform: rotate(-90deg); transform-origin: 70px 70px;"
      />
      
      <!-- Center text -->
      <text x="70" y="75" text-anchor="middle" font-size="24" font-weight="bold" fill="${color}" font-family="'B612 Mono', monospace">
        ${value.toFixed(0)}${unit}
      </text>
    </svg>
    <div class="gauge-label">${label}</div>
  `;

  container.innerHTML = svg;
  return container;
}

/**
 * Build alerts by zone bar chart
 * @param {string} canvasId - Canvas element ID
 * @param {Object} data - Chart data with labels and alert counts
 */
export function buildAlertsZoneChart(canvasId, data) {
  const ctx = document.getElementById(canvasId);
  if (!ctx) return null;

  return renderChart(ctx, {
    type: 'bar',
    data: {
      labels: data.labels || [],
      datasets: [
        {
          label: 'Alert Count',
          data: data.data || [],
          backgroundColor: ZONE_COLORS,
          borderColor: COLORS.amber,
          borderWidth: 2,
        },
      ],
    },
    options: {
      ...defaultOptions,
      indexAxis: 'y',
      plugins: {
        ...defaultOptions.plugins,
        legend: { display: false },
        tooltip: {
          backgroundColor: '#1a1a0e',
          borderColor: '#c8a800',
          borderWidth: 1,
        },
      },
      scales: {
        x: {
          beginAtZero: true,
          grid: {
            color: '#2a2820',
            drawBorder: true,
          },
          ticks: { color: '#a09870' },
        },
        y: {
          grid: { display: false },
          ticks: { color: '#c8a800' },
        },
      },
    },
  });
}

export default {
  buildStressTimeChart,
  buildTimeSeriesChart,
  buildRubberDepthChart,
  buildAlertSeverityPie,
  buildFODTrendChart,
  buildAircraftImpactChart,
  buildZoneHeatmap,
  buildMetricGauge,
  buildAlertsZoneChart,
};
