import asyncio
import importlib
import json
import sqlite3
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


def test_authenticated_clients_receive_sqlite_backed_live_updates(
    websocket_context, tmp_path, monkeypatch
):
    main, websocket_module = websocket_context
    database = importlib.import_module("database")
    database_path = tmp_path / "live-pipeline.sqlite3"
    csv_path = tmp_path / "missing.csv"
    timestamp = datetime.now(timezone.utc).isoformat()

    with sqlite3.connect(database_path) as connection:
        connection.execute(
            """
            CREATE TABLE runway_data (
                timestamp TEXT NOT NULL,
                flight_id TEXT,
                aircraft TEXT,
                zone INTEGER,
                rubber_mm REAL,
                cracks_mm REAL,
                water_mm REAL,
                stress REAL,
                fod_weight_g REAL,
                temperature_C REAL,
                humidity_pct REAL,
                rain_mm REAL,
                anomaly INTEGER
            )
            """
        )
        connection.executemany(
            """
            INSERT INTO runway_data VALUES (
                ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
            )
            """,
            [
                (
                    timestamp, "FL-001", "A320", 1, 0, 0, 0, 0,
                    0, None, None, 0, 0,
                ),
                (
                    timestamp, "FL-002", "B737", 2, 6, 0, 0, 90,
                    0, 28, 60, 0, 1,
                ),
                (
                    timestamp, "FL-003", "E190", 3, 0, None, None, None,
                    None, None, None, None, None,
                ),
            ],
        )

    monkeypatch.setattr(database, "DB_PATH", database_path)
    monkeypatch.setattr(database, "CSV_PATH", csv_path)
    monkeypatch.setattr(websocket_module, "load_data", database.load_data)
    monkeypatch.setattr(websocket_module, "PUSH_INTERVAL_SECONDS", 0.02)
    manager = websocket_module.manager

    async def open_authenticated_socket(token, client_port):
        incoming = asyncio.Queue()
        outgoing = asyncio.Queue()
        first_receive = True

        async def receive():
            nonlocal first_receive
            if first_receive:
                first_receive = False
                return {"type": "websocket.connect"}
            return await incoming.get()

        async def send(message):
            await outgoing.put(message)

        scope = {
            "type": "websocket",
            "asgi": {"version": "3.0", "spec_version": "2.3"},
            "http_version": "1.1",
            "scheme": "ws",
            "path": "/ws/live",
            "raw_path": b"/ws/live",
            "query_string": urlencode({"token": token}).encode("ascii"),
            "root_path": "",
            "headers": [
                (b"host", b"testserver"),
                (b"connection", b"upgrade"),
                (b"upgrade", b"websocket"),
                (b"sec-websocket-key", f"key-{client_port}".encode()),
                (b"sec-websocket-version", b"13"),
            ],
            "client": ("127.0.0.1", client_port),
            "server": ("testserver", 80),
            "subprotocols": [],
        }
        task = asyncio.create_task(main.app(scope, receive, send))
        accepted = await asyncio.wait_for(outgoing.get(), timeout=1)
        assert accepted["type"] == "websocket.accept"
        return {
            "incoming": incoming,
            "outgoing": outgoing,
            "task": task,
        }

    async def next_live_update(socket, predicate=lambda _payload: True):
        while True:
            message = await asyncio.wait_for(socket["outgoing"].get(), timeout=1)
            if message["type"] != "websocket.send":
                continue
            payload = json.loads(message["text"])
            if predicate(payload):
                return payload

    async def exercise():
        sockets = []
        await manager.stop_broadcast()
        try:
            for index, role in enumerate(("viewer", "maintenance", "admin"), start=1):
                token = main.AuthToken.create_token(f"{role}-pipeline-user", role)
                sockets.append(await open_authenticated_socket(token, 12000 + index))

            assert len(manager.active_connections) == 3
            await websocket_module.start_websocket_broadcaster()

            updates = await asyncio.gather(
                *(next_live_update(socket) for socket in sockets)
            )
            assert updates[0] == updates[1] == updates[2]

            payload = updates[0]
            assert payload["type"] == "live_update"
            payload_time = datetime.fromisoformat(payload["timestamp"])
            assert payload_time.tzinfo is not None
            assert abs((payload_time - datetime.now(timezone.utc)).total_seconds()) < 5
            assert payload["active_alerts"] == 1
            assert payload["kpis"] == {
                "flights": 3,
                "anomalies": 3,
                "worst_zone": "Zone 2",
                "avg_stress": 45.0,
                "avg_rubber": 2.0,
                "max_stress": 90.0,
            }
            assert payload["zones"]["1"]["status"] == "NORMAL"
            assert payload["zones"]["1"]["avg_stress"] == 0
            assert payload["zones"]["1"]["avg_rubber"] == 0
            assert payload["zones"]["1"]["max_temp"] is None
            assert payload["zones"]["1"]["max_humidity"] is None
            assert payload["zones"]["2"]["status"] == "CRITICAL"
            assert payload["zones"]["3"]["status"] == "NO_DATA"
            assert payload["zones"]["3"]["avg_stress"] is None
            assert payload["zones"]["3"]["avg_rubber"] == 0

            await sockets[1]["incoming"].put(
                {"type": "websocket.disconnect", "code": 1000}
            )
            await asyncio.wait_for(sockets[1]["task"], timeout=1)
            assert len(manager.active_connections) == 2

            remaining_updates = await asyncio.gather(
                *(next_live_update(socket) for index, socket in enumerate(sockets) if index != 1)
            )
            assert remaining_updates[0] == remaining_updates[1]

            with sqlite3.connect(database_path) as connection:
                connection.execute("DELETE FROM runway_data")

            empty_updates = await asyncio.gather(
                *(
                    next_live_update(
                        socket,
                        predicate=lambda update: update["zones"] == {},
                    )
                    for index, socket in enumerate(sockets)
                    if index != 1
                )
            )
            assert empty_updates[0] == empty_updates[1]
            assert empty_updates[0]["active_alerts"] == 0
            assert empty_updates[0]["kpis"] == {
                "flights": 0,
                "anomalies": 0,
                "worst_zone": None,
                "avg_stress": None,
                "avg_rubber": None,
                "max_stress": None,
            }
        finally:
            await manager.stop_broadcast()
            for socket in sockets:
                if not socket["task"].done():
                    await socket["incoming"].put(
                        {"type": "websocket.disconnect", "code": 1000}
                    )
            if sockets:
                await asyncio.gather(
                    *(socket["task"] for socket in sockets),
                    return_exceptions=True,
                )
            assert not manager.active_connections

    asyncio.run(exercise())
