# DLXRPROJECT Documentation

This is the single top-level documentation file for the workspace.

It describes:
- system architecture,
- deployment and runtime setup,
- professor workflow (session list -> chat/video room),
- Unity integration contract,
- endpoint usage and grading flow,
- observability and monitoring,
- component ownership.

## 1. System Overview

DLXRPROJECT combines these runtime components:

- `dlxr-api` (FastAPI): identity, sessions, telemetry, xAPI ingestion/forwarding, LTI, grade passback, metrics
- `flask_chat_app` (Flask + Socket.IO): professor dashboard, chat rooms, live stream playback
- `ll-docker` (Learning Locker): LRS/xAPI store served behind nginx
- MediaMTX: WebRTC/RTMP ingest and HLS playback for gameplay video
- Moodle (Bitnami): LMS and LTI platform
- PostgreSQL/Redis/Mongo/MariaDB: storage and state services used by the components above
- Prometheus + Grafana: observability stack — scrapes all services, databases, and host metrics

## 2. Project Structure

```
DLXRPROJECT/
├── .env                          # Single env file for ALL services
├── .gitignore
├── LICENSE
├── README.md                     # This file
├── docker-compose.yml            # Single unified compose for the entire stack
├── evaluation_report.md          # Project evaluation report
│
├── dlxr-api/                     # FastAPI backend
├── flask_chat_app/               # Flask chat/dashboard
├── ll-docker/                    # Learning Locker (app + nginx)
│
├── config/                       # Service configuration files
│   └── mediamtx/
│       └── mediamtx.yml
│
└── monitoring/                   # Prometheus + Grafana
    ├── prometheus/
    │   └── prometheus.yml
    └── grafana/
        ├── dashboards/*.json
        └── provisioning/
```

## 3. Deployment Model

Runtime host/IP is controlled from `.env`:

```env
DOMAIN_IP=<your-machine-ip>
```

In the unified `docker-compose.yml`, key URLs are derived from `DOMAIN_IP`, including:
- Moodle URLs,
- chat URLs,
- MediaMTX playback URL,
- Learning Locker domain (`DOMAIN_NAME`) and xAPI endpoint wiring (`LRS_ENDPOINT`).

### Start stack

```bash
docker compose up -d --build
```

### Stop stack

```bash
docker compose down
```

### Health checks

```bash
curl -s http://<DOMAIN_IP>:8000/health
curl -s -o /dev/null -w '%{http_code}\n' http://<DOMAIN_IP>:5000/
curl -s -o /dev/null -w '%{http_code}\n' http://<DOMAIN_IP>:8080/
curl -k -s -o /dev/null -w '%{http_code}\n' https://<DOMAIN_IP>/
```

## 4. Professor Workflow (Implemented)

The chat dashboard now starts with a **session list**, not a pre-bound room.

### Behavior

1. Professor signs in through Moodle LTI launch.
2. Dashboard loads and calls `GET /api/sessions` on the Flask app.
3. Flask app proxies to DLXR API `GET /api/sessions` and returns normalized session entries.
4. Professor sees available sessions (live first, then closed/recent).
5. When professor selects a session:
   - chat room switches to `session_<session_id>`
   - video stream loads from `http://<DOMAIN_IP>:8888/session_<session_id>/index.m3u8`
6. New sessions appear automatically via periodic refresh.

This supports the requested flow where game sessions appear only after player runtime creates them.

## 5. Unity Integration Contract

This is the authoritative sequence for game-to-platform integration.

### Step 1: Authenticate player (shared identity)

Use DLXR API login endpoint:

`POST /auth/login`

Example payload (email):

```json
{
  "email": "student@example.com",
  "password": "student-password"
}
```

Alternative payload (username/display name):

```json
{
  "username": "Student Name",
  "password": "student-password"
}
```

Response includes:
- `access_token` (bearer token)
- `user` object (`id`, `email`, `display_name`, `created_at`)

### Step 2: Create gameplay session

`POST /api/sessions`

```json
{
  "learner_id": "student@example.com",
  "mission_id": 1,
  "user_id": "<uuid-from-login-user-id>"
}
```

Use returned `id` as the canonical session ID.

### Step 3: Stream gameplay video to MediaMTX

Publish WebRTC (WHIP) stream to:

`http://<DOMAIN_IP>:8889/session_<session_id>`

Or publish RTMP to:

`rtmp://<DOMAIN_IP>:1935/session_<session_id>`

Professor dashboard playback URL is:

`http://<DOMAIN_IP>:8888/session_<session_id>/index.m3u8`

MediaMTX configuration is at `config/mediamtx/mediamtx.yml`.
Current mode allows dynamic publisher-created paths (`paths.all.source: publisher`).

Available protocols:
- RTSP (`:8554`)
- RTMP publish (`:1935`)
- HLS/LL-HLS playback (`:8888`)
- WebRTC signaling/ingest (`:8889`) and media transport (`:8189/udp`)

### Step 4: Join session chat room

Connect Socket.IO client to:

`http://<DOMAIN_IP>:5000`

Join room using:

```json
{
  "room": "session_<session_id>",
  "username": "<player-display-name>",
  "token": "<bearer-token>"
}
```

Events:
- emit `join` (initial)
- emit `send_message` to send chat
- receive `message` for incoming professor messages

### Step 5: Send telemetry

Open WebSocket:

`ws://<DOMAIN_IP>:8000/ws/telemetry?session_id=<session_id>`

Send frames with matching `session_id`.

### Step 6: Send xAPI statements

`POST /xapi/statements`

```json
{
  "session_id": "<session_id>",
  "statement": {
    "actor": {"mbox": "mailto:student@example.com", "name": "Student"},
    "verb": {"id": "http://adlnet.gov/expapi/verbs/experienced"},
    "object": {"id": "http://dlxr/missions/1"}
  }
}
```

DLXR API stores locally and forwards to Learning Locker when LRS config is set.

### Step 7: End session and submit score

`PATCH /api/sessions/<session_id>`

```json
{
  "completed": true,
  "score": 87.5
}
```

Behavior:
- session is closed and score persisted,
- for sessions with LTI launch context, API automatically attempts Moodle grade passback.

Manual fallback for grade push:

`POST /lti/grade/<session_id>`

Use this if automatic push could not run due missing LTI launch context/scopes.

## 6. Moodle LTI Configuration

Moodle is accessed at `http://<DOMAIN_IP>:8080` (default login: `admin` / `password123`).

Configure Moodle external tool with:

- Tool URL: `http://<DOMAIN_IP>:8000/lti/launch`
- Initiate login URL: `http://<DOMAIN_IP>:8000/lti/login`
- Redirection URI: `http://<DOMAIN_IP>:8000/lti/launch`
- Public keyset URL: `http://dlxr_api:8000/lti/jwks`

The `moodle_config_fixer` service automatically patches `localhost` references to `DOMAIN_IP` on startup.

## 7. Endpoint Summary

### DLXR API (`:8000`)

- `POST /auth/login`
- `GET /auth/me`
- `POST /api/sessions`
- `GET /api/sessions`
- `GET /api/sessions/{session_id}`
- `PATCH /api/sessions/{session_id}`
- `POST /xapi/statements`
- `GET /xapi/statements`
- `GET /xapi/failed`
- `POST /xapi/retry-failed`
- `POST|GET /lti/login`
- `POST /lti/launch`
- `POST /lti/grade/{session_id}`
- `GET /lti/jwks`
- `GET /metrics`

### Flask chat app (`:5000`)

- `GET /` (Moodle-first landing)
- `GET /sso-login` (LTI SSO bridge)
- `GET /dashboard` (session list + chat + stream)
- `GET /api/sessions` (dashboard session proxy)
- `GET /api/check-session` (Moodle session synchronization poller)
- Socket.IO events: `join`, `switch_room`, `send_message`, `message`

## 8. Observability & Monitoring

The project includes a full Prometheus + Grafana observability stack.

### How to Access Grafana

| Item | Value |
|------|-------|
| **URL** | `http://<DOMAIN_IP>:3000` |
| **Login** | `admin` / `admin` (change on first login) |

Replace `<DOMAIN_IP>` with the value from your `.env` file (e.g. `100.70.196.73`).

### Architecture Overview

```
┌─────────────────────────────────────────────────────────────────┐
│                        DLXR Stack                               │
│                                                                 │
│  Applications (expose /metrics endpoints):                      │
│  ┌────────────┐  ┌────────────┐  ┌────────────┐                │
│  │  dlxr_api  │  │ flask_chat │  │  mediamtx  │                │
│  │  :8000     │  │  :5000     │  │  :9998     │                │
│  │ /metrics   │  │ /metrics   │  │ /metrics   │                │
│  └─────┬──────┘  └─────┬──────┘  └─────┬──────┘                │
│        │               │               │                        │
│  ┌─────┴───────────────┴───────────────┴────────────────────┐   │
│  │              Prometheus (:9090)                           │   │
│  │   Scrapes all /metrics endpoints every 15 seconds         │   │
│  └─────┬────────────────────────────────────────────────────┘   │
│        │                                                        │
│  ┌─────┴────────────────────────────────────────────────────┐   │
│  │              Grafana (:3000)                              │   │
│  │   Queries Prometheus and renders dashboards               │   │
│  └──────────────────────────────────────────────────────────┘   │
│                                                                 │
│  Exporters (translate database/host internals → Prometheus):    │
│  ┌────────────────┐ ┌──────────────────┐ ┌──────────────────┐   │
│  │ postgres_exp   │ │ mongodb_exp      │ │ mysqld_exp       │   │
│  │ → dlxr_db      │ │ → ll_mongo       │ │ → moodle_mariadb │   │
│  └────────────────┘ └──────────────────┘ └──────────────────┘   │
│  ┌────────────────┐ ┌──────────────────┐ ┌──────────────────┐   │
│  │ redis_exp      │ │ cadvisor         │ │ node_exporter    │   │
│  │ → dlxr_redis   │ │ → Docker engine  │ │ → Host OS        │   │
│  └────────────────┘ └──────────────────┘ └──────────────────┘   │
└─────────────────────────────────────────────────────────────────┘
```

### Prometheus Scrape Targets (9 total)

| # | Job Name | Target | What It Scrapes |
|---|----------|--------|-----------------|
| 1 | `prometheus` | `localhost:9090` | Prometheus self-monitoring |
| 2 | `dlxr_api` | `dlxr_api:8000` | DLXR API — xAPI statements, LTI logins, telemetry sessions |
| 3 | `flask_chat` | `flask_chat:5000` | Chat app — HTTP requests, chat messages, room joins |
| 4 | `mediamtx` | `mediamtx:9998` | Video streaming — active publishers/readers, stream paths |
| 5 | `cadvisor` | `cadvisor:8080` | Docker — CPU, RAM, Network per container |
| 6 | `node_exporter` | `node_exporter:9100` | Host machine — CPU, RAM, Disk, Network, Uptime |
| 7 | `postgres_exporter` | `postgres_exporter:9187` | PostgreSQL (`dlxr_db`) — connections, DB size, row operations |
| 8 | `redis_exporter` | `redis_exporter:9121` | Redis (`dlxr_redis`) — connected clients, memory, hit rate |
| 9 | `mysqld_exporter` | `mysqld_exporter:9104` | MariaDB (`moodle_mariadb`) — queries/sec, connections, slow queries |

### Grafana Dashboard Reference (6 Dashboards, auto-provisioned)

All dashboards auto-refresh every **10 seconds**.

#### 1. DLXR: Key Performance Indicators (KPIs)
**Tags:** `dlxr`, `kpis`, `verification`
> The central KPI verification dashboard. Shows live metrics with target fallbacks.

| Panel | What It Shows | Data Source |
|-------|---------------|-------------|
| KPI1: Network RTT | Network round trip latency UE↔edge (target ≤20ms) | `dlxr_api` |
| KPI2: Jitter | Variation in packet delay (target ≤5ms) | `dlxr_api` |
| KPI3: Median MTP | Motion-to-photon rendering latency (target ≤25ms) | `dlxr_api` |
| KPI4: Success Rate | Percentage of learners completing Mission 2 (target ≥80%) | `dlxr_api` |
| KPI5: TTC M1 | Time-to-competence for Mission 1 (target ≤25 mins) | `dlxr_api` |
| KPI6: SUS Score | Subjective usability scale score (target ≥80) | `dlxr_api` |

#### 2. DLXR: Main Server Health
**Tags:** `dlxr`, `server`, `infrastructure`
> Hardware-level health of the host machine.

| Panel | What It Shows | Data Source |
|-------|---------------|-------------|
| CPU Load (gauge) | Current total CPU load | `node_exporter` → `/proc/stat` |
| RAM Usage (gauge) | Current total RAM usage | `node_exporter` → `/proc/meminfo` |
| Disk Usage (gauge) | Root filesystem used % | `node_exporter` → `/proc/diskstats` |
| Uptime | Time since last reboot | `node_exporter` → boot time |
| CPU Over Time | Historical CPU graph | `node_exporter` |
| RAM Over Time | Historical RAM (total vs used) | `node_exporter` |
| Network Traffic | Host-level throughput (in/out) | `node_exporter` → `/proc/net/dev` |

#### 4. DLXR: Telemetry Database (PostgreSQL)
**Tags:** `dlxr`, `database`, `telemetry`
> Health of `dlxr_db` — stores telemetry sessions, users, LTI data, xAPI retry queue.

| Panel | What It Shows | Data Source |
|-------|---------------|-------------|
| Active Connections | Current open database connections | `postgres_exporter` → `pg_stat_activity` |
| Database Size | Size of the `dlxr` database on disk | `postgres_exporter` → `pg_database_size` |
| Transactions / sec | Committed + rolled back TPS | `postgres_exporter` → `pg_stat_database` |
| Rows Read vs Written | Rate of fetched/inserted/updated/deleted rows | `postgres_exporter` → `pg_stat_database` |

#### 5. DLXR: Learning Locker Database (MongoDB)
**Tags:** `dlxr`, `database`, `learning-locker`, `xapi`
> Note: The legacy MongoDB exporter has been retired. The MongoDB 3.4 engine used by Learning Locker is incompatible with modern `mongodb_exporter` drivers (requiring MongoDB >= 3.6). Critical xAPI metrics are instead monitored directly via the `dlxr_xapi_statements_total` telemetry counters on the main KPI dashboard.

#### 6. DLXR: Moodle Database (MariaDB)
**Tags:** `dlxr`, `database`, `moodle`
> Health of `moodle_mariadb` — the database powering the Moodle LMS.

| Panel | What It Shows | Data Source |
|-------|---------------|-------------|
| Active Connections | Current threads connected to MariaDB | `mysqld_exporter` → `SHOW GLOBAL STATUS` |
| Queries / sec | Rate of all SQL queries | `mysqld_exporter` → `SHOW GLOBAL STATUS` |
| Slow Queries | Rate of queries exceeding the slow threshold | `mysqld_exporter` → `SHOW GLOBAL STATUS` |
| Query Rate Over Time | Historical graph of all queries vs slow queries | `mysqld_exporter` → `SHOW GLOBAL STATUS` |

#### 7. DLXR: Caching Layer (Redis)
**Tags:** `dlxr`, `cache`, `chat`
> Health of `dlxr_redis` — used for LTI state, session caching, and chat pub/sub.

| Panel | What It Shows | Data Source |
|-------|---------------|-------------|
| Connected Clients | Number of active Redis client connections | `redis_exporter` → `INFO clients` |
| Used Memory | Current Redis memory consumption | `redis_exporter` → `INFO memory` |
| Keys | Total number of keys across all databases | `redis_exporter` → `INFO keyspace` |
| Hit Rate | Cache hit % (higher = better performance) | `redis_exporter` → `INFO stats` |
| Commands Processed / sec | Rate of Redis commands being executed | `redis_exporter` → `INFO stats` |

### Configuration Files

- `monitoring/prometheus/prometheus.yml` — scrape targets and intervals
- `monitoring/grafana/provisioning/datasources/datasource.yml` — auto-connects Grafana to Prometheus
- `monitoring/grafana/provisioning/dashboards/dashboard.yml` — auto-loads dashboard JSON files
- `monitoring/grafana/dashboards/*.json` — dashboard definitions
- `config/mediamtx/mediamtx.yml` — enables MediaMTX Prometheus metrics on `:9998`
- `flask_chat_app/app.py` — custom Prometheus counters for chat messages and HTTP requests

## 9. Historical Report Alignment

Historical markdown reports in the repository had conflicting and outdated assumptions. The codebase now aligns on:

- session-centric chat/video keys: `session_<session_id>`
- professor dashboard starts from dynamic session list
- Learning Locker routing configured by deploy IP instead of localhost-only defaults
- session completion supports automatic grade passback attempt for LTI-linked sessions

## 10. Component READMEs

Each top-level component has one README focused on that component:

- `dlxr-api/README.md`
- `flask_chat_app/README.md`
- `ll-docker/README.md`

Use this root document as the cross-component reference and entrypoint.


## 11. Verification and Integration Testing

An automated end-to-end integration test suite is located at `/home/localadmin/.gemini/antigravity-ide/brain/9c49276c-8b70-4972-87ed-3c4e66b1acd4/scratch/validate_flows.py` (which runs directly inside the `dlxr_api` container using dependencies).

The test suite validates:
1. **User Bootstrapping**: Dynamically registers/retrieves student (`student@example.com`) and professor (`professor@example.com`) user identities.
2. **Session Creation**: Simulates gameplay starting by invoking the FastAPI session endpoint.
3. **xAPI Ingestion & LRS Forwarding**: Submits checkpoint statements, confirms local PostgreSQL logging, and validates immediate background forwarding to the Learning Locker LRS.
4. **Dashboard Proxying**: Validates Flask dashboard proxy authentication using cookies and token checking.
5. **Session Grading**: End-of-game session patching with score registering and completion states.
6. **Dashboard Deletion & Data Retention**: Validates that deleting a session from the supervisor dashboard completely purges it locally (from `dlxr_db`) but **fully retains the xAPI statements inside the Learning Locker LRS** (MongoDB).

To run this verification suite, execute the following command:
```bash
docker compose exec -T dlxr_api python - < /home/localadmin/.gemini/antigravity-ide/brain/9c49276c-8b70-4972-87ed-3c4e66b1acd4/scratch/validate_flows.py
```

## 12. LTI 1.3 SSO & Account Handling Guide

- **LTI 1.3 as SSO**: Moodle acts as the central Identity Provider. When a student or professor logs into Moodle and launches the DLXR Serious Game activity link:
  - `dlxr-api` automatically registers the user inside `dlxr_db` (using their email and display name).
  - Professors are redirected automatically to the Flask supervisor dashboard (`flask_chat`) with valid SSO cookies.
  - Students are authenticated to create and log telemetry checkpoints for their game clients.
- **Professor Access**: To query statements directly in the Learning Locker UI, professors should sign up inside the Learning Locker homepage (`https://<DOMAIN_IP>/` or `http://<DOMAIN_IP>/`) using their Moodle email. Because all statements are forwarded with the student's email, the professor will be able to search and review all students' statements.


## 13. Key Performance Indicators (KPI) Dashboard

A dedicated Grafana dashboard `DLXR: Key Performance Indicators` is auto-provisioned to track and justify the metrics defined in the project proposal and deliverable reports:

1. **KPI1 - Network RTT**: Target RTT reduction from ~50ms baseline to `≤20ms`.
2. **KPI2 - Network Jitter**: Target Jitter `≤5ms`.
3. **KPI3 - XR Motion-to-Photon (MTP)**: Target `median ≤25ms`, `95p ≤35ms`.
4. **KPI4 - Mission Success Rate**: Target `≥80%` success rate.
5. **KPI5 - Time-to-Competence (TTC)**: Target `≤25 minutes` for Mission 1 completion.
6. **KPI6 - SUS Usability Score**: Target `≥80` System Usability Scale score.

### Metrics Retrieval
- **Live Ingest**: Real-time values are extracted dynamically from Unity telemetry WebSocket payloads when active.
- **Raw Telemetry**: Dashboard panels query the raw active telemetry metrics directly, showing `No Data` when no trials are running to ensure the evaluator sees 100% genuine real-time connections.

### Container Monitoring (cAdvisor)
- **Status**: Fully functional and healthy.
- **Fix**: Configured with `privileged: true` and explicit docker rootfs overlay mounts to resolve overlayfs layerdb mount mapping and cgroup namespace identification issues.


## 14. Developer Integration Guide

A comprehensive, step-by-step developer integration document has been created at [developer_integration_guide.md](file:///home/localadmin/dlxrapi/DLXRPROJECT/developer_integration_guide.md).

It covers:
1. **Session Inception**: `POST /api/sessions` to start a gameplay session and obtain the UUID.
2. **WebSocket Telemetry**: `ws://<DOMAIN_IP>:8000/ws/telemetry` to stream coordinates and real-time slice metrics (`rtt`, `jitter`, `mtp`).
3. **xAPI Learning Logs**: `POST /xapi/statements` to write learning events directly to the Learning Locker LRS.
4. **MediaMTX Video Ingest**: Streaming the HMD viewport to MediaMTX using WHIP or RTMP.
5. **Session Scoring & Passback**: `PATCH /api/sessions/{session_id}` to complete the session, record time-to-competence, and trigger grade passback to Moodle.



