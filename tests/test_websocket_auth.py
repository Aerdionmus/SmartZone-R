import asyncio
import importlib
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode

import jwt
import pytest


TEST_ENVIRONMENT = {
    "JWT_SECRET": "rbac-test-secret-key-that-is-at-least-32-chars",
    "ADMIN_PASSWORD": "rbac-admin-test-password",
    "MAINTENANCE_PASSWORD": "rbac-maintenance-test-password",
    "VIEWER_PASSWORD": "rbac-viewer-test-password",
}


@pytest.fixture
def websocket_context(monkeypatch):
    for name, value in TEST_ENVIRONMENT.items():
        monkeypatch.setenv(name, value)

    main = importlib.import_module("backend.main")
    websocket_module = importlib.import_module("websocket")
    websocket_module.manager.active_connections.clear()
    try:
        yield main, websocket_module
    finally:
        websocket_module.manager.active_connections.clear()


def signed_token(secret, role=None, expiration=None):
    now = datetime.now(timezone.utc)
    payload = {
        "username": "websocket-test-user",
        "iat": now,
        "exp": expiration or now + timedelta(hours=1),
    }
    if role is not None:
        payload["role"] = role
    return jwt.encode(payload, secret, algorithm="HS256")


def make_websocket_request(main, websocket_module, token=None):
    query_string = (
        urlencode({"token": token}).encode("ascii") if token is not None else b""
    )
    response_messages = []
    receive_count = 0
    registered_during_connection = []

    async def receive():
        nonlocal receive_count
        if receive_count == 0:
            receive_count += 1
            return {"type": "websocket.connect"}

        registered_during_connection.append(
            bool(websocket_module.manager.active_connections)
        )
        return {"type": "websocket.disconnect", "code": 1000}

    async def send(message):
        response_messages.append(message)

    scope = {
        "type": "websocket",
        "asgi": {"version": "3.0", "spec_version": "2.3"},
        "http_version": "1.1",
        "scheme": "ws",
        "path": "/ws/live",
        "raw_path": b"/ws/live",
        "query_string": query_string,
        "root_path": "",
        "headers": [
            (b"host", b"testserver"),
            (b"connection", b"upgrade"),
            (b"upgrade", b"websocket"),
            (b"sec-websocket-key", b"test-key"),
            (b"sec-websocket-version", b"13"),
        ],
        "client": ("127.0.0.1", 12345),
        "server": ("testserver", 80),
        "subprotocols": [],
    }

    async def invoke():
        await main.app(scope, receive, send)

    asyncio.run(invoke())
    return response_messages, registered_during_connection


@pytest.mark.parametrize("role", ["admin", "maintenance", "viewer"])
def test_all_read_roles_are_accepted_and_cleaned_up(websocket_context, role):
    main, websocket_module = websocket_context
    token = main.AuthToken.create_token(f"{role}-test-user", role)

    messages, registered_during_connection = make_websocket_request(
        main, websocket_module, token
    )

    assert any(message["type"] == "websocket.accept" for message in messages)
    assert registered_during_connection == [True]
    assert not websocket_module.manager.active_connections


@pytest.mark.parametrize(
    "token_kind",
    [
        "missing",
        "malformed",
        "invalid_signature",
        "expired",
        "missing_role",
        "unsupported_role",
    ],
)
def test_unauthorized_connections_close_before_acceptance(
    websocket_context, token_kind
):
    main, websocket_module = websocket_context
    auth = importlib.import_module("auth")
    now = datetime.now(timezone.utc)

    tokens = {
        "missing": None,
        "malformed": "not-a-jwt",
        "invalid_signature": signed_token(
            "different-websocket-signing-secret", role="viewer"
        ),
        "expired": signed_token(
            auth.JWT_SECRET,
            role="viewer",
            expiration=now - timedelta(minutes=1),
        ),
        "missing_role": signed_token(auth.JWT_SECRET),
        "unsupported_role": signed_token(
            auth.JWT_SECRET,
            role="unsupported",
        ),
    }

    messages, registered_during_connection = make_websocket_request(
        main, websocket_module, tokens[token_kind]
    )

    assert not any(message["type"] == "websocket.accept" for message in messages)
    assert any(
        message["type"] == "websocket.close" and message["code"] == 1008
        for message in messages
    )
    assert registered_during_connection == []
    assert not websocket_module.manager.active_connections
