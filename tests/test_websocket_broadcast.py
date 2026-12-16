import asyncio
import importlib
import json
import sqlite3
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
import pytest


BACKEND_PATH = Path(__file__).resolve().parents[1] / "backend"
if str(BACKEND_PATH) not in sys.path:
    sys.path.insert(0, str(BACKEND_PATH))

database = importlib.import_module("database")
websocket_module = importlib.import_module("websocket")


@pytest.fixture
def runway_database(tmp_path, monkeypatch):
    database_path = tmp_path / "runway.sqlite3"
    database.initialize_database(database_path)
    with sqlite3.connect(database_path) as connection:
        connection.execute(
            """
            CREATE TABLE runway_data (
                id INTEGER PRIMARY KEY,
                timestamp TEXT NOT NULL,
                flight_id TEXT,
                aircraft TEXT,
                zone INTEGER,
                rubber_mm REAL,
                cracks_mm REAL,
                water_mm REAL,
                stress REAL,
                fod_weight_g REAL,
                temperature_C REAL,
                humidity_pct REAL,
                rain_mm REAL,
                anomaly INTEGER
            )
            """
        )

    monkeypatch.setattr(database, "DB_PATH", database_path)
    monkeypatch.setattr(database, "CSV_PATH", tmp_path / "missing.csv")
    monkeypatch.setattr(websocket_module, "load_data", database.load_data)
    return database_path


def insert_runway_row(
    database_path,
    *,
    zone=1,
    flight_id="FL0001",
    timestamp=None,
    stress=50.0,
    rubber_mm=2.0,
    cracks_mm=1.0,
    water_mm=0.0,
    fod_weight_g=0.0,
    temperature_C=25.0,
    humidity_pct=60.0,
    rain_mm=0.0,
    anomaly=0,
):
    timestamp = timestamp or datetime.now(timezone.utc).isoformat()
    with sqlite3.connect(database_path) as connection:
        connection.execute(
            """
            INSERT INTO runway_data (
                timestamp, flight_id, aircraft, zone, rubber_mm, cracks_mm,
                water_mm, stress, fod_weight_g, temperature_C, humidity_pct,
                rain_mm, anomaly
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                timestamp,
                flight_id,
                "A320",
                zone,
                rubber_mm,
                cracks_mm,
                water_mm,
                stress,
                fod_weight_g,
                temperature_C,
                humidity_pct,
                rain_mm,
                anomaly,
            ),
        )


def build_payload():
    return websocket_module.asyncio.run(
        websocket_module.manager._build_live_update()
    )


def test_builder_uses_sqlite_data_and_existing_alert_calculation(runway_database):
    insert_runway_row(runway_database, flight_id="FL0001", stress=90.0)
    insert_runway_row(
        runway_database,
        zone=2,
        flight_id="FL0002",
        stress=60.0,
        rubber_mm=6.0,
        anomaly=1,
    )

    row = database.execute_query(
        "SELECT zone FROM runway_data ORDER BY zone LIMIT 1",
        fetch_one=True,
        db_path=runway_database,
    )
    assert isinstance(row, sqlite3.Row)
    assert row["zone"] == 1

    with database.get_db_connection(runway_database) as connection:
        tables = {
            entry["name"]
            for entry in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
    assert "alerts" not in tables

    payload = build_payload()

    assert payload["type"] == "live_update"
    assert set(payload["zones"]) == {1, 2}
    assert payload["active_alerts"] == len(
        database.get_active_alerts(
            database.load_data(),
            importlib.import_module("routes.alerts").DEFAULT_THRESHOLDS,
        )
    )
    assert payload["active_alerts"] == 2
    assert payload["zones"][1]["status"] == "CRITICAL"
    assert payload["zones"][2]["status"] == "NORMAL"
    assert payload["zones"][1]["max_temp"] == 25.0
    assert payload["zones"][1]["max_humidity"] == 60.0
    assert payload["kpis"]["flights"] == 2
    json.dumps(payload, allow_nan=False)


def test_zone_status_uses_rest_summary_thresholds(runway_database):
    insert_runway_row(runway_database, zone=1, stress=86.0)
    insert_runway_row(runway_database, zone=2, stress=75.0)
    insert_runway_row(runway_database, zone=3, stress=70.0)

    payload = build_payload()

    assert payload["zones"][1]["status"] == "CRITICAL"
    assert payload["zones"][2]["status"] == "HIGH"
    assert payload["zones"][3]["status"] == "NORMAL"


def test_empty_dataset_has_explicit_no_data_values(runway_database):
    payload = build_payload()

    assert payload["zones"] == {}
    assert payload["active_alerts"] == 0
    assert payload["kpis"] == {
        "flights": 0,
        "anomalies": 0,
        "worst_zone": None,
        "avg_stress": None,
        "avg_rubber": None,
        "max_stress": None,
    }
    timestamp = datetime.fromisoformat(payload["timestamp"])
    assert timestamp.tzinfo is not None
    assert timestamp.utcoffset() == timedelta(0)
    json.dumps(payload, allow_nan=False)


def test_stale_readings_are_excluded_from_live_payload(runway_database, monkeypatch):
    insert_runway_row(
        runway_database,
        timestamp=(datetime.now(timezone.utc) - timedelta(hours=2)).isoformat(),
        stress=99.0,
        rubber_mm=15.0,
        anomaly=1,
    )

    load_calls = []
    original_load_data = database.load_data

    def tracked_load_data(*, strict=False):
        load_calls.append(strict)
        return original_load_data(strict=strict)

    monkeypatch.setattr(websocket_module, "load_data", tracked_load_data)
    payload = build_payload()

    full_dataset = database.load_data()
    assert payload["zones"] == {}
    assert payload["active_alerts"] == len(
        database.get_active_alerts(
            full_dataset,
            importlib.import_module("routes.alerts").DEFAULT_THRESHOLDS,
        )
    )
    assert payload["active_alerts"] == 0
    assert payload["kpis"]["flights"] == 0
    assert payload["kpis"]["anomalies"] == 0
    assert payload["kpis"]["avg_stress"] is None
    assert payload["kpis"]["worst_zone"] is None
    assert load_calls == [True]


def test_null_measurements_remain_unavailable(runway_database):
    insert_runway_row(
        runway_database,
        stress=None,
        rubber_mm=4.0,
        temperature_C=None,
        humidity_pct=None,
        anomaly=None,
    )

    payload = build_payload()
    zone = payload["zones"][1]

    assert zone["status"] == "NO_DATA"
    assert zone["avg_stress"] is None
    assert zone["avg_rubber"] == 4.0
    assert zone["max_temp"] is None
    assert zone["max_humidity"] is None
    assert zone["anomalies"] == 0
    assert payload["kpis"]["avg_stress"] is None
    json.dumps(payload, allow_nan=False)


def test_all_unavailable_measurements_preserve_eligible_websocket_record(runway_database):
    insert_runway_row(
        runway_database,
        stress=None,
        rubber_mm=None,
        cracks_mm=None,
        water_mm=None,
        fod_weight_g=None,
        temperature_C=None,
        humidity_pct=None,
        anomaly=None,
    )

    payload = build_payload()

    assert payload["kpis"]["flights"] == 1
    assert payload["kpis"]["anomalies"] == 0
    assert payload["zones"][1]["status"] == "NO_DATA"
    assert payload["zones"][1]["avg_stress"] is None
    assert payload["zones"][1]["avg_rubber"] is None
    assert payload["zones"][1]["max_temp"] is None
    assert payload["zones"][1]["max_humidity"] is None
    json.dumps(payload, allow_nan=False)


def test_websocket_temperature_and_humidity_use_shared_validation(runway_database):
    insert_runway_row(
        runway_database,
        humidity_pct=60.0,
        temperature_C=25.0,
    )
    insert_runway_row(
        runway_database,
        flight_id="FL0002",
        humidity_pct=150.0,
        temperature_C=-40.0,
    )
    insert_runway_row(
        runway_database,
        flight_id="FL0003",
        humidity_pct=-1.0,
        temperature_C=float("inf"),
    )
    insert_runway_row(
        runway_database,
        flight_id="FL0004",
        humidity_pct=float("inf"),
        temperature_C=float("nan"),
    )

    payload = build_payload()

    assert payload["zones"][1]["max_humidity"] == 60.0
    assert payload["zones"][1]["max_temp"] == 25.0
    json.dumps(payload, allow_nan=False)


def test_websocket_entirely_invalid_temperature_and_humidity_return_null(
    runway_database,
):
    insert_runway_row(
        runway_database,
        humidity_pct=150.0,
        temperature_C=float("inf"),
    )
    insert_runway_row(
        runway_database,
        flight_id="FL0002",
        humidity_pct=-1.0,
        temperature_C=float("nan"),
    )

    payload = build_payload()

    assert payload["zones"][1]["max_humidity"] is None
    assert payload["zones"][1]["max_temp"] is None
    json.dumps(payload, allow_nan=False)


def test_missing_measurement_columns_are_not_fabricated(tmp_path, monkeypatch):
    database_path = tmp_path / "partial.sqlite3"
    with sqlite3.connect(database_path) as connection:
        connection.execute(
            """
            CREATE TABLE runway_data (
                timestamp TEXT NOT NULL,
                flight_id TEXT,
                aircraft TEXT,
                zone INTEGER,
                stress REAL,
                rubber_mm REAL
            )
            """
        )
        connection.execute(
            "INSERT INTO runway_data VALUES (?, ?, ?, ?, ?, ?)",
            (
                datetime.now(timezone.utc).isoformat(),
                "FL0001",
                "A320",
                1,
                None,
                4.0,
            ),
        )

    monkeypatch.setattr(database, "DB_PATH", database_path)
    monkeypatch.setattr(database, "CSV_PATH", tmp_path / "missing.csv")
    monkeypatch.setattr(websocket_module, "load_data", database.load_data)

    payload = build_payload()

    assert payload["zones"][1]["status"] == "NO_DATA"
    assert payload["zones"][1]["avg_stress"] is None
    assert payload["zones"][1]["avg_rubber"] == 4.0
    assert payload["zones"][1]["max_temp"] is None
    assert payload["zones"][1]["max_humidity"] is None
    assert payload["active_alerts"] == 0
    json.dumps(payload, allow_nan=False)


def test_data_loading_failure_does_not_return_a_payload(monkeypatch):
    def fail_to_load(*, strict=False):
        assert strict is True
        raise database.DataSourceUnavailableError("database unavailable")

    monkeypatch.setattr(websocket_module, "load_data", fail_to_load)

    assert build_payload() is None


def test_recent_aware_utc_timestamp_is_retained():
    now = datetime(2026, 1, 1, 12, tzinfo=timezone.utc)
    data = pd.DataFrame({"timestamp": [now - timedelta(minutes=30)]})

    recent = websocket_module.manager._get_recent_data(data, now=now)

    assert len(recent) == 1
    assert recent.iloc[0]["timestamp"].utcoffset() == timedelta(0)


def test_recent_naive_timestamp_is_localized_before_filtering():
    now = datetime(2026, 1, 1, 12, tzinfo=timezone.utc)
    local_timezone = timezone(timedelta(hours=5, minutes=30))
    local_recent = (
        (now - timedelta(minutes=30)).astimezone(local_timezone).replace(tzinfo=None)
    )
    data = pd.DataFrame({"timestamp": [local_recent]})

    recent = websocket_module.manager._get_recent_data(
        data,
        now=now,
        local_timezone=local_timezone,
    )

    assert len(recent) == 1
    assert recent.iloc[0]["timestamp"] == pd.Timestamp(
        now - timedelta(minutes=30)
    )


def test_recent_explicit_offset_timestamp_is_converted_to_utc():
    now = datetime(2026, 1, 1, 12, tzinfo=timezone.utc)
    offset_timezone = timezone(timedelta(hours=5, minutes=30))
    timestamp = (now - timedelta(minutes=30)).astimezone(offset_timezone)
    data = pd.DataFrame({"timestamp": [timestamp.isoformat()]})

    recent = websocket_module.manager._get_recent_data(data, now=now)

    assert len(recent) == 1
    assert recent.iloc[0]["timestamp"] == pd.Timestamp(
        now - timedelta(minutes=30)
    )


def test_stale_naive_local_timestamp_is_excluded():
    now = datetime(2026, 1, 1, 12, tzinfo=timezone.utc)
    local_timezone = timezone(timedelta(hours=5, minutes=30))
    local_stale = (
        (now - timedelta(hours=2)).astimezone(local_timezone).replace(tzinfo=None)
    )
    data = pd.DataFrame({"timestamp": [local_stale]})

    recent = websocket_module.manager._get_recent_data(
        data,
        now=now,
        local_timezone=local_timezone,
    )

    assert recent.empty


def test_invalid_and_missing_timestamps_are_excluded():
    now = datetime(2026, 1, 1, 12, tzinfo=timezone.utc)
    data = pd.DataFrame(
        {"timestamp": ["not-a-timestamp", None, now - timedelta(minutes=30)]}
    )

    recent = websocket_module.manager._get_recent_data(data, now=now)

    assert len(recent) == 1
    assert recent.iloc[0]["timestamp"] == pd.Timestamp(
        now - timedelta(minutes=30)
    )


def configure_sources(monkeypatch, database_path, csv_path):
    monkeypatch.setattr(database, "DB_PATH", database_path)
    monkeypatch.setattr(database, "CSV_PATH", csv_path)


def test_strict_loader_accepts_empty_sqlite_table(runway_database):
    data = database.load_data(strict=True)

    assert isinstance(data, pd.DataFrame)
    assert data.empty


def test_strict_loader_reads_populated_sqlite_table(runway_database):
    insert_runway_row(runway_database, flight_id="STRICT-001")

    data = database.load_data(strict=True)

    assert len(data) == 1
    assert data.iloc[0]["flight_id"] == "STRICT-001"


def test_strict_loader_falls_back_to_valid_csv_after_sqlite_failure(
    tmp_path, monkeypatch
):
    database_path = tmp_path / "unreadable.sqlite3"
    database_path.write_text("not a sqlite database")
    csv_path = tmp_path / "runway.csv"
    pd.DataFrame(
        [{"timestamp": "2026-01-01T12:00:00", "flight_id": "CSV-001"}]
    ).to_csv(csv_path, index=False)
    configure_sources(monkeypatch, database_path, csv_path)

    data = database.load_data(strict=True)

    assert len(data) == 1
    assert data.iloc[0]["flight_id"] == "CSV-001"
    assert database.load_data().iloc[0]["flight_id"] == "CSV-001"


def test_strict_loader_raises_when_all_existing_sources_fail(
    tmp_path, monkeypatch
):
    database_path = tmp_path / "unreadable.sqlite3"
    database_path.write_text("not a sqlite database")
    csv_path = tmp_path / "unreadable.csv"
    csv_path.write_text("not,csv\n")
    configure_sources(monkeypatch, database_path, csv_path)

    with pytest.raises(database.DataSourceUnavailableError):
        database.load_data(strict=True)


def test_strict_loader_raises_when_both_sources_are_missing(
    tmp_path, monkeypatch
):
    configure_sources(
        monkeypatch,
        tmp_path / "missing.sqlite3",
        tmp_path / "missing.csv",
    )

    with pytest.raises(database.DataSourceUnavailableError, match="No readable"):
        database.load_data(strict=True)


def test_default_loader_keeps_empty_fallback_behaviour(tmp_path, monkeypatch):
    database_path = tmp_path / "unreadable.sqlite3"
    database_path.write_text("not a sqlite database")
    configure_sources(
        monkeypatch,
        database_path,
        tmp_path / "missing.csv",
    )

    assert database.load_data().empty

    configure_sources(
        monkeypatch,
        tmp_path / "missing.sqlite3",
        tmp_path / "missing.csv",
    )
    assert database.load_data().empty


def test_sqlite_connection_closes_after_failed_read(tmp_path, monkeypatch):
    database_path = tmp_path / "missing-table.sqlite3"
    with sqlite3.connect(database_path) as connection:
        connection.execute("CREATE TABLE unrelated (value INTEGER)")
    configure_sources(monkeypatch, database_path, tmp_path / "missing.csv")

    real_connect = sqlite3.connect
    opened_connections = []

    def tracked_connect(*args, **kwargs):
        connection = real_connect(*args, **kwargs)
        opened_connections.append(connection)
        return connection

    monkeypatch.setattr(database.sqlite3, "connect", tracked_connect)
    with pytest.raises(database.DataSourceUnavailableError):
        database.load_data(strict=True)

    assert len(opened_connections) == 1
    with pytest.raises(sqlite3.ProgrammingError, match="closed"):
        opened_connections[0].execute("SELECT 1")


class FakeWebSocket:
    def __init__(self, *, accept_gate=None, send=None):
        self.accept_gate = accept_gate
        self.send = send
        self.messages = []
        self.closed = False

    async def accept(self):
        if self.accept_gate is not None:
            await self.accept_gate.wait()

    async def send_json(self, message):
        if self.send is not None:
            await self.send(message)
        self.messages.append(message)

    async def close(self, code=None):
        self.closed = True


def test_connection_acceptance_succeeds_and_releases_reservation():
    manager = websocket_module.ConnectionManager()
    client = FakeWebSocket()

    async def exercise():
        assert await manager.connect(client)
        assert client in manager.active_connections
        assert manager._pending_connections == 0

    asyncio.run(exercise())


def test_accept_timeout_releases_capacity_and_closes_partial_connection(monkeypatch):
    monkeypatch.setattr(websocket_module, "MAX_CONNECTIONS", 1)
    monkeypatch.setattr(websocket_module, "ACCEPT_TIMEOUT_SECONDS", 0.01)
    monkeypatch.setattr(websocket_module, "SEND_TIMEOUT_SECONDS", 0.01)
    manager = websocket_module.ConnectionManager()

    async def exercise():
        accept_started = asyncio.Event()
        never_accept = asyncio.Event()

        class StalledWebSocket(FakeWebSocket):
            async def accept(self):
                accept_started.set()
                await never_accept.wait()

        stalled = StalledWebSocket()
        with pytest.raises(asyncio.TimeoutError):
            await manager.connect(stalled)

        assert accept_started.is_set()
        assert manager._pending_connections == 0
        assert stalled not in manager.active_connections
        assert stalled.closed

        subsequent = FakeWebSocket()
        assert await manager.connect(subsequent)
        assert subsequent in manager.active_connections
        assert manager._pending_connections == 0

    asyncio.run(exercise())


def test_accept_exception_releases_reservation_and_closes_socket():
    manager = websocket_module.ConnectionManager()
    failed = FakeWebSocket()

    async def fail_accept():
        raise RuntimeError("handshake failed")

    failed.accept = fail_accept

    async def exercise():
        with pytest.raises(RuntimeError, match="handshake failed"):
            await manager.connect(failed)

        assert manager._pending_connections == 0
        assert failed not in manager.active_connections
        assert failed.closed

        subsequent = FakeWebSocket()
        assert await manager.connect(subsequent)
        assert manager._pending_connections == 0

    asyncio.run(exercise())


def test_cancellation_during_accept_releases_capacity_and_closes_socket(monkeypatch):
    monkeypatch.setattr(websocket_module, "MAX_CONNECTIONS", 1)
    monkeypatch.setattr(websocket_module, "SEND_TIMEOUT_SECONDS", 0.01)
    manager = websocket_module.ConnectionManager()

    async def exercise():
        accept_started = asyncio.Event()
        never_accept = asyncio.Event()

        class StalledWebSocket(FakeWebSocket):
            async def accept(self):
                accept_started.set()
                await never_accept.wait()

        stalled = StalledWebSocket()
        connect_task = asyncio.create_task(manager.connect(stalled))
        await asyncio.wait_for(accept_started.wait(), timeout=0.1)
        connect_task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await connect_task

        assert manager._pending_connections == 0
        assert stalled not in manager.active_connections
        assert stalled.closed

        subsequent = FakeWebSocket()
        assert await manager.connect(subsequent)
        assert subsequent in manager.active_connections
        assert manager._pending_connections == 0

    asyncio.run(exercise())


def test_broadcaster_start_is_idempotent_and_shutdown_is_restartable(monkeypatch):
    monkeypatch.setattr(websocket_module, "PUSH_INTERVAL_SECONDS", 60)
    manager = websocket_module.ConnectionManager()

    async def exercise_lifecycle():
        first_task = manager.start_broadcast_task()
        assert manager.start_broadcast_task() is first_task

        await manager.stop_broadcast()
        assert first_task.done()
        assert first_task.cancelled()
        assert manager.broadcast_task is None

        await manager.stop_broadcast()
        assert manager.broadcast_task is None

        restarted_task = manager.start_broadcast_task()
        assert restarted_task is not first_task
        await manager.stop_broadcast()
        assert restarted_task.done()
        assert restarted_task.cancelled()
        assert manager.broadcast_task is None

    asyncio.run(exercise_lifecycle())


def test_no_clients_skips_payload_and_later_connection_receives_updates(monkeypatch):
    monkeypatch.setattr(websocket_module, "PUSH_INTERVAL_SECONDS", 0.005)
    manager = websocket_module.ConnectionManager()
    build_calls = 0

    async def build_payload():
        nonlocal build_calls
        build_calls += 1
        return {"type": "live_update"}

    monkeypatch.setattr(manager, "_build_live_update", build_payload)
    client = FakeWebSocket()

    async def exercise():
        manager.start_broadcast_task()
        await asyncio.sleep(0.03)
        assert build_calls == 0

        assert await manager.connect(client)
        for _ in range(50):
            if client.messages:
                break
            await asyncio.sleep(0.005)
        assert client.messages == [{"type": "live_update"}]
        assert build_calls >= 1
        await manager.stop_broadcast()

    asyncio.run(exercise())


def test_broadcaster_recovers_after_payload_failure(monkeypatch, caplog):
    monkeypatch.setattr(websocket_module, "PUSH_INTERVAL_SECONDS", 0.005)
    manager = websocket_module.ConnectionManager()
    client = FakeWebSocket()
    calls = 0

    async def build_payload():
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("temporary payload failure")
        return {"cycle": calls}

    monkeypatch.setattr(manager, "_build_live_update", build_payload)

    async def exercise():
        await manager.connect(client)
        manager.start_broadcast_task()
        for _ in range(100):
            if client.messages:
                break
            await asyncio.sleep(0.005)
        assert client.messages == [{"cycle": 2}]
        assert calls == 2
        await manager.stop_broadcast()

    asyncio.run(exercise())
    assert caplog.text.count("Broadcast cycle failed") == 1


def test_broadcaster_recovers_after_database_read_failure(runway_database, monkeypatch):
    monkeypatch.setattr(websocket_module, "PUSH_INTERVAL_SECONDS", 0.005)
    manager = websocket_module.ConnectionManager()
    client = FakeWebSocket()
    original_load_data = database.load_data
    load_calls = 0

    def fail_once_then_load(*, strict=False):
        nonlocal load_calls
        load_calls += 1
        if load_calls == 1:
            raise database.DataSourceUnavailableError("temporary database failure")
        return original_load_data(strict=strict)

    monkeypatch.setattr(websocket_module, "load_data", fail_once_then_load)

    async def exercise():
        await manager.connect(client)
        manager.start_broadcast_task()
        for _ in range(100):
            if client.messages:
                break
            await asyncio.sleep(0.005)
        assert load_calls >= 2
        assert client.messages[0]["type"] == "live_update"
        await manager.stop_broadcast()

    asyncio.run(exercise())


def test_synchronous_payload_build_does_not_block_event_loop(monkeypatch):
    manager = websocket_module.ConnectionManager()

    def slow_payload_build():
        time.sleep(0.08)
        return {"type": "live_update"}

    monkeypatch.setattr(manager, "_build_live_update_sync", slow_payload_build)

    async def exercise():
        loop_responsive = asyncio.Event()

        async def mark_loop_responsive():
            await asyncio.sleep(0.01)
            loop_responsive.set()

        payload, _ = await asyncio.gather(
            manager._build_live_update(),
            mark_loop_responsive(),
        )
        assert payload == {"type": "live_update"}
        assert loop_responsive.is_set()

    asyncio.run(exercise())


def test_failed_client_is_removed_without_blocking_healthy_delivery():
    manager = websocket_module.ConnectionManager()
    failed_client = FakeWebSocket()
    healthy_client = FakeWebSocket()

    async def fail_send(_message):
        raise RuntimeError("client send failed")

    failed_client.send = fail_send

    async def exercise():
        await manager.connect(failed_client)
        await manager.connect(healthy_client)
        await manager.broadcast({"type": "live_update"})

        assert failed_client not in manager.active_connections
        assert failed_client.closed
        assert healthy_client.messages == [{"type": "live_update"}]

    asyncio.run(exercise())


def test_slow_client_times_out_without_delaying_healthy_client(monkeypatch):
    monkeypatch.setattr(websocket_module, "SEND_TIMEOUT_SECONDS", 0.02)
    manager = websocket_module.ConnectionManager()

    async def exercise():
        never_send = asyncio.Event()

        async def slow_send(_message):
            await never_send.wait()

        slow_client = FakeWebSocket(send=slow_send)
        healthy_client = FakeWebSocket()
        await manager.connect(slow_client)
        await manager.connect(healthy_client)
        await asyncio.wait_for(
            manager.broadcast({"type": "live_update"}),
            timeout=0.1,
        )

        assert healthy_client.messages == [{"type": "live_update"}]
        assert slow_client not in manager.active_connections
        assert slow_client.closed

    asyncio.run(exercise())


def test_concurrent_connections_respect_capacity_limit(monkeypatch):
    monkeypatch.setattr(websocket_module, "MAX_CONNECTIONS", 3)
    manager = websocket_module.ConnectionManager()

    async def exercise():
        accept_gate = asyncio.Event()
        capacity_reserved = asyncio.Event()
        accepted_count = 0

        class GatedWebSocket(FakeWebSocket):
            async def accept(self):
                nonlocal accepted_count
                accepted_count += 1
                if accepted_count == 3:
                    capacity_reserved.set()
                await accept_gate.wait()

        clients = [GatedWebSocket(accept_gate=accept_gate) for _ in range(10)]
        attempts = [
            asyncio.create_task(manager.connect(client))
            for client in clients
        ]
        await asyncio.wait_for(capacity_reserved.wait(), timeout=0.1)
        accept_gate.set()
        results = await asyncio.gather(*attempts)

        assert sum(results) == 3
        assert accepted_count == 3
        assert len(manager.active_connections) == 3

    asyncio.run(exercise())
