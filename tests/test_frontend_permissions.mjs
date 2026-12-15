import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { test } from 'node:test';

const permissionsSource = await readFile(
  new URL('../frontend/js/uiPermissions.js', import.meta.url),
  'utf8',
);
const { updateFlightExportVisibility } = await import(
  `data:text/javascript;base64,${Buffer.from(permissionsSource).toString('base64')}`
);
const analyticsHtml = await readFile(
  new URL('../frontend/analytics.html', import.meta.url),
  'utf8',
);
const alertsHtml = await readFile(
  new URL('../frontend/alerts.html', import.meta.url),
  'utf8',
);

test('CSV export visibility follows the authenticated role and resets each time', () => {
  const exportButton = { hidden: true };

  updateFlightExportVisibility(exportButton, 'admin', 'test-access-token');
  assert.equal(exportButton.hidden, false);

  updateFlightExportVisibility(exportButton, 'maintenance', 'test-access-token');
  assert.equal(exportButton.hidden, false);

  updateFlightExportVisibility(exportButton, 'viewer', 'test-access-token');
  assert.equal(exportButton.hidden, true);

  updateFlightExportVisibility(exportButton, null, 'test-access-token');
  assert.equal(exportButton.hidden, true);

  updateFlightExportVisibility(exportButton, 'unknown', 'test-access-token');
  assert.equal(exportButton.hidden, true);

  updateFlightExportVisibility(exportButton, 'admin', null);
  assert.equal(exportButton.hidden, true);

  updateFlightExportVisibility(exportButton, 'admin', 'test-access-token');
  assert.equal(exportButton.hidden, false);
});

test('analytics starts with export hidden and uses the stored role for presentation', () => {
  assert.match(analyticsHtml, /id="export-csv-button" hidden/);
  assert.match(analyticsHtml, /sessionStorage\.getItem\('auth_token'\)/);
  assert.match(analyticsHtml, /sessionStorage\.getItem\('auth_role'\)/);
  assert.match(
    analyticsHtml,
    /updateFlightExportVisibility\([\s\S]*?'export-csv-button'[\s\S]*?role/,
  );
  assert.match(analyticsHtml, /window\.exportToCSV = async function/);
});

test('unsupported threshold controls are absent while alert viewing remains', () => {
  assert.match(
    alertsHtml,
    /Threshold configuration is currently unavailable\./,
  );
  assert.doesNotMatch(alertsHtml, /threshold-input|applyThresholds|SAVE THRESHOLDS/i);
  assert.doesNotMatch(alertsHtml, /onclick="[^"]*(?:applyThresholds|saveThresholds)/i);

  assert.match(alertsHtml, /async function loadAlerts\(\)/);
  assert.match(alertsHtml, /api\.fetchAlerts\(\)/);
  assert.match(alertsHtml, /id="alerts-table"/);
  assert.match(alertsHtml, /window\.generateReport = async function/);
});
