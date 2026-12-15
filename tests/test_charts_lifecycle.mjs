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
      canvases.set(id, { id });
    }
    return canvases.get(id);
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
