"""Gameplay sessions: create/end (game), list/inspect/delete (dashboard), chat history."""

import logging
import uuid

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import TOKEN_STREAM, Staff, create_token, current_user, require_staff, user_from_access_token, bearer_token
from app.config import get_settings
from app.database import get_db
from app.lti.grades import push_session_grade
from app.models.db import (
    ROLE_INSTRUCTOR,
    ChatMessage,
    NetworkProbe,
    Run,
    Session,
    TelemetryEvent,
    User,
    VideoSample,
    XAPIStatement,
)
from app.models.schemas import (
    ChatMessageIn,
    ChatMessageOut,
    LegacySessionEnd,
    SessionCreate,
    SessionEnd,
    SessionOut,
    StreamTokenOut,
)
from app.services.sessions import active_run, end_session, session_for_user

router = APIRouter(tags=["sessions"])
log = logging.getLogger(__name__)

STREAM_TOKEN_MINUTES = 2


@router.post("/api/sessions", response_model=SessionOut, status_code=201)
async def create_session(body: SessionCreate, db: AsyncSession = Depends(get_db), user: User = Depends(current_user)):
    """Start a gameplay session for the logged-in learner (call it at mission start)."""
    run = await active_run(db)
    session = Session(
        learner_id=user.email,
        mission_id=body.mission_id,
        user_id=user.id,
        run_id=run.id if run else None,
        is_synthetic=body.synthetic,
        client_info=body.client_info,
    )
    db.add(session)
    await db.commit()
    await db.refresh(session)
    log.info("Session %s started: learner=%s mission=%s run=%s synthetic=%s",
             session.id, user.email, body.mission_id, run.name if run else None, body.synthetic)
    return session


async def _finish(session: Session, outcome: str, score: float | None, db: AsyncSession, background: BackgroundTasks):
    end_session(session, outcome=outcome, score=score, reason="client")
    await db.commit()
    await db.refresh(session)
    if score is not None:
        background.add_task(push_session_grade, session.id)
    log.info("Session %s ended: outcome=%s score=%s", session.id, outcome, score)
    return session


@router.patch("/api/sessions/{session_id}", response_model=SessionOut)
async def finish_session(
    session_id: uuid.UUID,
    body: SessionEnd,
    background: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(current_user),
):
    """End the session (mission end). The score is sent to Moodle in the background."""
    session = await session_for_user(db, session_id, user, staff_allowed=False)
    outcome = body.outcome or ("completed" if body.completed else "failed")
    if (outcome == "completed") != body.completed:
        raise HTTPException(422, "outcome and completed contradict each other")
    return await _finish(session, outcome, body.score, db, background)


@router.put("/api/sessions/{session_id}/end", response_model=SessionOut, include_in_schema=False)
async def finish_session_legacy(
    session_id: uuid.UUID,
    body: LegacySessionEnd,
    background: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(current_user),
):
    """Older game builds: {"grade": x}. Without completed/outcome the outcome is stored as unknown."""
    session = await session_for_user(db, session_id, user, staff_allowed=False)
    if body.outcome:
        outcome = body.outcome
    elif body.completed is not None:
        outcome = "completed" if body.completed else "failed"
    else:
        outcome = "unknown"
    return await _finish(session, outcome, body.grade, db, background)


@router.get("/api/sessions", response_model=list[SessionOut])
async def list_sessions(
    learner_id: str | None = None,
    mission_id: int | None = None,
    run: str | None = None,
    include_synthetic: bool = False,
    limit: int = 100,
    db: AsyncSession = Depends(get_db),
    staff: Staff = Depends(require_staff),
):
    stmt = select(Session).order_by(Session.started_at.desc()).limit(max(1, min(limit, 500)))
    if learner_id:
        stmt = stmt.where(Session.learner_id == learner_id.strip().lower())
    if mission_id is not None:
        stmt = stmt.where(Session.mission_id == mission_id)
    if run:
        stmt = stmt.join(Run, Run.id == Session.run_id).where(Run.name == run)
    if not include_synthetic:
        stmt = stmt.where(Session.is_synthetic.is_(False))
    return (await db.execute(stmt)).scalars().all()


@router.get("/api/sessions/{session_id}", response_model=SessionOut)
async def get_session(session_id: uuid.UUID, db: AsyncSession = Depends(get_db), user: User = Depends(current_user)):
    return await session_for_user(db, session_id, user, staff_allowed=True)


@router.delete("/api/sessions/{session_id}")
async def delete_session(session_id: uuid.UUID, db: AsyncSession = Depends(get_db), staff: Staff = Depends(require_staff)):
    """Delete a session and its local data (telemetry, probes, video samples, chat, xAPI copies).

    Statements already forwarded to Learning Locker stay in the LRS.
    """
    session = await db.get(Session, session_id)
    if session is None:
        raise HTTPException(404, "Session not found")
    await db.delete(session)
    await db.commit()
    log.info("Session %s deleted by %s", session_id, staff.user.email if staff.user else "admin token")
    return {"status": "deleted", "session_id": str(session_id)}


@router.post("/api/sessions/{session_id}/stream-token", response_model=StreamTokenOut)
async def stream_token(session_id: uuid.UUID, db: AsyncSession = Depends(get_db), staff: Staff = Depends(require_staff)):
    """Short-lived token that lets the dashboard read this session's video (WHEP)."""
    if await db.get(Session, session_id) is None:
        raise HTTPException(404, "Session not found")
    viewer = staff.user.id if staff.user else "admin"
    settings = get_settings()
    return StreamTokenOut(
        token=create_token(viewer, TOKEN_STREAM, STREAM_TOKEN_MINUTES, sid=str(session_id)),
        whep_url=f"{settings.mediamtx_public_webrtc_url.rstrip('/')}/session_{session_id}/whep",
        expires_in=STREAM_TOKEN_MINUTES * 60,
    )


@router.get("/api/sessions/{session_id}/summary")
async def session_summary(session_id: uuid.UUID, db: AsyncSession = Depends(get_db), staff: Staff = Depends(require_staff)):
    """Raw-data summary of one session (what was actually measured)."""
    session = await db.get(Session, session_id)
    if session is None:
        raise HTTPException(404, "Session not found")

    def pct(column, q):
        return func.percentile_cont(q).within_group(column.asc())

    probes = (await db.execute(
        select(func.count(NetworkProbe.rtt_ms), func.count().filter(NetworkProbe.lost),
               pct(NetworkProbe.rtt_ms, 0.5), pct(NetworkProbe.rtt_ms, 0.95))
        .where(NetworkProbe.session_id == session_id)
    )).one()
    video = (await db.execute(
        select(func.count(), pct(VideoSample.jitter_ms, 0.5), pct(VideoSample.bitrate_kbps, 0.5),
               func.max(VideoSample.rtp_packets_lost))
        .where(VideoSample.session_id == session_id)
    )).one()
    telemetry = (await db.execute(
        select(func.count(), func.count(TelemetryEvent.mtp_ms), pct(TelemetryEvent.mtp_ms, 0.5),
               pct(TelemetryEvent.frame_rate, 0.5))
        .where(TelemetryEvent.session_id == session_id)
    )).one()
    xapi = await db.scalar(select(func.count()).select_from(XAPIStatement).where(XAPIStatement.session_id == session_id))
    chat = (await db.execute(
        select(ChatMessage.sender_role, func.count()).where(ChatMessage.session_id == session_id)
        .group_by(ChatMessage.sender_role)
    )).all()
    return {
        "session": SessionOut.model_validate(session).model_dump(mode="json"),
        "rtt_ms": {"samples": probes[0], "lost": probes[1], "median": probes[2], "p95": probes[3]},
        "video": {"samples": video[0], "jitter_ms_median": video[1], "bitrate_kbps_median": video[2],
                  "rtp_packets_lost_total": video[3]},
        "telemetry": {"frames": telemetry[0], "mtp_samples": telemetry[1], "mtp_ms_median": telemetry[2],
                      "frame_rate_median": telemetry[3]},
        "xapi_statements": xapi,
        "chat_messages_by_role": {role: count for role, count in chat},
    }


# --------------------------------------------------------------------------- #
#  Chat history (messages are relayed live by the dashboard's Socket.IO server)
# --------------------------------------------------------------------------- #
async def _chat_user(request: Request, db: AsyncSession) -> User:
    user = await user_from_access_token(bearer_token(request.headers), db)
    if user is None:
        raise HTTPException(401, "Valid Bearer access token required")
    return user


@router.get("/api/sessions/{session_id}/chat", response_model=list[ChatMessageOut])
@router.get("/api/chat/{session_id}", response_model=list[ChatMessageOut], include_in_schema=False)
async def chat_history(session_id: uuid.UUID, request: Request, db: AsyncSession = Depends(get_db)):
    user = await _chat_user(request, db)
    await session_for_user(db, session_id, user, staff_allowed=True)
    rows = await db.execute(
        select(ChatMessage).where(ChatMessage.session_id == session_id).order_by(ChatMessage.created_at.asc()).limit(1000)
    )
    return rows.scalars().all()


@router.post("/api/sessions/{session_id}/chat", response_model=ChatMessageOut, status_code=201)
async def chat_store(session_id: uuid.UUID, body: ChatMessageIn, request: Request, db: AsyncSession = Depends(get_db)):
    """Store one chat message sent by the session's learner or an instructor."""
    user = await _chat_user(request, db)
    await session_for_user(db, session_id, user, staff_allowed=True)
    message = ChatMessage(
        session_id=session_id,
        sender_user_id=user.id,
        sender_name=user.display_name,
        sender_role=ROLE_INSTRUCTOR if user.role == ROLE_INSTRUCTOR else "learner",
        message=body.message,
    )
    db.add(message)
    await db.commit()
    await db.refresh(message)
    return message
