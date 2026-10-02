"""LTI 1.3 endpoints (Moodle is the platform).

  1. Moodle -> GET/POST /lti/login        OIDC login initiation
  2. Moodle -> POST /lti/launch           signed id_token
       instructor -> one-time code -> supervisor dashboard (/sso?code=...)
       learner    -> page "open the game on the headset" (+ SUS questionnaire link)
  3. Moodle -> GET /lti/jwks              tool public key
  Grades are pushed when the game ends a session (app/lti/grades.py);
  POST /lti/grade/{session_id} re-sends one manually.
"""

import html
import json
import logging
import secrets
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import TOKEN_SUS, Staff, create_token, require_staff
from app.config import get_settings
from app.database import get_db
from app.lti.adapters import FastAPIMessageLaunch, FastAPIRequest, FastAPYOIDCLogin, build_lti_services
from app.lti.grades import push_session_grade
from app.lti.tool_config import get_tool_config
from app.models.db import ROLE_INSTRUCTOR, ROLE_LEARNER, LtiLaunchContext, Session
from app.redis_client import redis_client
from app.routers.auth import SSO_KEY, upsert_moodle_user
from app.services.metrics import LTI_LAUNCHES

router = APIRouter(prefix="/lti", tags=["lti"])
log = logging.getLogger(__name__)

CLAIM = "https://purl.imsglobal.org/spec/lti/claim/"
AGS_CLAIM = "https://purl.imsglobal.org/spec/lti-ags/claim/endpoint"
INSTRUCTOR_ROLES = (
    "membership#Instructor",
    "membership#Administrator",
    "institution/person#Administrator",
    "system/person#Administrator",
)
SUS_LINK_DAYS = 14


@router.get("/login")
@router.post("/login")
async def lti_login(request: Request):
    form = dict(await request.form()) if request.method == "POST" else {}
    lti_request = FastAPIRequest(request, post_data=form)
    _, cookie_service, session_service = build_lti_services(lti_request)
    oidc = FastAPYOIDCLogin(
        lti_request, get_tool_config(), cookie_service=cookie_service, session_service=session_service
    )
    try:
        return oidc.redirect(f"{get_settings().api_public_url.rstrip('/')}/lti/launch")
    except Exception as exc:
        settings = get_settings()
        received = lti_request.get_param("iss"), lti_request.get_param("client_id")
        log.warning("LTI login failed: %s (received iss=%s client_id=%s)", exc, *received)
        raise HTTPException(
            400,
            f"LTI login initiation failed: {exc}. Expected issuer {settings.lti_issuer} and client id "
            f"{settings.lti_client_id}; received issuer {received[0]} and client id {received[1]}.",
        )


def _learner_page(name: str, sus_url: str) -> str:
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>DroneLabXR</title>
<style>
body{{font-family:system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;background:#f3f4f6;color:#1f2937;
display:flex;align-items:center;justify-content:center;min-height:100vh;margin:0}}
.card{{background:#fff;padding:2rem;border-radius:1rem;box-shadow:0 10px 15px -3px rgba(0,0,0,.1);max-width:30rem}}
h1{{font-size:1.4rem;margin:0 0 .75rem}} p{{color:#4b5563;line-height:1.5}}
a.button{{display:inline-block;margin-top:.5rem;background:#4f46e5;color:#fff;padding:.6rem 1rem;
border-radius:.5rem;text-decoration:none}}
</style></head><body><div class="card">
<h1>You are registered, {html.escape(name)}</h1>
<p>Your grades from the DroneLabXR missions will be sent to this Moodle course.</p>
<p>Put on the headset, open <strong>DroneLabXR</strong> and log in with your
<strong>Moodle username (or e-mail) and password</strong>.</p>
<p>After playing, please answer the short usability questionnaire (10 questions):</p>
<a class="button" href="{html.escape(sus_url)}">Usability questionnaire</a>
</div></body></html>"""


@router.post("/launch", name="lti_launch")
async def lti_launch(request: Request, db: AsyncSession = Depends(get_db)):
    settings = get_settings()
    lti_request = FastAPIRequest(request, post_data=dict(await request.form()))
    cache, cookie_service, session_service = build_lti_services(lti_request)
    launch = FastAPIMessageLaunch(
        lti_request,
        get_tool_config(),
        launch_data_storage=cache,
        cookie_service=cookie_service,
        session_service=session_service,
    )
    try:
        data = launch.validate().get_launch_data()
    except Exception as exc:
        log.warning("LTI launch validation failed: %s", exc)
        raise HTTPException(400, f"LTI launch validation failed: {exc}")

    email = (data.get("email") or "").strip().lower()
    if not email:
        raise HTTPException(400, "Moodle did not send the user's e-mail (enable 'Share launcher's email' for the tool)")
    sub = str(data.get("sub") or "")
    name = data.get("name") or email
    roles = data.get(CLAIM + "roles") or []
    is_instructor = any(role.endswith(suffix) for role in roles for suffix in INSTRUCTOR_ROLES)
    context_claim = data.get(CLAIM + "context") or {}
    resource_link = data.get(CLAIM + "resource_link") or {}
    if not resource_link.get("id"):
        raise HTTPException(400, "LTI launch without resource link")
    ags = data.get(AGS_CLAIM) or {}

    user = await upsert_moodle_user(
        db, email=email, display_name=name, moodle_user_id=int(sub) if sub.isdigit() else None, username=None
    )
    user.role = ROLE_INSTRUCTOR if is_instructor else ROLE_LEARNER
    user.last_login_at = datetime.now(timezone.utc)
    await db.flush()

    context = (
        await db.execute(
            select(LtiLaunchContext).where(
                LtiLaunchContext.user_id == user.id,
                LtiLaunchContext.resource_link_id == str(resource_link["id"]),
            )
        )
    ).scalar_one_or_none()
    if context is None:
        context = LtiLaunchContext(user_id=user.id, resource_link_id=str(resource_link["id"]))
        db.add(context)
    context.lti_user_sub = sub
    context.course_context_id = str(context_claim.get("id")) if context_claim.get("id") else None
    context.course_title = context_claim.get("title") or context_claim.get("label")
    context.ags_lineitems_url = ags.get("lineitems")
    context.ags_scopes = ags.get("scope") or []
    context.roles = roles
    context.last_launch_at = datetime.now(timezone.utc)
    await db.commit()

    LTI_LAUNCHES.labels(role=user.role).inc()
    log.info("LTI launch: user=%s role=%s course=%s", email, user.role, context.course_title)

    if is_instructor:
        code = secrets.token_urlsafe(32)
        await redis_client().set(
            SSO_KEY.format(code),
            json.dumps({"user_id": str(user.id), "course_title": context.course_title}),
            ex=settings.sso_code_ttl_seconds,
        )
        return RedirectResponse(f"{settings.dashboard_public_url.rstrip('/')}/sso?code={code}", status_code=302)

    sus_token = create_token(user.id, TOKEN_SUS, SUS_LINK_DAYS * 24 * 60)
    sus_url = f"{settings.api_public_url.rstrip('/')}/sus?t={sus_token}"
    return HTMLResponse(_learner_page(name, sus_url))


@router.get("/jwks")
async def lti_jwks():
    return JSONResponse(get_tool_config().get_jwks())


@router.post("/grade/{session_id}")
async def lti_regrade(
    session_id: uuid.UUID,
    background: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    staff: Staff = Depends(require_staff),
):
    """Re-send the grade of an ended session to Moodle (result in grade_status)."""
    session = await db.get(Session, session_id)
    if session is None:
        raise HTTPException(404, "Session not found")
    if session.ended_at is None or session.score is None:
        raise HTTPException(409, "Session is not ended with a score")
    background.add_task(push_session_grade, session_id)
    return {"status": "scheduled", "session_id": str(session_id)}
