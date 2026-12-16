"""
Database module for SmartZone-R.
Handles data loading from SQLite/CSV and data validation.
"""

import sqlite3
import pandas as pd
import logging
import os
import math
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

if __package__:
    from .config import CSV_PATH, DB_PATH
else:
    from config import CSV_PATH, DB_PATH

# Setup logging
logger = logging.getLogger(__name__)


class TelemetryIdentityConflictError(sqlite3.IntegrityError):
    """A telemetry identity was reused for a different serialized packet."""


class DataSourceUnavailableError(RuntimeError):
    """Raised when strict runway-data loading cannot read any configured source."""


SENSOR_TELEMETRY_SCHEMA = """
CREATE TABLE IF NOT EXISTS sensor_telemetry (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    device_id TEXT NOT NULL CHECK (length(trim(device_id)) BETWEEN 1 AND 128),
    boot_id TEXT NOT NULL CHECK (length(trim(boot_id)) BETWEEN 1 AND 128),
    sequence INTEGER NOT NULL
        CHECK (typeof(sequence) = 'integer' AND sequence >= 0),
    zone_id INTEGER NOT NULL
        CHECK (typeof(zone_id) = 'integer' AND zone_id > 0),
    schema_version INTEGER NOT NULL
        CHECK (typeof(schema_version) = 'integer' AND schema_version = 1),
    device_uptime_ms INTEGER NOT NULL
        CHECK (typeof(device_uptime_ms) = 'integer' AND device_uptime_ms >= 0),
    received_at_utc TEXT NOT NULL,
    source TEXT NOT NULL CHECK (source = 'physical'),
    temperature_c REAL,
    temperature_valid INTEGER NOT NULL
        CHECK (typeof(temperature_valid) = 'integer' AND temperature_valid IN (0, 1)),
    humidity_pct REAL,
    humidity_valid INTEGER NOT NULL
        CHECK (typeof(humidity_valid) = 'integer' AND humidity_valid IN (0, 1)),
    ultrasonic_distance_mm REAL,
    ultrasonic_distance_valid INTEGER NOT NULL
        CHECK (typeof(ultrasonic_distance_valid) = 'integer'
               AND ultrasonic_distance_valid IN (0, 1)),
    stress_adc_raw INTEGER,
    stress_adc_valid INTEGER NOT NULL
        CHECK (typeof(stress_adc_valid) = 'integer' AND stress_adc_valid IN (0, 1)),
    raw_payload TEXT NOT NULL,
    UNIQUE (device_id, boot_id, sequence),
    CHECK (
        (temperature_valid = 1 AND typeof(temperature_c) IN ('integer', 'real')
         AND temperature_c BETWEEN -40 AND 80)
        OR (temperature_valid = 0 AND temperature_c IS NULL)
    ),
    CHECK (
        (humidity_valid = 1 AND typeof(humidity_pct) IN ('integer', 'real')
         AND humidity_pct BETWEEN 0 AND 100)
        OR (humidity_valid = 0 AND humidity_pct IS NULL)
    ),
    CHECK (
        (ultrasonic_distance_valid = 1
         AND typeof(ultrasonic_distance_mm) IN ('integer', 'real')
         AND ultrasonic_distance_mm BETWEEN 20 AND 4000)
        OR (ultrasonic_distance_valid = 0 AND ultrasonic_distance_mm IS NULL)
    ),
    CHECK (
        (stress_adc_valid = 1 AND typeof(stress_adc_raw) = 'integer'
         AND stress_adc_raw BETWEEN 0 AND 4095)
        OR (stress_adc_valid = 0 AND stress_adc_raw IS NULL)
    )
)
"""


def _is_telemetry_identity_violation(error: sqlite3.IntegrityError) -> bool:
    error_code = getattr(error, "sqlite_errorcode", None)
    if error_code is not None:
        return error_code == getattr(sqlite3, "SQLITE_CONSTRAINT_UNIQUE", 2067)
    return str(error) == (
        "UNIQUE constraint failed: "
        "sensor_telemetry.device_id, sensor_telemetry.boot_id, "
        "sensor_telemetry.sequence"
    )


def initialize_database(
    db_path: Optional[Union[str, Path]] = None,
) -> None:
    """Create telemetry storage without changing existing tables or records."""
    path = Path(db_path) if db_path is not None else DB_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    try:
        with conn:
            conn.execute(SENSOR_TELEMETRY_SCHEMA)
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_sensor_telemetry_received
                ON sensor_telemetry (received_at_utc)
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_sensor_telemetry_zone_received
                ON sensor_telemetry (zone_id, received_at_utc)
                """
            )
    finally:
        conn.close()


def insert_sensor_telemetry(
    record: Dict[str, Any],
    db_path: Optional[Union[str, Path]] = None,
) -> bool:
    """Insert a validated physical reading; return False for a duplicate."""
    path = Path(db_path) if db_path is not None else DB_PATH
    values = (
        record["device_id"],
        record["boot_id"],
        record["sequence"],
        record["zone_id"],
        record["schema_version"],
        record["device_uptime_ms"],
        record["received_at_utc"],
        record["source"],
        record["temperature_c"],
        int(record["temperature_valid"]),
        record["humidity_pct"],
        int(record["humidity_valid"]),
        record["ultrasonic_distance_mm"],
        int(record["ultrasonic_distance_valid"]),
        record["stress_adc_raw"],
        int(record["stress_adc_valid"]),
        record["raw_payload"],
    )
    statement = """
        INSERT INTO sensor_telemetry (
            device_id, boot_id, sequence, zone_id, schema_version,
            device_uptime_ms, received_at_utc, source,
            temperature_c, temperature_valid, humidity_pct, humidity_valid,
            ultrasonic_distance_mm, ultrasonic_distance_valid,
            stress_adc_raw, stress_adc_valid, raw_payload
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """
    conn = sqlite3.connect(path)
    try:
        conn.execute(statement, values)
        conn.commit()
        return True
    except sqlite3.IntegrityError as exc:
        conn.rollback()
        if not _is_telemetry_identity_violation(exc):
            raise

        existing = conn.execute(
            """
            SELECT raw_payload FROM sensor_telemetry
            WHERE device_id = ? AND boot_id = ? AND sequence = ?
            """,
            values[:3],
        ).fetchone()
        if existing and existing[0] == record["raw_payload"]:
            logger.info(
                "Ignoring duplicate telemetry from %s boot %s sequence %s",
                record["device_id"],
                record["boot_id"],
                record["sequence"],
            )
            return False
        if existing:
            raise TelemetryIdentityConflictError(
                "Telemetry identity "
                f"({record['device_id']}, {record['boot_id']}, "
                f"{record['sequence']}) was reused with a different payload"
            ) from exc
        raise
    finally:
        conn.close()


TELEMETRY_HISTORY_DEFAULT_LIMIT = 100
TELEMETRY_HISTORY_MAX_LIMIT = 1000
SENSOR_TELEMETRY_COLUMNS = (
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
)


def get_latest_sensor_telemetry(
    device_id: Optional[str] = None,
    db_path: Optional[Union[str, Path]] = None,
) -> List[Dict[str, Any]]:
    """Return the newest persisted observation for each device."""
    path = Path(db_path) if db_path is not None else DB_PATH
    columns = ", ".join(f"telemetry.{column}" for column in SENSOR_TELEMETRY_COLUMNS)
    device_filter = "WHERE device_id = ?" if device_id is not None else ""
    query = f"""
        SELECT {columns}
        FROM sensor_telemetry AS telemetry
        JOIN (
            SELECT device_id, MAX(received_at_utc) AS received_at_utc
            FROM sensor_telemetry
            {device_filter}
            GROUP BY device_id
        ) AS latest
          ON latest.device_id = telemetry.device_id
         AND latest.received_at_utc = telemetry.received_at_utc
        WHERE telemetry.id = (
            SELECT MAX(tie.id)
            FROM sensor_telemetry AS tie
            WHERE tie.device_id = telemetry.device_id
              AND tie.received_at_utc = telemetry.received_at_utc
        )
        ORDER BY telemetry.received_at_utc DESC, telemetry.id DESC
    """
    connection = sqlite3.connect(path)
    try:
        connection.row_factory = sqlite3.Row
        parameters = (device_id,) if device_id is not None else ()
        rows = connection.execute(query, parameters).fetchall()
    finally:
        connection.close()
    return [dict(row) for row in rows]


def get_sensor_telemetry_history(
    device_id: Optional[str] = None,
    zone_id: Optional[int] = None,
    start_time: Optional[str] = None,
    end_time: Optional[str] = None,
    limit: int = TELEMETRY_HISTORY_DEFAULT_LIMIT,
    db_path: Optional[Union[str, Path]] = None,
) -> List[Dict[str, Any]]:
    """Return bounded physical observations, newest first."""
    if type(limit) is not int or not 1 <= limit <= TELEMETRY_HISTORY_MAX_LIMIT:
        raise ValueError(
            "limit must be between 1 and "
            f"{TELEMETRY_HISTORY_MAX_LIMIT}"
        )

    conditions = []
    parameters = []
    if device_id is not None:
        conditions.append("device_id = ?")
        parameters.append(device_id)
    if zone_id is not None:
        conditions.append("zone_id = ?")
        parameters.append(zone_id)
    if start_time is not None:
        conditions.append("received_at_utc >= ?")
        parameters.append(start_time)
    if end_time is not None:
        conditions.append("received_at_utc <= ?")
        parameters.append(end_time)

    where_clause = f"WHERE {' AND '.join(conditions)}" if conditions else ""
    columns = ", ".join(SENSOR_TELEMETRY_COLUMNS)
    query = f"""
        SELECT {columns}
        FROM sensor_telemetry
        {where_clause}
        ORDER BY received_at_utc DESC, id DESC
        LIMIT ?
    """
    parameters.append(limit)
    path = Path(db_path) if db_path is not None else DB_PATH
    connection = sqlite3.connect(path)
    try:
        connection.row_factory = sqlite3.Row
        rows = connection.execute(query, parameters).fetchall()
    finally:
        connection.close()
    return [dict(row) for row in rows]


def load_data(strict: bool = False) -> pd.DataFrame:
    """
    Load runway data from SQLite or CSV fallback.

    In strict mode, raise DataSourceUnavailableError when no source can be read.
    A successfully read empty source remains a valid empty DataFrame.

    Returns:
        pd.DataFrame: Validated runway data
    """
    read_errors = []

    if os.path.exists(DB_PATH):
        conn = None
        try:
            conn = sqlite3.connect(DB_PATH)
            df = pd.read_sql("SELECT * FROM runway_data", conn, parse_dates=["timestamp"])
            return validate_data(df)
        except Exception as e:
            read_errors.append(("SQLite", e))
            logger.warning(f"SQLite error: {e}, falling back to CSV...")
        finally:
            if conn is not None:
                conn.close()

    if os.path.exists(CSV_PATH):
        try:
            df = pd.read_csv(CSV_PATH, parse_dates=["timestamp"])
            return validate_data(df)
        except Exception as e:
            read_errors.append(("CSV", e))
            logger.error(f"CSV error: {e}")

    if strict:
        if read_errors:
            details = "; ".join(
                f"{source} read failed: {error}" for source, error in read_errors
            )
            error = DataSourceUnavailableError(
                f"Unable to load runway data from configured sources: {details}"
            )
            raise error from read_errors[-1][1]
        raise DataSourceUnavailableError(
            "No readable runway data source found; configured SQLite and CSV "
            "paths do not exist"
        )

    logger.warning("No data source found")
    return pd.DataFrame()


def validate_data(df: pd.DataFrame) -> pd.DataFrame:
    """Normalize a copy of runway data without clipping or rewriting source values."""
    if df is None:
        return pd.DataFrame()
    normalized = df.copy()
    if normalized.empty:
        return normalized

    if "timestamp" in normalized.columns:
        normalized["timestamp"] = normalized["timestamp"].map(normalize_timestamp)
    else:
        normalized["timestamp"] = pd.NaT

    if "zone" in normalized.columns:
        normalized["zone"] = normalized["zone"].map(normalize_zone)
    else:
        normalized["zone"] = pd.Series(pd.NA, index=normalized.index, dtype="object")

    numeric_columns = (
        "rubber_mm",
        "cracks_mm",
        "water_mm",
        "stress",
        "fod_weight_g",
        "temperature_C",
        "humidity_pct",
        "rain_mm",
        "anomaly",
    )
    for column in numeric_columns:
        if column in normalized.columns:
            normalized[column] = pd.to_numeric(normalized[column], errors="coerce")

    return normalized


INDIA_LOCAL_TZ = timezone(timedelta(hours=5, minutes=30))


def normalize_timestamp(value: Any) -> Optional[pd.Timestamp]:
    """Normalize a runway event timestamp to timezone-aware UTC."""
    if value is None or value is pd.NaT:
        return None
    if isinstance(value, (bool, int, float)):
        return None
    if not isinstance(value, (str, datetime, pd.Timestamp)):
        try:
            if pd.isna(value):
                return None
        except (TypeError, ValueError):
            return None
    if isinstance(value, str) and not value.strip():
        return None
    try:
        timestamp = pd.Timestamp(value)
        if pd.isna(timestamp):
            return None
        if timestamp.tzinfo is None:
            timestamp = timestamp.tz_localize("Asia/Kolkata")
        return timestamp.tz_convert("UTC")
    except (OverflowError, OSError, TypeError, ValueError):
        return None


def normalize_as_of(as_of: Optional[Any] = None) -> pd.Timestamp:
    if as_of is None:
        as_of = datetime.now(timezone.utc)
    normalized = normalize_timestamp(as_of)
    return normalized if normalized is not None else pd.Timestamp.now(tz="UTC")


def normalize_zone(value: Any) -> Optional[int]:
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number) or number <= 0 or not number.is_integer():
        return None
    return int(number)


def coerce_finite_number(value: Any) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    try:
        if pd.isna(value):
            return None
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def is_valid_metric_value(metric: str, value: Any) -> bool:
    number = coerce_finite_number(value)
    if number is None:
        return False
    if metric == "stress":
        return 0 <= number <= 100
    if metric == "humidity_pct":
        return 0 <= number <= 100
    if metric in ("rubber_mm", "cracks_mm", "water_mm", "fod_weight_g", "rain_mm"):
        return number >= 0
    if metric == "temperature_C":
        return True
    if metric == "anomaly":
        return number in (0, 1)
    return True


def valid_metric_values(df: pd.DataFrame, metric: str) -> pd.Series:
    if df is None or df.empty or metric not in df.columns:
        return pd.Series(dtype="float64")
    values = pd.to_numeric(df[metric], errors="coerce")
    values = values.map(
        lambda value: float(value)
        if coerce_finite_number(value) is not None
        and is_valid_metric_value(metric, value)
        else float("nan")
    )
    return values.dropna()


def mean_metric(df: pd.DataFrame, metric: str) -> Optional[float]:
    values = valid_metric_values(df, metric)
    if values.empty:
        return None
    decimals = 1 if metric in ("temperature_C", "humidity_pct") else 2
    return round(float(values.mean()), decimals)


def max_metric(df: pd.DataFrame, metric: str) -> Optional[float]:
    values = valid_metric_values(df, metric)
    if values.empty:
        return None
    decimals = 1 if metric in ("temperature_C", "humidity_pct") else 2
    return round(float(values.max()), decimals)


def normalize_runway_data(df: pd.DataFrame) -> pd.DataFrame:
    return validate_data(df)


def get_base_eligible_population(df: pd.DataFrame, as_of: Optional[Any] = None) -> pd.DataFrame:
    normalized = normalize_runway_data(df)
    if normalized.empty:
        return normalized
    end = normalize_as_of(as_of)
    timestamps = normalized["timestamp"]
    valid_timestamp = timestamps.map(
        lambda value: value is not None
        and value is not pd.NaT
        and pd.notna(value)
        and value < end
    )
    valid_zone = normalized["zone"].map(
        lambda value: normalize_zone(value) is not None
    )
    eligible = normalized.loc[valid_timestamp & valid_zone].copy()
    eligible["zone"] = eligible["zone"].map(normalize_zone)
    return eligible


def get_lifetime_population(df: pd.DataFrame, as_of: Optional[Any] = None) -> pd.DataFrame:
    return get_base_eligible_population(df, as_of)


def get_operational_population(df: pd.DataFrame, as_of: Optional[Any] = None) -> pd.DataFrame:
    normalized = get_base_eligible_population(df, as_of)
    if normalized.empty:
        return normalized
    end = normalize_as_of(as_of)
    start = end - timedelta(hours=1)
    timestamps = normalized["timestamp"]
    mask = timestamps.map(lambda value: pd.notna(value) and start <= value < end)
    return normalized.loc[mask].copy()


def get_24h_population(df: pd.DataFrame, as_of: Optional[Any] = None) -> pd.DataFrame:
    normalized = get_base_eligible_population(df, as_of)
    if normalized.empty:
        return normalized
    end = normalize_as_of(as_of)
    start = end - timedelta(hours=24)
    timestamps = normalized["timestamp"]
    mask = timestamps.map(lambda value: pd.notna(value) and start <= value < end)
    return normalized.loc[mask].copy()


def get_zone_summary(df: pd.DataFrame) -> list:
    """Get deterministic per-zone summaries for eligible or already-filtered data."""
    population = normalize_runway_data(df)
    if population.empty:
        return []

    summaries = []
    for zone in sorted(
        set(
            zone
            for zone in population["zone"].map(normalize_zone).dropna()
        )
    ):
        zone_data = population.loc[
            population["zone"].map(normalize_zone) == zone
        ]

        avg_stress = mean_metric(zone_data, "stress")
        status = "no_data"
        if avg_stress is not None:
            status = "critical" if avg_stress > 85 else ("high" if avg_stress > 70 else "normal")

        summaries.append({
            "zone": int(zone),
            "avg_stress": avg_stress,
            "max_stress": max_metric(zone_data, "stress"),
            "avg_rubber": mean_metric(zone_data, "rubber_mm"),
            "max_rubber": max_metric(zone_data, "rubber_mm"),
            "avg_cracks": mean_metric(zone_data, "cracks_mm"),
            "max_cracks": max_metric(zone_data, "cracks_mm"),
            "avg_water": mean_metric(zone_data, "water_mm"),
            "max_water": max_metric(zone_data, "water_mm"),
            "avg_fod": mean_metric(zone_data, "fod_weight_g"),
            "max_fod": max_metric(zone_data, "fod_weight_g"),
            "avg_temperature": mean_metric(zone_data, "temperature_C"),
            "max_temperature": max_metric(zone_data, "temperature_C"),
            "avg_humidity": mean_metric(zone_data, "humidity_pct"),
            "max_humidity": max_metric(zone_data, "humidity_pct"),
            "flight_count": int(len(zone_data)),
            "anomaly_count": int(get_anomaly_statistics(zone_data)["anomalous_records"]),
            "status": status,
        })

    return summaries


def get_recent_flights(df: pd.DataFrame, n: int = 50) -> list:
    population = get_base_eligible_population(df)
    if population.empty:
        return []

    df_sorted = population.sort_values("timestamp", ascending=False).head(n)
    flights = []
    for _, row in df_sorted.iterrows():
        timestamp = normalize_timestamp(row["timestamp"])
        row_frame = pd.DataFrame([row])
        flight_id = row.get("flight_id")
        aircraft = row.get("aircraft")
        flights.append({
            "timestamp": timestamp.isoformat() if timestamp is not None else "",
            "flight_id": str(flight_id) if pd.notna(flight_id) and str(flight_id).strip() else None,
            "aircraft": str(aircraft) if pd.notna(aircraft) and str(aircraft).strip() else None,
            "zone": int(row["zone"]),
            "rubber_mm": mean_metric(row_frame, "rubber_mm"),
            "cracks_mm": mean_metric(row_frame, "cracks_mm"),
            "water_mm": mean_metric(row_frame, "water_mm"),
            "stress": mean_metric(row_frame, "stress"),
            "fod_weight_g": mean_metric(row_frame, "fod_weight_g"),
            "temperature_C": mean_metric(row_frame, "temperature_C"),
            "humidity_pct": mean_metric(row_frame, "humidity_pct"),
            "rain_mm": mean_metric(row_frame, "rain_mm"),
            "anomaly": int(row["anomaly"]) if is_valid_metric_value("anomaly", row.get("anomaly")) else None,
        })
    return flights


def get_flights_by_zone(df: pd.DataFrame, zone: int, n: int = 20) -> list:
    normalized_zone = normalize_zone(zone)
    if normalized_zone is None:
        return []
    population = get_base_eligible_population(df)
    df_zone = population.loc[
        population["zone"].map(normalize_zone) == normalized_zone
    ]
    return get_recent_flights(df_zone, n)


ANOMALY_THRESHOLDS = {
    "stress": 75,
    "rubber_mm": 2,
    "cracks_mm": 20,
    "fod_weight_g": 1000,
}


def classify_anomaly_record(row: Any) -> Dict[str, Any]:
    """Three-state deterministic anomaly classification."""
    values = row if isinstance(row, pd.Series) else pd.Series(row)
    valid = {
        "stress": is_valid_metric_value("stress", values.get("stress")),
        "rubber_mm": is_valid_metric_value("rubber_mm", values.get("rubber_mm")),
        "cracks_mm": is_valid_metric_value("cracks_mm", values.get("cracks_mm")),
        "fod_weight_g": is_valid_metric_value("fod_weight_g", values.get("fod_weight_g")),
    }
    reasons = []

    if valid["stress"] and coerce_finite_number(values.get("stress")) > ANOMALY_THRESHOLDS["stress"]:
        reasons.append("stress > 75")
    if valid["rubber_mm"] and coerce_finite_number(values.get("rubber_mm")) < ANOMALY_THRESHOLDS["rubber_mm"]:
        reasons.append("rubber_mm < 2")
    if valid["cracks_mm"] and coerce_finite_number(values.get("cracks_mm")) > ANOMALY_THRESHOLDS["cracks_mm"]:
        reasons.append("cracks_mm > 20")
    if valid["fod_weight_g"] and coerce_finite_number(values.get("fod_weight_g")) > ANOMALY_THRESHOLDS["fod_weight_g"]:
        reasons.append("fod_weight_g > 1000")

    if reasons:
        return {"classification": "anomalous", "reasons": reasons}
    if all(valid.values()):
        return {"classification": "normal", "reasons": []}
    return {"classification": "unknown", "reasons": []}


def get_anomaly_statistics(df: pd.DataFrame) -> Dict[str, Any]:
    population = normalize_runway_data(df)
    anomalous = 0
    normal = 0
    for _, row in population.iterrows():
        result = classify_anomaly_record(row)
        if result["classification"] == "anomalous":
            anomalous += 1
        elif result["classification"] == "normal":
            normal += 1
    classifiable = anomalous + normal
    rate = round((100 * anomalous / classifiable), 2) if classifiable else None
    return {
        "anomalous_records": anomalous,
        "normal_records": normal,
        "classifiable_records": classifiable,
        "unknown_records": int(len(population) - classifiable),
        "anomaly_rate": rate,
    }


def get_analytics_summary(df: pd.DataFrame, as_of: Optional[Any] = None) -> Dict[str, Any]:
    end = normalize_as_of(as_of)
    population = get_lifetime_population(df, end)
    if population.empty:
        return {
            "total_flights": 0,
            "total_zones": 0,
            "anomaly_count": 0,
            "anomaly_rate": None,
            "worst_zone": None,
            "worst_zone_status": None,
            "avg_stress": None,
            "max_stress": None,
            "avg_rubber": None,
            "avg_temperature": None,
            "avg_humidity": None,
            "maintenance_urgent_zones": [],
            "maintenance_inspect_zones": [],
        }

    zone_summaries = get_zone_summary(population)
    anomaly = get_anomaly_statistics(population)
    stress_candidates = [
        summary for summary in zone_summaries
        if summary["avg_stress"] is not None
    ]
    worst = None
    if stress_candidates:
        worst = min(
            stress_candidates,
            key=lambda summary: (-summary["avg_stress"], summary["zone"]),
        )

    return {
        "total_flights": int(len(population)),
        "total_zones": int(len(set(population["zone"].map(normalize_zone).dropna()))),
        "anomaly_count": int(anomaly["anomalous_records"]),
        "anomaly_rate": anomaly["anomaly_rate"],
        "worst_zone": worst["zone"] if worst is not None else None,
        "worst_zone_status": worst["status"] if worst is not None else None,
        "avg_stress": mean_metric(population, "stress"),
        "max_stress": max_metric(population, "stress"),
        "avg_rubber": mean_metric(population, "rubber_mm"),
        "avg_temperature": mean_metric(population, "temperature_C"),
        "avg_humidity": mean_metric(population, "humidity_pct"),
        "maintenance_urgent_zones": [
            summary["zone"] for summary in zone_summaries
            if summary["status"] == "critical"
        ],
        "maintenance_inspect_zones": [
            summary["zone"] for summary in zone_summaries
            if summary["status"] == "high"
        ],
    }


def get_active_alerts(
    df: pd.DataFrame,
    thresholds: dict = None,
    as_of: Optional[Any] = None,
) -> list:
    if thresholds is None:
        thresholds = {
            "stress": 85,
            "rubber_mm": 5,
            "cracks_mm": 10,
            "water_mm": 3,
            "fod_weight_g": 50,
        }
    # Alerts are derived from the operational window. Keep as_of injectable
    # for deterministic callers by accepting the optional third argument.
    end = normalize_as_of(as_of)
    population = get_operational_population(df, end)
    if population.empty:
        return []

    alerts = []
    severity_rank = {"medium": 1, "high": 2, "critical": 3}
    for _, row in population.iterrows():
        timestamp = normalize_timestamp(row["timestamp"])
        if timestamp is None:
            continue
        zone = normalize_zone(row["zone"])
        if zone is None:
            continue

        reasons = []
        severities = []
        stress = coerce_finite_number(row.get("stress"))
        rubber = coerce_finite_number(row.get("rubber_mm"))
        cracks = coerce_finite_number(row.get("cracks_mm"))
        water = coerce_finite_number(row.get("water_mm"))
        fod = coerce_finite_number(row.get("fod_weight_g"))

        if is_valid_metric_value("stress", stress) and stress > thresholds["stress"]:
            reasons.append(f"High simulated stress score ({stress:.0f}/100)")
            severities.append("critical")
        if is_valid_metric_value("rubber_mm", rubber) and rubber > thresholds["rubber_mm"]:
            reasons.append(f"Rubber buildup ({rubber:.1f}mm)")
            severities.append("high")
        if is_valid_metric_value("cracks_mm", cracks) and cracks > thresholds["cracks_mm"]:
            reasons.append(f"Surface cracks ({cracks:.1f}mm)")
            severities.append("medium")
        if is_valid_metric_value("water_mm", water) and water > thresholds["water_mm"]:
            reasons.append(f"Water accumulation ({water:.1f}mm)")
            severities.append("medium")
        if is_valid_metric_value("fod_weight_g", fod) and fod > thresholds["fod_weight_g"]:
            reasons.append(f"FOD detected ({fod:.0f}g)")
            severities.append("high")
        if is_valid_metric_value("anomaly", row.get("anomaly")) and coerce_finite_number(row.get("anomaly")) > 0:
            reasons.append("Anomaly detected")
            severities.append("medium")

        if reasons:
            severity = max(severities, key=lambda value: severity_rank[value])
            alerts.append({
                "timestamp": timestamp.isoformat(),
                "flight_id": str(row["flight_id"]) if pd.notna(row.get("flight_id")) and str(row["flight_id"]).strip() else None,
                "aircraft": str(row["aircraft"]) if pd.notna(row.get("aircraft")) and str(row["aircraft"]).strip() else None,
                "zone": zone,
                "severity": severity,
                "reasons": reasons,
                "stress": round(stress, 2) if is_valid_metric_value("stress", stress) else None,
                "rubber_mm": round(rubber, 2) if is_valid_metric_value("rubber_mm", rubber) else None,
                "cracks_mm": round(cracks, 2) if is_valid_metric_value("cracks_mm", cracks) else None,
                "water_mm": round(water, 2) if is_valid_metric_value("water_mm", water) else None,
                "fod_weight_g": round(fod, 2) if is_valid_metric_value("fod_weight_g", fod) else None,
            })

    alerts.sort(
        key=lambda alert: (
            -severity_rank[alert["severity"]],
            -pd.Timestamp(alert["timestamp"]).timestamp(),
        )
    )
    return alerts


def get_active_alerts_for_window(
    df: pd.DataFrame,
    thresholds: dict = None,
    as_of: Optional[Any] = None,
) -> list:
    end = normalize_as_of(as_of)
    return get_active_alerts(df, thresholds, as_of=end)


def get_time_series(
    df: pd.DataFrame,
    metric: str,
    zone: int = None,
    as_of: Optional[Any] = None,
) -> dict:
    supported_metrics = (
        "stress",
        "rubber_mm",
        "cracks_mm",
        "water_mm",
        "fod_weight_g",
        "temperature_C",
        "humidity_pct",
        "rain_mm",
    )
    if metric not in supported_metrics:
        return {"labels": [], "datasets": []}

    end = normalize_as_of(as_of)
    population = get_24h_population(df, end)
    if population.empty:
        return {"labels": [], "datasets": []}

    if zone is not None:
        normalized_zone = normalize_zone(zone)
        if normalized_zone is None:
            return {"labels": [], "datasets": []}
        population = population.loc[
            population["zone"].map(normalize_zone) == normalized_zone
        ]
    else:
        normalized_zone = None
    if population.empty:
        return {"labels": [], "datasets": []}

    timestamps = sorted(
        set(
            timestamp
            for timestamp in population["timestamp"].map(normalize_timestamp).dropna()
        )
    )
    labels = [timestamp.isoformat() for timestamp in timestamps]

    zones = (
        [normalized_zone]
        if normalized_zone is not None
        else sorted(set(population["zone"].map(normalize_zone).dropna()))
    )
    colors = ["#00d4ff", "#00ff88", "#ffaa00", "#ff3333", "#0099ff"]
    datasets = []
    for index, zone_id in enumerate(zones):
        zone_data = population.loc[
            population["zone"].map(normalize_zone) == zone_id
        ]
        grouped = {}
        for _, row in zone_data.iterrows():
            timestamp = normalize_timestamp(row["timestamp"])
            if timestamp is None:
                continue
            value = coerce_finite_number(row.get(metric))
            if is_valid_metric_value(metric, value):
                grouped.setdefault(timestamp, []).append(value)

        values = [
            round(sum(grouped[timestamp]) / len(grouped[timestamp]), 2)
            if timestamp in grouped
            else None
            for timestamp in timestamps
        ]
        color = colors[index % len(colors)]
        if normalized_zone is not None or len(zones) == 1:
            dataset_label = metric.replace("_", " ").title()
        else:
            dataset_label = f"Zone {int(zone_id):02d}"
        datasets.append({
            "label": dataset_label,
            "data": values,
            "borderColor": color,
            "backgroundColor": f"{color}20",
            "tension": 0.3,
        })

    return {"labels": labels, "datasets": datasets}


def get_heatmap_data(df: pd.DataFrame, as_of: Optional[Any] = None) -> dict:
    population = get_lifetime_population(df, as_of)
    if population.empty:
        return {"zones": [], "metrics": [], "data": []}

    zones = sorted(set(population["zone"].map(normalize_zone).dropna()))
    metrics = ["stress", "rubber_mm", "cracks_mm", "water_mm", "fod_weight_g"]
    data = []
    for zone in zones:
        zone_data = population.loc[
            population["zone"].map(normalize_zone) == zone
        ]
        data.append([
            mean_metric(zone_data, metric)
            for metric in metrics
        ])

    return {
        "zones": [int(zone) for zone in zones],
        "metrics": ["Stress score", "Rubber (mm)", "Cracks (mm)", "Water (mm)", "FOD (g)"],
        "data": data,
    }


# Database connection helpers for WebSocket and other async operations
from contextlib import contextmanager

@contextmanager
def get_db_connection(db_path=None):
    """Context manager for database connections."""
    if db_path is None:
        db_path = DB_PATH
    
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
    finally:
        conn.close()


def execute_query(query: str, params=None, fetch_one=False, fetch_all=False, db_path=None):
    """Execute a database query and return results."""
    if db_path is None:
        db_path = DB_PATH
    
    try:
        with get_db_connection(db_path) as conn:
            cursor = conn.cursor()
            
            if params:
                cursor.execute(query, params)
            else:
                cursor.execute(query)
            
            if fetch_one:
                return cursor.fetchone()
            elif fetch_all:
                return cursor.fetchall()
            else:
                conn.commit()
                return cursor.rowcount
    except Exception as e:
        logger.error(f"Database error: {e}")
        return None if fetch_one or fetch_all else 0
