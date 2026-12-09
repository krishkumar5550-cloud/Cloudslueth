# CloudSleuth — Architecture Documentation (Phase 1: Engineering Foundation)

## 1. Overview

CloudSleuth is an infrastructure incident investigation and cloud cost intelligence platform. Phase 1 establishes the core engineering foundation without domain-specific pages, synthetic data, or AI workflows.

## 2. System Components

```
+--------------------+        HTTP / JSON        +----------------------+       SQLAlchemy / psycopg       +--------------------+
|  Frontend (Next.js)| ------------------------> |  Backend (FastAPI)   | -----------------------------> | PostgreSQL 16      |
|  Port 3000         |   GET /health             |  Port 8000           |   SELECT 1 / Migrations        | Port 5432          |
+--------------------+                           +----------------------+                                +--------------------+
                                                            ^
                                                            | (Future Phases)
                                                 +----------------------+
                                                 |  Simulator (Python)  |
                                                 +----------------------+
```

### Frontend (`frontend/`)
- **Stack**: Next.js (App Router), TypeScript, Tailwind CSS.
- **Responsibilities**:
  - Render UI and communicate with the FastAPI backend exclusively over HTTP (`src/lib/api-client.ts`).
  - No direct database access or credentials in frontend code.
  - Configured via `NEXT_PUBLIC_API_BASE_URL`.

### Backend (`backend/`)
- **Stack**: Python 3.11+, FastAPI, SQLAlchemy 2.0, Alembic, Pydantic Settings.
- **Structure**:
  - `app/core/config.py`: Environment-driven configuration (`DATABASE_URL`, `BACKEND_CORS_ORIGINS`, `LOG_LEVEL`, `ENVIRONMENT`).
  - `app/core/logging.py`: Standardized console logging.
  - `app/core/exceptions.py`: Global exception handlers returning consistent JSON error envelopes (`{ "error": { "code", "message", "request_id" } }`) and logging all failures.
  - `app/db/base.py` & `app/db/session.py`: SQLAlchemy `DeclarativeBase`, engine/session management with `pool_pre_ping=True`, and `check_database_health()`.
  - `app/api/routes/health.py`: `GET /health` and `GET /api/v1/health` endpoints verifying service liveness and PostgreSQL connectivity.
  - `alembic/`: Migration environment configured to read `DATABASE_URL` dynamically from `app.core.config.get_settings()`.

### Database (`postgres` via Docker Compose)
- **Engine**: PostgreSQL 16 (`postgres:16-alpine`).
- **Healthcheck**: `pg_isready` ensures `backend` only starts after PostgreSQL is accepting connections.
- **Persistence**: Named Docker volume `postgres_data`.

### Simulator (`simulator/`)
- **Status**: Package skeleton only in Phase 1 (`pyproject.toml`, `app/main.py`).
- **Future Role**: Generating infrastructure telemetry, deployment events, and incident scenarios for investigation workflows in later phases.

## 3. Request Flow & Error Handling

1. Every HTTP request entering FastAPI is assigned an `X-Request-ID` header (reusing incoming `X-Request-ID` if provided) and logged with method, path, status code, and latency.
2. `GET /health` runs `check_database_health()` (`SELECT 1`):
   - Returns **HTTP 200** with `status: "ok"` when PostgreSQL is reachable.
   - Returns **HTTP 503** with `status: "degraded"` and error details when PostgreSQL is unreachable.
3. Unhandled exceptions, validation errors, and SQLAlchemy errors are caught by global exception handlers, logged, and returned in a uniform JSON error envelope.

## 4. Environment Configuration

All secrets and environment-specific settings are supplied via `.env` (never committed; `.env.example` provides the template). `docker-compose.yml` requires `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD`, and `DATABASE_URL` to be set.
