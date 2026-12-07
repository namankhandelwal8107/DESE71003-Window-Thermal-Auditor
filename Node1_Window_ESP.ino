#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <PubSubClient.h>
#include <OneWire.h>
#include <DallasTemperature.h>
#include <ArduinoJson.h>

const char* WIFI_SSID     = "Glide_Resident";
const char* WIFI_PASSWORD = "WoozyUserCurse";

const char* MQTT_BROKER   = "k8903fca.ala.eu-central-1.emqxsl.com";
const int   MQTT_PORT     = 8883;
const char* MQTT_USERNAME = "esp32_window";
const char* MQTT_PASSWORD = "ImperialIoT2026!";

const char* TOPIC_PROBES  = "imperial/dese71003/window/probes";

#define DS18B20_PIN 4
OneWire oneWire(DS18B20_PIN);
DallasTemperature dsSensors(&oneWire);

WiFiClientSecure espClient;
PubSubClient mqttClient(espClient);

unsigned long lastPublishTime = 0;
const unsigned long PUBLISH_INTERVAL_MS = 60000;

void setupWiFi() {
  Serial.print("📡 [Node 1] Connecting to Wi-Fi");
  WiFi.mode(WIFI_STA);
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
  while (WiFi.status() != WL_CONNECTED) {
    delay(500);
    Serial.print(".");
  }
  Serial.println("\n✅ [Node 1] Wi-Fi Connected! IP: " + WiFi.localIP().toString());
}

void reconnectMQTT() {
  while (!mqttClient.connected()) {
    Serial.print("☁️ [Node 1] Connecting to EMQX...");
    String clientId = "ESP32-WindowNode1-" + String(random(0xffff), HEX);
    if (mqttClient.connect(clientId.c_str(), MQTT_USERNAME, MQTT_PASSWORD)) {
      Serial.println(" ✅ Connected!");
    } else {
      Serial.print(" ❌ Failed, rc=");
      Serial.println(mqttClient.state());
      delay(5000);
    }
  }
}

void publishProbes() {
  dsSensors.requestTemperatures();
  int count = dsSensors.getDeviceCount();

  JsonDocument doc;
  doc["probe_count"] = count;

  for (int i = 0; i < 5; i++) {
    float tempC = (i < count) ? dsSensors.getTempCByIndex(i) : -127.0;
    String key = "t_probe_" + String(i + 1);
    doc[key] = (tempC != -127.00 && tempC > -50.0) ? serialized(String(tempC, 2)) : serialized(String(0.00, 2));
  }

  char buffer[256];
  serializeJson(doc, buffer);

  if (mqttClient.publish(TOPIC_PROBES, (const uint8_t*)buffer, strlen(buffer), true)) {
    Serial.print("🪟 [Node 1 -> Cloud] Published 5 Probes: ");
    Serial.println(buffer);
  }
}

void setup() {
  Serial.begin(115200);
  delay(1000);
  dsSensors.begin();
  Serial.print("🌡️ Found ");
  Serial.print(dsSensors.getDeviceCount());
  Serial.println(" DS18B20 Probes on GPIO 4.");

  setupWiFi();
  espClient.setInsecure();
  mqttClient.setServer(MQTT_BROKER, MQTT_PORT);
  reconnectMQTT();
  publishProbes();
}

void loop() {
  if (WiFi.status() != WL_CONNECTED) setupWiFi();
  if (!mqttClient.connected()) reconnectMQTT();
  mqttClient.loop();

  unsigned long now = millis();
  if (now - lastPublishTime >= PUBLISH_INTERVAL_MS) {
    lastPublishTime = now;
    publishProbes();
  }
}