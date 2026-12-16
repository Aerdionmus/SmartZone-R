"""Isolated parsing and persistence helpers for captured Wokwi telemetry."""

import json
import sqlite3
import tempfile
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

from backend.config import DB_PATH
from backend.serial_listener import (
    MEASUREMENT_COLUMNS,
    REQUIRED_FIELDS,
    SCHEMA_VERSION,
    TelemetryValidationError,
    _parse_measurement,
    _reject_json_constant,
    _valid_identifier,
    _valid_integer,
)


class SimulationIdentityConflictError(ValueError):
    """Raised when an existing simulation identity has a different payload."""


def _validate_simulation_db_path(db_path: Union[str, Path]) -> Path:
    path = Path(db_path).expanduser().resolve()
    production_path = Path(DB_PATH).expanduser().resolve()
    if path == production_path:
        raise ValueError("Simulation telemetry cannot use the production database")

    temporary_root = Path(tempfile.gettempdir()).resolve()
    try:
        path.relative_to(temporary_root)
    except ValueError as exc:
        raise ValueError(
            "Simulation telemetry database must be inside the system temporary directory"
        ) from exc
    return path


def _is_simulation_identity_violation(error: sqlite3.IntegrityError) -> bool:
    expected_message = (
        "UNIQUE constraint failed: "
        "simulation_telemetry.device_id, simulation_telemetry.boot_id, "
        "simulation_telemetry.sequence"
    )
    error_code = getattr(error, "sqlite_errorcode", None)
    if error_code is not None:
        return (
            error_code == getattr(sqlite3, "SQLITE_CONSTRAINT_UNIQUE", 2067)
            and str(error) == expected_message
        )
    return str(error) == expected_message


SIMULATION_TELEMETRY_SCHEMA = """
CREATE TABLE simulation_telemetry (
    device_id TEXT NOT NULL,
    boot_id TEXT NOT NULL,
    sequence INTEGER NOT NULL,
    zone_id INTEGER NOT NULL,
    schema_version INTEGER NOT NULL,
    device_uptime_ms INTEGER NOT NULL,
    received_at_utc TEXT NOT NULL,
    source TEXT NOT NULL CHECK (source = 'simulation'),
    temperature_c REAL,
    temperature_valid INTEGER NOT NULL,
    humidity_pct REAL,
    humidity_valid INTEGER NOT NULL,
    ultrasonic_distance_mm REAL,
    ultrasonic_distance_valid INTEGER NOT NULL,
    stress_adc_raw INTEGER,
    stress_adc_valid INTEGER NOT NULL,
    raw_payload TEXT NOT NULL,
    UNIQUE (device_id, boot_id, sequence)
)
"""

_INSERT_COLUMNS = (
    "device_id",
    "boot_id",
    "sequence",
    "zone_id",
    "schema_version",
    "device_uptime_ms",
    "received_at_utc",
    "source",
    "temperature_c",
    "temperature_valid",
    "humidity_pct",
    "humidity_valid",
    "ultrasonic_distance_mm",
    "ultrasonic_distance_valid",
    "stress_adc_raw",
    "stress_adc_valid",
    "raw_payload",
)


def parse_simulation_telemetry(
    payload: str,
    received_at_utc: Optional[str] = None,
) -> Dict[str, Any]:
    """Validate a captured schema-v1 simulation packet without changing it."""
    if not isinstance(payload, str):
        raise TelemetryValidationError("Telemetry payload must be text")
    try:
        data = json.loads(payload, parse_constant=_reject_json_constant)
    except (json.JSONDecodeError, TelemetryValidationError) as exc:
        raise TelemetryValidationError(f"Invalid JSON telemetry: {exc}") from exc

    if not isinstance(data, dict):
        raise TelemetryValidationError("Telemetry root must be a JSON object")
    if set(data) != REQUIRED_FIELDS:
        missing = REQUIRED_FIELDS - set(data)
        extra = set(data) - REQUIRED_FIELDS
        raise TelemetryValidationError(
            f"Invalid top-level fields; missing={sorted(missing)}, extra={sorted(extra)}"
        )
    if type(data["schema_version"]) is not int or data["schema_version"] != SCHEMA_VERSION:
        raise TelemetryValidationError(
            f"Unsupported schema_version: {data['schema_version']!r}"
        )

    device_id = _valid_identifier(data["device_id"], "device_id")
    boot_id = _valid_identifier(data["boot_id"], "boot_id")
    sequence = _valid_integer(data["sequence"], "sequence")
    zone_id = _valid_integer(data["zone_id"], "zone_id", minimum=1)
    uptime = _valid_integer(data["device_uptime_ms"], "device_uptime_ms")
    if data["source"] != "simulation":
        raise TelemetryValidationError("source must be 'simulation'")

    measurements = data["measurements"]
    if not isinstance(measurements, dict) or set(measurements) != set(
        MEASUREMENT_COLUMNS
    ):
        raise TelemetryValidationError(
            "measurements must contain all schema-v1 fields"
        )

    record: Dict[str, Any] = {
        "device_id": device_id,
        "boot_id": boot_id,
        "sequence": sequence,
        "zone_id": zone_id,
        "schema_version": SCHEMA_VERSION,
        "device_uptime_ms": uptime,
        "received_at_utc": received_at_utc
        or datetime.now(timezone.utc)
        .isoformat(timespec="milliseconds")
        .replace("+00:00", "Z"),
        "source": "simulation",
        "raw_payload": payload,
    }

    for measurement_name, (value_column, valid_column) in MEASUREMENT_COLUMNS.items():
        measurement = measurements[measurement_name]
        record[value_column] = _parse_measurement(measurement_name, measurement)
        record[valid_column] = measurement["valid"]

    return record


def read_simulation_jsonl(path: Union[str, Path]) -> List[Dict[str, Any]]:
    """Parse each newline-delimited packet while preserving its raw JSON text."""
    records = []
    with Path(path).open("r", encoding="utf-8", newline="") as packet_file:
        for line in packet_file:
            payload = line.rstrip("\r\n")
            records.append(parse_simulation_telemetry(payload))
    return records


def create_simulation_database(db_path: Union[str, Path]) -> None:
    """Create only the isolated simulation_telemetry table at the given path."""
    path = _validate_simulation_db_path(db_path)
    with closing(sqlite3.connect(path)) as connection:
        with connection:
            connection.execute(SIMULATION_TELEMETRY_SCHEMA)


def insert_simulation_telemetry(
    record: Dict[str, Any],
    db_path: Union[str, Path],
) -> bool:
    """Insert a record, return False for duplicates, and reject identity conflicts."""
    path = _validate_simulation_db_path(db_path)
    placeholders = ", ".join("?" for _ in _INSERT_COLUMNS)
    columns = ", ".join(_INSERT_COLUMNS)
    values = tuple(
        int(record[column])
        if column.endswith("_valid")
        else record[column]
        for column in _INSERT_COLUMNS
    )

    try:
        with closing(sqlite3.connect(path)) as connection:
            with connection:
                connection.execute(
                    f"INSERT INTO simulation_telemetry ({columns}) "
                    f"VALUES ({placeholders})",
                    values,
                )
    except sqlite3.IntegrityError as exc:
        if not _is_simulation_identity_violation(exc):
            raise
        identity = (record["device_id"], record["boot_id"], record["sequence"])
        with closing(sqlite3.connect(path)) as connection:
            existing = connection.execute(
                """
                SELECT raw_payload
                FROM simulation_telemetry
                WHERE device_id = ? AND boot_id = ? AND sequence = ?
                """,
                identity,
            ).fetchone()
        if existing is None:
            raise
        if existing[0] == record["raw_payload"]:
            return False
        raise SimulationIdentityConflictError(
            "Simulation telemetry identity already exists with a different payload"
        ) from exc

    return True
