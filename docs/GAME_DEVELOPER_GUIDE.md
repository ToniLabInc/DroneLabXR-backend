# DroneLabXR game integration guide

Everything the Unity game (Meta Quest 3S) needs to talk to the DroneLabXR server: addresses, ports, the order of
calls, exact payloads, and what the game must measure so the project KPIs are real measurements.

## 1. Addresses and ports

All servers run on one machine. Ask the operator for its address (`DOMAIN_IP` in the server's `.env`); the ports
below are the defaults of `.env`.

| What | URL | Protocol |
|---|---|---|
| REST API | `http://<DOMAIN_IP>:18000` | HTTP/JSON |
| Telemetry | `ws://<DOMAIN_IP>:18000/ws/telemetry?session_id=<id>&token=<token>` | WebSocket |
| Chat | `http://<DOMAIN_IP>:15000` | Socket.IO v4 (Engine.IO v4) |
| Video (publish) | `http://<DOMAIN_IP>:18889/session_<id>/whip` | WebRTC WHIP; media over **UDP 18189** |
| Moodle (students' accounts) | `http://<DOMAIN_IP>:18080` | browser |

The headset must reach TCP 18000, 15000, 18889 and **UDP 18189**. Put host and ports in one place in the game
(`NetworkConfig.cs`) so a deployment is a configuration change only.

## 2. Flow of one mission

```
App start        POST /auth/login                         -> access token (Moodle username/e-mail + password)
Mission start    POST /api/sessions                       -> session id
                 open  ws /ws/telemetry                   (1 frame/s, answer every ping with a pong)
                 POST  :18889/session_<id>/whip           (headset view)
                 Socket.IO join room "session_<id>"       (chat with the professor)
                 POST  /xapi/statements  "launched"
During mission   telemetry frames, xAPI statements, chat
Mission end      POST  /xapi/statements  "completed"/"failed"
                 PATCH /api/sessions/<id>                 {completed, outcome, score}  -> grade to Moodle
                 DELETE the WHIP resource, close the WebSocket, leave the chat room
```

Every call except login needs the header `Authorization: Bearer <access_token>`. Tokens last
`JWT_EXPIRE_MINUTES` (8 h by default); on HTTP 401 log in again.

## 3. Login

Students log in with their **Moodle** username (or e-mail) and password; the server checks them with Moodle.
There is no separate game account.

`POST /auth/login`
```json
{ "username": "student1", "password": "..." }
```
`200 OK`
```json
{
  "access_token": "eyJ...", "token": "eyJ...", "token_type": "bearer",
  "user": { "id": "4f6c...", "email": "student1@dronelabxr.local", "display_name": "Student One",
            "username": "student1", "role": "learner", "created_at": "2026-10-02T13:35:58Z" }
}
```
`401` wrong credentials, `503` Moodle unreachable. (`/api/auth/login` is the same endpoint.)

## 4. Sessions

One session = one attempt of one mission.

`POST /api/sessions`
```json
{ "mission_id": 2, "client_info": { "app_version": "1.4.0", "device": "Quest 3S" } }
```
`201 Created` (`id` is the session id; `session._id` is the same value for older builds)
```json
{ "id": "e9bf55b2-375d-4b0d-adcb-674ccc7075c5", "learner_id": "student1@dronelabxr.local", "mission_id": 2,
  "started_at": "...", "ended_at": null, "active": true, "outcome": null, "score": null,
  "session": { "_id": "e9bf55b2-375d-4b0d-adcb-674ccc7075c5" } }
```

`PATCH /api/sessions/<id>`, sent once, when the mission ends:
```json
{ "completed": true,  "outcome": "completed", "score": 92.5 }
{ "completed": false, "outcome": "failed",    "score": 40 }
{ "completed": false, "outcome": "aborted",   "score": null }
```
- `outcome`: `completed` (mission objective reached), `failed` (mission lost, e.g. drone crashed, target lost),
  `aborted` (player left the mission). This is what KPI4 and KPI5 count, so it must be accurate.
- `score`: 0-100 (`LTI_GRADE_SCORE_MAXIMUM`); it is sent to the mission's column in the Moodle gradebook.
- `409` if the session was already ended. Sessions without traffic for 15 minutes are closed as `timeout`.

Older builds may keep using `PUT /api/sessions/<id>/end` with `{"grade": 87}`, but without `completed`/`outcome`
the result is stored as `unknown` and is **excluded** from the success-rate KPI. Send `outcome`.

## 5. Telemetry WebSocket (and the RTT measurement)

Connect after creating the session:
`ws://<DOMAIN_IP>:18000/ws/telemetry?session_id=<id>&token=<access_token>`
(or send the token as `Authorization: Bearer` header). With a wrong token, an unknown/ended session or a
session of another user the server refuses the connection (HTTP 403 during the handshake).

### 5.1 Frames (game -> server), about 1 per second
```json
{
  "session_id": "e9bf55b2-375d-4b0d-adcb-674ccc7075c5",
  "client_ts": "2026-10-02T12:00:00.000Z",
  "pos_x": 12.34, "pos_y": 1.50, "pos_z": -4.20,
  "rot_x": 0.0, "rot_y": 0.7071, "rot_z": 0.0, "rot_w": 0.7071,
  "frame_rate": 72.0,
  "battery_level": 87,
  "mtp_ms": 31.4, "mtp_source": "xr_meta_performance_metrics",
  "event_type": "status",
  "event_data": { "waypoints_added": 3, "drone_2_state": "Scanning" }
}
```
Only `session_id` is required; send what you have. Rules for honest data:
- `frame_rate`: frames actually rendered during the last interval (count frames / elapsed time), not a target.
- `mtp_ms`: motion-to-photon latency **measured by the OpenXR runtime** (KPI3). On Quest use the OpenXR extension
  `XR_META_performance_metrics`, counter `/perfmetrics_meta/app/motion_to_photon_latency`
  (`xrSetPerformanceMetricsStateMETA` to enable, `xrQueryPerformanceMetricsCounterMETA` to read). Send it with
  `mtp_source` naming the method. **If you cannot measure it, do not send `mtp_ms`.** Never send frame time,
  estimates or constants as MTP. `mtp_ms` without `mtp_source` is rejected.
- `client_rtt_ms` / `client_jitter_ms` (optional): only real measurements, for example WebRTC `getStats()`
  values of the video connection, with `client_net_source` (e.g. `"webrtc_candidate_pair"`).
- `event_data`: any game-specific keys (mission state, waypoints, drone states ...).

Invalid frames are counted and skipped; the connection stays open.

### 5.2 Ping/pong (server -> game -> server): required for KPI1
Every 2 s the server sends `{"type":"ping","seq":17,"server_time":"..."}`.
Reply **immediately** with
```json
{ "type": "pong", "seq": 17 }
```
The server measures the round-trip time with its own clock (KPI1, network RTT). Answer from the WebSocket receive
loop on a background thread (for example `System.Net.WebSockets.ClientWebSocket` with its own receive task).
Do not route the reply through the Unity main thread (`Update()`, NativeWebSocket's `DispatchMessageQueue`):
that adds up to one frame (~14 ms at 72 fps) to every measurement. Pings without a pong within 10 s are counted as
lost.

HTTP alternative for one frame: `POST /api/telemetry` with the same JSON (no RTT measurement possible).

## 6. Video (WHIP)

Publish the headset/drone view to `http://<DOMAIN_IP>:18889/session_<session_id>/whip`:

1. Create the `RTCPeerConnection` (no ICE servers needed), add the video track (sendonly).
2. Create the offer, wait until ICE gathering is complete, `POST` the SDP:
   `Content-Type: application/sdp`, body = offer SDP.
3. `201 Created`: body = answer SDP, header `Location` = the session resource. Set the answer as remote description.
4. When the mission ends: `DELETE` the `Location` URL, then close the peer connection.

- The path must be exactly `session_<session id>` and the session must be open; other paths/ended sessions get 401.
- Media flows over UDP to `<DOMAIN_IP>:18189`; this port must be open from the headset.
- Recommended encoder settings: H.264 (Quest hardware encoder) or VP8, 1280x720, 30 fps, 2-3 Mbit/s, key frame at
  least every 2 s (a professor who opens the stream later sees a picture within that time), no B-frames. Send video
  only: the server converts RTP jitter with a 90 kHz clock (KPI2).
- The professor's dashboard plays the stream with WebRTC (WHEP); MediaMTX measures the incoming stream's jitter,
  packet loss and bitrate (KPI2), so the game does not need to measure them.

## 7. Chat (Socket.IO)

Connect a Socket.IO v4 client (e.g. *SocketIOUnity*) to `http://<DOMAIN_IP>:15000`.

| Direction | Event | Payload |
|---|---|---|
| game -> server | `join` | `{"room": "session_<id>", "token": "<access_token>"}` |
| game -> server | `send_message` | `{"room": "session_<id>", "msg": "text", "token": "<access_token>"}` |
| server -> game | `message` | `{"room", "msg": "Name: text", "sender", "sender_role": "instructor"/"learner", "text", "sent_at"}` (`system: true` for join notices) |
| server -> game | `chat_error` | `{"error": "..."}` |

A learner can only join the room of their own session. Messages are stored (professor sees the history).
The token may also be given once at connect time: `auth: {"token": "<access_token>"}`.

## 8. xAPI statements

Statements are stored by the server and forwarded to Learning Locker (retried if the LRS is down).

`POST /xapi/statements`
```json
{
  "session_id": "e9bf55b2-375d-4b0d-adcb-674ccc7075c5",
  "statement": {
    "actor": { "mbox": "mailto:student1@dronelabxr.local", "name": "Student One", "objectType": "Agent" },
    "verb": { "id": "http://adlnet.gov/expapi/verbs/progressed", "display": { "en-US": "progressed" } },
    "object": { "id": "http://dronelabxr/activities/drone-serious-game/mission-1/checkpoint",
                "definition": { "name": { "en-US": "Ring Checkpoint Passed" } }, "objectType": "Activity" }
  }
}
```
- `201`: stored. The server adds `id`, `timestamp` (if missing) and `context.registration = session id`.
- Use the logged-in user's e-mail in `actor.mbox` (from the login response).
- Use **constant activity IRIs** that do not contain the server address (the old builds used
  `http://<server IP>/activities/...`, which changes with every deployment and splits the analytics). Any fixed base
  works, e.g. `http://dronelabxr/activities/drone-serious-game/...`; it is an identifier, it does not need to resolve.

Alternative for xAPI libraries: the server is also an xAPI endpoint, `POST http://<DOMAIN_IP>:18000/data/xAPI/statements`
(one statement or a list; `Authorization: Bearer <token>` or Basic `LRS_KEY:LRS_SECRET`; put the session id in
`context.registration`). Do not post directly to Learning Locker: those statements would not be linked to sessions
and would miss the KPI data.

## 9. Usability questionnaire (KPI6)

Students get a link to the 10-question SUS form on the Moodle launch page. The game may also submit it:
`POST /api/sus` with `{"answers": [5,1,4,2,5,1,4,2,5,1]}` (answers 1-5 in the standard SUS order). The server computes
the score.

## 10. Checklist of changes for the current game build

- [ ] Host and ports from one configuration (section 1); log in with Moodle credentials (`/auth/login`).
- [ ] `Authorization: Bearer` on every call; WebSocket token in the URL.
- [ ] Create a session per mission attempt; end it with `PATCH` including `outcome` (also when aborting).
- [ ] Telemetry WebSocket: frames with `session_id`; **answer pings with pongs from the receive thread**.
- [ ] `mtp_ms` + `mtp_source` only if measured by the OpenXR runtime; real `frame_rate`.
- [ ] WHIP to `session_<id>` (not another room key); `DELETE` the resource at the end.
- [ ] Chat: Socket.IO `join`/`send_message` with room `session_<id>` and the token.
- [ ] xAPI through the server; constant activity IRIs; actor = the logged-in user.

## 11. Testing against the server

- Professor view: open the DroneLabXR activity in Moodle as the professor: the session must appear as `Live`,
  with video and chat.
- Measurements of one session: `GET /api/sessions/<id>/summary` (as professor, or ask the operator) shows how many
  RTT probes, video samples, frames and MTP samples were stored.
- Keep development tests out of the pilot KPIs: send `"synthetic": true` in `POST /api/sessions` for simulated or
  debugging sessions (excluded from every KPI report), or, for real tests with the headset, ask the operator to start
  a run with `--kind test` so these sessions are reported separately from pilot runs.
- The operator's `./scripts/smoke-test.sh` does all of the above with a simulated headset; it is a reference
  implementation of this guide (`tests/smoke_test.py`).
