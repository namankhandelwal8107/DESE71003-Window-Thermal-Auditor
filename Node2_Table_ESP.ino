#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <PubSubClient.h>
#include <Wire.h>
#include <Adafruit_Sensor.h>
#include <Adafruit_BME280.h>
#include <Adafruit_GFX.h>
#include <Adafruit_SSD1306.h>
#include <ESP32Servo.h>
#include <ArduinoJson.h>
#include <LittleFS.h>
#include <WebServer.h>
#include <time.h>

const char* WIFI_SSID     = "Glide_Resident";
const char* WIFI_PASSWORD = "WoozyUserCurse";

const char* MQTT_BROKER   = "k8903fca.ala.eu-central-1.emqxsl.com";
const int   MQTT_PORT     = 8883;
const char* MQTT_USERNAME = "esp32_window";
const char* MQTT_PASSWORD = "ImperialIoT2026!";

const char* TOPIC_PROBES    = "imperial/dese71003/window/probes";
const char* TOPIC_TELEMETRY = "imperial/dese71003/window/telemetry";
const char* TOPIC_ACTUATOR  = "imperial/dese71003/window/servo";

#define SERVO_PIN     18
#define SCREEN_WIDTH  128
#define SCREEN_HEIGHT 64
#define OLED_ADDR     0x3C

Adafruit_BME280 bme;
Adafruit_SSD1306 display(SCREEN_WIDTH, SCREEN_HEIGHT, &Wire, -1);
Servo curtainServo;
WiFiClientSecure espClient;
PubSubClient mqttClient(espClient);
WebServer server(80);

float t_p1 = 17.5, t_p2 = 20.0, t_p3 = 22.0, t_p4 = 19.5, t_p5 = 24.5;
float t_room = 25.0, rh_room = 42.0, pressure = 1012.0;
int currentServoAngle = 0;
String servoStateStr  = "OPEN";
String controlMode    = "AUTO";
String oledActionMsg  = "SYSTEM READY";
bool oledReady        = false;
bool manualVentAlert  = false;

unsigned long lastFastPublish = 0;
unsigned long lastFlashLog    = 0;
const unsigned long FAST_PUB_MS  = 5000;
const unsigned long FLASH_LOG_MS = 60000;

float computeDewPoint(float tempC, float rh) {
  float rhSafe = constrain(rh, 1.0, 100.0);
  float alpha = ((17.27 * tempC) / (237.7 + tempC)) + log(rhSafe / 100.0);
  return (237.7 * alpha) / (17.27 - alpha);
}

void updateOLED() {
  if (!oledReady) return;
  float deltaT = t_room - t_p2;
  float qWatts = 2.8 * deltaT * 3.9;
  float dewPt  = computeDewPoint(t_room, rh_room);
  float margin = t_p1 - dewPt;

  if (manualVentAlert || margin < 1.0) {
    oledActionMsg = "!! OPEN VENT !!";
  } else if (servoStateStr == "CLOSE") {
    oledActionMsg = ">> CLOSE BLIND";
  } else {
    oledActionMsg = ">> OPEN BLIND";
  }

  display.clearDisplay();
  display.setTextColor(SSD1306_WHITE);

  display.fillRect(0, 0, 128, 14, SSD1306_WHITE);
  display.setTextColor(SSD1306_BLACK);
  display.setTextSize(1);
  display.setCursor(4, 3);
  display.print("THERMAL AUDIT [");
  display.print(controlMode == "AUTO" ? "AUTO" : "MAN");
  display.print("]");

  display.setTextColor(SSD1306_WHITE);
  display.setCursor(0, 18);
  display.printf("Room:%.1fC  RH:%.0f%%", t_room, rh_room);

  display.setCursor(0, 29);
  display.printf("Gls1:%.1fC  Gls2:%.1fC", t_p1, t_p2);

  display.setCursor(0, 40);
  display.printf("Loss:%.0fW  Mgn:%.1fC", qWatts, margin);

  display.drawLine(0, 50, 128, 50, SSD1306_WHITE);
  display.setCursor(2, 54);
  display.setTextSize(1);
  display.print(oledActionMsg);
  display.display();
}

void setServoPosition(String state) {
  if (state == "OPEN") {
    curtainServo.write(0);
    currentServoAngle = 0;
    servoStateStr = "OPEN";
  } else if (state == "CLOSE") {
    curtainServo.write(90);
    currentServoAngle = 90;
    servoStateStr = "CLOSE";
  }
  updateOLED();
}

void mqttCallback(char* topic, byte* payload, unsigned int length) {
  String msg = "";
  for (unsigned int i = 0; i < length; i++) msg += (char)payload[i];
  msg.trim();

  if (String(topic) == TOPIC_PROBES) {
    JsonDocument doc;
    if (!deserializeJson(doc, msg)) {
      if (doc["t_probe_1"] > 0) t_p1 = doc["t_probe_1"];
      if (doc["t_probe_2"] > 0) t_p2 = doc["t_probe_2"];
      if (doc["t_probe_3"] > 0) t_p3 = doc["t_probe_3"];
      if (doc["t_probe_4"] > 0) t_p4 = doc["t_probe_4"];
      if (doc["t_probe_5"] > 0) t_p5 = doc["t_probe_5"];
      updateOLED();
    }
  } else if (String(topic) == TOPIC_ACTUATOR) {
    Serial.println("📩 Dashboard Command: " + msg);
    if (msg == "OPEN") {
      controlMode = "MANUAL";
      manualVentAlert = false;
      setServoPosition("OPEN");
    } else if (msg == "CLOSE") {
      controlMode = "MANUAL";
      manualVentAlert = false;
      setServoPosition("CLOSE");
    } else if (msg == "AUTO") {
      controlMode = "AUTO";
      manualVentAlert = false;
      updateOLED();
    } else if (msg == "VENT_ALERT") {
      manualVentAlert = true;
      updateOLED();
    }
  }
}

void setupWebServer() {
  server.on("/", HTTP_GET, []() {
    String html = "<html><body style='font-family:sans-serif;max-width:600px;margin:30px auto;'>";
    html += "<h2>🏠 DESE71003 Desk Node (OLED + Servo V2)</h2>";
    html += "<p><b>Room:</b> " + String(t_room,2) + " &deg;C | <b>RH:</b> " + String(rh_room,1) + "%</p>";
    html += "<p><b>Mode:</b> " + controlMode + " | <b>Servo:</b> " + servoStateStr + " (" + String(currentServoAngle) + "&deg;)</p>";
    html += "<p><a href='/download'>⬇️ Download Flash CSV</a></p></body></html>";
    server.send(200, "text/html", html);
  });
  server.on("/download", HTTP_GET, []() {
    if (LittleFS.exists("/backup_log.csv")) {
      File f = LittleFS.open("/backup_log.csv", "r");
      server.sendHeader("Content-Disposition", "attachment; filename=esp32_backup_log.csv");
      server.streamFile(f, "text/csv");
      f.close();
    } else {
      server.send(404, "text/plain", "No log file found.");
    }
  });
  server.begin();
}

String getFormattedTime() {
  struct tm timeinfo;
  if (!getLocalTime(&timeinfo)) return String(millis() / 1000);
  char buf[25];
  strftime(buf, sizeof(buf), "%Y-%m-%d %H:%M:%S", &timeinfo);
  return String(buf);
}

void setupWiFi() {
  WiFi.mode(WIFI_AP_STA);
  WiFi.softAP("Window-Audit", "imperial123");
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
  int tries = 0;
  while (WiFi.status() != WL_CONNECTED && tries < 30) {
    delay(500);
    Serial.print(".");
    tries++;
  }
  Serial.println("\n✅ Wi-Fi Ready!");
  configTime(0, 0, "pool.ntp.org", "time.nist.gov");
}

void reconnectMQTT() {
  if (!mqttClient.connected()) {
    String clientId = "ESP32-DeskNode2-" + String(random(0xffff), HEX);
    if (mqttClient.connect(clientId.c_str(), MQTT_USERNAME, MQTT_PASSWORD)) {
      mqttClient.subscribe(TOPIC_PROBES);
      mqttClient.subscribe(TOPIC_ACTUATOR);
      Serial.println("☁️ EMQX Connected!");
    }
  }
}

void setup() {
  Serial.begin(115200);
  delay(500);
  LittleFS.begin(true);

  Wire.begin(21, 22);
  if (!bme.begin(0x76)) bme.begin(0x77);

  if (display.begin(SSD1306_SWITCHCAPVCC, OLED_ADDR)) {
    oledReady = true;
    display.clearDisplay();
    display.setTextSize(1);
    display.setTextColor(SSD1306_WHITE);
    display.setCursor(10, 25);
    display.println("Window Auditor V2");
    display.setCursor(10, 40);
    display.println("Testing Servo...");
    display.display();
    Serial.println("✅ OLED Display Initialized (0x3C)!");
  } else {
    Serial.println("❌ OLED not found! Check VCC(3.3V), GND, SDA(21), SCL(22).");
  }

  ESP32PWM::allocateTimer(0);
  curtainServo.setPeriodHertz(50);
  curtainServo.attach(SERVO_PIN, 500, 2400);
  curtainServo.write(0);
  delay(600);
  curtainServo.write(90);
  delay(600);
  curtainServo.write(0);
  currentServoAngle = 0;
  servoStateStr = "OPEN";

  setupWiFi();
  setupWebServer();
  espClient.setInsecure();
  mqttClient.setServer(MQTT_BROKER, MQTT_PORT);
  mqttClient.setCallback(mqttCallback);
  mqttClient.setBufferSize(1024);
  updateOLED();
}

void loop() {
  server.handleClient();
  if (WiFi.status() == WL_CONNECTED) {
    if (!mqttClient.connected()) reconnectMQTT();
    mqttClient.loop();
  }

  unsigned long now = millis();

  if (now - lastFastPublish >= FAST_PUB_MS) {
    lastFastPublish = now;

    t_room   = bme.readTemperature();
    rh_room  = bme.readHumidity();
    pressure = bme.readPressure() / 100.0F;

    if (controlMode == "AUTO") {
      float deltaT = t_room - t_p2;
      if (deltaT >= 6.0 && servoStateStr != "CLOSE") {
        setServoPosition("CLOSE");
      } else if (deltaT < 5.5 && servoStateStr != "OPEN") {
        setServoPosition("OPEN");
      }
    }

    updateOLED();

    if (mqttClient.connected()) {
      JsonDocument doc;
      doc["timestamp"]    = getFormattedTime();
      doc["t_room"]       = serialized(String(t_room, 2));
      doc["rh_room"]      = serialized(String(rh_room, 2));
      doc["pressure"]     = serialized(String(pressure, 2));
      doc["t_probe_1"]    = serialized(String(t_p1, 2));
      doc["t_probe_2"]    = serialized(String(t_p2, 2));
      doc["t_probe_3"]    = serialized(String(t_p3, 2));
      doc["t_probe_4"]    = serialized(String(t_p4, 2));
      doc["t_probe_5"]    = serialized(String(t_p5, 2));
      doc["servo_angle"]  = currentServoAngle;
      doc["servo_state"]  = servoStateStr;
      doc["control_mode"] = controlMode;

      char jsonBuffer[512];
      serializeJson(doc, jsonBuffer);
      if (mqttClient.publish(TOPIC_TELEMETRY, (const uint8_t*)jsonBuffer, strlen(jsonBuffer), true)) {
        Serial.println("🚀 Live packet sent to Dashboard!");
      } else {
        Serial.println("❌ MQTT Publish Failed!");
      }
    }
  }

  if (now - lastFlashLog >= FLASH_LOG_MS) {
    lastFlashLog = now;
    File f = LittleFS.open("/backup_log.csv", "a");
    if (f) {
      f.printf("%s,%.2f,%.2f,%.2f,%.2f,%.2f,%.2f,%.2f,%.2f,%s\n",
               getFormattedTime().c_str(), t_room, rh_room, pressure,
               t_p1, t_p2, t_p3, t_p4, t_p5, servoStateStr.c_str());
      f.close();
    }
  }
}