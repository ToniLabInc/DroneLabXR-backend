"""DroneLabXR Telemetry API — main entry point.

Single FastAPI service that handles:
  - /ws/telemetry          WebSocket telemetry from XR headsets
  - /api/sessions          Session management (create, end, list)
  - /xapi/statements       xAPI statement storage + forwarding to LRS
  - /lti/login             LTI 1.3 OIDC login (Moodle → here)
  - /lti/launch            LTI 1.3 resource link launch
  - /lti/grade/{id}        LTI 1.3 grade passback to Moodle
  - /lti/jwks              Public JWKS for Moodle verification
  - /metrics               Prometheus metrics for Grafana
"""

import logging
import asyncio
from datetime import datetime, timezone, timedelta

from contextlib import asynccontextmanager
from fastapi import FastAPI
from sqlalchemy import update as sa_update

from app.config import get_settings
from app.database import engine, async_session
from app.models.db import Session
from app.routers import telemetry, sessions, xapi, lti, metrics, auth
from app.services.xapi_retry_worker import run_retry_loop

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s — %(message)s",
)
log = logging.getLogger("dlxr-api")

# Session auto-expiry: how old (hours) before an open session is auto-closed
SESSION_MAX_AGE_HOURS = 2.0
# How often (seconds) to check for stale sessions
SESSION_EXPIRY_CHECK_INTERVAL = 600  # 10 minutes


async def _run_session_expiry_loop(stop_event: asyncio.Event) -> None:
    """Background task: auto-close open sessions older than SESSION_MAX_AGE_HOURS."""
    log.info("Session expiry worker started (max_age=%sh, interval=%ds)",
             SESSION_MAX_AGE_HOURS, SESSION_EXPIRY_CHECK_INTERVAL)
    while not stop_event.is_set():
        try:
            cutoff = datetime.now(timezone.utc) - timedelta(hours=SESSION_MAX_AGE_HOURS)
            async with async_session() as db:
                stmt = (
                    sa_update(Session)
                    .where(Session.started_at < cutoff, Session.ended_at.is_(None))
                    .values(ended_at=datetime.now(timezone.utc))
                )
                result = await db.execute(stmt)
                affected = result.rowcount
                await db.commit()
                if affected > 0:
                    log.info("Auto-closed %d stale session(s) older than %s", affected, cutoff.isoformat())
        except Exception:
            log.exception("Session expiry worker error")

        # Sleep in short intervals so we can respond to stop_event quickly
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=SESSION_EXPIRY_CHECK_INTERVAL)
            break  # stop_event was set
        except asyncio.TimeoutError:
            pass  # Loop again

    log.info("Session expiry worker stopped")


@asynccontextmanager
async def lifespan(app: FastAPI):
    retry_stop_event = asyncio.Event()
    expiry_stop_event = asyncio.Event()
    retry_task: asyncio.Task | None = None
    expiry_task: asyncio.Task | None = None

    # Schema is managed by Alembic migrations (see container command/startup scripts).
    log.info("Starting application with Alembic-managed schema")

    retry_task = asyncio.create_task(run_retry_loop(retry_stop_event))
    expiry_task = asyncio.create_task(_run_session_expiry_loop(expiry_stop_event))
    yield

    retry_stop_event.set()
    expiry_stop_event.set()
    for task in [retry_task, expiry_task]:
        if task is not None:
            try:
                await asyncio.wait_for(task, timeout=10)
            except asyncio.TimeoutError:
                log.warning("Timed out waiting for background worker shutdown")
    await engine.dispose()


settings = get_settings()

app = FastAPI(
    title="DroneLabXR Telemetry API",
    description="XR telemetry ingestion, xAPI storage, LTI 1.3 connector, and Prometheus metrics",
    version="0.1.0",
    lifespan=lifespan,
)

# Register routers
app.include_router(telemetry.router)
app.include_router(sessions.router)
app.include_router(xapi.router)
app.include_router(lti.router)
app.include_router(metrics.router)
app.include_router(auth.router)


@app.get("/", tags=["health"])
async def root():
    return {
        "service": "dlxr-api",
        "version": "0.1.0",
        "endpoints": [
            "/ws/telemetry",
            "/api/sessions",
            "/xapi/statements",
            "/lti/login",
            "/lti/launch",
            "/lti/jwks",
            "/metrics",
            "/auth/register",
            "/auth/login",
            "/auth/me",
        ],
    }


@app.get("/health", tags=["health"])
async def health():
    return {"status": "ok"}
