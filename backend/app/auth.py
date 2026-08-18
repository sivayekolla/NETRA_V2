"""Authentication, password hashing and role-based access control."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordBearer
from jose import JWTError, jwt
from passlib.context import CryptContext
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db import get_db
from app.models import AuditLog, User

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/v1/auth/login")

# Ordered least- to most-privileged; a role satisfies any requirement at or
# below its own rank.
ROLE_RANK = {"viewer": 0, "operator": 1, "supervisor": 2, "admin": 3}


def hash_password(plain: str) -> str:
    return pwd_context.hash(plain)


def verify_password(plain: str, hashed: str) -> bool:
    return pwd_context.verify(plain, hashed)


def _make_token(sub: str, role: str, ttl: timedelta, kind: str) -> str:
    now = datetime.now(timezone.utc)
    claims = {
        "sub": sub,
        "role": role,
        "type": kind,
        "iat": now,
        "exp": now + ttl,
        "iss": settings.site_id,
    }
    return jwt.encode(claims, settings.jwt_secret, algorithm=settings.jwt_algorithm)


def create_access_token(user: User) -> str:
    return _make_token(
        str(user.id),
        user.role,
        timedelta(minutes=settings.access_token_ttl_minutes),
        "access",
    )


def create_refresh_token(user: User) -> str:
    return _make_token(
        str(user.id),
        user.role,
        timedelta(days=settings.refresh_token_ttl_days),
        "refresh",
    )


def decode_token(token: str, expect: str = "access") -> dict:
    try:
        claims = jwt.decode(
            token,
            settings.jwt_secret,
            algorithms=[settings.jwt_algorithm],
            issuer=settings.site_id,
        )
    except JWTError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="invalid or expired token",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc

    if claims.get("type") != expect:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=f"expected a {expect} token",
        )
    return claims


async def current_user(
    token: Annotated[str, Depends(oauth2_scheme)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> User:
    claims = decode_token(token)
    user = await db.get(User, uuid.UUID(claims["sub"]))
    if user is None or not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="user not active"
        )
    return user


def require_role(minimum: str):
    """Dependency factory enforcing a minimum role rank."""

    needed = ROLE_RANK[minimum]

    async def _guard(
        user: Annotated[User, Depends(current_user)],
    ) -> User:
        if ROLE_RANK.get(user.role, -1) < needed:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"requires role '{minimum}' or higher",
            )
        return user

    return _guard


CurrentUser = Annotated[User, Depends(current_user)]
Operator = Annotated[User, Depends(require_role("operator"))]
Supervisor = Annotated[User, Depends(require_role("supervisor"))]
Admin = Annotated[User, Depends(require_role("admin"))]


async def audit(
    db: AsyncSession,
    user: User | None,
    action: str,
    *,
    object_type: str | None = None,
    object_id: str | None = None,
    detail: dict | None = None,
    request: Request | None = None,
) -> None:
    """Record a privileged action. Every state change should call this."""
    db.add(
        AuditLog(
            user_id=user.id if user else None,
            action=action,
            object_type=object_type,
            object_id=object_id,
            detail=detail or {},
            ip=request.client.host if request and request.client else None,
        )
    )


async def bootstrap_admin(db: AsyncSession) -> None:
    """Create the initial admin account if the user table is empty."""
    if not settings.bootstrap_admin_password:
        return

    existing = await db.scalar(select(User).limit(1))
    if existing is not None:
        return

    db.add(
        User(
            email=settings.bootstrap_admin_email,
            full_name="Bootstrap Administrator",
            password_hash=hash_password(settings.bootstrap_admin_password),
            role="admin",
        )
    )
    await db.commit()
