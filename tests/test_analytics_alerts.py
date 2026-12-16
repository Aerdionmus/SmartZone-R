import importlib
import math
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
import pytest


BACKEND_PATH = Path(__file__).resolve().parents[1] / "backend"
if str(BACKEND_PATH) not in sys.path:
    sys.path.insert(0, str(BACKEND_PATH))

database = importlib.import_module("database")


AS_OF = pd.Timestamp("2026-01-01T12:00:00Z")


def runway_row(**overrides):
    row = {
        "timestamp": "2026-01-01T11:30:00Z",
        "zone": 1,
        "flight_id": "FL-001",
        "aircraft": "A320",
        "stress": 50.0,
        "rubber_mm": 10.0,
        "cracks_mm": 5.0,
        "water_mm": 1.0,
        "fod_weight_g": 10.0,
        "temperature_C": 25.0,
        "humidity_pct": 70.0,
        "rain_mm": 0.0,
        "anomaly": 0,
    }
    row.update(overrides)
    return row


def test_naive_timestamp_normalizes_to_india_then_utc():
    timestamp = database.normalize_timestamp("2026-01-01T12:00:00")

    assert timestamp == pd.Timestamp("2026-01-01T06:30:00Z")


@pytest.mark.parametrize(
    "value",
    ["not-a-time", "", None, 1700000000, True, float("inf")],
)
def test_invalid_timestamps_are_unavailable(value):
    assert database.normalize_timestamp(value) is None


def test_offset_timestamp_normalizes_to_utc_and_future_is_excluded():
    data = pd.DataFrame([
        runway_row(timestamp="2026-01-01T17:29:30+05:30"),
        runway_row(timestamp="2026-01-01T12:00:01Z"),
        runway_row(timestamp="2026-01-01T11:59:59Z"),
    ])

    lifetime = database.get_lifetime_population(data, AS_OF)

    assert len(lifetime) == 2
    assert lifetime["timestamp"].min() == pd.Timestamp("2026-01-01T11:59:30Z")


def test_half_open_windows_and_exact_boundaries():
    data = pd.DataFrame([
        runway_row(timestamp="2026-01-01T11:00:00Z", zone=1),
        runway_row(timestamp="2026-01-01T11:59:59Z", zone=2),
        runway_row(timestamp="2026-01-01T12:00:00Z", zone=3),
        runway_row(timestamp="2026-01-01T10:59:59Z", zone=4),
    ])

    operational = database.get_operational_population(data, AS_OF)
    rolling_24h = database.get_24h_population(data, AS_OF)

    assert set(operational["zone"]) == {1, 2}
    assert set(rolling_24h["zone"]) == {1, 2, 4}


def test_lifetime_boundary_excludes_as_of_and_future():
    data = pd.DataFrame([
        runway_row(timestamp="2026-01-01T11:59:59Z", zone=1, stress=70),
        runway_row(timestamp="2026-01-01T12:00:00Z", zone=2, stress=80),
        runway_row(timestamp="2026-01-01T12:00:01Z", zone=3, stress=90),
    ])

    lifetime = database.get_lifetime_population(data, AS_OF)
    summary = database.get_analytics_summary(data, AS_OF)

    assert set(lifetime["zone"]) == {1}
    assert summary["total_flights"] == 1
    assert summary["total_zones"] == 1


def test_alert_helper_preserves_injected_as_of():
    data = pd.DataFrame([
        runway_row(timestamp="2026-01-01T11:30:00Z", zone=1, stress=86),
        runway_row(timestamp="2026-01-01T10:59:59Z", zone=2, stress=86),
        runway_row(timestamp="2026-01-01T12:00:00Z", zone=3, stress=86),
        runway_row(timestamp="2026-01-01T12:00:01Z", zone=4, stress=86),
    ])

    alerts = database.get_active_alerts_for_window(
        data,
        as_of=AS_OF,
    )

    assert [alert["zone"] for alert in alerts] == [1]


@pytest.mark.parametrize(
    ("metric", "value", "expected"),
    [
        ("stress", 0, True),
        ("stress", 100, True),
        ("stress", 101, False),
        ("humidity_pct", 0, True),
        ("humidity_pct", 100, True),
        ("humidity_pct", -1, False),
        ("rubber_mm", 0, True),
        ("rubber_mm", -0.1, False),
        ("temperature_C", float("inf"), False),
        ("temperature_C", -40, True),
    ],
)
def test_metric_validation(metric, value, expected):
    assert database.is_valid_metric_value(metric, value) is expected


def test_numeric_validity_preserves_zero_and_rejects_nan_and_infinity():
    data = pd.DataFrame([
        runway_row(stress=0.0, rubber_mm=0.0),
        runway_row(stress=float("nan"), rubber_mm=float("inf")),
        runway_row(stress=101.0, rubber_mm=-1.0),
    ])

    assert database.mean_metric(data, "stress") == 0.0
    assert database.mean_metric(data, "rubber_mm") == 0.0
    assert database.max_metric(data, "stress") == 0.0


def test_analytics_counts_records_not_flight_ids_and_uses_distinct_zones():
    data = pd.DataFrame([
        runway_row(flight_id="SAME", zone=1, stress=70),
        runway_row(flight_id="SAME", zone=1, stress=80),
        runway_row(flight_id="SAME", zone=3, stress=90),
    ])

    summary = database.get_analytics_summary(data, AS_OF)

    assert summary["total_flights"] == 3
    assert summary["total_zones"] == 2
    assert summary["avg_stress"] == 80.0
    assert summary["max_stress"] == 90.0


def test_worst_zone_ties_use_smallest_zone_id():
    data = pd.DataFrame([
        runway_row(zone=5, stress=75),
        runway_row(zone=2, stress=75),
        runway_row(zone=9, stress=None),
    ])

    summary = database.get_analytics_summary(data, AS_OF)

    assert summary["worst_zone"] == 2


def test_empty_and_all_invalid_analytics_are_unavailable():
    empty = database.get_analytics_summary(pd.DataFrame(), AS_OF)
    assert empty["total_flights"] == 0
    assert empty["total_zones"] == 0
    assert empty["anomaly_count"] == 0
    assert empty["anomaly_rate"] is None
    assert empty["worst_zone"] is None

    invalid = pd.DataFrame([
        runway_row(stress=float("nan"), rubber_mm=None, temperature_C=float("inf"), humidity_pct=None),
    ])
    summary = database.get_analytics_summary(invalid, AS_OF)
    assert summary["avg_stress"] is None
    assert summary["max_stress"] is None
    assert summary["avg_rubber"] is None
    assert summary["avg_temperature"] is None
    assert summary["avg_humidity"] is None
    assert summary["worst_zone"] is None


@pytest.mark.parametrize(
    ("overrides", "classification"),
    [
        ({"stress": 75, "rubber_mm": 2, "cracks_mm": 20, "fod_weight_g": 1000}, "normal"),
        ({"stress": 75.01}, "anomalous"),
        ({"stress": 50, "rubber_mm": 1.99, "cracks_mm": 20, "fod_weight_g": 1000}, "anomalous"),
        ({"stress": 50, "rubber_mm": None, "cracks_mm": None, "fod_weight_g": None}, "unknown"),
        ({"stress": 90, "rubber_mm": None, "cracks_mm": None, "fod_weight_g": None}, "anomalous"),
    ],
)
def test_three_state_anomaly_classification(overrides, classification):
    result = database.classify_anomaly_record(pd.Series(runway_row(**overrides)))
    assert result["classification"] == classification


def test_anomaly_count_and_rate_use_classifiable_population():
    data = pd.DataFrame([
        runway_row(stress=90, rubber_mm=10, cracks_mm=5, fod_weight_g=10),
        runway_row(stress=50, rubber_mm=10, cracks_mm=5, fod_weight_g=10),
        runway_row(stress=50, rubber_mm=None, cracks_mm=None, fod_weight_g=None),
    ])

    stats = database.get_anomaly_statistics(data)

    assert stats["anomalous_records"] == 1
    assert stats["normal_records"] == 1
    assert stats["classifiable_records"] == 2
    assert stats["unknown_records"] == 1
    assert stats["anomaly_rate"] == 50.0


def test_no_classifiable_records_gives_null_anomaly_rate():
    data = pd.DataFrame([
        runway_row(stress=50, rubber_mm=None, cracks_mm=None, fod_weight_g=None),
    ])
    stats = database.get_anomaly_statistics(data)
    assert stats["anomalous_records"] == 0
    assert stats["anomaly_rate"] is None


@pytest.mark.parametrize(
    ("metric", "value", "triggered"),
    [
        ("stress", 85, False),
        ("stress", 85.01, True),
        ("rubber_mm", 5, False),
        ("rubber_mm", 5.01, True),
        ("cracks_mm", 10, False),
        ("cracks_mm", 10.01, True),
        ("water_mm", 3, False),
        ("water_mm", 3.01, True),
        ("fod_weight_g", 50, False),
        ("fod_weight_g", 50.01, True),
    ],
)
def test_alert_threshold_boundaries(metric, value, triggered):
    base = runway_row(
        stress=50,
        rubber_mm=5,
        cracks_mm=10,
        water_mm=3,
        fod_weight_g=50,
    )
    base[metric] = value
    alert = database.get_active_alerts(
        pd.DataFrame([base]),
        as_of=AS_OF,
    )
    assert bool(alert) is triggered


def test_invalid_alert_measurements_do_not_trigger():
    alert = database.get_active_alerts(
        pd.DataFrame([
            runway_row(stress=float("nan"), rubber_mm=-1, cracks_mm=float("inf"),
                       water_mm=None, fod_weight_g=-5, anomaly=None),
        ]),
        as_of=AS_OF,
    )
    assert alert == []


def test_combined_alert_severity_is_independent_of_evaluation_order():
    fod_cracks = database.get_active_alerts(
        pd.DataFrame([runway_row(fod_weight_g=51, cracks_mm=11)]),
        as_of=AS_OF,
    )[0]
    stress_water = database.get_active_alerts(
        pd.DataFrame([runway_row(stress=86, water_mm=4)]),
        as_of=AS_OF,
    )[0]
    rubber_water = database.get_active_alerts(
        pd.DataFrame([runway_row(rubber_mm=6, water_mm=4)]),
        as_of=AS_OF,
    )[0]

    assert fod_cracks["severity"] == "high"
    assert stress_water["severity"] == "critical"
    assert rubber_water["severity"] == "high"


def test_alert_sorting_and_one_hour_expiry():
    data = pd.DataFrame([
        runway_row(timestamp="2026-01-01T11:30:00Z", zone=1, stress=86),
        runway_row(timestamp="2026-01-01T11:45:00Z", zone=2, fod_weight_g=51, cracks_mm=11),
        runway_row(timestamp="2026-01-01T11:00:00Z", zone=3, stress=86),
        runway_row(timestamp="2026-01-01T10:59:59Z", zone=4, stress=86),
        runway_row(timestamp="2026-01-01T12:00:01Z", zone=5, stress=86),
    ])

    alerts = database.get_active_alerts(data, as_of=AS_OF)

    assert [alert["zone"] for alert in alerts] == [1, 3, 2]
    assert alerts[0]["severity"] == "critical"
    assert alerts[-1]["severity"] == "high"


@pytest.mark.parametrize(
    ("metric", "value"),
    [
        ("stress", 60),
        ("rubber_mm", 8),
        ("cracks_mm", 12),
        ("water_mm", 4),
        ("fod_weight_g", 60),
        ("temperature_C", 27),
        ("humidity_pct", 65),
        ("rain_mm", 3),
    ],
)
def test_supported_time_series_metrics(metric, value):
    data = pd.DataFrame([
        runway_row(timestamp="2026-01-01T11:30:00Z", zone=1, **{metric: value}),
    ])

    series = database.get_time_series(data, metric, as_of=AS_OF)

    assert series["labels"] == ["2026-01-01T11:30:00+00:00"]
    assert len(series["datasets"]) == 1
    assert series["datasets"][0]["data"] == [float(value)]
    assert series["datasets"][0]["label"] == metric.replace("_", " ").title()


@pytest.mark.parametrize("invalid_zone", [0, -1, 1.5])
def test_invalid_explicit_time_series_zone_returns_empty(invalid_zone):
    data = pd.DataFrame([
        runway_row(timestamp="2026-01-01T11:30:00Z", zone=1, stress=60),
    ])

    series = database.get_time_series(
        data,
        "stress",
        zone=invalid_zone,
        as_of=AS_OF,
    )

    assert series == {"labels": [], "datasets": []}


def test_no_filter_single_zone_uses_metric_title_label():
    data = pd.DataFrame([
        runway_row(timestamp="2026-01-01T11:30:00Z", zone=4, stress=60),
    ])

    series = database.get_time_series(data, "stress", zone=None, as_of=AS_OF)

    assert len(series["datasets"]) == 1
    assert series["datasets"][0]["label"] == "Stress"


def test_explicit_valid_single_zone_uses_metric_title_label():
    data = pd.DataFrame([
        runway_row(timestamp="2026-01-01T11:30:00Z", zone=4, stress=60),
    ])

    series = database.get_time_series(data, "stress", zone=4, as_of=AS_OF)

    assert len(series["datasets"]) == 1
    assert series["datasets"][0]["label"] == "Stress"


def test_supported_time_series_excludes_invalid_and_shared_axis():
    data = pd.DataFrame([
        runway_row(timestamp="2026-01-01T11:30:00Z", zone=1, humidity_pct=60),
        runway_row(timestamp="2026-01-01T11:30:00Z", zone=1, humidity_pct=80),
        runway_row(timestamp="2026-01-01T11:45:00Z", zone=1, humidity_pct=150),
        runway_row(timestamp="2026-01-01T11:45:00Z", zone=2, humidity_pct=-1),
        runway_row(timestamp="2026-01-01T12:00:00Z", zone=2, humidity_pct=70),
    ])

    series = database.get_time_series(data, "humidity_pct", as_of=AS_OF)

    assert len(series["labels"]) == 2
    assert [dataset["label"] for dataset in series["datasets"]] == ["Zone 01", "Zone 02"]
    assert series["datasets"][0]["data"] == [70.0, None]
    assert series["datasets"][1]["data"] == [None, None]


def test_time_series_uses_shared_axis_duplicates_and_missing_values():
    data = pd.DataFrame([
        runway_row(timestamp="2026-01-01T11:30:00Z", zone=1, stress=10),
        runway_row(timestamp="2026-01-01T11:30:00Z", zone=1, stress=20),
        runway_row(timestamp="2026-01-01T11:45:00Z", zone=1, stress=None),
        runway_row(timestamp="2026-01-01T11:45:00Z", zone=2, stress=90),
    ])

    series = database.get_time_series(data, "stress", as_of=AS_OF)

    assert len(series["labels"]) == 2
    assert [dataset["label"] for dataset in series["datasets"]] == ["Zone 01", "Zone 02"]
    zone1 = series["datasets"][0]["data"]
    zone2 = series["datasets"][1]["data"]
    assert zone1 == [15.0, None]
    assert zone2 == [None, 90.0]


def test_time_series_empty_and_upper_boundary_excluded():
    data = pd.DataFrame([
        runway_row(timestamp="2026-01-01T12:00:00Z", zone=1, stress=90),
        runway_row(timestamp="2025-12-31T11:59:59Z", zone=2, stress=80),
    ])
    assert database.get_time_series(data, "stress", as_of=AS_OF)["labels"] == []
    assert database.get_time_series(pd.DataFrame(), "stress", as_of=AS_OF) == {
        "labels": [],
        "datasets": [],
    }
    assert database.get_time_series(
        pd.DataFrame([runway_row()]),
        "anomaly",
        as_of=AS_OF,
    ) == {"labels": [], "datasets": []}


def test_heatmap_returns_raw_metric_means_units_and_nulls():
    data = pd.DataFrame([
        runway_row(zone=1, stress=0, rubber_mm=0, cracks_mm=4, water_mm=0, fod_weight_g=25),
        runway_row(zone=1, stress=20, rubber_mm=None, cracks_mm=6, water_mm=None, fod_weight_g=75),
        runway_row(zone=2, stress=None, rubber_mm=None, cracks_mm=None, water_mm=None, fod_weight_g=None),
    ])

    heatmap = database.get_heatmap_data(data, AS_OF)

    assert heatmap["zones"] == [1, 2]
    assert heatmap["metrics"] == [
        "Stress score",
        "Rubber (mm)",
        "Cracks (mm)",
        "Water (mm)",
        "FOD (g)",
    ]
    assert heatmap["data"][0] == [10.0, 0.0, 5.0, 0.0, 50.0]
    assert heatmap["data"][1] == [None, None, None, None, None]
