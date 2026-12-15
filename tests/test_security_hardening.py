import importlib
import os
import secrets
import subprocess
import sys
from pathlib import Path

import pytest


PROJECT_ROOT = Path(__file__).resolve().parents[1]
AUTH_IMPORT = "import backend.auth"


def run_auth_import(jwt_secret, passwords):
    env = os.environ.copy()
    env.update(
        {
            "JWT_SECRET": jwt_secret,
            "ADMIN_PASSWORD": passwords[0],
            "MAINTENANCE_PASSWORD": passwords[1],
            "VIEWER_PASSWORD": passwords[2],
            "PYTHONPATH": str(PROJECT_ROOT),
            "PYTHONDONTWRITEBYTECODE": "1",
        }
    )
    return subprocess.run(
        [sys.executable, "-c", AUTH_IMPORT],
        cwd=PROJECT_ROOT,
        env=env,
        capture_output=True,
        text=True,
    )


@pytest.mark.parametrize(
    "secret",
    [
        "",
        "short",
        " " + "s" * 32,
        "s" * 32 + " ",
        "change_this_in_production",
        "your-super-secret-key-min-32-chars",
    ],
)
def test_auth_import_rejects_unsafe_jwt_secrets(secret):
    result = run_auth_import(secret, ("admin-pass", "maint-pass", "viewer-pass"))

    assert result.returncode != 0
    assert "JWT_SECRET" in result.stderr


@pytest.mark.parametrize("blank_value", ["", "   "])
@pytest.mark.parametrize("password_index", [0, 1, 2])
def test_auth_import_rejects_blank_role_passwords(password_index, blank_value):
    passwords = ["admin-pass", "maint-pass", "viewer-pass"]
    passwords[password_index] = blank_value

    result = run_auth_import("a" * 40, tuple(passwords))

    assert result.returncode != 0
    assert "PASSWORD" in result.stderr


@pytest.mark.parametrize(
    ("password_index", "placeholder"),
    [
        (0, "secure_admin_password"),
        (1, "secure_maintenance_password"),
        (2, "secure_viewer_password"),
    ],
)
def test_auth_import_rejects_documented_role_password_placeholders(
    password_index, placeholder
):
    passwords = ["admin-pass", "maint-pass", "viewer-pass"]
    passwords[password_index] = placeholder

    result = run_auth_import(secrets.token_urlsafe(32), tuple(passwords))

    assert result.returncode != 0
    assert "placeholder" in result.stderr


def test_auth_import_accepts_configured_credentials():
    result = run_auth_import(
        secrets.token_urlsafe(32),
        ("admin-pass", "maint-pass", "viewer-pass"),
    )

    assert result.returncode == 0, result.stderr


def test_static_path_resolution_rejects_paths_outside_frontend(monkeypatch):
    monkeypatch.setenv("JWT_SECRET", "test-secret-with-more-than-thirty-two-characters")
    monkeypatch.setenv("ADMIN_PASSWORD", "test-admin-password")
    monkeypatch.setenv("MAINTENANCE_PASSWORD", "test-maintenance-password")
    monkeypatch.setenv("VIEWER_PASSWORD", "test-viewer-password")
    main = importlib.import_module("backend.main")

    assert main.resolve_frontend_file(Path("../../.env")) is None


def test_static_path_resolution_allows_files_inside_frontend(monkeypatch):
    monkeypatch.setenv("JWT_SECRET", "test-secret-with-more-than-thirty-two-characters")
    monkeypatch.setenv("ADMIN_PASSWORD", "test-admin-password")
    monkeypatch.setenv("MAINTENANCE_PASSWORD", "test-maintenance-password")
    monkeypatch.setenv("VIEWER_PASSWORD", "test-viewer-password")
    main = importlib.import_module("backend.main")

    resolved = main.resolve_frontend_file(Path("index.html"))

    assert resolved == (PROJECT_ROOT / "frontend" / "index.html").resolve()
