"""
Pydantic data models for SmartZone-R API.
"""

from pydantic import BaseModel
from typing import List, Optional
from datetime import datetime


class FlightRecord(BaseModel):
    """Single flight record."""
    timestamp: str
    flight_id: Optional[str]
    aircraft: Optional[str]
    zone: int
    rubber_mm: Optional[float]
    cracks_mm: Optional[float]
    water_mm: Optional[float]
    stress: Optional[float]
    fod_weight_g: Optional[float]
    temperature_C: Optional[float]
    humidity_pct: Optional[float]
    rain_mm: Optional[float]
    anomaly: Optional[int]


class ZoneSummary(BaseModel):
    """Summary statistics for a runway zone."""
    zone: int
    avg_stress: Optional[float]
    max_stress: Optional[float]
    avg_rubber: Optional[float]
    max_rubber: Optional[float] = None
    avg_cracks: Optional[float]
    max_cracks: Optional[float] = None
    avg_water: Optional[float]
    max_water: Optional[float] = None
    avg_fod: Optional[float]
    max_fod: Optional[float] = None
    avg_temperature: Optional[float] = None
    max_temperature: Optional[float] = None
    avg_humidity: Optional[float] = None
    max_humidity: Optional[float] = None
    flight_count: int
    anomaly_count: int
    status: str  # "normal", "high", "critical", "no_data"


class AlertRecord(BaseModel):
    """An alert triggered by thresholds."""
    timestamp: str
    flight_id: Optional[str]
    aircraft: Optional[str]
    zone: int
    severity: str  # "normal", "medium", "high", "critical"
    reasons: List[str]
    stress: Optional[float]
    rubber_mm: Optional[float]
    cracks_mm: Optional[float]
    water_mm: Optional[float]
    fod_weight_g: Optional[float]


class AlertSummary(BaseModel):
    """Count of alerts by severity."""
    critical: int
    high: int
    medium: int
    normal: int
    total: int


class SystemStatus(BaseModel):
    """Overall system health status."""
    db_connected: bool
    csv_connected: bool
    last_update: str
    total_zones: int
    total_flights: int
    active_alerts: int
    uptime_seconds: float
    airport_code: str = "MAA"


class AnalyticsSummary(BaseModel):
    """High-level analytics overview."""
    total_flights: int
    total_zones: int = 0
    anomaly_count: int = 0
    anomaly_rate: Optional[float]
    max_stress: Optional[float] = None
    worst_zone: Optional[int]
    worst_zone_status: Optional[str]
    avg_stress: Optional[float]
    avg_rubber: Optional[float]
    avg_temperature: Optional[float]
    avg_humidity: Optional[float]
    maintenance_urgent_zones: List[int]
    maintenance_inspect_zones: List[int]


class TimeSeriesData(BaseModel):
    """Time series data for charting."""
    labels: List[str]
    datasets: List[dict]


class HeatmapData(BaseModel):
    """Zone × Metric heatmap."""
    zones: List[int]
    metrics: List[str]
    data: List[List[Optional[float]]]
