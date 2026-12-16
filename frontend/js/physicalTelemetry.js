const REFRESH_INTERVAL_MS = 15000;
const AUTHORIZED_ROLES = new Set(['admin', 'maintenance']);
const FRESHNESS_STATES = new Set([
  'CONNECTED_AND_RECEIVING',
  'CONNECTED_BUT_STALE',
  'DISCONNECTED',
  'NO_DATA',
]);

function isRecord(value) {
  return value !== null && typeof value === 'object' && !Array.isArray(value);
}

function validateLatestResponse(response) {
  if (
    !isRecord(response)
    || !Array.isArray(response.items)
    || !response.items.every(isRecord)
  ) {
    throw new Error('Unexpected latest telemetry response.');
  }
  return response;
}

function validateStatusResponse(response) {
  if (
    !isRecord(response)
    || !isRecord(response.listener)
    || typeof response.listener.running !== 'boolean'
    || typeof response.listener.connected !== 'boolean'
    || !FRESHNESS_STATES.has(response.freshness_state)
    || !Array.isArray(response.devices)
    || !response.devices.every(device =>
      isRecord(device)
      && typeof device.device_id === 'string'
      && FRESHNESS_STATES.has(device.freshness_state))
  ) {
    throw new Error('Unexpected telemetry status response.');
  }
  return response;
}

function measurementText(value, valid) {
  if (valid !== true || value === null || typeof value !== 'number' || !Number.isFinite(value)) {
    return 'N/A';
  }
  return String(value);
}

function validityText(valid) {
  if (valid === true) return 'VALID';
  if (valid === false) return 'INVALID / UNAVAILABLE';
  return 'N/A';
}

function timestampText(value) {
  if (typeof value !== 'string') return 'N/A';
  const timestamp = new Date(value);
  return Number.isFinite(timestamp.getTime()) ? timestamp.toISOString() : 'N/A';
}

function appendField(documentRef, list, labelText, valueText) {
  const label = documentRef.createElement('dt');
  label.textContent = labelText;
  const value = documentRef.createElement('dd');
  value.textContent = valueText;
  list.append(label, value);
}

function createDeviceCard(documentRef, reading, status) {
  const card = documentRef.createElement('article');
  card.className = 'physical-device-card';

  const heading = documentRef.createElement('h3');
  heading.textContent = 'PHYSICAL DEVICE READING';
  card.append(heading);

  const fields = documentRef.createElement('dl');
  fields.className = 'physical-device-fields';
  appendField(
    documentRef,
    fields,
    'Source',
    reading.source === 'physical' ? 'PHYSICAL' : 'N/A',
  );
  appendField(
    documentRef,
    fields,
    'Device ID',
    typeof reading.device_id === 'string' ? reading.device_id : 'N/A',
  );
  appendField(
    documentRef,
    fields,
    'Device-reported zone ID',
    Number.isInteger(reading.reported_zone_id)
      ? String(reading.reported_zone_id)
      : 'N/A',
  );
  appendField(
    documentRef,
    fields,
    'Temperature (°C)',
    measurementText(reading.temperature_c, reading.temperature_valid),
  );
  appendField(
    documentRef,
    fields,
    'Temperature validity',
    validityText(reading.temperature_valid),
  );
  appendField(
    documentRef,
    fields,
    'Relative humidity (%)',
    measurementText(reading.humidity_pct, reading.humidity_valid),
  );
  appendField(
    documentRef,
    fields,
    'Humidity validity',
    validityText(reading.humidity_valid),
  );
  appendField(
    documentRef,
    fields,
    'Ultrasonic distance (mm)',
    measurementText(
      reading.ultrasonic_distance_mm,
      reading.ultrasonic_distance_valid,
    ),
  );
  appendField(
    documentRef,
    fields,
    'Ultrasonic validity',
    validityText(reading.ultrasonic_distance_valid),
  );
  appendField(
    documentRef,
    fields,
    'Raw ADC count',
    measurementText(reading.stress_adc_raw, reading.stress_adc_valid),
  );
  appendField(
    documentRef,
    fields,
    'ADC validity',
    validityText(reading.stress_adc_valid),
  );
  appendField(
    documentRef,
    fields,
    'Last received (UTC)',
    timestampText(reading.received_at_utc),
  );
  appendField(
    documentRef,
    fields,
    'Device freshness',
    status?.last_received_at_utc === reading.received_at_utc
      && FRESHNESS_STATES.has(status.freshness_state)
      ? status.freshness_state
      : 'N/A',
  );
  card.append(fields);
  return card;
}

function describeFailure(error) {
  return Number.isInteger(error?.status)
    ? `HTTP ${error.status}`
    : 'Network or response error';
}

export function initializePhysicalTelemetry(
  api,
  {
    documentRef = globalThis.document,
    windowRef = globalThis.window,
    storage = globalThis.sessionStorage,
    setIntervalFn = globalThis.setInterval,
    clearIntervalFn = globalThis.clearInterval,
    now = () => new Date(),
  } = {},
) {
  const panel = documentRef?.getElementById('physical-telemetry-panel');
  if (!panel) return () => {};

  const role = storage?.getItem('auth_role');
  const token = storage?.getItem('auth_token');
  if (!token || !AUTHORIZED_ROLES.has(role)) {
    panel.hidden = true;
    return () => {};
  }

  panel.hidden = false;
  const elements = {
    state: documentRef.getElementById('physical-telemetry-state'),
    lastSuccess: documentRef.getElementById('physical-telemetry-last-success'),
    error: documentRef.getElementById('physical-telemetry-error'),
    running: documentRef.getElementById('physical-listener-running'),
    connected: documentRef.getElementById('physical-serial-connection'),
    freshness: documentRef.getElementById('physical-telemetry-freshness'),
    devices: documentRef.getElementById('physical-telemetry-devices'),
  };

  let latestResponse = null;
  let statusResponse = null;
  let lastSuccessAt = null;
  let refreshInProgress = false;
  let refreshAfterCurrent = false;
  let authorizationDenied = false;
  let authenticationFailed = false;
  let disposed = false;
  let intervalId = null;

  function setText(element, value) {
    if (element) element.textContent = value;
  }

  function setError(message) {
    if (!elements.error) return;
    elements.error.textContent = message;
    elements.error.hidden = !message;
  }

  function renderStatus() {
    if (!statusResponse) {
      setText(elements.running, 'N/A');
      setText(elements.connected, 'N/A');
      setText(elements.freshness, 'N/A');
      return;
    }

    setText(
      elements.running,
      statusResponse.listener.running ? 'RUNNING' : 'STOPPED',
    );
    setText(
      elements.connected,
      statusResponse.listener.connected ? 'CONNECTED' : 'DISCONNECTED',
    );
    setText(elements.freshness, statusResponse.freshness_state);
  }

  function renderDevices() {
    if (!elements.devices) return;
    const readings = latestResponse?.items ?? [];
    const deviceStatuses = new Map(
      (statusResponse?.devices ?? []).map(device => [device.device_id, device]),
    );
    const cards = readings.map(reading => createDeviceCard(
      documentRef,
      reading,
      deviceStatuses.get(reading.device_id),
    ));
    elements.devices.replaceChildren(...cards);
  }

  function renderState(errors) {
    if (authorizationDenied) {
      setText(elements.state, 'ACCESS DENIED');
      return;
    }
    if (errors.length > 0) {
      setText(
        elements.state,
        latestResponse?.items.length > 0
          ? 'REFRESH ERROR — SHOWING LAST SUCCESSFUL READINGS'
          : 'API / NETWORK ERROR',
      );
      return;
    }
    if (latestResponse && latestResponse.items.length === 0) {
      setText(elements.state, 'NO_DATA');
      return;
    }
    if (statusResponse?.freshness_state === 'NO_DATA') {
      setText(elements.state, 'NO_DATA');
      return;
    }
    setText(elements.state, 'PHYSICAL TELEMETRY UPDATED');
  }

  function stopPolling() {
    if (intervalId !== null) {
      clearIntervalFn(intervalId);
      intervalId = null;
    }
  }

  function startPolling() {
    if (
      disposed
      || authorizationDenied
      || authenticationFailed
      || documentRef.hidden
      || intervalId !== null
    ) {
      return;
    }
    intervalId = setIntervalFn(() => {
      void refresh();
    }, REFRESH_INTERVAL_MS);
  }

  function handleVisibilityChange() {
    if (disposed) return;
    if (documentRef.hidden) {
      refreshAfterCurrent = false;
      stopPolling();
      return;
    }

    startPolling();
    void refresh(true);
  }

  function finishRefresh() {
    const shouldRefresh = refreshAfterCurrent
      && !disposed
      && !documentRef.hidden
      && !authorizationDenied
      && !authenticationFailed;
    refreshAfterCurrent = false;
    refreshInProgress = false;
    if (shouldRefresh) void refresh();
  }

  function dispose() {
    if (disposed) return;
    disposed = true;
    refreshAfterCurrent = false;
    stopPolling();
    windowRef?.removeEventListener?.('pagehide', dispose);
    documentRef?.removeEventListener?.('visibilitychange', handleVisibilityChange);
  }

  async function refresh(queueIfInProgress = false) {
    if (
      disposed
      || documentRef.hidden
      || authorizationDenied
      || authenticationFailed
    ) {
      return;
    }
    if (refreshInProgress) {
      if (queueIfInProgress) refreshAfterCurrent = true;
      return;
    }
    refreshInProgress = true;
    if (!latestResponse && !statusResponse) {
      setText(elements.state, 'LOADING');
    }
    setError('');

    const results = await Promise.allSettled([
      Promise.resolve().then(() => api.fetchPhysicalTelemetryLatest()),
      Promise.resolve().then(() => api.fetchPhysicalTelemetryStatus()),
    ]);

    if (disposed) {
      finishRefresh();
      return;
    }

    const failures = results
      .filter(result => result.status === 'rejected')
      .map(result => result.reason);
    if (failures.some(error => error?.status === 403)) {
      authorizationDenied = true;
      refreshAfterCurrent = false;
      stopPolling();
      latestResponse = null;
      statusResponse = null;
      renderStatus();
      renderDevices();
      setError('');
      setText(elements.state, 'ACCESS DENIED');
      finishRefresh();
      return;
    }
    if (failures.some(error => error?.status === 401)) {
      authenticationFailed = true;
      refreshAfterCurrent = false;
      stopPolling();
      setText(elements.state, 'AUTHENTICATION REQUIRED — REDIRECTING TO LOGIN');
      setError('');
      finishRefresh();
      return;
    }

    const errorMessages = [];
    results.forEach((result, index) => {
      const endpoint = index === 0 ? 'LATEST' : 'STATUS';
      if (result.status === 'rejected') {
        if (result.reason?.status !== 401) {
          errorMessages.push(`${endpoint}: ${describeFailure(result.reason)}`);
        }
        return;
      }

      try {
        if (index === 0) {
          latestResponse = validateLatestResponse(result.value);
        } else {
          statusResponse = validateStatusResponse(result.value);
        }
        lastSuccessAt = now().toISOString();
      } catch {
        errorMessages.push(`${endpoint}: INVALID RESPONSE`);
      }
    });

    if (lastSuccessAt) {
      setText(
        elements.lastSuccess,
        `LAST SUCCESSFUL API RESPONSE (UTC): ${lastSuccessAt}`,
      );
    }
    setError(errorMessages.length > 0 ? `REFRESH ERROR — ${errorMessages.join('; ')}` : '');
    renderStatus();
    renderDevices();
    renderState(errorMessages);
    finishRefresh();
  }

  setText(elements.state, 'LOADING');
  renderStatus();
  renderDevices();
  windowRef?.addEventListener?.('pagehide', dispose, { once: true });
  documentRef?.addEventListener?.('visibilitychange', handleVisibilityChange);
  if (!documentRef.hidden) {
    startPolling();
    void refresh();
  }
  return dispose;
}
