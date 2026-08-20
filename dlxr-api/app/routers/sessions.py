"""Session management — create, end, list, delete, and cleanup XR training sessions."""

import uuid
import logging
from datetime import datetime, timezone, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select, delete as sa_delete, update as sa_update
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models.db import Session, TelemetryEvent, XAPIStatement
from app.models.schemas import SessionCreate, SessionOut, SessionEnd
from app.routers.lti import lti_push_grade
from app.services.metrics import ACTIVE_SESSIONS, TOTAL_SESSIONS, COMPLETED_SESSIONS, TIME_TO_COMPETENCE

router = APIRouter(prefix="/api/sessions", tags=["sessions"])
log = logging.getLogger(__name__)


@router.post("", response_model=SessionOut, status_code=201)
async def create_session(body: SessionCreate, db: AsyncSession = Depends(get_db)):
    """Start a new training session (called by Unity at mission start).

    If an existing LTI-launched session exists for the same learner,
    the LTI context (lineitem URL, launch ID, user sub) is copied so that
    automatic grade passback works for Unity-created sessions too.
    """
    session = Session(
        learner_id=body.learner_id,
        mission_id=body.mission_id,
        user_id=body.user_id,
    )

    # Copy LTI context from the most recent LTI-linked session for this learner.
    # This enables automatic grade passback for sessions created by Unity,
    # as long as the professor has launched from Moodle at least once.
    lti_donor_stmt = (
        select(Session)
        .where(
            Session.learner_id == body.learner_id,
            Session.lti_launch_id.isnot(None),
        )
        .order_by(Session.started_at.desc())
        .limit(1)
    )
    result = await db.execute(lti_donor_stmt)
    donor = result.scalar_one_or_none()
    if donor:
        session.lti_lineitem_url = donor.lti_lineitem_url
        session.lti_launch_id = donor.lti_launch_id
        session.lti_user_sub = donor.lti_user_sub
        log.info(
            "Copied LTI context to new session from donor %s for learner %s",
            donor.id, body.learner_id,
        )

    db.add(session)
    await db.commit()
    await db.refresh(session)

    ACTIVE_SESSIONS.inc()
    TOTAL_SESSIONS.labels(mission_id=str(body.mission_id)).inc()
    log.info("Session started: %s learner=%s mission=%d", session.id, body.learner_id, body.mission_id)
    return session


@router.patch("/{session_id}", response_model=SessionOut)
async def end_session(
    session_id: uuid.UUID,
    body: SessionEnd,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """End a training session (called by Unity at mission end)."""
    session = await db.get(Session, session_id)
    if not session:
        raise HTTPException(404, "Session not found")

    session.ended_at = datetime.now(timezone.utc)
    session.completed = body.completed
    session.score = body.score
    await db.commit()
    await db.refresh(session)

    ACTIVE_SESSIONS.dec()
    if body.completed:
        COMPLETED_SESSIONS.labels(mission_id=str(session.mission_id)).inc()
        if session.mission_id == 1 and session.started_at:
            duration_seconds = (session.ended_at - session.started_at).total_seconds()
            TIME_TO_COMPETENCE.observe(duration_seconds)

    # If this session originated from a Moodle LTI launch, attempt automatic
    # grade pushback so Unity only needs to submit completion+score once.
    if body.completed and body.score is not None and session.lti_lineitem_url and session.lti_launch_id:
        try:
            await lti_push_grade(session_id, request, db)
            log.info("Auto grade passback succeeded for session %s", session_id)
        except Exception:
            log.exception("Auto grade passback failed for session %s", session_id)

    log.info("Session ended: %s completed=%s score=%s", session_id, body.completed, body.score)
    return session


@router.get("", response_model=list[SessionOut])
async def list_sessions(
    learner_id: str | None = None,
    mission_id: int | None = None,
    limit: int = 50,
    db: AsyncSession = Depends(get_db),
):
    """List sessions, optionally filtered by learner or mission."""
    stmt = select(Session).order_by(Session.started_at.desc()).limit(min(limit, 200))
    if learner_id:
        stmt = stmt.where(Session.learner_id == learner_id)
    if mission_id is not None:
        stmt = stmt.where(Session.mission_id == mission_id)
    result = await db.execute(stmt)
    return result.scalars().all()


@router.get("/{session_id}", response_model=SessionOut)
async def get_session(session_id: uuid.UUID, db: AsyncSession = Depends(get_db)):
    session = await db.get(Session, session_id)
    if not session:
        raise HTTPException(404, "Session not found")
    return session


@router.delete("/{session_id}", status_code=200)
async def delete_session(session_id: uuid.UUID, db: AsyncSession = Depends(get_db)):
    """Delete a single session and its linked telemetry/xAPI data locally (retaining LRS copy)."""
    session = await db.get(Session, session_id)
    if not session:
        raise HTTPException(404, "Session not found")

    await db.execute(sa_delete(TelemetryEvent).where(TelemetryEvent.session_id == session_id))
    await db.execute(sa_delete(XAPIStatement).where(XAPIStatement.session_id == session_id))

    await db.delete(session)
    await db.commit()
    log.info("Session deleted locally: %s", session_id)
    return {"status": "deleted", "session_id": str(session_id)}
