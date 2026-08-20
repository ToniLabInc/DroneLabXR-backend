"""xAPI statement storage endpoint.

Accepts xAPI statements from the Unity XR app (or any xAPI producer),
stores them locally in PostgreSQL, and optionally forwards them to
Learning Locker if configured.
"""

import logging
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.database import get_db
from app.models.db import XAPIStatement
from app.models.schemas import XAPIStatementIn, XAPIStatementOut
from app.services.metrics import XAPI_STATEMENTS
from app.services.xapi_forwarder import forward_statement

router = APIRouter(prefix="/xapi", tags=["xapi"])
log = logging.getLogger(__name__)


def _extract_fields(stmt: dict) -> dict:
    """Pull denormalised fields from an xAPI statement for fast querying."""
    actor_mbox = None
    verb_id = None
    object_id = None

    actor = stmt.get("actor", {})
    if "mbox" in actor:
        actor_mbox = actor["mbox"]
    elif "account" in actor:
        actor_mbox = actor["account"].get("name")

    verb = stmt.get("verb", {})
    verb_id = verb.get("id")

    obj = stmt.get("object", {})
    object_id = obj.get("id")

    return {"actor_mbox": actor_mbox, "verb_id": verb_id, "object_id": object_id}


@router.post("/statements", response_model=XAPIStatementOut, status_code=201)
async def store_statement(body: XAPIStatementIn, db: AsyncSession = Depends(get_db)):
    """Store an xAPI statement.

    The Unity app sends these when a learner completes an action
    (mission started, checkpoint reached, mission completed, etc.).
    """
    fields = _extract_fields(body.statement)

    record = XAPIStatement(
        session_id=body.session_id,
        statement=body.statement,
        **fields,
    )
    db.add(record)
    await db.commit()
    await db.refresh(record)

    XAPI_STATEMENTS.inc()
    log.info("xAPI statement stored: %s verb=%s", record.id, fields.get("verb_id"))

    # Forward to Learning Locker if configured
    settings = get_settings()
    if settings.lrs_endpoint:
        success, error = await forward_statement(body.statement, settings)
        record.lrs_attempts = (record.lrs_attempts or 0) + 1
        record.lrs_last_attempt_at = datetime.now(timezone.utc)
        if success:
            record.lrs_forwarded = True
            record.lrs_forwarded_at = datetime.now(timezone.utc)
            record.lrs_last_error = None
        else:
            record.lrs_forwarded = False
            record.lrs_last_error = error
        await db.commit()
        await db.refresh(record)

    return record


@router.get("/statements", response_model=list[XAPIStatementOut])
async def list_statements(
    actor: str | None = None,
    verb: str | None = None,
    limit: int = 50,
    db: AsyncSession = Depends(get_db),
):
    """Query stored xAPI statements."""
    stmt = select(XAPIStatement).order_by(XAPIStatement.stored_at.desc()).limit(min(limit, 200))
    if actor:
        stmt = stmt.where(XAPIStatement.actor_mbox == actor)
    if verb:
        stmt = stmt.where(XAPIStatement.verb_id == verb)
    result = await db.execute(stmt)
    return result.scalars().all()


@router.get("/failed", response_model=list[XAPIStatementOut])
async def list_failed_statements(
    limit: int = 100,
    db: AsyncSession = Depends(get_db),
):
    """List xAPI statements that are not yet forwarded to the configured LRS."""
    stmt = (
        select(XAPIStatement)
        .where(XAPIStatement.lrs_forwarded.is_(False))
        .order_by(XAPIStatement.stored_at.asc())
        .limit(min(limit, 500))
    )
    result = await db.execute(stmt)
    return result.scalars().all()


@router.post("/retry-failed")
async def retry_failed_statements(
    limit: int = 100,
    db: AsyncSession = Depends(get_db),
):
    """Retry forwarding failed xAPI statements to Learning Locker."""
    settings = get_settings()
    if not settings.lrs_endpoint:
        raise HTTPException(400, "LRS forwarding is not configured")

    stmt = (
        select(XAPIStatement)
        .where(XAPIStatement.lrs_forwarded.is_(False))
        .order_by(XAPIStatement.stored_at.asc())
        .limit(min(limit, 500))
    )
    result = await db.execute(stmt)
    records = result.scalars().all()

    retried = 0
    forwarded = 0
    failed = 0

    for record in records:
        retried += 1
        success, error = await forward_statement(record.statement, settings)
        record.lrs_attempts = (record.lrs_attempts or 0) + 1
        record.lrs_last_attempt_at = datetime.now(timezone.utc)

        if success:
            record.lrs_forwarded = True
            record.lrs_forwarded_at = datetime.now(timezone.utc)
            record.lrs_last_error = None
            forwarded += 1
        else:
            record.lrs_forwarded = False
            record.lrs_last_error = error
            failed += 1

    await db.commit()

    return {
        "status": "ok",
        "retried": retried,
        "forwarded": forwarded,
        "failed": failed,
    }
