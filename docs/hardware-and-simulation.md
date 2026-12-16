# Hardware and Simulation

## ESP32 firmware

`hardware/esp32/main.ino` reads DHT22 temperature/humidity, HC-SR04 distance,
optional ADC input, and an SSD1306 display. It emits newline-delimited JSON
schema version 1 every 10 seconds.

PlatformIO defines:

- `esp32dev`: source value `physical`
- `esp32dev_wokwi`: source value `simulation`

The DHT22 and HC-SR04 are acquisition sensors. The firmware does not infer runway
stress or rubber thickness.

## Sensors and interpretation

| Reading | Firmware meaning | Limitation |
|---|---|---|
| Temperature C | DHT22 acquired value | Validity flag required |
| Humidity percent | DHT22 acquired value | Validity flag required |
| Ultrasonic distance mm | HC-SR04 echo calculation | Not rubber thickness |
| Stress ADC | Raw ESP32 0–4095 ADC reading | Disabled unless physically verified |
| Device uptime ms | `millis()` duration | Not wall-clock time |
| Zone ID | Firmware constant `ZONE_ID=1` | Reported only; not airport mapping |

## Physical wiring

The Wokwi diagram's direct Echo connection is for simulation. The HC-SR04 Echo
voltage must not be assumed compatible with ESP32 GPIO 18 on physical hardware.
Use and verify a voltage divider or 3.3 V-compatible level shifter.

Existing physical wiring notes are in [hardware/README.md](../hardware/README.md).

## Wokwi setup and validation

`hardware/wokwi/wokwi.toml` references firmware artifacts in
`hardware/esp32/.pio/build/esp32dev_wokwi/`. Build the firmware through PlatformIO,
then open the Wokwi project and use `esp32dev_wokwi`.

Both firmware environments emit schema-v1 newline-delimited JSON, but provenance
is distinct:

- `esp32dev` uses `source="physical"`.
- `esp32dev_wokwi` uses `source="simulation"`.

The production `backend.serial_listener.parse_telemetry()` accepts only
`source="physical"`. It explicitly rejects Wokwi simulation packets.

Captured Wokwi JSONL packets in
`tests/fixtures/wokwi/captured_packets.jsonl` are read by
`tests/wokwi_telemetry_harness.py`. The test-only
`parse_simulation_telemetry()` function validates the `source="simulation"`
provenance and inserts records into a temporary `simulation_telemetry` table.
The harness rejects the production database path and does not write to
`runway_data` or production `sensor_telemetry`.

Wokwi data is not automatically streamed into the running FastAPI application or
its production serial listener.

## Simulation limitations

Wokwi validates captured packet parsing, validity handling, temporary persistence,
and isolation of the test harness. It does not validate sensor calibration,
mechanical geometry, electrical safety, aircraft-runway behavior, or physical
airport performance.
