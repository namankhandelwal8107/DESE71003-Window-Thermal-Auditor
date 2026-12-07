import os
import ssl
import json
import math
import time
import sqlite3
import requests
import pandas as pd
import numpy as np
from scipy.integrate import trapezoid
from scipy.signal import correlate
from scipy.stats import linregress
import paho.mqtt.client as mqtt
import streamlit as st
import matplotlib.pyplot as plt
import matplotlib.dates as mdates

MQTT_BROKER     = "k8903fca.ala.eu-central-1.emqxsl.com"
MQTT_PORT       = 8883
MQTT_USERNAME   = "esp32_window"
MQTT_PASSWORD   = "ImperialIoT2026!"

TOPIC_TELEMETRY = "imperial/dese71003/window/telemetry"
TOPIC_ACTUATOR  = "imperial/dese71003/window/servo"

DB_FILE         = "thermal_audit.db"
CSV_FILE        = "sensor_log.csv"
UK_TARIFF_GBP   = 0.24
WINDOW_AREA_M2  = 3.9
U_VALUE_DOUBLE  = 2.8

st.set_page_config(
    page_title="Window Thermal Auditor | DESE71003",
    page_icon="🏠",
    layout="wide"
)

@st.cache_resource
def get_mqtt_store():
    store = {"packet": None, "connected": False, "history": []}

    try:
        client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
    except AttributeError:
        client = mqtt.Client()

    def on_connect(c, userdata, flags, rc, props=None):
        if rc == 0:
            store["connected"] = True
            c.subscribe(TOPIC_TELEMETRY)

    def on_message(c, userdata, msg):
        try:
            data = json.loads(msg.payload.decode("utf-8"))
            data["received_at"] = time.strftime("%H:%M:%S")
            store["packet"] = data
            store["history"].append(data)
            if len(store["history"]) > 60:
                store["history"].pop(0)
        except Exception:
            pass

    client.username_pw_set(MQTT_USERNAME, MQTT_PASSWORD)
    client.tls_set(cert_reqs=ssl.CERT_NONE)
    client.tls_insecure_set(True)
    client.on_connect = on_connect
    client.on_message = on_message
    try:
        client.connect(MQTT_BROKER, MQTT_PORT, 60)

        client.loop_start()
    except Exception:
        pass
    return client, store


@st.cache_data(ttl=600)
def get_live_london_weather():
    try:
        url = (
            "https://api.open-meteo.com/v1/forecast?latitude=51.5136&longitude=-0.2248"
            "&current=temperature_2m,wind_speed_10m,shortwave_radiation&wind_speed_unit=ms"
        )
        r = requests.get(url, timeout=5).json().get("current", {})
        return {
            "t_outdoor": float(r.get("temperature_2m", 10.0)),
            "wind_speed": float(r.get("wind_speed_10m", 3.5)),
            "solar": float(r.get("shortwave_radiation", 0.0))
        }
    except Exception:
        return {"t_outdoor": 10.0, "wind_speed": 3.5, "solar": 0.0}

def calc_dew_point(t_c, rh):
    rh_s = max(1.0, min(100.0, rh))
    alpha = ((17.27 * t_c) / (237.7 + t_c)) + math.log(rh_s / 100.0)
    return round((237.7 * alpha) / (17.27 - alpha), 2)

@st.cache_data(ttl=30)
def load_historical_data():
    if os.path.exists(DB_FILE):
        conn = sqlite3.connect(DB_FILE)
        df = pd.read_sql_query("SELECT * FROM telemetry", conn)
        conn.close()
    elif os.path.exists(CSV_FILE):
        df = pd.read_csv(CSV_FILE)
    else:
        return pd.DataFrame()
    df["dt"] = pd.to_datetime(df["timestamp"], errors="coerce")
    return df.dropna(subset=["dt"]).sort_values("dt").reset_index(drop=True)

st.sidebar.title("🏠 Window Thermal Auditor")
mode = st.sidebar.radio(
    "Select Operating Mode:",
    ["🟢 Live Companion & Hardware Control", "📊 7-Day Historical Audit & DSP Lab"]
)
st.sidebar.divider()

if mode == "🟢 Live Companion & Hardware Control":
    client, live_store = get_mqtt_store()

    weather = get_live_london_weather()

    st.title("🟢 Live Room Thermal Companion & Actuator Control")
    st.caption("Real-time Dual-ESP32 telemetry over EMQX Cloud (TLS 8883) fused with live London weather.")

    auto_refresh = st.sidebar.checkbox("🔄 Auto-refresh every 5 seconds", value=False)
    if st.sidebar.button("⚡ Refresh Live Reading Now"):
        st.rerun()

    pkt = live_store["packet"]

    is_live_stream = pkt is not None
    if not is_live_stream:
        hist = load_historical_data()
        if not hist.empty:
            last = hist.iloc[-1]
            pkt = {
                "received_at": f"Offline Preview ({last['timestamp']})",
                "t_room": float(last["t_room"]), "rh_room": float(last["rh_room"]),
                "pressure": float(last["pressure"]),
                "t_probe_1": float(last["t_probe_1"]), "t_probe_2": float(last["t_probe_2"]),
                "t_probe_3": float(last["t_probe_3"]), "t_probe_4": float(last["t_probe_4"]),
                "t_probe_5": float(last["t_probe_5"]),
                "servo_state": str(last["servo_state"]), "control_mode": "PREVIEW"
            }
            st.info("📡 Waiting for live ESP32 packet from EMQX Cloud... Showing latest recorded reading below. Plug in Node 2 & turn on EMQX to stream live!")
        else:
            st.warning("No live packet or local database found yet.")
            st.stop()
    else:
        st.success(f"🟢 **LIVE STREAM ACTIVE** — Last MQTT packet received at `{pkt['received_at']}` | Mode: `{pkt.get('control_mode', 'AUTO')}`")

    t_r  = float(pkt["t_room"])
    rh   = float(pkt["rh_room"])
    p1, p2, p3, p4, p5 = float(pkt["t_probe_1"]), float(pkt["t_probe_2"]), float(pkt["t_probe_3"]), float(pkt["t_probe_4"]), float(pkt["t_probe_5"])
    delta_t   = round(t_r - p2, 2)
    q_loss    = round(U_VALUE_DOUBLE * delta_t, 1)
    q_watts   = round(q_loss * WINDOW_AREA_M2, 1)
    q_net     = round(weather["solar"] - q_loss, 1)
    dew_pt    = calc_dew_point(t_r, rh)
    margin    = round(p1 - dew_pt, 2)
    cost_day  = round((q_watts / 1000.0) * 24.0 * UK_TARIFF_GBP, 2)
    win_auto  = "OPEN (Draft Detected)" if p4 < 14.0 else "CLOSED (Sealed)"

    temp_pen = max(0, abs(t_r - 21.0) - 2.0) * 8
    rh_pen   = max(0, abs(rh - 50.0) - 10.0) * 1.2
    comfort  = int(max(0, min(100, round(100 - temp_pen - rh_pen))))

    servo_now = str(pkt.get("servo_state", "OPEN")).upper()
    if margin < 1.0:
        st.error(
        f"### 🚨 ACTION RIGHT NOW: CRACK 35cm SIDE VENT (CONDENSATION IMMINENT)\n"
        f"Bottom glass (`{p1:.1f}°C`) is only **`{margin:.2f}°C`** above Dew Point (`{dew_pt:.1f}°C`)."
    )
    elif servo_now == "CLOSE":
        st.warning(
        f"### 🔵 ACTION RIGHT NOW: CLOSE BLINDS TO TRAP INSULATING AIR\n"
        f"Window losing **`{q_watts:.0f} W`** (`ΔT = {delta_t:.1f}°C`, Outdoor `{weather['t_outdoor']:.1f}°C`, Wind `{weather['wind_speed']:.1f} m/s`). Est. cost: **£{cost_day:.2f}/day**."
    )
    else:
        st.success(
        f"### ☀️ ACTION RIGHT NOW: OPEN BLINDS\n"
        f"Low thermal gradient (`ΔT = {delta_t:.1f}°C`) or manual OPEN active. Solar irradiance: **`+{weather['solar']:.0f} W/m²`**."
    )

    k1, k2, k3, k4, k5, k6 = st.columns(6)
    k1.metric("🏠 Room Temp", f"{t_r:.1f} °C", f"RH: {rh:.0f}%")
    k2.metric("🪟 Glass (Bot / Mid)", f"{p1:.1f} / {p2:.1f} °C", f"Strat: +{p3-p1:.1f} °C")
    k3.metric("🔥 Window Heat Loss", f"{q_watts:.0f} W", f"£{cost_day:.2f} / day")
    k4.metric("💧 Dew Point Margin", f"{margin:+.1f} °C", f"Dew Pt: {dew_pt:.1f} °C")
    k5.metric("🌬️ Auto Vent Status", "OPEN" if p4 < 14.0 else "CLOSED", f"Probe 4: {p4:.1f} °C")
    k6.metric("🌟 ISO Comfort Score", f"{comfort} / 100", f"Servo: {pkt.get('servo_state', 'N/A')}")

    st.divider()

    st.subheader("🎛️ Live Hardware Control (Controls Desk SG90 Servo & 0.96\" OLED)")
    b1, b2, b3, b4 = st.columns(4)
    if b1.button("🔓 Force Curtain OPEN (0°)", use_container_width=True):
        client.publish(TOPIC_ACTUATOR, "OPEN")
        st.toast("Sent OPEN (0°) to Desk ESP32 Servo & OLED!")
    if b2.button("🔒 Force Curtain CLOSE (90°)", use_container_width=True):
        client.publish(TOPIC_ACTUATOR, "CLOSE")
        st.toast("Sent CLOSE (90°) to Desk ESP32 Servo & OLED!")
    if b3.button("🤖 Resume Autonomous Mode", use_container_width=True):
        client.publish(TOPIC_ACTUATOR, "AUTO")
        st.toast("Resumed AUTO physics mode on Desk ESP32!")
    if b4.button("🚨 Test Vent Alert on OLED", use_container_width=True):
        client.publish(TOPIC_ACTUATOR, "VENT_ALERT")
        st.toast("Triggered Condensation Alert banner on Desk OLED!")

    if len(live_store["history"]) > 1:
        st.subheader("📈 Live Session Trend (Last 60 Packets)")
        ldf = pd.DataFrame(live_store["history"])
        st.line_chart(ldf[["t_room", "t_probe_1", "t_probe_2", "t_probe_3", "t_probe_4"]])

    if auto_refresh:
        time.sleep(5)
        st.rerun()

else:
    df_all = load_historical_data()
    if df_all.empty:
        st.error("No database found! Run `python3 sync_flash_to_db.py` first.")
        st.stop()

    st.title("📊 7-Day Thermal Audit, Ground-Truth Validation & DSP Lab")
    st.caption(
        f"Dataset: `{df_all['dt'].min()}` to `{df_all['dt'].max()}` | "
        f"Total Records: `{len(df_all):,}` (Desk Node Uptime: `100.0%`)"
    )

    filter_stale = st.sidebar.checkbox(
        "🧹 Exclude Stale Node 1 Dropouts (Recommended for Clean DSP)", value=True
    )
    df = df_all[df_all["probe_stale"] == 0].copy() if (filter_stale and "probe_stale" in df_all.columns) else df_all.copy()

    hrs = (df_all["dt"] - df_all["dt"].iloc[0]).dt.total_seconds() / 3600.0
    total_kwh = trapezoid(df_all["q_total_watts"], hrs) / 1000.0
    weekly_cost = total_kwh * UK_TARIFF_GBP

    if "window_state" in df.columns:
        acc_p4 = ((df["t_probe_4"] < 14.0) == (df["window_state"] == "OPEN")).mean() * 100
    else:
        acc_p4 = 0.0

    m1, m2, m3, m4, m5 = st.columns(5)
    m1.metric("⚡ 7-Day Heat Loss", f"{total_kwh:.2f} kWh", f"~£{weekly_cost:.2f} / week")
    m2.metric("🌡️ Mean ΔT (Room-Glass)", f"{df['delta_t'].mean():.2f} °C", f"Max: {df['delta_t'].max():.1f} °C")
    m3.metric("📐 Vertical Stratification", f"+{df['strat_top_bot'].mean():.2f} °C", f"Peak: +{df['strat_top_bot'].max():.1f} °C")
    m4.metric("💧 Condensation Risk Mins", f"{int((df['condensation_margin'] < 1.0).sum())} min", f"Min Margin: {df['condensation_margin'].min():.2f} °C")
    m5.metric("🎯 Vent Detection Acc.", f"{acc_p4:.2f}%", "Probe 4 vs 34-Event Log")

    with st.expander("📋 Ground-Truth A/B Experimental Scorecard (Mapped to Your 34 Room Events)", expanded=True):
        c_ab1, c_ab2 = st.columns(2)
        with c_ab1:
            st.markdown("**1. Window Ventilation Impact (35 cm Panel Open vs. Closed)**")
            win_tbl = df.groupby("window_state")[["t_room", "rh_room", "t_probe_1", "t_probe_4", "strat_top_bot", "q_total_watts"]].mean().round(2)
            win_tbl.columns = ["Room (°C)", "RH (%)", "Bot Glass (°C)", "Vent Probe 4 (°C)", "Strat (°C)", "Heat Loss (W)"]
            st.dataframe(win_tbl, use_container_width=True)
        with c_ab2:
            st.markdown("**2. Blind Position Breakdown (When Window is Closed)**")
            w_closed = df[df["window_state"] == "CLOSED"]
            bld_tbl = w_closed.groupby("blind_state")[["t_room", "t_probe_1", "t_probe_2", "t_probe_5", "delta_t", "q_total_watts"]].mean().round(2)
            bld_tbl.columns = ["Room (°C)", "Bot Glass (°C)", "Mid Glass (°C)", "Cavity Probe 5 (°C)", "ΔT (°C)", "Heat Loss (W)"]
            st.dataframe(bld_tbl, use_container_width=True)

    tab1, tab2, tab3, tab4, tab5 = st.tabs([
        "📈 7-Day Timeline + Event Overlays",
        "🌡️ 5-Probe Stratification",
        "⚡ Heat Flux & Solar Fusion",
        "🔬 Lecture 4 DSP Lab (FFT / ACF / Regression)",
        "🗄️ Data Quality & Event Log"
    ])

    with tab1:
        st.subheader("7-Day Thermal Profile with Ground-Truth Window-Open Shaded Zones")
        fig, ax = plt.subplots(figsize=(12, 4.5))
        ax.plot(df_all["dt"], df_all["t_room_ema"], label="Room Temp (EMA)", color="#d62728", linewidth=1.5)
        ax.plot(df_all["dt"], df_all["t_glass_ema"], label="Glass Center (Probe 2)", color="#1f77b4", linewidth=1.3)
        ax.plot(df_all["dt"], df_all["t_bot_ema"], label="Glass Bottom (Probe 1)", color="#17becf", linewidth=1.2)
        ax.plot(df_all["dt"], df_all["dew_point"], label="Room Dew Point", color="#9467bd", linestyle="--", linewidth=1.2)
        ax.plot(df_all["dt"], df_all["t_outdoor"], label="London Outdoor (Open-Meteo)", color="#2ca02c", alpha=0.8)

        is_open = df_all["window_state"] == "OPEN"
        ax.fill_between(df_all["dt"], df_all["t_outdoor"].min() - 2, df_all["t_room"].max() + 2,
                        where=is_open, color="skyblue", alpha=0.22, label="Ground Truth: 35cm Window OPEN")

        ax.set_ylabel("Temperature (°C)")
        ax.xaxis.set_major_formatter(mdates.DateFormatter("%a %d Nov"))
        ax.grid(True, linestyle="--", alpha=0.4)
        ax.legend(loc="lower left", ncol=3, fontsize=8)
        plt.tight_layout()
        st.pyplot(fig)

    with tab2:
        col_s1, col_s2 = st.columns([2.2, 1])
        with col_s1:
            st.subheader("All 5 DS18B20 Spatial Probes Over Time")
            st.line_chart(df.set_index("dt")[["t_probe_1", "t_probe_2", "t_probe_3", "t_probe_4", "t_probe_5"]], height=360)
        with col_s2:
            st.subheader("Mean Vertical Stratification Profile")
            fig_v, ax_v = plt.subplots(figsize=(4, 4.2))
            for state, col in [("CLOSED", "#1f77b4"), ("OPEN", "#ff7f0e")]:
                sub = df[df["window_state"] == state]
                if not sub.empty:
                    vals = [sub["t_probe_1"].mean(), sub["t_probe_2"].mean(), sub["t_probe_3"].mean()]
                    ax_v.plot(vals, [0.1, 0.65, 1.2], marker="o", linewidth=2.5, label=f"Vent {state}", color=col)
            ax_v.set_yticks([0.1, 0.65, 1.2])
            ax_v.set_yticklabels(["Bottom\n(Probe 1)", "Center\n(Probe 2)", "Top\n(Probe 3)"])
            ax_v.set_xlabel("Mean Temperature (°C)")
            ax_v.set_title("Buoyant Thermal Layering")
            ax_v.legend()
            ax_v.grid(True, linestyle="--", alpha=0.5)
            st.pyplot(fig_v)

    with tab3:
        st.subheader("Conductive Heat Loss vs. Open-Meteo Solar Irradiance")
        st.area_chart(df_all.set_index("dt")[["q_loss_wm2", "solar_irradiance", "q_net_wm2"]], height=340)

        df_all["day_label"] = df_all["dt"].dt.strftime("%a %d Nov")
        daily_kwh = df_all.groupby("day_label")["q_total_watts"].apply(lambda s: s.sum() / (60.0 * 1000.0))
        st.subheader("Cumulative Heat Loss Per Day (kWh)")
        st.bar_chart(daily_kwh)

    with tab4:
        st.subheader("Lecture 4 Time-Series DSP: FFT Spectrum, Autocorrelation (ACF) & Linear Regression")
        d_col1, d_col2 = st.columns(2)

        with d_col1:
            sig = df_all["t_room_ema"].values - np.mean(df_all["t_room_ema"].values)
            n = len(sig)
            freqs_cpd = np.fft.rfftfreq(n, d=1.0 / 1440.0)
            mag = np.abs(np.fft.rfft(sig)) * (2.0 / n)

            fig_fft, ax_fft = plt.subplots(figsize=(5.5, 3.4))
            mask = freqs_cpd <= 6.0
            ax_fft.plot(freqs_cpd[mask], mag[mask], color="#0052cc", linewidth=1.8)
            ax_fft.axvline(1.0, color="red", linestyle="--", label="24h Diurnal Cycle (1.0 cpd)")
            ax_fft.set_title("FFT Spectral Analysis (Room Temperature)")
            ax_fft.set_xlabel("Frequency (Cycles per Day)")
            ax_fft.set_ylabel("Amplitude (°C)")
            ax_fft.legend(fontsize=8)
            ax_fft.grid(True, alpha=0.4)
            st.pyplot(fig_fft)

        with d_col2:
            hourly_sig = df_all.set_index("dt")["t_room_ema"].resample("1h").mean().dropna().values
            h_norm = hourly_sig - np.mean(hourly_sig)
            acf_full = np.correlate(h_norm, h_norm, mode="full")
            acf = acf_full[len(h_norm) - 1:] / acf_full[len(h_norm) - 1]
            max_lag = min(48, len(acf) - 1)
            conf = 1.96 / np.sqrt(len(h_norm))

            fig_acf, ax_acf = plt.subplots(figsize=(5.5, 3.4))
            ax_acf.stem(range(max_lag + 1), acf[:max_lag + 1], basefmt=" ")
            ax_acf.axhspan(-conf, conf, color="blue", alpha=0.12, label="95% Confidence Cone")
            ax_acf.axvline(24, color="orange", linestyle="--", label="24h Periodicity Lag")
            ax_acf.set_title("Autocorrelation Correlogram (Hourly Room Temp)")
            ax_acf.set_xlabel("Lag (Hours)")
            ax_acf.set_ylabel("Autocorrelation (ACF)")
            ax_acf.legend(fontsize=8)
            ax_acf.grid(True, alpha=0.4)
            st.pyplot(fig_acf)

        d_col3, d_col4 = st.columns(2)

        with d_col3:
            sub_reg = df[df["window_state"] == "CLOSED"].dropna(subset=["t_outdoor", "delta_t"])
            res = linregress(sub_reg["t_outdoor"], sub_reg["delta_t"])
            fig_reg, ax_reg = plt.subplots(figsize=(5.5, 3.4))
            ax_reg.scatter(sub_reg["t_outdoor"], sub_reg["delta_t"], alpha=0.18, s=10, color="#1f77b4")
            x_line = np.linspace(sub_reg["t_outdoor"].min(), sub_reg["t_outdoor"].max(), 50)
            ax_reg.plot(x_line, res.intercept + res.slope * x_line, color="red", linewidth=2,
                        label=f"ΔT = {res.slope:.2f}·Tout + {res.intercept:.2f}\nR² = {res.rvalue**2:.3f}")
            ax_reg.set_title("Linear Regression: Outdoor Temp vs. ΔT (Window Closed)")
            ax_reg.set_xlabel("London Outdoor Temperature (°C)")
            ax_reg.set_ylabel("Boundary Gradient ΔT (°C)")
            ax_reg.legend(fontsize=8)
            ax_reg.grid(True, alpha=0.4)
            st.pyplot(fig_reg)

        with d_col4:
            cool_rate = -np.gradient(df["t_glass_ema"].values)
            w_n = df["wind_speed"].values - np.mean(df["wind_speed"].values)
            c_n = cool_rate - np.mean(cool_rate)
            if np.std(w_n) > 0 and np.std(c_n) > 0:
                corr = correlate(c_n, w_n, mode="full") / (np.std(w_n) * np.std(c_n) * len(w_n))
                lags = np.arange(-len(w_n) + 1, len(w_n))
                mid = len(corr) // 2
                win = min(120, mid)
                l_sl, c_sl = lags[mid - win:mid + win], corr[mid - win:mid + win]
                best_lag = l_sl[np.argmax(c_sl)]

                fig_cc, ax_cc = plt.subplots(figsize=(5.5, 3.4))
                ax_cc.plot(l_sl, c_sl, color="#2ca02c", linewidth=1.8)
                ax_cc.axvline(best_lag, color="red", linestyle="--", label=f"Peak Lag τ = {best_lag} min")
                ax_cc.set_title("Cross-Correlation: Wind Speed vs. Glass Cooling Rate")
                ax_cc.set_xlabel("Lag τ (Minutes)")
                ax_cc.set_ylabel("Cross-Correlation")
                ax_cc.legend(fontsize=8)
                ax_cc.grid(True, alpha=0.4)
                st.pyplot(fig_cc)

    with tab5:
        st.subheader("Data Quality Audit & Ground-Truth Room Event Log")
        stale_pct = df_all["probe_stale"].mean() * 100
        st.info(
            f"**Node 2 (Desk BME280 + LittleFS):** 100.0% uptime (`{len(df_all):,}` / `{len(df_all):,}` minutes). "
            f"**Node 1 (Window 5x DS18B20):** `{100 - stale_pct:.1f}%` live telemetry (`{int((df_all['probe_stale']==0).sum()):,}` mins); "
            f"`{stale_pct:.1f}%` flagged as stale MQTT holds (automatically excluded when clean-DSP filter is enabled)."
        )
        if os.path.exists("room_events.csv"):
            st.markdown("**Your 34 Ground-Truth Room Events (`room_events.csv`)**")
            st.dataframe(pd.read_csv("room_events.csv"), use_container_width=True)
        st.markdown("**Sample Merged Telemetry Rows**")
        st.dataframe(df.tail(50), use_container_width=True)