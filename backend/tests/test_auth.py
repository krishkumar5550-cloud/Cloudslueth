from __future__ import annotations

import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

import app as _backend_app
from app.api.routes.auth import email_action_rate_limiter
from app.core.config import Settings, get_settings
from app.core.permissions import ALL_PERMISSIONS, ensure_rbac_seeded
from app.core.security import hash_password, login_rate_limiter
from app.db.base import Base
from app.db.models import (
    AuthToken,
    DetectedIncident,
    RemediationAuditLog,
    Role,
    RoleAuditLog,
    User,
    UserRole,
    UserSession,
)
from app.db.session import get_db
from app.detection.engine import AnomalyDetectionEngine
from app.investigation.llm_client import LLMTurnResult, ToolCallRequest
from app.investigation.orchestrator import InvestigationOrchestrator
from app.main import create_app
from app.remediation.proposal_engine import create_proposal_from_investigation

SIMULATOR_DIR = Path(__file__).resolve().parents[2] / "simulator"
_sim_app_dir = str(SIMULATOR_DIR / "app")
if _sim_app_dir not in _backend_app.__path__:
    _backend_app.__path__.append(_sim_app_dir)

from app.config import IncidentConfig, ScenarioType, SimulationConfig  # noqa: E402
from app.generator import generate_dataset, persist_dataset  # noqa: E402


def _make_session_factory():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )
    Base.metadata.create_all(engine)
    return sessionmaker(
        bind=engine, autoflush=False, autocommit=False, expire_on_commit=False
    )


def _seed_users(session: Session) -> dict[str, User]:
    roles = ensure_rbac_seeded(session)
    users = {}
    for role_name, email in (
        ("admin", "admin@cloudsleuth.local"),
        ("operator", "operator@cloudsleuth.local"),
        ("viewer", "viewer@cloudsleuth.local"),
    ):
        u = User(
            email=email,
            full_name=f"{role_name.title()} User",
            password_hash=hash_password("StrongPass!123"),
            is_active=True,
            is_verified=True,
            verified_at=datetime.now(timezone.utc),
        )
        session.add(u)
        session.flush()
        session.add(UserRole(user_id=u.id, role_id=roles[role_name].id))
        users[role_name] = u
    session.commit()
    return users


def _make_test_app(SessionLocal):
    app = create_app()
    auth_settings = Settings(
        DATABASE_URL="sqlite:///:memory:",
        ENVIRONMENT="development",
        AUTH_ENFORCE=True,
        AUTH_REGISTRATION_ENABLED=True,
        AUTH_RATE_LIMIT_MAX_ATTEMPTS=3,
        AUTH_RATE_LIMIT_WINDOW_SECONDS=60,
    )

    def _override_db():
        with SessionLocal() as s:
            yield s

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_settings] = lambda: auth_settings
    return app


def test_registration_login_logout_and_session_invalidation() -> None:
    login_rate_limiter.clear_all()
    email_action_rate_limiter.clear_all()
    SL = _make_session_factory()
    app = _make_test_app(SL)

    with TestClient(app) as client:
        # 1. Weak password rejected
        weak = client.post(
            "/api/v1/auth/register",
            json={"email": "new@cloudsleuth.local", "full_name": "New", "password": "short"},
        )
        assert weak.status_code == 422

        # 2. Valid registration defaults to viewer role and unverified state
        reg = client.post(
            "/api/v1/auth/register",
            json={
                "email": "new@cloudsleuth.local",
                "full_name": "New Viewer",
                "password": "ValidPassword!99",
                "confirm_password": "ValidPassword!99",
            },
        )
        assert reg.status_code == 201
        reg_data = reg.json()
        assert reg_data["roles"] == ["viewer"]
        assert reg_data["is_verified"] is False
        assert reg_data["dev_verification_url"]

        # Verify password is not stored in plaintext
        with SL() as s:
            db_user = s.execute(select(User).where(User.email == "new@cloudsleuth.local")).scalars().one()
            assert db_user.password_hash != "ValidPassword!99"
            assert db_user.password_hash.startswith("$argon2id$")

        # 2b. Unverified login is rejected with 403
        unverified_login = client.post(
            "/api/v1/auth/login",
            json={"email": "new@cloudsleuth.local", "password": "ValidPassword!99"},
        )
        assert unverified_login.status_code == 403

        # 2c. Verify email using the issued verification token
        token = reg_data["dev_verification_url"].split("token=")[-1]
        verify_resp = client.post("/api/v1/auth/verify-email", json={"token": token})
        assert verify_resp.status_code == 200
        assert verify_resp.json()["status"] == "verified"

        # 3. Valid login issues HttpOnly session + CSRF cookie
        login_resp = client.post(
            "/api/v1/auth/login",
            json={"email": "new@cloudsleuth.local", "password": "ValidPassword!99"},
        )
        assert login_resp.status_code == 200
        csrf1 = login_resp.json()["csrf_token"]
        sess1 = client.cookies.get("cloudsleuth_session")
        assert sess1 is not None

        # 4. Session fixation protection: second login creates a distinct session token
        login_resp2 = client.post(
            "/api/v1/auth/login",
            json={"email": "new@cloudsleuth.local", "password": "ValidPassword!99"},
        )
        assert login_resp2.status_code == 200
        sess2 = client.cookies.get("cloudsleuth_session")
        csrf2 = login_resp2.json()["csrf_token"]
        assert sess2 != sess1
        assert csrf2 != csrf1

        # 5. /me works while authenticated
        assert client.get("/api/v1/auth/me").status_code == 200

        # 6. Logout without CSRF token blocked (403)
        assert client.post("/api/v1/auth/logout").status_code == 403

        # 7. Logout with CSRF token revokes session
        assert (
            client.post("/api/v1/auth/logout", headers={"X-CSRF-Token": csrf2}).status_code
            == 200
        )

        # 8. Replaying old session cookie after logout fails (401)
        client.cookies.set("cloudsleuth_session", sess2)
        assert client.get("/api/v1/auth/me").status_code == 401


def test_invalid_login_generic_error_rate_limit_and_expired_session() -> None:
    login_rate_limiter.clear_all()
    SL = _make_session_factory()
    with SL() as s:
        users = _seed_users(s)
        viewer_id = users["viewer"].id

    app = _make_test_app(SL)
    with TestClient(app) as client:
        # Nonexistent account vs wrong password return identical generic message
        r1 = client.post(
            "/api/v1/auth/login",
            json={"email": "ghost@cloudsleuth.local", "password": "WrongPassword!1"},
        )
        r2 = client.post(
            "/api/v1/auth/login",
            json={"email": "viewer@cloudsleuth.local", "password": "WrongPassword!1"},
        )
        assert r1.status_code == 401 and r2.status_code == 401
        assert r1.json()["error"]["message"] == r2.json()["error"]["message"] == "Invalid email or password."

        # Exceed rate limit (max 3 attempts) -> 429
        client.post(
            "/api/v1/auth/login",
            json={"email": "viewer@cloudsleuth.local", "password": "WrongPassword!1"},
        )
        client.post(
            "/api/v1/auth/login",
            json={"email": "viewer@cloudsleuth.local", "password": "WrongPassword!1"},
        )
        r_limited = client.post(
            "/api/v1/auth/login",
            json={"email": "viewer@cloudsleuth.local", "password": "StrongPass!123"},
        )
        assert r_limited.status_code == 429

        # Expired session rejected with 401
        login_rate_limiter.clear_all()
        ok = client.post(
            "/api/v1/auth/login",
            json={"email": "viewer@cloudsleuth.local", "password": "StrongPass!123"},
        )
        assert ok.status_code == 200

        with SL() as s:
            sess = s.execute(
                select(UserSession).where(UserSession.user_id == viewer_id)
            ).scalars().first()
            assert sess is not None
            sess.expires_at = datetime.now(timezone.utc) - timedelta(minutes=5)
            s.commit()

        assert client.get("/api/v1/auth/me").status_code == 401


def test_rbac_viewer_operator_admin_and_remediation_permissions() -> None:
    login_rate_limiter.clear_all()
    SL = _make_session_factory()

    class _MockLLM:
        step = 0
        provider_name = "mock"
        model_name = "mock"

        def complete_turn(self, messages, tools):
            if self.step == 0:
                self.step += 1
                ctx = __import__("json").loads(messages[1]["content"])
                args = {
                    "simulation_run_id": ctx["simulation_run_id"],
                    "service_name": ctx["affected_service"],
                    "start_time": ctx["suggested_query_window_start"],
                    "end_time": ctx["suggested_query_window_end"],
                }
                return LLMTurnResult([ToolCallRequest("c1", "metrics_and_cost_analyzer", args)])
            refs = []
            for m in messages:
                if m.get("role") == "tool":
                    refs.extend(__import__("json").loads(m["content"]).get("evidence_refs", []))
            return LLMTurnResult(
                [],
                __import__("json").dumps(
                    {
                        "observed_anomaly": "Cache miss spike",
                        "historical_baseline": "92%",
                        "likely_root_cause": "Cache configuration disabled.",
                        "insufficient_evidence": False,
                        "conflicts_detected": False,
                        "facts": [{"statement": "FACT: Cache hit dropped.", "evidence_source_ids": refs[:1]}],
                        "hypotheses": [
                            {
                                "statement": "HYPOTHESIS: Cache disabled.",
                                "kind": "primary",
                                "is_supported": True,
                                "supporting_source_ids": refs[:1],
                            }
                        ],
                        "alternative_explanations": ["Redis flush."],
                        "recommended_next_step": "Restore cache.",
                        "evidence_source_ids": refs,
                    }
                ),
            )

    with SL() as s:
        users = _seed_users(s)
        ds = generate_dataset(
            SimulationConfig(
                name="rbac-sim",
                seed=42,
                days=4,
                incidents=(IncidentConfig(ScenarioType.MISSING_CACHE_CONFIG, 36.0, 10.0),),
            )
        )
        run_id = persist_dataset(s, ds)
        AnomalyDetectionEngine().run(s, run_id)
        inc = s.execute(
            select(DetectedIncident).where(DetectedIncident.simulation_run_id == run_id)
        ).scalars().first()
        assert inc is not None
        inv = InvestigationOrchestrator(llm_provider=_MockLLM()).investigate_incident(s, inc.id)
        proposal = create_proposal_from_investigation(s, inv.id)
        proposal_id = proposal.id
        viewer_id = users["viewer"].id

    app = _make_test_app(SL)

    # 1. Unauthenticated requests rejected (401)
    with TestClient(app) as anon:
        assert anon.get("/api/v1/incidents").status_code == 401
        assert anon.get("/api/v1/telemetry/overview").status_code == 401
        assert anon.post(f"/api/v1/remediation/proposals/{proposal_id}/approve", json={}).status_code == 401

    # 2. Viewer: can read dashboards/proposals, CANNOT approve/execute/investigate/admin (403)
    with TestClient(app) as viewer_client:
        login = viewer_client.post(
            "/api/v1/auth/login",
            json={"email": "viewer@cloudsleuth.local", "password": "StrongPass!123"},
        )
        v_csrf = {"X-CSRF-Token": login.json()["csrf_token"]}
        assert viewer_client.get("/api/v1/telemetry/overview").status_code == 200
        assert viewer_client.get("/api/v1/remediation/proposals").status_code == 200
        assert (
            viewer_client.post(
                f"/api/v1/remediation/proposals/{proposal_id}/approve",
                headers=v_csrf,
                json={},
            ).status_code
            == 403
        )
        assert (
            viewer_client.post(
                f"/api/v1/remediation/proposals/{proposal_id}/execute",
                headers=v_csrf,
                json={},
            ).status_code
            == 403
        )
        assert viewer_client.get("/api/v1/auth/users").status_code == 403

    # 3. Operator: CANNOT access admin endpoints (403), CANNOT approve remediation (403), CAN propose/execute
    with TestClient(app) as op_client:
        login = op_client.post(
            "/api/v1/auth/login",
            json={"email": "operator@cloudsleuth.local", "password": "StrongPass!123"},
        )
        op_csrf = {"X-CSRF-Token": login.json()["csrf_token"]}
        assert op_client.get("/api/v1/auth/users").status_code == 403
        assert op_client.get("/api/v1/auth/security-audit").status_code == 403

        # Missing CSRF token -> 403
        assert (
            op_client.post(
                f"/api/v1/remediation/proposals/{proposal_id}/approve",
                json={},
            ).status_code
            == 403
        )

        # Operator CANNOT approve remediation proposal (Admin only) -> 403
        assert (
            op_client.post(
                f"/api/v1/remediation/proposals/{proposal_id}/approve",
                headers=op_csrf,
                json={},
            ).status_code
            == 403
        )

    # 4. Admin: CAN list users, approve remediation, promote viewer -> operator, and deactivate account
    with TestClient(app) as admin_client:
        login = admin_client.post(
            "/api/v1/auth/login",
            json={"email": "admin@cloudsleuth.local", "password": "StrongPass!123"},
        )
        adm_csrf = {"X-CSRF-Token": login.json()["csrf_token"]}

        app_resp = admin_client.post(
            f"/api/v1/remediation/proposals/{proposal_id}/approve",
            headers=adm_csrf,
            json={},
        )
        assert app_resp.status_code == 200
        assert "admin@cloudsleuth.local" in app_resp.json()["approved_by"]

        # Operator CAN execute the Admin-approved proposal
        with TestClient(app) as op_exec:
            op_login = op_exec.post(
                "/api/v1/auth/login",
                json={"email": "operator@cloudsleuth.local", "password": "StrongPass!123"},
            )
            op_exec_csrf = {"X-CSRF-Token": op_login.json()["csrf_token"]}
            exe_resp = op_exec.post(
                f"/api/v1/remediation/proposals/{proposal_id}/execute",
                headers=op_exec_csrf,
                json={},
            )
            assert exe_resp.status_code == 200
            assert exe_resp.json()["status"] == "succeeded"

        users_resp = admin_client.get("/api/v1/auth/users")
        assert users_resp.status_code == 200
        assert len(users_resp.json()) == 3

        role_resp = admin_client.patch(
            f"/api/v1/auth/users/{viewer_id}/role",
            headers=adm_csrf,
            json={"role_name": "operator"},
        )
        assert role_resp.status_code == 200
        assert role_resp.json()["roles"] == ["operator"]

        deact = admin_client.patch(
            f"/api/v1/auth/users/{viewer_id}/status",
            headers=adm_csrf,
            json={"is_active": False},
        )
        assert deact.status_code == 200
        assert deact.json()["is_active"] is False


def test_concurrent_authenticated_requests(tmp_path: Path) -> None:
    login_rate_limiter.clear_all()
    db_file = tmp_path / "concurrent_auth.db"
    engine = create_engine(
        f"sqlite:///{db_file.as_posix()}",
        connect_args={"check_same_thread": False},
        future=True,
    )
    Base.metadata.create_all(engine)
    SL = sessionmaker(
        bind=engine, autoflush=False, autocommit=False, expire_on_commit=False
    )
    with SL() as s:
        _seed_users(s)

    app = _make_test_app(SL)
    with TestClient(app) as client:
        resp = client.post(
            "/api/v1/auth/login",
            json={"email": "operator@cloudsleuth.local", "password": "StrongPass!123"},
        )
        assert resp.status_code == 200
        cookie_val = client.cookies.get("cloudsleuth_session")
        assert cookie_val is not None

        def _hit(_):
            c = TestClient(app)
            c.cookies.set("cloudsleuth_session", cookie_val)
            return c.get("/api/v1/auth/me").status_code

        with ThreadPoolExecutor(max_workers=5) as pool:
            codes = list(pool.map(_hit, range(10)))
        assert all(c == 200 for c in codes)


def test_email_verification_resend_rate_limit_and_invalid_tokens() -> None:
    login_rate_limiter.clear_all()
    email_action_rate_limiter.clear_all()
    SL = _make_session_factory()
    app = _make_test_app(SL)

    with TestClient(app) as client:
        mismatch = client.post(
            "/api/v1/auth/register",
            json={
                "email": "mismatch@cloudsleuth.local",
                "full_name": "Mismatch User",
                "password": "ValidPassword!99",
                "confirm_password": "DifferentPassword!99",
            },
        )
        assert mismatch.status_code == 422

        reg = client.post(
            "/api/v1/auth/register",
            json={
                "email": "verify@cloudsleuth.local",
                "full_name": "Verify User",
                "password": "ValidPassword!99",
                "confirm_password": "ValidPassword!99",
            },
        )
        assert reg.status_code == 201

        dup = client.post(
            "/api/v1/auth/register",
            json={
                "email": "verify@cloudsleuth.local",
                "full_name": "Verify User",
                "password": "ValidPassword!99",
                "confirm_password": "ValidPassword!99",
            },
        )
        assert dup.status_code == 409

        # Invalid verification token -> 400
        bad_token = client.post("/api/v1/auth/verify-email", json={"token": "not-a-real-token"})
        assert bad_token.status_code == 400

        # Resend verification (3 allowed per window, 4th -> 429)
        r1 = client.post("/api/v1/auth/resend-verification", json={"email": "verify@cloudsleuth.local"})
        assert r1.status_code == 200
        assert r1.json()["dev_action_url"]
        r2 = client.post("/api/v1/auth/resend-verification", json={"email": "verify@cloudsleuth.local"})
        assert r2.status_code == 200
        r3 = client.post("/api/v1/auth/resend-verification", json={"email": "verify@cloudsleuth.local"})
        assert r3.status_code == 200
        r4 = client.post("/api/v1/auth/resend-verification", json={"email": "verify@cloudsleuth.local"})
        assert r4.status_code == 429

        # Expired token rejected
        fresh_token = r3.json()["dev_action_url"].split("token=")[-1]
        with SL() as s:
            tok = s.execute(select(AuthToken)).scalars().all()[-1]
            tok.expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
            s.commit()

        expired = client.post("/api/v1/auth/verify-email", json={"token": fresh_token})
        assert expired.status_code == 400


def test_forgot_password_reset_flow_and_session_revocation() -> None:
    login_rate_limiter.clear_all()
    email_action_rate_limiter.clear_all()
    SL = _make_session_factory()
    with SL() as s:
        _seed_users(s)

    app = _make_test_app(SL)
    with TestClient(app) as client:
        # Login first to create an active session
        login = client.post(
            "/api/v1/auth/login",
            json={"email": "viewer@cloudsleuth.local", "password": "StrongPass!123"},
        )
        assert login.status_code == 200
        old_cookie = client.cookies.get("cloudsleuth_session")
        assert old_cookie is not None

        # Unknown email returns generic 200 without leaking existence
        ghost = client.post("/api/v1/auth/forgot-password", json={"email": "missing@cloudsleuth.local"})
        assert ghost.status_code == 200
        assert ghost.json().get("dev_action_url") is None

        # Known email returns 200 with dev reset URL (SMTP unconfigured in test)
        fp = client.post("/api/v1/auth/forgot-password", json={"email": "viewer@cloudsleuth.local"})
        assert fp.status_code == 200
        reset_url = fp.json()["dev_action_url"]
        assert reset_url
        reset_token = reset_url.split("token=")[-1]

        # Mismatched confirm_password -> 422
        mismatch = client.post(
            "/api/v1/auth/reset-password",
            json={
                "token": reset_token,
                "new_password": "NewStrongPass!456",
                "confirm_password": "OtherStrongPass!456",
            },
        )
        assert mismatch.status_code == 422

        # Invalid token -> 400
        invalid = client.post(
            "/api/v1/auth/reset-password",
            json={
                "token": "invalid-reset-token",
                "new_password": "NewStrongPass!456",
                "confirm_password": "NewStrongPass!456",
            },
        )
        assert invalid.status_code == 400

        # Valid reset -> 200
        ok = client.post(
            "/api/v1/auth/reset-password",
            json={
                "token": reset_token,
                "new_password": "NewStrongPass!456",
                "confirm_password": "NewStrongPass!456",
            },
        )
        assert ok.status_code == 200

        # Replaying single-use reset token -> 400
        replay = client.post(
            "/api/v1/auth/reset-password",
            json={
                "token": reset_token,
                "new_password": "NewStrongPass!789",
                "confirm_password": "NewStrongPass!789",
            },
        )
        assert replay.status_code == 400

        # Old session was revoked
        client.cookies.set("cloudsleuth_session", old_cookie)
        assert client.get("/api/v1/auth/me").status_code == 401

        # Old password rejected, new password succeeds
        bad_login = client.post(
            "/api/v1/auth/login",
            json={"email": "viewer@cloudsleuth.local", "password": "StrongPass!123"},
        )
        assert bad_login.status_code == 401
        assert bad_login.json()["error"]["message"] == "Invalid email or password."

        good_login = client.post(
            "/api/v1/auth/login",
            json={"email": "viewer@cloudsleuth.local", "password": "NewStrongPass!456"},
        )
        assert good_login.status_code == 200

        # Rate limit on forgot-password (1st already used for viewer@cloudsleuth.local)
        assert client.post("/api/v1/auth/forgot-password", json={"email": "viewer@cloudsleuth.local"}).status_code == 200
        assert client.post("/api/v1/auth/forgot-password", json={"email": "viewer@cloudsleuth.local"}).status_code == 200
        assert client.post("/api/v1/auth/forgot-password", json={"email": "viewer@cloudsleuth.local"}).status_code == 429


def test_admin_role_audit_and_self_protection() -> None:
    login_rate_limiter.clear_all()
    email_action_rate_limiter.clear_all()
    SL = _make_session_factory()
    with SL() as s:
        users = _seed_users(s)
        admin_id = users["admin"].id
        viewer_id = users["viewer"].id

    app = _make_test_app(SL)
    with TestClient(app) as client:
        v_login = client.post(
            "/api/v1/auth/login",
            json={"email": "viewer@cloudsleuth.local", "password": "StrongPass!123"},
        )
        assert v_login.status_code == 200
        assert client.get("/api/v1/auth/role-audit").status_code == 403

        a_login = client.post(
            "/api/v1/auth/login",
            json={"email": "admin@cloudsleuth.local", "password": "StrongPass!123"},
        )
        assert a_login.status_code == 200
        csrf = {"X-CSRF-Token": a_login.json()["csrf_token"]}

        # Admin cannot change own role or deactivate own account
        self_role = client.patch(
            f"/api/v1/auth/users/{admin_id}/role",
            headers=csrf,
            json={"role_name": "viewer"},
        )
        assert self_role.status_code == 400

        self_deact = client.patch(
            f"/api/v1/auth/users/{admin_id}/status",
            headers=csrf,
            json={"is_active": False},
        )
        assert self_deact.status_code == 400

        # Promote viewer -> operator, then demote operator -> viewer
        r_promote = client.patch(
            f"/api/v1/auth/users/{viewer_id}/role",
            headers=csrf,
            json={"role_name": "operator"},
        )
        assert r_promote.status_code == 200
        r_demote = client.patch(
            f"/api/v1/auth/users/{viewer_id}/role",
            headers=csrf,
            json={"role_name": "viewer"},
        )
        assert r_demote.status_code == 200

        audit = client.get("/api/v1/auth/role-audit")
        assert audit.status_code == 200
        entries = audit.json()
        assert len(entries) == 2
        assert entries[0]["old_role"] == "operator"
        assert entries[0]["new_role"] == "viewer"
        assert entries[1]["old_role"] == "viewer"
        assert entries[1]["new_role"] == "operator"
        assert entries[0]["actor_email"] == "admin@cloudsleuth.local"


def test_password_length_boundaries_requested_roles_and_last_admin_protection() -> None:
    login_rate_limiter.clear_all()
    email_action_rate_limiter.clear_all()
    SL = _make_session_factory()
    with SL() as s:
        _seed_users(s)

    app = _make_test_app(SL)
    with TestClient(app) as client:
        # 1. Password length boundaries: 7 rejected, 8 accepted, 20 accepted, 21 rejected
        r7 = client.post(
            "/api/v1/auth/register",
            json={
                "email": "pw7@cloudsleuth.local",
                "full_name": "PW 7",
                "password": "a" * 7,
                "confirm_password": "a" * 7,
            },
        )
        assert r7.status_code == 422

        r21 = client.post(
            "/api/v1/auth/register",
            json={
                "email": "pw21@cloudsleuth.local",
                "full_name": "PW 21",
                "password": "a" * 21,
                "confirm_password": "a" * 21,
            },
        )
        assert r21.status_code == 422

        r8 = client.post(
            "/api/v1/auth/register",
            json={
                "email": "pw8@cloudsleuth.local",
                "full_name": "PW 8",
                "password": "pass1234",
                "confirm_password": "pass1234",
                "requested_role": "OPERATOR",
            },
        )
        assert r8.status_code == 201
        d8 = r8.json()
        assert d8["roles"] == ["viewer"]
        assert d8["assigned_role"] == "viewer"
        assert d8["requested_role"] == "operator"
        assert d8["role_request_status"] == "PENDING"

        r20 = client.post(
            "/api/v1/auth/register",
            json={
                "email": "pw20@cloudsleuth.local",
                "full_name": "PW 20",
                "password": "b" * 20,
                "confirm_password": "b" * 20,
                "requested_role": "ADMIN",
            },
        )
        assert r20.status_code == 201
        d20 = r20.json()
        assert d20["roles"] == ["viewer"]
        assert d20["assigned_role"] == "viewer"
        assert d20["requested_role"] == "admin"
        assert d20["role_request_status"] == "PENDING"

        # 2. Admin approves pw8's OPERATOR request and rejects pw20's ADMIN request
        a_login = client.post(
            "/api/v1/auth/login",
            json={"email": "admin@cloudsleuth.local", "password": "StrongPass!123"},
        )
        assert a_login.status_code == 200
        csrf = {"X-CSRF-Token": a_login.json()["csrf_token"]}

        app_op = client.post(
            f"/api/v1/auth/users/{d8['user_id']}/role-request/approve",
            headers=csrf,
            json={},
        )
        assert app_op.status_code == 200
        assert app_op.json()["assigned_role"] == "operator"
        assert app_op.json()["role_request_status"] == "APPROVED"

        rej_adm = client.post(
            f"/api/v1/auth/users/{d20['user_id']}/role-request/reject",
            headers=csrf,
            json={},
        )
        assert rej_adm.status_code == 200
        assert rej_adm.json()["assigned_role"] == "viewer"
        assert rej_adm.json()["role_request_status"] == "REJECTED"

        # Unverified user cannot be promoted directly to admin
        unver_adm = client.patch(
            f"/api/v1/auth/users/{d20['user_id']}/role",
            headers=csrf,
            json={"role_name": "admin"},
        )
        assert unver_adm.status_code == 400

        # Security audit log records registration, role requests, approval, rejection, login
        sec_audit = client.get("/api/v1/auth/security-audit")
        assert sec_audit.status_code == 200
        actions = {e["action"] for e in sec_audit.json()}
        assert "user_registered" in actions
        assert "role_request_created" in actions
        assert "role_request_approved" in actions
        assert "role_request_rejected" in actions
        assert "login_succeeded" in actions


def test_smtp_resend_alias_and_ssl_port_465(monkeypatch) -> None:
    import smtplib
    from app.core.email import send_auth_email

    called: dict[str, object] = {}

    class _FakeSMTPSSL:
        def __init__(self, host: str, port: int, timeout: int = 15) -> None:
            called["host"] = host
            called["port"] = port
            called["ssl"] = True

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def login(self, user: str, password: str) -> None:
            called["user"] = user
            called["password"] = password

        def send_message(self, msg) -> None:
            called["from"] = msg["From"]
            called["to"] = msg["To"]

    monkeypatch.setattr(smtplib, "SMTP_SSL", _FakeSMTPSSL)
    s = Settings(
        DATABASE_URL="sqlite:///:memory:",
        SMTP_HOST="smtp.resend.com",
        SMTP_PORT=465,
        SMTP_USER="resend",
        SMTP_PASS="re_test_key_123",
    )
    res = send_auth_email("delivered@resend.dev", "Subject", "Body", s)
    assert res.sent is True
    assert res.provider == "smtp"
    assert called["ssl"] is True
    assert called["port"] == 465
    assert called["user"] == "resend"
    assert called["from"] == "onboarding@resend.dev"



