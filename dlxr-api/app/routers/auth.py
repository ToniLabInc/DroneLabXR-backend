"""Authentication: game login (verified by Moodle), dashboard SSO hand-off, profile."""

import json
import logging
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import create_access_token, current_user
from app.database import get_db
from app.models.db import User
from app.models.schemas import AuthTokenOut, LoginIn, SsoExchangeIn, UserOut
from app.moodle import MoodleAuthError, verify_credentials
from app.redis_client import redis_client
from app.services.metrics import LOGINS

router = APIRouter(tags=["auth"])
log = logging.getLogger(__name__)

SSO_KEY = "dlxr:sso:{}"


async def upsert_moodle_user(
    db: AsyncSession, *, email: str, display_name: str, moodle_user_id: int | None, username: str | None
) -> User:
    """Find the user by Moodle id or e-mail and refresh the profile from Moodle."""
    conditions = [User.email == email]
    if moodle_user_id is not None:
        conditions.append(User.moodle_user_id == moodle_user_id)
    matches = (await db.execute(select(User).where(or_(*conditions)))).scalars().all()
    if len(matches) > 1:
        raise HTTPException(409, "Moodle id and e-mail belong to two different DLXR users")
    user = matches[0] if matches else User(email=email, display_name=display_name)
    if not matches:
        db.add(user)
    user.email = email
    user.display_name = display_name
    if moodle_user_id is not None:
        user.moodle_user_id = moodle_user_id
    if username:
        user.username = username
    return user


@router.post("/auth/login", response_model=AuthTokenOut)
@router.post("/api/auth/login", response_model=AuthTokenOut, include_in_schema=False)
async def login(body: LoginIn, db: AsyncSession = Depends(get_db)):
    """Log in with Moodle credentials (username or e-mail + password)."""
    login_name = (body.username or body.email or "").strip()
    try:
        identity = await verify_credentials(login_name, body.password)
    except MoodleAuthError as exc:
        LOGINS.labels(result="refused" if exc.status_code < 500 else "error").inc()
        raise HTTPException(exc.status_code, exc.message)

    user = await upsert_moodle_user(
        db,
        email=identity.email,
        display_name=identity.fullname,
        moodle_user_id=identity.moodle_user_id,
        username=identity.username,
    )
    user.last_login_at = datetime.now(timezone.utc)
    await db.commit()
    await db.refresh(user)
    LOGINS.labels(result="ok").inc()
    token = create_access_token(user.id)
    return AuthTokenOut(access_token=token, token=token, user=UserOut.model_validate(user))


@router.post("/auth/sso/exchange")
async def sso_exchange(body: SsoExchangeIn, db: AsyncSession = Depends(get_db)):
    """Swap the one-time code from an instructor LTI launch for an access token (dashboard)."""
    raw = await redis_client().getdel(SSO_KEY.format(body.code))
    if raw is None:
        raise HTTPException(401, "Unknown or expired SSO code")
    data = json.loads(raw)
    user = await db.get(User, data["user_id"])
    if user is None:
        raise HTTPException(401, "User no longer exists")
    return {
        "access_token": create_access_token(user.id),
        "token_type": "bearer",
        "user": UserOut.model_validate(user).model_dump(mode="json"),
        "course_title": data.get("course_title"),
    }


@router.get("/auth/me", response_model=UserOut)
async def me(user: User = Depends(current_user)):
    return user
