# DLXR Serious Game: Developer Integration Guide

This guide describes how the XR serious game client (Unity / WebXR / HMDs) communicates with the DroneLabXR (DLXR) backend services, database buffer, Learning Locker LRS, and the MediaMTX video streaming server.

---

## Architecture & Server Demarcation

To ensure maximum performance and zero network congestion, the architecture separates **Data/Telemetry** from **Video Streaming**:

| Component | Target Server | Key Endpoints / Protocols |
|---|---|---|
| **Main Application Server VM** | `<MAIN_VM_IP>` | REST API (`:8000`), WebSockets (`:8000`), xAPI (`:8000`), Moodle (`:8080`), Supervisor Chat (`:5000`), Grafana (`:3000`) |
| **Video Server VM** | `<VIDEO_VM_IP>` | WebRTC WHIP Ingest (`:8889`), WebRTC WHEP Egress (`:8889`), REST API (`:9997`) |

---

## 1. Create Gameplay Session

Before starting any mission, the game must register a session with the **Main Application Server VM**. This generates the unique identifier used to link telemetry, video, and grade passback.

* **Endpoint**: `POST http://<MAIN_VM_IP>:8000/api/sessions`
* **Content-Type**: `application/json`
* **Request Body**:
```json
{
  "learner_id": "student@example.com",
  "mission_id": 1,
  "user_id": null
}
```
* **Response (201 Created)**:
```json
{
  "id": "e9bf55b2-375d-4b0d-adcb-674ccc7075c5",
  "learner_id": "student@example.com",
  "mission_id": 1,
  "started_at": "2026-07-07T11:47:48.123456Z",
  "ended_at": null,
  "completed": false,
  "score": null
}
```
> [!IMPORTANT]
> Save the returned `id` (UUID). This is your `session_id` for all downstream telemetry and video streaming operations.

---

## 2. Stream Real-Time Telemetry (WebSocket)

To plot live charts on the educator KPI dashboard, establish a persistent connection to the **Main Application Server VM** to stream position, rotation, battery level, frame rate, and network slicing analytics.

* **WebSocket URL**: `ws://<MAIN_VM_IP>:8000/ws/telemetry?session_id=<session_id>`
* **Frame Interval**: Send 1 frame every 1–2 seconds.
* **Payload Format**:
```json
{
  "session_id": "e9bf55b2-375d-4b0d-adcb-674ccc7075c5",
  "pos_x": 12.34,
  "pos_y": 1.50,
  "pos_z": -4.20,
  "rot_x": 0.00,
  "rot_y": 0.7071,
  "rot_z": 0.00,
  "rot_w": 0.7071,
  "frame_rate": 90.0,
  "battery_level": 98.0,
  "event_type": "status",
  "event_data": {
    "rtt": 14.5,
    "jitter": 2.1,
    "mtp": 22.4
  }
}
```

### KPI Fields description:
To satisfy the Beyond-5G slice KPI dashboard metrics, you must include the following keys in the `event_data` object:
* `rtt`: The measured network round-trip time in milliseconds (KPI1).
* `jitter`: The network packet jitter variation in milliseconds (KPI2).
* `mtp`: The locally calculated OpenXR Motion-to-Photon rendering delay in milliseconds (KPI3).

---

## 3. Post xAPI Learning Statements

Submit standard xAPI statements to the **Main Application Server VM** at learning milestones (e.g., initialization, checkpoints reached, drone collision, swarm configured).

* **Endpoint**: `POST http://<MAIN_VM_IP>:8000/xapi/statements`
* **Content-Type**: `application/json`
* **Request Body**:
```json
{
  "session_id": "e9bf55b2-375d-4b0d-adcb-674ccc7075c5",
  "statement": {
    "actor": {
      "mbox": "mailto:student@example.com",
      "name": "John Student"
    },
    "verb": {
      "id": "http://adlnet.gov/expapi/verbs/initialized",
      "display": {
        "en-US": "initialized"
      }
    },
    "object": {
      "id": "http://example.com/activities/drone-serious-game",
      "definition": {
        "name": {
          "en-US": "Drone Serious Game Checklist"
        }
      }
    }
  }
}
```
* **Behavior**: The backend buffers the statement locally in PostgreSQL and automatically forwards it to the Learning Locker LRS.

---

## 4. Publish Headset Viewport Video (WHIP Stream)

To enable the supervisor to see the learner's perspective inside the chat app dashboard, stream the headset's eye viewport or simulator screen directly to the **Video Server VM**.

* **Stream Path Constraint**: The stream path name MUST be `session_<session_id>`.
* **Ingest Protocol Options**:
  * **WHIP (WebRTC HTTP Ingest Protocol — Recommended for Ultra-Low Latency)**:
    * **WHIP Ingest URL**: `http://<VIDEO_VM_IP>:8889/session_<session_id>/whip`
    * **HTTP Method**: `POST`
    * **Content-Type**: `application/sdp`
  * **RTMP Fallback**:
    * **Ingest Endpoint**: `rtmp://<VIDEO_VM_IP>:1935/session_<session_id>`

### Video Quality & Performance Profiles for Testing:
When evaluating different network slice configurations (eMBB vs URLLC), configure the Unity WebRTC video sender encoder parameters according to the following target profiles:

| Testing Profile | Target Resolution | Framerate | Target Bitrate | Codec |
|---|---|---|---|---|
| **Low Bandwidth** | 640x360 | 30 FPS | 800 kbps – 1.2 Mbps | VP8 or H264 |
| **Standard HD** | 1280x720 | 30 FPS | 2.5 Mbps – 3.5 Mbps | VP8 or H264 |
| **High Performance** | 1280x720 | 60 FPS | 4.5 Mbps – 6.0 Mbps | VP8 or H264 |
| **Ultra Quality** | 1920x1080 | 60 FPS | 8.0 Mbps – 10.0 Mbps | VP8 or H264 |

* **Dashboard Display**: The Flask chat dashboard on `<MAIN_VM_IP>` will dynamically query `<VIDEO_VM_IP>:9997` and render the stream seamlessly in the supervisor view.

---

## 5. End Gameplay Session (Grade Passback)

When the student completes the mission or exits, update the session status on the **Main Application Server VM**. This triggers automatic grade transfer back to Moodle.

* **Endpoint**: `PATCH http://<MAIN_VM_IP>:8000/api/sessions/{session_id}`
* **Content-Type**: `application/json`
* **Request Body**:
```json
{
  "completed": true,
  "score": 92.5
}
```
* **Behavior**: 
  1. Computes **Time-to-Competence (KPI5)** for Mission 1 by calculating `ended_at - started_at`.
  2. Performs automatic LTI AGS grade passback to the Moodle gradebook.
