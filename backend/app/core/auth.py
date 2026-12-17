from __future__ import annotations

import secrets
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable

from fastapi import Cookie, Depends, Header, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.logging import user_id_var
from app.core.permissions import ALL_PERMISSIONS
from app.core.security import hash_session_token
from app.db.models import Permission, Role, RolePermission, User, UserRole, UserSession
from app.db.session import get_db

SESSION_COOKIE_NAME = "cloudsleuth_session"
CSRF_COOKIE_NAME = "cloudsleuth_csrf"
MUTATING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


@dataclass(frozen=True)
class AuthenticatedPrincipal:
    user_id: uuid.UUID | None
    email: str
    full_name: str
    roles: frozenset[str]
    permissions: frozenset[str]
    session_id: uuid.UUID | None = None
    auth_method: str = "session"


def _ensure_utc(dt: datetime) -> datetime:
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt


def _load_user_roles_and_perms(
    session: Session, user_id: uuid.UUID
) -> tuple[frozenset[str], frozenset[str]]:
    role_rows = session.execute(
        select(Role)
        .join(UserRole, UserRole.role_id == Role.id)
        .where(UserRole.user_id == user_id)
    ).scalars().all()
    role_names = frozenset(r.name for r in role_rows)
    if not role_rows:
        return role_names, frozenset()

    perm_rows = session.execute(
        select(Permission.name)
        .join(RolePermission, RolePermission.permission_id == Permission.id)
        .where(RolePermission.role_id.in_([r.id for r in role_rows]))
    ).scalars().all()
    return role_names, frozenset(perm_rows)


def get_current_principal(
    request: Request,
    session_cookie: str | None = Cookie(default=None, alias=SESSION_COOKIE_NAME),
    x_csrf_token: str | None = Header(default=None, alias="X-CSRF-Token"),
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> AuthenticatedPrincipal:
    """Authenticate via HttpOnly session cookie (+ CSRF on mutations) or optional X-API-Key."""
    # 1. Machine-to-machine API key (when configured)
    if x_api_key and settings.api_auth_key is not None:
        expected = settings.api_auth_key.get_secret_value()
        if expected and secrets.compare_digest(x_api_key, expected):
            return AuthenticatedPrincipal(
                user_id=None,
                email="api-key@system.local",
                full_name="API Key Principal",
                roles=frozenset({"admin"}),
                permissions=frozenset(ALL_PERMISSIONS.keys()),
                auth_method="api_key",
            )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid API key.",
        )

    # 2. Session cookie authentication
    if session_cookie:
        token_digest = hash_session_token(session_cookie)
        user_session = db.execute(
            select(UserSession).where(UserSession.token_hash == token_digest)
        ).scalars().first()

        now = datetime.now(timezone.utc)
        if (
            user_session is None
            or user_session.revoked_at is not None
            or _ensure_utc(user_session.expires_at) <= now
        ):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Session expired or invalid.",
            )

        user = db.get(User, user_session.user_id)
        if user is None or not user.is_active:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Authentication required.",
            )

        # Enforce CSRF token on mutating cookie-authenticated requests
        if request.method.upper() in MUTATING_METHODS:
            if not x_csrf_token or not secrets.compare_digest(
                x_csrf_token, user_session.csrf_token
            ):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Invalid or missing CSRF token.",
                )

        session_id = user_session.id
        # Debounce last_seen_at writes to avoid write contention on concurrent GETs
        if (now - _ensure_utc(user_session.last_seen_at)).total_seconds() >= 60.0:
            user_session.last_seen_at = now
            db.commit()

        roles, perms = _load_user_roles_and_perms(db, user.id)
        user_id_var.set(str(user.id))
        return AuthenticatedPrincipal(
            user_id=user.id,
            email=user.email,
            full_name=user.full_name,
            roles=roles,
            permissions=perms,
            session_id=session_id,
            auth_method="session",
        )

    # 3. Unauthenticated fallback only if AUTH_ENFORCE=false
    if not settings.auth_enforce:
        return AuthenticatedPrincipal(
            user_id=None,
            email="local-dev@cloudsleuth.local",
            full_name="Local Dev Operator",
            roles=frozenset({"admin"}),
            permissions=frozenset(ALL_PERMISSIONS.keys()),
            auth_method="disabled",
        )

    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Authentication required.",
    )


def require_permission(permission: str) -> Callable[..., AuthenticatedPrincipal]:
    """FastAPI dependency enforcing that the authenticated user holds `permission`."""

    def _dependency(
        principal: AuthenticatedPrincipal = Depends(get_current_principal),
    ) -> AuthenticatedPrincipal:
        if permission not in principal.permissions:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Missing required permission: {permission}",
            )
        return principal

    return _dependency


def require_api_key(
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> AuthenticatedPrincipal:
    """Backward-compatible dependency delegating to get_current_principal."""
    return principal
