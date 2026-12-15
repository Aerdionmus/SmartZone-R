"""
WebSocket real-time updates for SmartZone-R
Broadcasts zone status, alerts, and KPIs to connected clients
"""

import asyncio
import logging
import math
from typing import Set, Optional
from datetime import datetime, timedelta, timezone
from fastapi import HTTPException, WebSocket, WebSocketDisconnect, status
import pandas as pd
from database import (
    DataSourceUnavailableError,
    get_active_alerts,
    get_zone_summary,
    load_data,
)
from routes.alerts import DEFAULT_THRESHOLDS

logger = logging.getLogger(__name__)

MAX_CONNECTIONS = 50
PUSH_INTERVAL_SECONDS = 2


class ConnectionManager:
    """Manage WebSocket connections and broadcasting"""

    def __init__(self):
        self.active_connections: Set[WebSocket] = set()
        self.broadcast_task: Optional[asyncio.Task] = None

    async def connect(self, websocket: WebSocket) -> bool:
        """Accept new WebSocket connection"""
        if len(self.active_connections) >= MAX_CONNECTIONS:
            return False

        await websocket.accept()
        self.active_connections.add(websocket)
        logger.info(f"Client connected. Total: {len(self.active_connections)}")
        return True

    async def disconnect(self, websocket: WebSocket):
        """Remove disconnected client"""
        self.active_connections.discard(websocket)
        logger.info(f"Client disconnected. Total: {len(self.active_connections)}")

    async def broadcast(self, message: dict):
        """Send message to all connected clients"""
        disconnected = set()

        for connection in self.active_connections.copy():
            try:
                await connection.send_json(message)
            except Exception as e:
                logger.warning(f"Error sending to client: {e}")
                disconnected.add(connection)
                try:
                    await connection.close(code=status.WS_1011_SERVER_ERROR)
                except Exception:
                    pass

        # Clean up disconnected clients
        for conn in disconnected:
            await self.disconnect(conn)

    async def start_broadcast(self):
        """Start periodic broadcast of zone status and KPIs"""
        while True:
            try:
                # Wait for next push interval
                await asyncio.sleep(PUSH_INTERVAL_SECONDS)

                # Skip if no connected clients
                if not self.active_connections:
                    continue

                # Fetch current data from database
                message = await self._build_live_update()

                # Broadcast to all clients
                if message:
                    await self.broadcast(message)

            except Exception as e:
                logger.error(f"Broadcast error: {e}")
                await asyncio.sleep(PUSH_INTERVAL_SECONDS)

    async def stop_broadcast(self):
        """Stop periodic broadcasts"""
        if self.broadcast_task:
            self.broadcast_task.cancel()
            try:
                await self.broadcast_task
            except asyncio.CancelledError:
                pass

    async def _build_live_update(self) -> Optional[dict]:
        """Build live update message with current zone status and KPIs"""
        try:
            data = load_data(strict=True)
            if not isinstance(data, pd.DataFrame):
                raise TypeError("Dashboard data loader did not return a DataFrame")

            alert_data = data.copy()
            alert_columns = (
                "stress",
                "rubber_mm",
                "cracks_mm",
                "water_mm",
                "fod_weight_g",
                "anomaly",
            )
            for column in alert_columns:
                if column not in alert_data:
                    alert_data[column] = float("nan")
                else:
                    alert_data[column] = pd.to_numeric(
                        alert_data[column],
                        errors="coerce",
                    )
            alerts = get_active_alerts(alert_data, DEFAULT_THRESHOLDS)
            recent_data = self._get_recent_data(data)
            usable_data = self._get_usable_data(recent_data)
            zone_summaries = get_zone_summary(usable_data)

            zones_status = {}
            for summary in zone_summaries:
                zone_id = summary["zone"]
                zone_data = usable_data[usable_data["zone"] == zone_id]
                avg_stress = self._finite_number(summary["avg_stress"])
                status_str = (
                    summary["status"].upper()
                    if avg_stress is not None
                    else "NO_DATA"
                )
                zones_status[zone_id] = {
                    "name": f"Zone {zone_id}",
                    "status": status_str,
                    "avg_stress": avg_stress,
                    "avg_rubber": self._finite_number(summary["avg_rubber"]),
                    "max_temp": self._aggregate(zone_data, "temperature_C", "max"),
                    "max_humidity": self._aggregate(zone_data, "humidity_pct", "max"),
                    "anomalies": int(summary["anomaly_count"]),
                }

            worst_zone = None
            worst_stress = None
            for zone_id, zone_data in zones_status.items():
                if (
                    zone_data["avg_stress"] is not None
                    and (worst_stress is None or zone_data["avg_stress"] > worst_stress)
                ):
                    worst_stress = zone_data["avg_stress"]
                    worst_zone = zone_data["name"]

            anomaly_values = usable_data["anomaly"]
            flight_ids = usable_data["flight_id"].replace("", pd.NA).dropna()
            return {
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "type": "live_update",
                "zones": zones_status,
                "active_alerts": len(alerts),
                "kpis": {
                    "flights": int(flight_ids.nunique()),
                    "anomalies": int((anomaly_values == 1).sum()),
                    "worst_zone": worst_zone,
                    "avg_stress": self._aggregate(usable_data, "stress", "mean"),
                    "avg_rubber": self._aggregate(usable_data, "rubber_mm", "mean"),
                    "max_stress": self._aggregate(usable_data, "stress", "max"),
                },
            }

        except DataSourceUnavailableError as e:
            logger.error(f"Error loading live update data: {e}")
            return None
        except Exception as e:
            logger.error(f"Error building live update: {e}")
            return None

    @classmethod
    def _get_recent_data(
        cls,
        data: pd.DataFrame,
        now: Optional[datetime] = None,
        local_timezone=None,
    ) -> pd.DataFrame:
        if data.empty or "timestamp" not in data.columns:
            return data.iloc[0:0].copy()

        converted = data["timestamp"].map(
            lambda value: cls._timestamp_to_utc(value, local_timezone)
        )
        timestamps = pd.to_datetime(converted, errors="coerce", utc=True)
        now_utc = pd.Timestamp(
            datetime.now(timezone.utc) if now is None else now
        )
        if now_utc.tzinfo is None:
            now_utc = now_utc.to_pydatetime().astimezone(timezone.utc)
        else:
            now_utc = now_utc.tz_convert("UTC")
        cutoff = now_utc - pd.Timedelta(hours=1)
        recent_mask = timestamps.notna() & (timestamps >= cutoff)
        recent = data.loc[recent_mask].copy()
        recent["timestamp"] = timestamps.loc[recent_mask]
        return recent

    @staticmethod
    def _timestamp_to_utc(value, local_timezone=None):
        """Normalize timestamps; naive legacy values use this process's local timezone.

        If historical data was moved between timezones, its original timezone
        cannot be recovered from a naive timestamp.
        """
        try:
            if value is None or pd.isna(value):
                return pd.NaT

            timestamp = pd.Timestamp(value)
            if pd.isna(timestamp):
                return pd.NaT
            if timestamp.tzinfo is None:
                if local_timezone is None:
                    return timestamp.to_pydatetime().astimezone(timezone.utc)
                timestamp = timestamp.tz_localize(
                    local_timezone,
                    ambiguous="NaT",
                    nonexistent="NaT",
                )
                if pd.isna(timestamp):
                    return pd.NaT
            return timestamp.tz_convert("UTC")
        except (OverflowError, OSError, TypeError, ValueError):
            return pd.NaT

    @staticmethod
    def _get_usable_data(data: pd.DataFrame) -> pd.DataFrame:
        prepared = data.copy()
        numeric_columns = (
            "zone",
            "stress",
            "rubber_mm",
            "cracks_mm",
            "water_mm",
            "fod_weight_g",
            "temperature_C",
            "humidity_pct",
            "rain_mm",
            "anomaly",
        )
        for column in numeric_columns:
            if column not in prepared:
                prepared[column] = float("nan")
            prepared[column] = pd.to_numeric(prepared[column], errors="coerce")

        for column in ("flight_id", "aircraft"):
            if column not in prepared:
                prepared[column] = ""
            else:
                prepared[column] = prepared[column].fillna("")

        valid_zone = prepared["zone"].notna() & (prepared["zone"] % 1 == 0)
        measurement_columns = numeric_columns[1:]
        has_measurement = prepared[list(measurement_columns)].notna().any(axis=1)
        usable = prepared.loc[valid_zone & has_measurement].copy()
        usable["zone"] = usable["zone"].astype(int)
        return usable

    @staticmethod
    def _finite_number(value):
        if value is None or pd.isna(value):
            return None
        number = float(value)
        return number if math.isfinite(number) else None

    @classmethod
    def _aggregate(cls, data: pd.DataFrame, column: str, operation: str):
        if column not in data:
            return None
        values = pd.to_numeric(data[column], errors="coerce").dropna()
        if values.empty:
            return None
        value = values.mean() if operation == "mean" else values.max()
        finite = cls._finite_number(value)
        return round(finite, 2) if finite is not None else None


# Global connection manager
manager = ConnectionManager()


async def websocket_endpoint(websocket: WebSocket, token: Optional[str]):
    """WebSocket endpoint with token authentication"""
    from auth import AuthToken, role_has_permission

    if not token:
        await websocket.close(
            code=status.WS_1008_POLICY_VIOLATION,
            reason="Missing token",
        )
        return

    try:
        payload = AuthToken.verify_token(token)
    except HTTPException as error:
        logger.warning("WebSocket authentication failed: %s", error.detail)
        await websocket.close(
            code=status.WS_1008_POLICY_VIOLATION,
            reason="Invalid or expired token",
        )
        return

    if not role_has_permission(payload.get("role"), "read"):
        logger.warning("WebSocket authorization failed: read permission required")
        await websocket.close(
            code=status.WS_1008_POLICY_VIOLATION,
            reason="Insufficient permission",
        )
        return

    # Accept connection
    connected = await manager.connect(websocket)
    if not connected:
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION, reason="Max connections reached")
        return

    try:
        # Keep connection alive and handle incoming messages
        while True:
            data = await websocket.receive_text()
            # Echo back or handle commands if needed
            logger.debug(f"WebSocket message: {data}")

    except WebSocketDisconnect:
        await manager.disconnect(websocket)
    except Exception as e:
        logger.error(f"WebSocket error: {e}")
        await manager.disconnect(websocket)


async def start_websocket_broadcaster():
    """Start the background broadcast task"""
    manager.broadcast_task = asyncio.create_task(manager.start_broadcast())
    logger.info("WebSocket broadcaster started")


async def stop_websocket_broadcaster():
    """Stop the background broadcast task"""
    await manager.stop_broadcast()
    logger.info("WebSocket broadcaster stopped")
