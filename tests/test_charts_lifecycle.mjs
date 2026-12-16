import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { test } from 'node:test';

class MockChart {
  static instances = new Map();

  static getChart(canvas) {
    return this.instances.get(canvas) ?? null;
  }

  constructor(canvas, config) {
    if (MockChart.instances.has(canvas)) {
      throw new Error('Canvas already has a chart');
    }

    this.canvas = canvas;
    this.config = config;
    this.data = config.data;
    this.options = config.options;
    this.updateCount = 0;
    this.destroyed = false;
    MockChart.instances.set(canvas, this);
  }

  update() {
    this.updateCount += 1;
  }

  destroy() {
    this.destroyed = true;
    MockChart.instances.delete(this.canvas);
  }
}

const canvases = new Map();
globalThis.Chart = MockChart;
globalThis.document = {
  getElementById(id) {
    if (!canvases.has(id)) {
      canvases.set(id, {
        id,
        replaceChildren() { this.children = []; },
        appendChild(child) { (this.children ??= []).push(child); },
      });
    }
    return canvases.get(id);
  },
  createElement(tag) {
    return {
      tagName: tag,
      style: {},
      className: '',
      textContent: '',
      appendChild(child) { (this.children ??= []).push(child); },
      replaceChildren() { this.children = []; },
    };
  },
};

const chartSource = await readFile(
  new URL('../frontend/js/charts.js', import.meta.url),
  'utf8',
);
const charts = await import(
  `data:text/javascript;base64,${Buffer.from(chartSource).toString('base64')}`
);

test('all Chart.js builders update existing instances on repeated renders', () => {
  const builders = [
    {
      id: 'stress',
      type: 'line',
      build: charts.buildStressTimeChart,
      first: { labels: ['t1'], datasets: [{ label: 'Stress', data: [10] }] },
      next: { labels: ['t2'], datasets: [{ label: 'Stress', data: [20] }] },
      verify(chart) {
        assert.deepEqual(chart.data.labels, ['t2']);
        assert.deepEqual(chart.data.datasets[0].data, [20]);
        assert.equal(chart.data.datasets[0].borderColor, '#c8a800');
      },
    },
    {
      id: 'rubber',
      type: 'bar',
      build: charts.buildRubberDepthChart,
      first: { labels: ['Zone 1'], data: [2] },
      next: { labels: ['Zone 2'], data: [6] },
      verify(chart) {
        assert.deepEqual(chart.data.labels, ['Zone 2']);
        assert.deepEqual(chart.data.datasets[0].data, [6]);
        assert.equal(chart.data.datasets[0].backgroundColor[0], '#ff2200');
      },
    },
    {
      id: 'alerts',
      type: 'doughnut',
      build: charts.buildAlertSeverityPie,
      first: { critical: 1, high: 2, medium: 3, normal: 4 },
      next: { critical: 4, high: 3, medium: 2, normal: 1 },
      verify(chart) {
        assert.deepEqual(chart.data.datasets[0].data, [4, 3, 2, 1]);
        assert.deepEqual(chart.data.labels, ['Critical', 'High', 'Medium', 'Normal']);
      },
    },
    {
      id: 'fod',
      type: 'line',
      build: charts.buildFODTrendChart,
      first: { labels: ['t1'], datasets: [{ label: 'FOD', data: [1] }] },
      next: { labels: ['t2'], datasets: [{ label: 'FOD', data: [2] }] },
      verify(chart) {
        assert.deepEqual(chart.data.labels, ['t2']);
        assert.deepEqual(chart.data.datasets[0].data, [2]);
        assert.equal(chart.data.datasets[0].borderColor, '#c8a800');
      },
    },
    {
      id: 'aircraft',
      type: 'bar',
      build: charts.buildAircraftImpactChart,
      first: { labels: ['Zone 1'], data: [10] },
      next: { labels: ['Zone 2'], data: [20] },
      verify(chart) {
        assert.deepEqual(chart.data.labels, ['Zone 2']);
        assert.deepEqual(chart.data.datasets[0].data, [20]);
        assert.equal(chart.data.datasets[0].label, 'Flight Records');
      },
    },
    {
      id: 'zone-alerts',
      type: 'bar',
      build: charts.buildAlertsZoneChart,
      first: { labels: ['Zone 1'], data: [1] },
      next: { labels: ['Zone 2'], data: [2] },
      verify(chart) {
        assert.deepEqual(chart.data.labels, ['Zone 2']);
        assert.deepEqual(chart.data.datasets[0].data, [2]);
      },
    },
  ];

  for (const { id, type, build, first, next, verify } of builders) {
    const initialChart = build(`${id}-canvas`, first);
    const updatedChart = build(`${id}-canvas`, next);

    assert.strictEqual(updatedChart, initialChart, `${id} chart should be reused`);
    assert.equal(updatedChart.config.type, type);
    assert.equal(updatedChart.updateCount, 1);
    verify(updatedChart);
  }

  assert.equal(MockChart.instances.size, builders.length);
});

test('a chart with a different type is destroyed before its canvas is reused', () => {
  const canvasId = 'type-change-canvas';
  const original = charts.buildStressTimeChart(canvasId, {
    labels: [],
    datasets: [],
  });
  const replacement = charts.buildRubberDepthChart(canvasId, {
    labels: [],
    data: [],
  });

  assert.equal(original.destroyed, true);
  assert.notStrictEqual(replacement, original);
  assert.equal(MockChart.getChart(canvases.get(canvasId)), replacement);
});

test('zone heatmap renders raw nullable values without normalizing', () => {
  const container = document.getElementById('heatmap-test');
  const returned = charts.buildZoneHeatmap('heatmap-test', {
    zones: [1, 2],
    metrics: ['Stress score', 'Rubber (mm)', 'FOD (g)'],
    data: [
      [0, 75],
      [4.5, null],
      [null, 120],
    ],
  });

  assert.equal(returned, container);
  const table = container.children[0];
  assert.equal(table.tagName, 'table');
  const rows = table.children.filter(child => child.tagName === 'tr');
  assert.equal(rows.length, 4);
  assert.match(
    rows[0].children[1].textContent,
    /Zone 01/,
  );
  const stressRow = rows[1];
  assert.equal(stressRow.children[1].textContent, '0.0');
  assert.equal(stressRow.children[2].textContent, '75.0');
  assert.equal(rows[2].children[1].textContent, '4.5');
  assert.equal(rows[2].children[2].textContent, 'N/A');
  assert.equal(rows[3].children[1].textContent, 'N/A');
  assert.equal(rows[3].children[2].textContent, '120.0');
  assert.notEqual(
    rows[1].children[2].style.backgroundColor,
    rows[3].children[2].style.backgroundColor,
  );
});

test('heatmap colors compare zones within each metric row', () => {
  const container = charts.buildZoneHeatmap('metric-row-heatmap-test', {
    zones: [1, 2],
    metrics: ['Stress score', 'Rubber (mm)'],
    data: [
      [10, 20],
      [1000, 1010],
    ],
  });
  const rows = container.children[0].children.filter(child => child.tagName === 'tr');

  assert.equal(rows[1].children[1].style.backgroundColor, '#605840');
  assert.equal(rows[1].children[2].style.backgroundColor, '#ff2200');
  assert.equal(rows[2].children[1].style.backgroundColor, '#605840');
  assert.equal(rows[2].children[2].style.backgroundColor, '#ff2200');
});
