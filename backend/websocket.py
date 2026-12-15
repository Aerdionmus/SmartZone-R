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
ACCEPT_TIMEOUT_SECONDS = 5
SEND_TIMEOUT_SECONDS = 5


class ConnectionManager:
    """Manage WebSocket connections and broadcasting"""

    def __init__(self):
        self.active_connections: Set[WebSocket] = set()
        self.broadcast_task: Optional[asyncio.Task] = None
        self._connections_lock: Optional[asyncio.Lock] = None
        self._pending_connections = 0
        self._payload_failure_logged = False
        self._broadcast_failure_logged = False

    def _get_connections_lock(self) -> asyncio.Lock:
        if self._connections_lock is None:
            self._connections_lock = asyncio.Lock()
        return self._connections_lock

    async def connect(self, websocket: WebSocket) -> bool:
        """Accept new WebSocket connection"""
        async with self._get_connections_lock():
            if len(self.active_connections) + self._pending_connections >= MAX_CONNECTIONS:
                return False
            self._pending_connections += 1

        reservation_active = True
        try:
            await asyncio.wait_for(
                websocket.accept(),
                timeout=ACCEPT_TIMEOUT_SECONDS,
            )
            async with self._get_connections_lock():
                self._pending_connections -= 1
                reservation_active = False
                self.active_connections.add(websocket)
                connection_count = len(self.active_connections)
        except BaseException:
            if reservation_active:
                async with self._get_connections_lock():
                    self._pending_connections -= 1
            try:
                await asyncio.wait_for(
                    websocket.close(code=status.WS_1011_INTERNAL_ERROR),
                    timeout=SEND_TIMEOUT_SECONDS,
                )
            except Exception:
                logger.debug("Error closing failed WebSocket handshake", exc_info=True)
            raise

        logger.info("Client connected. Total: %s", connection_count)
        return True

    async def disconnect(self, websocket: WebSocket) -> bool:
        """Remove disconnected client"""
        async with self._get_connections_lock():
            was_connected = websocket in self.active_connections
            self.active_connections.discard(websocket)
            connection_count = len(self.active_connections)
        if was_connected:
            logger.info(f"Client disconnected. Total: {connection_count}")
        return was_connected

    async def broadcast(self, message: dict):
        """Send message to all connected clients"""
        async with self._get_connections_lock():
            connections = tuple(self.active_connections)

        if not connections:
            return

        await asyncio.gather(
            *(self._send_to_client(connection, message) for connection in connections)
        )

    async def _send_to_client(self, connection: WebSocket, message: dict):
        try:
            await asyncio.wait_for(
                connection.send_json(message),
                timeout=SEND_TIMEOUT_SECONDS,
            )
        except asyncio.CancelledError:
            raise
        except Exception as error:
            logger.warning("Error sending to WebSocket client: %s", error)
            if await self.disconnect(connection):
                try:
                    await asyncio.wait_for(
                        connection.close(code=status.WS_1011_INTERNAL_ERROR),
                        timeout=SEND_TIMEOUT_SECONDS,
                    )
                except Exception:
                    logger.debug("Error closing failed WebSocket client", exc_info=True)

    async def _has_connections(self) -> bool:
        async with self._get_connections_lock():
            return bool(self.active_connections)

    async def start_broadcast(self):
        """Start periodic broadcast of zone status and KPIs"""
        while True:
            await asyncio.sleep(PUSH_INTERVAL_SECONDS)
            if not await self._has_connections():
                continue

            try:
                message = await self._build_live_update()
                if message:
                    await self.broadcast(message)
                self._broadcast_failure_logged = False
            except asyncio.CancelledError:
                raise
            except Exception:
                if not self._broadcast_failure_logged:
                    logger.exception("Broadcast cycle failed")
                    self._broadcast_failure_logged = True
                await asyncio.sleep(PUSH_INTERVAL_SECONDS)

    def start_broadcast_task(self) -> asyncio.Task:
        """Start one broadcast task, reusing an active task if present."""
        if self.broadcast_task is None or self.broadcast_task.done():
            self.broadcast_task = asyncio.create_task(
                self.start_broadcast(),
                name="websocket-broadcaster",
            )
            logger.info("WebSocket broadcaster started")
        return self.broadcast_task

    async def stop_broadcast(self):
        """Cancel and await periodic broadcasts; safe to call repeatedly."""
        task = self.broadcast_task
        if task is None:
            return

        try:
            if not task.done():
                task.cancel()
            result, = await asyncio.gather(task, return_exceptions=True)
            if isinstance(result, BaseException) and not isinstance(
                result, asyncio.CancelledError
            ):
                raise result
        finally:
            if self.broadcast_task is task:
                self.broadcast_task = None

    async def _build_live_update(self) -> Optional[dict]:
        """Build a live update without blocking the async event loop."""
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(None, self._build_live_update_sync)

    def _build_live_update_sync(self) -> Optional[dict]:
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
            payload = {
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
            self._payload_failure_logged = False
            return payload

        except DataSourceUnavailableError as e:
            self._log_payload_failure("Error loading live update data: %s", e)
            return None
        except Exception as e:
            self._log_payload_failure("Error building live update: %s", e)
            return None

    def _log_payload_failure(self, message: str, error: Exception):
        if not self._payload_failure_logged:
            logger.error(message, error)
            self._payload_failure_logged = True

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
        while True:
            data = await websocket.receive_text()
            logger.debug(f"WebSocket message: {data}")
    except WebSocketDisconnect:
        pass
    except Exception as e:
        logger.error(f"WebSocket error: {e}")
    finally:
        await manager.disconnect(websocket)


async def start_websocket_broadcaster():
    """Start the background broadcast task"""
    manager.start_broadcast_task()


async def stop_websocket_broadcaster():
    """Stop the background broadcast task"""
    await manager.stop_broadcast()
    logger.info("WebSocket broadcaster stopped")
