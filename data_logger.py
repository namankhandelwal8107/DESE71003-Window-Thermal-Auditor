import ssl
import json
import time
import math
import sqlite3
import csv
import os
from datetime import datetime
import requests
import paho.mqtt.client as mqtt

MQTT_BROKER   = "k8903fca.ala.eu-central-1.emqxsl.com"
MQTT_PORT     = 8883
MQTT_USERNAME = "esp32_window"
MQTT_PASSWORD = "ImperialIoT2026!"

TOPIC_TELEMETRY = "imperial/dese71003/window/telemetry"
TOPIC_ACTUATOR  = "imperial/dese71003/window/servo"

LATITUDE  = 51.5136
LONGITUDE = -0.2248

WINDOW_AREA_M2 = 3.0 * 1.3
U_VALUE_DOUBLE = 2.8
EMA_ALPHA      = 0.3

DB_FILE  = "thermal_audit.db"
CSV_FILE = "sensor_log.csv"

weather_cache = {
    "t_outdoor": 12.0,
    "wind_speed": 3.0,
    "solar_irradiance": 0.0,
    "last_fetch": 0
}
ema_state = {
    "t_room_ema": None,
    "t_glass_ema": None
}
last_servo_command = None

def init_storage():
    conn = sqlite3.connect(DB_FILE)
    cursor = conn.cursor()
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS telemetry (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp TEXT,
            t_room REAL,
            t_room_ema REAL,
            rh_room REAL,
            pressure REAL,
            t_probe_1 REAL,
            t_probe_2 REAL,
            t_probe_3 REAL,
            t_probe_4 REAL,
            t_probe_5 REAL,
            t_glass_ema REAL,
            t_outdoor REAL,
            wind_speed REAL,
            solar_irradiance REAL,
            delta_t REAL,
            dew_point REAL,
            condensation_margin REAL,
            q_loss_wm2 REAL,
            q_total_watts REAL,
            q_net_wm2 REAL,
            servo_state TEXT
        )
    """)
    conn.commit()
    conn.close()

    if not os.path.exists(CSV_FILE):
        with open(CSV_FILE, mode="w", newline="") as f:
            writer = csv.writer(f)
            writer.writerow([
                "timestamp", "t_room", "t_room_ema", "rh_room", "pressure",
                "t_probe_1", "t_probe_2", "t_probe_3", "t_probe_4", "t_probe_5",
                "t_glass_ema", "t_outdoor", "wind_speed", "solar_irradiance",
                "delta_t", "dew_point", "condensation_margin",
                "q_loss_wm2", "q_total_watts", "q_net_wm2", "servo_state"
            ])

def get_london_weather():
    now = time.time()
    if now - weather_cache["last_fetch"] > 900 or weather_cache["last_fetch"] == 0:
        try:
            url = (
                f"https://api.open-meteo.com/v1/forecast?"
                f"latitude={LATITUDE}&longitude={LONGITUDE}"
                f"&current=temperature_2m,wind_speed_10m,shortwave_radiation"
                f"&wind_speed_unit=ms"
            )
            response = requests.get(url, timeout=5)
            if response.status_code == 200:
                data = response.json().get("current", {})
                weather_cache["t_outdoor"]        = float(data.get("temperature_2m", 12.0))
                weather_cache["wind_speed"]       = float(data.get("wind_speed_10m", 3.0))
                weather_cache["solar_irradiance"] = float(data.get("shortwave_radiation", 0.0))
                weather_cache["last_fetch"]       = now
                print(f"🌦️ [Open-Meteo API Updated] Outdoor: {weather_cache['t_outdoor']}°C | "
                      f"Wind: {weather_cache['wind_speed']} m/s | Solar: {weather_cache['solar_irradiance']} W/m²")
        except Exception as e:
            print(f"⚠️ Weather API Warning (using cached values): {e}")
    return weather_cache

def compute_dew_point(t_room, rh_room):
    a = 17.27
    b = 237.7
    rh_safe = max(1.0, min(100.0, rh_room))
    alpha = ((a * t_room) / (b + t_room)) + math.log(rh_safe / 100.0)
    return round((b * alpha) / (a - alpha), 2)

def on_connect(client, userdata, flags, rc, properties=None):
    if rc == 0:
        print("✅ Connected to EMQX Cloud Broker! Listening for ESP32 data...")
        client.subscribe(TOPIC_TELEMETRY)
    else:
        print(f"❌ Connection failed with code {rc}")

def on_message(client, userdata, msg):
    global last_servo_command
    try:
        payload = json.loads(msg.payload.decode("utf-8"))
        timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        t_room   = float(payload.get("t_room", 20.0))
        rh_room  = float(payload.get("rh_room", 50.0))
        pressure = float(payload.get("pressure", 1013.0))

        t_p1 = float(payload.get("t_probe_1", t_room - 3.0))
        t_p2 = float(payload.get("t_probe_2", t_p1))
        t_p3 = float(payload.get("t_probe_3", t_p1))
        t_p4 = float(payload.get("t_probe_4", t_p1))
        t_p5 = float(payload.get("t_probe_5", t_p1))

        t_glass_raw = t_p2 if "t_probe_2" in payload else t_p1

        if ema_state["t_room_ema"] is None:
            ema_state["t_room_ema"]  = t_room
            ema_state["t_glass_ema"] = t_glass_raw
        else:
            ema_state["t_room_ema"]  = round(EMA_ALPHA * t_room + (1 - EMA_ALPHA) * ema_state["t_room_ema"], 2)
            ema_state["t_glass_ema"] = round(EMA_ALPHA * t_glass_raw + (1 - EMA_ALPHA) * ema_state["t_glass_ema"], 2)

        t_room_smooth  = ema_state["t_room_ema"]
        t_glass_smooth = ema_state["t_glass_ema"]

        weather = get_london_weather()
        t_out   = weather["t_outdoor"]
        wind    = weather["wind_speed"]
        solar   = weather["solar_irradiance"]

        delta_t       = round(t_room_smooth - t_glass_smooth, 2)
        dew_point     = compute_dew_point(t_room_smooth, rh_room)
        cond_margin   = round(t_glass_smooth - dew_point, 2)
        q_loss_wm2    = round(U_VALUE_DOUBLE * delta_t, 2)
        q_total_watts = round(q_loss_wm2 * WINDOW_AREA_M2, 2)
        q_net_wm2     = round(solar - q_loss_wm2, 2)

        if q_net_wm2 > 15.0:
            desired_servo = "OPEN"
        elif q_net_wm2 <= 0 and (wind > 4.0 or delta_t > 2.5):
            desired_servo = "CLOSE"
        else:
            desired_servo = last_servo_command if last_servo_command else "OPEN"

        if desired_servo != last_servo_command:
            client.publish(TOPIC_ACTUATOR, desired_servo)
            last_servo_command = desired_servo
            print(f"⚙️ [ACTUATOR COMMAND SENT] -> Curtains: {desired_servo}")

        if cond_margin < 1.0:
            print("🚨 ALERT: Condensation Imminent! Margin < 1.0°C -> Open Trickle Vent!")

        row_data = (
            timestamp, t_room, t_room_smooth, rh_room, pressure,
            t_p1, t_p2, t_p3, t_p4, t_p5,
            t_glass_smooth, t_out, wind, solar,
            delta_t, dew_point, cond_margin,
            q_loss_wm2, q_total_watts, q_net_wm2, desired_servo
        )

        conn = sqlite3.connect(DB_FILE)
        cursor = conn.cursor()
        cursor.execute("""
            INSERT INTO telemetry (
                timestamp, t_room, t_room_ema, rh_room, pressure,
                t_probe_1, t_probe_2, t_probe_3, t_probe_4, t_probe_5,
                t_glass_ema, t_outdoor, wind_speed, solar_irradiance,
                delta_t, dew_point, condensation_margin,
                q_loss_wm2, q_total_watts, q_net_wm2, servo_state
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, row_data)
        conn.commit()
        conn.close()

        with open(CSV_FILE, mode="a", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(row_data)

        print(f"💾 [{timestamp}] Logged! Room: {t_room_smooth}°C | Glass: {t_glass_smooth}°C | "
              f"Outdoor: {t_out}°C | Loss: {q_total_watts}W | Margin: {cond_margin}°C | Servo: {desired_servo}")

    except Exception as e:
        print(f"❌ Error processing message: {e}")

if __name__ == "__main__":
    print("🚀 Starting Window Thermal Auditor Ingestion Pipeline...")
    init_storage()
    get_london_weather()

    try:
        client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
    except AttributeError:
        client = mqtt.Client()

    client.username_pw_set(MQTT_USERNAME, MQTT_PASSWORD)
    client.tls_set(cert_reqs=ssl.CERT_NONE)
    client.tls_insecure_set(True)

    client.on_connect = on_connect
    client.on_message = on_message

    client.connect(MQTT_BROKER, MQTT_PORT, 60)
    client.loop_forever()