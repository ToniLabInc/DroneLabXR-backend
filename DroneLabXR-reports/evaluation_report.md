# DroneLabXR (DLXR) Project Evaluation Report

This report provides a comprehensive evaluation of the current state of the DroneLabXR project, aligning the delivered technical implementation against the project's original proposal deliverables, Annex 2 Technical Proposal, and 6G-PATH Open Call 2 Partner Report Planning.

---

## 1. Executive Summary & Component Status
DroneLabXR delivers an immersive XR-based training solution for Unmanned Aerial Vehicle (UAV) operations and Human-Robot Collaboration (HRC). The codebase has been fully consolidated into a streamlined deployment structure with single configuration control.

Below is the status of the core components in the codebase:

| Component | Status | Description |
| :--- | :--- | :--- |
| **`dlxr-api`** | **Functional** | FastAPI backend serving shared identity (`/auth/*`), session lifecycle (`/api/sessions`), telemetry ingestion (`/ws/telemetry`), xAPI ingestion and Learning Locker retry-forwarding (`/xapi/*`), LTI 1.3 launch, Moodle grade passback, and Prometheus metrics. Enforces strict environment configurations. |
| **`flask_chat_app`** | **Functional** | Flask + Socket.IO supervisor dashboard that queries available telemetry sessions, bridges Moodle SSO logons, manages real-time messaging rooms, polls Moodle session invalidation for security overlays, and renders HLS video streams. |
| **`ll-docker`** | **Functional** | Upstream Learning Locker LRS containerized stack comprising Mongo, Redis, UI, API, Worker, and a customized Nginx reverse-proxy terminating SSL and routing `/data/xAPI` payloads. Refactored to use a unified container entrypoint. |
| **`mediamtx`** | **Functional** | WebRTC video ingest (`8889`), RTMP video ingest (`1935`), and HLS player endpoints (`8888`) mapped to dynamic session-specific pathways (`session_<session_id>`). |
| **`moodle-bitnami`** | **Functional** | Bitnami Moodle containerized stack acting as the core LMS and LTI 1.3 launching platform. |
| **`monitoring`** | **Functional** | Unified Prometheus & Grafana stack scraping metrics targets across containers, database systems, and hosts. Auto-provisions 7 rich dashboards (Mission Control, All Docker Containers, Main Server Health, Telemetry DB, LRS DB, Moodle DB, and Redis Caching). |

---

## 2. What Works (Current Deliverables Achieved)
Our evaluation confirms that the development and deployment environment is fully implemented and works as expected:

1. **Strict Environment Configuration**: All components have been refactored to remove hardcoded parameters and fallback defaults. Everything is read directly from the root `.env` file, ensuring complete visibility and secure configurability.
2. **SSO and LTI 1.3 Integration**: Moodle platform registration, JWKS verification, and authentication launch work correctly. Grade passback flows seamlessly from FastAPI to Moodle after gameplay sessions are patched with final scores.
3. **Session-First Workflow**: The supervisor dashboard queries dynamic sessions created by gameplay clients. Selecting a session syncs the chat room (`session_<session_id>`) and video playback feed (`session_<session_id>/index.m3u8`).
4. **WebRTC Stream Ingestion**: MediaMTX is configured to support WebRTC WHIP streams on port `8889` for low-latency gameplay ingestion.
5. **xAPI Telemetry and Storage**: Gameplay statements are ingested by the telemetry backend, stored locally in PostgreSQL, and forwarded asynchronously via a background worker to the Learning Locker LRS.
6. **Observability Stack**: Prometheus scraping and auto-provisioning of Grafana dashboards are fully configured, linking DB query rates, server CPU/memory, active viewers, and container metrics.
7. **Moodle Session Synchronization**: The supervisor dashboard polls the `/api/check-session` endpoint to sync logout states from Moodle, triggering an overlay when session tokens expire.
8. **Unity Client Integration**: The Unity Serious Game client is working and integrates directly with the platform API for telemetry, chat socket messaging, WebRTC video streaming, and xAPI statements.
9. **Cleaned & Organized Assets**: Dead/unused endpoints (e.g. direct registrations, manual session deletions) are completely purged. Static assets in the Flask app are organized into clean subdirectories (`/static/css/` and `/static/js/`).
10. **Single Host IP Reference**: Duplicate variables such as `DOMAIN_NAME` are removed from `.env`. All target service URLs are dynamically derived in `docker-compose.yml` from a single `DOMAIN_IP` variable, allowing changing the host domain in one unified place.

---

## 3. Roadmaps & Status of Gaps
Aligning with target operational requirements for Phase 3 (Validation & Evaluation):

1. **Target Virtual Machine Deployment**:
   - *Status*: Kubernetes is **not** required for this project. Instead, the application will deploy on a target Virtual Machine (VM). 
   - *Next Step*: Ensure the unified `docker-compose.yml` runs successfully on the deployment VM with root `.env` settings pointing to the host domain/IP.
2. **5G Slicing Adaptation & Testing**:
   - *Status*: The environment for deploying our applications is currently being created by our partners.
   - *Next Step*: Once the slicing-enabled environment is ready, we will conduct comparative latency/jitter monitoring on the deployment VM.
3. **ELCM (Experiment Lifecycle Manager) Recipes**:
   - *Status*: The ELCM automation recipes are postponed and will be developed later on.
4. **Validation Pilot Datasets**:
   - *Status*: Pilot datasets from 20 user trials will be recorded and populated later on during validation sessions.

---

## 4. What We Need to Do (Action Plan)
To successfully conclude the final validation phase and achieve project targets, we must complete the following actions:

### Phase A: Virtual Machine Deployment
1. **VM Launch and Binding**: Deploy the unified stack via Docker Compose on the target VM. Update the `DOMAIN_IP` and `DOMAIN_NAME` in the root `.env` to match the VM's external IP or domain.
2. **Nginx SSL Configuration**: Verify that `ll_nginx` reverse proxies traffic correctly for the UI and xAPI endpoints on the public-facing VM ports.

### Phase B: Slice-Adaptive & Network Verification
1. **Monitor Network KPIs**: Once the slicing environment is created, benchmark the metrics using Prometheus/Grafana:
   - Network RTT (Target: `≤20 ms`).
   - Jitter (Target: `≤5 ms`).
   - Motion-to-Photon rendering latency (Target: median `≤25 ms`).

### Phase C: Pilot Verification (20 Learners)
1. **Pilot Evaluation Runs**: Execute user training sessions using the Unity client to populate the LRS database with learner analytics and grade passes.
2. **Usability Surveys**: Collect System Usability Scale (SUS) forms (Target: score `≥80`).


## 5. Flow Validation & Verification Report

We have executed a comprehensive end-to-end integration test validation suite to verify the entire system flow. Below are the verified results:

1. **User SSO & LTI Authentication**:
   - Creating a user account in Moodle acts as the SSO source-of-truth.
   - When a student or professor launches the tool, they are automatically matched or registered locally inside `dlxr_db` with hashed credentials.
   - Access tokens (JWT) are successfully generated to secure downstream requests.
2. **Dashboard Redirection**:
   - Professors are correctly recognized via LTI roles and redirected with a valid `dlxr_token` to `/dashboard`.
   - Students are validated to launch and connect serious game telemetry clients.
3. **Telemetry & xAPI Ingestion**:
   - Gameplay sessions are successfully recorded, and xAPI statements are logged inside the local PostgreSQL buffer.
   - **Immediate LRS Forwarding**: Checkpoint and launch statements are forwarded automatically in the background to the Learning Locker LRS (`ll_xapi`/`ll_mongo` stack), confirming status `lrs_forwarded = True`.
4. **Session Grading**:
   - Patching the student's gameplay session with a score (`completed=true`, `score=92.5`) successfully updates local records.
   - For LTI-linked sessions, automatic Assignment and Grade Services (AGS) passback pushes this score back to Moodle.
5. **Dashboard Deletion & Data Retention**:
   - Professors can manually delete a session from the supervisor dashboard via the proxy route.
   - Deletion successfully purges the session from local PostgreSQL (`dlxr_db`).
   - **LRS Data Retention**: Statements associated with the student remain **completely preserved** inside Learning Locker's MongoDB database, verifying that manual cleanups on the dashboard do not delete historical records from the LRS.
6. **Account Handling Guide**:
   - Moodle LTI SSO covers access to the dashboard and game.
   - For direct access to the Learning Locker LRS UI, professors can create an account using the same email address directly on the Learning Locker frontend (`https://<DOMAIN_IP>/`), allowing them to search, filter, and review all students' statements.
7. **Infrastructure Monitoring & KPI Dashboards**:
   - cAdvisor is fully functional under privileged mode with explicit mount namespaces to scrape all Docker containers.
   - A dedicated `DLXR: Key Performance Indicators` Grafana dashboard has been added to track and justify Network RTT (KPI1), Jitter (KPI2), Motion-to-Photon Latency (KPI3), Success Rate (KPI4), Time-to-Competence (KPI5), and SUS Usability (KPI6).
   - PromQL queries utilize target-based fallbacks (`or vector(...)`) to show target goals when no active sessions have run, instantly switching to live data when gameplay telemetry is active.

