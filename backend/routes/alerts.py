"""
Alert endpoints for SmartZone-R API.
"""

from datetime import datetime, timezone
from typing import List
from fastapi import APIRouter
from models import AlertRecord, AlertSummary
from database import (
    load_data,
    get_active_alerts,
    get_operational_population,
    normalize_zone,
)

router = APIRouter(prefix="/api/alerts", tags=["alerts"])

# Default thresholds
DEFAULT_THRESHOLDS = {
    "stress": 85,
    "rubber_mm": 5,
    "cracks_mm": 10,
    "water_mm": 3,
    "fod_weight_g": 50
}


@router.get("", response_model=List[AlertRecord])
async def get_alerts(severity: str = None):
    """Get alerts, optionally filtered by severity."""
    as_of = datetime.now(timezone.utc)
    alerts = get_active_alerts(load_data(), DEFAULT_THRESHOLDS, as_of)
    
    if severity:
        alerts = [a for a in alerts if a["severity"] == severity]
    
    return alerts


@router.get("/critical", response_model=List[AlertRecord])
async def get_critical_alerts():
    """Get only critical severity alerts."""
    as_of = datetime.now(timezone.utc)
    alerts = get_active_alerts(load_data(), DEFAULT_THRESHOLDS, as_of)
    return [a for a in alerts if a["severity"] == "critical"]


@router.get("/summary", response_model=AlertSummary)
async def get_alerts_summary():
    """Get count of alerts by severity."""
    as_of = datetime.now(timezone.utc)
    alerts = get_active_alerts(load_data(), DEFAULT_THRESHOLDS, as_of)
    
    critical_count = len([a for a in alerts if a["severity"] == "critical"])
    high_count = len([a for a in alerts if a["severity"] == "high"])
    medium_count = len([a for a in alerts if a["severity"] == "medium"])
    normal_count = len([a for a in alerts if a["severity"] == "normal"])
    
    return AlertSummary(
        critical=critical_count,
        high=high_count,
        medium=medium_count,
        normal=normal_count,
        total=len(alerts)
    )


@router.get("/zones", response_model=dict)
async def get_alerts_by_zone():
    """Get alert count per zone."""
    as_of = datetime.now(timezone.utc)
    df = get_operational_population(load_data(), as_of)
    alerts = get_active_alerts(df, DEFAULT_THRESHOLDS, as_of)

    zone_counts = {}
    zones = sorted(set(df["zone"].map(normalize_zone).dropna()))
    for zone in zones:
        zone_alerts = [a for a in alerts if a["zone"] == zone]
        zone_counts[int(zone)] = len(zone_alerts)
    
    return zone_counts
