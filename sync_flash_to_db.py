import os
import sqlite3
import pandas as pd
import numpy as np
import requests

CANDIDATE_INPUTS = ["esp32_backup_log FINAL.csv", "esp32_backup_log.csv"]
MERGED_CSV_OUT   = "sensor_log.csv"
EVENTS_CSV_OUT   = "room_events.csv"
DB_FILE          = "thermal_audit.db"

LATITUDE         = 51.5136
LONGITUDE        = -0.2248
WINDOW_AREA_M2   = 3.0 * 1.3
U_VALUE_DOUBLE   = 2.8
EMA_ALPHA        = 0.3

ROOM_EVENTS = [
    ("2026-11-10 23:05:00", "OPEN",   4.0, "CLOSED", "Window open (20mm), Heater 4, Blind 95% closed"),
    ("2026-11-11 06:20:00", "CLOSED", 0.0, "CLOSED", "Window closed, Heater off, Blind closed"),
    ("2026-11-11 08:15:00", "CLOSED", 0.0, "OPEN",   "Window closed, Heater off, Blind open"),
    ("2026-11-11 15:15:00", "CLOSED", 3.5, "OPEN",   "Window closed, Heater 3.5, Blind open"),
    ("2026-11-11 16:42:00", "CLOSED", 3.5, "CLOSED", "Window closed, Heater 3.5, Blind closed"),
    ("2026-11-11 23:00:00", "OPEN",   4.0, "OPEN",   "Window open, Heater 4, Blind open"),
    ("2026-11-12 06:15:00", "CLOSED", 4.0, "CLOSED", "Window closed, Heater 4, Blind closed"),
    ("2026-11-12 08:30:00", "CLOSED", 0.0, "OPEN",   "Window closed, Heater off, Blind open"),
    ("2026-11-12 19:30:00", "CLOSED", 0.0, "CLOSED", "Window closed, Heater off, Blind closed"),
    ("2026-11-12 20:23:00", "CLOSED", 3.5, "CLOSED", "Window closed, Heater 3.5, Blind closed"),
    ("2026-11-13 00:40:00", "OPEN",   5.0, "OPEN",   "Window open, Heater 5, Blind open"),
    ("2026-11-13 07:40:00", "CLOSED", 5.0, "OPEN",   "Window closed, Heater 5, Blind open"),
    ("2026-11-13 10:37:00", "CLOSED", 0.0, "OPEN",   "Window closed, Heater off, Blind open"),
    ("2026-11-13 16:30:00", "CLOSED", 0.0, "CLOSED", "Window closed, Heater off, Blind closed"),
    ("2026-11-13 18:10:00", "CLOSED", 3.5, "CLOSED", "Window closed, Heater 3.5, Blind closed"),
    ("2026-11-14 00:23:00", "CLOSED", 5.0, "CLOSED", "Window closed, Heater 5, Blind closed"),
    ("2026-11-14 01:25:00", "OPEN",   5.0, "OPEN",   "Window open, Heater 5, Blind open"),
    ("2026-11-14 08:52:00", "CLOSED", 5.0, "OPEN",   "Window closed, Heater 5, Blind open"),
    ("2026-11-14 11:35:00", "CLOSED", 4.0, "CLOSED", "Window closed, Heater 4, Blind closed"),
    ("2026-11-14 13:37:00", "CLOSED", 4.0, "OPEN",   "Window closed, Heater 4, Blind open"),
    ("2026-11-14 14:03:00", "CLOSED", 4.0, "CLOSED", "Window closed, Heater 4, Blind closed"),
    ("2026-11-14 19:23:00", "OPEN",   5.0, "OPEN",   "Window open, Heater 5, Blind open"),
    ("2026-11-15 09:06:00", "CLOSED", 4.0, "OPEN",   "Window closed, Heater 4, Blind open"),
    ("2026-11-15 15:58:00", "CLOSED", 4.0, "CLOSED", "Window closed, Heater 4, Blind closed"),
    ("2026-11-16 01:05:00", "CLOSED", 3.5, "CLOSED", "Window closed, Heater 3.5, Blind closed"),
    ("2026-11-16 08:57:00", "CLOSED", 4.0, "OPEN",   "Window closed, Heater 4, Blind open"),
    ("2026-11-16 10:52:00", "CLOSED", 4.0, "CLOSED", "Window closed, Heater 4, Blind closed"),
    ("2026-11-16 12:50:00", "CLOSED", 0.0, "CLOSED", "Window closed, Heater off, Blind closed"),
    ("2026-11-16 17:45:00", "CLOSED", 4.0, "CLOSED", "Window closed, Heater 4, Blind closed"),
    ("2026-11-17 08:57:00", "CLOSED", 4.0, "OPEN",   "Window closed, Heater 4, Blind open"),
    ("2026-11-17 09:18:00", "CLOSED", 3.5, "CLOSED", "Window closed, Heater 3.5, Blind closed"),
    ("2026-11-17 11:22:00", "CLOSED", 0.0, "OPEN",   "Window closed, Heater off, Blind open"),
    ("2026-11-17 15:07:00", "CLOSED", 3.5, "CLOSED", "Window closed, Heater 3.5, Blind closed"),
    ("2026-11-17 20:45:00", "CLOSED", 0.0, "CLOSED", "Window closed, Heater off, Blind closed"),
]

def compute_dew_point(t_room, rh_room):
    a, b = 17.27, 237.7
    rh_safe = np.clip(rh_room, 1.0, 100.0)
    alpha = ((a * t_room) / (b + t_room)) + np.log(rh_safe / 100.0)
    return np.round((b * alpha) / (a - alpha), 2)

def fetch_open_meteo_history(start_date_str, end_date_str):
    endpoints = [
        "https://archive-api.open-meteo.com/v1/archive",
        "https://api.open-meteo.com/v1/forecast"
    ]
    for base_url in endpoints:
        try:
            url = (
                f"{base_url}?latitude={LATITUDE}&longitude={LONGITUDE}"
                f"&hourly=temperature_2m,wind_speed_10m,shortwave_radiation"
                f"&wind_speed_unit=ms&start_date={start_date_str}&end_date={end_date_str}&timezone=GMT"
            )
            print(f"🌦️ Fetching Open-Meteo Weather from {base_url}...")
            resp = requests.get(url, timeout=12)
            resp.raise_for_status()
            hourly = resp.json()["hourly"]
            wdf = pd.DataFrame({
                "weather_dt": pd.to_datetime(hourly["time"]),
                "t_outdoor": pd.to_numeric(hourly["temperature_2m"], errors="coerce"),
                "wind_speed": pd.to_numeric(hourly["wind_speed_10m"], errors="coerce"),
                "solar_irradiance": pd.to_numeric(hourly["shortwave_radiation"], errors="coerce")
            }).dropna()
            if not wdf.empty:
                print(f"✅ Retrieved {len(wdf)} hourly London weather records!")
                return wdf.sort_values("weather_dt")
        except Exception as e:
            print(f"⚠️ Endpoint warning ({base_url}): {e}")
    raise RuntimeError("Could not reach Open-Meteo API. Check internet connection.")

def sync_and_process():
    input_file = next((f for f in CANDIDATE_INPUTS if os.path.exists(f)), None)
    if not input_file:
        print(f"❌ Could not find {CANDIDATE_INPUTS} in this folder!")
        return

    print(f"📂 Loading '{input_file}'...")
    df = pd.read_csv(input_file)
    df["dt"] = pd.to_datetime(df["timestamp"], errors="coerce")
    df = df.dropna(subset=["dt"]).sort_values("dt").reset_index(drop=True)

    ev_df = pd.DataFrame(ROOM_EVENTS, columns=["timestamp", "window_state", "heater_setting", "blind_state", "notes"])
    ev_df.to_csv(EVENTS_CSV_OUT, index=False)
    ev_df["ev_dt"] = pd.to_datetime(ev_df["timestamp"])

    df = pd.merge_asof(
        df, ev_df[["ev_dt", "window_state", "heater_setting", "blind_state"]],
        left_on="dt", right_on="ev_dt", direction="backward"
    )

    probe_cols = ["t_probe_1", "t_probe_2", "t_probe_3", "t_probe_4", "t_probe_5"]
    same_prev = (df[probe_cols].diff().abs().sum(axis=1) == 0)
    runs = (same_prev != same_prev.shift()).cumsum()
    run_sizes = same_prev.groupby(runs).transform("size")
    df["probe_stale"] = ((same_prev) & (run_sizes >= 30)).astype(int)

    start_date = df["dt"].min().strftime("%Y-%m-%d")
    end_date   = df["dt"].max().strftime("%Y-%m-%d")
    weather_df = fetch_open_meteo_history(start_date, end_date)
    df = pd.merge_asof(df, weather_df, left_on="dt", right_on="weather_dt", direction="nearest")

    df["t_room_ema"]  = df["t_room"].ewm(alpha=EMA_ALPHA, adjust=False).mean().round(2)
    df["t_glass_ema"] = df["t_probe_2"].ewm(alpha=EMA_ALPHA, adjust=False).mean().round(2)
    df["t_bot_ema"]   = df["t_probe_1"].ewm(alpha=EMA_ALPHA, adjust=False).mean().round(2)

    df["delta_t"]             = (df["t_room_ema"] - df["t_glass_ema"]).round(2)
    df["strat_top_bot"]       = (df["t_probe_3"] - df["t_probe_1"]).round(2)
    df["dew_point"]           = compute_dew_point(df["t_room_ema"], df["rh_room"])
    df["condensation_margin"] = (df["t_bot_ema"] - df["dew_point"]).round(2)
    df["q_loss_wm2"]          = (U_VALUE_DOUBLE * df["delta_t"]).round(2)
    df["q_total_watts"]       = (df["q_loss_wm2"] * WINDOW_AREA_M2).round(2)
    df["q_net_wm2"]           = (df["solar_irradiance"] - df["q_loss_wm2"]).round(2)

    df["recommended_action"] = np.where(
        df["condensation_margin"] < 1.0, "OPEN_VENT",
        np.where(df["q_net_wm2"] > 15.0, "OPEN_BLIND", "CLOSE_BLIND")
    )

    cols = [
        "timestamp", "t_room", "t_room_ema", "rh_room", "pressure",
        "t_probe_1", "t_probe_2", "t_probe_3", "t_probe_4", "t_probe_5",
        "t_glass_ema", "t_bot_ema", "t_outdoor", "wind_speed", "solar_irradiance",
        "delta_t", "strat_top_bot", "dew_point", "condensation_margin",
        "q_loss_wm2", "q_total_watts", "q_net_wm2", "servo_state",
        "recommended_action", "window_state", "heater_setting", "blind_state", "probe_stale"
    ]
    final_df = df[cols]
    final_df.to_csv(MERGED_CSV_OUT, index=False)

    conn = sqlite3.connect(DB_FILE)
    final_df.to_sql("telemetry", conn, if_exists="replace", index=False)
    conn.close()

    live_pct = (1 - final_df["probe_stale"].mean()) * 100
    print(f"✅ SUCCESS! Synced {len(final_df)} rows ({live_pct:.1f}% live Node 1 coverage) into '{DB_FILE}' & '{MERGED_CSV_OUT}'!")

if __name__ == "__main__":
    sync_and_process()