"""Forwarding of stored xAPI statements to Learning Locker.

Every statement is stored in PostgreSQL first and keeps a stable statement id,
so a retry after a lost response can never create a duplicate in the LRS.
Answers that say the statement itself is invalid (400, 409, 413, 422) are
final: the statement is marked rejected and kept locally with the error.
Everything else (network errors, 5xx, 401/403 while the LRS client is being
set up, 408, 429) is retried with exponential backoff by run_retry_loop().
"""

import asyncio
import logging
import uuid
from datetime import datetime, timezone

import httpx
from sqlalchemy import select, update

from app.config import get_settings
from app.database import SessionLocal
from app.models.db import XAPIStatement
from app.services.metrics import XAPI_FORWARD

log = logging.getLogger(__name__)

_client: httpx.AsyncClient | None = None

# LRS answers meaning "this statement is invalid": retrying cannot help.
FINAL_STATUSES = {400, 409, 413, 422}


async def start_client() -> None:
    global _client
    settings = get_settings()
    _client = httpx.AsyncClient(
        timeout=settings.xapi_forward_timeout_seconds,
        auth=(settings.lrs_key, settings.lrs_secret),
        headers={"X-Experience-API-Version": "1.0.3"},
    )


async def stop_client() -> None:
    if _client is not None:
        await _client.aclose()


def _statements_url() -> str:
    return get_settings().lrs_endpoint.rstrip("/") + "/statements"


async def _send(statement: dict) -> tuple[str, str | None]:
    """Return ("forwarded" | "rejected" | "retry", error)."""
    try:
        response = await _client.post(_statements_url(), json=statement)
    except httpx.HTTPError as exc:
        return "retry", f"{type(exc).__name__}: {exc}"
    if response.status_code < 300:
        return "forwarded", None
    error = f"HTTP {response.status_code}: {response.text[:300]}"
    if response.status_code in FINAL_STATUSES:
        return "rejected", error
    return "retry", error


async def _attempt(record: XAPIStatement) -> None:
    result, error = await _send(record.statement)
    now = datetime.now(timezone.utc)
    record.lrs_attempts = (record.lrs_attempts or 0) + 1
    record.lrs_last_attempt_at = now
    if result == "forwarded":
        record.lrs_forwarded = True
        record.lrs_forwarded_at = now
        record.lrs_last_error = None
    elif result == "rejected":
        record.lrs_rejected = True
        record.lrs_last_error = error
        log.warning("Learning Locker rejected statement %s: %s", record.id, error)
    else:
        record.lrs_last_error = error
    XAPI_FORWARD.labels(result=result).inc()


async def forward_now(record_ids: list[uuid.UUID]) -> None:
    """Forward freshly stored statements (runs as a background task after the response)."""
    async with SessionLocal() as db:
        records = (
            await db.execute(select(XAPIStatement).where(XAPIStatement.id.in_(record_ids)))
        ).scalars().all()
        for record in records:
            if not record.lrs_forwarded and not record.lrs_rejected:
                await _attempt(record)
        await db.commit()


def _is_due(record: XAPIStatement, now: datetime) -> bool:
    settings = get_settings()
    reference = record.lrs_last_attempt_at or record.stored_at
    attempts = max(record.lrs_attempts or 0, 1)
    backoff = min(
        settings.xapi_retry_max_backoff_seconds,
        settings.xapi_retry_base_delay_seconds * (2 ** (attempts - 1)),
    )
    return (now - reference).total_seconds() >= backoff


async def retry_pending_once(include_rejected: bool = False) -> dict:
    settings = get_settings()
    now = datetime.now(timezone.utc)
    counters = {"retried": 0, "forwarded": 0, "rejected": 0, "failed": 0}
    async with SessionLocal() as db:
        if include_rejected:
            await db.execute(
                update(XAPIStatement)
                .where(XAPIStatement.lrs_forwarded.is_(False), XAPIStatement.lrs_rejected.is_(True))
                .values(lrs_rejected=False, lrs_last_attempt_at=None)
            )
        records = (
            await db.execute(
                select(XAPIStatement)
                .where(XAPIStatement.lrs_forwarded.is_(False), XAPIStatement.lrs_rejected.is_(False))
                .order_by(XAPIStatement.stored_at.asc())
                .limit(settings.xapi_retry_batch_size)
            )
        ).scalars().all()
        for record in records:
            if not _is_due(record, now):
                continue
            counters["retried"] += 1
            await _attempt(record)
            if record.lrs_forwarded:
                counters["forwarded"] += 1
            elif record.lrs_rejected:
                counters["rejected"] += 1
            else:
                counters["failed"] += 1
        await db.commit()
    if counters["retried"]:
        log.info("xAPI retry batch: %s", counters)
    return counters


async def run_retry_loop(stop: asyncio.Event) -> None:
    interval = get_settings().xapi_retry_interval_seconds
    while not stop.is_set():
        try:
            await retry_pending_once()
        except Exception:
            log.exception("xAPI retry batch failed")
        try:
            await asyncio.wait_for(stop.wait(), timeout=interval)
        except asyncio.TimeoutError:
            pass
