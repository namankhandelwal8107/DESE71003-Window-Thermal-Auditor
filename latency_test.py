import ssl
import time
import json
import csv
import numpy as np
import matplotlib.pyplot as plt
import paho.mqtt.client as mqtt

MQTT_BROKER   = "k8903fca.ala.eu-central-1.emqxsl.com"
MQTT_PORT     = 8883
MQTT_USERNAME = "esp32_window"
MQTT_PASSWORD = "ImperialIoT2026!"

TOPIC_LATENCY = "imperial/dese71003/window/latency_test"
NUM_PACKETS   = 100
INTERVAL_SEC  = 0.5

latencies_ms  = []
received_event = False

def on_connect(client, userdata, flags, rc, properties=None):
    if rc == 0:
        print("✅ Connected to EMQX Cloud (TLS 8883)! Starting 100-packet benchmark...")
        client.subscribe(TOPIC_LATENCY, qos=1)
    else:
        print(f"❌ Connection failed with code {rc}")

def on_message(client, userdata, msg):
    global received_event
    recv_time_ns = time.perf_counter_ns()
    payload = json.loads(msg.payload.decode("utf-8"))
    send_time_ns = payload["send_time_ns"]
    seq_id       = payload["seq"]

    rtt_ms = (recv_time_ns - send_time_ns) / 1_000_000.0
    latencies_ms.append(rtt_ms)
    received_event = True
    print(f"📡 Packet [{seq_id:03d}/{NUM_PACKETS}] | End-to-End Latency: {rtt_ms:.2f} ms")

if __name__ == "__main__":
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
    client.loop_start()
    time.sleep(2)

    for seq in range(1, NUM_PACKETS + 1):
        received_event = False
        dummy_payload = json.dumps({
            "seq": seq,
            "send_time_ns": time.perf_counter_ns(),
            "t_room": 22.45, "rh_room": 49.20, "pressure": 1014.5,
            "t_probe_1": 16.1, "t_probe_2": 16.4, "t_probe_3": 17.0
        })
        client.publish(TOPIC_LATENCY, dummy_payload, qos=1)

        timeout = time.time() + 3.0
        while not received_event and time.time() < timeout:
            time.sleep(0.005)

        time.sleep(INTERVAL_SEC)

    client.loop_stop()
    client.disconnect()

    arr = np.array(latencies_ms)
    mean_lat   = np.mean(arr)
    median_lat = np.median(arr)
    std_jitter = np.std(arr)
    p95_lat    = np.percentile(arr, 95)
    min_lat    = np.min(arr)
    max_lat    = np.max(arr)
    consecutive_jitter = np.mean(np.abs(np.diff(arr)))
    packet_loss_pct    = ((NUM_PACKETS - len(arr)) / NUM_PACKETS) * 100.0

    print("\n" + "="*55)
    print("📊 IEEE REPORT SUMMARY: MQTT TLS LATENCY & JITTER")
    print("="*55)
    print(f"• Total Packets Sent / Received : {NUM_PACKETS} / {len(arr)} (Loss: {packet_loss_pct:.1f}%)")
    print(f"• Mean End-to-End Latency       : {mean_lat:.2f} ms")
    print(f"• Median Latency (P50)          : {median_lat:.2f} ms")
    print(f"• 95th Percentile Latency (P95) : {p95_lat:.2f} ms")
    print(f"• Min / Max Latency             : {min_lat:.2f} ms / {max_lat:.2f} ms")
    print(f"• Latency Std Dev (σ)           : {std_jitter:.2f} ms")
    print(f"• Mean Packet-to-Packet Jitter  : {consecutive_jitter:.2f} ms")
    print("="*55)

    with open("latency_benchmark_results.csv", "w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["packet_seq", "latency_ms", "instant_jitter_ms"])
        for i, val in enumerate(arr):
            inst_j = 0.0 if i == 0 else abs(arr[i] - arr[i-1])
            writer.writerow([i + 1, round(val, 3), round(inst_j, 3)])

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(10, 3.8), dpi=300)

    ax1.plot(range(1, len(arr) + 1), arr, color="#0052cc", marker="o", markersize=3, linewidth=1.2, label="RTT Latency")
    ax1.axhline(mean_lat, color="#d95f02", linestyle="--", linewidth=1.5, label=f"Mean ({mean_lat:.1f} ms)")
    ax1.axhline(p95_lat, color="#2ca02c", linestyle=":", linewidth=1.5, label=f"95th Pct ({p95_lat:.1f} ms)")
    ax1.set_title("(a) End-to-End MQTT over TLS Latency Sequence", fontsize=10, fontweight="bold")
    ax1.set_xlabel("Packet Sequence Number", fontsize=9)
    ax1.set_ylabel("Latency (ms)", fontsize=9)
    ax1.grid(True, linestyle="--", alpha=0.4)
    ax1.legend(fontsize=8)

    ax2.hist(arr, bins=18, color="#1f77b4", edgecolor="black", alpha=0.75)
    ax2.axvline(mean_lat, color="#d95f02", linestyle="--", linewidth=1.5, label=f"μ = {mean_lat:.1f} ms")
    ax2.axvline(mean_lat + std_jitter, color="gray", linestyle=":", label=f"±1σ = {std_jitter:.1f} ms")
    ax2.axvline(mean_lat - std_jitter, color="gray", linestyle=":")
    ax2.set_title("(b) Latency Distribution & Jitter Spread", fontsize=10, fontweight="bold")
    ax2.set_xlabel("End-to-End Latency (ms)", fontsize=9)
    ax2.set_ylabel("Packet Count", fontsize=9)
    ax2.grid(True, linestyle="--", alpha=0.4)
    ax2.legend(fontsize=8)

    plt.tight_layout()
    plt.savefig("mqtt_latency_jitter_analysis.png", dpi=300)
    print("🖼️ Saved high-res IEEE figure -> 'mqtt_latency_jitter_analysis.png'")
    print("📁 Saved raw dataset for GitHub -> 'latency_benchmark_results.csv'")