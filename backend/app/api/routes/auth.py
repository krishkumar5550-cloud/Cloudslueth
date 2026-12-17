import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.auth import (
    CSRF_COOKIE_NAME,
    SESSION_COOKIE_NAME,
    AuthenticatedPrincipal,
    get_current_principal,
    require_permission,
)
from app.core.config import Settings, get_settings
from app.core.email import render_auth_email_html, send_auth_email
from app.core.permissions import AUDIT_READ, ROLE_PERMISSIONS, USERS_MANAGE, ensure_rbac_seeded
from app.core.security import (
    LoginRateLimiter,
    generate_csrf_token,
    generate_session_token,
    hash_password,
    hash_session_token,
    login_rate_limiter,
    normalize_email,
    validate_password_strength,
    verify_password,
)
from app.db.models import (
    AuthToken,
    Role,
    RoleAuditLog,
    SecurityAuditLog,
    User,
    UserRole,
    UserSession,
)
from app.db.session import get_db

router = APIRouter(prefix="/auth", tags=["auth"])

# Dedicated rate limiter for verification/reset email requests
email_action_rate_limiter = LoginRateLimiter()


def _ensure_utc(dt: datetime) -> datetime:
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt


def _req_id(request: Request | None) -> str | None:
    if request is None:
        return None
    return getattr(request.state, "request_id", None)


def _record_security_audit(
    db: Session,
    request: Request | None,
    *,
    actor_user_id: uuid.UUID | None,
    actor_email: str | None,
    action: str,
    target_record: str,
    result: str,
    detail: str | None = None,
) -> None:
    db.add(
        SecurityAuditLog(
            actor_user_id=actor_user_id,
            actor_email=actor_email,
            action=action,
            target_record=target_record[:255],
            result=result[:32],
            request_id=_req_id(request),
            detail=detail[:255] if detail else None,
        )
    )


def _active_admin_count(db: Session, *, exclude_user_id: uuid.UUID | None = None) -> int:
    stmt = (
        select(func.count(User.id))
        .join(UserRole, UserRole.user_id == User.id)
        .join(Role, Role.id == UserRole.role_id)
        .where(Role.name == "admin", User.is_active.is_(True))
    )
    if exclude_user_id is not None:
        stmt = stmt.where(User.id != exclude_user_id)
    return int(db.scalar(stmt) or 0)


def _user_role_names(db: Session, user_id: uuid.UUID) -> list[str]:
    return [
        r.name
        for r in db.execute(
            select(Role).join(UserRole, UserRole.role_id == Role.id).where(UserRole.user_id == user_id)
        ).scalars().all()
    ]


class RegisterRequest(BaseModel):
    email: str = Field(min_length=3, max_length=255)
    full_name: str = Field(min_length=1, max_length=120)
    password: str = Field(min_length=8, max_length=20)
    confirm_password: str | None = Field(default=None, max_length=20)
    requested_role: str = Field(default="viewer", max_length=40)


class LoginRequest(BaseModel):
    email: str = Field(min_length=3, max_length=255)
    password: str = Field(min_length=1, max_length=128)


class EmailActionRequest(BaseModel):
    email: str = Field(min_length=3, max_length=255)


class VerifyEmailRequest(BaseModel):
    token: str = Field(min_length=10, max_length=255)


class ValidateResetTokenRequest(BaseModel):
    token: str = Field(min_length=10, max_length=255)


class ResetPasswordRequest(BaseModel):
    token: str = Field(min_length=10, max_length=255)
    new_password: str = Field(min_length=8, max_length=20)
    confirm_password: str = Field(min_length=8, max_length=20)


class UserProfileOut(BaseModel):
    user_id: uuid.UUID | None
    email: str
    full_name: str
    roles: list[str]
    assigned_role: str | None = None
    requested_role: str = "viewer"
    role_request_status: str = "NOT_REQUIRED"
    permissions: list[str]
    is_verified: bool = True
    csrf_token: str | None = None
    email_delivery_status: str | None = None
    email_delivery_detail: str | None = None
    dev_verification_url: str | None = None


class EmailActionOut(BaseModel):
    message: str
    email_delivery_status: str
    email_delivery_detail: str
    dev_action_url: str | None = None


class AdminUserOut(BaseModel):
    id: uuid.UUID
    email: str
    full_name: str
    is_active: bool
    is_verified: bool
    verified_at: datetime | None
    roles: list[str]
    assigned_role: str
    requested_role: str
    role_request_status: str
    created_at: datetime


class RoleAuditOut(BaseModel):
    id: int
    actor_email: str
    target_email: str
    old_role: str
    new_role: str
    created_at: datetime


class SecurityAuditOut(BaseModel):
    id: int
    actor_user_id: uuid.UUID | None
    actor_email: str | None
    action: str
    target_record: str
    result: str
    request_id: str | None
    detail: str | None
    created_at: datetime


class UpdateUserRoleRequest(BaseModel):
    role_name: str = Field(min_length=1, max_length=40)


class UpdateUserStatusRequest(BaseModel):
    is_active: bool


def _set_auth_cookies(
    response: Response,
    raw_session_token: str,
    csrf_token: str,
    settings: Settings,
) -> None:
    max_age = settings.auth_session_ttl_minutes * 60
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=raw_session_token,
        httponly=True,
        samesite="lax",
        secure=settings.auth_cookie_secure,
        max_age=max_age,
        path="/",
    )
    response.set_cookie(
        key=CSRF_COOKIE_NAME,
        value=csrf_token,
        httponly=False,
        samesite="lax",
        secure=settings.auth_cookie_secure,
        max_age=max_age,
        path="/",
    )


def _clear_auth_cookies(response: Response, settings: Settings) -> None:
    response.delete_cookie(
        key=SESSION_COOKIE_NAME,
        path="/",
        samesite="lax",
        secure=settings.auth_cookie_secure,
    )
    response.delete_cookie(
        key=CSRF_COOKIE_NAME,
        path="/",
        samesite="lax",
        secure=settings.auth_cookie_secure,
    )


def _issue_auth_token(
    db: Session,
    user_id: uuid.UUID,
    token_type: str,
    ttl_minutes: int,
) -> str:
    now = datetime.now(timezone.utc)
    # Invalidate prior unused tokens of same type for this user
    prior = db.execute(
        select(AuthToken).where(
            AuthToken.user_id == user_id,
            AuthToken.token_type == token_type,
            AuthToken.used_at.is_(None),
        )
    ).scalars().all()
    for t in prior:
        t.used_at = now

    raw_token = generate_session_token()
    db.add(
        AuthToken(
            user_id=user_id,
            token_type=token_type,
            token_hash=hash_session_token(raw_token),
            expires_at=now + timedelta(minutes=ttl_minutes),
            created_at=now,
        )
    )
    return raw_token


@router.post(
    "/register",
    response_model=UserProfileOut,
    status_code=status.HTTP_201_CREATED,
    summary="Register a new unverified viewer account and send verification email",
)
def register(
    payload: RegisterRequest,
    request: Request,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> UserProfileOut:
    if not settings.auth_registration_enabled:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="User registration is disabled.",
        )

    if payload.confirm_password is not None and payload.confirm_password != payload.password:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Passwords do not match.",
        )

    requested_role = payload.requested_role.strip().lower()
    if requested_role not in {"viewer", "operator", "admin"}:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Requested role must be VIEWER, OPERATOR, or ADMIN.",
        )

    try:
        email = normalize_email(payload.email)
        validate_password_strength(payload.password)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc

    full_name = payload.full_name.strip()
    if not full_name:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Full name is required.",
        )

    existing = db.execute(select(User).where(User.email == email)).scalars().first()
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Unable to register with the provided email.",
        )

    roles_map = ensure_rbac_seeded(db)
    role_request_status = "NOT_REQUIRED" if requested_role == "viewer" else "PENDING"
    user = User(
        email=email,
        full_name=full_name,
        password_hash=hash_password(payload.password),
        is_active=True,
        is_verified=False,
        requested_role=requested_role,
        role_request_status=role_request_status,
    )
    db.add(user)
    db.flush()

    # Always assign VIEWER role on self-registration regardless of requested_role
    viewer_role = roles_map["viewer"]
    db.add(UserRole(user_id=user.id, role_id=viewer_role.id))

    _record_security_audit(
        db,
        request,
        actor_user_id=user.id,
        actor_email=user.email,
        action="user_registered",
        target_record=f"user:{user.email}",
        result="success",
        detail=f"assigned=viewer requested={requested_role} status={role_request_status}",
    )
    if requested_role != "viewer":
        _record_security_audit(
            db,
            request,
            actor_user_id=user.id,
            actor_email=user.email,
            action="role_request_created",
            target_record=f"user:{user.email}",
            result="pending",
            detail=f"Requested {requested_role} access",
        )

    raw_verify_token = _issue_auth_token(
        db,
        user.id,
        token_type="email_verify",
        ttl_minutes=settings.email_verification_ttl_minutes,
    )

    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Unable to register with the provided email.",
        ) from exc

    verify_url = f"{settings.app_base_url.rstrip('/')}/verify-email?token={raw_verify_token}"
    delivery = send_auth_email(
        to_email=user.email,
        subject="Verify your CloudSleuth account",
        body_text=(
            f"Hello {user.full_name},\n\n"
            f"Verify your CloudSleuth email address using this single-use link "
            f"(expires in {settings.email_verification_ttl_minutes} minutes):\n\n"
            f"{verify_url}\n"
        ),
        settings=settings,
    )

    dev_url = (
        verify_url
        if (not delivery.sent and settings.environment.lower() == "development")
        else None
    )

    return UserProfileOut(
        user_id=user.id,
        email=user.email,
        full_name=user.full_name,
        roles=["viewer"],
        assigned_role="viewer",
        requested_role=user.requested_role,
        role_request_status=user.role_request_status,
        permissions=list(ROLE_PERMISSIONS["viewer"]),
        is_verified=False,
        email_delivery_status="sent" if delivery.sent else delivery.provider,
        email_delivery_detail=delivery.detail,
        dev_verification_url=dev_url,
    )


@router.post(
    "/verify-email",
    status_code=status.HTTP_200_OK,
    summary="Verify a user's email address using a single-use expiring token",
)
def verify_email(
    payload: VerifyEmailRequest,
    request: Request,
    db: Session = Depends(get_db),
) -> dict[str, str]:
    token_hash = hash_session_token(payload.token.strip())
    token_row = db.execute(
        select(AuthToken).where(
            AuthToken.token_hash == token_hash,
            AuthToken.token_type == "email_verify",
        )
    ).scalars().first()

    now = datetime.now(timezone.utc)
    if (
        token_row is None
        or token_row.used_at is not None
        or _ensure_utc(token_row.expires_at) <= now
    ):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Verification link is invalid or has expired.",
        )

    user = db.get(User, token_row.user_id)
    if user is None or not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Verification link is invalid or has expired.",
        )

    user.is_verified = True
    user.verified_at = now
    token_row.used_at = now
    _record_security_audit(
        db,
        request,
        actor_user_id=user.id,
        actor_email=user.email,
        action="email_verified",
        target_record=f"user:{user.email}",
        result="success",
    )
    db.commit()
    return {"status": "verified", "message": "Email verified. You may now sign in."}


@router.post(
    "/resend-verification",
    response_model=EmailActionOut,
    status_code=status.HTTP_200_OK,
    summary="Resend email verification link (rate-limited, never reveals account existence)",
)
def resend_verification(
    payload: EmailActionRequest,
    request: Request,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> EmailActionOut:
    try:
        email = normalize_email(payload.email)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc

    client_ip = request.client.host if request.client else "unknown"
    rate_key = f"verify:{client_ip}:{email}"
    if email_action_rate_limiter.is_blocked(rate_key, max_attempts=3, window_seconds=60):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many verification email requests. Please wait before retrying.",
        )
    email_action_rate_limiter.record_failure(rate_key, window_seconds=60)

    generic_msg = "If an unverified account exists for that email, a verification link has been issued."
    user = db.execute(select(User).where(User.email == email)).scalars().first()
    if user is None or not user.is_active or user.is_verified:
        return EmailActionOut(
            message=generic_msg,
            email_delivery_status="accepted",
            email_delivery_detail="Request processed.",
        )

    raw_token = _issue_auth_token(
        db,
        user.id,
        token_type="email_verify",
        ttl_minutes=settings.email_verification_ttl_minutes,
    )
    db.commit()

    verify_url = f"{settings.app_base_url.rstrip('/')}/verify-email?token={raw_token}"
    delivery = send_auth_email(
        to_email=user.email,
        subject="Verify your CloudSleuth account",
        body_text=(
            f"Verify your CloudSleuth email address (expires in "
            f"{settings.email_verification_ttl_minutes} minutes):\n\n{verify_url}\n"
        ),
        settings=settings,
    )
    dev_url = (
        verify_url
        if (not delivery.sent and settings.environment.lower() == "development")
        else None
    )
    return EmailActionOut(
        message=generic_msg,
        email_delivery_status="sent" if delivery.sent else delivery.provider,
        email_delivery_detail=delivery.detail,
        dev_action_url=dev_url,
    )


@router.post(
    "/forgot-password",
    response_model=EmailActionOut,
    status_code=status.HTTP_200_OK,
    summary="Request a password reset link (rate-limited, never reveals account existence)",
)
def forgot_password(
    payload: EmailActionRequest,
    request: Request,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> EmailActionOut:
    try:
        email = normalize_email(payload.email)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc

    client_ip = request.client.host if request.client else "unknown"
    rate_key = f"reset:{client_ip}:{email}"
    if email_action_rate_limiter.is_blocked(rate_key, max_attempts=3, window_seconds=60):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many password reset requests. Please wait before retrying.",
        )
    email_action_rate_limiter.record_failure(rate_key, window_seconds=60)

    generic_msg = "If an account exists for that email, a password reset link has been issued."
    user = db.execute(select(User).where(User.email == email)).scalars().first()
    if user is None or not user.is_active:
        return EmailActionOut(
            message=generic_msg,
            email_delivery_status="accepted",
            email_delivery_detail="Request processed.",
        )

    raw_token = _issue_auth_token(
        db,
        user.id,
        token_type="password_reset",
        ttl_minutes=settings.password_reset_ttl_minutes,
    )
    db.commit()

    reset_url = f"{settings.app_base_url.rstrip('/')}/reset-password?token={raw_token}"
    delivery = send_auth_email(
        to_email=user.email,
        subject="Reset your CloudSleuth password",
        body_text=(
            f"Reset your CloudSleuth password using this single-use link "
            f"(expires in {settings.password_reset_ttl_minutes} minutes):\n\n{reset_url}\n"
        ),
        body_html=render_auth_email_html(
            heading="Reset your CloudSleuth password",
            intro="A password reset was requested for your CloudSleuth account.",
            action_text="Reset Password",
            action_url=reset_url,
            expiry_text=(
                f"This link expires in {settings.password_reset_ttl_minutes} minutes and can only be used once. "
                "If you did not request it, ignore this email."
            ),
        ),
        settings=settings,
    )
    dev_url = (
        reset_url
        if (not delivery.sent and settings.environment.lower() == "development")
        else None
    )
    return EmailActionOut(
        message=generic_msg,
        email_delivery_status="sent" if delivery.sent else delivery.provider,
        email_delivery_detail=delivery.detail,
        dev_action_url=dev_url,
    )


@router.post(
    "/validate-reset-token",
    status_code=status.HTTP_200_OK,
    summary="Validate a password reset token without changing the password",
)
def validate_reset_token(
    payload: ValidateResetTokenRequest,
    db: Session = Depends(get_db),
) -> dict[str, str]:
    token_hash = hash_session_token(payload.token.strip())
    token_row = db.execute(
        select(AuthToken).where(
            AuthToken.token_hash == token_hash,
            AuthToken.token_type == "password_reset",
        )
    ).scalars().first()

    now = datetime.now(timezone.utc)
    if (
        token_row is None
        or token_row.used_at is not None
        or _ensure_utc(token_row.expires_at) <= now
    ):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Password reset link is invalid or has expired.",
        )

    user = db.get(User, token_row.user_id)
    if user is None or not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Password reset link is invalid or has expired.",
        )
    return {"status": "valid", "message": "Password reset link is valid."}


@router.post(
    "/reset-password",
    status_code=status.HTTP_200_OK,
    summary="Reset password with a valid single-use token and revoke existing sessions",
)
def reset_password(
    payload: ResetPasswordRequest,
    request: Request,
    db: Session = Depends(get_db),
) -> dict[str, str]:
    if payload.new_password != payload.confirm_password:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Passwords do not match.",
        )
    try:
        validate_password_strength(payload.new_password)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc

    token_hash = hash_session_token(payload.token.strip())
    token_row = db.execute(
        select(AuthToken).where(
            AuthToken.token_hash == token_hash,
            AuthToken.token_type == "password_reset",
        )
    ).scalars().first()

    now = datetime.now(timezone.utc)
    if (
        token_row is None
        or token_row.used_at is not None
        or _ensure_utc(token_row.expires_at) <= now
    ):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Password reset link is invalid or has expired.",
        )

    user = db.get(User, token_row.user_id)
    if user is None or not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Password reset link is invalid or has expired.",
        )

    user.password_hash = hash_password(payload.new_password)
    token_row.used_at = now

    # Revoke all existing active sessions after password change
    active_sessions = db.execute(
        select(UserSession).where(
            UserSession.user_id == user.id,
            UserSession.revoked_at.is_(None),
        )
    ).scalars().all()
    for s in active_sessions:
        s.revoked_at = now

    _record_security_audit(
        db,
        request,
        actor_user_id=user.id,
        actor_email=user.email,
        action="password_reset_completed",
        target_record=f"user:{user.email}",
        result="success",
        detail=f"Revoked {len(active_sessions)} active session(s)",
    )
    db.commit()
    return {"status": "password_reset", "message": "Password updated. You may now sign in."}


@router.post(
    "/login",
    response_model=UserProfileOut,
    summary="Authenticate and create a new HttpOnly session",
)
def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> UserProfileOut:
    try:
        email = normalize_email(payload.email)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc

    client_ip = request.client.host if request.client else "unknown"
    rate_key = f"{client_ip}:{email}"
    if login_rate_limiter.is_blocked(
        rate_key,
        max_attempts=settings.auth_rate_limit_max_attempts,
        window_seconds=settings.auth_rate_limit_window_seconds,
    ):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many failed login attempts. Please try again later.",
        )

    user = db.execute(select(User).where(User.email == email)).scalars().first()
    if user is None or not user.is_active or not verify_password(payload.password, user.password_hash):
        login_rate_limiter.record_failure(
            rate_key, window_seconds=settings.auth_rate_limit_window_seconds
        )
        _record_security_audit(
            db,
            request,
            actor_user_id=user.id if user is not None else None,
            actor_email=email,
            action="login_failed",
            target_record=f"user:{email}",
            result="failure",
            detail="Invalid credentials or inactive account",
        )
        db.commit()
        # Generic message: never reveal whether the email exists or is inactive
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password.",
        )

    if settings.auth_require_email_verification and not user.is_verified:
        _record_security_audit(
            db,
            request,
            actor_user_id=user.id,
            actor_email=user.email,
            action="login_blocked_unverified",
            target_record=f"user:{user.email}",
            result="rejected",
        )
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Email address is not verified. Please verify your email before signing in.",
        )

    login_rate_limiter.reset(rate_key)
    ensure_rbac_seeded(db)

    raw_token = generate_session_token()
    csrf_token = generate_csrf_token()
    now = datetime.now(timezone.utc)
    expires_at = now + timedelta(minutes=settings.auth_session_ttl_minutes)

    session_row = UserSession(
        user_id=user.id,
        token_hash=hash_session_token(raw_token),
        csrf_token=csrf_token,
        expires_at=expires_at,
        created_at=now,
        last_seen_at=now,
    )
    db.add(session_row)
    _record_security_audit(
        db,
        request,
        actor_user_id=user.id,
        actor_email=user.email,
        action="login_succeeded",
        target_record=f"user:{user.email}",
        result="success",
    )
    db.commit()

    _set_auth_cookies(response, raw_token, csrf_token, settings)

    role_names = _user_role_names(db, user.id)
    perms: list[str] = []
    for rname in role_names:
        for p in ROLE_PERMISSIONS.get(rname, ()):
            if p not in perms:
                perms.append(p)

    return UserProfileOut(
        user_id=user.id,
        email=user.email,
        full_name=user.full_name,
        roles=role_names,
        assigned_role=role_names[0] if role_names else "viewer",
        requested_role=user.requested_role,
        role_request_status=user.role_request_status,
        permissions=perms,
        is_verified=user.is_verified,
        csrf_token=csrf_token,
    )


@router.post(
    "/logout",
    status_code=status.HTTP_200_OK,
    summary="Invalidate the current session and clear cookies",
)
def logout(
    response: Response,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, str]:
    if principal.session_id is not None:
        session_row = db.get(UserSession, principal.session_id)
        if session_row is not None and session_row.revoked_at is None:
            session_row.revoked_at = datetime.now(timezone.utc)
            db.commit()

    _clear_auth_cookies(response, settings)
    return {"status": "logged_out"}


@router.get(
    "/me",
    response_model=UserProfileOut,
    summary="Get the currently authenticated user profile and permissions",
)
def get_me(
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
    db: Session = Depends(get_db),
) -> UserProfileOut:
    sorted_roles = sorted(principal.roles)
    req_role = sorted_roles[0] if sorted_roles else "viewer"
    req_status = "NOT_REQUIRED"
    is_verified = True
    if principal.user_id is not None:
        user = db.get(User, principal.user_id)
        if user is not None:
            req_role = user.requested_role
            req_status = user.role_request_status
            is_verified = user.is_verified
    return UserProfileOut(
        user_id=principal.user_id,
        email=principal.email,
        full_name=principal.full_name,
        roles=sorted_roles,
        assigned_role=sorted_roles[0] if sorted_roles else "viewer",
        requested_role=req_role,
        role_request_status=req_status,
        permissions=sorted(principal.permissions),
        is_verified=is_verified,
    )


def _to_admin_user_out(db: Session, u: User) -> AdminUserOut:
    roles = _user_role_names(db, u.id)
    return AdminUserOut(
        id=u.id,
        email=u.email,
        full_name=u.full_name,
        is_active=u.is_active,
        is_verified=u.is_verified,
        verified_at=u.verified_at,
        roles=roles,
        assigned_role=roles[0] if roles else "viewer",
        requested_role=u.requested_role,
        role_request_status=u.role_request_status,
        created_at=u.created_at,
    )


@router.get(
    "/users",
    response_model=list[AdminUserOut],
    summary="List all users (Admin only)",
)
def list_users(
    db: Session = Depends(get_db),
    _: AuthenticatedPrincipal = Depends(require_permission(USERS_MANAGE)),
) -> list[AdminUserOut]:
    users = db.execute(select(User).order_by(User.created_at.asc())).scalars().all()
    return [_to_admin_user_out(db, u) for u in users]


@router.get(
    "/role-audit",
    response_model=list[RoleAuditOut],
    summary="List RBAC role change audit logs (Admin only)",
)
def list_role_audit_logs(
    db: Session = Depends(get_db),
    _: AuthenticatedPrincipal = Depends(require_permission(AUDIT_READ)),
) -> list[RoleAuditOut]:
    rows = db.execute(
        select(RoleAuditLog).order_by(RoleAuditLog.created_at.desc()).limit(100)
    ).scalars().all()
    return [RoleAuditOut.model_validate(r, from_attributes=True) for r in rows]


@router.get(
    "/security-audit",
    response_model=list[SecurityAuditOut],
    summary="List security and authorization audit logs (Admin only)",
)
def list_security_audit_logs(
    db: Session = Depends(get_db),
    _: AuthenticatedPrincipal = Depends(require_permission(AUDIT_READ)),
) -> list[SecurityAuditOut]:
    rows = db.execute(
        select(SecurityAuditLog).order_by(SecurityAuditLog.created_at.desc()).limit(150)
    ).scalars().all()
    return [SecurityAuditOut.model_validate(r, from_attributes=True) for r in rows]


@router.patch(
    "/users/{user_id}/role",
    response_model=AdminUserOut,
    summary="Assign a user's RBAC role with audit logging (Admin only; cannot modify self)",
)
def update_user_role(
    user_id: uuid.UUID,
    payload: UpdateUserRoleRequest,
    request: Request,
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(require_permission(USERS_MANAGE)),
) -> AdminUserOut:
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found.")

    if principal.user_id is not None and user.id == principal.user_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Administrators cannot modify their own role.",
        )

    roles_map = ensure_rbac_seeded(db)
    target_role = roles_map.get(payload.role_name.strip().lower())
    if target_role is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Unknown role '{payload.role_name}'. Allowed: {sorted(roles_map.keys())}",
        )

    if target_role.name == "admin" and not user.is_verified:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Users must verify their email before being promoted to admin.",
        )

    existing_assignments = db.execute(
        select(UserRole).where(UserRole.user_id == user.id)
    ).scalars().all()
    old_roles = _user_role_names(db, user.id)
    old_role_str = ",".join(old_roles) if old_roles else "none"

    if "admin" in old_roles and target_role.name != "admin" and _active_admin_count(db, exclude_user_id=user.id) == 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot demote the last active administrator.",
        )

    for ur in existing_assignments:
        db.delete(ur)
    db.flush()
    db.add(UserRole(user_id=user.id, role_id=target_role.id))
    if user.role_request_status == "PENDING" and user.requested_role == target_role.name:
        user.role_request_status = "APPROVED"
    db.add(
        RoleAuditLog(
            actor_user_id=principal.user_id,
            actor_email=principal.email,
            target_user_id=user.id,
            target_email=user.email,
            old_role=old_role_str,
            new_role=target_role.name,
        )
    )
    _record_security_audit(
        db,
        request,
        actor_user_id=principal.user_id,
        actor_email=principal.email,
        action="role_modified",
        target_record=f"user:{user.email}",
        result="success",
        detail=f"{old_role_str} -> {target_role.name}",
    )
    db.commit()
    return _to_admin_user_out(db, user)


@router.post(
    "/users/{user_id}/role-request/approve",
    response_model=AdminUserOut,
    summary="Approve a pending role request (Admin only; cannot modify self)",
)
def approve_role_request(
    user_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(require_permission(USERS_MANAGE)),
) -> AdminUserOut:
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found.")

    if principal.user_id is not None and user.id == principal.user_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Administrators cannot approve their own role request.",
        )

    if user.role_request_status != "PENDING":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="User does not have a pending role request.",
        )

    roles_map = ensure_rbac_seeded(db)
    target_role = roles_map.get(user.requested_role.strip().lower())
    if target_role is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Requested role is invalid.",
        )

    if target_role.name == "admin" and not user.is_verified:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="User must verify their email before an admin role request can be approved.",
        )

    old_roles = _user_role_names(db, user.id)
    old_role_str = ",".join(old_roles) if old_roles else "none"
    existing_assignments = db.execute(
        select(UserRole).where(UserRole.user_id == user.id)
    ).scalars().all()
    for ur in existing_assignments:
        db.delete(ur)
    db.flush()
    db.add(UserRole(user_id=user.id, role_id=target_role.id))
    user.role_request_status = "APPROVED"

    db.add(
        RoleAuditLog(
            actor_user_id=principal.user_id,
            actor_email=principal.email,
            target_user_id=user.id,
            target_email=user.email,
            old_role=old_role_str,
            new_role=target_role.name,
        )
    )
    _record_security_audit(
        db,
        request,
        actor_user_id=principal.user_id,
        actor_email=principal.email,
        action="role_request_approved",
        target_record=f"user:{user.email}",
        result="success",
        detail=f"Approved {target_role.name} (was {old_role_str})",
    )
    db.commit()
    return _to_admin_user_out(db, user)


@router.post(
    "/users/{user_id}/role-request/reject",
    response_model=AdminUserOut,
    summary="Reject a pending role request (Admin only; cannot modify self)",
)
def reject_role_request(
    user_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(require_permission(USERS_MANAGE)),
) -> AdminUserOut:
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found.")

    if principal.user_id is not None and user.id == principal.user_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Administrators cannot reject their own role request.",
        )

    if user.role_request_status != "PENDING":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="User does not have a pending role request.",
        )

    user.role_request_status = "REJECTED"
    _record_security_audit(
        db,
        request,
        actor_user_id=principal.user_id,
        actor_email=principal.email,
        action="role_request_rejected",
        target_record=f"user:{user.email}",
        result="rejected",
        detail=f"Rejected {user.requested_role} request",
    )
    db.commit()
    return _to_admin_user_out(db, user)


@router.patch(
    "/users/{user_id}/status",
    response_model=AdminUserOut,
    summary="Activate or deactivate a user account (Admin only; cannot deactivate self or last admin)",
)
def update_user_status(
    user_id: uuid.UUID,
    payload: UpdateUserStatusRequest,
    request: Request,
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(require_permission(USERS_MANAGE)),
) -> AdminUserOut:
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found.")

    if principal.user_id is not None and user.id == principal.user_id and not payload.is_active:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Administrators cannot deactivate their own account.",
        )

    roles = _user_role_names(db, user.id)
    if (
        not payload.is_active
        and "admin" in roles
        and _active_admin_count(db, exclude_user_id=user.id) == 0
    ):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot deactivate the last active administrator.",
        )

    user.is_active = payload.is_active
    if not payload.is_active:
        now = datetime.now(timezone.utc)
        sessions = db.execute(
            select(UserSession).where(
                UserSession.user_id == user.id, UserSession.revoked_at.is_(None)
            )
        ).scalars().all()
        for s in sessions:
            s.revoked_at = now
    _record_security_audit(
        db,
        request,
        actor_user_id=principal.user_id,
        actor_email=principal.email,
        action="user_status_changed",
        target_record=f"user:{user.email}",
        result="success",
        detail=f"is_active={payload.is_active}",
    )
    db.commit()
    return _to_admin_user_out(db, user)
