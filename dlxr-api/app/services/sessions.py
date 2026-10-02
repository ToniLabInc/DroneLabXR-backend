"""Session helpers shared by the REST, WebSocket, chat and MediaMTX hook routes."""

import uuid
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException
from sqlalchemy import or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.models.db import ROLE_INSTRUCTOR, Run, Session, User

# Do not write last_activity_at more often than this per session.
ACTIVITY_WRITE_INTERVAL = timedelta(seconds=10)


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


async def active_run(db: AsyncSession) -> Run | None:
    return (await db.execute(select(Run).where(Run.ended_at.is_(None)))).scalar_one_or_none()


async def session_for_user(db: AsyncSession, session_id: uuid.UUID, user: User, *, staff_allowed: bool) -> Session:
    """Return the session if `user` owns it (or is an instructor and staff_allowed)."""
    session = await db.get(Session, session_id)
    if session is None:
        raise HTTPException(404, "Session not found")
    if session.user_id == user.id or (staff_allowed and user.role == ROLE_INSTRUCTOR):
        return session
    raise HTTPException(403, "This session belongs to another user")


async def touch_sessions(db: AsyncSession, session_ids: set[uuid.UUID]) -> None:
    """Record activity (telemetry, xAPI, video) on open sessions, at most every few seconds."""
    if not session_ids:
        return
    now = now_utc()
    await db.execute(
        update(Session)
        .where(
            Session.id.in_(session_ids),
            Session.ended_at.is_(None),
            or_(Session.last_activity_at.is_(None), Session.last_activity_at < now - ACTIVITY_WRITE_INTERVAL),
        )
        .values(last_activity_at=now)
    )


def end_session(session: Session, *, outcome: str, score: float | None, reason: str) -> None:
    settings = get_settings()
    if session.ended_at is not None:
        raise HTTPException(409, f"Session already ended at {session.ended_at.isoformat()}")
    if score is not None and score > settings.lti_grade_score_maximum:
        raise HTTPException(422, f"score must be between 0 and {settings.lti_grade_score_maximum:g}")
    session.ended_at = now_utc()
    session.end_reason = reason
    session.outcome = outcome
    session.completed = outcome == "completed"
    session.score = score


async def close_stale_sessions(db: AsyncSession) -> int:
    """Close sessions without activity (idle) or running too long; outcome "timeout".

    ended_at is set to the last activity, so durations do not include the idle time.
    """
    settings = get_settings()
    now = now_utc()
    idle_cutoff = now - timedelta(minutes=settings.session_idle_timeout_minutes)
    max_cutoff = now - timedelta(hours=settings.session_max_duration_hours)
    last_seen = Session.last_activity_at
    closed = 0
    for reason, condition in (
        ("max_duration", Session.started_at < max_cutoff),
        ("idle_timeout", or_(last_seen < idle_cutoff, last_seen.is_(None) & (Session.started_at < idle_cutoff))),
    ):
        stale = (
            await db.execute(select(Session).where(Session.ended_at.is_(None), condition))
        ).scalars().all()
        for session in stale:
            session.ended_at = min(session.last_activity_at or session.started_at, now)
            session.end_reason = reason
            session.outcome = "timeout"
            session.completed = False
            closed += 1
    await db.commit()
    return closed
