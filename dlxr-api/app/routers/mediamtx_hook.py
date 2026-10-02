"""Authorization hook called by MediaMTX for every publish/read (authMethod: http).

  publish  allowed only to session_<uuid> of an existing, open session (the game)
  read     allowed only with a valid stream token for that session (the dashboard)
  others   denied (api/metrics never reach this hook, see mediamtx/mediamtx.yml)
"""

import hmac
import logging
import re
import uuid

from fastapi import APIRouter, Query, Request, Response

from app.auth import TOKEN_STREAM, decode_token
from app.config import get_settings
from app.database import SessionLocal
from app.models.db import Session
from app.services.metrics import MEDIAMTX_AUTH
from app.services.sessions import touch_sessions

router = APIRouter(include_in_schema=False)
log = logging.getLogger(__name__)

SESSION_PATH = re.compile(r"session_([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})")


def _decision(action: str, allowed: bool, status_when_denied: int = 403) -> Response:
    MEDIAMTX_AUTH.labels(action=action, result="allowed" if allowed else "denied").inc()
    return Response(status_code=200 if allowed else status_when_denied)


@router.post("/internal/mediamtx/auth")
async def mediamtx_auth(request: Request, secret: str = Query(...)):
    if not hmac.compare_digest(secret, get_settings().mediamtx_hook_secret):
        return Response(status_code=403)
    body = await request.json()
    action = str(body.get("action") or "")
    match = SESSION_PATH.fullmatch(str(body.get("path") or ""))
    if action not in ("publish", "read") or match is None:
        log.info("MediaMTX %s denied for path %r from %s", action, body.get("path"), body.get("ip"))
        return _decision(action or "unknown", False)
    session_id = uuid.UUID(match.group(1))

    if action == "publish":
        async with SessionLocal() as db:
            session = await db.get(Session, session_id)
            allowed = session is not None and session.ended_at is None
            if allowed:
                await touch_sessions(db, {session_id})
                await db.commit()
        if not allowed:
            log.info("MediaMTX publish denied: session %s unknown or ended (from %s)", session_id, body.get("ip"))
        return _decision(action, allowed)

    token = body.get("token") or body.get("password") or ""
    try:
        allowed = decode_token(token, TOKEN_STREAM).get("sid") == str(session_id)
    except ValueError:
        allowed = False
    return _decision(action, allowed, status_when_denied=401)
