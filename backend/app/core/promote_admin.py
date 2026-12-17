from __future__ import annotations

import argparse
import sys

from sqlalchemy import delete, func, select

from app.core.permissions import ensure_rbac_seeded
from app.db.models import Role, RoleAuditLog, SecurityAuditLog, User, UserRole
from app.db.session import get_session_factory


def promote_user_to_admin(email: str, *, allow_additional: bool = False) -> None:
    normalized = email.strip().lower()
    with get_session_factory()() as db:
        roles = ensure_rbac_seeded(db)
        admin_role = roles["admin"]

        if not allow_additional:
            existing_admin_count = db.scalar(
                select(func.count(User.id))
                .join(UserRole, UserRole.user_id == User.id)
                .where(UserRole.role_id == admin_role.id, User.is_active.is_(True))
            ) or 0
            if existing_admin_count > 0:
                raise ValueError(
                    "First-admin bootstrap is disabled because an active administrator already exists."
                )

        user = db.execute(select(User).where(User.email == normalized)).scalars().first()
        if user is None:
            raise ValueError(f"User '{normalized}' not found.")
        if not user.is_verified:
            raise ValueError(
                f"User '{normalized}' must verify their email before being promoted to admin."
            )
        if not user.is_active:
            raise ValueError(f"User '{normalized}' is inactive.")

        old_roles = [
            r.name
            for r in db.execute(
                select(Role).join(UserRole, UserRole.role_id == Role.id).where(UserRole.user_id == user.id)
            ).scalars().all()
        ]
        old_role_str = ",".join(old_roles) if old_roles else "none"

        db.execute(delete(UserRole).where(UserRole.user_id == user.id))
        db.add(UserRole(user_id=user.id, role_id=admin_role.id))
        if user.requested_role == "admin":
            user.role_request_status = "APPROVED"
        db.add(
            RoleAuditLog(
                actor_user_id=None,
                actor_email="system-bootstrap",
                target_user_id=user.id,
                target_email=user.email,
                old_role=old_role_str,
                new_role="admin",
            )
        )
        db.add(
            SecurityAuditLog(
                actor_user_id=None,
                actor_email="system-bootstrap",
                action="admin_bootstrap",
                target_record=f"user:{user.email}",
                result="success",
                detail=f"Promoted verified user from {old_role_str} to admin.",
            )
        )
        db.commit()
        print(f"Promoted '{normalized}' to 'admin' role.")


def main() -> int:
    parser = argparse.ArgumentParser(
        description="One-time first-admin bootstrap for a verified CloudSleuth user."
    )
    parser.add_argument("--email", required=True, help="Email address of existing verified user")
    parser.add_argument(
        "--allow-additional",
        action="store_true",
        help="Allow promoting another admin even if an active admin already exists.",
    )
    args = parser.parse_args()
    try:
        promote_user_to_admin(args.email, allow_additional=args.allow_additional)
        return 0
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
