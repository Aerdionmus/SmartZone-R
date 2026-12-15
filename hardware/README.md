# Physical Hardware Wiring Notes

The Wokwi diagram shows logical signal connections only. It does not model
voltage protection, and a successful simulation does not establish physical
electrical compatibility.

## HC-SR04 Echo to ESP32

The HC-SR04 Echo output may be 5 V, while ESP32 GPIO inputs are not 5 V
tolerant. **Do not connect Echo directly to GPIO 18.** Use a voltage divider
or a 3.3 V-compatible level shifter between Echo and GPIO 18. One suitable
divider is:

- HC-SR04 Echo to a 1 kΩ resistor, then to the GPIO 18 signal node.
- GPIO 18 signal node to a 2 kΩ resistor, then to ground.
- Connect ESP32 ground and HC-SR04 ground together.

This reduces a nominal 5 V Echo high level to approximately 3.3 V. Verify
the actual sensor output voltage and the assembled circuit before powering
the ESP32. Keep the existing trigger GPIO 5 and Echo GPIO 18 assignments.

## Stress ADC Input

Stress ADC acquisition is disabled by default because the current Wokwi
diagram does not include the physical sensor or establish its wiring. The
firmware emits a null value with `valid: false` while disabled.

Only define `ENABLE_STRESS_ADC=1` in the firmware build after the physical
connection has been verified. In that mode, `valid` indicates that an ADC
sample was acquired within the ESP32's raw 0–4095 range; it does not verify
sensor presence, calibration, or a physical stress measurement.
