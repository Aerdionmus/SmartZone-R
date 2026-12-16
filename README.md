# SmartZone-R

SmartZone-R is an IoT-based runway monitoring prototype for a FastAPI backend,
an SQLite-backed simulated runway dataset, ESP32 physical telemetry ingestion,
and a vanilla HTML/JavaScript dashboard. It addresses the need to view runway
analytics, anomaly and alert state, and physical sensor status through one local
or hosted application.

The implemented system is designed for prototype and engineering use in an airport
operations laboratory or controlled test environment. It does not establish
physical runway qualification, regulatory compliance, sensor calibration, or
hardware safety certification.

## Key capabilities

- Dashboard for simulated runway status, zones, flight records, alerts, and trends.
- Simulated runway analytics for stress, rubber, cracks, water, FOD, weather, and anomalies.
- Fixed-rule anomaly classification and threshold-based alert generation.
- JWT authentication and role-based access control for dashboard and API operations.
- Real-time simulated operational updates through `/ws/live`.
- ESP32 serial ingestion and persisted physical sensor readings.
- Physical telemetry freshness and validity reporting.
- Wokwi/PlatformIO test infrastructure for captured `source="simulation"` telemetry.
- FastAPI generated OpenAPI documentation.

The FOD metric is simulated. The ESP32 stress input is raw ADC data unless explicitly
enabled and physically calibrated. Ultrasonic distance is not treated as runway rubber
thickness. A device-reported zone ID is not treated as a verified airport-zone mapping.

## Architecture

```mermaid
flowchart LR
    User[User browser] -->|HTTP and login| Frontend[Vanilla HTML/CSS/JS dashboard]
    User -->|REST| API[FastAPI application]
    Frontend -->|REST /api/*| API
    Frontend -->|WebSocket /ws/live| API

    subgraph SimulatedPath[Simulated runway path]
        Generator[Data generator] --> RunwayDB[(runway_data in SQLite)]
        RunwayCSV[Optional CSV fallback] --> Analytics
        RunwayDB --> Analytics[Analytics and alert processing]
    end

    subgraph PhysicalPath[Physical ESP32 telemetry runtime]
        ESP32[ESP32 and sensors] -->|Serial JSON| Listener[Serial listener]
        Listener --> PhysicalDB[(sensor_telemetry in SQLite)]
    end

    subgraph WokwiPath[Wokwi simulation test infrastructure]
        Wokwi[Wokwi ESP32 firmware] -->|Captured JSONL fixtures| Harness[Wokwi test harness]
        Harness -->|parse_simulation_telemetry| SimDB[(Temporary simulation_telemetry)]
        SimDB --> Pytest[pytest validation]
    end

    API --> Analytics
    API --> PhysicalDB
    Analytics -->|Simulated live and alert updates| User
    PhysicalDB -->|Physical latest/history/status| User
```

The `/ws/live` channel carries simulated runway analytics and operational updates.
It does not expose `sensor_telemetry`. Physical telemetry is available through
authenticated hardware API endpoints.

## Technology stack

| Layer | Technology | Responsibility |
|---|---|---|
| Backend | Python 3.12, FastAPI, Uvicorn | API, authentication, WebSockets, static frontend serving |
| Persistence | SQLite, optional CSV fallback | Simulated runway data and physical telemetry |
| Analytics | pandas, NumPy | Population windows, summaries, time series, anomaly and alert calculations |
| Frontend | HTML, CSS, vanilla JavaScript | Dashboard pages and API consumers |
| Visualization | Chart.js | Dashboard charts and heatmap display |
| Hardware | ESP32 Arduino C++, PlatformIO | Sensor acquisition and JSON serial output |
| Simulation | Wokwi | Test-only captured firmware/sensor simulation |
| Testing | pytest, Node.js native test runner | Backend, frontend integration, and lifecycle tests |
| CI | GitHub Actions | Python 3.12 and Node.js 24 validation |

## Repository structure

```text
backend/
  main.py                 FastAPI application, frontend serving, startup/shutdown
  auth.py                 JWT authentication and RBAC
  config.py               Environment-derived paths and hardware settings
  database.py             SQLite/CSV loading, analytics, alerts, telemetry storage
  websocket.py            Simulated runway WebSocket broadcaster
  routes/                 Status, flights, analytics, alerts, physical telemetry routes
  generate_data.py        Simulated runway data generator
frontend/
  *.html                  Dashboard, login, runway, analytics, and alert pages
  js/                     API, chart, WebSocket, utility, and telemetry modules
hardware/
  esp32/                  Arduino firmware and PlatformIO configuration
  wokwi/                  Wokwi diagram and firmware reference
  README.md               Physical wiring cautions
software/data/            Runtime SQLite/CSV location
tests/                    pytest and Node.js test suites
docs/                     Technical handover documentation
.github/workflows/ci.yml  Continuous integration
requirements.txt          Production/runtime dependencies
requirements-dev.txt      pytest and HTTP test dependencies
.env.example              Supported configuration template
```

## Prerequisites

### Required

- Python 3.12
- pip and Python virtual environments
- Git
- Node.js 24 for the JavaScript test suite

### Optional

- PlatformIO or Arduino tooling for firmware builds
- Wokwi for captured firmware/sensor simulation test fixtures
- An ESP32, DHT22, HC-SR04, SSD1306, and serial connection for physical acquisition

Do not assume the optional hardware tools are available or that the simulated
Wokwi run is a physical hardware validation.

## Installation and local setup

From the repository root:

```bash
python3.12 -m venv .venv
source .venv/bin/activate

python -m pip install -r requirements.txt
python -m pip install -r requirements-dev.txt
cp .env.example .env
```

Set all authentication values and secrets in `.env`. Generate a signing secret of
at least 32 characters locally, for example:

```bash
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

Optionally initialize simulated runway data:

```bash
PYTHONPATH=. python -m backend.generate_data
```

The data file is excluded from Git and may be recreated or replaced through
configuration.

## Running locally

Start the combined FastAPI and frontend server from the repository root:

```bash
python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

Open `http://127.0.0.1:8000/login` and sign in with the role credentials configured
in `.env`. The frontend uses same-origin `/api/*` and `/ws/live` URLs, so no frontend
build or separate static-server configuration is required for this setup.

The serial listener starts with the application but tolerates an unavailable serial
device. Backend startup requires valid JWT and role password configuration.

## Configuration

| Variable | Purpose | Required | Default |
|---|---|---:|---|
| `JWT_SECRET` | HS256 JWT signing secret; at least 32 characters | Yes | None |
| `ADMIN_PASSWORD` | Password for username `admin` | Yes | None |
| `MAINTENANCE_PASSWORD` | Password for username `maintenance` | Yes | None |
| `VIEWER_PASSWORD` | Password for username `viewer` | Yes | None |
| `SERIAL_PORT` | ESP32 serial device | No | `/dev/ttyUSB0` |
| `SERIAL_BAUDRATE` | Serial baud rate | No | `115200` |
| `PHYSICAL_TELEMETRY_STALE_SECONDS` | Physical freshness threshold | No | `30` |
| `DB_PATH` | Simulated SQLite and physical telemetry database path | No | `software/data/smartzone_r.db` |
| `CSV_PATH` | Optional fallback CSV path | No | `software/data/runway_data.csv` |
| `AIRPORT_CODE` | Displayed airport code | No | `MAA` |

Keep secrets in a deployment secret store or protected `.env`. Do not commit `.env`.
Relative `DB_PATH` and `CSV_PATH` values resolve from the project root.

## Running tests

```bash
PYTHONPATH=. python -m pytest tests/ -q
node --test tests/*.mjs
```

The pytest suite covers analytics, alerts, RBAC, authentication, WebSockets,
telemetry ingestion, Wokwi telemetry, legacy generator behavior, and security
hardening. The Node suite covers frontend contracts and integration behavior.

CI runs the complete Python and JavaScript suites, plus Python and JavaScript
syntax checks, on Python 3.12 and Node.js 24.

## API and real-time communication

FastAPI exposes generated OpenAPI documentation at `/docs` and ReDoc at `/redoc`.
JWT authentication is required for all dashboard data routes and physical
telemetry routes.

| Route group | Responsibility |
|---|---|
| `/api/auth/*` | Login, refresh, and current-user information |
| `/api/status` | Runway/system status and counts |
| `/api/flights*` | Recent flight records |
| `/api/analytics/*` | Lifetime summary, zones, time series, and heatmap |
| `/api/alerts*` | Active alerts and severity summaries |
| `/api/hardware/telemetry/*` | Physical latest, history, and freshness status |
| `/api/hardware/status` | Listener status |
| `/ws/live?token=<JWT>` | Authenticated simulated runway operational updates |

The WebSocket delivers a `live_update` payload containing timestamp, zone summaries,
active-alert count, and KPI fields. It requires a valid JWT query parameter and
accepts all viewer, maintenance, and admin users. REST remains available for
recovery and periodic refresh.

## Security and access control

| Permission | Viewer | Maintenance | Admin |
|---|---:|---:|---:|
| `read` | Yes | Yes | Yes |
| `download` | No | Yes | Yes |
| `hardware_read` | No | Yes | Yes |
| `write` | No | No | Yes |
| `configure` | No | No | Yes |

Passwords are read from environment variables and a successful login returns an
HS256 JWT. Tokens expire after eight hours and refresh is only offered within the
one-hour refresh window. The implementation is a prototype security model, not a
security certification.

## Limitations and project status

- Simulated runway analytics are not physically validated runway measurements.
- Physical telemetry contains raw ADC and ultrasonic values, not calibrated stress or rubber thickness.
- ESP32 uptime is device uptime, not wall-clock time.
- Device-reported zone IDs are not verified airport-zone mappings.
- SQLite is best suited to a single application instance; multiple horizontal instances require a different persistence design.
- The repository includes no remote deployment target or deployment credentials.
- Docker tooling was not present in the final local environment, so no container smoke test is claimed.

Further detail is in [docs/](docs/README.md).

## Project status

- SZR-001 through SZR-005: implemented frontend, backend analytics, alerts,
  telemetry, authentication, WebSocket, and test foundations.
- SZR-006: legacy test collection and CI reproducibility maintained.
- SZR-007: repository documentation and deployment-readiness procedures consolidated.

Physical hardware validation and remote deployment remain explicitly unperformed.
