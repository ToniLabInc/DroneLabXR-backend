"""Auth + user management routes.

Provides local registration/login and a profile endpoint.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Header
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import create_access_token, decode_access_token, hash_password, verify_password
from app.config import get_settings
from app.database import get_db
from app.models.db import User
from app.models.schemas import UserLoginIn, UserOut, AuthTokenOut

router = APIRouter(prefix="/auth", tags=["auth"])





@router.post("/login", response_model=AuthTokenOut)
async def login_user(body: UserLoginIn, db: AsyncSession = Depends(get_db)):
    identity_email = (body.email or "").strip().lower()
    identity_username = (body.username or "").strip().lower()

    user: User | None = None
    if identity_email:
        result = await db.execute(select(User).where(User.email == identity_email))
        user = result.scalar_one_or_none()
    elif identity_username:
        # Username fallback maps to display_name (case-insensitive).
        result = await db.execute(
            select(User).where(func.lower(User.display_name) == identity_username).limit(2)
        )
        matches = result.scalars().all()
        if len(matches) > 1:
            raise HTTPException(409, "Username is not unique; use email")
        user = matches[0] if matches else None

    if user is None or not verify_password(body.password, user.password_hash):
        raise HTTPException(401, "Invalid credentials")

    settings = get_settings()
    token = create_access_token(str(user.id), expires_minutes=settings.jwt_expire_minutes)
    return AuthTokenOut(access_token=token, user=user)


@router.get("/me", response_model=UserOut)
async def me(authorization: str | None = Header(default=None), db: AsyncSession = Depends(get_db)):
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(401, "Missing bearer token")

    token = authorization.split(" ", 1)[1].strip()
    try:
        claims = decode_access_token(token)
        user_id = uuid.UUID(str(claims.get("sub")))
    except Exception:
        raise HTTPException(401, "Invalid token")

    user = await db.get(User, user_id)
    if not user:
        raise HTTPException(401, "User not found")
    return user
