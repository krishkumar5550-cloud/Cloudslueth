# CloudSleuth

CloudSleuth is an infrastructure incident investigation and cloud cost intelligence platform.

This repository currently contains **Phase 1: Engineering Foundation** only.

## Repository Structure

- `frontend/` — Next.js (TypeScript, Tailwind CSS) web application
- `backend/` — Python FastAPI service with SQLAlchemy and Alembic
- `simulator/` — Workload/incident simulator package skeleton (for future phases)
- `docs/` — Architecture documentation
- `docker-compose.yml` — Local multi-service orchestration (PostgreSQL, backend, frontend)
- `.env.example` — Template for required environment variables

## Quick Start (Docker Compose)

1. Create `.env` from `.env.example`:
   ```bash
   cp .env.example .env
   ```
   Update `POSTGRES_PASSWORD` and `DATABASE_URL` in `.env` as needed.

2. Start all services:
   ```bash
   docker compose up --build
   ```

3. Verify services:
   - Frontend: http://localhost:3000
   - Backend health: http://localhost:8000/health
   - Backend API docs: http://localhost:8000/docs

See [docs/architecture.md](docs/architecture.md) for detailed architecture and local development instructions.
