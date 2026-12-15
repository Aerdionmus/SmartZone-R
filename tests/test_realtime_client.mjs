import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { test } from 'node:test';

const session = new Map([['auth_token', 'test jwt/secret']]);
const sockets = [];
const timeouts = [];
const logMessages = [];
const assertNoTokenLogging = (token, url) => {
  const capturedLogs = JSON.stringify(logMessages);
  assert.ok(!capturedLogs.includes(token));
  assert.ok(!capturedLogs.includes(url));
  assert.ok(!capturedLogs.includes('token='));
};
globalThis.window = {
  location: {
    protocol: 'https:',
    host: 'smartzone.test',
  },
  addEventListener() {},
};
globalThis.sessionStorage = {
  getItem(key) {
    return session.get(key) ?? null;
  },
};
globalThis.WebSocket = class {
  constructor(url) {
    this.url = url;
    sockets.push(this);
  }

  close() {}
};

const originalSetTimeout = globalThis.setTimeout;
const originalClearTimeout = globalThis.clearTimeout;
const originalConsoleMethods = {
  log: console.log,
  info: console.info,
  warn: console.warn,
  error: console.error,
};
globalThis.setTimeout = (callback, delay) => {
  timeouts.push({ callback, delay });
  return timeouts.length;
};
globalThis.clearTimeout = () => {};
for (const method of Object.keys(originalConsoleMethods)) {
  console[method] = (...args) => logMessages.push(args);
}

const realtimeSource = await readFile(
  new URL('../frontend/js/realtime.js', import.meta.url),
  'utf8',
);
const { RealtimeManager } = await import(
  `data:text/javascript;base64,${Buffer.from(realtimeSource).toString('base64')}`
);

test('connects with the token, avoids logging it, and reconnects', () => {
  const token = session.get('auth_token');
  const expectedUrl = `wss://smartzone.test/ws/live?token=${encodeURIComponent(token)}`;
  const manager = new RealtimeManager();

  manager.connect();

  assert.equal(sockets.length, 1);
  assert.equal(sockets[0].url, expectedUrl);
  assertNoTokenLogging(token, expectedUrl);

  sockets[0].onerror({ target: { url: expectedUrl } });
  assertNoTokenLogging(token, expectedUrl);

  manager._scheduleReconnect();
  assert.equal(timeouts.length, 1);
  assert.equal(timeouts[0].delay, 5000);
  timeouts[0].callback();

  assert.equal(sockets.length, 2);
  assert.equal(sockets[1].url, expectedUrl);
  assertNoTokenLogging(token, expectedUrl);

  manager.disconnect();
});

test.after(() => {
  globalThis.setTimeout = originalSetTimeout;
  globalThis.clearTimeout = originalClearTimeout;
  for (const [method, original] of Object.entries(originalConsoleMethods)) {
    console[method] = original;
  }
});
