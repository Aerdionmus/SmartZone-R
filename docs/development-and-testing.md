# Development and Testing

## Environment setup

Use Python 3.12:

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m pip install -r requirements-dev.txt
cp .env.example .env
```

Set JWT and role password variables before starting the application. The
development environment does not need a real serial device; the serial listener
reports an unavailable device without stopping the backend.

## Local startup

From the repository root:

```bash
python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

Open `http://127.0.0.1:8000`. The application serves static frontend files and
API/WebSocket routes through the same process.

## Test organization

`tests/test_*.py` is the pytest suite. It includes:

- Analytics and alert calculations.
- Anomaly boundaries and time windows.
- RBAC and authentication.
- WebSocket payload and connection behavior.
- Physical telemetry parsing and ingestion.
- Wokwi telemetry isolation.
- Legacy generator behavior.
- Security hardening.

`tests/*.mjs` is the Node.js native test suite. It includes frontend API,
Chart.js, realtime, permissions, physical telemetry, and integration behavior.

Tests use temporary paths or mocks where applicable. Wokwi and physical telemetry
tests must not write to the configured production database.

### Wokwi fixture validation

`tests/fixtures/wokwi/captured_packets.jsonl` contains captured Wokwi packet
output. `tests/test_wokwi_telemetry.py` reads those packets through
`tests/wokwi_telemetry_harness.py`.

The harness is separate from `backend/serial_listener.py`: it calls
`parse_simulation_telemetry()` rather than the production
`parse_telemetry()`, and it requires `source="simulation"`. It creates only an
isolated temporary `simulation_telemetry` table. It rejects the production
database path and is not a connection between Wokwi and the running backend.

## Test execution

```bash
PYTHONPATH=. python -m pytest tests/ -q
node --test tests/*.mjs
```

Syntax checks:

```bash
python -m compileall -q backend tests
find frontend -name '*.js' -print0 | xargs -0 -n1 node --check
find tests -name '*.mjs' -print0 | xargs -0 -n1 node --check
python -m pip check
git diff --check
```

## CI

GitHub Actions uses Python 3.12 and Node.js 24. The workflow installs production
and development requirements separately, runs complete Python and JavaScript suites,
and runs Python and JavaScript syntax checks. It does not suppress failed tests.
