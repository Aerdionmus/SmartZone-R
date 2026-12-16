/**
 * SmartZone-R - API Module
 * All fetch calls to FastAPI backend
 */

// Use window.location.origin for cross-domain compatibility
const BASE_URL = window.location.origin + '/api';
const AUTH_SESSION_KEYS = [
  'auth_token',
  'auth_role',
  'auth_username',
  'auth_expires_at',
];

class ApiError extends Error {
  constructor(status) {
    const messages = {
      401: 'Authentication required or session expired.',
      403: 'Access denied: insufficient permissions.',
    };

    super(messages[status] || `API request failed with HTTP ${status}.`);
    this.name = 'ApiError';
    this.status = status;
    this.code = status === 401
      ? 'unauthorized'
      : status === 403
        ? 'forbidden'
        : 'http_error';
  }
}

function clearAuthSession() {
  AUTH_SESSION_KEYS.forEach(key => sessionStorage.removeItem(key));
}

async function requestJson(url, options = {}) {
  const headers = new Headers(options.headers);
  const token = sessionStorage.getItem('auth_token');

  if (token) {
    headers.set('Authorization', `Bearer ${token}`);
  }

  const response = await fetch(url, { ...options, headers });
  if (!response.ok) {
    const error = new ApiError(response.status);
    if (response.status === 401) {
      clearAuthSession();
      window.location.href = '/login';
    }
    throw error;
  }

  return response.json();
}

function normalizeZoneId(zone) {
  if (typeof zone === 'number') {
    return Number.isSafeInteger(zone) && zone > 0 ? zone : null;
  }
  if (typeof zone === 'string' && /^\d+$/.test(zone.trim())) {
    const number = Number(zone);
    return Number.isSafeInteger(number) && number > 0 ? number : null;
  }
  return null;
}

// === STATUS ENDPOINTS ===
async function fetchStatus() {
  return requestJson(`${BASE_URL}/status`);
}

async function fetchPhysicalTelemetryLatest() {
  return requestJson(`${BASE_URL}/hardware/telemetry/latest`);
}

async function fetchPhysicalTelemetryStatus() {
  return requestJson(`${BASE_URL}/hardware/telemetry/status`);
}

// === FLIGHTS ENDPOINTS ===
async function fetchFlights(zone = null) {
  if (zone !== null) {
    const normalized = normalizeZoneId(zone);
    if (normalized === null) {
      throw new RangeError('Zone must be a positive integral identifier.');
    }
    return requestJson(`${BASE_URL}/flights?zone=${normalized}`);
  }
  const url = `${BASE_URL}/flights`;
  return requestJson(url);
}

async function fetchFlightsForZone(zone) {
  const normalized = normalizeZoneId(zone);
  if (normalized === null) {
    throw new RangeError('Zone must be a positive integral identifier.');
  }
  return requestJson(`${BASE_URL}/flights/zone/${normalized}`);
}

async function fetchLatestFlight() {
  return requestJson(`${BASE_URL}/flights/latest`);
}

// === ANALYTICS ENDPOINTS ===
async function fetchAnalyticsSummary() {
  return requestJson(`${BASE_URL}/analytics/summary`);
}

async function fetchZones() {
  return requestJson(`${BASE_URL}/analytics/zones`);
}

async function fetchTimeSeries(metric, zone = null) {
  const supported = new Set([
    'stress',
    'rubber_mm',
    'cracks_mm',
    'water_mm',
    'fod_weight_g',
    'temperature_C',
    'humidity_pct',
    'rain_mm',
  ]);
  if (!supported.has(metric)) {
    throw new RangeError('Unsupported analytics time-series metric.');
  }
  if (zone !== null) {
    const normalized = normalizeZoneId(zone);
    if (normalized === null) {
      throw new RangeError('Zone must be a positive integral identifier.');
    }
    return requestJson(
      `${BASE_URL}/analytics/timeseries?metric=${encodeURIComponent(metric)}&zone=${normalized}`,
    );
  }
  const url = `${BASE_URL}/analytics/timeseries?metric=${encodeURIComponent(metric)}`;
  return requestJson(url);
}

async function fetchHeatmap() {
  return requestJson(`${BASE_URL}/analytics/heatmap`);
}

// === ALERTS ENDPOINTS ===
async function fetchAlerts(severity = null) {
  const url = severity
    ? `${BASE_URL}/alerts?severity=${severity}`
    : `${BASE_URL}/alerts`;
  return requestJson(url);
}

async function fetchCriticalAlerts() {
  return requestJson(`${BASE_URL}/alerts/critical`);
}

async function fetchAlertsSummary() {
  return requestJson(`${BASE_URL}/alerts/summary`);
}

async function fetchAlertsByZone() {
  return requestJson(`${BASE_URL}/alerts/zones`);
}

// === EXPORT ALL FUNCTIONS ===
export {
  ApiError,
  normalizeZoneId,
  fetchStatus,
  fetchPhysicalTelemetryLatest,
  fetchPhysicalTelemetryStatus,
  fetchFlights,
  fetchFlightsForZone,
  fetchLatestFlight,
  fetchAnalyticsSummary,
  fetchZones,
  fetchTimeSeries,
  fetchHeatmap,
  fetchAlerts,
  fetchCriticalAlerts,
  fetchAlertsSummary,
  fetchAlertsByZone,
};
