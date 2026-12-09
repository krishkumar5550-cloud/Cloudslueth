"""CLI entrypoint for generating, resetting, and inspecting CloudSleuth synthetic datasets."""

from __future__ import annotations

import argparse
import json
import logging
import sys
import uuid

from app.config import IncidentConfig, ScenarioType, SimulationConfig, default_incident_suite
from app.db_bridge import ensure_backend_on_path
from app.generator import (
    generate_dataset,
    inspect_simulation_runs,
    persist_dataset,
    reset_simulation_data,
)

ensure_backend_on_path()

from app.db.session import get_session_factory  # noqa: E402


def _parse_scenarios(raw: str | None, is_control: bool) -> tuple[IncidentConfig, ...]:
    if is_control:
        return ()
    if not raw:
        return tuple(default_incident_suite())

    suite_by_type = {inc.scenario_type: inc for inc in default_incident_suite()}
    selected: list[IncidentConfig] = []
    for item in raw.split(","):
        key = item.strip()
        if not key:
            continue
        scenario_type = ScenarioType(key)
        selected.append(suite_by_type[scenario_type])
    return tuple(selected)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="cloudsleuth-sim",
        description="CloudSleuth synthetic infrastructure simulator",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    gen = subparsers.add_parser("generate", help="Generate and persist a synthetic dataset")
    gen.add_argument("--name", default="cloudsleuth-14d", help="Human-readable run name")
    gen.add_argument("--seed", type=int, default=42, help="Random seed for reproducibility")
    gen.add_argument("--days", type=int, default=14, help="Number of days to simulate (default: 14)")
    gen.add_argument(
        "--interval-minutes",
        type=int,
        default=15,
        help="Sampling interval in minutes (default: 15)",
    )
    gen.add_argument(
        "--control",
        action="store_true",
        help="Generate a control dataset with zero injected incidents",
    )
    gen.add_argument(
        "--scenarios",
        default=None,
        help="Comma-separated list of ScenarioType values (defaults to all 5 scenarios)",
    )

    rst = subparsers.add_parser("reset", help="Delete persisted simulation data")
    rst.add_argument("--run-id", default=None, help="Optional UUID of a single run to delete")

    insp = subparsers.add_parser("inspect", help="Inspect persisted simulation runs")
    insp.add_argument(
        "--include-ground-truth",
        action="store_true",
        help="Include hidden ground-truth incident labels (admin/eval only)",
    )

    return parser


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
    )
    parser = build_parser()
    args = parser.parse_args(argv)

    session_factory = get_session_factory()

    if args.command == "generate":
        incidents = _parse_scenarios(args.scenarios, args.control)
        config = SimulationConfig(
            name=args.name,
            seed=args.seed,
            days=args.days,
            interval_minutes=args.interval_minutes,
            is_control=args.control,
            incidents=incidents,
        )
        dataset = generate_dataset(config)
        with session_factory() as session:
            run_id = persist_dataset(session, dataset)
        output = {
            "status": "persisted",
            "run_id": str(run_id),
            "name": config.name,
            "seed": config.seed,
            "is_control": config.is_control,
            "days": config.days,
            "counts": {
                "infrastructure_metrics": len(dataset.infrastructure_metrics),
                "api_request_logs": len(dataset.api_request_logs),
                "database_query_activity": len(dataset.database_query_activity),
                "cloud_cost_records": len(dataset.cloud_cost_records),
                "developer_commits": len(dataset.developer_commits),
                "deployment_records": len(dataset.deployment_records),
            },
        }
        print(json.dumps(output, indent=2))
        return 0

    if args.command == "reset":
        target_id = uuid.UUID(args.run_id) if args.run_id else None
        with session_factory() as session:
            deleted = reset_simulation_data(session, target_id)
        print(json.dumps({"status": "reset", "deleted_runs": deleted}, indent=2))
        return 0

    if args.command == "inspect":
        with session_factory() as session:
            runs = inspect_simulation_runs(session, include_ground_truth=args.include_ground_truth)
        print(json.dumps({"runs": runs}, indent=2))
        return 0

    return 1


if __name__ == "__main__":
    sys.exit(main())
