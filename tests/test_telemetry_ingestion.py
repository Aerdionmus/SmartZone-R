import json
import sqlite3
import threading
from unittest.mock import patch

import pytest
import serial

from backend import generate_data
from backend.config import CSV_PATH, DB_PATH, PROJECT_ROOT, resolve_project_path
from backend.database import (
    TelemetryIdentityConflictError,
    get_latest_sensor_telemetry,
    get_sensor_telemetry_history,
    initialize_database,
    insert_sensor_telemetry,
)
from backend.serial_listener import (
    MAX_TELEMETRY_LINE_BYTES,
    SerialListener,
    TelemetryLineFramer,
    TelemetryValidationError,
    parse_telemetry,
)


def valid_payload():
    return {
        "schema_version": 1,
        "device_id": "SZR-ESP32-001",
        "boot_id": "0123456789abcdef",
        "sequence": 1042,
        "zone_id": 1,
        "device_uptime_ms": 120000,
        "source": "physical",
        "measurements": {
            "temperature_c": {"value": 28.4, "valid": True},
            "humidity_pct": {"value": 65.2, "valid": True},
            "ultrasonic_distance_mm": {"value": 42.5, "valid": True},
            "stress_adc_raw": {"value": 2021, "valid": True},
        },
    }


def encode_payload(data=None):
    return json.dumps(valid_payload() if data is None else data)


def make_telemetry_record(
    device_id,
    boot_id,
    sequence,
    zone_id,
    received_at_utc,
    temperature=None,
):
    data = valid_payload()
    data.update(
        device_id=device_id,
        boot_id=boot_id,
        sequence=sequence,
        zone_id=zone_id,
    )
    if temperature is not None:
        data["measurements"]["temperature_c"] = temperature
    return parse_telemetry(
        encode_payload(data),
        received_at_utc=received_at_utc,
    )


@pytest.fixture
def telemetry_db(tmp_path):
    path = tmp_path / "telemetry.sqlite3"
    initialize_database(path)
    return path


def test_valid_telemetry_parses_to_physical_record():
    payload = encode_payload()

    record = parse_telemetry(payload)

    assert record["source"] == "physical"
    assert record["temperature_c"] == pytest.approx(28.4)
    assert record["temperature_valid"] is True
    assert record["stress_adc_raw"] == 2021
    assert record["raw_payload"] == payload
    assert record["received_at_utc"].endswith("Z")


def test_malformed_json_is_rejected():
    with pytest.raises(TelemetryValidationError):
        parse_telemetry('{"schema_version":')


def test_missing_required_field_is_rejected():
    data = valid_payload()
    del data["zone_id"]

    with pytest.raises(TelemetryValidationError):
        parse_telemetry(encode_payload(data))


@pytest.mark.parametrize(
    ("field", "invalid_value"),
    [("device_id", ""), ("device_id", "   "), ("boot_id", "")],
)
def test_invalid_device_or_boot_identifier_is_rejected(field, invalid_value):
    data = valid_payload()
    data[field] = invalid_value

    with pytest.raises(TelemetryValidationError):
        parse_telemetry(encode_payload(data))


def test_invalid_source_is_rejected():
    data = valid_payload()
    data["source"] = "simulated"

    with pytest.raises(TelemetryValidationError):
        parse_telemetry(encode_payload(data))


def test_unsupported_schema_version_is_rejected():
    data = valid_payload()
    data["schema_version"] = 2

    with pytest.raises(TelemetryValidationError):
        parse_telemetry(encode_payload(data))


def test_invalid_temperature_range_is_rejected():
    data = valid_payload()
    data["measurements"]["temperature_c"]["value"] = 81

    with pytest.raises(TelemetryValidationError):
        parse_telemetry(encode_payload(data))


def test_invalid_humidity_range_is_rejected():
    data = valid_payload()
    data["measurements"]["humidity_pct"]["value"] = 100.1

    with pytest.raises(TelemetryValidationError):
        parse_telemetry(encode_payload(data))


def test_unavailable_temperature_is_preserved_as_null():
    data = valid_payload()
    data["measurements"]["temperature_c"] = {"value": None, "valid": False}

    record = parse_telemetry(encode_payload(data))

    assert record["temperature_c"] is None
    assert record["temperature_valid"] is False


def test_ultrasonic_timeout_is_preserved_as_unavailable():
    data = valid_payload()
    data["measurements"]["ultrasonic_distance_mm"] = {
        "value": None,
        "valid": False,
    }

    record = parse_telemetry(encode_payload(data))

    assert record["ultrasonic_distance_mm"] is None
    assert record["ultrasonic_distance_valid"] is False


def test_invalid_adc_range_is_rejected():
    data = valid_payload()
    data["measurements"]["stress_adc_raw"]["value"] = 4096

    with pytest.raises(TelemetryValidationError):
        parse_telemetry(encode_payload(data))


@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf")])
def test_non_finite_measurement_is_rejected(value):
    data = valid_payload()
    data["measurements"]["temperature_c"]["value"] = value

    with pytest.raises(TelemetryValidationError):
        parse_telemetry(encode_payload(data))


def test_invalid_flag_cannot_contain_a_measurement_value():
    data = valid_payload()
    data["measurements"]["humidity_pct"] = {"value": 50, "valid": False}

    with pytest.raises(TelemetryValidationError):
        parse_telemetry(encode_payload(data))


def test_successful_insert_and_duplicate_packet_handling(telemetry_db):
    record = parse_telemetry(encode_payload())

    assert insert_sensor_telemetry(record, telemetry_db) is True
    assert insert_sensor_telemetry(record, telemetry_db) is False

    with sqlite3.connect(telemetry_db) as conn:
        rows = conn.execute(
            "SELECT source, temperature_c, raw_payload FROM sensor_telemetry"
        ).fetchall()
    assert rows == [("physical", 28.4, record["raw_payload"])]


def test_same_identity_with_different_payload_is_a_conflict(telemetry_db):
    original = parse_telemetry(encode_payload())
    changed_payload = valid_payload()
    changed_payload["measurements"]["temperature_c"]["value"] = 29.0
    conflict = parse_telemetry(encode_payload(changed_payload))

    assert insert_sensor_telemetry(original, telemetry_db) is True
    with pytest.raises(TelemetryIdentityConflictError):
        insert_sensor_telemetry(conflict, telemetry_db)

    with sqlite3.connect(telemetry_db) as conn:
        rows = conn.execute(
            "SELECT temperature_c, raw_payload FROM sensor_telemetry"
        ).fetchall()
    assert rows == [(28.4, original["raw_payload"])]


def test_latest_sensor_telemetry_returns_one_latest_row_per_device(telemetry_db):
    records = [
        make_telemetry_record(
            "device-a", "boot-a1", 1, 1, "2026-01-01T00:00:00.000Z"
        ),
        make_telemetry_record(
            "device-a", "boot-a2", 1, 2, "2026-01-01T00:00:20.000Z"
        ),
        make_telemetry_record(
            "device-b", "boot-b1", 1, 3, "2026-01-01T00:00:10.000Z"
        ),
    ]
    for record in records:
        assert insert_sensor_telemetry(record, telemetry_db) is True

    latest = get_latest_sensor_telemetry(db_path=telemetry_db)
    latest_device_a = get_latest_sensor_telemetry(
        device_id="device-a",
        db_path=telemetry_db,
    )

    assert [(row["device_id"], row["boot_id"]) for row in latest] == [
        ("device-a", "boot-a2"),
        ("device-b", "boot-b1"),
    ]
    assert len(latest_device_a) == 1
    assert latest_device_a[0]["zone_id"] == 2
    assert get_latest_sensor_telemetry("missing-device", telemetry_db) == []


def test_sensor_telemetry_history_filters_and_orders_newest_first(telemetry_db):
    records = [
        make_telemetry_record(
            "device-a", "boot-a", 1, 1, "2026-01-01T00:00:00.000Z"
        ),
        make_telemetry_record(
            "device-a", "boot-a", 2, 2, "2026-01-01T00:00:10.000Z"
        ),
        make_telemetry_record(
            "device-b", "boot-b", 1, 1, "2026-01-01T00:00:20.000Z"
        ),
    ]
    for record in records:
        insert_sensor_telemetry(record, telemetry_db)

    history = get_sensor_telemetry_history(db_path=telemetry_db)
    device_history = get_sensor_telemetry_history(
        device_id="device-a",
        db_path=telemetry_db,
    )
    zone_history = get_sensor_telemetry_history(
        zone_id=1,
        db_path=telemetry_db,
    )
    time_history = get_sensor_telemetry_history(
        start_time="2026-01-01T00:00:10.000Z",
        end_time="2026-01-01T00:00:20.000Z",
        limit=1,
        db_path=telemetry_db,
    )

    assert [
        (row["device_id"], row["sequence"])
        for row in history
    ] == [("device-b", 1), ("device-a", 2), ("device-a", 1)]
    assert [row["device_id"] for row in device_history] == ["device-a", "device-a"]
    assert [row["device_id"] for row in zone_history] == ["device-b", "device-a"]
    assert [row["device_id"] for row in time_history] == ["device-b"]


def test_sensor_telemetry_history_breaks_timestamp_ties_by_row_id(telemetry_db):
    timestamp = "2026-01-01T00:00:00.000Z"
    first = make_telemetry_record("device-a", "boot-a", 1, 1, timestamp)
    second = make_telemetry_record("device-a", "boot-a", 2, 1, timestamp)
    insert_sensor_telemetry(first, telemetry_db)
    insert_sensor_telemetry(second, telemetry_db)

    history = get_sensor_telemetry_history(db_path=telemetry_db)
    latest = get_latest_sensor_telemetry(db_path=telemetry_db)

    assert [row["sequence"] for row in history] == [2, 1]
    assert [row["sequence"] for row in latest] == [2]


def test_sensor_telemetry_queries_handle_empty_tables_and_null_measurements(
    telemetry_db,
):
    assert get_latest_sensor_telemetry(db_path=telemetry_db) == []
    assert get_sensor_telemetry_history(db_path=telemetry_db) == []

    record = make_telemetry_record(
        "device-a",
        "boot-a",
        1,
        1,
        "2026-01-01T00:00:00.000Z",
        temperature={"value": None, "valid": False},
    )
    insert_sensor_telemetry(record, telemetry_db)

    latest = get_latest_sensor_telemetry(db_path=telemetry_db)[0]
    assert latest["temperature_c"] is None
    assert latest["temperature_valid"] == 0


def test_sensor_telemetry_history_rejects_out_of_range_limits(telemetry_db):
    with pytest.raises(ValueError):
        get_sensor_telemetry_history(limit=0, db_path=telemetry_db)
    with pytest.raises(ValueError):
        get_sensor_telemetry_history(limit=1001, db_path=telemetry_db)


def test_database_constraints_reject_out_of_range_measurement(telemetry_db):
    record = parse_telemetry(encode_payload())
    record["temperature_c"] = 81

    with pytest.raises(sqlite3.IntegrityError) as error:
        insert_sensor_telemetry(record, telemetry_db)
    assert type(error.value) is sqlite3.IntegrityError


def test_framer_waits_for_newline_before_emitting_incomplete_message():
    payload = encode_payload().encode("utf-8")
    framer = TelemetryLineFramer()

    assert framer.feed(payload[:20]) == []
    assert framer.feed(payload[20:]) == []
    assert framer.feed(b"\n") == [payload]


def test_framer_accepts_exact_limit_and_reset_drops_partial_frame():
    framer = TelemetryLineFramer()
    exact_limit = b"x" * MAX_TELEMETRY_LINE_BYTES

    assert framer.feed(exact_limit + b"\n") == [exact_limit]
    assert framer.feed(b"partial frame") == []
    framer.reset()
    assert framer.feed(b"\n") == []


def test_framer_discards_oversized_line_and_recovers_at_next_packet():
    valid_line = encode_payload().encode("utf-8")
    framer = TelemetryLineFramer()

    frames = framer.feed(
        b"x" * (MAX_TELEMETRY_LINE_BYTES + 1) + b"\n" + valid_line + b"\n"
    )

    assert frames == [valid_line]
    assert framer.oversized_lines == 1


def test_serial_connection_failure_is_nonfatal():
    listener = SerialListener(serial_port="/dev/not-present")

    with patch("serial.Serial", side_effect=serial.SerialException("unavailable")):
        assert listener.connect() is False

    assert listener.connected is False


def test_listener_retries_connection_and_discards_oversized_frame(
    telemetry_db, monkeypatch, caplog
):
    listener = SerialListener(telemetry_db, serial_port="mock-port")
    monkeypatch.setattr("backend.serial_listener.RECONNECT_INTERVAL", 0)
    packet = encode_payload().encode("utf-8")

    class FakeConnection:
        is_open = True

        def read(self, size):
            listener._stop_event.set()
            return b"x" * (MAX_TELEMETRY_LINE_BYTES + 1) + b"\n" + packet + b"\n"

        def close(self):
            self.is_open = False

    connection = FakeConnection()
    with patch(
        "serial.Serial",
        side_effect=[serial.SerialException("first attempt fails"), connection],
    ) as serial_factory:
        listener.read_loop()

    assert serial_factory.call_count == 2
    assert listener.total_inserted == 1
    assert "oversized telemetry line" in caplog.text
    assert "xxxxxxxx" not in caplog.text
    assert connection.is_open is False


def test_listener_stops_cleanly_during_serial_read(telemetry_db):
    listener = SerialListener(telemetry_db, serial_port="mock-port")
    read_started = threading.Event()
    closed = threading.Event()

    class BlockingConnection:
        is_open = True

        def read(self, size):
            read_started.set()
            closed.wait(timeout=2)
            return b""

        def close(self):
            self.is_open = False
            closed.set()

    connection = BlockingConnection()
    with patch("serial.Serial", return_value=connection):
        assert listener.start() is True
        assert read_started.wait(timeout=1)
        listener.stop()

    assert listener.running is False
    assert listener._thread is not None
    assert listener._thread.is_alive() is False
    assert connection.is_open is False


def test_all_ingestion_modules_share_central_database_paths():
    from backend import database, serial_listener

    assert database.DB_PATH == serial_listener.DB_PATH == generate_data.DB_PATH == DB_PATH
    assert database.CSV_PATH == CSV_PATH
    assert resolve_project_path(
        "software/data/smartzone_r.db", "unused"
    ) == PROJECT_ROOT / "software" / "data" / "smartzone_r.db"


def test_absolute_database_path_is_preserved(tmp_path):
    absolute_path = tmp_path / "custom.sqlite3"

    assert resolve_project_path(absolute_path, "unused") == absolute_path


def test_generator_initialization_preserves_existing_runway_data(
    tmp_path, monkeypatch
):
    path = tmp_path / "existing.sqlite3"
    with sqlite3.connect(path) as conn:
        conn.execute(
            "CREATE TABLE runway_data (id INTEGER PRIMARY KEY, marker TEXT NOT NULL)"
        )
        conn.execute("INSERT INTO runway_data (marker) VALUES ('keep-me')")
    initialize_database(path)
    telemetry_record = parse_telemetry(encode_payload())
    insert_sensor_telemetry(telemetry_record, path)

    monkeypatch.setattr(generate_data, "DB_PATH", path)
    generate_data.create_database()

    with sqlite3.connect(path) as conn:
        record = conn.execute("SELECT marker FROM runway_data").fetchone()
        telemetry_table = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='sensor_telemetry'"
        ).fetchone()
        telemetry_count = conn.execute(
            "SELECT COUNT(*) FROM sensor_telemetry"
        ).fetchone()[0]

    assert record == ("keep-me",)
    assert telemetry_table == ("sensor_telemetry",)
    assert telemetry_count == 1
