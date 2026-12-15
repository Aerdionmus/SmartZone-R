"""Validated ingestion of schema-v1 physical ESP32 telemetry."""

import json
import logging
import math
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional, Union

if __package__:
    from .config import DB_PATH, SERIAL_BAUDRATE, SERIAL_PORT
    from .database import (
        TelemetryIdentityConflictError,
        initialize_database,
        insert_sensor_telemetry,
    )
else:
    from config import DB_PATH, SERIAL_BAUDRATE, SERIAL_PORT
    from database import (
        TelemetryIdentityConflictError,
        initialize_database,
        insert_sensor_telemetry,
    )

logger = logging.getLogger(__name__)
RECONNECT_INTERVAL = 10
MAX_TELEMETRY_LINE_BYTES = 4096
SERIAL_READ_CHUNK_BYTES = 256
SCHEMA_VERSION = 1
MEASUREMENT_RANGES = {
    "temperature_c": (-40.0, 80.0),
    "humidity_pct": (0.0, 100.0),
    "ultrasonic_distance_mm": (20.0, 4000.0),
    "stress_adc_raw": (0, 4095),
}
MEASUREMENT_COLUMNS = {
    "temperature_c": ("temperature_c", "temperature_valid"),
    "humidity_pct": ("humidity_pct", "humidity_valid"),
    "ultrasonic_distance_mm": (
        "ultrasonic_distance_mm",
        "ultrasonic_distance_valid",
    ),
    "stress_adc_raw": ("stress_adc_raw", "stress_adc_valid"),
}
REQUIRED_FIELDS = {
    "schema_version",
    "device_id",
    "boot_id",
    "sequence",
    "zone_id",
    "device_uptime_ms",
    "source",
    "measurements",
}


class TelemetryLineFramer:
    """Buffer bounded serial chunks and emit only complete newline frames."""

    def __init__(self, max_line_bytes: int = MAX_TELEMETRY_LINE_BYTES) -> None:
        self.max_line_bytes = max_line_bytes
        self._buffer = bytearray()
        self._discarding_oversized_line = False
        self.oversized_lines = 0

    def reset(self) -> None:
        """Discard any incomplete frame when the serial stream is reset."""
        self._buffer.clear()
        self._discarding_oversized_line = False

    def feed(self, chunk: bytes) -> list:
        """Return complete frames, dropping over-limit lines through newline."""
        frames = []
        for byte in chunk:
            if byte == 0x0A:
                if self._discarding_oversized_line:
                    self._discarding_oversized_line = False
                    continue
                if self._buffer:
                    frames.append(bytes(self._buffer))
                self._buffer.clear()
                continue

            if self._discarding_oversized_line:
                continue
            if len(self._buffer) >= self.max_line_bytes:
                self._buffer.clear()
                self._discarding_oversized_line = True
                self.oversized_lines += 1
                continue
            self._buffer.append(byte)
        return frames


class TelemetryValidationError(ValueError):
    """Raised when a packet does not satisfy the physical telemetry contract."""


def _reject_json_constant(value: str) -> None:
    raise TelemetryValidationError(f"Non-finite JSON value: {value}")


def _valid_identifier(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > 128:
        raise TelemetryValidationError(f"{field} must be a non-empty string up to 128 characters")
    return value


def _valid_integer(
    value: Any,
    field: str,
    minimum: int = 0,
    maximum: int = (2**63) - 1,
) -> int:
    if type(value) is not int or not minimum <= value <= maximum:
        raise TelemetryValidationError(
            f"{field} must be an integer between {minimum} and {maximum}"
        )
    return value


def _parse_measurement(name: str, measurement: Any) -> Any:
    if not isinstance(measurement, dict) or set(measurement) != {"value", "valid"}:
        raise TelemetryValidationError(
            f"measurements.{name} must contain exactly value and valid"
        )

    valid = measurement["valid"]
    value = measurement["value"]
    if type(valid) is not bool:
        raise TelemetryValidationError(f"measurements.{name}.valid must be a boolean")
    if not valid:
        if value is not None:
            raise TelemetryValidationError(
                f"Invalid measurements.{name} must have a null value"
            )
        return None

    if name == "stress_adc_raw":
        if type(value) is not int:
            raise TelemetryValidationError("stress_adc_raw must be an integer")
    elif type(value) not in (int, float):
        raise TelemetryValidationError(f"{name} must be numeric")

    try:
        finite = math.isfinite(value)
    except OverflowError as exc:
        raise TelemetryValidationError(f"{name} must be finite") from exc
    if not finite:
        raise TelemetryValidationError(f"{name} must be finite")

    minimum, maximum = MEASUREMENT_RANGES[name]
    if not minimum <= value <= maximum:
        raise TelemetryValidationError(
            f"{name} must be between {minimum} and {maximum}"
        )
    return value


def parse_telemetry(
    payload: str,
    received_at_utc: Optional[str] = None,
) -> Dict[str, Any]:
    """Validate a schema-v1 packet and map it to the telemetry table columns."""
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
        raise TelemetryValidationError(f"Unsupported schema_version: {data['schema_version']!r}")

    device_id = _valid_identifier(data["device_id"], "device_id")
    boot_id = _valid_identifier(data["boot_id"], "boot_id")
    sequence = _valid_integer(data["sequence"], "sequence")
    zone_id = _valid_integer(data["zone_id"], "zone_id", minimum=1)
    uptime = _valid_integer(data["device_uptime_ms"], "device_uptime_ms")
    if data["source"] != "physical":
        raise TelemetryValidationError("source must be 'physical'")

    measurements = data["measurements"]
    if not isinstance(measurements, dict) or set(measurements) != set(MEASUREMENT_COLUMNS):
        raise TelemetryValidationError("measurements must contain all schema-v1 fields")

    record: Dict[str, Any] = {
        "device_id": device_id,
        "boot_id": boot_id,
        "sequence": sequence,
        "zone_id": zone_id,
        "schema_version": SCHEMA_VERSION,
        "device_uptime_ms": uptime,
        "received_at_utc": received_at_utc
        or datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
        "source": "physical",
        "raw_payload": payload,
    }

    for measurement_name, (value_column, valid_column) in MEASUREMENT_COLUMNS.items():
        measurement = measurements[measurement_name]
        record[value_column] = _parse_measurement(measurement_name, measurement)
        record[valid_column] = measurement["valid"]

    return record


class SerialListener:
    """Manage a reconnecting serial reader and persist validated telemetry."""

    def __init__(
        self,
        db_path: Optional[Union[str, Path]] = None,
        serial_port: Optional[str] = None,
        baudrate: Optional[int] = None,
    ) -> None:
        self.db_path = Path(db_path) if db_path is not None else DB_PATH
        self.serial_port = serial_port or SERIAL_PORT
        self.baudrate = baudrate or SERIAL_BAUDRATE
        self.serial_conn = None
        self.framer = TelemetryLineFramer()
        self.running = False
        self.connected = False
        self.last_reading = None
        self.total_inserted = 0
        self.lock = threading.Lock()
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def connect(self) -> bool:
        """Open the configured serial port; a missing device is not fatal."""
        self._close_serial()
        try:
            import serial

            self.serial_conn = serial.Serial(
                port=self.serial_port,
                baudrate=self.baudrate,
                timeout=1,
                write_timeout=1,
            )
        except (ImportError, OSError, ValueError) as exc:
            logger.warning("Serial unavailable on %s: %s", self.serial_port, exc)
            self.connected = False
            return False

        self.connected = True
        logger.info("Serial connected: %s @ %s baud", self.serial_port, self.baudrate)
        return True

    def _close_serial(self) -> None:
        connection = self.serial_conn
        self.serial_conn = None
        self.connected = False
        self.framer.reset()
        if connection is not None:
            try:
                connection.close()
            except OSError:
                logger.warning("Error closing serial connection", exc_info=True)

    def insert_into_db(self, record: Dict[str, Any]) -> bool:
        """Persist a validated reading without writing to runway_data."""
        inserted = insert_sensor_telemetry(record, self.db_path)
        if inserted:
            with self.lock:
                self.total_inserted += 1
                self.last_reading = record["received_at_utc"]
            logger.info(
                "Inserted telemetry from %s boot %s sequence %s",
                record["device_id"],
                record["boot_id"],
                record["sequence"],
            )
        else:
            logger.info(
                "Ignoring duplicate telemetry from %s boot %s sequence %s",
                record["device_id"],
                record["boot_id"],
                record["sequence"],
            )
        return inserted

    def read_loop(self) -> None:
        """Read one JSON line at a time, rejecting bad packets without exiting."""
        reconnect_wait = 0
        try:
            while not self._stop_event.is_set():
                if not self.connected:
                    if reconnect_wait and self._stop_event.wait(reconnect_wait):
                        break
                    if not self.connect():
                        reconnect_wait = RECONNECT_INTERVAL
                        continue
                    reconnect_wait = 0

                try:
                    chunk = self.serial_conn.read(SERIAL_READ_CHUNK_BYTES)
                    if not chunk:
                        if self.serial_conn is None or not self.serial_conn.is_open:
                            raise OSError("Serial connection closed")
                        continue
                    prior_oversized = self.framer.oversized_lines
                    frames = self.framer.feed(chunk)
                    rejected_oversized = self.framer.oversized_lines - prior_oversized
                    if rejected_oversized:
                        logger.warning(
                            "Rejected %s oversized telemetry line(s); limit is %s bytes",
                            rejected_oversized,
                            MAX_TELEMETRY_LINE_BYTES,
                        )

                    for frame in frames:
                        try:
                            line = frame.decode("utf-8").rstrip("\r")
                            record = parse_telemetry(line)
                        except (UnicodeDecodeError, TelemetryValidationError) as exc:
                            logger.warning("Rejected serial telemetry frame: %s", exc)
                            continue

                        try:
                            self.insert_into_db(record)
                        except TelemetryIdentityConflictError as exc:
                            logger.error("Telemetry identity conflict: %s", exc)
                        except sqlite3.Error:
                            logger.exception("Could not persist telemetry")
                except (OSError, UnicodeDecodeError) as exc:
                    logger.warning("Serial read failed; reconnecting: %s", exc)
                    self._close_serial()
                    reconnect_wait = RECONNECT_INTERVAL
                except Exception:
                    logger.exception("Unexpected serial listener error")
                    self._close_serial()
                    reconnect_wait = RECONNECT_INTERVAL
        finally:
            self._close_serial()
            self.running = False

    def start(self) -> bool:
        """Initialize local storage and start the reader without waiting for hardware."""
        if self._thread is not None and self._thread.is_alive():
            return True
        try:
            initialize_database(self.db_path)
        except (OSError, sqlite3.Error):
            logger.exception("Could not initialize telemetry database: %s", self.db_path)
            return False

        self._stop_event.clear()
        self.running = True
        self._thread = threading.Thread(
            target=self.read_loop,
            name="smartzone-serial-listener",
            daemon=True,
        )
        self._thread.start()
        logger.info("Serial listener started")
        return True

    def stop(self) -> None:
        """Request shutdown, close serial I/O, and wait briefly for the reader."""
        self._stop_event.set()
        self._close_serial()
        if self._thread is not None and self._thread is not threading.current_thread():
            self._thread.join(timeout=2)
            if self._thread.is_alive():
                logger.warning("Serial listener thread did not stop within timeout")
        self.running = bool(self._thread and self._thread.is_alive())
        logger.info("Serial listener stopped")

    def get_status(self) -> Dict[str, Any]:
        """Return the listener's current connection and ingestion counters."""
        with self.lock:
            return {
                "running": self.running,
                "connected": self.connected,
                "port": self.serial_port,
                "last_reading": self.last_reading,
                "total_inserted": self.total_inserted,
            }


serial_listener = SerialListener()


def start_serial_listener() -> bool:
    return serial_listener.start()


def stop_serial_listener() -> None:
    serial_listener.stop()


def get_listener_status() -> Dict[str, Any]:
    return serial_listener.get_status()
