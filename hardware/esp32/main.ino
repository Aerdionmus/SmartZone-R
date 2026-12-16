/*
 * SmartZone-R ESP32 physical telemetry, schema version 1.
 * Reports sensor observations and acquisition validity; it does not infer
 * runway condition or generate synthetic measurements.
 */

#include <DHT.h>
#include <Wire.h>
#include <Adafruit_SSD1306.h>
#include <ArduinoJson.h>
#include <esp_system.h>
#include <math.h>
#include <stdio.h>

#ifndef SZR_TELEMETRY_SOURCE
#define SZR_TELEMETRY_SOURCE "physical"
#endif

#define DHT_PIN 4
#define TRIG_PIN 5
#define ECHO_PIN 18
#define STRESS_PIN 34
// Enable only after verifying the physical ADC sensor connection. A valid
// result means ADC acquisition succeeded, not that the sensor is present or
// calibrated.
#ifndef ENABLE_STRESS_ADC
#define ENABLE_STRESS_ADC 0
#endif
#if ENABLE_STRESS_ADC != 0 && ENABLE_STRESS_ADC != 1
#error "ENABLE_STRESS_ADC must be 0 (disabled) or 1 (enabled)"
#endif
#define LED_GREEN 2
#define LED_YELLOW 15
#define LED_RED 16
#define SDA_PIN 21
#define SCL_PIN 22

#define DHT_TYPE DHT22
#define SCREEN_WIDTH 128
#define SCREEN_HEIGHT 64
#define OLED_RESET -1
#define ZONE_ID 1
#define SAMPLE_INTERVAL 10000

const char DEVICE_ID[] = "SZR-ESP32-001";
const float MIN_ULTRASONIC_DISTANCE_MM = 20.0;
const float MAX_ULTRASONIC_DISTANCE_MM = 4000.0;

DHT dht(DHT_PIN, DHT_TYPE);
Adafruit_SSD1306 display(SCREEN_WIDTH, SCREEN_HEIGHT, &Wire, OLED_RESET);

struct SensorData {
  float temperature_c;
  bool temperature_valid;
  float humidity_pct;
  bool humidity_valid;
  float ultrasonic_distance_mm;
  bool ultrasonic_distance_valid;
  int stress_adc_raw;
  bool stress_adc_valid;
  unsigned long device_uptime_ms;
};

char bootId[33];
uint32_t sequenceNumber = 0;
bool displayReady = false;

SensorData readAllSensors();
bool readUltrasonicDistance(float &distance_mm);
void displaySensorStatus(const SensorData &data);
void updateAcquisitionIndicators(const SensorData &data);
void outputJSON(const SensorData &data);

void setup() {
  Serial.begin(115200);
  dht.begin();

  analogReadResolution(12);
  pinMode(TRIG_PIN, OUTPUT);
  pinMode(ECHO_PIN, INPUT);
  digitalWrite(TRIG_PIN, LOW);

  pinMode(LED_GREEN, OUTPUT);
  pinMode(LED_YELLOW, OUTPUT);
  pinMode(LED_RED, OUTPUT);
  digitalWrite(LED_GREEN, LOW);
  digitalWrite(LED_YELLOW, LOW);
  digitalWrite(LED_RED, LOW);

  Wire.begin(SDA_PIN, SCL_PIN);
  displayReady = display.begin(SSD1306_SWITCHCAPVCC, 0x3C);
  if (displayReady) {
    display.clearDisplay();
    display.setTextSize(1);
    display.setTextColor(SSD1306_WHITE);
    display.setCursor(0, 0);
    display.println("SMARTZONE-R");
    display.println("Sensor acquisition");
    display.println("starting...");
    display.display();
  }

  snprintf(
      bootId,
      sizeof(bootId),
      "%08lx%08lx%08lx%08lx",
      (unsigned long)esp_random(),
      (unsigned long)esp_random(),
      (unsigned long)esp_random(),
      (unsigned long)esp_random());
}

void loop() {
  static unsigned long lastSampleTime = 0;
  const unsigned long now = millis();

  if (now - lastSampleTime < SAMPLE_INTERVAL) {
    return;
  }
  lastSampleTime = now;

  const SensorData data = readAllSensors();
  updateAcquisitionIndicators(data);
  displaySensorStatus(data);
  outputJSON(data);
}

SensorData readAllSensors() {
  SensorData data;
  data.device_uptime_ms = millis();

  const float temperature = dht.readTemperature();
  data.temperature_valid =
      isfinite(temperature) && temperature >= -40.0 && temperature <= 80.0;
  data.temperature_c = data.temperature_valid ? temperature : NAN;

  const float humidity = dht.readHumidity();
  data.humidity_valid =
      isfinite(humidity) && humidity >= 0.0 && humidity <= 100.0;
  data.humidity_pct = data.humidity_valid ? humidity : NAN;

  data.ultrasonic_distance_valid =
      readUltrasonicDistance(data.ultrasonic_distance_mm);

#if ENABLE_STRESS_ADC
  const int adc_value = analogRead(STRESS_PIN);
  data.stress_adc_valid = adc_value >= 0 && adc_value <= 4095;
  if (data.stress_adc_valid) {
    data.stress_adc_raw = adc_value;
  }
#else
  data.stress_adc_valid = false;
#endif

  return data;
}

bool readUltrasonicDistance(float &distance_mm) {
  digitalWrite(TRIG_PIN, LOW);
  delayMicroseconds(2);
  digitalWrite(TRIG_PIN, HIGH);
  delayMicroseconds(10);
  digitalWrite(TRIG_PIN, LOW);

  const unsigned long duration_us = pulseIn(ECHO_PIN, HIGH, 30000);
  if (duration_us == 0) {
    distance_mm = NAN;
    return false;
  }

  const float measured_distance_mm = duration_us * 0.1715;
  if (!isfinite(measured_distance_mm) ||
      measured_distance_mm < MIN_ULTRASONIC_DISTANCE_MM ||
      measured_distance_mm > MAX_ULTRASONIC_DISTANCE_MM) {
    distance_mm = NAN;
    return false;
  }

  distance_mm = measured_distance_mm;
  return true;
}

void updateAcquisitionIndicators(const SensorData &data) {
  bool all_valid = data.temperature_valid &&
                   data.humidity_valid &&
                   data.ultrasonic_distance_valid;
#if ENABLE_STRESS_ADC
  all_valid = all_valid && data.stress_adc_valid;
#endif
  digitalWrite(LED_GREEN, all_valid ? HIGH : LOW);
  digitalWrite(LED_YELLOW, LOW);
  digitalWrite(LED_RED, all_valid ? LOW : HIGH);
}

void displaySensorStatus(const SensorData &data) {
  if (!displayReady) {
    return;
  }

  display.clearDisplay();
  display.setTextSize(1);
  display.setTextColor(SSD1306_WHITE);
  display.setCursor(0, 0);
  display.println("SENSOR ACQUISITION");

  display.print("Temp C: ");
  if (data.temperature_valid) {
    display.println(data.temperature_c, 1);
  } else {
    display.println("N/A");
  }

  display.print("Humidity %: ");
  if (data.humidity_valid) {
    display.println(data.humidity_pct, 1);
  } else {
    display.println("N/A");
  }

  display.print("Distance mm: ");
  if (data.ultrasonic_distance_valid) {
    display.println(data.ultrasonic_distance_mm, 1);
  } else {
    display.println("N/A");
  }

  display.print("Stress ADC: ");
  if (data.stress_adc_valid) {
    display.println(data.stress_adc_raw);
  } else {
    display.println("N/A");
  }
  display.display();
}

void outputJSON(const SensorData &data) {
  StaticJsonDocument<768> doc;
  doc["schema_version"] = 1;
  doc["device_id"] = DEVICE_ID;
  doc["boot_id"] = bootId;
  doc["sequence"] = ++sequenceNumber;
  doc["zone_id"] = ZONE_ID;
  doc["device_uptime_ms"] = data.device_uptime_ms;
  doc["source"] = SZR_TELEMETRY_SOURCE;

  JsonObject measurements = doc.createNestedObject("measurements");

  JsonObject temperature = measurements.createNestedObject("temperature_c");
  temperature["valid"] = data.temperature_valid;
  if (data.temperature_valid) {
    temperature["value"] = data.temperature_c;
  } else {
    temperature["value"] = nullptr;
  }

  JsonObject humidity = measurements.createNestedObject("humidity_pct");
  humidity["valid"] = data.humidity_valid;
  if (data.humidity_valid) {
    humidity["value"] = data.humidity_pct;
  } else {
    humidity["value"] = nullptr;
  }

  JsonObject distance =
      measurements.createNestedObject("ultrasonic_distance_mm");
  distance["valid"] = data.ultrasonic_distance_valid;
  if (data.ultrasonic_distance_valid) {
    distance["value"] = data.ultrasonic_distance_mm;
  } else {
    distance["value"] = nullptr;
  }

  JsonObject stress = measurements.createNestedObject("stress_adc_raw");
  stress["valid"] = data.stress_adc_valid;
  if (data.stress_adc_valid) {
    stress["value"] = data.stress_adc_raw;
  } else {
    stress["value"] = nullptr;
  }

  serializeJson(doc, Serial);
  Serial.println();
}
