"""DroneLabXR API.

Game (headset):   /auth/login, /api/sessions, /ws/telemetry, /xapi/statements, /data/xAPI/statements, /api/sus
Moodle (LTI 1.3): /lti/login, /lti/launch, /lti/jwks
Dashboard:        /auth/sso/exchange, /api/sessions (list, stream token, chat), /internal/mediamtx/auth
Operators:        /api/runs, /api/reports, /xapi/failed, /metrics
"""

import asyncio
import logging
import re
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.config import get_settings
from app.database import SessionLocal, engine
from app.redis_client import close_redis
from app.routers import auth, lti, mediamtx_hook, metrics, reports, runs, sessions, sus, telemetry, xapi
from app.services import xapi_forwarder
from app.services.db_setup import prepare_database
from app.services.sessions import close_stale_sessions
from app.services.video import run_video_sampler

settings = get_settings()
logging.basicConfig(
    level=settings.api_log_level.upper(),
    format="%(asctime)s %(levelname)s %(name)s - %(message)s",
)
log = logging.getLogger("dlxr-api")
# Polling MediaMTX every few seconds must not flood the log.
logging.getLogger("httpx").setLevel(logging.WARNING)


class _AccessLogFilter(logging.Filter):
    """Drop access-log lines of container healthchecks and Prometheus scrapes, and hide
    the MediaMTX hook secret (MediaMTX can only send it in the query string)."""

    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        if '"GET /health ' in message or '"GET /metrics ' in message:
            return False
        if "secret=" in message and isinstance(record.args, tuple):
            record.args = tuple(
                re.sub(r"secret=[^&\s]*", "secret=***", arg) if isinstance(arg, str) else arg
                for arg in record.args
            )
        return True


logging.getLogger("uvicorn.access").addFilter(_AccessLogFilter())


async def run_session_expiry(stop: asyncio.Event) -> None:
    while not stop.is_set():
        try:
            async with SessionLocal() as db:
                closed = await close_stale_sessions(db)
            if closed:
                log.info("Closed %d stale session(s) as timeout", closed)
        except Exception:
            log.exception("Session expiry check failed")
        try:
            await asyncio.wait_for(stop.wait(), timeout=settings.session_expiry_check_interval_seconds)
        except asyncio.TimeoutError:
            pass


@asynccontextmanager
async def lifespan(app: FastAPI):
    await prepare_database(engine)
    await xapi_forwarder.start_client()
    stop = asyncio.Event()
    workers = [
        asyncio.create_task(xapi_forwarder.run_retry_loop(stop), name="xapi-retry"),
        asyncio.create_task(run_session_expiry(stop), name="session-expiry"),
        asyncio.create_task(run_video_sampler(stop), name="video-sampler"),
    ]
    log.info("DLXR API ready")
    yield
    stop.set()
    await asyncio.wait(workers, timeout=10)
    await xapi_forwarder.stop_client()
    await close_redis()
    await engine.dispose()


app = FastAPI(
    title="DroneLabXR API",
    description="Sessions, telemetry, measured KPIs, xAPI forwarding, LTI 1.3 and grade passback",
    version="2.0.0",
    lifespan=lifespan,
)

for module in (auth, sessions, telemetry, xapi, lti, runs, reports, sus, mediamtx_hook, metrics):
    app.include_router(module.router)


@app.get("/health", tags=["health"])
async def health():
    return {"status": "ok"}
