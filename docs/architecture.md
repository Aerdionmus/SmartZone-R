# Architecture

## Component responsibilities

`backend/main.py` creates the FastAPI application, serves the vanilla frontend,
starts and stops the serial listener and WebSocket broadcaster, and owns authentication
and route registration.

`backend/database.py` is the shared data and analytics layer. It loads simulated
runway records from SQLite or a CSV fallback, normalizes timestamps and values,
calculates populations and summaries, and persists physical sensor telemetry.

`backend/routes/` exposes status, flight, analytics, alert, and physical telemetry
routes. `backend/auth.py` validates JWTs and permissions. `backend/websocket.py`
broadcasts simulated operational updates.

The frontend is served by FastAPI. It uses same-origin `/api/*` requests and a
same-origin WebSocket URL. Chart.js provides visualization.

## Data flow

```mermaid
flowchart TD
    Browser[Authenticated browser] -->|Login and REST| FastAPI
    Browser -->|/ws/live?token=...| FastAPI
    FastAPI[FastAPI application] --> Auth[JWT and RBAC]
    FastAPI --> Analytics[Analytics and alert processing]
    FastAPI --> PhysicalAPI[Physical telemetry queries]

    subgraph PathA[Path A - simulated runway analytics runtime]
    Generator[Simulated data generator] --> RunwayDB[(runway_data)]
    RunwayCSV[Optional runway CSV] --> Analytics
    RunwayDB --> Analytics
    Analytics --> REST[REST dashboard contracts]
    Analytics --> WS[Simulated live payload]
    REST --> Browser
    WS --> Browser
    end

    subgraph PathB[Path B - physical ESP32 telemetry runtime]
    ESP32[Physical ESP32 and sensors] -->|USB serial JSON lines| Listener
    Listener[Serial listener] --> SensorDB[(sensor_telemetry)]
    SensorDB --> PhysicalAPI
    PhysicalAPI --> Browser
    end

    subgraph PathC[Path C - Wokwi validation test infrastructure]
    WokwiW[Wokwi ESP32 firmware] -->|Captured JSON serial output| JSONL[Captured JSONL fixtures]
    JSONL --> Harness[Wokwi telemetry harness]
    Harness -->|parse_simulation_telemetry| SimDB[(Temporary simulation_telemetry database)]
    SimDB --> Pytest[pytest validation]
    end
```

Path C is test-only. `tests/wokwi_telemetry_harness.py` creates
`simulation_telemetry` only in an isolated temporary SQLite database and rejects
the production database path. It does not write to `runway_data` or
`sensor_telemetry`, and it does not connect Wokwi output to the running FastAPI
application.

## Data ownership

The simulated analytics path owns `runway_data` and the optional CSV fallback.
The physical ingestion path owns `sensor_telemetry`. The Wokwi validation path
owns only temporary `simulation_telemetry` test databases.

No physical telemetry value is inserted into `runway_data`, and no physical reading
is used to calculate simulated stress, rubber thickness, cracks, FOD, analytics,
alerts, or `/ws/live` payloads.

## Database behavior

SQLite is the first data source. `load_data()` falls back to CSV only when SQLite
cannot be read. A successfully read empty SQLite or CSV source is a valid empty
dataset, not missing data.

The serial listener initializes and inserts only `sensor_telemetry`. The database
uses a `(device_id, boot_id, sequence)` identity to ignore exact duplicates and
reject conflicting reuse.

## Time semantics

- Operational and alert windows use `[as_of - 1 hour, as_of)`.
- Time-series windows use `[as_of - 24 hours, as_of)`.
- Lifetime analytics include valid timestamped, zoned records strictly before `as_of`.
- Backend timestamps are normalized to UTC.

## Architecture decisions

FastAPI serves the frontend and backend from one process, making same-origin
deployment the simplest supported layout. Keeping WebSockets, static files, and
REST in separate providers would require proxy and CORS configuration not present
by default.
