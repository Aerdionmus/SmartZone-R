import asyncio
import importlib
import json
import os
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


@pytest.fixture
def rbac_app(monkeypatch):
    monkeypatch.setenv("JWT_SECRET", TEST_ENVIRONMENT["JWT_SECRET"])
    monkeypatch.setenv("ADMIN_PASSWORD", TEST_ENVIRONMENT["ADMIN_PASSWORD"])
    monkeypatch.setenv(
        "MAINTENANCE_PASSWORD", TEST_ENVIRONMENT["MAINTENANCE_PASSWORD"]
    )
    monkeypatch.setenv("VIEWER_PASSWORD", TEST_ENVIRONMENT["VIEWER_PASSWORD"])

    main = importlib.import_module("backend.main")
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


def test_viewer_is_forbidden_from_hardware_status(rbac_app):
    response_status, _ = asgi_request(
        rbac_app, "GET", "/api/hardware/status", token=make_token(rbac_app, "viewer")
    )

    assert response_status == 403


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
