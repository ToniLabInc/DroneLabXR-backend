# DroneLabXR metrics: definitions and workflow

The six KPIs of the project (6G-PATH Open Call, report D4.2, table "KPIs description") are computed by the
server from stored raw measurements. This document says exactly what is measured, by whom, and how the number is
calculated, and how to run a test or pilot so that the results can be defended.

## 1. Rules that keep the numbers honest

1. **Raw data first.** Every measurement is stored in PostgreSQL with its timestamp (server clock). KPIs are always
   recomputed from the raw rows, so any number can be reproduced and exported.
2. **One definition.** The SQL function `kpi_summary(run, from, to, include_test_data)` is the only implementation
   of KPI1-KPI6. The API report, `./scripts/experiment.sh report` and the Grafana KPI dashboard all call it.
3. **Every value has a sample count.** A KPI with nothing measured is empty ("no data"); targets are never shown in
   place of measurements. `DATA` rows tell how many sessions had each kind of measurement.
4. **Server-measured where possible.** RTT is measured by the API, jitter/loss/bitrate by the video server. Values
   only the headset can know (motion-to-photon, frame rate) must carry the name of the measuring method
   (`mtp_source`); undeclared ones are counted separately.
5. **Test data is labelled.** Sessions created by scripts or debugging (`synthetic`) are excluded unless asked for.
   Experiment runs keep pilot days, network profiles and developer tests apart.
6. **No optimistic outcomes.** A session is a success only if the game reported `outcome: completed`. Abandoned
   sessions become `timeout` (ending at their last activity). Sessions ended without an outcome are `unknown` and
   are excluded from the success rate, and their number is reported.

## 2. KPI definitions

Scope of every KPI: sessions of the selected run (or all runs), **started** within the selected time window,
without test data unless included. Targets come from `.env` (`KPI*_TARGET*`) and are only compared, never displayed
as values.

| KPI | Value | Measured by | How |
|---|---|---|---|
| KPI1 Network RTT | median (and p95) ms | DLXR API, server clock | Every `TELEMETRY_PING_INTERVAL_SECONDS` (2 s) the API sends `ping` on the headset's telemetry WebSocket; RTT = time until the matching `pong`. Pings unanswered within `TELEMETRY_PING_TIMEOUT_SECONDS` are counted as lost. |
| KPI2 Jitter | median (and p95) ms | MediaMTX (video server) | RTP interarrival jitter (RFC 3550, smoothed 1/16) of the headset's WebRTC video arriving at the server, read every `VIDEO_STATS_POLL_INTERVAL_SECONDS` (5 s), converted with the 90 kHz video clock. Secondary row: RTT variation = mean absolute difference between consecutive RTT probes. |
| KPI3 Motion-to-photon | median and p95 ms | headset OpenXR runtime | `mtp_ms` telemetry samples with `mtp_source` (e.g. OpenXR `XR_META_performance_metrics` counter `/perfmetrics_meta/app/motion_to_photon_latency`). |
| KPI4 Mission success rate | % | DLXR API sessions | Mission `KPI_SUCCESS_MISSION_ID` (2): completed / (completed + failed + aborted + timeout) over ended sessions. Second row: % of learners with at least one completed attempt. |
| KPI5 Time-to-competence | median (and mean) minutes | DLXR API sessions, server clock | Mission `KPI_TTC_MISSION_ID` (1), per learner: total play time (sum of session durations) of all attempts up to and including the first completed one. Learners who never completed are not in the median; the row "Learners who attempted" shows how many there were. |
| KPI6 SUS score | mean (and median), 0-100 | learners (questionnaire) | Standard 10-item System Usability Scale (Brooke, 1996). The server computes each score from the raw answers: odd items (a-1), even items (5-a), sum x 2.5. |

Additional rows: headset frame rate (median and 5th percentile), video bitrate and packet loss (MediaMTX), and the
data coverage rows (`DATA`).

### What the numbers mean (limits to state in reports)

- **KPI1** is an application-level RTT over TCP (WebSocket): it includes the network round trip and the time the
  headset needs to answer (small when the game answers on its network thread, see the game guide). TCP
  retransmissions appear as RTT spikes. The project plan also mentions network-side measurements (ORO NWDAF); those
  come from the testbed operator and can be compared with KPI1.
- **KPI2** is one-way (headset -> server) jitter of the real video traffic. Video frames are sent as bursts of
  packets, which contributes to RTP jitter; the value is still directly comparable between network profiles.
- **KPI3** cannot be verified by the server. The source label tells how it was measured; values without a declared
  method are counted in the row "MTP samples without a declared measurement method".
- **KPI4/KPI5** depend on the game reporting outcomes correctly (`completed` only when the mission objective is
  reached).
- **Small samples**: look at `samples` before drawing conclusions (n = 3 learners is not a result).

## 3. Workflow for a test or pilot day

```bash
# 0. Before the day: verify the whole pipeline with a simulated headset (excluded from KPIs)
./scripts/smoke-test.sh

# 1. Start a run: every session started from now on is tagged with it
./scripts/experiment.sh start pilot-2026-11-05-urllc --kind pilot --profile 5g-urllc \
    --notes "6 learners, room B, Quest 3S x3, slice URLLC"

# 2. During the day: Grafana -> DroneLabXR -> Key Performance Indicators, Run = the run's name
#    check that "Sessions with RTT probes / video samples / MTP data" grow with the sessions

# 3. Learners: open the Moodle activity once, play, answer the SUS questionnaire (link on the launch page)

# 4. End of the day
./scripts/experiment.sh stop
./scripts/experiment.sh report --run pilot-2026-11-05-urllc
./scripts/experiment.sh export sessions       --run pilot-2026-11-05-urllc > sessions.csv
./scripts/experiment.sh export network_probes --run pilot-2026-11-05-urllc > rtt.csv
./scripts/experiment.sh export video_samples  --run pilot-2026-11-05-urllc > video.csv
./scripts/experiment.sh export telemetry      --run pilot-2026-11-05-urllc > telemetry.csv
./scripts/experiment.sh export sus            --run pilot-2026-11-05-urllc > sus.csv
./scripts/backup.sh
```

Comparing network profiles (eMBB vs URLLC, Wi-Fi baseline): use one run per profile and compare their reports.
Run names are unique; only one run can be active.

Run kinds: `pilot` for learners, `test` for developer/operator tests with real devices. Simulated data from scripts
is always `synthetic` and excluded by default (`--include-tests` to see it).

### Exports

CSV files contain one row per stored measurement. Learner e-mails are replaced by stable pseudonyms
(`learner-<12 hex>`, keyed HMAC) unless `--real-emails` is given; the raw xAPI statement column is removed in
pseudonymized exports. This matches the data management plan (anonymised open dataset).

## 4. Where the data lives

| Table | Content |
|---|---|
| `sessions` | one row per mission attempt: learner, mission, run, start/end (server clock), outcome, score, grade passback status |
| `network_probes` | every RTT probe (sent time, RTT or lost) |
| `video_samples` | MediaMTX samples of each headset stream: jitter, bitrate, packet loss |
| `telemetry` | telemetry frames: pose, frame rate, battery, MTP with source, game data |
| `sus_responses` | raw SUS answers and score |
| `xapi_statements` | local copy of every xAPI statement and its Learning Locker forwarding state |
| `chat_messages` | chat between professor and learner (also shows how much instructor help was needed) |
| `runs`, `kpi_settings` | experiment runs; KPI mission ids and targets from `.env` |

Grafana reads them with a read-only database account. Prometheus holds live metrics for `PROMETHEUS_RETENTION_TIME`;
KPI values never depend on Prometheus.

## 5. Data recorded before this version

Earlier versions stored network values only as numbers reported by the client, with timestamps taken when a batch
was written (not when the frame arrived), and kept KPI counters in memory (reset at each restart). Those numbers
cannot be verified. The data on the previous VM's Learning Locker consisted of one test account
(`student.dlxr@test.com`, 243 of 258 statements) and integration-test users, so the KPI values reported earlier
cannot be reproduced from stored data. Collect the KPIs again with this workflow.
