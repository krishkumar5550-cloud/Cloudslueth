# CloudSleuth

**CloudSleuth** is a full-stack infrastructure incident investigation and cloud cost intelligence platform. It combines a deterministic 14-day synthetic infrastructure simulator, a causal statistical anomaly detection engine, a read-only tool-using AI incident investigator, and a human-approved safe remediation engine with a dark-mode Next.js operations console.

> **Disclaimer:** All infrastructure metrics, request logs, cloud costs, deployments, and remediation actions in CloudSleuth operate on a **local synthetic simulator**. Cost figures and projections are derived from explicit simulation pricing assumptions and do not represent real cloud provider billing or real production savings.

---

## Problem Statement

Modern cloud incidents rarely appear as a single isolated alert—a disabled cache manifests simultaneously as database CPU saturation, elevated API tail latency, and increased compute/IOPS spending. Engineers waste critical MTTR manually correlating dashboards, logs, deployments, and billing data, while unchecked autonomous AI remediation poses unacceptable production risk.

CloudSleuth demonstrates a **grounded, auditable, human-in-the-loop** architecture:
1. **Detect** anomalies statistically without an LLM (no hallucinated alerts, zero future-data leakage).
2. **Investigate** via read-only tools over real database records, separating **FACT** from **HYPOTHESIS** and scoring confidence deterministically.
3. **Remediate** only via allowlisted simulator actions after mandatory human approval, followed by independent metric recovery verification.

---

## Key Features

- **14-Day Synthetic Infrastructure Simulator**: Generates reproducible diurnal/weekend traffic, hourly cloud costs from explicit pricing assumptions, realistic unrelated commits/deployments, and 5 configurable incident scenarios (`missing_cache_config`, `excessive_retry_behavior`, `runaway_background_job`, `gradual_memory_growth`, `abnormal_incoming_traffic`) plus clean control datasets. Hidden ground-truth labels are isolated in `ground_truth_incidents`.
- **Statistical Anomaly Detection Engine**: Strictly causal rolling 24h median/MAD modified Z-score detection with metric-specific thresholds, percentage-change guards, persistence checks, multi-metric correlation, duplicate suppression, and severity classification.
- **AI Incident Investigation Engine**: Controlled tool-calling orchestrator using 3 read-only tools (`metrics_and_cost_analyzer`, `log_analyzer`, `deployment_and_commit_analyzer`), strict Pydantic output validation, verified source-ID traceability, deterministic confidence scoring, and explicit `"Insufficient evidence to determine the root cause."` handling.
- **Safe Human-Approved Remediation Engine**: Converts eligible investigations into `pending_approval` proposals, enforces backend `X-API-Key` authorization and atomic state transitions, prevents duplicate/concurrent/rejected execution, records before/after simulator state, verifies sustained post-remediation metric recovery, and maintains an immutable audit log.
- **Industrial Intelligence Frontend**: 5 connected Next.js pages (`Overview`, `Incidents`, `Cost Intelligence`, `Deployments`, `Remediation`) with interactive SVG charts, search/filtering/sorting/pagination, and explicit loading/error/empty states.

---

## Architecture

```
+-----------------------------------------------------------------------+
|                        Next.js Frontend (:3000)                       |
|  Overview  |  Incidents  |  Cost Intelligence  |  Deployments  | Rem  |
+-----------------------------------+-----------------------------------+
                                    | Typed HTTP / JSON (api-client.ts)
                                    v
+-----------------------------------------------------------------------+
|                       FastAPI Backend (:8000)                         |
|  - Detection Engine (Causal Median/MAD + Multi-Metric Correlation)    |
|  - AI Investigation Orchestrator (Read-Only Tools + Confidence Gate)  |
|  - Safe Remediation Engine (Allowlist + Approval + Recovery Verify)   |
|  - Telemetry & Cost Intelligence Read APIs                            |
+-----------------------------------+-----------------------------------+
                                    | SQLAlchemy 2.0 + Alembic
                                    v
+-----------------------------------------------------------------------+
|                     PostgreSQL 16 (or SQLite dev)                     |
|  Telemetry Tables  |  Detection  |  Investigation  |  Remediation     |
|  [Isolated Offline-Only: ground_truth_incidents]                      |
+-----------------------------------------------------------------------+
                                    ^
                                    | CLI Seeding (14-day synthetic runs)
+-----------------------------------+-----------------------------------+
|                     Infrastructure Simulator                          |
+-----------------------------------------------------------------------+
```

---

## Technology Stack

- **Frontend**: Next.js 15 (App Router), TypeScript, Tailwind CSS v4
- **Backend**: Python 3.11+, FastAPI, Uvicorn, Pydantic v2, HTTPX
- **Database & Migrations**: PostgreSQL 16 (SQLite supported for local tests), SQLAlchemy 2.0, Alembic
- **Infrastructure**: Docker Compose

---

## Folder Structure

```text
Cloudslueth/
├── AGENTS.md                  # Permanent engineering rules
├── .env.example               # Environment variable template
├── docker-compose.yml         # PostgreSQL, backend, frontend services
├── docs/architecture.md       # Phase 1 foundation architecture notes
├── backend/
│   ├── alembic/versions/      # Migrations 0001 -> 0004
│   ├── app/
│   │   ├── api/routes/        # health, detection, incidents, investigations, remediation, telemetry
│   │   ├── core/              # config, auth (X-API-Key), logging, exceptions
│   │   ├── db/models/         # telemetry, ground_truth, detection, investigation, remediation
│   │   ├── detection/         # causal MAD stats, correlation engine, benchmark, evaluation
│   │   ├── investigation/     # read-only tools, LLM client, orchestrator, confidence, evaluation
│   │   └── remediation/       # allowlisted actions, proposal engine, safe execution engine
│   └── tests/                 # 39 automated backend tests
├── simulator/
│   ├── app/                   # config, diurnal patterns, 5 scenarios, 14-day generator, CLI
│   └── tests/                 # 10 automated simulator tests
└── frontend/
    ├── src/app/               # /, /incidents, /costs, /deployments, /remediation
    ├── src/components/        # AppShell, SimulationProvider, StatusBadge, StateViews, SVG charts
    ├── src/lib/               # types.ts, api-client.ts, config.ts
    └── tests/                 # 6 automated frontend API-client tests
```

---

## Prerequisites

- **Python** 3.11+ (tested on 3.12 / 3.14)
- **Node.js** 20+ (22 LTS recommended) & **npm**
- **PostgreSQL 16** (or **Docker** + **Docker Compose v2**)

---

## Installation & Setup

### 1. Environment Variables

Copy `.env.example` to `.env` for local development (or `.env.production.example` for production deployments):

```bash
cp .env.example .env
```

Key variables:
- `ENVIRONMENT` (`development` | `test` | `production`): In `production`, startup validation enforces `AUTH_ENFORCE=true`.
- `LOG_LEVEL` (`DEBUG` | `INFO` | `WARNING` | `ERROR`) & `LOG_FORMAT` (`json` | `text`).
- `DATABASE_URL`: SQLAlchemy connection string (e.g., `postgresql+psycopg://cloudsleuth:<password>@localhost:5432/cloudsleuth`).
- `BACKEND_CORS_ORIGINS`: Comma-separated allowed origins (default `http://localhost:3000,http://127.0.0.1:3000`).
- `NEXT_PUBLIC_API_BASE_URL`: Backend URL reachable by the browser (default `http://localhost:8000`).
- `AUTH_ENFORCE`, `AUTH_REGISTRATION_ENABLED`, `AUTH_SESSION_TTL_MINUTES`, `AUTH_COOKIE_SECURE`: Session cookie & RBAC controls (`AUTH_COOKIE_SECURE=true` behind HTTPS in production).
- `API_AUTH_KEY`: Optional `X-API-Key` secret for programmatic service calls (leave empty in local dev).
- `MAX_REQUEST_BODY_BYTES` & `API_RATE_LIMIT_PER_MINUTE`: Payload cap (1 MB default) and per-IP rate limit (120/min default).
- `LLM_PROVIDER`, `LLM_BASE_URL`, `LLM_MODEL`, `LLM_API_KEY`, `LLM_TIMEOUT_SECONDS`, `LLM_MAX_RETRIES`: Backend-only LLM settings (never exposed to browser).

### 2. Docker Compose Startup (Recommended)

Start PostgreSQL, run Alembic migrations automatically via the one-shot `migrate` service, and boot the backend & frontend with health checks and persistent `postgres_data` storage:

```bash
docker compose up --build -d
```

Check service health:
- `GET http://localhost:8000/health/live` (liveness)
- `GET http://localhost:8000/health/ready` (database readiness)
- `GET http://localhost:8000/health` (full status including AI provider config & simulator status)
- Frontend UI: `http://localhost:3000`

### 3. Local Development (Without Full Docker Stack)

```powershell
# Option A: Start only PostgreSQL via Docker Compose
docker compose up -d postgres

# Apply all Alembic migrations (0001 -> 0005)
cd backend
alembic upgrade head
```

### 3. Generate Simulated Data

```powershell
cd simulator
# Full 14-day dataset with all 5 incident scenarios (seed 42)
python -m app.main generate --name prod-sim-1 --seed 42

# Clean 14-day control dataset (0 incidents)
python -m app.main generate --name control-14d --seed 42 --control

# Inspect or reset runs
python -m app.main inspect
python -m app.main reset
```

### 4. Run Backend & Frontend

```powershell
# Terminal 1 — FastAPI Backend
cd backend
uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload

# Terminal 2 — Next.js Frontend
cd frontend
npm install
npm run dev
```

Open `http://localhost:3000`.

---

## Detection, Investigation & Remediation Methodology

- **Detection (`backend/app/detection/`)**: Uses a strictly causal sliding window `[t - 24h, t)` per `(service, metric)` to compute rolling median and MAD (`0.6745 * (x - median) / max(mad, floor)`). Requires metric-specific `z_threshold`, `min_pct_change`, `min_abs_delta`, and `min_consecutive_points >= 2`, then correlates shared-tier ripples (`postgres-primary`, `compute-api-pool`, `compute-worker-pool`) into primary service incidents.
- **AI Investigation (`backend/app/investigation/`)**: Orchestrates `metrics_and_cost_analyzer`, `log_analyzer`, and `deployment_and_commit_analyzer` (read-only `SELECT` queries scoped to `simulation_run_id`). Strips any unverified `source_ref` IDs, computes confidence deterministically, and enforces `"Insufficient evidence to determine the root cause."` when evidence is sparse or conflicting.
- **Remediation (`backend/app/remediation/`)**: Allowlists 5 simulator actions (`restore_cache_config`, `apply_retry_policy`, `pause_background_job`, `restart_simulated_service`, `apply_rate_limiting`). Requires backend approval, uses atomic SQL `UPDATE ... WHERE status = ...` concurrency guards, snapshots `before_state`/`after_state`, and marks incidents `resolved` only after post-remediation metrics confirm sustained recovery.

---

## API Documentation

Interactive OpenAPI/Swagger documentation is available at `http://localhost:8000/docs` when the backend is running. Key endpoints:
- `GET /health`
- `POST /api/v1/detection/run`
- `GET /api/v1/incidents`, `GET /api/v1/incidents/{id}/evidence`, `GET /api/v1/incidents/{id}/context`, `GET /api/v1/incidents/{id}/investigations`
- `POST /api/v1/investigations`, `GET /api/v1/investigations/{id}`, `GET /api/v1/investigations/{id}/report`, `GET /api/v1/investigations/{id}/evidence`
- `GET /api/v1/remediation/actions`, `POST /api/v1/remediation/proposals`, `POST /api/v1/remediation/proposals/{id}/approve`, `POST /api/v1/remediation/proposals/{id}/reject`, `POST /api/v1/remediation/proposals/{id}/execute`, `GET /api/v1/remediation/proposals/{id}/audit`
- `GET /api/v1/telemetry/runs`, `GET /api/v1/telemetry/overview`, `GET /api/v1/telemetry/costs`, `GET /api/v1/telemetry/deployments`

---

## Testing & Measured Evaluation Results

```powershell
# Backend tests (39 tests)
cd backend
pytest -v

# Detection benchmark (control, 5 individual scenarios, mixed 14-day dataset)
python -m app.detection.benchmark

# Simulator tests (10 tests)
cd simulator
pytest -v

# Frontend checks & tests
cd frontend
npm run typecheck
npm run lint
npm run build
npm test
```

### Observed Benchmark Results (`python -m app.detection.benchmark`)
- **`control-14d`**: `precision=1.0`, `recall=1.0`, `f1=1.0`, `false_positive_rate=0.0` (`0` false positives)
- **All 5 single-scenario datasets**: `precision=1.0`, `recall=1.0`, `f1=1.0`, `0` missed scenarios, `0` false positives
- **`mixed-14d` (all 5 scenarios)**: `precision=1.0`, `recall=1.0`, `f1=1.0`, `false_positive_rate=0.0`, `mean_detection_latency_minutes=198.0` (`0.0 min` on 4 scenarios; `990.0 min` on `gradual_memory_growth` while memory ramps above the 24h baseline)

---

## Recording a Demo

1. Start PostgreSQL, run `alembic upgrade head`, and generate a 14-day dataset (`seed 42`).
2. Start FastAPI (`uvicorn`) and Next.js (`npm run dev`).
3. Run `POST /api/v1/detection/run` via Swagger (`/docs`) or curl to populate the 5 incidents.
4. Walk through **Overview** (cost, traffic, error, CPU/memory charts + service matrix) → **Incidents** (inspect evidence, run AI investigation, review `FACT:` vs `HYPOTHESIS:` report) → **Cost Intelligence** → **Deployments** → **Remediation** (reject one proposal, approve and execute another, show before/after state, recovery verification, and audit trail).

---

## Database Operations, Backup & Restore

- **Apply pending migrations** (never destroys existing data; exits non-zero on failure so unhealthy schemas do not boot):
  ```bash
  cd backend && alembic upgrade head
  ```
- **Backup PostgreSQL** (using Docker Compose `postgres` service):
  ```bash
  docker compose exec -T postgres pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" --format=custom > cloudsleuth_backup.dump
  ```
- **Restore PostgreSQL**:
  ```bash
  cat cloudsleuth_backup.dump | docker compose exec -T postgres pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --clean --if-exists
  ```

---

## Deployment, Rollback & CI/CD

- **CI Pipeline** ([.github/workflows/ci.yml](file:///c:/Cloudslueth/.github/workflows/ci.yml)): Runs on pushes and PRs to `main`/`master`:
  - `backend`: `ruff check`, `pip check`, `alembic upgrade head` against PostgreSQL 16, and `pytest -v`.
  - `frontend`: `npm run typecheck`, `npm run lint`, `npm run build`, `npm test`, and `npm audit --omit=dev --audit-level=critical`.
  - `docker-compose-validate`: `docker compose --env-file .env.example config -q`.
- **Production Deployment**:
  1. Populate `.env` from `.env.production.example` with strong random passwords, restricted `BACKEND_CORS_ORIGINS`, `ENVIRONMENT=production`, `AUTH_ENFORCE=true`, and `AUTH_COOKIE_SECURE=true` behind TLS.
  2. Build and start: `docker compose up --build -d`.
  3. Verify `GET /health/ready` returns `200 {"status": "ready"}`.
- **Rollback**:
  1. Check out the previous release tag (`git checkout <tag>`).
  2. If a schema downgrade is needed, run `alembic downgrade -1` (or restore from the pre-deploy `pg_dump` backup).
  3. Rebuild and restart containers: `docker compose up --build -d`.

---

## Troubleshooting

- **Backend fails startup with `AUTH_ENFORCE must be true in production environment`**: Set `AUTH_ENFORCE=true` in `.env` when `ENVIRONMENT=production`.
- **Database readiness returns `503 not_ready`**: Confirm PostgreSQL is running (`docker compose ps`), check `DATABASE_URL`, and verify migrations succeeded (`alembic current`).
- **Frontend cannot reach backend (`Backend unavailable`)**: Confirm `NEXT_PUBLIC_API_BASE_URL` matches the backend host/port and is included in `BACKEND_CORS_ORIGINS`.

---

## Limitations & Future Improvements

- **Simulated environment only**: Telemetry, costs, and remediation state changes are synthetic; no real cloud provider APIs are modified.
- **SQLite concurrency & in-Python overview aggregation**: `GET /api/v1/telemetry/overview` aggregates rows in Python; migrating aggregations to SQL `GROUP BY` and running against PostgreSQL improves high-concurrency latency.
- **Future improvements**: Role-based user authentication (OAuth/JWT), continuous streaming simulator daemon, automated Playwright browser E2E tests, and live OpenTelemetry/Prometheus ingestion adapters.
