"""Request/response schemas."""

import uuid
from datetime import datetime
from typing import Literal

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, computed_field, model_validator

Outcome = Literal["completed", "failed", "aborted"]


# --------------------------------------------------------------------------- #
#  Auth
# --------------------------------------------------------------------------- #
class LoginIn(BaseModel):
    """Moodle credentials: username or e-mail + password."""

    email: str | None = None
    username: str | None = None
    password: str = Field(min_length=1, max_length=512)

    @model_validator(mode="after")
    def _identity_present(self):
        if not (self.email or self.username):
            raise ValueError("username or email is required")
        return self


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    email: str
    display_name: str
    username: str | None = None
    role: str
    created_at: datetime


class AuthTokenOut(BaseModel):
    access_token: str
    token: str  # same value; kept for clients that read "token"
    token_type: str = "bearer"
    user: UserOut


class SsoExchangeIn(BaseModel):
    code: str = Field(min_length=10, max_length=200)


# --------------------------------------------------------------------------- #
#  Sessions
# --------------------------------------------------------------------------- #
class SessionCreate(BaseModel):
    mission_id: int = Field(ge=1, validation_alias=AliasChoices("mission_id", "missionId"))
    synthetic: bool = Field(default=False, description="true only for automated tests: excluded from KPIs")
    client_info: dict | None = Field(default=None, description="free-form: app version, device, ...")
    # Accepted for backward compatibility; identity always comes from the Bearer token.
    learner_id: str | None = None
    user_id: str | None = Field(default=None, validation_alias=AliasChoices("user_id", "userId"))


class SessionEnd(BaseModel):
    completed: bool
    score: float | None = Field(default=None, ge=0)
    outcome: Outcome | None = Field(
        default=None, description="completed | failed | aborted (default: from 'completed')"
    )


class LegacySessionEnd(BaseModel):
    """Body of PUT /api/sessions/{id}/end."""

    grade: float | None = Field(default=None, ge=0)
    completed: bool | None = None
    outcome: Outcome | None = None


class SessionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    learner_id: str
    mission_id: int
    user_id: uuid.UUID | None = None
    run_id: uuid.UUID | None = None
    is_synthetic: bool
    started_at: datetime
    last_activity_at: datetime | None = None
    ended_at: datetime | None = None
    end_reason: str | None = None
    completed: bool
    outcome: str | None = None
    score: float | None = None
    grade_status: str | None = None
    grade_detail: str | None = None

    @computed_field
    @property
    def active(self) -> bool:
        return self.ended_at is None

    @computed_field
    @property
    def session(self) -> dict:
        """Compatibility shape {"session": {"_id": ...}} for older game builds."""
        return {"_id": str(self.id), "id": str(self.id)}


class StreamTokenOut(BaseModel):
    token: str
    whep_url: str
    expires_in: int


# --------------------------------------------------------------------------- #
#  Telemetry
# --------------------------------------------------------------------------- #
class TelemetryPayload(BaseModel):
    """One telemetry frame from the headset (WebSocket or HTTP)."""

    session_id: uuid.UUID
    client_ts: datetime | None = None
    pos_x: float | None = None
    pos_y: float | None = None
    pos_z: float | None = None
    rot_x: float | None = None
    rot_y: float | None = None
    rot_z: float | None = None
    rot_w: float | None = None
    frame_rate: float | None = Field(default=None, ge=0, le=1000)
    battery_level: float | None = Field(default=None, ge=0, le=100)
    mtp_ms: float | None = Field(default=None, ge=0, le=10000)
    mtp_source: str | None = Field(default=None, max_length=64)
    client_rtt_ms: float | None = Field(default=None, ge=0, le=60000)
    client_jitter_ms: float | None = Field(default=None, ge=0, le=60000)
    client_net_source: str | None = Field(default=None, max_length=64)
    event_type: str | None = Field(default=None, max_length=128)
    event_data: dict | None = None

    @model_validator(mode="after")
    def _sources_required(self):
        if self.mtp_ms is not None and not self.mtp_source:
            raise ValueError("mtp_source is required when mtp_ms is sent")
        if (self.client_rtt_ms is not None or self.client_jitter_ms is not None) and not self.client_net_source:
            raise ValueError("client_net_source is required when client_rtt_ms/client_jitter_ms are sent")
        return self


class LegacyTelemetryIn(BaseModel):
    """Body of POST /api/telemetry (older game builds)."""

    session_id: uuid.UUID = Field(validation_alias=AliasChoices("sessionId", "session_id"))
    mission_id: int | None = Field(default=None, validation_alias=AliasChoices("missionId", "mission_id"))
    timestamp: datetime | None = None
    data: dict = Field(default_factory=dict)


# --------------------------------------------------------------------------- #
#  xAPI
# --------------------------------------------------------------------------- #
class XAPIStatementIn(BaseModel):
    session_id: uuid.UUID | None = None
    statement: dict = Field(..., description="Full xAPI statement JSON")


class XAPIStatementOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    session_id: uuid.UUID | None = None
    stored_at: datetime
    actor_mbox: str | None = None
    verb_id: str | None = None
    object_id: str | None = None
    lrs_forwarded: bool
    lrs_rejected: bool
    lrs_forwarded_at: datetime | None = None
    lrs_last_attempt_at: datetime | None = None
    lrs_attempts: int
    lrs_last_error: str | None = None


# --------------------------------------------------------------------------- #
#  Runs, chat, SUS
# --------------------------------------------------------------------------- #
class RunCreate(BaseModel):
    name: str = Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9._:-]+$")
    kind: Literal["pilot", "test"]
    network_profile: str = Field(min_length=1, max_length=128)
    notes: str | None = Field(default=None, max_length=4000)


class RunOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    kind: str
    network_profile: str
    notes: str | None = None
    started_at: datetime
    ended_at: datetime | None = None


class ChatMessageIn(BaseModel):
    message: str = Field(min_length=1, max_length=2000)


class ChatMessageOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    session_id: uuid.UUID
    sender_user_id: uuid.UUID | None = None
    sender_name: str
    sender_role: str
    message: str
    created_at: datetime


class SusIn(BaseModel):
    answers: list[int] = Field(min_length=10, max_length=10)
    synthetic: bool = False

    @model_validator(mode="after")
    def _range(self):
        if any(a < 1 or a > 5 for a in self.answers):
            raise ValueError("each SUS answer must be between 1 and 5")
        return self
