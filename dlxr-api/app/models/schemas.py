"""Pydantic schemas for request/response validation."""

import uuid
from datetime import datetime
from pydantic import BaseModel, Field, EmailStr, ConfigDict, model_validator


# --------------------------------------------------------------------------- #
#  Telemetry
# --------------------------------------------------------------------------- #
class TelemetryPayload(BaseModel):
    """Single telemetry frame sent by the Unity XR headset over WebSocket."""
    session_id: uuid.UUID
    pos_x: float | None = None
    pos_y: float | None = None
    pos_z: float | None = None
    rot_x: float | None = None
    rot_y: float | None = None
    rot_z: float | None = None
    rot_w: float | None = None
    frame_rate: float | None = None
    battery_level: float | None = None
    event_type: str | None = None
    event_data: dict | None = None


# --------------------------------------------------------------------------- #
#  Sessions
# --------------------------------------------------------------------------- #
class SessionCreate(BaseModel):
    learner_id: str
    mission_id: int
    user_id: uuid.UUID | None = None


class SessionOut(BaseModel):
    id: uuid.UUID
    learner_id: str
    mission_id: int
    user_id: uuid.UUID | None = None
    started_at: datetime
    ended_at: datetime | None = None
    completed: bool
    score: float | None = None

    model_config = ConfigDict(from_attributes=True)


class SessionEnd(BaseModel):
    completed: bool = False
    score: float | None = None


class SessionCleanup(BaseModel):
    """Parameters for the session cleanup endpoint."""
    max_age_hours: float = Field(default=2.0, ge=0.1, le=8760, description="Close/delete sessions older than this many hours")
    hard_delete: bool = Field(default=False, description="If true, permanently delete sessions. If false, just set ended_at.")


# --------------------------------------------------------------------------- #
#  xAPI
# --------------------------------------------------------------------------- #
class XAPIStatementIn(BaseModel):
    """Minimal wrapper — the actual xAPI JSON goes in `statement`."""
    session_id: uuid.UUID | None = None
    statement: dict = Field(..., description="Full xAPI statement JSON")


class XAPIStatementOut(BaseModel):
    id: uuid.UUID
    stored_at: datetime
    actor_mbox: str | None = None
    verb_id: str | None = None
    object_id: str | None = None
    lrs_forwarded: bool = False
    lrs_forwarded_at: datetime | None = None
    lrs_last_attempt_at: datetime | None = None
    lrs_attempts: int = 0
    lrs_last_error: str | None = None

    model_config = ConfigDict(from_attributes=True)


# --------------------------------------------------------------------------- #
#  Auth / Users
# --------------------------------------------------------------------------- #
class UserRegisterIn(BaseModel):
    email: str
    display_name: str = Field(min_length=2, max_length=128)
    password: str = Field(min_length=8, max_length=256)


class UserLoginIn(BaseModel):
    email: str | None = None
    username: str | None = None
    password: str = Field(min_length=1, max_length=256)

    @model_validator(mode="after")
    def validate_identity_field(self):
        if not (self.email or self.username):
            raise ValueError("Either email or username is required")
        return self


class UserOut(BaseModel):
    id: uuid.UUID
    email: str
    display_name: str
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class AuthTokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserOut
