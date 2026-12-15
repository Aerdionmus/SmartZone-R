"""Read-only API for physical ESP32 telemetry."""

from datetime import datetime, timezone
from typing import Any, Dict, List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from auth import require_permission
from config import PHYSICAL_TELEMETRY_STALE_SECONDS
from database import (
    TELEMETRY_HISTORY_DEFAULT_LIMIT,
    TELEMETRY_HISTORY_MAX_LIMIT,
    get_latest_sensor_telemetry,
    get_sensor_telemetry_history,
)
from serial_listener import get_listener_status

router = APIRouter(
    prefix="/api/hardware/telemetry",
    tags=["physical telemetry"],
    dependencies=[Depends(require_permission("hardware_read"))],
)

FreshnessState = Literal[
    "CONNECTED_AND_RECEIVING",
    "CONNECTED_BUT_STALE",
    "DISCONNECTED",
    "NO_DATA",
]


class PhysicalTelemetryReading(BaseModel):
    device_id: str
    reported_zone_id: int
    boot_id: str
    sequence: int
    schema_version: int
    device_uptime_ms: int
    received_at_utc: str
    source: str
    temperature_c: Optional[float]
    temperature_valid: bool
    humidity_pct: Optional[float]
    humidity_valid: bool
    ultrasonic_distance_mm: Optional[float]
    ultrasonic_distance_valid: bool
    stress_adc_raw: Optional[int]
    stress_adc_valid: bool


class LatestTelemetryResponse(BaseModel):
    items: List[PhysicalTelemetryReading]
    count: int


class TelemetryHistoryResponse(BaseModel):
    items: List[PhysicalTelemetryReading]
    count: int
    limit: int


class ListenerStatus(BaseModel):
    running: bool
    connected: bool
    port: Optional[str]


class DeviceTelemetryStatus(BaseModel):
    device_id: str
    reported_zone_id: int
    last_received_at_utc: str
    freshness_state: FreshnessState
    temperature_valid: bool
    humidity_valid: bool
    ultrasonic_distance_valid: bool
    stress_adc_valid: bool


class TelemetryStatusResponse(BaseModel):
    listener: ListenerStatus
    freshness_threshold_seconds: int
    freshness_state: FreshnessState
    devices: List[DeviceTelemetryStatus]


def _validate_device_id(device_id: Optional[str]) -> None:
    if device_id is not None and not device_id.strip():
        raise HTTPException(status_code=422, detail="device_id must not be blank")


def _to_utc_query_value(value: Optional[datetime], name: str) -> Optional[str]:
    if value is None:
        return None
    if value.tzinfo is None or value.utcoffset() is None:
        raise HTTPException(
            status_code=422,
            detail=f"{name} must include a timezone",
        )
    return value.astimezone(timezone.utc).isoformat(
        timespec="milliseconds"
    ).replace("+00:00", "Z")


def _reading_model(row: Dict[str, Any]) -> PhysicalTelemetryReading:
    return PhysicalTelemetryReading(
        device_id=row["device_id"],
        reported_zone_id=row["zone_id"],
        boot_id=row["boot_id"],
        sequence=row["sequence"],
        schema_version=row["schema_version"],
        device_uptime_ms=row["device_uptime_ms"],
        received_at_utc=row["received_at_utc"],
        source=row["source"],
        temperature_c=row["temperature_c"],
        temperature_valid=bool(row["temperature_valid"]),
        humidity_pct=row["humidity_pct"],
        humidity_valid=bool(row["humidity_valid"]),
        ultrasonic_distance_mm=row["ultrasonic_distance_mm"],
        ultrasonic_distance_valid=bool(row["ultrasonic_distance_valid"]),
        stress_adc_raw=row["stress_adc_raw"],
        stress_adc_valid=bool(row["stress_adc_valid"]),
    )


def _freshness_state(
    listener_connected: bool,
    received_at_utc: str,
    now: datetime,
) -> FreshnessState:
    if not listener_connected:
        return "DISCONNECTED"

    try:
        received_at = datetime.fromisoformat(
            received_at_utc.replace("Z", "+00:00")
        )
    except ValueError as exc:
        raise ValueError("Stored received_at_utc is not a valid ISO timestamp") from exc

    if received_at.tzinfo is None or received_at.utcoffset() is None:
        raise ValueError("Stored received_at_utc must include a timezone")
    age_seconds = (
        now.astimezone(timezone.utc)
        - received_at.astimezone(timezone.utc)
    ).total_seconds()
    # Future timestamps may signal a clock discontinuity or invalid persisted data.
    if 0 <= age_seconds <= PHYSICAL_TELEMETRY_STALE_SECONDS:
        return "CONNECTED_AND_RECEIVING"
    return "CONNECTED_BUT_STALE"


@router.get("/latest", response_model=LatestTelemetryResponse)
def latest_physical_telemetry(
    device_id: Optional[str] = Query(None, min_length=1, max_length=128),
):
    """Return the latest persisted observation per device."""
    _validate_device_id(device_id)
    rows = get_latest_sensor_telemetry(device_id=device_id)
    items = [_reading_model(row) for row in rows]
    return LatestTelemetryResponse(items=items, count=len(items))


@router.get("/history", response_model=TelemetryHistoryResponse)
def physical_telemetry_history(
    device_id: Optional[str] = Query(None, min_length=1, max_length=128),
    zone_id: Optional[int] = Query(None, ge=1),
    start_time: Optional[datetime] = None,
    end_time: Optional[datetime] = None,
    limit: int = Query(
        TELEMETRY_HISTORY_DEFAULT_LIMIT,
        ge=1,
        le=TELEMETRY_HISTORY_MAX_LIMIT,
    ),
):
    """Return bounded physical telemetry history, newest first."""
    _validate_device_id(device_id)
    start_value = _to_utc_query_value(start_time, "start_time")
    end_value = _to_utc_query_value(end_time, "end_time")
    if start_time is not None and end_time is not None and start_time > end_time:
        raise HTTPException(
            status_code=422,
            detail="start_time must be at or before end_time",
        )

    rows = get_sensor_telemetry_history(
        device_id=device_id,
        zone_id=zone_id,
        start_time=start_value,
        end_time=end_value,
        limit=limit,
    )
    items = [_reading_model(row) for row in rows]
    return TelemetryHistoryResponse(items=items, count=len(items), limit=limit)


@router.get("/status", response_model=TelemetryStatusResponse)
def physical_telemetry_status():
    """Report listener state and persisted per-device freshness."""
    listener_info = get_listener_status()
    listener = ListenerStatus(
        running=bool(listener_info.get("running", False)),
        connected=bool(listener_info["connected"]),
        port=listener_info.get("port"),
    )
    rows = get_latest_sensor_telemetry()
    now = datetime.now(timezone.utc)
    devices = [
        DeviceTelemetryStatus(
            device_id=row["device_id"],
            reported_zone_id=row["zone_id"],
            last_received_at_utc=row["received_at_utc"],
            freshness_state=_freshness_state(
                listener.connected,
                row["received_at_utc"],
                now,
            ),
            temperature_valid=bool(row["temperature_valid"]),
            humidity_valid=bool(row["humidity_valid"]),
            ultrasonic_distance_valid=bool(row["ultrasonic_distance_valid"]),
            stress_adc_valid=bool(row["stress_adc_valid"]),
        )
        for row in rows
    ]

    if not devices:
        freshness_state: FreshnessState = "NO_DATA"
    elif not listener.connected:
        freshness_state = "DISCONNECTED"
    elif any(
        device.freshness_state == "CONNECTED_BUT_STALE"
        for device in devices
    ):
        freshness_state = "CONNECTED_BUT_STALE"
    else:
        freshness_state = "CONNECTED_AND_RECEIVING"

    return TelemetryStatusResponse(
        listener=listener,
        freshness_threshold_seconds=PHYSICAL_TELEMETRY_STALE_SECONDS,
        freshness_state=freshness_state,
        devices=devices,
    )
