# Deployment Runbook

No remote deployment target or deployment credentials are configured in this
repository. The following describes a provider-neutral, single-instance deployment.

## Supported architecture

Deploy FastAPI and the frontend as one process. FastAPI serves both static frontend
files and `/api/*` plus `/ws/live`. Do not configure the frontend as an independent
static host unless the host and WebSocket proxy are also configured to reach this
application under the same origin or with matching CORS behavior.

The current frontend derives API URLs from `window.location.origin`, and the
WebSocket derives `ws:` or `wss:` from the browser location.

## Command

```bash
python -m pip install -r requirements.txt
PYTHONPATH=. python -m uvicorn backend.main:app --host 0.0.0.0 --port 8000
```

Place the application behind HTTPS/TLS and an appropriate reverse proxy. Do not
expose an HTTP listener directly to an untrusted network.

## Persistent storage

SQLite must be stored on persistent storage. Configure `DB_PATH` to an absolute
mounted path outside the ephemeral application filesystem.

`sensor_telemetry` and simulated `runway_data` use the same SQLite database file
but different tables. A deployed instance must not point `DB_PATH` at a
temporary/container overlay filesystem.

The optional CSV fallback can be stored separately using `CSV_PATH`. An empty or
missing source is handled according to database loading behavior; do not treat
missing source files as a running sensor.

## Secrets

Set the following securely:

- `JWT_SECRET`, at least 32 characters.
- `ADMIN_PASSWORD`
- `MAINTENANCE_PASSWORD`
- `VIEWER_PASSWORD`

Do not bake secrets into source control or images. Rotate secrets through the
secret platform and restart the application if signing credentials change.

## WebSockets and CORS

The deployed proxy must support WebSocket upgrades for `/ws/live`. The application
currently allows development CORS origins broadly, but same-origin deployment
avoids cross-origin configuration and keeps the frontend/WS host aligned.

If separate frontend hosting is required, restrict CORS origins intentionally and
configure reverse proxy routing before deployment. Such a change requires frontend
and security verification.

## Startup and shutdown

Startup initializes the serial listener and WebSocket broadcaster. Shutdown stops
both. A missing serial port is logged and is not fatal to backend startup.

Use process supervision or a platform service manager to restart after failure.
The application listens on port `8000` unless the process command or proxy is
changed.

## Health and smoke checks

```bash
curl -f http://127.0.0.1:8000/health
curl -I http://127.0.0.1:8000/
```

Open `/login`, authenticate, then verify `/api/status`, `/api/analytics/summary`,
and `/api/hardware/telemetry/status`. Exercise `/ws/live` with an authenticated
JWT through the browser or a WebSocket client.

## Backup and recovery

Stop or quiesce writes before copying the SQLite database. Prefer SQLite backup
API/tooling or a filesystem snapshot of the persistent volume. Backup configuration
secrets separately through the secret platform.

Test restoration into a temporary database path. A backup of only the application
filesystem will omit database volume data and will not preserve runtime-only state.

## Single-instance limitation

SQLite and the in-process WebSocket broadcaster assume a single application
instance. Horizontal scaling requires a separate database design and shared
WebSocket/session coordination. This repository does not provide those components.

## Container status

No Docker support is included because container deployment was not validated in
the available local environment. A containerized deployment may be appropriate,
but the Docker image, persistent volume, startup command, and WebSocket proxy
must be implemented and smoke-tested before this is declared container-ready.
