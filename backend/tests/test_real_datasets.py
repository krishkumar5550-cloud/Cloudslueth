from __future__ import annotations

import gzip
import io
import json
import time
import uuid

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.core.config import Settings, get_settings
from app.db.base import Base
from app.db.models import (
    ApiRequestLog,
    CloudCostRecord,
    DeploymentRecord,
    GroundTruthIncident,
    ImportedDataset,
    InfrastructureMetric,
    SimulationRun,
)
from app.db.session import get_db
from app.detection.config import DetectionConfig
from app.detection.engine import AnomalyDetectionEngine
from app.investigation.llm_client import LLMTurnResult, ToolCallRequest
from app.investigation.orchestrator import InvestigationOrchestrator
from app.main import api_rate_limiter, create_app


def _make_client(tmp_path):
    db_path = tmp_path / "real_ds.db"
    engine = create_engine(
        f"sqlite:///{db_path}",
        connect_args={"check_same_thread": False},
        future=True,
    )
    Base.metadata.create_all(engine)
    SessionLocal = sessionmaker(
        bind=engine, autocommit=False, autoflush=False, expire_on_commit=False
    )

    api_rate_limiter.clear_all()
    app = create_app()
    settings = Settings(
        DATABASE_URL=f"sqlite:///{db_path}",
        ENVIRONMENT="test",
        AUTH_ENFORCE=False,
        API_RATE_LIMIT_PER_MINUTE=5000,
    )
    app.dependency_overrides[get_settings] = lambda: settings

    def _override_db():
        with SessionLocal() as s:
            yield s

    app.dependency_overrides[get_db] = _override_db
    return app, SessionLocal, engine


def test_alibaba_ms_resource_import_detection_dashboard_and_investigation(tmp_path) -> None:
    app, SessionLocal, engine = _make_client(tmp_path)

    # Build 30 hours of 5-minute Alibaba MSResource CSV with a real CPU spike in final 3 hours
    lines = ["timestamp,msname,msinstanceid,nodeid,cpu_utilization,memory_utilization"]
    for i in range(360):
        ts_ms = i * 300_000
        cpu = 0.22 if i < 324 else 0.94  # 22% baseline -> 94% spike
        mem = 0.41 if i < 324 else 0.44
        lines.append(f"{ts_ms},MS_101,inst_a,node_1,{cpu},{mem}")
        # Duplicate row to test deduplication
        if i == 10:
            lines.append(f"{ts_ms},MS_101,inst_a,node_1,{cpu},{mem}")
        # Malformed row to test skipping
        if i == 11:
            lines.append("bad_ts,MS_101,inst_a,node_1,0.2,0.4")
    csv_bytes = "\n".join(lines).encode("utf-8")

    try:
        with TestClient(app) as client:
            resp = client.post(
                "/api/v1/datasets/import",
                data={
                    "name": "alibaba-ms-2021-test",
                    "dataset_format": "auto",
                    "bucket_minutes": "5",
                },
                files={"file": ("MSResource_0.csv", io.BytesIO(csv_bytes), "text/csv")},
            )
            assert resp.status_code == 201, resp.text
            body = resp.json()
            assert body["dataset_format"] == "alibaba_ms_resource"
            assert body["source_provider"] == "Alibaba Cluster Trace Microservices v2021"
            assert body["status"] == "completed"
            assert body["rows_imported"] == 360
            assert body["rows_skipped"] == 2  # 1 duplicate + 1 malformed ts

            run_id = body["simulation_run_id"]

            # Runs list marks it as real_public
            runs = client.get("/api/v1/telemetry/runs").json()
            assert runs[0]["data_source_type"] == "real_public"

            # Overview dashboard loads real CPU/memory and zero fabricated costs
            ov = client.get(f"/api/v1/telemetry/overview?simulation_run_id={run_id}")
            assert ov.status_code == 200
            assert ov.json()["total_cost_usd"] == 0.0
            assert len(ov.json()["service_health"]) == 1

            # Detection engine identifies the 94% CPU anomaly on MS_101
            with SessionLocal() as db:
                assert db.execute(select(GroundTruthIncident)).scalars().all() == []
                assert db.execute(select(CloudCostRecord)).scalars().all() == []
                assert db.execute(select(DeploymentRecord)).scalars().all() == []

                det = AnomalyDetectionEngine(DetectionConfig(replace_existing=True)).run(
                    db, uuid.UUID(run_id)
                )
                assert det.incidents_detected == 1

                # Investigation only cites real imported metrics (no logs/deployments exist)
                from app.db.models import DetectedIncident

                inc = db.execute(
                    select(DetectedIncident).where(
                        DetectedIncident.simulation_run_id == uuid.UUID(run_id)
                    )
                ).scalars().first()
                assert inc is not None

                class _TraceLLM:
                    provider_name = "test"
                    model_name = "test-model"
                    turn = 0

                    def complete_turn(self, messages, tools):
                        self.turn += 1
                        if self.turn == 1:
                            args = {
                                "simulation_run_id": run_id,
                                "service_name": "MS_101",
                                "start_time": inc.start_time.isoformat(),
                                "end_time": inc.end_time.isoformat(),
                            }
                            return LLMTurnResult(
                                tool_calls=[
                                    ToolCallRequest("1", "metrics_and_cost_analyzer", args),
                                    ToolCallRequest("2", "log_analyzer", args),
                                    ToolCallRequest("3", "deployment_and_commit_analyzer", args),
                                ]
                            )
                        tool_msgs = [m for m in messages if m.get("role") == "tool"]
                        refs = []
                        for tm in tool_msgs:
                            parsed = json.loads(tm["content"])
                            for ev in parsed.get("evidence", [])[:2]:
                                refs.append(ev["source_ref"])
                        return LLMTurnResult(
                            tool_calls=[],
                            final_content=json.dumps(
                                {
                                    "affected_service": "MS_101",
                                    "observed_anomaly": "CPU reached 94% vs 22% baseline.",
                                    "historical_baseline": "22% median CPU utilization.",
                                    "likely_root_cause": "Insufficient evidence to determine the root cause.",
                                    "facts": [
                                        {
                                            "statement": "CPU utilization spiked to 94% on MS_101.",
                                            "source_refs": refs,
                                        }
                                    ],
                                    "hypotheses": [],
                                    "alternative_explanations": [
                                        "No application logs or deployment records are present in MSResource trace."
                                    ],
                                    "recommended_next_step": "Correlate with MSCallGraph trace if available.",
                                    "insufficient_evidence": True,
                                }
                            ),
                        )

                inv = InvestigationOrchestrator(llm_provider=_TraceLLM()).investigate_incident(
                    db, inc.id
                )
                assert inv.status == "insufficient_evidence"
    finally:
        engine.dispose()


def test_alibaba_callgraph_azure_and_invalid_files(tmp_path) -> None:
    app, SessionLocal, engine = _make_client(tmp_path)
    try:
        with TestClient(app) as client:
            # 1. Invalid extension (.parquet without pyarrow / .txt)
            bad_ext = client.post(
                "/api/v1/datasets/import",
                data={"name": "bad-ext"},
                files={"file": ("trace.txt", io.BytesIO(b"a,b\n1,2\n"), "text/plain")},
            )
            assert bad_ext.status_code == 422

            # 2. Missing required columns
            missing_col = client.post(
                "/api/v1/datasets/import",
                data={"name": "missing-col", "dataset_format": "alibaba_ms_resource"},
                files={"file": ("bad.csv", io.BytesIO(b"timestamp,msname\n1000,MS_1\n"), "text/csv")},
            )
            assert missing_col.status_code == 422

            # 3. Alibaba MSCallGraph with negative server-side rt
            cg_csv = (
                "timestamp,traceid,rpcid,um,rpctype,dm,interface,rt\n"
                "1609459200000,tr-001,0.1,api-gw,rpc,orders-svc,/create,-45.2\n"
                "1609459200000,tr-001,0.1,api-gw,rpc,orders-svc,/create,-45.2\n"
            ).encode("utf-8")
            cg_resp = client.post(
                "/api/v1/datasets/import",
                data={"name": "cg-test"},
                files={"file": ("MSCallGraph_0.csv", io.BytesIO(cg_csv), "text/csv")},
            )
            assert cg_resp.status_code == 201, cg_resp.text
            assert cg_resp.json()["dataset_format"] == "alibaba_ms_callgraph"
            assert cg_resp.json()["rows_imported"] == 1
            assert cg_resp.json()["rows_skipped"] == 1

            # 4. Azure Public Dataset VM CPU
            az_csv = (
                "timestamp,vmid,min_cpu,max_cpu,avg_cpu\n"
                "0,vm-alpha,10.0,30.0,20.5\n"
                "300,vm-alpha,12.0,32.0,22.0\n"
            ).encode("utf-8")
            az_resp = client.post(
                "/api/v1/datasets/import",
                data={"name": "azure-vm-test"},
                files={"file": ("vm_cpu.csv", io.BytesIO(az_csv), "text/csv")},
            )
            assert az_resp.status_code == 201, az_resp.text
            assert az_resp.json()["dataset_format"] == "azure_vm_cpu"
            assert az_resp.json()["source_provider"] == "Microsoft Azure Public Dataset"

            # Verify Failed status persisted for missing_col
            ds_list = client.get("/api/v1/datasets").json()
            assert any(d["status"] == "failed" for d in ds_list)
            assert any(d["status"] == "completed" for d in ds_list)
    finally:
        engine.dispose()


def test_large_gzipped_streaming_sampling_and_filtering(tmp_path) -> None:
    app, SessionLocal, engine = _make_client(tmp_path)

    # Generate 25,000 rows in a gzipped CSV stream
    buf = io.BytesIO()
    with gzip.GzipFile(fileobj=buf, mode="wb") as gz:
        gz.write(b"timestamp,msname,msinstanceid,nodeid,cpu_utilization,memory_utilization\n")
        for i in range(25_000):
            svc = "MS_TARGET" if i % 2 == 0 else "MS_OTHER"
            ts_ms = (i // 2) * 60_000
            gz.write(f"{ts_ms},{svc},inst_{i % 3},node_1,0.35,0.50\n".encode("utf-8"))
    gz_bytes = buf.getvalue()

    try:
        with TestClient(app) as client:
            t0 = time.perf_counter()
            resp = client.post(
                "/api/v1/datasets/import",
                data={
                    "name": "large-gz-sampled",
                    "sample_every_n": "5",
                    "max_rows": "10000",
                    "bucket_minutes": "15",
                    "service_filter": "MS_TARGET",
                },
                files={"file": ("MSResource_large.csv.gz", io.BytesIO(gz_bytes), "application/gzip")},
            )
            elapsed = time.perf_counter() - t0
            assert resp.status_code == 201, resp.text
            body = resp.json()
            assert body["rows_read"] == 10_000
            assert body["rows_imported"] > 0
            assert elapsed < 15.0
    finally:
        engine.dispose()


def test_jsonl_preview_custom_mapping_ownership_delete_and_demo_seed(tmp_path) -> None:
    from app.core.permissions import ensure_rbac_seeded
    from app.core.security import hash_password
    from app.db.models import User, UserRole

    db_path = tmp_path / "ownership.db"
    engine = create_engine(
        f"sqlite:///{db_path}",
        connect_args={"check_same_thread": False},
        future=True,
    )
    Base.metadata.create_all(engine)
    SessionLocal = sessionmaker(
        bind=engine, autocommit=False, autoflush=False, expire_on_commit=False
    )

    with SessionLocal() as db:
        roles = ensure_rbac_seeded(db)
        for email, role_name in (
            ("op1@cloudsleuth.dev", "operator"),
            ("op2@cloudsleuth.dev", "operator"),
        ):
            u = User(
                email=email,
                full_name=email,
                password_hash=hash_password("StrongPass!2026"),
                is_active=True,
                is_verified=True,
            )
            db.add(u)
            db.flush()
            db.add(UserRole(user_id=u.id, role_id=roles[role_name].id))
        db.commit()

    api_rate_limiter.clear_all()
    app = create_app()
    settings = Settings(
        DATABASE_URL=f"sqlite:///{db_path}",
        ENVIRONMENT="test",
        AUTH_ENFORCE=True,
        AUTH_COOKIE_SECURE=False,
        API_RATE_LIMIT_PER_MINUTE=5000,
    )
    app.dependency_overrides[get_settings] = lambda: settings

    def _override_db():
        with SessionLocal() as s:
            yield s

    app.dependency_overrides[get_db] = _override_db

    jsonl_bytes = "\n".join(
        [
            json.dumps(
                {
                    "ts": "2026-11-01T00:00:00Z",
                    "host": "payments-svc",
                    "cpu": 0.42,
                    "mem": 0.61,
                    "latency": 35.5,
                    "requests": 120,
                    "errors": 2,
                    "db_queries": 90,
                    "connections": 14,
                    "storage_gb": 80.5,
                }
            ),
            json.dumps(
                {
                    "ts": "2026-11-01T00:05:00Z",
                    "host": "payments-svc",
                    "cpu": 0.45,
                    "mem": 0.62,
                    "latency": 38.0,
                    "requests": 130,
                    "errors": 1,
                    "db_queries": 95,
                    "connections": 15,
                    "storage_gb": 80.6,
                }
            ),
        ]
    ).encode("utf-8")

    try:
        with TestClient(app) as client:
            # Login as op1
            l1 = client.post(
                "/api/v1/auth/login",
                json={"email": "op1@cloudsleuth.dev", "password": "StrongPass!2026"},
            )
            assert l1.status_code == 200
            csrf1 = client.cookies.get("cloudsleuth_csrf", "")
            h1 = {"X-CSRF-Token": csrf1}

            # 1. Preview JSONL
            prev = client.post(
                "/api/v1/datasets/preview",
                files={"file": ("custom.jsonl", io.BytesIO(jsonl_bytes), "application/x-ndjson")},
                headers=h1,
            )
            assert prev.status_code == 200, prev.text
            assert "host" in prev.json()["columns"]
            assert len(prev.json()["sample_rows"]) == 2

            # 2. Import JSONL with custom_mapped
            mapping = {
                "timestamp": "ts",
                "service_name": "host",
                "cpu_utilization": "cpu",
                "memory_utilization": "mem",
                "latency_ms": "latency",
                "request_count": "requests",
                "error_count": "errors",
                "db_queries": "db_queries",
                "db_connections": "connections",
                "storage_used_gb": "storage_gb",
            }
            imp = client.post(
                "/api/v1/datasets/import",
                data={
                    "name": "op1-jsonl",
                    "dataset_format": "custom_mapped",
                    "column_mapping": json.dumps(mapping),
                },
                files={"file": ("custom.jsonl", io.BytesIO(jsonl_bytes), "application/x-ndjson")},
                headers=h1,
            )
            assert imp.status_code == 201, imp.text
            ds_id = imp.json()["id"]
            assert imp.json()["dataset_format"] == "custom_mapped"

            # 3. Seed synthetic demo dataset
            demo = client.post("/api/v1/datasets/seed-demo", json={}, headers=h1)
            assert demo.status_code == 201, demo.text
            assert demo.json()["name"] == "cloudsleuth-demo-2d"

            # 4. Login as op2: cannot see op1's private dataset and cannot delete it (403)
            client.post("/api/v1/auth/logout", headers=h1)
            l2 = client.post(
                "/api/v1/auth/login",
                json={"email": "op2@cloudsleuth.dev", "password": "StrongPass!2026"},
            )
            assert l2.status_code == 200
            csrf2 = client.cookies.get("cloudsleuth_csrf", "")
            h2 = {"X-CSRF-Token": csrf2}

            op2_list = client.get("/api/v1/datasets").json()
            assert all(d["id"] != ds_id for d in op2_list)
            del_forbidden = client.delete(f"/api/v1/datasets/{ds_id}", headers=h2)
            assert del_forbidden.status_code == 403

            # 5. Login back as op1 and delete own dataset
            client.post("/api/v1/auth/logout", headers=h2)
            client.post(
                "/api/v1/auth/login",
                json={"email": "op1@cloudsleuth.dev", "password": "StrongPass!2026"},
            )
            csrf1b = client.cookies.get("cloudsleuth_csrf", "")
            del_ok = client.delete(f"/api/v1/datasets/{ds_id}", headers={"X-CSRF-Token": csrf1b})
            assert del_ok.status_code == 200
    finally:
        engine.dispose()
