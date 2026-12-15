import asyncio
import importlib
import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

import pandas as pd
import pytest


PROJECT_ROOT = os.path.dirname(os.path.dirname(__file__))
TEST_ENVIRONMENT = {
    "JWT_SECRET": "rbac-test-secret-key-that-is-at-least-32-chars",
    "ADMIN_PASSWORD": "rbac-admin-test-password",
    "MAINTENANCE_PASSWORD": "rbac-maintenance-test-password",
    "VIEWER_PASSWORD": "rbac-viewer-test-password",
}

READ_ENDPOINTS = [
    "/api/auth/me",
    "/api/status",
    "/api/flights",
    "/api/flights/zone/1",
    "/api/flights/latest",
    "/api/analytics/summary",
    "/api/analytics/zones",
    "/api/analytics/timeseries?metric=stress",
    "/api/analytics/heatmap",
    "/api/alerts",
    "/api/alerts/critical",
    "/api/alerts/summary",
    "/api/alerts/zones",
]

PROTECTED_GET_ENDPOINTS = READ_ENDPOINTS + ["/api/hardware/status"]
HARDWARE_TELEMETRY_ENDPOINTS = [
    "/api/hardware/telemetry/latest",
    "/api/hardware/telemetry/history",
    "/api/hardware/telemetry/status",
]
PROTECTED_GET_ENDPOINTS += HARDWARE_TELEMETRY_ENDPOINTS


@pytest.fixture
def rbac_app(monkeypatch, tmp_path):
    monkeypatch.setenv("JWT_SECRET", TEST_ENVIRONMENT["JWT_SECRET"])
    monkeypatch.setenv("ADMIN_PASSWORD", TEST_ENVIRONMENT["ADMIN_PASSWORD"])
    monkeypatch.setenv(
        "MAINTENANCE_PASSWORD", TEST_ENVIRONMENT["MAINTENANCE_PASSWORD"]
    )
    monkeypatch.setenv("VIEWER_PASSWORD", TEST_ENVIRONMENT["VIEWER_PASSWORD"])

    main = importlib.import_module("backend.main")
    database = importlib.import_module("database")
    telemetry_db = tmp_path / "hardware-telemetry.sqlite3"
    database.initialize_database(telemetry_db)
    monkeypatch.setattr(database, "DB_PATH", telemetry_db)
    dataframe = pd.DataFrame({"zone": pd.Series(dtype=int)})

    for route_module in (main.status, main.flights, main.analytics, main.alerts):
        monkeypatch.setattr(route_module, "load_data", lambda: dataframe)

    monkeypatch.setattr(main.status, "get_active_alerts", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(main.flights, "get_recent_flights", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(main.flights, "get_flights_by_zone", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(main.analytics, "get_zone_summary", lambda *_args: [])
    monkeypatch.setattr(
        main.analytics,
        "get_time_series",
        lambda *_args, **_kwargs: {"labels": [], "datasets": []},
    )
    monkeypatch.setattr(
        main.analytics,
        "get_heatmap_data",
        lambda *_args: {"zones": [], "metrics": [], "data": []},
    )
    monkeypatch.setattr(main.alerts, "get_active_alerts", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(
        main,
        "get_listener_status",
        lambda: {
            "connected": False,
            "port": None,
            "last_reading": None,
            "total_inserted": 0,
        },
    )
    monkeypatch.setattr(
        main.hardware,
        "get_listener_status",
        lambda: {
            "running": True,
            "connected": True,
            "port": "mock-port",
            "last_reading": None,
            "total_inserted": 0,
        },
    )

    return main


def asgi_request(main_module, method, url, token=None, body=None, extra_headers=None):
    parsed_url = urlsplit(url)
    headers = [(b"host", b"testserver")]
    if token is not None:
        headers.append((b"authorization", f"Bearer {token}".encode()))
    if body is not None:
        headers.append((b"content-type", b"application/json"))
    for name, value in (extra_headers or {}).items():
        headers.append((name.lower().encode(), value.encode()))

    request_body = b"" if body is None else json.dumps(body).encode()
    request_sent = False
    response_messages = []

    async def receive():
        nonlocal request_sent
        if request_sent:
            return {"type": "http.disconnect"}
        request_sent = True
        return {
            "type": "http.request",
            "body": request_body,
            "more_body": False,
        }

    async def send(message):
        response_messages.append(message)

    scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.3"},
        "http_version": "1.1",
        "method": method,
        "scheme": "http",
        "path": parsed_url.path,
        "raw_path": parsed_url.path.encode(),
        "query_string": parsed_url.query.encode(),
        "root_path": "",
        "headers": headers,
        "client": ("127.0.0.1", 12345),
        "server": ("testserver", 80),
    }

    async def invoke():
        await main_module.app(scope, receive, send)

    asyncio.run(invoke())

    response_start = next(
        message for message in response_messages if message["type"] == "http.response.start"
    )
    response_body = b"".join(
        message.get("body", b"")
        for message in response_messages
        if message["type"] == "http.response.body"
    )
    return response_start["status"], json.loads(response_body) if response_body else None


def make_token(main, role):
    return main.AuthToken.create_token(f"{role}-test-user", role)


def insert_physical_reading(
    device_id,
    boot_id,
    sequence,
    zone_id,
    received_at_utc,
    invalid_temperature=False,
):
    database = importlib.import_module("database")
    serial_listener = importlib.import_module("serial_listener")
    payload = {
        "schema_version": 1,
        "device_id": device_id,
        "boot_id": boot_id,
        "sequence": sequence,
        "zone_id": zone_id,
        "device_uptime_ms": sequence * 10000,
        "source": "physical",
        "measurements": {
            "temperature_c": {"value": 28.4, "valid": True},
            "humidity_pct": {"value": 65.2, "valid": True},
            "ultrasonic_distance_mm": {"value": 42.5, "valid": True},
            "stress_adc_raw": {"value": 0, "valid": True},
        },
    }
    if invalid_temperature:
        payload["measurements"]["temperature_c"] = {
            "value": None,
            "valid": False,
        }
    record = serial_listener.parse_telemetry(
        json.dumps(payload),
        received_at_utc=received_at_utc,
    )
    database.insert_sensor_telemetry(record)
    return record


def test_role_permission_mapping_matches_approved_policy(rbac_app):
    auth = importlib.import_module("auth")

    assert {role: set(permissions) for role, permissions in auth.ROLES.items()} == {
        "admin": {"read", "write", "download", "configure", "hardware_read"},
        "maintenance": {"read", "download", "hardware_read"},
        "viewer": {"read"},
    }


@pytest.mark.parametrize("role", ["admin", "maintenance", "viewer"])
@pytest.mark.parametrize("path", READ_ENDPOINTS)
def test_all_roles_can_access_general_read_endpoints(rbac_app, role, path):
    response_status, _ = asgi_request(
        rbac_app, "GET", path, token=make_token(rbac_app, role)
    )

    assert response_status == 200


@pytest.mark.parametrize("role", ["admin", "maintenance"])
def test_admin_and_maintenance_can_access_hardware_status(rbac_app, role):
    response_status, _ = asgi_request(
        rbac_app,
        "GET",
        "/api/hardware/status",
        token=make_token(rbac_app, role),
    )

    assert response_status == 200


@pytest.mark.parametrize("role", ["admin", "maintenance"])
@pytest.mark.parametrize("path", HARDWARE_TELEMETRY_ENDPOINTS)
def test_admin_and_maintenance_can_read_physical_telemetry(rbac_app, role, path):
    response_status, _ = asgi_request(
        rbac_app,
        "GET",
        path,
        token=make_token(rbac_app, role),
    )

    assert response_status == 200


@pytest.mark.parametrize("path", HARDWARE_TELEMETRY_ENDPOINTS)
def test_viewer_is_forbidden_from_physical_telemetry(rbac_app, path):
    response_status, _ = asgi_request(
        rbac_app,
        "GET",
        path,
        token=make_token(rbac_app, "viewer"),
    )

    assert response_status == 403


def test_viewer_is_forbidden_from_hardware_status(rbac_app):
    response_status, _ = asgi_request(
        rbac_app, "GET", "/api/hardware/status", token=make_token(rbac_app, "viewer")
    )

    assert response_status == 403


def test_physical_telemetry_latest_preserves_reported_zone_and_nulls(rbac_app):
    main = rbac_app
    timestamp = datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace(
        "+00:00", "Z"
    )
    insert_physical_reading(
        "SZR-ESP32-001",
        "boot-1",
        1,
        7,
        timestamp,
        invalid_temperature=True,
    )

    status_code, body = asgi_request(
        main,
        "GET",
        "/api/hardware/telemetry/latest?device_id=SZR-ESP32-001",
        token=make_token(main, "maintenance"),
    )

    assert status_code == 200
    assert body["count"] == 1
    reading = body["items"][0]
    assert reading["device_id"] == "SZR-ESP32-001"
    assert reading["reported_zone_id"] == 7
    assert "zone_id" not in reading
    assert reading["source"] == "physical"
    assert reading["temperature_c"] is None
    assert reading["temperature_valid"] is False
    assert reading["stress_adc_raw"] == 0
    assert reading["stress_adc_valid"] is True


def test_physical_telemetry_returns_empty_for_empty_table_and_unknown_device(
    rbac_app,
):
    main = rbac_app
    token = make_token(main, "admin")

    empty_status, empty_body = asgi_request(
        main,
        "GET",
        "/api/hardware/telemetry/latest",
        token=token,
    )
    missing_status, missing_body = asgi_request(
        main,
        "GET",
        "/api/hardware/telemetry/latest?device_id=missing-device",
        token=token,
    )

    assert empty_status == missing_status == 200
    assert empty_body == {"items": [], "count": 0}
    assert missing_body == {"items": [], "count": 0}


def test_physical_telemetry_history_filters_and_validates_parameters(rbac_app):
    main = rbac_app
    token = make_token(main, "admin")
    readings = [
        ("device-a", "boot-a", 1, 1, "2026-01-01T00:00:00.000Z"),
        ("device-a", "boot-a", 2, 2, "2026-01-01T00:00:10.000Z"),
        ("device-b", "boot-b", 1, 1, "2026-01-01T00:00:20.000Z"),
    ]
    for reading in readings:
        insert_physical_reading(*reading)

    filtered_status, filtered_body = asgi_request(
        main,
        "GET",
        "/api/hardware/telemetry/history?device_id=device-a&zone_id=2"
        "&start_time=2026-01-01T00%3A00%3A00Z"
        "&end_time=2026-01-01T00%3A00%3A20Z",
        token=token,
    )
    max_status, max_body = asgi_request(
        main,
        "GET",
        "/api/hardware/telemetry/history?limit=1000",
        token=token,
    )
    invalid_limit_status, _ = asgi_request(
        main,
        "GET",
        "/api/hardware/telemetry/history?limit=1001",
        token=token,
    )
    invalid_date_status, _ = asgi_request(
        main,
        "GET",
        "/api/hardware/telemetry/history?start_time=not-a-date",
        token=token,
    )
    naive_date_status, _ = asgi_request(
        main,
        "GET",
        "/api/hardware/telemetry/history?start_time=2026-01-01T00%3A00%3A00",
        token=token,
    )
    reversed_range_status, _ = asgi_request(
        main,
        "GET",
        "/api/hardware/telemetry/history?start_time=2026-01-02T00%3A00%3A00Z"
        "&end_time=2026-01-01T00%3A00%3A00Z",
        token=token,
    )

    assert filtered_status == 200
    assert filtered_body["count"] == 1
    assert filtered_body["items"][0]["device_id"] == "device-a"
    assert filtered_body["items"][0]["reported_zone_id"] == 2
    assert max_status == 200
    assert max_body["limit"] == 1000
    assert invalid_limit_status == 422
    assert invalid_date_status == 422
    assert naive_date_status == 422
    assert reversed_range_status == 422


@pytest.mark.parametrize(
    ("connected", "reading_age", "expected_state"),
    [
        (True, 1, "CONNECTED_AND_RECEIVING"),
        (True, 60, "CONNECTED_BUT_STALE"),
        (False, 1, "DISCONNECTED"),
    ],
)
def test_physical_telemetry_status_freshness_uses_persisted_timestamp(
    rbac_app,
    monkeypatch,
    connected,
    reading_age,
    expected_state,
):
    main = rbac_app
    monkeypatch.setattr(
        main.hardware,
        "PHYSICAL_TELEMETRY_STALE_SECONDS",
        30,
    )
    received_at = (
        datetime.now(timezone.utc).timestamp() - reading_age
    )
    timestamp = datetime.fromtimestamp(received_at, timezone.utc).isoformat(
        timespec="milliseconds"
    ).replace("+00:00", "Z")
    insert_physical_reading(
        "device-a",
        "boot-a",
        1,
        1,
        timestamp,
        invalid_temperature=True,
    )
    monkeypatch.setattr(
        main.hardware,
        "get_listener_status",
        lambda: {
            "running": True,
            "connected": connected,
            "port": "mock-port",
            "last_reading": None,
            "total_inserted": 0,
        },
    )

    response_status, body = asgi_request(
        main,
        "GET",
        "/api/hardware/telemetry/status",
        token=make_token(main, "maintenance"),
    )

    assert response_status == 200
    assert body["listener"]["running"] is True
    assert body["listener"]["connected"] is connected
    assert body["freshness_threshold_seconds"] == 30
    assert body["freshness_state"] == expected_state
    assert body["devices"][0]["freshness_state"] == expected_state
    assert body["devices"][0]["temperature_valid"] is False


@pytest.mark.parametrize(
    ("age_seconds", "expected_state"),
    [
        (1, "CONNECTED_AND_RECEIVING"),
        (30, "CONNECTED_AND_RECEIVING"),
        (31, "CONNECTED_BUT_STALE"),
        (-1, "CONNECTED_BUT_STALE"),
    ],
)
def test_freshness_state_boundary_and_future_timestamps(
    rbac_app,
    monkeypatch,
    age_seconds,
    expected_state,
):
    main = rbac_app
    monkeypatch.setattr(
        main.hardware,
        "PHYSICAL_TELEMETRY_STALE_SECONDS",
        30,
    )
    now = datetime(2026, 12, 16, tzinfo=timezone.utc)
    received_at = now - timedelta(seconds=age_seconds)

    state = main.hardware._freshness_state(
        True,
        received_at.isoformat(),
        now,
    )

    assert state == expected_state


def test_disconnected_listener_remains_disconnected_for_future_timestamp(
    rbac_app,
):
    main = rbac_app
    now = datetime(2026, 12, 16, tzinfo=timezone.utc)
    received_at = now + timedelta(seconds=1)

    state = main.hardware._freshness_state(
        False,
        received_at.isoformat(),
        now,
    )

    assert state == "DISCONNECTED"


def test_physical_telemetry_status_reports_no_data_and_survives_listener_restart(
    rbac_app,
    monkeypatch,
):
    main = rbac_app
    empty_status, empty_body = asgi_request(
        main,
        "GET",
        "/api/hardware/telemetry/status",
        token=make_token(main, "admin"),
    )
    assert empty_status == 200
    assert empty_body["freshness_state"] == "NO_DATA"
    assert empty_body["devices"] == []

    timestamp = datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace(
        "+00:00", "Z"
    )
    insert_physical_reading("device-a", "boot-a", 1, 1, timestamp)
    monkeypatch.setattr(
        main.hardware,
        "get_listener_status",
        lambda: {
            "running": True,
            "connected": True,
            "port": "mock-port",
            "last_reading": None,
            "total_inserted": 0,
        },
    )

    persisted_status, persisted_body = asgi_request(
        main,
        "GET",
        "/api/hardware/telemetry/status",
        token=make_token(main, "admin"),
    )

    assert persisted_status == 200
    assert persisted_body["freshness_state"] == "CONNECTED_AND_RECEIVING"
    assert persisted_body["devices"][0]["last_received_at_utc"] == timestamp


@pytest.mark.parametrize("path", PROTECTED_GET_ENDPOINTS)
def test_protected_get_endpoints_require_a_token(rbac_app, path):
    response_status, _ = asgi_request(rbac_app, "GET", path)

    assert response_status == 401


@pytest.mark.parametrize("path", PROTECTED_GET_ENDPOINTS)
def test_protected_get_endpoints_reject_invalid_tokens(rbac_app, path):
    response_status, _ = asgi_request(rbac_app, "GET", path, token="invalid-token")

    assert response_status == 401


def test_client_role_claim_cannot_override_signed_token_role(rbac_app):
    api_source = (Path(PROJECT_ROOT) / "frontend/js/api.js").read_text()
    assert "sessionStorage.getItem('auth_role')" not in api_source

    response_status, _ = asgi_request(
        rbac_app,
        "GET",
        "/api/hardware/status",
        token=make_token(rbac_app, "viewer"),
        extra_headers={"X-Frontend-Role": "admin"},
    )

    assert response_status == 403


def test_login_remains_public(rbac_app):
    response_status, response_body = asgi_request(
        rbac_app,
        "POST",
        "/api/auth/login",
        body={"username": "admin", "password": TEST_ENVIRONMENT["ADMIN_PASSWORD"]},
    )

    assert response_status == 200
    assert response_body["role"] == "admin"


def test_refresh_rejects_an_invalid_body_token_with_unauthorized(rbac_app):
    response_status, _ = asgi_request(
        rbac_app,
        "POST",
        "/api/auth/refresh",
        body={"access_token": "invalid-token"},
    )

    assert response_status == 401
