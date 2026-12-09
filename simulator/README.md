# CloudSleuth Infrastructure Simulator

Generates 14 days of reproducible, timestamped synthetic infrastructure data and persists it to PostgreSQL via the existing SQLAlchemy models.

## Simulated Infrastructure

- **API Services**: `api-gateway`, `catalog-api`, `orders-api`, `checkout-api`
- **Database**: `postgres-primary`
- **Compute**: `compute-api-pool`, `compute-worker-pool`
- **Storage**: `object-storage`, `block-storage`
- **Background Jobs**: `billing-reconciler`, `log-compactor`

## Generated Tables

Investigation-accessible tables:
- `simulation_runs`
- `infrastructure_metrics`
- `api_request_logs`
- `database_query_activity`
- `cloud_cost_records`
- `developer_commits`
- `deployment_records`

Isolated ground-truth table (never exposed to AI investigators):
- `ground_truth_incidents`

## Incident Scenarios

1. `missing_cache_config` — Cache disabled in `catalog-api` after config refactor; causes cache hit drop, DB `SELECT` surge, and higher latency.
2. `excessive_retry_behavior` — Unjittered retry loop in `orders-api`; multiplies request volume, retries, 5xx errors, and network egress.
3. `runaway_background_job` — Pagination bug in `billing-reconciler`; pins worker CPU, inflates queue depth, storage, and DB scans.
4. `gradual_memory_growth` — Unbounded in-memory retention in `checkout-api`; steady memory slope with late-stage latency/503 degradation.
5. `abnormal_incoming_traffic` — External burst traffic on `api-gateway`; high 429/503 rate, autoscaling, and egress spike with no trigger commit.

## Prerequisites

1. Ensure PostgreSQL is running and `.env` is configured with `DATABASE_URL`.
2. Apply Alembic migrations from `backend/`:
   ```bash
   cd backend
   alembic upgrade head
   ```
3. Install `backend` and `simulator` in your Python environment:
   ```bash
   pip install -e ./backend -e ./simulator
   ```

## Commands

### Generate a 14-day dataset (single command)

Default (all 5 incident scenarios, seed `42`, 14 days):
```bash
python -m app.main generate --name prod-sim-1 --seed 42
```
*(Run from `simulator/`, or use `cloudsleuth-sim generate --name prod-sim-1 --seed 42`.)*

Generate a **control dataset** (no injected incidents):
```bash
python -m app.main generate --name control-14d --seed 42 --control
```

Generate **specific scenarios** independently:
```bash
python -m app.main generate --name cache-only --seed 7 --scenarios missing_cache_config,gradual_memory_growth
```

### Inspect persisted data

Inspect runs and row counts (ground-truth labels hidden by default):
```bash
python -m app.main inspect
```

Inspect with hidden ground-truth labels (evaluation/admin only):
```bash
python -m app.main inspect --include-ground-truth
```

### Reset data

Delete all simulation runs and cascaded child records:
```bash
python -m app.main reset
```

Delete a single run by UUID:
```bash
python -m app.main reset --run-id <RUN_UUID>
```
