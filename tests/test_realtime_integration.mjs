import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { readFile } from 'node:fs/promises';
import { test } from 'node:test';
import { fileURLToPath } from 'node:url';

class MockClassList {
  constructor(...classes) {
    this.classes = new Set(classes);
  }

  add(...classes) {
    classes.forEach(value => this.classes.add(value));
  }

  remove(...classes) {
    classes.forEach(value => this.classes.delete(value));
  }

  contains(value) {
    return this.classes.has(value);
  }
}

class MockElement {
  constructor(textContent = '', ...classes) {
    this.textContent = textContent;
    this.classList = new MockClassList(...classes);
    this.style = {};
    this.selectors = new Map();
  }

  querySelector(selector) {
    return this.selectors.get(selector) ?? null;
  }
}

class MockWindow {
  constructor() {
    this.location = {
      protocol: 'https:',
      host: 'smartzone.test',
      href: '',
    };
    this.listeners = new Map();
  }

  addEventListener(eventName, callback, options = {}) {
    const listeners = this.listeners.get(eventName) ?? [];
    listeners.push({ callback, once: Boolean(options.once) });
    this.listeners.set(eventName, listeners);
  }

  dispatch(eventName) {
    const listeners = this.listeners.get(eventName) ?? [];
    this.listeners.set(
      eventName,
      listeners.filter(listener => !listener.once),
    );
    listeners.forEach(listener => listener.callback());
  }
}

class MockDocument {
  constructor() {
    this.readyState = 'loading';
    this.elements = new Map();
    this.selectors = new Map();
    this.head = { appendChild() {} };
    this.body = {
      style: {},
      firstChild: null,
      insertBefore() {},
    };
  }

  getElementById(id) {
    return this.elements.get(id) ?? null;
  }

  querySelector(selector) {
    return this.selectors.get(selector) ?? null;
  }

  createElement() {
    return new MockElement();
  }
}

function createZoneCard(zoneNumber) {
  const card = new MockElement('', 'zone-card');
  card.selectors.set('.zone-number', new MockElement(String(zoneNumber).padStart(2, '0')));
  card.selectors.set('.zone-status', new MockElement());
  card.selectors.set('.zone-value', new MockElement());
  return card;
}

function makeZone(overrides = {}) {
  return {
    name: 'Zone 1',
    status: 'NORMAL',
    avg_stress: 0,
    avg_rubber: 0,
    max_temp: 0,
    max_humidity: 0,
    anomalies: 0,
    ...overrides,
  };
}

function makePayload({
  timestamp = '2026-12-15T12:30:00+00:00',
  type = 'live_update',
  zones = {},
  active_alerts = 0,
  kpis = {
    flights: 0,
    anomalies: 0,
    worst_zone: null,
    avg_stress: null,
    avg_rubber: null,
    max_stress: null,
  },
} = {}) {
  return { timestamp, type, zones, active_alerts, kpis };
}

function snapshotDashboard() {
  const elements = Object.fromEntries(
    [...document.elements].map(([id, element]) => [
      id,
      {
        text: element.textContent,
        classes: [...element.classList.classes].sort(),
      },
    ]),
  );
  const cards = zoneCards.map(card => ({
    classes: [...card.classList.classes].sort(),
    status: card.querySelector('.zone-status').textContent,
    value: card.querySelector('.zone-value').textContent,
  }));
  return { elements, cards };
}

const session = new Map([['auth_token', 'test jwt/secret']]);
const sockets = [];
const timers = [];
const window = new MockWindow();
const document = new MockDocument();
const zoneCards = [createZoneCard(1), createZoneCard(2), createZoneCard(3)];
const zoneGrid = new MockElement();
zoneGrid.querySelectorAll = selector =>
  selector === '.zone-card' ? zoneCards : [];

const connectionStatus = new MockElement();
connectionStatus.selectors.set(
  '.status-indicator',
  new MockElement('', 'status-indicator', 'critical'),
);
connectionStatus.selectors.set('.status-text', new MockElement('WS: OFFLINE'));

for (const [id, element] of Object.entries({
  'kpi-flights': new MockElement(),
  'kpi-anomaly': new MockElement(),
  'kpi-alerts': new MockElement(),
  'kpi-total': new MockElement(),
  'alert-count': new MockElement(),
  'kpi-stress': new MockElement(),
  'kpi-rubber': new MockElement(),
  'kpi-worst': new MockElement(),
  'last-update': new MockElement(),
  'zone-grid': zoneGrid,
  'ws-connection-status': connectionStatus,
  'm-stress': new MockElement(),
  'm-rubber': new MockElement(),
})) {
  document.elements.set(id, element);
}
document.selectors.set(
  '#zone-tabs .tab-btn.active',
  new MockElement('ZONE 02', 'tab-btn', 'active'),
);

globalThis.window = window;
globalThis.document = document;
globalThis.sessionStorage = {
  getItem(key) {
    return session.get(key) ?? null;
  },
};
globalThis.WebSocket = class MockWebSocket {
  static OPEN = 1;

  constructor(url) {
    this.url = url;
    this.readyState = 0;
    sockets.push(this);
  }

  open() {
    this.readyState = WebSocket.OPEN;
    this.onopen?.();
  }

  close() {
    this.readyState = 3;
    this.onclose?.();
  }
};

const originalSetTimeout = globalThis.setTimeout;
const originalClearTimeout = globalThis.clearTimeout;
globalThis.setTimeout = (callback, delay) => {
  timers.push({ callback, delay });
  return timers.length;
};
globalThis.clearTimeout = () => {};

const realtimeSource = await readFile(
  new URL('../frontend/js/realtime.js', import.meta.url),
  'utf8',
);
const { RealtimeManager } = await import(
  `data:text/javascript;base64,${Buffer.from(realtimeSource).toString('base64')}`
);

const pageFiles = ['index.html', 'runway.html', 'analytics.html', 'alerts.html'];
const pageSources = await Promise.all(
  pageFiles.map(file =>
    readFile(new URL(`../frontend/${file}`, import.meta.url), 'utf8'),
  ),
);

test('all pages load the realtime client as an ES module', () => {
  for (const page of pageSources) {
    assert.match(page, /<script type="module" src="js\/realtime\.js"><\/script>/);
    assert.doesNotMatch(page, /<script src="js\/realtime\.js"><\/script>/);
    assert.match(page, /window\.logout\s*=\s*function/);
  }
});

test('initializes after DOM readiness with one authenticated socket', () => {
  window.dispatch('DOMContentLoaded');

  const manager = window.realtimeManager;
  assert.ok(manager instanceof RealtimeManager);
  assert.equal(document.body.style.marginTop, '0');
  assert.equal(sockets.length, 1);
  assert.equal(
    sockets[0].url,
    `wss://smartzone.test/ws/live?token=${encodeURIComponent(session.get('auth_token'))}`,
  );
  assert.equal(connectionStatus.querySelector('.status-text').textContent, 'WS: OFFLINE');

  window.dispatch('DOMContentLoaded');
  assert.equal(sockets.length, 1);
});

test('rejects invalid live payloads without changing dashboard or cached state', () => {
  const manager = window.realtimeManager;
  assert.equal(manager.hasLiveUpdate, false);
  const initialDashboard = snapshotDashboard();
  const initialZones = manager.latestZones;
  const missingKpis = makePayload();
  delete missingKpis.kpis;
  const missingZones = makePayload();
  delete missingZones.zones;
  const invalidNestedKpis = makePayload({ kpis: [] });
  const invalidNestedZone = makePayload({
    zones: { 1: makeZone({ avg_stress: 'not-a-number' }) },
  });
  const missingZoneMetric = makePayload({
    zones: { 1: { name: 'Zone 1', status: 'NORMAL', anomalies: 0 } },
  });
  const warnings = [];
  const originalWarn = console.warn;
  console.warn = (...args) => warnings.push(args);
  try {
    for (const payload of [
      missingKpis,
      missingZones,
      invalidNestedKpis,
      invalidNestedZone,
      missingZoneMetric,
    ]) {
      assert.equal(manager._processLiveUpdate(payload), false);
      assert.deepEqual(snapshotDashboard(), initialDashboard);
      assert.equal(manager.latestZones, initialZones);
      assert.equal(manager.hasLiveUpdate, false);
    }
  } finally {
    console.warn = originalWarn;
  }
  assert.equal(warnings.length, 1, 'repeated malformed payloads should be rate-limited');
});

test('accepts a valid empty zones object and marks live data only after applying it', () => {
  const manager = window.realtimeManager;
  const payload = makePayload();
  assert.equal(manager._processLiveUpdate(payload), true);

  assert.equal(manager.latestZones, payload.zones);
  assert.equal(manager.hasLiveUpdate, true);
  assert.equal(document.getElementById('kpi-flights').textContent, '000');
  assert.equal(document.getElementById('kpi-stress').textContent, 'N/A');
  assert.equal(document.getElementById('kpi-worst').textContent, 'N/A');
  assert.ok(zoneCards.every(card => card.classList.contains('no-data')));
  assert.ok(zoneCards.every(card => card.querySelector('.zone-value').textContent === 'N/A'));
  assert.equal(zoneCards.length, 3);
});

test('parses valid live payloads and updates actual KPI, zone, timestamp, and runway elements', () => {
  const timestamp = '2026-12-15T12:30:00+00:00';
  const payload = makePayload({
    timestamp,
    zones: {
      1: makeZone({
        status: 'CRITICAL',
        avg_stress: 87.56,
        avg_rubber: 4.5,
        max_temp: 40,
        max_humidity: 30,
        anomalies: 2,
      }),
      2: makeZone({
        name: 'Zone 2',
        status: 'NORMAL',
        avg_stress: 0,
        avg_rubber: 2.5,
      }),
    },
    active_alerts: 3,
    kpis: {
      flights: 12,
      anomalies: 0,
      worst_zone: 'Zone 2',
      avg_stress: 55.24,
      avg_rubber: 0,
      max_stress: 87.56,
    },
  });
  sockets[0].open();
  sockets[0].onmessage({ data: JSON.stringify(payload) });

  assert.equal(document.getElementById('kpi-flights').textContent, '012');
  assert.equal(document.getElementById('kpi-anomaly').textContent, '0');
  assert.equal(document.getElementById('kpi-alerts').textContent, '003');
  assert.equal(document.getElementById('kpi-total').textContent, '3');
  assert.equal(document.getElementById('alert-count').textContent, '3 ACTIVE');
  assert.equal(document.getElementById('kpi-stress').textContent, '55.2');
  assert.equal(document.getElementById('kpi-rubber').textContent, '0.0');
  assert.equal(document.getElementById('kpi-worst').textContent, 'Zone 02');
  assert.equal(zoneCards[0].classList.contains('critical'), true);
  assert.equal(zoneCards[0].querySelector('.zone-status').textContent, 'CRITICAL');
  assert.equal(zoneCards[0].querySelector('.zone-value').textContent, '87.6%');
  assert.equal(zoneCards[1].classList.contains('normal'), true);
  assert.equal(zoneCards[1].querySelector('.zone-value').textContent, '0.0%');
  assert.equal(document.getElementById('m-stress').textContent, '0.0');
  assert.equal(document.getElementById('m-rubber').textContent, '2.5');
  assert.equal(
    document.getElementById('last-update').textContent,
    new Date(timestamp).toLocaleTimeString(),
  );
  assert.equal(window.realtimeManager.hasLiveUpdate, true);
  assert.equal(zoneCards.length, 3);
});

test('accepts nullable measurements, preserves zero, and ignores unknown optional fields', () => {
  const payload = makePayload({
    zones: {
      1: makeZone({
        status: 'NO_DATA',
        avg_stress: null,
        avg_rubber: null,
        max_temp: null,
        max_humidity: null,
      }),
      3: makeZone({
        name: 'Zone 3',
        avg_stress: 0,
        avg_rubber: 0,
        max_temp: 0,
        max_humidity: 0,
      }),
    },
    kpis: {
      flights: 0,
      anomalies: 0,
      avg_stress: null,
      avg_rubber: null,
      max_stress: null,
      worst_zone: null,
      future_optional_field: { ignored: true },
    },
  });
  payload.future_optional_field = { ignored: true };
  assert.equal(window.realtimeManager._processLiveUpdate(payload), true);

  assert.equal(document.getElementById('kpi-flights').textContent, '000');
  assert.equal(document.getElementById('kpi-anomaly').textContent, '0');
  assert.equal(document.getElementById('kpi-alerts').textContent, '000');
  assert.equal(document.getElementById('kpi-stress').textContent, 'N/A');
  assert.equal(document.getElementById('kpi-rubber').textContent, 'N/A');
  assert.equal(document.getElementById('kpi-worst').textContent, 'N/A');
  assert.equal(zoneCards[0].classList.contains('no-data'), true);
  assert.equal(zoneCards[0].querySelector('.zone-value').textContent, 'N/A');
  assert.equal(zoneCards[1].classList.contains('no-data'), true);
  assert.equal(zoneCards[2].classList.contains('normal'), true);
  assert.equal(zoneCards[2].querySelector('.zone-value').textContent, '0.0%');
  assert.equal(document.getElementById('m-stress').textContent, 'N/A');
  assert.equal(document.getElementById('m-rubber').textContent, 'N/A');
  assert.equal(window.realtimeManager.hasLiveUpdate, true);

  const flightsBeforeMalformedJson = document.getElementById('kpi-flights').textContent;
  const originalWarn = console.warn;
  console.warn = () => {};
  try {
    assert.doesNotThrow(() => sockets[0].onmessage({ data: '{' }));
  } finally {
    console.warn = originalWarn;
  }
  assert.equal(
    document.getElementById('kpi-flights').textContent,
    flightsBeforeMalformedJson,
  );
});

test('connection state and the existing reconnect delay remain functional', () => {
  const manager = window.realtimeManager;
  const indicator = connectionStatus.querySelector('.status-indicator');
  assert.equal(indicator.classList.contains('ok'), true);
  assert.equal(connectionStatus.querySelector('.status-text').textContent, 'WS: LIVE');

  sockets[0].close();
  assert.equal(manager.hasLiveUpdate, false);
  assert.equal(connectionStatus.querySelector('.status-text').textContent, 'WS: OFFLINE');
  const reconnect = timers.findLast(timer => timer.delay === 5000);
  assert.ok(reconnect);
  reconnect.callback();

  assert.equal(sockets.length, 2);
  assert.equal(sockets[1].url, sockets[0].url);
  sockets[1].open();
  sockets[1].onmessage({
    data: JSON.stringify(makePayload({
      kpis: {
        flights: 42,
        anomalies: 1,
        worst_zone: 'Zone 1',
        avg_stress: 12,
        avg_rubber: 2,
        max_stress: 20,
      },
    })),
  });
  assert.equal(manager.hasLiveUpdate, true);
  assert.equal(document.getElementById('kpi-flights').textContent, '042');
  sockets[1].close();
  assert.equal(manager.hasLiveUpdate, false);
  window.dispatch('DOMContentLoaded');
  assert.equal(sockets.length, 2);

  window.dispatch('beforeunload');
  assert.equal(window.realtimeManager, null);
  assert.equal(manager.shouldReconnect, false);
});

test('REST recovery polling exists once on all four pages and respects live-update ownership', () => {
  const [home, runway, analytics, alerts] = pageSources;
  const polls = [
    {
      source: home,
      interval: /setInterval\(loadData,\s*15000\)/,
      api: /api\.fetchFlights\(\)/,
      ownershipGuard: /if \(!liveUpdateApplied\)/,
    },
    {
      source: runway,
      interval: /setInterval\(\(\)\s*=>\s*loadZoneDetail\(currentZone\),\s*15000\)/,
      api: /api\.fetchFlightsForZone\(zone\)/,
      ownershipGuard: /if \(!window\.realtimeManager\?\.hasLiveUpdate\)/,
    },
    {
      source: analytics,
      interval: /setInterval\(loadAnalytics,\s*15000\)/,
      api: /api\.fetchAnalyticsSummary\(\)/,
      ownershipGuard: /if \(summary && !window\.realtimeManager\?\.hasLiveUpdate\)/,
    },
    {
      source: alerts,
      interval: /setInterval\(loadAlerts,\s*15000\)/,
      api: /api\.fetchAlerts\(\)/,
      ownershipGuard: /if \(!window\.realtimeManager\?\.hasLiveUpdate\)/,
    },
  ];

  for (const { source, interval, api, ownershipGuard } of polls) {
    assert.equal([...source.matchAll(new RegExp(interval.source, 'g'))].length, 1);
    assert.match(source, api);
    assert.match(source, ownershipGuard);
  }
});

test('empty runway REST response clears REST-owned metrics but preserves live stress and rubber', async () => {
  const runwaySource = pageSources[1];
  const functionStart = runwaySource.indexOf('    async function loadZoneDetail(zone) {');
  const functionEnd = runwaySource.indexOf('    async function loadAirportCode()', functionStart);
  assert.notEqual(functionStart, -1);
  assert.notEqual(functionEnd, -1);

  const AsyncFunction = Object.getPrototypeOf(async function () {}).constructor;
  const loadZoneDetail = await new AsyncFunction(
    'api',
    'window',
    'document',
    'formatMetric',
    `${runwaySource.slice(functionStart, functionEnd)}; return loadZoneDetail;`,
  )(
    { fetchFlightsForZone: async () => [] },
    { realtimeManager: { hasLiveUpdate: true } },
    {
      getElementById(id) {
        return elements[id];
      },
    },
    (value, decimals) => value.toFixed(decimals),
  );
  const elements = {
    'm-stress': new MockElement('72.5'),
    'm-rubber': new MockElement('3.2'),
    'm-cracks': new MockElement('1.4'),
    'm-water': new MockElement('0.8'),
    'fod-bar': Object.assign(new MockElement(), { style: { width: '45%' } }),
    'fod-value': new MockElement('90.0 G'),
  };

  await loadZoneDetail('2');

  assert.equal(elements['m-stress'].textContent, '72.5');
  assert.equal(elements['m-rubber'].textContent, '3.2');
  assert.equal(elements['m-cracks'].textContent, 'N/A');
  assert.equal(elements['m-water'].textContent, 'N/A');
  assert.equal(elements['fod-bar'].style.width, '0%');
  assert.equal(elements['fod-value'].textContent, 'N/A');
});

test('consumes a live update produced by the SQLite-backed backend payload builder', () => {
  const backendScript = `
import asyncio
import json
import sqlite3
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path("backend").resolve()))
import database
import websocket

with tempfile.TemporaryDirectory() as temporary_directory:
    directory = Path(temporary_directory)
    database_path = directory / "runway.sqlite3"
    database.DB_PATH = database_path
    database.CSV_PATH = directory / "missing.csv"
    with sqlite3.connect(database_path) as connection:
        connection.execute("""
            CREATE TABLE runway_data (
                timestamp TEXT NOT NULL, flight_id TEXT, aircraft TEXT, zone INTEGER,
                rubber_mm REAL, cracks_mm REAL, water_mm REAL, stress REAL,
                fod_weight_g REAL, temperature_C REAL, humidity_pct REAL,
                rain_mm REAL, anomaly INTEGER
            )
        """)
        connection.executemany(
            "INSERT INTO runway_data VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (datetime.now(timezone.utc).isoformat(), "FL-001", "A320", 1,
                 0, 0, 0, 0, 0, None, None, 0, 0),
                (datetime.now(timezone.utc).isoformat(), "FL-002", "E190", 2,
                 0, None, None, None, None, None, None, None, None),
            ],
        )
    websocket.load_data = database.load_data
    print(json.dumps(asyncio.run(websocket.manager._build_live_update()), allow_nan=False))
`;
  const payload = JSON.parse(execFileSync(
    process.env.PYTHON || 'python3',
    ['-c', backendScript],
    {
      cwd: fileURLToPath(new URL('../', import.meta.url)),
      encoding: 'utf8',
    },
  ));

  const manager = new RealtimeManager();
  manager._onMessage({ data: JSON.stringify(payload) });

  assert.equal(payload.type, 'live_update');
  assert.equal(payload.kpis.flights, 2);
  assert.equal(payload.kpis.avg_stress, 0);
  assert.equal(payload.kpis.avg_rubber, 0);
  assert.equal(payload.zones['1'].avg_stress, 0);
  assert.equal(payload.zones['2'].status, 'NO_DATA');
  assert.equal(payload.zones['2'].avg_stress, null);
  assert.equal(document.getElementById('kpi-flights').textContent, '002');
  assert.equal(document.getElementById('kpi-stress').textContent, '0.0');
  assert.equal(document.getElementById('kpi-rubber').textContent, '0.0');
  assert.equal(zoneCards[0].classList.contains('normal'), true);
  assert.equal(zoneCards[0].querySelector('.zone-value').textContent, '0.0%');
  assert.equal(zoneCards[1].classList.contains('no-data'), true);
  assert.equal(zoneCards[1].querySelector('.zone-value').textContent, 'N/A');
  assert.equal(manager.hasLiveUpdate, true);
  assert.equal(
    document.getElementById('last-update').textContent,
    new Date(payload.timestamp).toLocaleTimeString(),
  );
});

test.after(() => {
  globalThis.setTimeout = originalSetTimeout;
  globalThis.clearTimeout = originalClearTimeout;
});
