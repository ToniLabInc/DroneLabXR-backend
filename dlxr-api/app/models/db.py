import uuid
from datetime import datetime

from sqlalchemy import String, Float, Integer, DateTime, Text, JSON, ForeignKey, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


# --------------------------------------------------------------------------- #
#  Users — shared identity across chat/game/LMS entry points
# --------------------------------------------------------------------------- #
class User(Base):
    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    email: Mapped[str] = mapped_column(String(320), unique=True, index=True)
    display_name: Mapped[str] = mapped_column(String(128))
    password_hash: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    sessions: Mapped[list["Session"]] = relationship(back_populates="user")


# --------------------------------------------------------------------------- #
#  Sessions — one per learner per mission launch
# --------------------------------------------------------------------------- #
class Session(Base):
    __tablename__ = "sessions"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    learner_id: Mapped[str] = mapped_column(String(256), index=True)
    mission_id: Mapped[int] = mapped_column(Integer, index=True)
    user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True, index=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed: Mapped[bool] = mapped_column(default=False)
    score: Mapped[float | None] = mapped_column(Float, nullable=True)

    # LTI context (populated when session is launched via Moodle)
    lti_lineitem_url: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    lti_access_token: Mapped[str | None] = mapped_column(Text, nullable=True)
    lti_launch_id: Mapped[str | None] = mapped_column(String(256), nullable=True, index=True)
    lti_user_sub: Mapped[str | None] = mapped_column(String(256), nullable=True)

    telemetry: Mapped[list["TelemetryEvent"]] = relationship(back_populates="session")
    xapi_statements: Mapped[list["XAPIStatement"]] = relationship(back_populates="session")
    user: Mapped["User | None"] = relationship(back_populates="sessions")


# --------------------------------------------------------------------------- #
#  Telemetry — real-time data points from the XR headset
# --------------------------------------------------------------------------- #
class TelemetryEvent(Base):
    __tablename__ = "telemetry"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    session_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("sessions.id"), index=True)
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    # Headset data
    pos_x: Mapped[float | None] = mapped_column(Float, nullable=True)
    pos_y: Mapped[float | None] = mapped_column(Float, nullable=True)
    pos_z: Mapped[float | None] = mapped_column(Float, nullable=True)
    rot_x: Mapped[float | None] = mapped_column(Float, nullable=True)
    rot_y: Mapped[float | None] = mapped_column(Float, nullable=True)
    rot_z: Mapped[float | None] = mapped_column(Float, nullable=True)
    rot_w: Mapped[float | None] = mapped_column(Float, nullable=True)

    frame_rate: Mapped[float | None] = mapped_column(Float, nullable=True)
    battery_level: Mapped[float | None] = mapped_column(Float, nullable=True)

    # Custom event data (mission checkpoints, collisions, etc.)
    event_type: Mapped[str | None] = mapped_column(String(128), nullable=True)
    event_data: Mapped[dict | None] = mapped_column(JSON, nullable=True)

    session: Mapped["Session"] = relationship(back_populates="telemetry")


# --------------------------------------------------------------------------- #
#  xAPI Statements — learning events in xAPI (Experience API) format
# --------------------------------------------------------------------------- #
class XAPIStatement(Base):
    __tablename__ = "xapi_statements"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    session_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("sessions.id"), nullable=True, index=True)
    stored_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    statement: Mapped[dict] = mapped_column(JSON, nullable=False)

    # Denormalised fields for fast querying in Grafana
    actor_mbox: Mapped[str | None] = mapped_column(String(256), nullable=True, index=True)
    verb_id: Mapped[str | None] = mapped_column(String(512), nullable=True, index=True)
    object_id: Mapped[str | None] = mapped_column(String(512), nullable=True)

    # LRS forwarding state for reliability and retries
    lrs_forwarded: Mapped[bool] = mapped_column(default=False, index=True)
    lrs_forwarded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    lrs_last_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    lrs_attempts: Mapped[int] = mapped_column(Integer, default=0)
    lrs_last_error: Mapped[str | None] = mapped_column(Text, nullable=True)

    session: Mapped["Session | None"] = relationship(back_populates="xapi_statements")


# --------------------------------------------------------------------------- #
#  LTI Platforms — registered Moodle (or other LMS) instances
# --------------------------------------------------------------------------- #
class LTIPlatform(Base):
    __tablename__ = "lti_platforms"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    issuer: Mapped[str] = mapped_column(String(512), unique=True)
    client_id: Mapped[str] = mapped_column(String(256))
    deployment_id: Mapped[str] = mapped_column(String(256), default="1")
    auth_login_url: Mapped[str] = mapped_column(String(1024))
    auth_token_url: Mapped[str] = mapped_column(String(1024))
    keyset_url: Mapped[str] = mapped_column(String(1024))
