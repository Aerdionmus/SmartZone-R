import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { test } from 'node:test';

const moduleSource = await readFile(
  new URL('../frontend/js/physicalTelemetry.js', import.meta.url),
  'utf8',
);
const { initializePhysicalTelemetry } = await import(
  `data:text/javascript;base64,${Buffer.from(moduleSource).toString('base64')}`
);

class MockElement {
  constructor(id = '') {
    this.id = id;
    this.hidden = false;
    this.children = [];
    this._textContent = '';
    this.className = '';
  }

  get textContent() {
    return [this._textContent, ...this.children.map(child => child.textContent)]
      .filter(Boolean)
      .join(' ');
  }

  set textContent(value) {
    this._textContent = String(value);
    this.children = [];
  }

  append(...elements) {
    this.children.push(...elements);
  }

  replaceChildren(...elements) {
    this._textContent = '';
    this.children = [...elements];
  }
}

class MockDocument {
  constructor() {
    this.hidden = false;
    this.elements = new Map();
    this.listeners = new Map();
    [
      'physical-telemetry-panel',
      'physical-telemetry-state',
      'physical-telemetry-last-success',
      'physical-telemetry-error',
      'physical-listener-running',
      'physical-serial-connection',
      'physical-telemetry-freshness',
      'physical-telemetry-devices',
    ].forEach(id => this.elements.set(id, new MockElement(id)));
    this.elements.get('physical-telemetry-panel').hidden = true;
  }

  getElementById(id) {
    return this.elements.get(id) ?? null;
  }

  createElement() {
    return new MockElement();
  }

  addEventListener(name, callback) {
    this.listeners.set(name, callback);
  }

  removeEventListener(name, callback) {
    if (this.listeners.get(name) === callback) this.listeners.delete(name);
  }
}

function makeReading(overrides = {}) {
  return {
    device_id: 'SZR-ESP32-001',
    reported_zone_id: 7,
    boot_id: 'boot-001',
    sequence: 12,
    schema_version: 1,
    device_uptime_ms: 120000,
    received_at_utc: '2026-12-16T00:00:00.000Z',
    source: 'physical',
    temperature_c: 24.5,
    temperature_valid: true,
    humidity_pct: 61.2,
    humidity_valid: true,
    ultrasonic_distance_mm: 120,
    ultrasonic_distance_valid: true,
    stress_adc_raw: 0,
    stress_adc_valid: true,
    ...overrides,
  };
}

function makeLatest(items = [makeReading()]) {
  return { items, count: items.length };
}

function makeStatus(
  state = 'CONNECTED_AND_RECEIVING',
  devices = [{
    device_id: 'SZR-ESP32-001',
    reported_zone_id: 7,
    last_received_at_utc: '2026-12-16T00:00:00.000Z',
    freshness_state: state,
    temperature_valid: true,
    humidity_valid: true,
    ultrasonic_distance_valid: true,
    stress_adc_valid: true,
  }],
  listener = {
    running: true,
    connected: state !== 'DISCONNECTED',
    port: '/dev/ttyUSB0',
  },
) {
  return {
    listener,
    freshness_threshold_seconds: 30,
    freshness_state: state,
    devices,
  };
}

function createHarness({
  role = 'admin',
  token = 'test-access-token',
  latest = makeLatest(),
  status = makeStatus(),
  fetchLatest,
  fetchStatus,
  now = () => new Date('2026-12-16T00:01:00.000Z'),
} = {}) {
  const documentRef = new MockDocument();
  const values = new Map();
  if (role !== undefined) values.set('auth_role', role);
  if (token) values.set('auth_token', token);
  const storage = {
    getItem(key) {
      return values.get(key) ?? null;
    },
    removeItem(key) {
      values.delete(key);
    },
  };
  const listeners = new Map();
  const windowRef = {
    addEventListener(name, callback) {
      listeners.set(name, callback);
    },
    removeEventListener(name, callback) {
      if (listeners.get(name) === callback) listeners.delete(name);
    },
  };
  const requests = { latest: 0, status: 0 };
  let latestHandler = fetchLatest ?? (() => Promise.resolve(latest));
  let statusHandler = fetchStatus ?? (() => Promise.resolve(status));
  const api = {
    fetchPhysicalTelemetryLatest() {
      requests.latest += 1;
      return latestHandler();
    },
    fetchPhysicalTelemetryStatus() {
      requests.status += 1;
      return statusHandler();
    },
  };
  const timers = [];
  const clearedTimers = [];
  const dispose = initializePhysicalTelemetry(api, {
    documentRef,
    windowRef,
    storage,
    setIntervalFn(callback, delay) {
      timers.push({ callback, delay });
      return timers.length;
    },
    clearIntervalFn(id) {
      clearedTimers.push(id);
    },
    now,
  });

  return {
    documentRef,
    elements: documentRef.elements,
    values,
    listeners,
    documentListeners: documentRef.listeners,
    requests,
    timers,
    clearedTimers,
    dispose,
    setLatestHandler(handler) {
      latestHandler = handler;
    },
    setStatusHandler(handler) {
      statusHandler = handler;
    },
    setDocumentHidden(hidden) {
      documentRef.hidden = hidden;
      documentRef.listeners.get('visibilitychange')?.();
    },
  };
}

function getText(harness, id) {
  return harness.elements.get(id).textContent;
}

async function flushPromises() {
  await new Promise(resolve => setImmediate(resolve));
}

test('Admin sees the panel and requests latest readings and status', async () => {
  const harness = createHarness({ role: 'admin' });
  await flushPromises();

  assert.equal(harness.elements.get('physical-telemetry-panel').hidden, false);
  assert.deepEqual(harness.requests, { latest: 1, status: 1 });
  assert.match(getText(harness, 'physical-telemetry-devices'), /SZR-ESP32-001/);
});

test('Maintenance sees the panel and requests latest readings and status', async () => {
  const harness = createHarness({ role: 'maintenance' });
  await flushPromises();

  assert.equal(harness.elements.get('physical-telemetry-panel').hidden, false);
  assert.deepEqual(harness.requests, { latest: 1, status: 1 });
});

test('Viewer, missing-role, unknown-role, and missing-token users make no requests', async t => {
  for (const [label, options] of [
    ['Viewer', { role: 'viewer' }],
    ['missing role', { role: null }],
    ['unknown role', { role: 'operator' }],
    ['missing token', { role: 'admin', token: null }],
  ]) {
    await t.test(label, async () => {
      const harness = createHarness(options);
      await flushPromises();

      assert.equal(harness.elements.get('physical-telemetry-panel').hidden, true);
      assert.deepEqual(harness.requests, { latest: 0, status: 0 });
      assert.equal(harness.timers.length, 0);
    });
  }
});

test('renders physical provenance, reported zone, safe values, and validity', async () => {
  const reading = makeReading({
    device_id: '<sensor-001>',
    temperature_c: 0,
    humidity_pct: null,
    humidity_valid: false,
    ultrasonic_distance_mm: 19,
    ultrasonic_distance_valid: false,
    stress_adc_raw: 0,
  });
  const harness = createHarness({
    latest: makeLatest([reading]),
    status: makeStatus('CONNECTED_AND_RECEIVING', [{
      ...makeStatus().devices[0],
      device_id: '<sensor-001>',
    }]),
  });
  await flushPromises();

  const card = harness.elements.get('physical-telemetry-devices').children[0];
  assert.match(card.textContent, /Source PHYSICAL/);
  assert.match(card.textContent, /Device ID <sensor-001>/);
  assert.match(card.textContent, /Device-reported zone ID 7/);
  assert.match(card.textContent, /Temperature \(°C\) 0/);
  assert.match(card.textContent, /Relative humidity \(%\) N\/A/);
  assert.match(card.textContent, /Humidity validity INVALID \/ UNAVAILABLE/);
  assert.match(card.textContent, /Ultrasonic distance \(mm\) N\/A/);
  assert.match(card.textContent, /Ultrasonic validity INVALID \/ UNAVAILABLE/);
  assert.match(card.textContent, /Raw ADC count 0/);
  assert.match(card.textContent, /Last received \(UTC\) 2026-12-16T00:00:00.000Z/);

  const indexHtml = await readFile(
    new URL('../frontend/index.html', import.meta.url),
    'utf8',
  );
  assert.match(indexHtml, /Device-reported zone ID — not verified airport-zone mapping\./);
  assert.doesNotMatch(card.textContent, /stress percentage|rubber thickness|FOD/i);
});

test('an invalid measurement displays N/A even if a value is present', async () => {
  const harness = createHarness({
    latest: makeLatest([makeReading({
      temperature_c: 42,
      temperature_valid: false,
    })]),
  });
  await flushPromises();

  const card = harness.elements.get('physical-telemetry-devices').children[0];
  assert.match(card.textContent, /Temperature \(°C\) N\/A/);
  assert.match(card.textContent, /Temperature validity INVALID \/ UNAVAILABLE/);
});

for (const state of [
  'CONNECTED_AND_RECEIVING',
  'CONNECTED_BUT_STALE',
  'DISCONNECTED',
]) {
  test(`renders ${state} freshness from the status API`, async () => {
    const harness = createHarness({
      status: makeStatus(state),
    });
    await flushPromises();

    assert.equal(getText(harness, 'physical-telemetry-freshness'), state);
    assert.match(
      getText(harness, 'physical-telemetry-devices'),
      new RegExp(`Device freshness ${state}`),
    );
  });
}

test('NO_DATA with an empty list does not invent a device or reading', async () => {
  const harness = createHarness({
    latest: makeLatest([]),
    status: makeStatus('NO_DATA', []),
  });
  await flushPromises();

  assert.equal(getText(harness, 'physical-telemetry-state'), 'NO_DATA');
  assert.equal(getText(harness, 'physical-telemetry-freshness'), 'NO_DATA');
  assert.equal(harness.elements.get('physical-telemetry-devices').children.length, 0);
  assert.equal(getText(harness, 'physical-listener-running'), 'RUNNING');
  assert.equal(getText(harness, 'physical-serial-connection'), 'CONNECTED');
});

test('listener process and serial connection are displayed independently', async () => {
  const harness = createHarness({
    status: makeStatus(
      'CONNECTED_AND_RECEIVING',
      makeStatus().devices,
      { running: false, connected: true, port: null },
    ),
  });
  await flushPromises();

  assert.equal(getText(harness, 'physical-listener-running'), 'STOPPED');
  assert.equal(getText(harness, 'physical-serial-connection'), 'CONNECTED');
  assert.equal(getText(harness, 'physical-telemetry-freshness'), 'CONNECTED_AND_RECEIVING');
});

test('HTTP 403 displays access denied, stops polling, and preserves the session', async () => {
  const forbidden = Object.assign(new Error('forbidden'), { status: 403 });
  const harness = createHarness({
    fetchLatest: () => Promise.reject(forbidden),
  });
  await flushPromises();

  assert.equal(getText(harness, 'physical-telemetry-state'), 'ACCESS DENIED');
  assert.equal(harness.values.get('auth_token'), 'test-access-token');
  assert.equal(harness.values.get('auth_role'), 'admin');
  assert.deepEqual(harness.clearedTimers, [1]);
  assert.equal(harness.elements.get('physical-telemetry-devices').children.length, 0);
});

test('refresh errors are shown while last successful readings and timestamps are preserved', async () => {
  const harness = createHarness();
  await flushPromises();
  const card = harness.elements.get('physical-telemetry-devices').children[0];
  const originalCardText = card.textContent;
  const originalLastSuccess = getText(harness, 'physical-telemetry-last-success');
  const httpError = Object.assign(new Error('request failed'), { status: 500 });

  harness.setLatestHandler(() => Promise.reject(httpError));
  harness.setStatusHandler(() => Promise.reject(new TypeError('network failed')));
  harness.timers[0].callback();
  await flushPromises();

  assert.equal(
    harness.elements.get('physical-telemetry-devices').children[0].textContent,
    originalCardText,
  );
  assert.equal(getText(harness, 'physical-telemetry-last-success'), originalLastSuccess);
  assert.equal(
    getText(harness, 'physical-telemetry-state'),
    'REFRESH ERROR — SHOWING LAST SUCCESSFUL READINGS',
  );
  assert.match(getText(harness, 'physical-telemetry-error'), /LATEST: HTTP 500/);
  assert.match(getText(harness, 'physical-telemetry-error'), /STATUS: Network or response error/);
  assert.match(originalCardText, /Last received \(UTC\) 2026-12-16T00:00:00.000Z/);
});

test('one endpoint can update while the other endpoint failure is reported', async () => {
  const harness = createHarness();
  await flushPromises();
  const staleStatus = makeStatus('CONNECTED_BUT_STALE', [{
    ...makeStatus().devices[0],
    last_received_at_utc: '2026-12-16T00:00:15.000Z',
    freshness_state: 'CONNECTED_BUT_STALE',
  }]);
  harness.setLatestHandler(() => Promise.reject(
    Object.assign(new Error('request failed'), { status: 500 }),
  ));
  harness.setStatusHandler(() => Promise.resolve(staleStatus));

  harness.timers[0].callback();
  await flushPromises();

  const cardText = harness.elements.get('physical-telemetry-devices').children[0].textContent;
  assert.match(cardText, /Temperature \(°C\) 24\.5/);
  assert.match(cardText, /Last received \(UTC\) 2026-12-16T00:00:00.000Z/);
  assert.match(cardText, /Device freshness N\/A/);
  assert.equal(getText(harness, 'physical-telemetry-freshness'), 'CONNECTED_BUT_STALE');
  assert.match(
    getText(harness, 'physical-telemetry-error'),
    /LATEST: HTTP 500/,
  );
});

test('only one status/latest refresh can run at a time', async () => {
  let resolveLatest;
  let resolveStatus;
  const harness = createHarness({
    fetchLatest: () => new Promise(resolve => {
      resolveLatest = resolve;
    }),
    fetchStatus: () => new Promise(resolve => {
      resolveStatus = resolve;
    }),
  });
  await flushPromises();
  assert.deepEqual(harness.requests, { latest: 1, status: 1 });

  harness.timers[0].callback();
  await flushPromises();
  assert.deepEqual(harness.requests, { latest: 1, status: 1 });

  resolveLatest(makeLatest());
  resolveStatus(makeStatus());
  await flushPromises();
  await flushPromises();
});

test('polling stops when the document becomes hidden', async () => {
  const harness = createHarness();
  await flushPromises();

  harness.setDocumentHidden(true);
  harness.timers[0].callback();
  await flushPromises();

  assert.deepEqual(harness.requests, { latest: 1, status: 1 });
  assert.deepEqual(harness.clearedTimers, [1]);
});

test('polling resumes and refreshes when the document becomes visible', async () => {
  const harness = createHarness();
  await flushPromises();

  harness.setDocumentHidden(true);
  harness.setDocumentHidden(false);
  await flushPromises();

  assert.deepEqual(harness.requests, { latest: 2, status: 2 });
  assert.equal(harness.timers.length, 2);
  assert.deepEqual(harness.clearedTimers, [1]);
});

test('repeated visibility events do not create duplicate polling intervals', async () => {
  const harness = createHarness();
  await flushPromises();
  harness.setDocumentHidden(true);

  harness.setDocumentHidden(false);
  harness.setDocumentHidden(false);
  await flushPromises();

  assert.equal(harness.timers.length, 2);
  assert.deepEqual(harness.clearedTimers, [1]);
});

test('visibility refresh queues behind existing requests without overlap', async () => {
  let resolveLatest;
  let resolveStatus;
  const harness = createHarness({
    fetchLatest: () => new Promise(resolve => {
      resolveLatest = resolve;
    }),
    fetchStatus: () => new Promise(resolve => {
      resolveStatus = resolve;
    }),
  });
  await flushPromises();
  assert.deepEqual(harness.requests, { latest: 1, status: 1 });

  harness.setDocumentHidden(true);
  harness.setDocumentHidden(false);
  await flushPromises();
  assert.deepEqual(harness.requests, { latest: 1, status: 1 });

  resolveLatest(makeLatest());
  resolveStatus(makeStatus());
  await flushPromises();
  await flushPromises();

  assert.deepEqual(harness.requests, { latest: 2, status: 2 });
  resolveLatest(makeLatest());
  resolveStatus(makeStatus());
  await flushPromises();
  await flushPromises();
});

test('polls every 15 seconds and cleans up on dispose and pagehide', async t => {
  await t.test('dispose', async () => {
    const harness = createHarness();
    await flushPromises();
    assert.equal(harness.timers[0].delay, 15000);

    harness.dispose();
    harness.dispose();

    assert.deepEqual(harness.clearedTimers, [1]);
    assert.equal(harness.listeners.has('pagehide'), false);
    assert.equal(harness.documentListeners.has('visibilitychange'), false);
    harness.setDocumentHidden(true);
    harness.setDocumentHidden(false);
    assert.equal(harness.timers.length, 1);
    assert.deepEqual(harness.requests, { latest: 1, status: 1 });
  });

  await t.test('pagehide', async () => {
    const harness = createHarness();
    const pagehide = harness.listeners.get('pagehide');
    assert.equal(typeof pagehide, 'function');

    pagehide();

    assert.deepEqual(harness.clearedTimers, [1]);
    assert.equal(harness.listeners.has('pagehide'), false);
    assert.equal(harness.documentListeners.has('visibilitychange'), false);
  });
});
