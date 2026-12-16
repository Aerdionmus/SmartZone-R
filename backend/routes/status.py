"""
Status endpoints for SmartZone-R API.
"""

import os
from datetime import datetime, timezone
from fastapi import APIRouter
from models import SystemStatus
from database import (
    load_data,
    get_active_alerts,
    get_lifetime_population,
    normalize_zone,
)

router = APIRouter(prefix="/api/status", tags=["status"])

START_TIME = datetime.now()


@router.get("", response_model=SystemStatus)
async def get_status():
    """Get system health and statistics."""
    as_of = datetime.now(timezone.utc)
    loaded = load_data()
    df = get_lifetime_population(loaded, as_of)
    
    db_path = os.getenv("DB_PATH", "../software/data/smartzone_r.db")
    csv_path = os.getenv("CSV_PATH", "../software/data/runway_data.csv")
    
    if not os.path.isabs(db_path):
        db_path = os.path.join(os.path.dirname(__file__), "..", db_path)
    if not os.path.isabs(csv_path):
        csv_path = os.path.join(os.path.dirname(__file__), "..", csv_path)
    
    db_connected = os.path.exists(db_path)
    csv_connected = os.path.exists(csv_path)
    
    last_update = ""
    if not df.empty and "timestamp" in df.columns:
        timestamps = df["timestamp"].dropna()
        if not timestamps.empty:
            last_update = timestamps.max().isoformat()

    total_zones = int(len(set(df["zone"].map(normalize_zone).dropna()))) if not df.empty else 0
    total_flights = len(df)

    alerts = get_active_alerts(loaded, as_of=as_of)
    active_alerts = len(alerts)
    
    uptime = (datetime.now() - START_TIME).total_seconds()
    airport_code = os.getenv("AIRPORT_CODE", "MAA")
    
    return SystemStatus(
        db_connected=db_connected,
        csv_connected=csv_connected,
        last_update=last_update,
        total_zones=total_zones,
        total_flights=total_flights,
        active_alerts=active_alerts,
        uptime_seconds=uptime,
        airport_code=airport_code
    )
