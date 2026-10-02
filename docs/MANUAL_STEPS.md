# Manual steps

What has to be done by a person, in order. Everything else (Moodle course and accounts, LTI registration,
Learning Locker accounts and xAPI client, database roles, Grafana) is configured automatically by the containers.

## 1. Prepare the target machine

1. Docker Engine 24 or newer with the Compose plugin (`docker compose version` must work). On Ubuntu:
   `sudo apt install docker.io docker-compose-v2` (or Docker's own repository).
2. The user who runs the stack must be in the `docker` group (`sudo usermod -aG docker $USER`, then log in again),
   or prefix the commands with `sudo`.
3. Clock synchronisation must be on (`timedatectl` shows "System clock synchronized: yes"): all timestamps and
   durations of the KPIs use the server clock.
4. Free disk space: about 15 GB.

## 2. Install the project

```bash
git clone <repository> DroneLabXR-backend && cd DroneLabXR-backend
./scripts/init-env.sh <TARGET_MACHINE_IP>
./scripts/preflight.sh
docker compose up -d --build
./scripts/smoke-test.sh
```

- `<TARGET_MACHINE_IP>` is the address the headsets and the professors' browsers use. If the headsets reach the
  machine through another address too (e.g. a 5G network address and a VPN address), add every one of them,
  comma-separated, to `MEDIAMTX_WEBRTC_ICE_HOSTS` in `.env`, otherwise the video cannot connect.
- `init-env.sh` generates every password and secret. **Keep `.env` safe** (it is not in git) and keep a copy of it
  together with the backups: without it the data cannot be used by a new installation.
- `preflight.sh` stops on a port that is already used. The defaults avoid the ports of the containers that must not
  be touched on the target (8000, 8080, 8081, 8989, 6550, 27017, 27018); if another program uses one of the new
  ports, change it in `.env`.
- The first `up` builds the Learning Locker image (about 15 minutes) and installs Moodle (about 5 minutes).
- The smoke test must end with "N/N checks passed". It leaves test grades for student 1 in the Moodle gradebook
  (Mission 1: 91, Mission 2: 40) and one test SUS answer (flagged as test data).

## 3. Firewall

Allow inbound from the headsets' network and the professors' network:

| Port | Protocol |
|---|---|
| `MOODLE_HTTP_PORT` (18080), `API_PORT` (18000), `CHAT_PORT` (15000), `MEDIAMTX_WEBRTC_PORT` (18889), `LL_HTTPS_PORT` (10443), `GRAFANA_PORT` (13000) | TCP |
| `MEDIAMTX_WEBRTC_UDP_PORT` (18189) | **UDP** |

Example with ufw: `sudo ufw allow 18080,18000,15000,18889,10443,13000/tcp && sudo ufw allow 18189/udp`.
Docker publishes ports through its own firewall rules, so check from another machine
(`curl http://<IP>:18000/health`) rather than relying on the host firewall's status output.

## 4. Things to hand over

- **Game developer**: `docs/GAME_DEVELOPER_GUIDE.md`, the machine address and the ports (`.env`). The current game
  build must be changed (checklist in section 10 of the guide): Moodle login, `outcome` when a session ends,
  pong answers on the telemetry WebSocket (KPI1), MTP only from the OpenXR runtime with its source (KPI3), video
  path `session_<id>`, constant xAPI activity IRIs.
- **Professor**: Moodle address and the professor account (`SEED_PROFESSOR_USERNAME` / `SEED_PROFESSOR_PASSWORD` in
  `.env`); the same e-mail/password works in Learning Locker. Share passwords through a secure channel.
- **Students**: Moodle username/password. Each student opens the DroneLabXR activity in Moodle once (grade
  passback and questionnaire link), then logs into the game with the same credentials.
- **Operators**: Grafana (`GRAFANA_ADMIN_*`), Moodle administrator (`MOODLE_ADMIN_*`), Learning Locker
  administrator (`LL_ADMIN_*`), and `docs/METRICS.md` for test/pilot days.

## 5. Real pilot learners

The four seeded students are demo accounts (their passwords are reset to `.env` on every Moodle start). Create the
real learners in Moodle: *Site administration > Users > Add a new user*, or *Upload users* with a CSV file, and
enrol them in the course `SEED_COURSE_SHORTNAME` as students. More professors: enrol them as *Teacher*.

## 6. On a machine shared with other services

- Only use `docker compose ...` from this folder: it acts on this project's containers, networks and volumes only.
- Never run `docker system prune`, `docker volume prune` or `docker image prune -a` on that machine: they also
  delete the data and images of the other projects.
- The stack's containers have CPU and memory limits (`*_CPUS`, `*_MEM_LIMIT` in `.env`) and rotated logs; lower
  the limits if `preflight.sh` warns that they exceed the machine's memory.

## 7. Optional / decisions for the team

- **HTTPS**: the stack uses HTTP inside the testbed/VPN (LTI works because Moodle and the API share the host name).
  If it must be reachable from the internet, put a TLS reverse proxy in front of it and set the public URLs.
- **Git**: `.env`, `dlxr-api/lti-keys/` and `ll-docker/nginx/certs/` are generated per machine and ignored by git.
  The previously committed `.env` and LTI keys were removed from the git index in this working copy: commit those
  deletions, and treat the old secrets (in git history) as public. They are not used anymore.
- **Backups**: run `./scripts/backup.sh` after every test/pilot day and copy `backups/` and `.env` off the machine.
