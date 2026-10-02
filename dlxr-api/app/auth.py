"""Tokens and request authentication.

Token types (HS256 JWT signed with JWT_SECRET, claim "typ"):
  access       - user API access (game, dashboard)              sub = user id
  stream_read  - lets one instructor read one session's video   sub = user id, sid = session id
  sus          - lets one learner submit the SUS questionnaire  sub = user id

Operator scripts authenticate with the X-Admin-Token header (ADMIN_API_TOKEN).
"""

from __future__ import annotations

import hmac
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import jwt
from fastapi import Depends, HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.database import get_db
from app.models.db import ROLE_INSTRUCTOR, User

ALGORITHM = "HS256"
TOKEN_ACCESS = "access"
TOKEN_STREAM = "stream_read"
TOKEN_SUS = "sus"


def create_token(user_id: uuid.UUID | str, typ: str, minutes: float, **claims) -> str:
    now = datetime.now(timezone.utc)
    payload = {
        "sub": str(user_id),
        "typ": typ,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=minutes)).timestamp()),
        **claims,
    }
    return jwt.encode(payload, get_settings().jwt_secret, algorithm=ALGORITHM)


def create_access_token(user_id: uuid.UUID | str) -> str:
    return create_token(user_id, TOKEN_ACCESS, get_settings().jwt_expire_minutes)


def decode_token(token: str, typ: str) -> dict:
    """Return the claims of a valid token of the given type, else raise ValueError."""
    try:
        claims = jwt.decode(token, get_settings().jwt_secret, algorithms=[ALGORITHM])
    except jwt.PyJWTError as exc:
        raise ValueError(f"invalid token: {exc}") from exc
    if claims.get("typ") != typ:
        raise ValueError("wrong token type")
    return claims


def bearer_token(request_headers) -> str | None:
    header = request_headers.get("authorization", "")
    if header.lower().startswith("bearer "):
        token = header.split(" ", 1)[1].strip()
        return token or None
    return None


async def user_from_access_token(token: str | None, db: AsyncSession) -> User | None:
    if not token:
        return None
    try:
        user_id = uuid.UUID(str(decode_token(token, TOKEN_ACCESS).get("sub")))
    except ValueError:
        return None
    return await db.get(User, user_id)


async def current_user(request: Request, db: AsyncSession = Depends(get_db)) -> User:
    user = await user_from_access_token(bearer_token(request.headers), db)
    if user is None:
        raise HTTPException(401, "Valid Bearer access token required")
    return user


def is_admin_request(request: Request) -> bool:
    supplied = request.headers.get("x-admin-token", "")
    return bool(supplied) and hmac.compare_digest(supplied, get_settings().admin_api_token)


@dataclass
class Staff:
    """An instructor (Bearer token) or an operator script (X-Admin-Token)."""

    user: User | None
    is_admin: bool


async def require_staff(request: Request, db: AsyncSession = Depends(get_db)) -> Staff:
    if is_admin_request(request):
        return Staff(user=None, is_admin=True)
    user = await user_from_access_token(bearer_token(request.headers), db)
    if user is None:
        raise HTTPException(401, "Instructor Bearer token or X-Admin-Token required")
    if user.role != ROLE_INSTRUCTOR:
        raise HTTPException(403, "Instructor role required")
    return Staff(user=user, is_admin=False)
