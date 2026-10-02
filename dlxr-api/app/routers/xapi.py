"""xAPI statements.

Two ways in, same storage:
  POST /xapi/statements          {"session_id": ..., "statement": {...}}      (Bearer access token)
  POST /data/xAPI/statements     plain xAPI (one statement or a list)         (Basic LRS_KEY:LRS_SECRET or Bearer)
Every statement is stored in PostgreSQL first, gets a stable id (and
context.registration = session id when known), and is forwarded to Learning
Locker in the background; failures are retried.
"""

import base64
import hmac
import logging
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import Staff, bearer_token, current_user, require_staff, user_from_access_token
from app.config import get_settings
from app.database import get_db
from app.models.db import ROLE_INSTRUCTOR, Session, User, XAPIStatement
from app.models.schemas import XAPIStatementIn, XAPIStatementOut
from app.services.metrics import XAPI_RECEIVED
from app.services.sessions import touch_sessions
from app.services.xapi_forwarder import forward_now, retry_pending_once

router = APIRouter(tags=["xapi"])
log = logging.getLogger(__name__)

XAPI_VERSION_HEADER = {"X-Experience-API-Version": "1.0.3"}


def _actor_key(actor: dict) -> str | None:
    if "mbox" in actor:
        return actor["mbox"]
    account = actor.get("account") or {}
    return account.get("name")


async def _prepare(db: AsyncSession, statement: dict, session: Session | None) -> XAPIStatement:
    if not isinstance(statement, dict) or not all(k in statement for k in ("actor", "verb", "object")):
        raise HTTPException(400, "An xAPI statement needs actor, verb and object")
    statement = dict(statement)
    try:
        statement_id = uuid.UUID(str(statement["id"])) if statement.get("id") else uuid.uuid4()
    except ValueError:
        raise HTTPException(400, "statement id must be a UUID")
    if await db.get(XAPIStatement, statement_id) is not None:
        raise HTTPException(409, f"Statement {statement_id} was already received")
    statement["id"] = str(statement_id)
    statement.setdefault("timestamp", datetime.now(timezone.utc).isoformat())
    if session is not None:
        context = dict(statement.get("context") or {})
        context.setdefault("registration", str(session.id))
        statement["context"] = context
    actor, verb, obj = statement.get("actor") or {}, statement.get("verb") or {}, statement.get("object") or {}
    XAPI_RECEIVED.inc()
    return XAPIStatement(
        id=statement_id,
        session_id=session.id if session else None,
        statement=statement,
        actor_mbox=_actor_key(actor) if isinstance(actor, dict) else None,
        verb_id=verb.get("id") if isinstance(verb, dict) else None,
        object_id=obj.get("id") if isinstance(obj, dict) else None,
    )


@router.post("/xapi/statements", response_model=XAPIStatementOut, status_code=201)
async def store_statement(
    body: XAPIStatementIn,
    background: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(current_user),
):
    session = None
    if body.session_id is not None:
        session = await db.get(Session, body.session_id)
        if session is None:
            raise HTTPException(404, "Session not found")
        if session.user_id != user.id and user.role != ROLE_INSTRUCTOR:
            raise HTTPException(403, "This session belongs to another user")
    record = await _prepare(db, body.statement, session)
    db.add(record)
    if session is not None:
        await touch_sessions(db, {session.id})
    await db.commit()
    await db.refresh(record)
    background.add_task(forward_now, [record.id])
    return record


def _basic_lrs_credentials_ok(request: Request) -> bool:
    header = request.headers.get("authorization", "")
    if not header.lower().startswith("basic "):
        return False
    try:
        key, _, secret = base64.b64decode(header.split(" ", 1)[1]).decode().partition(":")
    except ValueError:
        return False
    settings = get_settings()
    return hmac.compare_digest(key, settings.lrs_key) and hmac.compare_digest(secret, settings.lrs_secret)


@router.post("/data/xAPI/statements", tags=["xapi"])
async def lrs_compatible_statements(
    request: Request, background: BackgroundTasks, db: AsyncSession = Depends(get_db)
):
    """xAPI-compatible endpoint: store (and forward) one statement or a list of statements.

    The session is taken from context.registration when it is a known session id.
    """
    user = await user_from_access_token(bearer_token(request.headers), db)
    if user is None and not _basic_lrs_credentials_ok(request):
        return JSONResponse({"error": "Basic LRS credentials or Bearer access token required"},
                            status_code=401, headers={"WWW-Authenticate": 'Basic realm="DLXR xAPI"'})
    try:
        body = await request.json()
    except ValueError:
        raise HTTPException(400, "Body must be JSON")
    statements = body if isinstance(body, list) else [body]
    records = []
    seen_ids = set()
    for statement in statements:
        session = None
        registration = ((statement or {}).get("context") or {}).get("registration")
        if registration:
            try:
                session = await db.get(Session, uuid.UUID(str(registration)))
            except ValueError:
                session = None
            if session is not None and user is not None and session.user_id != user.id and user.role != ROLE_INSTRUCTOR:
                raise HTTPException(403, "context.registration is a session of another user")
        record = await _prepare(db, statement, session)
        if record.id in seen_ids:
            raise HTTPException(400, f"Statement id {record.id} appears twice in the request")
        seen_ids.add(record.id)
        records.append(record)
    db.add_all(records)
    await touch_sessions(db, {r.session_id for r in records if r.session_id})
    await db.commit()
    background.add_task(forward_now, [r.id for r in records])
    return JSONResponse([str(r.id) for r in records], headers=XAPI_VERSION_HEADER)


@router.get("/data/xAPI/about", tags=["xapi"])
async def lrs_about():
    return JSONResponse({"version": ["1.0.3"]}, headers=XAPI_VERSION_HEADER)


@router.get("/xapi/statements", response_model=list[XAPIStatementOut])
async def list_statements(
    actor: str | None = None,
    verb: str | None = None,
    session_id: uuid.UUID | None = None,
    limit: int = 50,
    db: AsyncSession = Depends(get_db),
    staff: Staff = Depends(require_staff),
):
    stmt = select(XAPIStatement).order_by(XAPIStatement.stored_at.desc()).limit(max(1, min(limit, 500)))
    if actor:
        stmt = stmt.where(XAPIStatement.actor_mbox == actor)
    if verb:
        stmt = stmt.where(XAPIStatement.verb_id == verb)
    if session_id:
        stmt = stmt.where(XAPIStatement.session_id == session_id)
    return (await db.execute(stmt)).scalars().all()


@router.get("/xapi/failed", response_model=list[XAPIStatementOut])
async def list_unforwarded(limit: int = 100, db: AsyncSession = Depends(get_db), staff: Staff = Depends(require_staff)):
    """Statements not (yet) accepted by Learning Locker, including rejected ones."""
    stmt = (
        select(XAPIStatement)
        .where(XAPIStatement.lrs_forwarded.is_(False))
        .order_by(XAPIStatement.stored_at.asc())
        .limit(max(1, min(limit, 500)))
    )
    return (await db.execute(stmt)).scalars().all()


@router.post("/xapi/retry-failed")
async def retry_now(include_rejected: bool = False, staff: Staff = Depends(require_staff)):
    """Run one retry batch now (normally automatic every XAPI_RETRY_INTERVAL_SECONDS).

    include_rejected=true also re-sends statements the LRS rejected before.
    """
    return await retry_pending_once(include_rejected=include_rejected)
