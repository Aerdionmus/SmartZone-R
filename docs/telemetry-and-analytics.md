# Telemetry and Analytics

## Simulated runway data

The `runway_data` table represents generated or imported runway observations.
Implemented columns include timestamp, flight ID, aircraft, zone, rubber depth,
cracks, water, simulated stress score, simulated FOD weight, temperature,
humidity, rain, and anomaly state.

Units:

- Stress: simulated score from 0 through 100.
- Rubber: millimeters.
- Cracks: millimeters.
- Water: millimeters.
- FOD: grams.
- Temperature: degrees Celsius.
- Humidity: percent.
- Rain: millimeters.

The stress value is a simulated score. It must not be presented as a physical
stress percentage or calibrated physical measurement.

## Physical telemetry

The `sensor_telemetry` table stores:

- Device ID and boot/sequence identity.
- Device-reported zone ID.
- Schema version and firmware uptime.
- Received UTC timestamp and source.
- Temperature and validity.
- Humidity and validity.
- Ultrasonic distance in millimeters and validity.
- Raw stress ADC value and validity.

Ultrasonic distance is not converted to rubber thickness. Raw ADC values are not
converted to calibrated stress. A device-reported zone is not used as a verified
airport zone mapping.

ESP32 uptime comes from `millis()` and is device uptime, not wall-clock time.

## Anomaly classification

Anomaly identification is deterministic fixed-rule classification, not machine
learning:

| Condition | Threshold |
|---|---:|
| Simulated stress | `> 75` |
| Rubber | `< 2 mm` |
| Cracks | `> 20 mm` |
| FOD | `> 1000 g` |

A record is anomalous when at least one condition is true. A record with all four
measurement families valid and no condition true is normal. A record missing or
invalid required measurements is unknown rather than silently normal or anomalous.

## Alert thresholds and severity

Active alerts use the one-hour operational window. The default alert thresholds are:

| Metric | Threshold | Severity contribution |
|---|---:|---|
| Simulated stress | `> 85` | Critical |
| Rubber | `> 5 mm` | High |
| Cracks | `> 10 mm` | Medium |
| Water | `> 3 mm` | Medium |
| FOD | `> 50 g` | High |
| Record anomaly flag | `> 0` | Medium |

A record with several reasons uses the highest triggered severity:
`Critical > High > Medium`. A record can contribute only to the alert summary if
it is timestamped, has a valid positive zone, and falls in the operational window.

## Analytics windows

- Lifetime analytics: valid records strictly before `as_of`.
- Operational data and active alerts: `[as_of - 1 hour, as_of)`.
- Time series: `[as_of - 24 hours, as_of)`.

Missing, null, nonnumeric, or out-of-range metrics are unavailable rather than
treated as zero. Null averages and counts are not silently fabricated. Empty
datasets return empty or null summary fields according to the endpoint contract.

## Data provenance

The `/ws/live` dashboard message and simulated analytics remain based on
`runway_data`. Physical telemetry is not included in those calculations or
WebSocket payloads.

## Wokwi simulation validation

Wokwi uses the `esp32dev_wokwi` firmware build, which emits schema-v1 packets
with `source="simulation"`. Those packets are captured as JSONL fixtures and
validated in pytest through `tests/wokwi_telemetry_harness.py`.

The harness uses `parse_simulation_telemetry()` and creates a temporary SQLite
database containing only `simulation_telemetry`. It rejects the configured
production database path and prevents accidental writes to `runway_data` or
`sensor_telemetry`.

This is test infrastructure for packet, measurement-validity, duplicate, and
database-isolation behavior. It is not a Wokwi-to-FastAPI runtime connection and
does not establish physical sensor calibration or electrical safety.
