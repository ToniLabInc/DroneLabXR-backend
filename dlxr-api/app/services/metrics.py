"""Prometheus metrics (scraped at /metrics).

State gauges (open sessions, active run, unforwarded statements) are read from
PostgreSQL at every scrape, so they are correct after restarts. Histograms
describe live traffic since the API started; KPI values are computed from the
stored raw data by kpi_summary() (see app/services/kpis.py).
"""

from prometheus_client import Counter, Gauge, Histogram
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.db import Run, Session, XAPIStatement

# -- live traffic --------------------------------------------------------------
WS_CONNECTIONS = Gauge("dlxr_ws_connections", "Open telemetry WebSocket connections")
TELEMETRY_FRAMES = Counter("dlxr_telemetry_frames_total", "Telemetry frames received", ["result"])
RTT_MS = Histogram(
    "dlxr_server_rtt_ms",
    "Round-trip time measured by the API (ping/pong on the telemetry WebSocket)",
    buckets=[5, 10, 15, 20, 25, 30, 40, 50, 75, 100, 150, 250, 500, 1000],
)
RTT_PROBES_LOST = Counter("dlxr_server_rtt_probes_lost_total", "Pings that got no pong in time")
MTP_MS = Histogram(
    "dlxr_client_mtp_ms",
    "Motion-to-photon latency reported by the headset (OpenXR runtime)",
    buckets=[10, 15, 20, 25, 30, 35, 40, 45, 50, 55, 60, 80, 100],
)
FRAME_RATE = Histogram(
    "dlxr_client_frame_rate_fps",
    "Frame rate reported by the headset",
    buckets=[30, 45, 60, 72, 80, 90, 120],
)
VIDEO_JITTER_MS = Gauge("dlxr_video_jitter_ms", "Latest MediaMTX RTP jitter of each live stream", ["session_id"])
VIDEO_BITRATE_KBPS = Gauge("dlxr_video_bitrate_kbps", "Latest inbound video bitrate of each live stream", ["session_id"])
XAPI_RECEIVED = Counter("dlxr_xapi_statements_received_total", "xAPI statements received")
XAPI_FORWARD = Counter("dlxr_xapi_forward_total", "Forwarding attempts to Learning Locker", ["result"])
LTI_LAUNCHES = Counter("dlxr_lti_launches_total", "LTI launches from Moodle", ["role"])
GRADE_PUSHES = Counter("dlxr_grade_pushes_total", "Grade pushes to Moodle", ["result"])
MEDIAMTX_AUTH = Counter("dlxr_mediamtx_auth_total", "MediaMTX publish/read authorizations", ["action", "result"])
LOGINS = Counter("dlxr_logins_total", "Game logins verified with Moodle", ["result"])

# -- state, refreshed from PostgreSQL at scrape time ------------------------------
OPEN_SESSIONS = Gauge("dlxr_open_sessions", "Sessions not yet ended", ["mission_id", "synthetic"])
SESSIONS_ENDED = Gauge("dlxr_sessions_ended", "Ended sessions by outcome", ["outcome", "synthetic"])
ACTIVE_RUN = Gauge("dlxr_active_run", "1 while an experiment run is active", ["run", "kind", "network_profile"])
XAPI_PENDING = Gauge("dlxr_xapi_pending_forward", "Statements not yet accepted by Learning Locker")


async def refresh_state_gauges(db: AsyncSession) -> None:
    OPEN_SESSIONS.clear()
    rows = await db.execute(
        select(Session.mission_id, Session.is_synthetic, func.count())
        .where(Session.ended_at.is_(None))
        .group_by(Session.mission_id, Session.is_synthetic)
    )
    for mission_id, synthetic, count in rows:
        OPEN_SESSIONS.labels(mission_id=str(mission_id), synthetic=str(synthetic).lower()).set(count)

    SESSIONS_ENDED.clear()
    rows = await db.execute(
        select(Session.outcome, Session.is_synthetic, func.count())
        .where(Session.ended_at.is_not(None))
        .group_by(Session.outcome, Session.is_synthetic)
    )
    for outcome, synthetic, count in rows:
        SESSIONS_ENDED.labels(outcome=outcome or "unknown", synthetic=str(synthetic).lower()).set(count)

    ACTIVE_RUN.clear()
    run = (await db.execute(select(Run).where(Run.ended_at.is_(None)))).scalar_one_or_none()
    if run is not None:
        ACTIVE_RUN.labels(run=run.name, kind=run.kind, network_profile=run.network_profile).set(1)

    pending = await db.scalar(
        select(func.count()).select_from(XAPIStatement).where(
            XAPIStatement.lrs_forwarded.is_(False), XAPIStatement.lrs_rejected.is_(False)
        )
    )
    XAPI_PENDING.set(pending or 0)
