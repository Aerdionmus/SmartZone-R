import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { test } from 'node:test';

async function readFrontend(relativePath) {
  return readFile(
    new URL(`../${relativePath}`, import.meta.url),
    'utf8',
  );
}

test('simulated stress terminology replaces percentage presentation', async () => {
  const [index, analytics, runway, realtime, charts] = await Promise.all([
    readFrontend('frontend/index.html'),
    readFrontend('frontend/analytics.html'),
    readFrontend('frontend/runway.html'),
    readFrontend('frontend/js/realtime.js'),
    readFrontend('frontend/js/charts.js'),
  ]);
  const combined = `${index}\n${analytics}\n${runway}\n${realtime}\n${charts}`;

  assert.match(combined, /Simulated Stress Score|SIMULATED STRESS SCORE/i);
  assert.doesNotMatch(combined, /Average Stress \(%\)|Stress \(%\)|zone\.avg_stress, 1, '%'|stressText.*%/i);
});

test('analytics uses summary anomaly count and nullable rate', async () => {
  const analytics = await readFrontend('frontend/analytics.html');

  assert.match(analytics, /summary\.anomaly_count/);
  assert.match(analytics, /summary\?\.anomaly_rate/);
  assert.doesNotMatch(
    analytics,
    /if\s*\(summary\s*&&\s*!window\.realtimeManager/,
  );
  assert.doesNotMatch(analytics, /flights\.filter\(flight => flight\?\.anomaly/);
  assert.doesNotMatch(analytics, /100\s*-?\s*summary\.anomaly_rate|100\s*-\s*summary/);
});

test('analytics lifetime KPIs refresh after WebSocket ownership', async () => {
  const analytics = await readFrontend('frontend/analytics.html');
  const start = analytics.indexOf('    async function loadAnalytics() {');
  const end = analytics.indexOf('\n    loadAirportCode();', start);
  assert.notEqual(start, -1);
  assert.notEqual(end, -1);

  const elements = new Map();
  const element = id => {
    if (!elements.has(id)) {
      elements.set(id, { textContent: '', innerHTML: '', dataset: {}, appendChild() {}, replaceChildren() {}, addEventListener() {} });
    }
    return elements.get(id);
  };
  const zoneFilter = element('analytics-zone-filter');
  zoneFilter.value = 'ALL';
  const metricFilter = element('analytics-metric-filter');
  metricFilter.value = 'stress';
  const documentMock = { getElementById: element, createElement: () => element('option') };
  let summary = {
    total_flights: 10,
    anomaly_count: 2,
    anomaly_rate: 20,
    worst_zone: 1,
    avg_stress: 50,
    avg_rubber: 5,
  };
  const apiMock = {
    fetchAnalyticsSummary: async () => ({ ...summary }),
    fetchZones: async () => [],
    fetchTimeSeries: async () => ({ labels: [], datasets: [] }),
    fetchHeatmap: async () => ({ zones: [], metrics: [], data: [] }),
  };
  const chartsMock = {
    buildTimeSeriesChart() {},
    buildAircraftImpactChart() {},
    buildZoneHeatmap() {},
  };
  const utilsMock = {
    isValidZoneId: () => false,
  };

  const AsyncFunction = Object.getPrototypeOf(async function () {}).constructor;
  const windowMock = { realtimeManager: { hasLiveUpdate: false } };
  const loadAnalytics = await new AsyncFunction(
    'api',
    'charts',
    'utils',
    'document',
    'window',
    'formatMetric',
    `${analytics.slice(start, end)}; return loadAnalytics;`,
  )(apiMock, chartsMock, utilsMock, documentMock, windowMock, (value, decimals) => typeof value === 'number'
    ? value.toFixed(decimals)
    : 'N/A');

  await loadAnalytics();
  assert.equal(element('kpi-flights').textContent, '010');
  assert.equal(element('kpi-anomaly').textContent, '2');

  windowMock.realtimeManager.hasLiveUpdate = true;
  summary = {
    total_flights: 25,
    anomaly_count: 7,
    anomaly_rate: 28,
    worst_zone: 3,
    avg_stress: 63,
    avg_rubber: 8,
  };
  await loadAnalytics();
  assert.equal(element('kpi-flights').textContent, '025');
  assert.equal(element('kpi-anomaly').textContent, '7');
  assert.equal(element('kpi-stress').textContent, '63.0');
});

test('analytics exposes all supported time-series metrics', async () => {
  const analytics = await readFrontend('frontend/analytics.html');

  for (const metric of [
    'stress',
    'rubber_mm',
    'cracks_mm',
    'water_mm',
    'fod_weight_g',
    'temperature_C',
    'humidity_pct',
    'rain_mm',
  ]) {
    assert.match(analytics, new RegExp(`value=["']${metric}["']`));
  }
});

test('frontend consumes raw heatmap and raw FOD units', async () => {
  const [analytics, runway, charts] = await Promise.all([
    readFrontend('frontend/analytics.html'),
    readFrontend('frontend/runway.html'),
    readFrontend('frontend/js/charts.js'),
  ]);

  assert.match(analytics, /fetchHeatmap\(\)/);
  assert.match(analytics, /buildZoneHeatmap/);
  assert.match(runway, /zoneSummary\.avg_fod/);
  assert.match(runway, /['"]g['"]/);
  assert.doesNotMatch(`${runway}\n${charts}`, /fod_weight_g\s*\/\s*200|FOD \(%\)|Risk percentage/i);
});

test('home flight timestamps preserve compact UTC date and time', async () => {
  const index = await readFrontend('frontend/index.html');

  assert.match(index, /utils\.formatUtcTimestamp\(f\.timestamp\)/);
  assert.doesNotMatch(index, /\.slice\(\s*0,\s*12\s*\)/);
});

test('alerts display backend reasons and UTC timestamps', async () => {
  const alerts = await readFrontend('frontend/alerts.html');

  assert.match(alerts, /alert\.reasons\.join/);
  assert.match(alerts, /utils\.formatTimestamp/);
  assert.doesNotMatch(alerts, /a\.reasons\[0\]/);
});

test('runway derives tabs from backend zone summaries', async () => {
  const runway = await readFrontend('frontend/runway.html');

  assert.match(runway, /api\.fetchZones\(\)/);
  assert.match(runway, /availableZones/);
  assert.match(runway, /const nextZones = await api\.fetchZones\(\)/);
  assert.match(runway, /tabContainer\.querySelectorAll\('\.tab-btn'\)/);
  assert.doesNotMatch(runway, /fod-bar/);
  assert.match(runway, /AVERAGE FOD/);
  assert.doesNotMatch(runway, /for \(let z = 1; z <= 10/);
  assert.doesNotMatch(runway, /fetchFlightsForZone/);
});
