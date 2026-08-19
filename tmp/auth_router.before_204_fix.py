"""Login, token refresh and user administration."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import (
    Admin,
    CurrentUser,
    audit,
    create_access_token,
    create_refresh_token,
    decode_token,
    hash_password,
    verify_password,
)
from app.config import settings
from app.db import get_db
from app.models import User
from app.schemas import (
    LoginRequest,
    RefreshRequest,
    TokenPair,
    UserCreate,
    UserOut,
)

router = APIRouter(prefix="/auth", tags=["auth"])

DB = Annotated[AsyncSession, Depends(get_db)]


class PasswordConfirmation(BaseModel):
    """One-time password confirmation for a sensitive operator action."""

    password: str = Field(min_length=1, max_length=512)


@router.post("/login", response_model=TokenPair)
async def login(body: LoginRequest, request: Request, db: DB) -> TokenPair:
    user = await db.scalar(select(User).where(User.email == body.email))

    # Same error and roughly the same work either way, so a caller can't
    # tell a bad password from a nonexistent account.
    if user is None or not verify_password(body.password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="incorrect email or password",
        )
    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="account disabled"
        )

    user.last_login_at = datetime.now(timezone.utc)
    await audit(db, user, "auth.login", request=request)

    return TokenPair(
        access_token=create_access_token(user),
        refresh_token=create_refresh_token(user),
        expires_in=settings.access_token_ttl_minutes * 60,
    )


@router.post("/refresh", response_model=TokenPair)
async def refresh(body: RefreshRequest, db: DB) -> TokenPair:
    claims = decode_token(body.refresh_token, expect="refresh")
    user = await db.get(User, uuid.UUID(claims["sub"]))
    if user is None or not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="user not active"
        )

    return TokenPair(
        access_token=create_access_token(user),
        refresh_token=create_refresh_token(user),
        expires_in=settings.access_token_ttl_minutes * 60,
    )


@router.get("/me", response_model=UserOut)
async def me(user: CurrentUser) -> User:
    return user


@router.post("/verify-password", status_code=status.HTTP_204_NO_CONTENT)
async def verify_current_password(body: PasswordConfirmation, user: CurrentUser, request: Request, db: DB) -> None:
    """Require a fresh password check before a sensitive local control action."""
    if not verify_password(body.password, user.password_hash):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="incorrect password")
    await audit(db, user, "auth.password_confirm", request=request)


@router.get("/users", response_model=list[UserOut])
async def list_users(_: Admin, db: DB) -> list[User]:
    return list(await db.scalars(select(User).order_by(User.created_at)))


@router.post("/users", response_model=UserOut, status_code=201)
async def create_user(
    body: UserCreate, admin: Admin, request: Request, db: DB
) -> User:
    if await db.scalar(select(User).where(User.email == body.email)):
        raise HTTPException(status_code=409, detail="email already registered")

    user = User(
        email=body.email,
        full_name=body.full_name,
        password_hash=hash_password(body.password),
        role=body.role,
    )
    db.add(user)
    await db.flush()
    await audit(
        db, admin, "user.create",
        object_type="user", object_id=str(user.id),
        detail={"role": body.role}, request=request,
    )
    return user


@router.delete("/users/{user_id}", status_code=204, response_model=None)
async def deactivate_user(
    user_id: str, admin: Admin, request: Request, db: DB
) -> None:
    import uuid as _uuid

    user = await db.get(User, _uuid.UUID(user_id))
    if user is None:
        raise HTTPException(status_code=404, detail="no such user")
    if user.id == admin.id:
        raise HTTPException(
            status_code=400, detail="cannot deactivate your own account"
        )

    # Soft delete: audit rows reference users, and operator actions on past
    # incidents must stay attributable.
    user.is_active = False
    await audit(
        db, admin, "user.deactivate",
        object_type="user", object_id=str(user.id), request=request,
    )
