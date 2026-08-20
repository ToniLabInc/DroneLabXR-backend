"""Background retry worker for failed xAPI forwarding with exponential backoff."""

import asyncio
import logging
from datetime import datetime, timezone

from sqlalchemy import select

from app.config import get_settings
from app.database import async_session
from app.models.db import XAPIStatement
from app.services.xapi_forwarder import forward_statement

log = logging.getLogger(__name__)


def _is_due(record: XAPIStatement, now: datetime, base_delay: int, max_backoff: int) -> bool:
    """Return True if statement is ready for another retry attempt."""
    if record.lrs_forwarded:
        return False

    if record.lrs_last_attempt_at is None:
        return True

    attempts = max(record.lrs_attempts or 0, 1)
    backoff = min(max_backoff, base_delay * (2 ** (attempts - 1)))
    elapsed = (now - record.lrs_last_attempt_at).total_seconds()
    return elapsed >= backoff


async def retry_failed_once() -> dict:
    """Retry one batch of failed statements and return counters."""
    settings = get_settings()
    if not settings.lrs_endpoint:
        return {"retried": 0, "forwarded": 0, "failed": 0, "skipped": 0}

    now = datetime.now(timezone.utc)

    async with async_session() as db:
        stmt = (
            select(XAPIStatement)
            .where(XAPIStatement.lrs_forwarded.is_(False))
            .order_by(XAPIStatement.stored_at.asc())
            .limit(max(1, settings.xapi_retry_batch_size))
        )
        result = await db.execute(stmt)
        records = result.scalars().all()

        retried = 0
        forwarded = 0
        failed = 0
        skipped = 0

        for record in records:
            if not _is_due(
                record,
                now,
                settings.xapi_retry_base_delay_seconds,
                settings.xapi_retry_max_backoff_seconds,
            ):
                skipped += 1
                continue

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

    if retried > 0:
        log.info(
            "xAPI retry batch completed: retried=%d forwarded=%d failed=%d skipped=%d",
            retried,
            forwarded,
            failed,
            skipped,
        )

    return {"retried": retried, "forwarded": forwarded, "failed": failed, "skipped": skipped}


async def run_retry_loop(stop_event: asyncio.Event) -> None:
    """Run retry loop until stop_event is set."""
    settings = get_settings()

    if not settings.xapi_retry_enabled:
        log.info("xAPI retry worker disabled by configuration")
        return

    log.info("xAPI retry worker started")
    try:
        while not stop_event.is_set():
            try:
                await retry_failed_once()
            except Exception:
                log.exception("xAPI retry worker batch failed")

            try:
                await asyncio.wait_for(stop_event.wait(), timeout=max(1, settings.xapi_retry_interval_seconds))
            except asyncio.TimeoutError:
                continue
    finally:
        log.info("xAPI retry worker stopped")
