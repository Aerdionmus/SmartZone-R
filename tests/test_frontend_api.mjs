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
