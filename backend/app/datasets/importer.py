from __future__ import annotations

import csv
import gzip
import json
import math
import uuid
from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import IO, Any

from sqlalchemy.orm import Session

from app.db.models import (
    ApiRequestLog,
    DatabaseQueryActivity,
    ImportedDataset,
    InfrastructureMetric,
    SimulationRun,
)

TRACE_EPOCH = datetime(2021, 1, 1, 0, 0, 0, tzinfo=timezone.utc)
BATCH_SIZE = 2000

SUPPORTED_FORMATS = frozenset(
    {
        "auto",
        "alibaba_ms_resource",
        "alibaba_ms_callgraph",
        "alibaba_node",
        "azure_vm_cpu",
        "custom_mapped",
    }
)

MAPPING_FIELDS = (
    "timestamp",
    "service_name",
    "metric_name",
    "metric_value",
    "cpu_utilization",
    "memory_utilization",
    "latency_ms",
    "request_count",
    "error_count",
    "db_queries",
    "db_connections",
    "storage_used_gb",
)


class DatasetValidationError(Exception):
    """Raised when an uploaded trace file fails format, schema, or content validation."""


@dataclass(frozen=True)
class DatasetImportConfig:
    name: str
    dataset_format: str = "auto"
    sample_every_n: int = 1
    max_rows: int = 100_000
    bucket_minutes: int = 5
    service_filter: str | None = None
    column_mapping: dict[str, str] | None = None
    created_by: str | None = None
    owner_user_id: uuid.UUID | None = None


@dataclass(frozen=True)
class DatasetImportResult:
    imported_dataset_id: uuid.UUID
    simulation_run_id: uuid.UUID
    dataset_format: str
    source_provider: str
    rows_read: int
    rows_imported: int
    rows_skipped: int


@dataclass(frozen=True)
class DatasetPreviewResult:
    columns: list[str]
    sample_rows: list[dict[str, Any]]
    detected_format: str
    suggested_mapping: dict[str, str]


def _open_text_stream(file_path: Path, original_filename: str) -> tuple[IO[str], str]:
    lower_name = original_filename.lower()
    if lower_name.endswith(".parquet"):
        raise DatasetValidationError(
            "Parquet import requires pyarrow, which is not installed in this environment. "
            "Please export to .csv, .csv.gz, .jsonl, or .jsonl.gz."
        )
    if lower_name.endswith(".jsonl.gz") or lower_name.endswith(".ndjson.gz"):
        return (
            gzip.open(file_path, mode="rt", encoding="utf-8-sig", errors="replace"),
            "jsonl",
        )
    if lower_name.endswith(".jsonl") or lower_name.endswith(".ndjson"):
        return (
            open(file_path, mode="rt", encoding="utf-8-sig", errors="replace"),
            "jsonl",
        )
    if lower_name.endswith(".csv.gz") or lower_name.endswith(".gz"):
        return (
            gzip.open(file_path, mode="rt", encoding="utf-8-sig", errors="replace", newline=""),
            "csv",
        )
    if lower_name.endswith(".csv"):
        return (
            open(file_path, mode="rt", encoding="utf-8-sig", errors="replace", newline=""),
            "csv",
        )
    raise DatasetValidationError(
        "Unsupported file format. Supported formats: .csv, .csv.gz, .jsonl, .jsonl.gz."
    )


def _iter_stream_rows(
    stream: IO[str], file_kind: str
) -> tuple[list[str], Iterator[dict[str, Any]]]:
    """Return ordered column names and a streaming iterator of lower-cased row dicts."""
    if file_kind == "csv":
        reader = csv.DictReader(stream)
        if not reader.fieldnames:
            raise DatasetValidationError("CSV file has no header row.")
        cols = [h.strip().lower() for h in reader.fieldnames if h and h.strip()]
        reader.fieldnames = [h.strip().lower() if h else "" for h in reader.fieldnames]
        return cols, iter(reader)

    # JSONL streaming: peek first non-empty line for columns, then stream remaining lines
    first_obj: dict[str, Any] | None = None
    for raw_line in stream:
        stripped = raw_line.strip()
        if not stripped:
            continue
        try:
            parsed = json.loads(stripped)
        except json.JSONDecodeError as exc:
            raise DatasetValidationError("Invalid JSONL line in uploaded file.") from exc
        if not isinstance(parsed, dict):
            raise DatasetValidationError("Each JSONL line must be a JSON object.")
        first_obj = {str(k).strip().lower(): v for k, v in parsed.items()}
        break

    if first_obj is None:
        raise DatasetValidationError("JSONL file contains no records.")

    cols = list(first_obj.keys())

    def _jsonl_iter() -> Iterator[dict[str, Any]]:
        yield first_obj
        for raw_line in stream:
            stripped = raw_line.strip()
            if not stripped:
                continue
            try:
                parsed = json.loads(stripped)
                if isinstance(parsed, dict):
                    yield {str(k).strip().lower(): v for k, v in parsed.items()}
                else:
                    yield {"__invalid__": True}
            except json.JSONDecodeError:
                yield {"__invalid__": True}

    return cols, _jsonl_iter()


def _suggest_mapping(headers: set[str]) -> dict[str, str]:
    aliases: dict[str, tuple[str, ...]] = {
        "timestamp": ("timestamp", "time", "ts", "created_at", "date", "datetime"),
        "service_name": ("service_name", "service", "msname", "nodeid", "vmid", "vm_id", "host"),
        "metric_name": ("metric_name", "metric", "name"),
        "metric_value": ("metric_value", "value", "val"),
        "cpu_utilization": ("cpu_utilization", "cpu_utilization_pct", "cpu", "avg_cpu", "avgcpu", "cpu_pct"),
        "memory_utilization": ("memory_utilization", "memory_utilization_pct", "memory", "mem", "mem_pct"),
        "latency_ms": ("latency_ms", "latency", "rt", "duration_ms", "response_time_ms"),
        "request_count": ("request_count", "requests", "reqs", "count"),
        "error_count": ("error_count", "errors", "err_count"),
        "db_queries": ("db_queries", "query_count", "execution_count"),
        "db_connections": ("db_connections", "active_connections", "connections"),
        "storage_used_gb": ("storage_used_gb", "storage_gb", "disk_gb"),
    }
    suggested: dict[str, str] = {}
    for target, candidates in aliases.items():
        for cand in candidates:
            if cand in headers:
                suggested[target] = cand
                break
    return suggested


def _detect_format(
    headers: set[str],
    requested_format: str,
    column_mapping: dict[str, str] | None = None,
) -> str:
    if requested_format not in SUPPORTED_FORMATS:
        raise DatasetValidationError(f"Unsupported dataset_format: {requested_format}")

    if requested_format == "custom_mapped":
        mapping = column_mapping or {}
        ts_col = (mapping.get("timestamp") or "").strip().lower()
        if not ts_col or ts_col not in headers:
            raise DatasetValidationError(
                "custom_mapped format requires a valid mapped 'timestamp' column present in the file."
            )
        has_any_metric = any(
            (mapping.get(k) or "").strip().lower() in headers
            for k in MAPPING_FIELDS
            if k not in ("timestamp", "service_name")
        )
        if not has_any_metric:
            raise DatasetValidationError(
                "custom_mapped format requires at least one mapped metric column."
            )
        return "custom_mapped"

    if requested_format == "alibaba_ms_resource":
        required = {"timestamp", "msname", "cpu_utilization", "memory_utilization"}
        if not required.issubset(headers):
            raise DatasetValidationError(
                f"Missing required columns for alibaba_ms_resource: {sorted(required - headers)}"
            )
        return requested_format

    if requested_format == "alibaba_ms_callgraph":
        if "timestamp" not in headers or "rt" not in headers or not ({"dm", "um"} & headers):
            raise DatasetValidationError(
                "Missing required columns for alibaba_ms_callgraph: requires timestamp, rt, and dm or um."
            )
        return requested_format

    if requested_format == "alibaba_node":
        required = {"timestamp", "nodeid", "cpu_utilization", "memory_utilization"}
        if not required.issubset(headers):
            raise DatasetValidationError(
                f"Missing required columns for alibaba_node: {sorted(required - headers)}"
            )
        return requested_format

    if requested_format == "azure_vm_cpu":
        has_vm = "vmid" in headers or "vm_id" in headers
        has_cpu = "avg_cpu" in headers or "avgcpu" in headers
        if "timestamp" not in headers or not has_vm or not has_cpu:
            raise DatasetValidationError(
                "Missing required columns for azure_vm_cpu: requires timestamp, vmid/vm_id, and avg_cpu/avgcpu."
            )
        return requested_format

    # Auto-detect from headers
    if {"timestamp", "msname", "cpu_utilization", "memory_utilization"}.issubset(headers):
        return "alibaba_ms_resource"
    if "timestamp" in headers and "rt" in headers and ({"dm", "um"} & headers):
        return "alibaba_ms_callgraph"
    if {"timestamp", "nodeid", "cpu_utilization", "memory_utilization"}.issubset(headers):
        return "alibaba_node"
    if "timestamp" in headers and ({"vmid", "vm_id"} & headers) and ({"avg_cpu", "avgcpu"} & headers):
        return "azure_vm_cpu"

    suggested = _suggest_mapping(headers)
    if "timestamp" in suggested and any(
        k in suggested for k in MAPPING_FIELDS if k not in ("timestamp", "service_name")
    ):
        return "custom_mapped"

    raise DatasetValidationError(
        "Unable to detect dataset format from headers. Use custom column mapping or supply "
        "Alibaba 2021 / Azure VM CPU trace columns."
    )


def preview_dataset_file(
    file_path: Path,
    original_filename: str,
    max_preview_rows: int = 15,
) -> DatasetPreviewResult:
    """Inspect headers and first N rows of a CSV/JSONL file without loading it into memory."""
    stream, file_kind = _open_text_stream(file_path, original_filename)
    with stream:
        cols, row_iter = _iter_stream_rows(stream, file_kind)
        samples: list[dict[str, Any]] = []
        for idx, row in enumerate(row_iter):
            if idx >= max_preview_rows:
                break
            if row.get("__invalid__"):
                continue
            samples.append({k: row.get(k) for k in cols})

    header_set = set(cols)
    suggested = _suggest_mapping(header_set)
    try:
        detected = _detect_format(header_set, "auto", suggested)
    except DatasetValidationError:
        detected = "custom_mapped"

    return DatasetPreviewResult(
        columns=cols,
        sample_rows=samples,
        detected_format=detected,
        suggested_mapping=suggested,
    )


def _parse_timestamp(raw: Any, default_unit: str) -> datetime | None:
    if raw is None:
        return None
    text = str(raw).strip()
    if not text:
        return None
    try:
        num = float(text)
        if not math.isfinite(num) or num < 0:
            return None
        if num >= 1e11:
            return datetime.fromtimestamp(num / 1000.0, tz=timezone.utc)
        if num >= 1e9:
            return datetime.fromtimestamp(num, tz=timezone.utc)
        if default_unit == "ms":
            return TRACE_EPOCH + timedelta(milliseconds=num)
        return TRACE_EPOCH + timedelta(seconds=num)
    except ValueError:
        try:
            dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
            return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
        except ValueError:
            return None


def _parse_float(raw: Any, min_val: float = 0.0, max_val: float | None = None) -> float | None:
    if raw is None:
        return None
    text = str(raw).strip()
    if not text:
        return None
    try:
        val = float(text)
    except ValueError:
        return None
    if not math.isfinite(val) or val < min_val:
        return None
    if max_val is not None and val > max_val:
        return None
    return val


def _parse_pct(raw: Any) -> float | None:
    val = _parse_float(raw, min_val=0.0, max_val=100.0)
    if val is None:
        return None
    if val <= 1.0:
        return round(val * 100.0, 4)
    return round(val, 4)


def _bucket_ts(dt: datetime, bucket_minutes: int) -> datetime:
    floored_min = (dt.minute // bucket_minutes) * bucket_minutes
    return dt.replace(minute=floored_min, second=0, microsecond=0)


def import_dataset_file(
    session: Session,
    file_path: Path,
    original_filename: str,
    config: DatasetImportConfig,
) -> DatasetImportResult:
    """Stream, validate, normalize, and persist a real public or custom trace."""
    if config.sample_every_n < 1:
        raise DatasetValidationError("sample_every_n must be >= 1.")
    if config.max_rows < 1 or config.max_rows > 1_000_000:
        raise DatasetValidationError("max_rows must be between 1 and 1,000,000.")
    if config.bucket_minutes < 1 or config.bucket_minutes > 60:
        raise DatasetValidationError("bucket_minutes must be between 1 and 60.")

    filter_set = (
        {s.strip() for s in config.service_filter.split(",") if s.strip()}
        if config.service_filter
        else None
    )

    imported_rec = ImportedDataset(
        id=uuid.uuid4(),
        dataset_format=config.dataset_format,
        source_provider="Pending detection",
        original_filename=original_filename[:255],
        status="processing",
        sample_every_n=config.sample_every_n,
        max_rows=config.max_rows,
        bucket_minutes=config.bucket_minutes,
        service_filter=config.service_filter,
        created_by=config.created_by,
        owner_user_id=config.owner_user_id,
        provenance_notes={},
    )
    session.add(imported_rec)
    session.flush()

    try:
        stream, file_kind = _open_text_stream(file_path, original_filename)
        with stream:
            cols, row_iter = _iter_stream_rows(stream, file_kind)
            headers = set(cols)

            effective_mapping = {
                k: v.strip().lower()
                for k, v in (config.column_mapping or _suggest_mapping(headers)).items()
                if v and v.strip()
            }
            fmt = _detect_format(headers, config.dataset_format, effective_mapping)
            is_azure = fmt == "azure_vm_cpu"
            source_provider = (
                "Microsoft Azure Public Dataset"
                if is_azure
                else (
                    "Custom Mapped Infrastructure Trace"
                    if fmt == "custom_mapped"
                    else "Alibaba Cluster Trace Microservices v2021"
                )
            )
            default_unit = "s" if is_azure else "ms"

            infra_buckets: dict[tuple[str, datetime], dict[str, Any]] = defaultdict(
                lambda: {
                    "cpu_sum": 0.0,
                    "cpu_cnt": 0,
                    "mem_sum": 0.0,
                    "mem_cnt": 0,
                    "storage_sum": 0.0,
                    "storage_cnt": 0,
                    "instances": set(),
                }
            )
            api_buckets: dict[tuple[str, str, str, datetime], dict[str, Any]] = defaultdict(
                lambda: {
                    "count": 0,
                    "err_count": 0,
                    "rt_sum": 0.0,
                    "rt_cnt": 0,
                    "trace_id": "",
                    "client_type": "unknown",
                }
            )
            db_buckets: dict[tuple[str, datetime], dict[str, Any]] = defaultdict(
                lambda: {"exec_sum": 0, "conn_sum": 0, "cnt": 0}
            )
            seen_keys: set[tuple[str, str, str]] = set()

            rows_read = 0
            rows_skipped = 0
            min_ts: datetime | None = None
            max_ts: datetime | None = None

            for idx, row in enumerate(row_iter):
                if rows_read >= config.max_rows:
                    break
                rows_read += 1

                if row.get("__invalid__"):
                    rows_skipped += 1
                    continue

                if config.sample_every_n > 1 and (idx % config.sample_every_n != 0):
                    rows_skipped += 1
                    continue

                ts_col = effective_mapping.get("timestamp", "timestamp") if fmt == "custom_mapped" else "timestamp"
                ts = _parse_timestamp(row.get(ts_col), default_unit=default_unit)
                if ts is None:
                    rows_skipped += 1
                    continue

                b_ts = _bucket_ts(ts, config.bucket_minutes)

                if fmt in ("alibaba_ms_resource", "alibaba_node"):
                    svc = str((row.get("msname") if fmt == "alibaba_ms_resource" else row.get("nodeid")) or "").strip()
                    if not svc or (filter_set and svc not in filter_set):
                        rows_skipped += 1
                        continue
                    cpu = _parse_pct(row.get("cpu_utilization"))
                    mem = _parse_pct(row.get("memory_utilization"))
                    if cpu is None or mem is None:
                        rows_skipped += 1
                        continue
                    inst_id = str(row.get("msinstanceid") or row.get("nodeid") or svc).strip()
                    dedup_key = (str(ts.timestamp()), svc, inst_id)
                    if dedup_key in seen_keys:
                        rows_skipped += 1
                        continue
                    if len(seen_keys) < 200_000:
                        seen_keys.add(dedup_key)

                    b = infra_buckets[(svc, b_ts)]
                    b["cpu_sum"] += cpu
                    b["cpu_cnt"] += 1
                    b["mem_sum"] += mem
                    b["mem_cnt"] += 1
                    if len(b["instances"]) < 1000:
                        b["instances"].add(inst_id)

                elif fmt == "azure_vm_cpu":
                    svc = str(row.get("vmid") or row.get("vm_id") or "").strip()
                    if not svc or (filter_set and svc not in filter_set):
                        rows_skipped += 1
                        continue
                    cpu = _parse_pct(row.get("avg_cpu") or row.get("avgcpu"))
                    if cpu is None:
                        rows_skipped += 1
                        continue
                    dedup_key = (str(ts.timestamp()), svc, "vm")
                    if dedup_key in seen_keys:
                        rows_skipped += 1
                        continue
                    if len(seen_keys) < 200_000:
                        seen_keys.add(dedup_key)

                    b = infra_buckets[(svc, b_ts)]
                    b["cpu_sum"] += cpu
                    b["cpu_cnt"] += 1
                    b["instances"].add(svc)

                elif fmt == "alibaba_ms_callgraph":
                    dm = str(row.get("dm") or "").strip()
                    um = str(row.get("um") or "").strip()
                    svc = dm or um
                    if not svc or (filter_set and svc not in filter_set):
                        rows_skipped += 1
                        continue
                    rt_raw = _parse_float(row.get("rt"), min_val=-1e9)
                    if rt_raw is None:
                        rows_skipped += 1
                        continue
                    rt_ms = abs(rt_raw)

                    trace_id = str(row.get("traceid") or f"trace-{idx}").strip()[:64]
                    rpc_id = str(row.get("rpcid") or str(idx)).strip()[:40]
                    dedup_key = (str(ts.timestamp()), trace_id, rpc_id)
                    if dedup_key in seen_keys:
                        rows_skipped += 1
                        continue
                    if len(seen_keys) < 200_000:
                        seen_keys.add(dedup_key)

                    endpoint = str(row.get("interface") or "/rpc").strip()[:160] or "/rpc"
                    method = str(row.get("rpctype") or "RPC").strip().upper()[:10] or "RPC"
                    ab = api_buckets[(svc, endpoint, method, b_ts)]
                    ab["count"] += 1
                    ab["rt_sum"] += rt_ms
                    ab["rt_cnt"] += 1
                    if not ab["trace_id"]:
                        ab["trace_id"] = trace_id
                    if um:
                        ab["client_type"] = um[:40]

                elif fmt == "custom_mapped":
                    svc_col = effective_mapping.get("service_name")
                    svc = str(row.get(svc_col) if svc_col else "default-service").strip() or "default-service"
                    if filter_set and svc not in filter_set:
                        rows_skipped += 1
                        continue

                    m_name_col = effective_mapping.get("metric_name")
                    m_val_col = effective_mapping.get("metric_value")
                    cpu_val = _parse_pct(row.get(effective_mapping["cpu_utilization"])) if "cpu_utilization" in effective_mapping else None
                    mem_val = _parse_pct(row.get(effective_mapping["memory_utilization"])) if "memory_utilization" in effective_mapping else None
                    stor_val = _parse_float(row.get(effective_mapping["storage_used_gb"])) if "storage_used_gb" in effective_mapping else None
                    lat_val = _parse_float(row.get(effective_mapping["latency_ms"])) if "latency_ms" in effective_mapping else None
                    req_val = _parse_float(row.get(effective_mapping["request_count"])) if "request_count" in effective_mapping else None
                    err_val = _parse_float(row.get(effective_mapping["error_count"])) if "error_count" in effective_mapping else None
                    dbq_val = _parse_float(row.get(effective_mapping["db_queries"])) if "db_queries" in effective_mapping else None
                    dbc_val = _parse_float(row.get(effective_mapping["db_connections"])) if "db_connections" in effective_mapping else None

                    if m_name_col and m_val_col:
                        m_name = str(row.get(m_name_col) or "").strip().lower()
                        raw_m_val = row.get(m_val_col)
                        if "cpu" in m_name and cpu_val is None:
                            cpu_val = _parse_pct(raw_m_val)
                        elif "mem" in m_name and mem_val is None:
                            mem_val = _parse_pct(raw_m_val)
                        elif "lat" in m_name and lat_val is None:
                            lat_val = _parse_float(raw_m_val)
                        elif "req" in m_name and req_val is None:
                            req_val = _parse_float(raw_m_val)
                        elif "err" in m_name and err_val is None:
                            err_val = _parse_float(raw_m_val)
                        elif "stor" in m_name and stor_val is None:
                            stor_val = _parse_float(raw_m_val)

                    recorded_any = False
                    if cpu_val is not None or mem_val is not None or stor_val is not None:
                        b = infra_buckets[(svc, b_ts)]
                        if cpu_val is not None:
                            b["cpu_sum"] += cpu_val
                            b["cpu_cnt"] += 1
                        if mem_val is not None:
                            b["mem_sum"] += mem_val
                            b["mem_cnt"] += 1
                        if stor_val is not None:
                            b["storage_sum"] += stor_val
                            b["storage_cnt"] += 1
                        b["instances"].add(svc)
                        recorded_any = True

                    if lat_val is not None or req_val is not None or err_val is not None:
                        reqs = int(req_val) if req_val is not None else 1
                        errs = int(err_val) if err_val is not None else 0
                        ab = api_buckets[(svc, "/imported", "HTTP", b_ts)]
                        ab["count"] += max(0, reqs)
                        ab["err_count"] += max(0, errs)
                        if lat_val is not None:
                            ab["rt_sum"] += lat_val
                            ab["rt_cnt"] += 1
                        ab["trace_id"] = ab["trace_id"] or f"custom-{idx}"
                        recorded_any = True

                    if dbq_val is not None or dbc_val is not None:
                        dbb = db_buckets[(svc, b_ts)]
                        dbb["exec_sum"] += int(dbq_val or 0)
                        dbb["conn_sum"] += int(dbc_val or 0)
                        dbb["cnt"] += 1
                        recorded_any = True

                    if not recorded_any:
                        rows_skipped += 1
                        continue

                if min_ts is None or b_ts < min_ts:
                    min_ts = b_ts
                if max_ts is None or b_ts > max_ts:
                    max_ts = b_ts

            if not infra_buckets and not api_buckets and not db_buckets:
                raise DatasetValidationError(
                    "No valid records matched the schema and filters in the uploaded file."
                )

            assert min_ts is not None and max_ts is not None
            sim_run = SimulationRun(
                id=uuid.uuid4(),
                name=config.name[:120],
                seed=0,
                is_control=False,
                data_source_type="real_public",
                source_dataset_name=source_provider,
                owner_user_id=config.owner_user_id,
                start_time=min_ts,
                end_time=max_ts if max_ts > min_ts else min_ts + timedelta(minutes=config.bucket_minutes),
                interval_minutes=config.bucket_minutes,
                pricing_assumptions={
                    "note": "Imported trace: cloud billing prices are not included in this dataset."
                },
            )
            session.add(sim_run)
            session.flush()

            rows_imported = 0

            if infra_buckets:
                resource_type = (
                    "azure_vm"
                    if fmt == "azure_vm_cpu"
                    else (
                        "bare_metal_node"
                        if fmt == "alibaba_node"
                        else ("imported_service" if fmt == "custom_mapped" else "microservice")
                    )
                )
                batch: list[dict[str, Any]] = []
                for (svc, b_ts), b in sorted(infra_buckets.items(), key=lambda x: x[0][1]):
                    batch.append(
                        {
                            "simulation_run_id": sim_run.id,
                            "timestamp": b_ts,
                            "service_name": svc[:80],
                            "resource_type": resource_type,
                            "cpu_utilization_pct": round(b["cpu_sum"] / b["cpu_cnt"], 4) if b["cpu_cnt"] else 0.0,
                            "memory_utilization_pct": round(b["mem_sum"] / b["mem_cnt"], 4) if b["mem_cnt"] else 0.0,
                            "memory_used_mb": 0.0,
                            "disk_iops": 0.0,
                            "storage_used_gb": round(b["storage_sum"] / b["storage_cnt"], 4) if b["storage_cnt"] else 0.0,
                            "network_in_mb": 0.0,
                            "network_out_mb": 0.0,
                            "active_instances": max(1, len(b["instances"])),
                            "queue_depth": 0,
                            "cache_hit_rate_pct": None,
                        }
                    )
                    rows_imported += 1
                    if len(batch) >= BATCH_SIZE:
                        session.bulk_insert_mappings(InfrastructureMetric, batch)
                        batch.clear()
                if batch:
                    session.bulk_insert_mappings(InfrastructureMetric, batch)

            if api_buckets:
                batch_api: list[dict[str, Any]] = []
                for (svc, endpoint, method, b_ts), ab in sorted(
                    api_buckets.items(), key=lambda x: x[0][3]
                ):
                    total_reqs = ab["count"]
                    errs = min(total_reqs, ab["err_count"])
                    ok_reqs = max(0, total_reqs - errs)
                    mean_lat = round(ab["rt_sum"] / ab["rt_cnt"], 4) if ab["rt_cnt"] else 0.0
                    if ok_reqs > 0 or errs == 0:
                        batch_api.append(
                            {
                                "simulation_run_id": sim_run.id,
                                "timestamp": b_ts,
                                "service_name": svc[:80],
                                "endpoint": endpoint,
                                "http_method": method,
                                "status_code": 200,
                                "request_count": max(1, ok_reqs),
                                "latency_ms": mean_lat,
                                "retry_count": 0,
                                "client_type": ab["client_type"],
                                "trace_id": ab["trace_id"] or f"trace-{rows_imported}",
                            }
                        )
                        rows_imported += 1
                    if errs > 0:
                        batch_api.append(
                            {
                                "simulation_run_id": sim_run.id,
                                "timestamp": b_ts,
                                "service_name": svc[:80],
                                "endpoint": endpoint,
                                "http_method": method,
                                "status_code": 500,
                                "request_count": errs,
                                "latency_ms": mean_lat,
                                "retry_count": 0,
                                "client_type": ab["client_type"],
                                "trace_id": ab["trace_id"] or f"trace-err-{rows_imported}",
                            }
                        )
                        rows_imported += 1
                    if len(batch_api) >= BATCH_SIZE:
                        session.bulk_insert_mappings(ApiRequestLog, batch_api)
                        batch_api.clear()
                if batch_api:
                    session.bulk_insert_mappings(ApiRequestLog, batch_api)

            if db_buckets:
                batch_db: list[dict[str, Any]] = []
                for (svc, b_ts), dbb in sorted(db_buckets.items(), key=lambda x: x[0][1]):
                    cnt = max(1, dbb["cnt"])
                    batch_db.append(
                        {
                            "simulation_run_id": sim_run.id,
                            "timestamp": b_ts,
                            "database_name": "imported_db",
                            "caller_service": svc[:80],
                            "query_fingerprint": "IMPORTED_AGGREGATE",
                            "query_type": "SQL",
                            "execution_count": dbb["exec_sum"],
                            "total_duration_ms": 0.0,
                            "mean_duration_ms": 0.0,
                            "rows_scanned": 0,
                            "active_connections": round(dbb["conn_sum"] / cnt),
                        }
                    )
                    rows_imported += 1
                    if len(batch_db) >= BATCH_SIZE:
                        session.bulk_insert_mappings(DatabaseQueryActivity, batch_db)
                        batch_db.clear()
                if batch_db:
                    session.bulk_insert_mappings(DatabaseQueryActivity, batch_db)

            provenance = {
                "source_provider": source_provider,
                "dataset_format": fmt,
                "file_kind": file_kind,
                "timestamp_anchor": f"Relative offsets anchored to {TRACE_EPOCH.isoformat()}",
                "bucket_minutes": config.bucket_minutes,
                "column_mapping": effective_mapping if fmt == "custom_mapped" else {},
                "disclaimer": (
                    "Offline analysis of imported trace. "
                    "Absent metrics, cloud bills, deployments, and commits are never fabricated."
                ),
            }

            imported_rec.simulation_run_id = sim_run.id
            imported_rec.dataset_format = fmt
            imported_rec.source_provider = source_provider
            imported_rec.status = "completed"
            imported_rec.rows_read = rows_read
            imported_rec.rows_imported = rows_imported
            imported_rec.rows_skipped = rows_skipped
            imported_rec.provenance_notes = provenance
            imported_rec.completed_at = datetime.now(timezone.utc)
            session.commit()

            return DatasetImportResult(
                imported_dataset_id=imported_rec.id,
                simulation_run_id=sim_run.id,
                dataset_format=fmt,
                source_provider=source_provider,
                rows_read=rows_read,
                rows_imported=rows_imported,
                rows_skipped=rows_skipped,
            )

    except DatasetValidationError as exc:
        imported_rec.status = "failed"
        imported_rec.error_message = str(exc)
        imported_rec.completed_at = datetime.now(timezone.utc)
        session.commit()
        raise
    except Exception as exc:
        imported_rec.status = "failed"
        imported_rec.error_message = f"Import failed: {type(exc).__name__}"
        imported_rec.completed_at = datetime.now(timezone.utc)
        session.commit()
        raise
