"""
Database module for SmartZone-R.
Handles data loading from SQLite/CSV and data validation.
"""

import sqlite3
import pandas as pd
import logging
import os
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
    """
    Validate and clean runway data.
    
    Args:
        df (pd.DataFrame): Raw data
    
    Returns:
        pd.DataFrame: Cleaned data
    """
    if df is None or df.empty:
        return df
    
    df = df.copy()
    
    # Valid ranges
    ranges = {
        "rubber_mm": (0, 20),
        "cracks_mm": (0, 50),
        "water_mm": (0, 200),
        "stress": (0, 1000),
        "fod_weight_g": (0, 5000),
        "temperature_C": (-10, 60),
        "humidity_pct": (0, 100),
        "rain_mm": (0, 500),
    }
    
    # Drop nulls
    df = df.dropna(subset=["timestamp"])
    
    # Clip numeric columns
    for col, (min_val, max_val) in ranges.items():
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")
            df[col] = df[col].clip(min_val, max_val)
    
    return df


def get_zone_summary(df: pd.DataFrame) -> list:
    """
    Get per-zone aggregated metrics.
    
    Args:
        df (pd.DataFrame): Flight data
    
    Returns:
        list: List of dicts with zone summary
    """
    if df.empty:
        return []
    
    summaries = []
    for zone in sorted(df["zone"].unique()):
        zone_data = df[df["zone"] == zone]
        
        status = "normal"
        avg_stress = zone_data["stress"].mean()
        if avg_stress > 85:
            status = "critical"
        elif avg_stress > 70:
            status = "high"
        
        summaries.append({
            "zone": int(zone),
            "avg_stress": round(float(avg_stress), 2),
            "max_stress": round(float(zone_data["stress"].max()), 2),
            "avg_rubber": round(float(zone_data["rubber_mm"].mean()), 2),
            "avg_cracks": round(float(zone_data["cracks_mm"].mean()), 2),
            "avg_water": round(float(zone_data["water_mm"].mean()), 2),
            "avg_fod": round(float(zone_data["fod_weight_g"].mean()), 2),
            "flight_count": int(len(zone_data)),
            "anomaly_count": int(zone_data["anomaly"].sum()),
            "status": status
        })
    
    return summaries


def get_recent_flights(df: pd.DataFrame, n: int = 50) -> list:
    """
    Get most recent flight records.
    
    Args:
        df (pd.DataFrame): Flight data
        n (int): Number of flights
    
    Returns:
        list: Recent flight dicts
    """
    if df.empty:
        return []
    
    df_sorted = df.sort_values("timestamp", ascending=False).head(n)
    
    flights = []
    for _, row in df_sorted.iterrows():
        flights.append({
            "timestamp": row["timestamp"].isoformat() if pd.notna(row["timestamp"]) else "",
            "flight_id": str(row["flight_id"]),
            "aircraft": str(row["aircraft"]),
            "zone": int(row["zone"]),
            "rubber_mm": round(float(row["rubber_mm"]), 2),
            "cracks_mm": round(float(row["cracks_mm"]), 2),
            "water_mm": round(float(row["water_mm"]), 2),
            "stress": round(float(row["stress"]), 2),
            "fod_weight_g": round(float(row["fod_weight_g"]), 2),
            "temperature_C": round(float(row["temperature_C"]), 1),
            "humidity_pct": round(float(row["humidity_pct"]), 1),
            "rain_mm": round(float(row["rain_mm"]), 2),
            "anomaly": int(row["anomaly"])
        })
    
    return flights


def get_flights_by_zone(df: pd.DataFrame, zone: int, n: int = 20) -> list:
    """
    Get recent flights for a specific zone.
    
    Args:
        df (pd.DataFrame): Flight data
        zone (int): Zone number
        n (int): Number of flights
    
    Returns:
        list: Flight dicts for that zone
    """
    if df.empty:
        return []
    
    df_zone = df[df["zone"] == zone].sort_values("timestamp", ascending=False).head(n)
    return get_recent_flights(df_zone, n)


def get_active_alerts(df: pd.DataFrame, thresholds: dict = None) -> list:
    """
    Get records that trigger alerts based on thresholds.
    
    Args:
        df (pd.DataFrame): Flight data
        thresholds (dict): Threshold values
    
    Returns:
        list: Alert records
    """
    if df.empty:
        return []
    
    if thresholds is None:
        thresholds = {
            "stress": 85,
            "rubber_mm": 5,
            "cracks_mm": 10,
            "water_mm": 3,
            "fod_weight_g": 50
        }
    
    alerts = []
    
    for _, row in df.iterrows():
        reasons = []
        severity = "normal"
        
        if row["stress"] > thresholds["stress"]:
            reasons.append(f"High stress ({row['stress']:.0f}%)")
            severity = "critical"
        
        if row["rubber_mm"] > thresholds["rubber_mm"]:
            reasons.append(f"Rubber buildup ({row['rubber_mm']:.1f}mm)")
            if severity != "critical":
                severity = "high"
        
        if row["cracks_mm"] > thresholds["cracks_mm"]:
            reasons.append(f"Surface cracks ({row['cracks_mm']:.1f}mm)")
            if severity == "normal":
                severity = "medium"
        
        if row["water_mm"] > thresholds["water_mm"]:
            reasons.append(f"Water accumulation ({row['water_mm']:.1f}mm)")
            if severity == "normal":
                severity = "medium"
        
        if row["fod_weight_g"] > thresholds["fod_weight_g"]:
            reasons.append(f"FOD detected ({row['fod_weight_g']:.0f}g)")
            if severity == "normal":
                severity = "high"
        
        if row["anomaly"] > 0:
            reasons.append("Anomaly detected")
            if severity == "normal":
                severity = "medium"
        
        if reasons:
            alerts.append({
                "timestamp": row["timestamp"].isoformat() if pd.notna(row["timestamp"]) else "",
                "flight_id": str(row["flight_id"]),
                "aircraft": str(row["aircraft"]),
                "zone": int(row["zone"]),
                "severity": severity,
                "reasons": reasons,
                "stress": round(float(row["stress"]), 2),
                "rubber_mm": round(float(row["rubber_mm"]), 2),
                "cracks_mm": round(float(row["cracks_mm"]), 2),
                "water_mm": round(float(row["water_mm"]), 2),  
                "fod_weight_g": round(float(row["fod_weight_g"]), 2)
            })
    
    return sorted(alerts, key=lambda x: {
        "critical": 0,
        "high": 1,
        "medium": 2,
        "normal": 3
    }.get(x["severity"], 4), reverse=True)


def get_time_series(df: pd.DataFrame, metric: str, zone: int = None) -> dict:
    """
    Get time series data for a metric.
    
    Args:
        df (pd.DataFrame): Flight data
        metric (str): Metric name (stress, rubber_mm, etc.)
        zone (int): Filter by zone (optional)
    
    Returns:
        dict: Time series with labels and datasets
    """
    if df.empty or metric not in df.columns:
        return {"labels": [], "datasets": []}
    
    if zone is not None:
        df_filtered = df[df["zone"] == zone]
    else:
        df_filtered = df
    
    df_sorted = df_filtered.sort_values("timestamp")
    
    # For multiple zones, group by zone
    if zone is None and len(df_filtered["zone"].unique()) > 1:
        datasets = []
        colors = ["#00d4ff", "#00ff88", "#ffaa00", "#ff3333", "#0099ff"]
        
        for i, z in enumerate(sorted(df_filtered["zone"].unique())):
            z_data = df_sorted[df_sorted["zone"] == z]
            datasets.append({
                "label": f"Zone {int(z):02d}",
                "data": z_data[metric].tolist(),
                "borderColor": colors[i % len(colors)],
                "backgroundColor": f"{colors[i % len(colors)]}20",
                "tension": 0.3
            })
        
        return {
            "labels": [t.isoformat() for t in df_sorted["timestamp"].unique()],
            "datasets": datasets
        }
    else:
        return {
            "labels": [t.isoformat() for t in df_sorted["timestamp"]],
            "datasets": [{
                "label": metric.replace("_", " ").title(),
                "data": df_sorted[metric].tolist(),
                "borderColor": "#00d4ff",
                "backgroundColor": "#00d4ff40",
                "tension": 0.3
            }]
        }


def get_heatmap_data(df: pd.DataFrame) -> dict:
    """
    Get zone × metric heatmap data.
    
    Args:
        df (pd.DataFrame): Flight data
    
    Returns:
        dict: Heatmap matrix
    """
    if df.empty:
        return {"zones": [], "metrics": [], "data": []}
    
    zones = sorted(df["zone"].unique())
    metrics = ["stress", "rubber_mm", "cracks_mm", "water_mm", "fod_weight_g"]
    
    # Normalize metrics to 0-100 risk scale
    risk_map = {
        "stress": (0, 100),
        "rubber_mm": (0, 20),
        "cracks_mm": (0, 50),
        "water_mm": (0, 20),
        "fod_weight_g": (0, 500)
    }
    
    data = []
    for zone in zones:
        zone_data = df[df["zone"] == zone]
        row = []
        for metric in metrics:
            avg_val = zone_data[metric].mean()
            min_val, max_val = risk_map[metric]
            risk_pct = min(100, max(0, (avg_val / max_val) * 100))
            row.append(round(risk_pct, 1))
        data.append(row)
    
    return {
        "zones": [int(z) for z in zones],
        "metrics": ["Stress %", "Rubber mm", "Cracks mm", "Water mm", "FOD g"],
        "data": data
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
