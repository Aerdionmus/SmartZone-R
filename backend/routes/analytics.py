"""
Analytics endpoints for SmartZone-R API.
"""

from typing import List, Optional
from datetime import datetime, timezone
from fastapi import APIRouter
from models import (
    AnalyticsSummary, ZoneSummary, TimeSeriesData, HeatmapData
)
from database import (
    load_data,
    get_zone_summary,
    get_time_series,
    get_heatmap_data,
    get_lifetime_population,
    get_analytics_summary as build_analytics_summary,
)

router = APIRouter(prefix="/api/analytics", tags=["analytics"])


@router.get("/summary", response_model=AnalyticsSummary)
async def get_analytics_summary():
    """Get high-level analytics overview."""
    as_of = datetime.now(timezone.utc)
    summary = build_analytics_summary(load_data(), as_of)
    return AnalyticsSummary(**summary)


@router.get("/zones", response_model=List[ZoneSummary])
async def get_zones():
    """Get lifetime summary for all eligible zones."""
    as_of = datetime.now(timezone.utc)
    df = get_lifetime_population(load_data(), as_of)
    summaries = get_zone_summary(df)
    return [ZoneSummary(**s) for s in summaries]


@router.get("/timeseries", response_model=TimeSeriesData)
async def get_timeseries(metric: str, zone: Optional[int] = None):
    """Get time series data for a metric."""
    as_of = datetime.now(timezone.utc)
    data = get_time_series(load_data(), metric, zone, as_of)
    return TimeSeriesData(**data)


@router.get("/heatmap", response_model=HeatmapData)
async def get_heatmap():
    """Get zone × metric heatmap."""
    as_of = datetime.now(timezone.utc)
    data = get_heatmap_data(load_data(), as_of)
    return HeatmapData(**data)
