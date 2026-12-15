"""Shared repository paths and runtime configuration."""

import os
from pathlib import Path
from typing import Optional, Union

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(PROJECT_ROOT / ".env")


def resolve_project_path(
    value: Optional[Union[str, Path]],
    default: str,
) -> Path:
    """Resolve configured paths against the repository root."""
    path = Path(value or default).expanduser()
    if not path.is_absolute():
        path = PROJECT_ROOT / path
    return path.resolve()


DB_PATH = resolve_project_path(
    os.getenv("DB_PATH"), "software/data/smartzone_r.db"
)
CSV_PATH = resolve_project_path(
    os.getenv("CSV_PATH"), "software/data/runway_data.csv"
)
SERIAL_PORT = os.getenv("SERIAL_PORT", "/dev/ttyUSB0")
SERIAL_BAUDRATE = int(os.getenv("SERIAL_BAUDRATE", "115200"))

try:
    PHYSICAL_TELEMETRY_STALE_SECONDS = int(
        os.getenv("PHYSICAL_TELEMETRY_STALE_SECONDS", "30")
    )
except ValueError as exc:
    raise ValueError(
        "PHYSICAL_TELEMETRY_STALE_SECONDS must be a positive integer"
    ) from exc

if PHYSICAL_TELEMETRY_STALE_SECONDS <= 0:
    raise ValueError("PHYSICAL_TELEMETRY_STALE_SECONDS must be a positive integer")
