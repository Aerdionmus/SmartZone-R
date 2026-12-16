import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { test } from 'node:test';

const session = new Map();
globalThis.window = {
  location: {
    origin: 'https://smartzone.test',
    href: '',
  },
};
globalThis.sessionStorage = {
  getItem(key) {
    return session.get(key) ?? null;
  },
  removeItem(key) {
    session.delete(key);
  },
};

const apiSource = await readFile(
  new URL('../frontend/js/api.js', import.meta.url),
  'utf8',
);
const api = await import(
  `data:text/javascript;base64,${Buffer.from(apiSource).toString('base64')}`
);
const utilsSource = await readFile(
  new URL('../frontend/js/utils.js', import.meta.url),
  'utf8',
);
const utils = await import(
  `data:text/javascript;base64,${Buffer.from(utilsSource).toString('base64')}`
);

function setSession() {
  session.clear();
  session.set('auth_token', 'test-access-token');
  session.set('auth_role', 'viewer');
  session.set('auth_username', 'test-user');
  session.set('auth_expires_at', '2030-01-01T00:00:00.000Z');
}

function makeResponse(status, body = {}) {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => body,
  };
}

test('protected API requests attach the stored Bearer token', async () => {
  setSession();
  let request;
  globalThis.fetch = async (url, options) => {
    request = { url, options };
    return makeResponse(200, { ok: true });
  };

  assert.deepEqual(await api.fetchStatus(), { ok: true });
  assert.equal(request.url, 'https://smartzone.test/api/status');
  assert.equal(
    new Headers(request.options.headers).get('Authorization'),
    'Bearer test-access-token',
  );
});

test('physical telemetry API wrappers use the authenticated request helper', async () => {
  setSession();
  const requests = [];
  globalThis.fetch = async (url, options) => {
    requests.push({ url, options });
    return makeResponse(200, { items: [], count: 0 });
  };

  await api.fetchPhysicalTelemetryLatest();
  await api.fetchPhysicalTelemetryStatus();

  assert.deepEqual(
    requests.map(request => request.url),
    [
      'https://smartzone.test/api/hardware/telemetry/latest',
      'https://smartzone.test/api/hardware/telemetry/status',
    ],
  );
  assert.ok(requests.every(request =>
    new Headers(request.options.headers).get('Authorization')
      === 'Bearer test-access-token'));
});

test('the public login request remains unauthenticated', async () => {
  const loginPage = await readFile(
    new URL('../frontend/login.html', import.meta.url),
    'utf8',
  );
  const loginRequest = loginPage.match(
    /fetch\('\/api\/auth\/login',\s*\{([\s\S]*?)\n\s*\}\);/,
  );

  assert.ok(loginRequest, 'login page should POST to the public login endpoint');
  assert.match(loginRequest[1], /'Content-Type': 'application\/json'/);
  assert.doesNotMatch(loginRequest[1], /Authorization/);
});

test('HTTP 401 clears the session and redirects to login', async () => {
  setSession();
  window.location.href = '';
  globalThis.fetch = async () => makeResponse(401);

  await assert.rejects(api.fetchStatus(), error => {
    assert.ok(error instanceof api.ApiError);
    assert.equal(error.status, 401);
    assert.equal(error.code, 'unauthorized');
    return true;
  });

  assert.equal(session.size, 0);
  assert.equal(window.location.href, '/login');
});

test('HTTP 403 reports access denial without clearing the session', async () => {
  setSession();
  window.location.href = '';
  globalThis.fetch = async () => makeResponse(403);

  await assert.rejects(api.fetchStatus(), error => {
    assert.ok(error instanceof api.ApiError);
    assert.equal(error.status, 403);
    assert.equal(error.code, 'forbidden');
    assert.match(error.message, /Access denied/);
    return true;
  });

  assert.deepEqual([...session.entries()], [
    ['auth_token', 'test-access-token'],
    ['auth_role', 'viewer'],
    ['auth_username', 'test-user'],
    ['auth_expires_at', '2030-01-01T00:00:00.000Z'],
  ]);
  assert.equal(window.location.href, '');
});

test('physical telemetry wrappers preserve the shared 401 and 403 handling', async () => {
  for (const fetchPhysicalTelemetry of [
    api.fetchPhysicalTelemetryLatest,
    api.fetchPhysicalTelemetryStatus,
  ]) {
    setSession();
    window.location.href = '';
    globalThis.fetch = async () => makeResponse(401);

    await assert.rejects(fetchPhysicalTelemetry(), error => {
      assert.equal(error.status, 401);
      assert.equal(error.code, 'unauthorized');
      return true;
    });
    assert.equal(session.size, 0);
    assert.equal(window.location.href, '/login');

    setSession();
    window.location.href = '';
    globalThis.fetch = async () => makeResponse(403);

    await assert.rejects(fetchPhysicalTelemetry(), error => {
      assert.equal(error.status, 403);
      assert.equal(error.code, 'forbidden');
      return true;
    });
    assert.equal(session.get('auth_token'), 'test-access-token');
    assert.equal(session.get('auth_role'), 'viewer');
    assert.equal(window.location.href, '');
  }
});

test('other HTTP failures reject with their status instead of returning null', async () => {
  setSession();
  globalThis.fetch = async () => makeResponse(500);

  await assert.rejects(api.fetchStatus(), error => {
    assert.ok(error instanceof api.ApiError);
    assert.equal(error.status, 500);
    assert.equal(error.code, 'http_error');
    return true;
  });
});

test('zone identifiers are validated before analytics requests', async () => {
  const valid = [1, '03'];
  const invalid = [0, -1, 1.5, 'zone-3', String(Number.MAX_SAFE_INTEGER + 1), Number.MAX_SAFE_INTEGER + 1];

  for (const zone of valid) {
    assert.ok(utils.isValidZoneId(zone));
    assert.equal(api.normalizeZoneId(zone), Number(zone));
  }
  for (const zone of invalid) {
    assert.equal(utils.isValidZoneId(zone), false);
    assert.equal(api.normalizeZoneId(zone), null);
  }

  for (const zone of invalid) {
    await assert.rejects(api.fetchFlightsForZone(zone), RangeError);
  }
  await assert.rejects(api.fetchTimeSeries('stress', -1), RangeError);
  await assert.rejects(
    api.fetchTimeSeries('unsupported_metric'),
    RangeError,
  );
});
