import copy
import json
import sqlite3
import tempfile
import uuid
from pathlib import Path

import pytest

from backend.config import DB_PATH
from backend.serial_listener import TelemetryValidationError, parse_telemetry
from wokwi_telemetry_harness import (
    SimulationIdentityConflictError,
    create_simulation_database,
    insert_simulation_telemetry,
    parse_simulation_telemetry,
    read_simulation_jsonl,
)


CAPTURED_PACKETS = (
    Path(__file__).parent / "fixtures" / "wokwi" / "captured_packets.jsonl"
)


@pytest.fixture(scope="module")
def captured_payloads():
    return [
        line.rstrip("\r\n")
        for line in CAPTURED_PACKETS.read_text(encoding="utf-8").splitlines(
            keepends=True
        )
    ]


@pytest.fixture
def simulation_db():
    with tempfile.TemporaryDirectory(prefix="szr-wokwi-") as temp_dir:
        path = Path(temp_dir) / "simulation.sqlite3"
        create_simulation_database(path)
        yield path


def mutate_packet(payload, mutation):
    data = json.loads(payload)
    mutation(data)
    return json.dumps(data, separators=(",", ":"))


def test_actual_captured_wokwi_packets_are_parsed(captured_payloads):
    records = read_simulation_jsonl(CAPTURED_PACKETS)

    assert len(captured_payloads) == 2
    assert len(records) == 2
    assert [record["sequence"] for record in records] == [19, 20]
    assert [record["source"] for record in records] == ["simulation", "simulation"]
    assert [record["raw_payload"] for record in records] == captured_payloads


def test_simulation_provenance_and_sensor_values_are_preserved(captured_payloads):
    record = parse_simulation_telemetry(captured_payloads[0])

    assert record["source"] == "simulation"
    assert record["temperature_c"] == pytest.approx(30.60000038)
    assert record["temperature_valid"] is True
    assert record["humidity_pct"] == pytest.approx(65.5)
    assert record["humidity_valid"] is True
    assert record["ultrasonic_distance_mm"] == pytest.approx(504.0385132)
    assert record["ultrasonic_distance_valid"] is True
    assert record["stress_adc_raw"] is None
    assert record["stress_adc_valid"] is False
    assert record["raw_payload"] == captured_payloads[0]


def test_invalid_null_measurement_and_validity_flag_are_preserved(captured_payloads):
    packet = mutate_packet(
        captured_payloads[0],
        lambda data: data["measurements"].update(
            temperature_c={"value": None, "valid": False}
        ),
    )

    record = parse_simulation_telemetry(packet)

    assert record["temperature_c"] is None
    assert record["temperature_valid"] is False


def test_malformed_json_is_rejected(captured_payloads):
    with pytest.raises(TelemetryValidationError):
        parse_simulation_telemetry(captured_payloads[0][:-1])


def test_non_finite_json_values_are_rejected(captured_payloads):
    for constant in ("NaN", "Infinity", "-Infinity"):
        packet = captured_payloads[0].replace(
            '"value":30.60000038', f'"value":{constant}', 1
        )
        with pytest.raises(TelemetryValidationError):
            parse_simulation_telemetry(packet)


def test_unsupported_schema_version_is_rejected(captured_payloads):
    packet = mutate_packet(
        captured_payloads[0], lambda data: data.update(schema_version=2)
    )

    with pytest.raises(TelemetryValidationError):
        parse_simulation_telemetry(packet)


def test_physical_source_is_rejected_by_simulation_adapter(captured_payloads):
    packet = mutate_packet(
        captured_payloads[0], lambda data: data.update(source="physical")
    )

    with pytest.raises(TelemetryValidationError, match="source must be 'simulation'"):
        parse_simulation_telemetry(packet)


@pytest.mark.parametrize(
    "mutation",
    [
        lambda measurements: measurements.pop("stress_adc_raw"),
        lambda measurements: measurements.update(unexpected={"value": 1, "valid": True}),
    ],
)
def test_missing_or_extra_measurement_fields_are_rejected(captured_payloads, mutation):
    packet = mutate_packet(
        captured_payloads[0],
        lambda data: mutation(data["measurements"]),
    )

    with pytest.raises(TelemetryValidationError):
        parse_simulation_telemetry(packet)


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("temperature_c", 80.1),
        ("humidity_pct", 100.1),
        ("ultrasonic_distance_mm", 4000.1),
        ("stress_adc_raw", 4096),
    ],
)
def test_out_of_range_measurements_are_rejected(captured_payloads, name, value):
    packet = mutate_packet(
        captured_payloads[0],
        lambda data: data["measurements"].update(
            {name: {"value": value, "valid": True}}
        ),
    )

    with pytest.raises(TelemetryValidationError):
        parse_simulation_telemetry(packet)


@pytest.mark.parametrize(
    "mutation",
    [
        lambda data: data.pop("zone_id"),
        lambda data: data.update(unexpected_field=True),
        lambda data: data.update(device_id=" "),
        lambda data: data.update(boot_id=""),
        lambda data: data.update(sequence=True),
        lambda data: data.update(zone_id=0),
        lambda data: data.update(device_uptime_ms=-1),
    ],
)
def test_invalid_top_level_fields_and_identifiers_are_rejected(
    captured_payloads, mutation
):
    packet = mutate_packet(captured_payloads[0], mutation)

    with pytest.raises(TelemetryValidationError):
        parse_simulation_telemetry(packet)


def test_production_parser_rejects_captured_simulation_packet(captured_payloads):
    with pytest.raises(TelemetryValidationError, match="source must be 'physical'"):
        parse_telemetry(captured_payloads[0])


def test_database_persists_simulation_fields_in_isolated_table(
    captured_payloads, simulation_db
):
    record = parse_simulation_telemetry(
        captured_payloads[0], received_at_utc="2026-12-16T00:00:00.000Z"
    )

    assert insert_simulation_telemetry(record, simulation_db) is True
    with sqlite3.connect(simulation_db) as connection:
        row = connection.execute(
            """
            SELECT device_id, boot_id, sequence, zone_id, schema_version,
                   device_uptime_ms, received_at_utc, source, temperature_c,
                   temperature_valid, humidity_pct, humidity_valid,
                   ultrasonic_distance_mm, ultrasonic_distance_valid,
                   stress_adc_raw, stress_adc_valid, raw_payload
            FROM simulation_telemetry
            """
        ).fetchone()
        tables = connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
        ).fetchall()

    assert row == (
        record["device_id"],
        record["boot_id"],
        record["sequence"],
        record["zone_id"],
        record["schema_version"],
        record["device_uptime_ms"],
        "2026-12-16T00:00:00.000Z",
        "simulation",
        record["temperature_c"],
        1,
        record["humidity_pct"],
        1,
        record["ultrasonic_distance_mm"],
        1,
        None,
        0,
        captured_payloads[0],
    )
    assert tables == [("simulation_telemetry",)]


def test_simulation_table_requires_simulation_source(simulation_db):
    with sqlite3.connect(simulation_db) as connection:
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                """
                INSERT INTO simulation_telemetry (
                    device_id, boot_id, sequence, zone_id, schema_version,
                    device_uptime_ms, received_at_utc, source,
                    temperature_valid, humidity_valid,
                    ultrasonic_distance_valid, stress_adc_valid, raw_payload
                ) VALUES ('device', 'boot', 1, 1, 1, 1, 'now', 'physical',
                          0, 0, 0, 0, '{}')
                """
            )


def test_temporary_database_path_is_accepted(tmp_path):
    database_path = tmp_path / "accepted-simulation.sqlite3"

    create_simulation_database(database_path)

    assert database_path.is_file()
    assert Path(tempfile.gettempdir()).resolve() in database_path.resolve().parents


def test_production_database_path_is_rejected_without_modification(
    captured_payloads,
):
    production_path = Path(DB_PATH).resolve()
    before = (
        (production_path.stat().st_size, production_path.stat().st_mtime_ns)
        if production_path.exists()
        else None
    )
    record = parse_simulation_telemetry(captured_payloads[0])

    with pytest.raises(ValueError, match="production database"):
        create_simulation_database(production_path)
    with pytest.raises(ValueError, match="production database"):
        insert_simulation_telemetry(record, production_path)

    after = (
        (production_path.stat().st_size, production_path.stat().st_mtime_ns)
        if production_path.exists()
        else None
    )
    assert after == before


def test_repository_database_path_is_rejected_without_creation(captured_payloads):
    repository_path = (
        Path(__file__).resolve().parents[1]
        / f".rejected-simulation-{uuid.uuid4().hex}.sqlite3"
    )
    record = parse_simulation_telemetry(captured_payloads[0])

    assert not repository_path.exists()
    with pytest.raises(ValueError, match="temporary directory"):
        create_simulation_database(repository_path)
    with pytest.raises(ValueError, match="temporary directory"):
        insert_simulation_telemetry(record, repository_path)
    assert not repository_path.exists()


def test_identical_packet_is_treated_as_duplicate(captured_payloads, simulation_db):
    record = parse_simulation_telemetry(captured_payloads[0])

    assert insert_simulation_telemetry(record, simulation_db) is True
    assert insert_simulation_telemetry(record, simulation_db) is False
    with sqlite3.connect(simulation_db) as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM simulation_telemetry"
        ).fetchone() == (1,)


def test_same_identity_with_different_raw_payload_conflicts(
    captured_payloads, simulation_db
):
    record = parse_simulation_telemetry(captured_payloads[0])
    conflicting_record = copy.copy(record)
    conflicting_record["raw_payload"] += " "
    insert_simulation_telemetry(record, simulation_db)

    with pytest.raises(SimulationIdentityConflictError):
        insert_simulation_telemetry(conflicting_record, simulation_db)


def test_unrelated_integrity_violation_is_raised_unchanged(
    captured_payloads, simulation_db
):
    record = parse_simulation_telemetry(captured_payloads[0])
    record["source"] = "physical"

    with pytest.raises(sqlite3.IntegrityError) as error:
        insert_simulation_telemetry(record, simulation_db)

    assert "CHECK constraint failed" in str(error.value)


def test_unrelated_unique_violation_is_raised_unchanged(
    captured_payloads, simulation_db
):
    record = parse_simulation_telemetry(captured_payloads[0])
    different_identity = copy.copy(record)
    different_identity["sequence"] += 1
    insert_simulation_telemetry(record, simulation_db)
    with sqlite3.connect(simulation_db) as connection:
        connection.execute(
            "CREATE UNIQUE INDEX unique_simulation_payload "
            "ON simulation_telemetry(raw_payload)"
        )

    with pytest.raises(sqlite3.IntegrityError) as error:
        insert_simulation_telemetry(different_identity, simulation_db)

    assert str(error.value) == (
        "UNIQUE constraint failed: simulation_telemetry.raw_payload"
    )


def test_sequence_numbers_from_separate_boot_ids_are_independent(
    captured_payloads, simulation_db
):
    record = parse_simulation_telemetry(captured_payloads[0])
    other_boot_record = copy.copy(record)
    other_boot_record["boot_id"] = "separate-captured-boot"

    assert insert_simulation_telemetry(record, simulation_db) is True
    assert insert_simulation_telemetry(other_boot_record, simulation_db) is True
    with sqlite3.connect(simulation_db) as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM simulation_telemetry WHERE sequence = ?",
            (record["sequence"],),
        ).fetchone() == (2,)
