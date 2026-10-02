# DroneLabXR backend

Backend of the DroneLabXR VR serious game (Meta Quest 3S): Moodle course with LTI 1.3 single sign-on and grade
passback, gameplay sessions, telemetry, live video of the headset view, chat between professor and learner, xAPI
learning records, and **measured** KPIs (network RTT, jitter, motion-to-photon, success rate, time-to-competence, SUS).

Everything runs with Docker Compose on one machine (the game runs on the headset). Every setting lives in `.env`.

| Document | For |
|---|---|
| [docs/MANUAL_STEPS.md](docs/MANUAL_STEPS.md) | what a person has to do on a new machine and around the deployment |
| [docs/GAME_DEVELOPER_GUIDE.md](docs/GAME_DEVELOPER_GUIDE.md) | the Unity developer: addresses, ports, every call the game makes |
| [docs/METRICS.md](docs/METRICS.md) | how each KPI is measured and the workflow for tests and pilots |

## 1. What runs

```
 Meta Quest 3S (game)                         Professor's browser
   | REST + WebSocket   | WebRTC WHIP            | dashboard + WebRTC WHEP     | Moodle
   v                    v                        v                            v
 dlxr_api :18000 <-- MediaMTX :18889/udp18189 --> flask_chat :15000      moodle :18080
   |   |   \___ auth hook / stats __/                 |  (Socket.IO chat)     (LTI 1.3 platform,
   |   |                                              |                        identity provider)
   |   +--> PostgreSQL (sessions, measurements)       |
   +------> Learning Locker (xAPI LRS) :10443         +--> dlxr_api (token checks, chat history)
 Prometheus <- API, dashboard, MediaMTX, host    Grafana :13000 (KPIs from PostgreSQL + live metrics)
```

| Service | Purpose |
|---|---|
| `dlxr_api` (FastAPI) | game login (verified by Moodle), sessions, telemetry WebSocket with server-side RTT probes, xAPI store-and-forward, LTI 1.3 launch, per-mission grade passback, experiment runs, KPI reports, SUS questionnaire, MediaMTX authorization |
| `flask_chat` | professor dashboard: session list, live headset video (WebRTC), chat (Socket.IO) |
| `mediamtx` | video server: the headset publishes with WHIP, the dashboard plays with WHEP |
| `dlxr_db`, `dlxr_redis` | PostgreSQL (all measurements) and Redis (LTI state, Learning Locker queues) |
| `moodle`, `moodle_mariadb` | Moodle 4.5 LTS. Configures itself on every start: course, professor, students, LTI tool, activity |
| `ll_*` | Learning Locker v2.8.2 (xAPI LRS); `ll_setup` creates its admin, store and the API's xAPI client |
| `prometheus`, `grafana`, `node_exporter` | monitoring; Grafana dashboards "Key Performance Indicators", "Video server (MediaMTX)", "Host" |

### Ports (all from `.env`; defaults avoid 8000, 8080, 8081, 8989, 6550, 27017, 27018)

| Port | Used by | What |
|---|---|---|
| `MOODLE_HTTP_PORT` 18080/tcp | browsers | Moodle |
| `API_PORT` 18000/tcp | headset, browsers (LTI) | DLXR API (REST + WebSocket `/ws/telemetry`) |
| `CHAT_PORT` 15000/tcp | browsers, headset | supervisor dashboard + Socket.IO chat |
| `MEDIAMTX_WEBRTC_PORT` 18889/tcp | headset, browsers | WebRTC signalling (WHIP/WHEP) |
| `MEDIAMTX_WEBRTC_UDP_PORT` 18189/udp | headset, browsers | WebRTC media (must be reachable over **UDP**) |
| `LL_HTTPS_PORT` 10443/tcp | browsers | Learning Locker (self-signed certificate) |
| `GRAFANA_PORT` 13000/tcp | browsers | Grafana |
| `DB_PORT` 15432, `PROMETHEUS_PORT` 19090 | admins | bound to `ADMIN_BIND_IP` (127.0.0.1 = this machine only) |

## 2. Install on a machine

Requirements: Linux, Docker Engine 24+ with the Compose plugin, ~15 GB disk, 8 GB RAM recommended.

```bash
git clone <this repository> DroneLabXR-backend && cd DroneLabXR-backend
./scripts/init-env.sh <IP_OF_THIS_MACHINE>   # writes .env with fresh secrets, LTI keys, TLS certificate
./scripts/preflight.sh                        # checks Docker, .env, free ports, keys, line endings, memory
docker compose up -d --build                  # first build ~15 min (Learning Locker), first Moodle start ~5 min
docker compose ps                             # wait until moodle and dlxr_api are "healthy"
./scripts/smoke-test.sh                       # end-to-end test: must end with "N/N checks passed"
```

`<IP_OF_THIS_MACHINE>` (`DOMAIN_IP`) is the address the headset and the browsers use to reach this machine.
Open the ports of the table above in the firewall (TCP and the UDP port). Details: [docs/MANUAL_STEPS.md](docs/MANUAL_STEPS.md).

## 3. Accounts created automatically

Moodle configures itself on every start from `.env` (`moodle/configure.php`):

| Account | Where | Login |
|---|---|---|
| Moodle administrator | Moodle | `MOODLE_ADMIN_USER` / `MOODLE_ADMIN_PASSWORD` |
| Professor (editing teacher of the course) | Moodle, Learning Locker | `SEED_PROFESSOR_USERNAME` (or e-mail) / `SEED_PROFESSOR_PASSWORD` |
| 4 students, enrolled in the course | Moodle and the game | `SEED_STUDENT_n_USERNAME` (or e-mail) / `SEED_STUDENT_n_PASSWORD` |
| Learning Locker administrator | Learning Locker | `LL_ADMIN_EMAIL` / `LL_ADMIN_PASSWORD` |
| Grafana administrator | Grafana | `GRAFANA_ADMIN_USER` / `GRAFANA_ADMIN_PASSWORD` |

Course `SEED_COURSE_SHORTNAME` ("DroneLabXR - Drone Pilot Training") contains the LTI activity
`SEED_LTI_ACTIVITY_NAME`. The seeded accounts are kept in sync with `.env` on every Moodle start (a password changed
in Moodle is reset to the `.env` value). Real pilot learners are normal Moodle users created by the administrator.

## 4. How it is used

**Professor**: log into Moodle, open the course, click the DroneLabXR activity. It opens the supervisor dashboard
(no second login): sessions of the learners, live headset video of the selected session, chat with the learner.
Sessions show `Live` (data received in the last minute), `Idle` (open, nothing received), or their outcome. The
dashboard stops the video while the tab is hidden and restarts it when shown again. Logging out of Moodle also
locks the dashboard.

**Student**: open the DroneLabXR activity in Moodle once (this registers the course for grade passback and shows the
link to the usability questionnaire), then log into the game on the headset with the Moodle username (or e-mail)
and password. Each mission's grade appears in its own gradebook column "DroneLabXR - Mission N".

**Game**: see [docs/GAME_DEVELOPER_GUIDE.md](docs/GAME_DEVELOPER_GUIDE.md).

## 5. Metrics and experiments

KPIs are computed from stored raw measurements by one SQL function (`kpi_summary`), used by both the API report
and the Grafana KPI dashboard. Each value comes with its sample count; with nothing measured the value is empty.
Test data (`synthetic`) is excluded unless asked for. Details and definitions: [docs/METRICS.md](docs/METRICS.md).

```bash
./scripts/experiment.sh start pilot-1-urllc --kind pilot --profile 5g-urllc --notes "6 learners, room B"
./scripts/experiment.sh status
./scripts/experiment.sh stop
./scripts/experiment.sh report --run pilot-1-urllc
./scripts/experiment.sh export network_probes --run pilot-1-urllc > rtt.csv   # learners pseudonymized
```

Grafana (`http://DOMAIN_IP:GRAFANA_PORT`, folder DroneLabXR): **Key Performance Indicators** (choose run, time range,
test data on/off), **Video server (MediaMTX)** (bitrate, RTP jitter and loss of each headset stream, frames dropped for
slow viewers), **Host** (CPU, memory, load, disk).

## 6. Operation

```bash
docker compose ps                         # status (healthy/unhealthy)
docker compose logs -f dlxr_api           # logs of one service (rotated: DOCKER_LOG_MAX_SIZE x DOCKER_LOG_MAX_FILE)
docker compose up -d                      # (re)start after changing .env
docker compose up -d --build              # after updating the code
docker compose down                       # stop everything (data stays in Docker volumes)
docker stats                              # live CPU/memory per container
```

Only use `docker compose` commands from this folder on a shared machine: they act on this project only. Never run
`docker system prune` or `docker volume prune` there; they would delete other projects' data too.

Every container has CPU and memory limits (`*_CPUS`, `*_MEM_LIMIT`) so the stack cannot slow down the other services
of the machine, and log files are rotated.

### Backup and restore

```bash
./scripts/backup.sh        # backups/<UTC time>/: PostgreSQL, Learning Locker, Moodle database + files
```

Restore into a running stack (same `.env`):

```bash
B=backups/<time>
docker compose exec -T dlxr_db pg_restore --clean --if-exists -U "$DB_USER" -d "$DB_NAME" < $B/dlxr-postgres.dump
docker compose exec -T ll_mongo mongorestore --drop --port "$LL_MONGO_INTERNAL_PORT" --archive --gzip < $B/learninglocker-mongo.archive.gz
gunzip -c $B/moodle-mariadb.sql.gz | docker compose exec -T -e MYSQL_PWD="$MOODLE_DB_ROOT_PASSWORD" moodle_mariadb mysql -uroot "$MOODLE_DB_NAME"
docker compose exec -T moodle tar -C /bitnami -xzf - < $B/moodle-files.tar.gz && docker compose restart moodle
```
(load the variables first with `set -a; . ./.env; set +a`).

## 7. Troubleshooting

| Symptom | Cause / fix |
|---|---|
| `docker compose` says "required variable X is missing a value" | `.env` is incomplete: compare with `.env.example` |
| "bind source path does not exist" | keys/certificate missing: `./scripts/generate-keys.sh` |
| preflight: port already used | change that port in `.env` (another program uses it) |
| Moodle stays "starting" | first installation takes several minutes: `docker compose logs -f moodle` |
| Moodle log: "deployment id N ... LTI_DEPLOYMENT_ID" | set `LTI_DEPLOYMENT_ID=N` in `.env`, `docker compose up -d` |
| Moodle redirects to another address | Moodle only answers on `http://DOMAIN_IP:MOODLE_HTTP_PORT` (fixed `wwwroot`) |
| Video never starts, signalling works | UDP `MEDIAMTX_WEBRTC_UDP_PORT` blocked, or the headset cannot reach `MEDIAMTX_WEBRTC_ICE_HOSTS` |
| Grade not in Moodle | dashboard/API session `grade_status`: `no_lti_context` = the learner never opened the activity in Moodle |
| Dashboard says "Session expired" | the Moodle session ended (logout): open the activity in Moodle again |
| KPI shows "no data" | nothing of that kind was measured in the selected scope; see the DATA rows of the report |

## 8. Repository

```
.env.example            every setting, documented (copy: ./scripts/init-env.sh)
docker-compose.yml      the whole stack
dlxr-api/               FastAPI service (app/), database migrations (alembic/)
flask_chat_app/         supervisor dashboard (app.py, templates/, static/)
mediamtx/mediamtx.yml   video server configuration (ports/hosts come from .env)
moodle/                 Moodle self-configuration (entrypoint.sh, configure.php)
ll-docker/              Learning Locker image, setup script, HTTPS proxy template
monitoring/             Prometheus configuration template, Grafana provisioning and dashboards
scripts/                init-env, generate-keys, preflight, smoke-test, experiment, backup, build-dashboard-css
tests/                  end-to-end smoke test (simulated headset and professor)
docs/                   manual steps, game developer guide, metrics
```

Image versions are pinned in `docker-compose.yml`; Python dependencies are locked in each `requirements.txt`.
