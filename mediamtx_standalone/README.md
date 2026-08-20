# MediaMTX Standalone Video Server — Setup Guide

This directory contains the complete production-tuned setup for deploying **MediaMTX** as a dedicated, standalone **Video Streaming Server VM**.

By offloading WebRTC WHIP video ingest and playback to this dedicated VM, the main DLXR application server (hosting `dlxr-api`, `flask_chat`, `prometheus`, `grafana`, `moodle`, and `postgres`) is completely isolated from video network traffic.

---

## 📋 Prerequisites & Firewall Ports

On the Video Server VM, open the following firewall ports:

| Port | Protocol | Purpose | Direction |
|---|---|---|---|
| `8889` | TCP | WebRTC Signaling & Embedded Player | Inbound |
| `8189` | UDP / TCP | WebRTC Media Transport (WHIP Ingest & WHEP Egress) | Inbound |
| `8888` | TCP | HLS / LL-HLS Playback | Inbound |
| `9997` | TCP | MediaMTX REST API (Stream readiness checks) | Inbound (from Main VM) |
| `9998` | TCP | Prometheus Metrics Endpoint | Inbound (from Main VM) |
| `8554` | TCP | RTSP Stream Ingest (Optional) | Inbound |
| `1935` | TCP | RTMP Stream Ingest (Optional) | Inbound |

---

## 🚀 Step 1: Deployment on Video Server VM

1. Copy this `mediamtx_standalone` folder to the target Video Server VM:
   ```bash
   scp -r mediamtx_standalone/ user@<VIDEO_VM_IP>:~/mediamtx_standalone/
   ```

2. SSH into the Video Server VM:
   ```bash
   ssh user@<VIDEO_VM_IP>
   cd ~/mediamtx_standalone/
   ```

3. Launch MediaMTX in Host Network Mode:
   ```bash
   docker compose up -d
   ```

4. Verify MediaMTX is running:
   ```bash
   docker ps
   curl -s http://localhost:9997/v3/paths/list
   ```
   *Expected response:* `{"itemCount":0,"pageCount":0,"items":[]}`

---

## 🔗 Step 2: Configure Main DLXR Server VM

On the **Main Application Server VM** (where `DLXRPROJECT` is running):

1. Open `.env` file and set the Video VM IP:
   ```env
   MEDIAMTX_HOST=<VIDEO_VM_IP>
   ```

2. Or update `MEDIAMTX_HLS_BASE` and `MEDIAMTX_API_BASE` directly in `.env`:
   ```env
   MEDIAMTX_HLS_BASE=http://<VIDEO_VM_IP>:8888
   MEDIAMTX_API_BASE=http://<VIDEO_VM_IP>:9997
   ```

3. Restart `flask_chat` app to apply the new Video VM endpoint:
   ```bash
   docker compose up -d --build flask_chat
   ```

---

## 🎮 Step 3: Unity Developer Stream Endpoint

Direct the Unity developer to send the WHIP video stream to the **Video Server VM**:

* **WHIP Ingest Endpoint**:
  ```
  http://<VIDEO_VM_IP>:8889/session_<session_id>/whip
  ```

* **Important**: The stream name MUST match `session_<session_id>` (where `<session_id>` is the UUID returned by `POST /api/sessions`).

---

## 🛠️ Performance & Quality Tuning Parameters

The included `mediamtx.yml` is configured with:
* `readBufferCount: 8192` — Prevents packet drops during high-framerate VR motion.
* `writeQueueSize: 8192` — Absorbs bursty viewer egress traffic.
* `udpMaxPayloadSize: 1200` — Safe MTU payload size preventing IP packet fragmentation over Tailscale/VPN/Wi-Fi links.
