"""LTI 1.3 endpoints for Moodle integration.

Flow:
  1. Moodle sends OIDC login init → POST /lti/login
  2. We redirect to Moodle's auth endpoint
  3. Moodle redirects back → POST /lti/launch
  4. We validate the JWT, extract learner info, create a session
  5. When learner finishes → POST /lti/grade  pushes score to Moodle

Moodle configuration:
  - Tool URL:  https://<your-domain>/lti/launch
  - Login URL: https://<your-domain>/lti/login
  - JWKS URL:  https://<your-domain>/lti/jwks
"""

import logging
import os
import uuid
from urllib.parse import urlencode

from fastapi import APIRouter, Request, Depends, HTTPException
from fastapi.responses import JSONResponse, RedirectResponse, HTMLResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from pylti1p3.grade import Grade
from pylti1p3.lineitem import LineItem

from app.auth import hash_password, create_access_token
from app.database import get_db
from app.models.db import Session, User
from app.lti.tool_config import DLXRToolConfig
from app.lti.adapters import (
    FastAPIRequest,
    FastAPYOIDCLogin,
    FastAPIMessageLaunch,
    build_lti_services,
)
from app.config import get_settings
from app.services.metrics import LTI_LAUNCHES, LTI_GRADE_PUSHES

router = APIRouter(prefix="/lti", tags=["lti"])
log = logging.getLogger(__name__)


# --------------------------------------------------------------------------- #
#  Helpers
# --------------------------------------------------------------------------- #
async def _get_tool_config() -> DLXRToolConfig:
    """Build tool config from settings (single platform for now)."""
    settings = get_settings()
    platforms = [
        {
            "issuer": settings.lti_issuer,
            "client_id": settings.lti_client_id,
            "deployment_id": settings.lti_deployment_id,
            "auth_login_url": settings.lti_auth_login_url,
            "auth_token_url": settings.lti_auth_token_url,
            "keyset_url": settings.lti_keyset_url,
        }
    ]
    return DLXRToolConfig(
        platforms=platforms,
        private_key_path=settings.lti_tool_private_key_path,
        public_key_path=settings.lti_tool_public_key_path,
    )


def _get_launch(request: FastAPIRequest, tool_config: DLXRToolConfig) -> FastAPIMessageLaunch:
    cache, cookie_service, session_service = build_lti_services(request)
    return FastAPIMessageLaunch(
        request,
        tool_config,
        launch_data_storage=cache,
        cookie_service=cookie_service,
        session_service=session_service,
    )


# --------------------------------------------------------------------------- #
#  OIDC Login Initiation  (Moodle hits this first)
# --------------------------------------------------------------------------- #
@router.post("/login")
@router.get("/login")
async def lti_login(request: Request):
    """Handle OIDC login initiation from Moodle."""
    form_data = {}
    if request.method == "POST":
        form_data = dict(await request.form())

    lti_request = FastAPIRequest(request, post_data=form_data)
    tool_config = await _get_tool_config()
    _, cookie_service, session_service = build_lti_services(lti_request)

    oidc = FastAPYOIDCLogin(
        lti_request,
        tool_config,
        cookie_service=cookie_service,
        session_service=session_service,
    )

    # FastAPYOIDCLogin returns a FastAPI-compatible redirect response.
    # If required OIDC params are missing, surface as 400 instead of 500.
    try:
        target_url = str(request.url_for("lti_launch"))
        return oidc.redirect(target_url)
    except Exception as exc:
        iss = request.query_params.get("iss")
        client_id = request.query_params.get("client_id")
        if request.method == "POST":
            form = await request.form()
            iss = iss or form.get("iss")
            client_id = client_id or form.get("client_id")
        log.warning("LTI login initiation failed: %s. Expected ISS: %s. Received ISS: %s, Client_ID: %s", exc, list(tool_config._configs.keys()), iss, client_id)
        raise HTTPException(status_code=400, detail=f"LTI login initiation failed: {exc}. Expected ISS=100.112.191.22:8080. Received iss={iss}, client_id={client_id}")


# --------------------------------------------------------------------------- #
#  Launch  (Moodle redirects back here with the JWT)
# --------------------------------------------------------------------------- #
@router.post("/launch", name="lti_launch")
async def lti_launch(request: Request, db: AsyncSession = Depends(get_db)):
    """Handle the LTI 1.3 resource link launch.

    Extracts learner identity, creates a session, and returns
    a page that the XR app can use to start the mission.
    """
    form_data = dict(await request.form())
    lti_request = FastAPIRequest(request, post_data=form_data)
    tool_config = await _get_tool_config()

    try:
        launch = _get_launch(lti_request, tool_config).validate()
        launch_data = launch.get_launch_data()
    except Exception as exc:
        log.exception("LTI launch validation failed")
        raise HTTPException(400, f"LTI launch validation failed: {exc} | Payload: {form_data}")

    # Extract learner info from the launch
    learner_email = (launch_data.get("email") or "").strip().lower()
    learner_name = launch_data.get("name", "unknown")
    learner_sub = launch_data.get("sub", "")
    learner_id = learner_email or learner_sub or learner_name
    launch_id = launch.get_launch_id()

    # Check roles to authorize as instructor/admin
    roles = launch_data.get("https://purl.imsglobal.org/spec/lti/claim/roles", [])
    is_authorized = any(
        "Instructor" in role or "Administrator" in role or "Manager" in role 
        for role in roles
    )

    # Extract mission from custom params (set in Moodle activity config)
    custom = launch_data.get("https://purl.imsglobal.org/spec/lti/claim/custom", {})
    mission_id = int(custom.get("mission_id", 1))

    context_claim = launch_data.get("https://purl.imsglobal.org/spec/lti/claim/context", {})
    course_context_id = str(context_claim.get("id") or custom.get("course_id") or f"mission-{mission_id}")
    course_title = context_claim.get("title") or context_claim.get("label") or f"Course {course_context_id}"

    # Get lineitem URL for grade passback (if AGS is available)
    lineitem_url = None
    ags_claim = launch_data.get("https://purl.imsglobal.org/spec/lti-ags/claim/endpoint", {})
    if ags_claim:
        lineitem_url = ags_claim.get("lineitem")

    # Link launch to shared user identity (create local user if first Moodle launch).
    # Moodle is source-of-truth; every launch should map to one DLXR identity.
    resolved_email = learner_email or f"lti-{learner_sub[:16]}@lti.local"
    existing_user = await db.execute(select(User).where(User.email == resolved_email))
    user = existing_user.scalar_one_or_none()
    if user is None:
        user = User(
            email=resolved_email,
            display_name=learner_name,
            # Password is not used for Moodle-first flow; keep random strong hash.
            password_hash=hash_password(uuid.uuid4().hex + uuid.uuid4().hex),
        )
        db.add(user)
        await db.flush()
    user_id = user.id

    if is_authorized:
        # Teacher/Admin: Hand off to the Flask supervisor dashboard via SSO.
        # We do NOT create a gameplay training session for teachers.
        token = create_access_token(str(user.id), expires_minutes=get_settings().jwt_expire_minutes)
        chat_base = get_settings().flask_chat_base.rstrip("/")
        sso_query = urlencode({
            "token": token,
            "course": course_context_id,
            "course_title": course_title,
            "mission_id": mission_id,
        })
        log.info("LTI launch for teacher: user=%s", learner_id)
        return RedirectResponse(url=f"{chat_base}/sso-login?{sso_query}", status_code=302)
    else:
        # Student/Learner: Create a training session in the database
        session = Session(
            learner_id=learner_id,
            mission_id=mission_id,
            user_id=user_id,
            lti_lineitem_url=lineitem_url,
            lti_launch_id=launch_id,
            lti_user_sub=learner_sub or learner_id,
        )
        db.add(session)
        await db.commit()
        await db.refresh(session)

        LTI_LAUNCHES.inc()
        log.info("LTI launch for student: learner=%s mission=%d session=%s", learner_id, mission_id, session.id)

        # Show a friendly HTML landing page for students to launch in VR
        html_content = """
        <!DOCTYPE html>
        <html>
        <head>
            <meta charset="utf-8">
            <meta name="viewport" content="width=device-width, initial-scale=1.0">
            <title>DLXR Launch Success</title>
            <style>
                body {
                    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
                    background-color: #f3f4f6;
                    color: #1f2937;
                    display: flex;
                    align-items: center;
                    justify-content: center;
                    min-height: 100vh;
                    margin: 0;
                }
                .card {
                    background-color: #ffffff;
                    padding: 2.5rem;
                    border-radius: 1rem;
                    box-shadow: 0 10px 15px -3px rgba(0, 0, 0, 0.1), 0 4px 6px -2px rgba(0, 0, 0, 0.05);
                    max-width: 450px;
                    width: 100%;
                    text-align: center;
                }
                .icon {
                    width: 64px;
                    height: 64px;
                    background-color: #ecfdf5;
                    color: #10b981;
                    border-radius: 50%;
                    display: flex;
                    align-items: center;
                    justify-content: center;
                    margin: 0 auto 1.5rem;
                }
                h2 {
                    margin-top: 0;
                    margin-bottom: 0.5rem;
                    font-size: 1.5rem;
                    font-weight: 700;
                }
                p {
                    color: #4b5563;
                    font-size: 0.95rem;
                    line-height: 1.5;
                    margin-bottom: 1.5rem;
                }
            </style>
        </head>
        <body>
            <div class="card">
                <div class="icon">
                    <svg style="width: 32px; height: 32px;" fill="none" stroke="currentColor" stroke-width="2.5" viewBox="0 0 24 24">
                        <path stroke-linecap="round" stroke-linejoin="round" d="M5 13l4 4L19 7"></path>
                    </svg>
                </div>
                <h2>Launch Successful!</h2>
                <p>Your Moodle session has been successfully registered for Grade Passback.</p>
                <p>Please open the <strong>DroneLabXR</strong> application on your VR headset, log in using your student account, and start the mission.</p>
            </div>
        </body>
        </html>
        """
        return HTMLResponse(content=html_content, status_code=200)


# --------------------------------------------------------------------------- #
#  Grade Passback  (called when learner finishes a mission)
# --------------------------------------------------------------------------- #
@router.post("/grade/{session_id}")
async def lti_push_grade(session_id: uuid.UUID, request: Request, db: AsyncSession = Depends(get_db)):
    """Push the session score back to Moodle via LTI Assignment and Grade Services.

    Called by the API when a session ends with a score, or manually.
    """
    session = await db.get(Session, session_id)
    if not session:
        raise HTTPException(404, "Session not found")
    if not session.lti_lineitem_url:
        raise HTTPException(400, "No LTI lineitem URL — session was not launched via LTI")
    if session.score is None:
        raise HTTPException(400, "Session has no score yet")
    if not session.lti_launch_id:
        raise HTTPException(400, "No cached LTI launch found for this session")

    tool_config = await _get_tool_config()
    lti_request = FastAPIRequest(request, post_data={})
    cache, cookie_service, session_service = build_lti_services(lti_request)

    try:
        launch = FastAPIMessageLaunch.from_cache(
            session.lti_launch_id,
            lti_request,
            tool_config,
            launch_data_storage=cache,
            cookie_service=cookie_service,
            session_service=session_service,
        )
        if not launch.has_ags():
            raise HTTPException(400, "LTI launch does not include AGS claims/scopes")

        ags = launch.get_ags()
        if not ags.can_put_grade():
            raise HTTPException(403, "LTI launch missing score scope for grade passback")

        grade = Grade()
        grade.set_score_given(session.score)
        grade.set_score_maximum(100.0)
        grade.set_activity_progress("Completed" if session.completed else "InProgress")
        grade.set_grading_progress("FullyGraded" if session.completed else "Pending")
        grade.set_user_id(session.lti_user_sub or session.learner_id)

        lineitem = LineItem({"id": session.lti_lineitem_url})
        ags_response = ags.put_grade(grade, lineitem=lineitem)

        LTI_GRADE_PUSHES.inc()
        log.info("Grade pushed for session %s: score=%s", session_id, session.score)

        return JSONResponse(
            {
                "status": "ok",
                "score": session.score,
                "lineitem": session.lti_lineitem_url,
                "ags_response": ags_response.get("status_code") if isinstance(ags_response, dict) else None,
            },
            status_code=200,
        )

    except Exception as exc:
        log.exception("Failed to push grade to Moodle")
        raise HTTPException(502, f"Grade push failed: {exc}")


# --------------------------------------------------------------------------- #
#  JWKS  (Moodle fetches this to verify our signatures)
# --------------------------------------------------------------------------- #
@router.get("/jwks")
async def lti_jwks():
    """Public JSON Web Key Set — Moodle uses this to verify tool signatures."""
    tool_config = await _get_tool_config()
    return JSONResponse(tool_config.get_jwks())
