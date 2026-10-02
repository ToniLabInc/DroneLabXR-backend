"""SQLAlchemy models. The schema itself is created by the Alembic migrations."""

import uuid
from datetime import datetime

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

ROLE_LEARNER = "learner"
ROLE_INSTRUCTOR = "instructor"

# Session outcomes. "unknown" = the client ended the session without saying
# whether the mission was completed; such sessions are excluded from KPI4.
OUTCOMES = ("completed", "failed", "aborted", "timeout", "unknown")


class Base(DeclarativeBase):
    pass


class User(Base):
    """One person. Identity comes from Moodle (LTI launch or Moodle login)."""

    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    email: Mapped[str] = mapped_column(String(320), unique=True, index=True)
    display_name: Mapped[str] = mapped_column(String(256))
    username: Mapped[str | None] = mapped_column(String(100))
    moodle_user_id: Mapped[int | None] = mapped_column(Integer, unique=True)
    role: Mapped[str] = mapped_column(String(16), default=ROLE_LEARNER)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class LtiLaunchContext(Base):
    """What Moodle sent in the user's latest LTI launch of a resource link.

    Kept so grades can be sent later (AGS) without depending on a cache.
    """

    __tablename__ = "lti_launch_contexts"
    __table_args__ = (UniqueConstraint("user_id", "resource_link_id", name="uq_lti_context_user_link"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    lti_user_sub: Mapped[str] = mapped_column(String(256))
    resource_link_id: Mapped[str] = mapped_column(String(256))
    course_context_id: Mapped[str | None] = mapped_column(String(256))
    course_title: Mapped[str | None] = mapped_column(String(512))
    ags_lineitems_url: Mapped[str | None] = mapped_column(String(1024))
    ags_scopes: Mapped[list | None] = mapped_column(JSON)
    roles: Mapped[list | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    last_launch_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Run(Base):
    """An experiment run (e.g. one pilot day on one network slice).

    Sessions created while a run is active are tagged with it.
    """

    __tablename__ = "runs"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(128), unique=True)
    kind: Mapped[str] = mapped_column(String(16))  # pilot | test
    network_profile: Mapped[str] = mapped_column(String(128))
    notes: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Session(Base):
    """One gameplay attempt of one mission by one learner."""

    __tablename__ = "sessions"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    learner_id: Mapped[str] = mapped_column(String(256), index=True)
    mission_id: Mapped[int] = mapped_column(Integer, index=True)
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), index=True)
    run_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("runs.id", ondelete="SET NULL"), index=True)
    is_synthetic: Mapped[bool] = mapped_column(Boolean, default=False)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    last_activity_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    end_reason: Mapped[str | None] = mapped_column(String(32))  # client | idle_timeout | max_duration
    completed: Mapped[bool] = mapped_column(Boolean, default=False)
    outcome: Mapped[str | None] = mapped_column(String(16))
    score: Mapped[float | None] = mapped_column(Float)
    client_info: Mapped[dict | None] = mapped_column(JSON)
    grade_status: Mapped[str | None] = mapped_column(String(32))  # sent | failed | no_lti_context | not_applicable
    grade_detail: Mapped[str | None] = mapped_column(Text)


class TelemetryEvent(Base):
    """One telemetry frame sent by the headset. received_at is the server clock."""

    __tablename__ = "telemetry"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    session_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("sessions.id", ondelete="CASCADE"), index=True)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    client_ts: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    pos_x: Mapped[float | None] = mapped_column(Float)
    pos_y: Mapped[float | None] = mapped_column(Float)
    pos_z: Mapped[float | None] = mapped_column(Float)
    rot_x: Mapped[float | None] = mapped_column(Float)
    rot_y: Mapped[float | None] = mapped_column(Float)
    rot_z: Mapped[float | None] = mapped_column(Float)
    rot_w: Mapped[float | None] = mapped_column(Float)
    frame_rate: Mapped[float | None] = mapped_column(Float)
    battery_level: Mapped[float | None] = mapped_column(Float)
    # Client-reported measurements; *_source says how the headset measured them.
    mtp_ms: Mapped[float | None] = mapped_column(Float)
    mtp_source: Mapped[str | None] = mapped_column(String(64))
    client_rtt_ms: Mapped[float | None] = mapped_column(Float)
    client_jitter_ms: Mapped[float | None] = mapped_column(Float)
    client_net_source: Mapped[str | None] = mapped_column(String(64))
    event_type: Mapped[str | None] = mapped_column(String(128))
    event_data: Mapped[dict | None] = mapped_column(JSON)


class NetworkProbe(Base):
    """Server-measured round trip on the telemetry WebSocket (ping -> pong)."""

    __tablename__ = "network_probes"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    session_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("sessions.id", ondelete="CASCADE"), index=True)
    sent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    rtt_ms: Mapped[float | None] = mapped_column(Float)
    lost: Mapped[bool] = mapped_column(Boolean, default=False)
    method: Mapped[str] = mapped_column(String(32))


class VideoSample(Base):
    """MediaMTX statistics of the headset's WebRTC stream, sampled by the API."""

    __tablename__ = "video_samples"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    session_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("sessions.id", ondelete="CASCADE"), index=True)
    sampled_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    mediamtx_session_id: Mapped[str] = mapped_column(String(64))
    inbound_bytes: Mapped[int] = mapped_column(BigInteger)
    rtp_packets: Mapped[int] = mapped_column(BigInteger)
    rtp_packets_lost: Mapped[int] = mapped_column(BigInteger)
    jitter_ms: Mapped[float] = mapped_column(Float)
    bitrate_kbps: Mapped[float | None] = mapped_column(Float)
    loss_pct: Mapped[float | None] = mapped_column(Float)


class XAPIStatement(Base):
    """Local copy of every xAPI statement (forwarded to Learning Locker)."""

    __tablename__ = "xapi_statements"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    session_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("sessions.id", ondelete="CASCADE"), index=True)
    stored_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    statement: Mapped[dict] = mapped_column(JSON)
    actor_mbox: Mapped[str | None] = mapped_column(String(256), index=True)
    verb_id: Mapped[str | None] = mapped_column(String(512), index=True)
    object_id: Mapped[str | None] = mapped_column(String(512))
    lrs_forwarded: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    lrs_rejected: Mapped[bool] = mapped_column(Boolean, default=False)
    lrs_forwarded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    lrs_last_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    lrs_attempts: Mapped[int] = mapped_column(Integer, default=0)
    lrs_last_error: Mapped[str | None] = mapped_column(Text)


class ChatMessage(Base):
    __tablename__ = "chat_messages"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    session_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("sessions.id", ondelete="CASCADE"), index=True)
    sender_user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    sender_name: Mapped[str] = mapped_column(String(256))
    sender_role: Mapped[str] = mapped_column(String(16))
    message: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class SusResponse(Base):
    """System Usability Scale questionnaire (10 answers, 1-5)."""

    __tablename__ = "sus_responses"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), index=True)
    run_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("runs.id", ondelete="SET NULL"), index=True)
    is_synthetic: Mapped[bool] = mapped_column(Boolean, default=False)
    answers: Mapped[list] = mapped_column(JSON)
    score: Mapped[float] = mapped_column(Float)
    submitted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class KpiSetting(Base):
    """KPI definitions/targets copied from .env at start-up (read by SQL/Grafana)."""

    __tablename__ = "kpi_settings"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[float] = mapped_column(Float)
