"""Prometheus metrics for Grafana dashboards.

These are scraped by Prometheus at /metrics and visualised in Grafana.
"""

from prometheus_client import Counter, Gauge, Histogram

# -- Session metrics --
ACTIVE_SESSIONS = Gauge(
    "dlxr_active_sessions",
    "Number of currently active XR sessions",
)
TOTAL_SESSIONS = Counter(
    "dlxr_sessions_total",
    "Total sessions started",
    ["mission_id"],
)
COMPLETED_SESSIONS = Counter(
    "dlxr_sessions_completed_total",
    "Total sessions completed successfully",
    ["mission_id"],
)

# -- Telemetry metrics --
TELEMETRY_EVENTS = Counter(
    "dlxr_telemetry_events_total",
    "Total telemetry events received",
)
FRAME_RATE = Histogram(
    "dlxr_frame_rate",
    "Frame rate reported by XR headsets",
    buckets=[30, 45, 60, 72, 80, 90, 120],
)

# -- xAPI metrics --
XAPI_STATEMENTS = Counter(
    "dlxr_xapi_statements_total",
    "Total xAPI statements stored",
)

# -- WebSocket metrics --
WS_CONNECTIONS = Gauge(
    "dlxr_ws_connections",
    "Active WebSocket connections",
)

# -- LTI metrics --
LTI_LAUNCHES = Counter(
    "dlxr_lti_launches_total",
    "Total LTI 1.3 launches from Moodle",
)
LTI_GRADE_PUSHES = Counter(
    "dlxr_lti_grade_pushes_total",
    "Total grades pushed back to Moodle via LTI AGS",
)

# -- KPI / KVI metrics --
NETWORK_RTT = Histogram(
    "dlxr_network_rtt_ms",
    "Network Round-Trip Time in milliseconds",
    buckets=[5, 10, 15, 20, 30, 40, 50, 75, 100],
)

NETWORK_JITTER = Histogram(
    "dlxr_network_jitter_ms",
    "Network jitter in milliseconds",
    buckets=[1, 2, 3, 4, 5, 8, 10, 15, 20],
)

MOTION_TO_PHOTON = Histogram(
    "dlxr_motion_to_photon_ms",
    "Motion-to-photon rendering latency in milliseconds",
    buckets=[10, 15, 20, 25, 30, 35, 40, 45, 50, 55, 60],
)

TIME_TO_COMPETENCE = Histogram(
    "dlxr_time_to_competence_seconds",
    "Time to complete Mission 1 in seconds",
    buckets=[300, 600, 900, 1200, 1500, 1800, 2100, 2400],
)

# -- Headset Battery level --
BATTERY_LEVEL = Gauge(
    "dlxr_battery_level_percent",
    "Current battery level of the XR headset in percent",
    ["session_id"],
)

