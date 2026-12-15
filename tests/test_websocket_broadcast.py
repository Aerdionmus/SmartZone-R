import importlib
import json
import sqlite3
import sys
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
    assert payload["active_alerts"] == 1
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
