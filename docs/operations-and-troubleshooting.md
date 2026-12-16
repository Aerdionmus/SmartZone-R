# Operations and Troubleshooting

## Backend does not start

Check `.env` for:

- A JWT secret of at least 32 characters.
- Non-empty and non-placeholder admin, maintenance, and viewer passwords.
- A positive integer `PHYSICAL_TELEMETRY_STALE_SECONDS`.

An invalid serial-port setting is not fatal, but an invalid serial baud or stale
seconds setting can prevent startup configuration.

## Database not found or empty

Confirm `DB_PATH` resolves to the intended persistent location. SQLite may be
missing and analytics may fall back to the optional CSV. Check application logs
for SQLite/CSV read failures.

Use `backend.generate_data` only when simulated runway data is intentionally needed.
Do not use it to populate or alter physical telemetry.

## Authentication failures

- Login is limited to `admin`, `maintenance`, and `viewer`.
- HTTP 401 means missing, malformed, or expired credentials.
- HTTP 403 means the role lacks the required permission.
- Refresh can only issue a token during the configured one-hour refresh window.

## CORS or same-origin issues

The frontend uses `window.location.origin` for API calls and derives WebSocket
host/protocol from the page. Serving the frontend separately can break this
assumption. The supported baseline is one FastAPI origin.

## Serial or physical telemetry missing

Inspect `/api/hardware/telemetry/status` with a role that has `hardware_read`.
Possible states are `NO_DATA`, `DISCONNECTED`, `CONNECTED_BUT_STALE`, and
`CONNECTED_AND_RECEIVING`.

Verify `SERIAL_PORT`, baud rate, serial permissions, device connection, and JSON
line output. Valid serial connectivity does not establish sensor calibration.

## Stale telemetry

Freshness is based on received UTC timestamps and
`PHYSICAL_TELEMETRY_STALE_SECONDS`. Future timestamps are reported stale or
invalid for freshness purposes. Verify system clock and ESP32 reception.

## WebSocket disconnections

The browser reconnects and retains REST polling fallback behavior. Verify:

- A valid JWT exists in session storage.
- `/ws/live` is proxied with WebSocket upgrade support.
- The reverse proxy supports long-lived connections.
- The application has not reached its connection limit.

## Frontend shows N/A or no data

This can indicate an empty source, invalid or missing timestamps, invalid zones,
null measurements, or a stale operational window. It is preferable to preserve
`N/A` rather than fabricate a numeric value.

## Known operational limitations

- SQLite is single-instance-oriented.
- WebSocket state is process-local.
- Physical telemetry does not affect `/ws/live`.
- Deployment secrets and remote database storage are not configured.
