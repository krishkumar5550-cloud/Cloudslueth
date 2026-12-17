from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Permission, Role, RolePermission

# Centrally defined RBAC permissions
DASHBOARD_READ = "dashboard:read"
DETECTION_RUN = "detection:run"
INVESTIGATION_RUN = "investigation:run"
REMEDIATION_PROPOSE = "remediation:propose"
REMEDIATION_APPROVE = "remediation:approve"
REMEDIATION_EXECUTE = "remediation:execute"
USERS_MANAGE = "users:manage"
AUDIT_READ = "audit:read"

ALL_PERMISSIONS: dict[str, str] = {
    DASHBOARD_READ: "Read dashboard telemetry, incidents, investigations, costs, and deployments",
    DETECTION_RUN: "Trigger statistical anomaly detection runs and manage permitted datasets",
    INVESTIGATION_RUN: "Trigger AI incident investigations",
    REMEDIATION_PROPOSE: "Create remediation proposals from completed investigations",
    REMEDIATION_APPROVE: "Approve or reject pending remediation proposals",
    REMEDIATION_EXECUTE: "Execute approved remediation actions on the local simulator",
    USERS_MANAGE: "Manage users, roles, role requests, and account activation",
    AUDIT_READ: "View security and role-change audit logs",
}

ROLE_PERMISSIONS: dict[str, tuple[str, ...]] = {
    "viewer": (DASHBOARD_READ,),
    "operator": (
        DASHBOARD_READ,
        DETECTION_RUN,
        INVESTIGATION_RUN,
        REMEDIATION_PROPOSE,
        REMEDIATION_EXECUTE,
    ),
    "admin": tuple(ALL_PERMISSIONS.keys()),
}

ROLE_DESCRIPTIONS: dict[str, str] = {
    "viewer": "Read-only access to dashboards, datasets, incidents, investigations, and costs.",
    "operator": "Upload datasets, run detection & AI investigations, and propose/execute approved remediations.",
    "admin": "Full platform access including user management, role approvals, remediation approval, and audit logs.",
}


def ensure_rbac_seeded(session: Session) -> dict[str, Role]:
    """Idempotently seed and synchronize roles, permissions, and role-permission mappings."""
    existing_perms = {
        p.name: p for p in session.execute(select(Permission)).scalars().all()
    }
    for perm_name, desc in ALL_PERMISSIONS.items():
        if perm_name not in existing_perms:
            p = Permission(name=perm_name, description=desc)
            session.add(p)
            session.flush()
            existing_perms[perm_name] = p

    existing_roles = {r.name: r for r in session.execute(select(Role)).scalars().all()}
    for role_name, desc in ROLE_DESCRIPTIONS.items():
        if role_name not in existing_roles:
            r = Role(name=role_name, description=desc)
            session.add(r)
            session.flush()
            existing_roles[role_name] = r

    existing_links = {
        (rp.role_id, rp.permission_id): rp
        for rp in session.execute(select(RolePermission)).scalars().all()
    }
    desired_links: set[tuple[int, int]] = set()
    for role_name, perm_names in ROLE_PERMISSIONS.items():
        role = existing_roles[role_name]
        for perm_name in perm_names:
            perm = existing_perms[perm_name]
            pair = (role.id, perm.id)
            desired_links.add(pair)
            if pair not in existing_links:
                rp = RolePermission(role_id=role.id, permission_id=perm.id)
                session.add(rp)
                existing_links[pair] = rp

    # Remove stale role-permission grants (e.g., operator remediation:approve)
    for pair, rp in existing_links.items():
        if pair not in desired_links:
            session.delete(rp)

    session.commit()
    return existing_roles
