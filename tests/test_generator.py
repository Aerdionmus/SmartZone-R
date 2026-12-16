"""
Regression coverage for the active SmartZone-R simulated runway generator.

The former software/simulator and software/dashboard modules no longer exist.
This suite exercises backend.generate_data instead of importing removed modules.
"""

import re
import sqlite3

from backend import generate_data


def test_flight_id_format_matches_active_generator():
    airline_prefixes = "|".join(re.escape(code) for code in generate_data.AIRLINES)
    pattern = re.compile(rf"^(?:{airline_prefixes})\d{{4}}$")

    for _ in range(100):
        flight_id = generate_data.generate_flight_id()
        assert pattern.fullmatch(flight_id), f"Invalid flight ID format: {flight_id}"


def test_generated_flight_data_has_valid_simulated_runway_measurements(monkeypatch):
    monkeypatch.setattr(generate_data, "NUM_FLIGHTS", 25)

    flights = generate_data.generate_flight_data()

    assert len(flights) == 25
    assert flights["zone"].between(1, generate_data.NUM_ZONES).all()
    assert set(flights.columns) == {
        "timestamp",
        "flight_id",
        "aircraft",
        "zone",
        "rubber_mm",
        "cracks_mm",
        "water_mm",
        "stress",
        "fod_weight_g",
        "temperature_C",
        "humidity_pct",
        "rain_mm",
        "anomaly",
    }
    assert flights["rubber_mm"].between(0.5, 20).all()
    assert flights["cracks_mm"].between(0, 50).all()
    assert flights["water_mm"].between(0, 200).all()
    assert flights["stress"].between(0, 100).all()
    assert flights["fod_weight_g"].between(0, 5000).all()
    assert flights["humidity_pct"].between(0, 100).all()
    assert flights["rain_mm"].between(0, 200).all()


def test_generated_anomaly_flag_matches_active_generator_rule(monkeypatch):
    monkeypatch.setattr(generate_data, "NUM_FLIGHTS", 100)

    flights = generate_data.generate_flight_data()
    expected = (
        (flights["stress"] > 75)
        | (flights["rubber_mm"] < 2)
        | (flights["cracks_mm"] > 20)
        | (flights["fod_weight_g"] > 1000)
    ).astype(int)

    assert flights["anomaly"].tolist() == expected.tolist()


def test_database_generation_writes_only_to_isolated_temporary_database(
    tmp_path,
    monkeypatch,
):
    database_path = tmp_path / "generated.sqlite3"
    monkeypatch.setattr(generate_data, "DB_PATH", database_path)
    monkeypatch.setattr(generate_data, "NUM_FLIGHTS", 3)

    generate_data.create_database()
    flights = generate_data.generate_flight_data()
    generate_data.insert_data_to_db(flights)

    with sqlite3.connect(database_path) as connection:
        count = connection.execute(
            "SELECT COUNT(*) FROM runway_data",
        ).fetchone()[0]
        zones = connection.execute(
            "SELECT DISTINCT zone FROM runway_data",
        ).fetchall()

    assert count == 3
    assert all(1 <= zone[0] <= generate_data.NUM_ZONES for zone in zones)
