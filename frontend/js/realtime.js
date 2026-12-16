/**
 * WebSocket Real-time Updates Manager
 * Handles live data push from server with token auth and retry logic
 */

class RealtimeManager {
    constructor() {
        this.ws = null;
        this.connected = false;
        this.reconnectAttempts = 0;
        this.maxReconnectAttempts = 3;
        this.reconnectDelay = 5000; // 5 seconds
        this.reconnectTimeout = null;
        this.heartbeatTimeout = null;
        this.shouldReconnect = true;
        this.hasLiveUpdate = false;
        this.invalidPayloadLogged = false;

        this.warningBanner = null;
        this.connectionStatus = null;
    }

    /**
     * Initialize WebSocket connection
     */
    connect() {
        // Check if already logged in
        const token = sessionStorage.getItem('auth_token');
        if (!token) {
            console.log('No auth token, skipping WebSocket');
            return;
        }

        // Get WebSocket URL
        const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
        const host = window.location.host;
        const url = `${protocol}//${host}/ws/live?token=${encodeURIComponent(token)}`;

        console.log('Connecting to WebSocket');

        try {
            this.ws = new WebSocket(url);
            this.ws.onopen = () => this._onOpen();
            this.ws.onmessage = (event) => this._onMessage(event);
            this.ws.onerror = (event) => this._onError(event);
            this.ws.onclose = () => this._onClose();
        } catch (err) {
            console.error('WebSocket connection failed');
            this._scheduleReconnect();
        }
    }

    /**
     * Handle WebSocket open
     */
    _onOpen() {
        console.log('WebSocket connected');
        this.connected = true;
        this.reconnectAttempts = 0;

        // Hide warning banner if shown
        if (this.warningBanner) {
            this.warningBanner.style.display = 'none';
        }

        // Update status
        this._updateConnectionStatus(true);

        // Clear any pending reconnect timeout
        if (this.reconnectTimeout) {
            clearTimeout(this.reconnectTimeout);
            this.reconnectTimeout = null;
        }

        // Setup heartbeat to detect drops
        this._setupHeartbeat();
    }

    /**
     * Handle incoming WebSocket message
     */
    _onMessage(event) {
        try {
            const data = JSON.parse(event.data);
            if (data && data.type === 'live_update') {
                this._processLiveUpdate(data);
            }
        } catch (err) {
            this._logInvalidPayload(`invalid JSON: ${err.message}`);
        } finally {
            if (this.heartbeatTimeout) {
                clearTimeout(this.heartbeatTimeout);
            }
            this._setupHeartbeat();
        }
    }

    /**
     * Handle WebSocket error
     */
    _onError(event) {
        console.error('WebSocket error');
        this._updateConnectionStatus(false);
    }

    /**
     * Handle WebSocket close
     */
    _onClose() {
        console.log('WebSocket disconnected');
        this.connected = false;
        this.hasLiveUpdate = false;
        this._updateConnectionStatus(false);

        // Clear heartbeat
        if (this.heartbeatTimeout) {
            clearTimeout(this.heartbeatTimeout);
        }

        // Show warning banner
        if (this.warningBanner) {
            this.warningBanner.style.display = 'grid';
        }

        // Try to reconnect
        if (this.shouldReconnect && this.reconnectAttempts < this.maxReconnectAttempts) {
            this._scheduleReconnect();
        } else if (this.reconnectAttempts >= this.maxReconnectAttempts) {
            console.warn('Max reconnection attempts reached, falling back to polling');
            this._fallbackToPolling();
        }
    }

    /**
     * Schedule WebSocket reconnection
     */
    _scheduleReconnect() {
        this.reconnectAttempts++;
        const delay = this.reconnectDelay * Math.pow(1.5, this.reconnectAttempts - 1);
        
        console.log(`Reconnecting in ${delay}ms (attempt ${this.reconnectAttempts}/${this.maxReconnectAttempts})`);

        if (this.reconnectTimeout) {
            clearTimeout(this.reconnectTimeout);
        }

        this.reconnectTimeout = setTimeout(() => {
            this.connect();
        }, delay);
    }

    /**
     * Fallback to polling if WebSocket fails
     */
    _fallbackToPolling() {
        // Each page owns a REST refresh interval, which remains active offline.
        console.info('Page REST polling remains active while WebSocket is offline');
    }

    /**
     * Setup heartbeat to detect connection drops
     */
    _setupHeartbeat() {
        if (this.heartbeatTimeout) {
            clearTimeout(this.heartbeatTimeout);
        }

        // Trigger fallback if no message for 30 seconds
        this.heartbeatTimeout = setTimeout(() => {
            if (this.ws && this.ws.readyState === WebSocket.OPEN) {
                console.warn('WebSocket heartbeat timeout');
                this.ws.close();
            }
        }, 30000);
    }

    /**
     * Process live update data
     */
    _processLiveUpdate(data) {
        const validationError = this._validateLiveUpdate(data);
        if (validationError) {
            this._logInvalidPayload(validationError);
            return false;
        }

        this.invalidPayloadLogged = false;
        this._updateKPIBoxes(data.kpis, data.active_alerts);
        this.latestZones = data.zones;
        this._updateZoneIndicators(data.zones);
        this._updateLiveTimestamp(data.timestamp);
        this.hasLiveUpdate = true;
        return true;
    }

    _logInvalidPayload(reason) {
        if (!this.invalidPayloadLogged) {
            console.warn(`Ignoring malformed live update: ${reason}`);
            this.invalidPayloadLogged = true;
        }
    }

    _validateLiveUpdate(data) {
        const isRecord = value => value !== null
            && typeof value === 'object'
            && !Array.isArray(value);
        const hasOwn = (value, key) =>
            Object.prototype.hasOwnProperty.call(value, key);
        const isCount = value =>
            Number.isSafeInteger(value) && value >= 0;
        const isNullableNumber = value =>
            value === null || (typeof value === 'number' && Number.isFinite(value));

        if (!isRecord(data) || data.type !== 'live_update') {
            return 'payload must be a live_update object';
        }
        if (typeof data.timestamp !== 'string' || !Number.isFinite(Date.parse(data.timestamp))) {
            return 'timestamp must be a valid date string';
        }
        if (!isRecord(data.zones)) {
            return 'zones must be an object';
        }
        if (!isCount(data.active_alerts)) {
            return 'active_alerts must be a non-negative integer';
        }
        if (!isRecord(data.kpis)) {
            return 'kpis must be an object';
        }

        const kpis = data.kpis;
        if (!isCount(kpis.flights)) {
            return 'kpis.flights must be a non-negative integer';
        }
        if (!isCount(kpis.anomalies)) {
            return 'kpis.anomalies must be a non-negative integer';
        }
        if (!hasOwn(kpis, 'worst_zone')
            || !(kpis.worst_zone === null
                || (typeof kpis.worst_zone === 'string'
                    && /^zone\s+[1-9]\d*$/i.test(kpis.worst_zone)))) {
            return 'kpis.worst_zone must be null or a zone name';
        }
        for (const key of ['avg_stress', 'avg_rubber', 'max_stress']) {
            if (!hasOwn(kpis, key) || !isNullableNumber(kpis[key])) {
                return `kpis.${key} must be a finite number or null`;
            }
        }

        const statuses = new Set(['NORMAL', 'HIGH', 'CRITICAL', 'NO_DATA']);
        const zoneMetrics = ['avg_stress', 'avg_rubber', 'max_temp', 'max_humidity'];
        for (const [zoneId, zone] of Object.entries(data.zones)) {
            if (!/^[1-9]\d*$/.test(zoneId) || !Number.isSafeInteger(Number(zoneId))) {
                return `zones.${zoneId} has an invalid zone identifier`;
            }
            if (!isRecord(zone)) {
                return `zones.${zoneId} must be an object`;
            }
            if (typeof zone.name !== 'string' || !zone.name.trim()) {
                return `zones.${zoneId}.name must be a non-empty string`;
            }
            if (typeof zone.status !== 'string' || !statuses.has(zone.status)) {
                return `zones.${zoneId}.status is invalid`;
            }
            if (!isCount(zone.anomalies)) {
                return `zones.${zoneId}.anomalies must be a non-negative integer`;
            }
            for (const key of zoneMetrics) {
                if (!hasOwn(zone, key) || !isNullableNumber(zone[key])) {
                    return `zones.${zoneId}.${key} must be a finite number or null`;
                }
            }
        }

        return null;
    }

    /**
     * Update KPI boxes with new data
     */
    _updateKPIBoxes(kpis, activeAlerts) {
        if (document.body?.dataset?.liveKpis === 'false') {
            return;
        }
        this._setText(
            'kpi-flights',
            this._formatCount(kpis.flights, true),
        );
        this._setText('kpi-anomaly', this._formatCount(kpis.anomalies));
        this._setText('kpi-stress', this._formatMetric(kpis.avg_stress, 1));
        this._setText('kpi-rubber', this._formatMetric(kpis.avg_rubber, 1));
        this._setText('kpi-worst', this._formatWorstZone(kpis.worst_zone));

        const alertCount = this._formatCount(activeAlerts);
        this._setText('kpi-alerts', this._formatCount(activeAlerts, true));
        this._setText('kpi-total', alertCount);
        this._setText(
            'alert-count',
            alertCount === 'N/A' ? 'N/A' : `${alertCount} ACTIVE`,
        );
        try {
            const alertsElement = document.getElementById('kpi-alerts');
            if (alertsElement) {
                alertsElement.classList.remove('status-critical', 'status-normal');
                if (alertCount !== 'N/A') {
                    alertsElement.classList.add(
                        activeAlerts > 0 ? 'status-critical' : 'status-normal',
                    );
                }
            }
        } catch (err) {
            console.error('Error updating alert status:', err);
        }
    }

    /**
     * Update zone status indicators
     */
    _updateZoneIndicators(zones) {
        if (!zones || typeof zones !== 'object' || Array.isArray(zones)) {
            return;
        }

        const zoneGrid = document.getElementById('zone-grid');
        if (zoneGrid) {
            for (const zoneEl of zoneGrid.querySelectorAll('.zone-card')) {
                try {
                    const numberEl = zoneEl.querySelector('.zone-number');
                    const zoneNumber = numberEl?.textContent?.match(/\d+/)?.[0];
                    if (!zoneNumber) {
                        continue;
                    }

                    const zoneData = zones[String(Number(zoneNumber))];
                    this._renderZoneCard(zoneEl, zoneData);
                } catch (err) {
                    console.error('Error updating zone card:', err);
                }
            }
        }

        this._updateRunwayMetrics(zones);
    }

    _renderZoneCard(zoneEl, zoneData) {
        const isZoneData = zoneData && typeof zoneData === 'object'
            && !Array.isArray(zoneData);
        const stress = isZoneData ? zoneData.avg_stress : null;
        const stressText = this._formatMetric(stress, 1);
        const allowedStatuses = ['NORMAL', 'HIGH', 'CRITICAL', 'NO_DATA'];
        const status = stressText === 'N/A'
            ? 'NO_DATA'
            : typeof zoneData.status === 'string'
                && allowedStatuses.includes(zoneData.status.toUpperCase())
                ? zoneData.status.toUpperCase()
                : 'NO_DATA';
        const stateClass = status.toLowerCase().replace('_', '-');

        zoneEl.classList.remove('critical', 'high', 'normal', 'no-data');
        zoneEl.classList.add(stateClass);

        const statusEl = zoneEl.querySelector('.zone-status');
        if (statusEl) {
            statusEl.textContent = status === 'NO_DATA' ? 'NO DATA' : status;
            statusEl.classList.remove(
                'status-critical',
                'status-high',
                'status-normal',
                'no-data',
            );
            statusEl.classList.add(
                status === 'NO_DATA' ? 'no-data' : `status-${status.toLowerCase()}`,
            );
        }

        const stressEl = zoneEl.querySelector('.zone-value');
        if (stressEl) {
            stressEl.textContent = stressText;
        }
    }

    _updateRunwayMetrics(zones) {
        try {
            const activeTab = document.querySelector('#zone-tabs .tab-btn.active');
            const zoneNumber = activeTab?.textContent?.match(/\d+/)?.[0];
            if (!zoneNumber) {
                return;
            }

            const zoneData = zones[String(Number(zoneNumber))];
            this._setText(
                'm-stress',
                this._formatMetric(zoneData?.avg_stress, 1),
            );
            this._setText(
                'm-rubber',
                this._formatMetric(zoneData?.avg_rubber, 1),
            );
        } catch (err) {
            console.error('Error updating runway metrics:', err);
        }
    }

    _updateLiveTimestamp(timestamp) {
        const element = document.getElementById('last-update');
        if (!element) {
            return;
        }

        const date = typeof timestamp === 'string' ? new Date(timestamp) : null;
        element.textContent = date && Number.isFinite(date.getTime())
            ? date.toLocaleString(undefined, {
                timeZone: 'UTC',
                timeZoneName: 'short',
            })
            : 'N/A';
    }

    _setText(id, value) {
        try {
            const element = document.getElementById(id);
            if (element) {
                element.textContent = value;
            }
        } catch (err) {
            console.error(`Error updating ${id}:`, err);
        }
    }

    _formatCount(value, pad = false) {
        if (typeof value !== 'number' || !Number.isFinite(value) || value < 0) {
            return 'N/A';
        }
        const count = String(Math.trunc(value));
        return pad ? count.padStart(3, '0') : count;
    }

    _formatMetric(value, decimals, suffix = '') {
        if (typeof value !== 'number' || !Number.isFinite(value)) {
            return 'N/A';
        }
        return `${value.toFixed(decimals)}${suffix}`;
    }

    _formatWorstZone(value) {
        let zoneNumber;
        if (typeof value === 'number' && Number.isInteger(value)) {
            zoneNumber = value;
        } else if (typeof value === 'string') {
            const match = value.trim().match(/^(?:zone\s*)?0*(\d+)$/i);
            zoneNumber = match ? Number(match[1]) : null;
        }

        return Number.isInteger(zoneNumber) && zoneNumber > 0
            ? `Zone ${String(zoneNumber).padStart(2, '0')}`
            : 'N/A';
    }

    /**
     * Update connection status display
     */
    _updateConnectionStatus(connected) {
        try {
            if (!this.connectionStatus) {
                this.connectionStatus = document.getElementById('ws-connection-status');
            }

            if (!this.connectionStatus) {
                return;
            }

            const indicator = this.connectionStatus.querySelector('.status-indicator');
            const text = this.connectionStatus.querySelector('.status-text');
            if (indicator) {
                indicator.classList.remove('ok', 'critical');
                indicator.classList.add(connected ? 'ok' : 'critical');
            }
            if (text) {
                text.textContent = connected ? 'WS: LIVE' : 'WS: OFFLINE';
            }
        } catch (err) {
            console.error('Error updating connection status:', err);
        }
    }

    /**
     * Create and show warning banner
     */
    createWarningBanner() {
        if (this.warningBanner) {
            return;
        }

        this.warningBanner = document.createElement('div');
        this.warningBanner.id = 'signalLostBanner';
        this.warningBanner.style.cssText = `
            display: none;
            position: fixed;
            top: 0;
            left: 0;
            right: 0;
            height: 40px;
            background: #ff3333;
            color: #1a1a0e;
            border-bottom: 2px solid #1a1a0e;
            align-items: center;
            justify-content: center;
            font-weight: bold;
            font-size: 13px;
            text-transform: uppercase;
            letter-spacing: 1px;
            z-index: 1000;
            animation: pulse 1s infinite;
        `;
        this.warningBanner.textContent = '⚠️ SIGNAL LOST - ATTEMPTING RECONNECTION ⚠️';

        // Add CSS animation
        const style = document.createElement('style');
        style.textContent = `
            @keyframes pulse {
                0%, 100% { opacity: 1; }
                50% { opacity: 0.7; }
            }
        `;
        document.head.appendChild(style);

        document.body.insertBefore(this.warningBanner, document.body.firstChild);
    }

    /**
     * Disconnect and cleanup
     */
    disconnect() {
        this.shouldReconnect = false;

        if (this.reconnectTimeout) {
            clearTimeout(this.reconnectTimeout);
        }

        if (this.heartbeatTimeout) {
            clearTimeout(this.heartbeatTimeout);
        }

        if (this.ws) {
            this.ws.close();
            this.ws = null;
        }
    }
}

function initializeRealtime() {
    if (window.realtimeManager) {
        return;
    }

    // Check if user is still logged in
    const token = sessionStorage.getItem('auth_token');
    if (!token) {
        // Not logged in, redirect to login
        window.location.href = '/login.html';
        return null;
    }

    // Initialize real-time manager
    window.realtimeManager = new RealtimeManager();
    window.realtimeManager.createWarningBanner();
    window.realtimeManager._updateConnectionStatus(false);

    if (document.body) {
        document.body.style.marginTop = '0';
    }

    // Connect to WebSocket
    window.realtimeManager.connect();
    return window.realtimeManager;
}

if (!Object.prototype.hasOwnProperty.call(window, 'realtimeManager')) {
    window.realtimeManager = null;
}

if (typeof document !== 'undefined') {
    if (document.readyState === 'loading') {
        window.addEventListener('DOMContentLoaded', initializeRealtime, { once: true });
    } else {
        initializeRealtime();
    }
}

window.addEventListener('beforeunload', () => {
    if (window.realtimeManager) {
        const manager = window.realtimeManager;
        window.realtimeManager = null;
        manager.disconnect();
    }
}, { once: true });

export { RealtimeManager };
