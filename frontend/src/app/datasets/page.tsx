"use client";

import { Fragment, useCallback, useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import { useSimulation } from "@/components/SimulationProvider";
import { EmptyPanel, ErrorPanel, LoadingPanel } from "@/components/StateViews";
import { StatusBadge } from "@/components/StatusBadge";
import {
  deleteImportedDataset,
  deleteSimulationRun,
  fetchImportedDatasets,
  importPublicDataset,
  previewPublicDataset,
  seedDemoDataset,
} from "@/lib/api-client";
import type { DatasetPreview, ImportedDataset } from "@/lib/types";

const MAX_CLIENT_BYTES = 100 * 1024 * 1024;
const ALLOWED_EXT_RE = /\.(csv|csv\.gz|jsonl|jsonl\.gz|ndjson|ndjson\.gz)$/i;

const MAPPING_TARGETS = [
  { key: "timestamp", label: "Timestamp (Required for Custom)" },
  { key: "service_name", label: "Service Name" },
  { key: "metric_name", label: "Metric Name (Long Format)" },
  { key: "metric_value", label: "Metric Value (Long Format)" },
  { key: "cpu_utilization", label: "CPU Utilization (% or 0-1)" },
  { key: "memory_utilization", label: "Memory Utilization (% or 0-1)" },
  { key: "latency_ms", label: "Latency (ms)" },
  { key: "request_count", label: "Request Volume" },
  { key: "error_count", label: "Error Count" },
  { key: "db_queries", label: "Database Queries" },
  { key: "db_connections", label: "Database Connections" },
  { key: "storage_used_gb", label: "Storage Used (GB)" },
];

interface UnifiedDatasetRow {
  rowKey: string;
  datasetId: string | null;
  runId: string | null;
  name: string;
  dataType: "real_public" | "synthetic";
  source: string;
  format: string;
  status: string;
  createdAt: string;
  recordsLabel: string;
  ownerUserId: string | null;
  errorMessage: string | null;
  details: Record<string, unknown>;
}

export default function DatasetsPage() {
  const { user, runs, selectedRunId, setSelectedRunId, refreshShell } = useSimulation();
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  const [datasets, setDatasets] = useState<ImportedDataset[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [file, setFile] = useState<File | null>(null);
  const [name, setName] = useState("");
  const [datasetFormat, setDatasetFormat] = useState("auto");
  const [sampleEveryN, setSampleEveryN] = useState(1);
  const [maxRows, setMaxRows] = useState(100000);
  const [bucketMinutes, setBucketMinutes] = useState(5);
  const [serviceFilter, setServiceFilter] = useState("");

  const [preview, setPreview] = useState<DatasetPreview | null>(null);
  const [mapping, setMapping] = useState<Record<string, string>>({});
  const [previewing, setPreviewing] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [seedingDemo, setSeedingDemo] = useState(false);
  const [deletingKey, setDeletingKey] = useState<string | null>(null);
  const [expandedKey, setExpandedKey] = useState<string | null>(null);
  const [uploadMsg, setUploadMsg] = useState<{ kind: "ok" | "err"; text: string } | null>(null);

  const canImport = user?.permissions.includes("detection:run") ?? false;
  const isAdmin = user?.roles.includes("admin") ?? false;

  const loadDatasets = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const rows = await fetchImportedDatasets();
      setDatasets(rows);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load data sources.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadDatasets();
  }, [loadDatasets]);

  const unifiedRows = useMemo<UnifiedDatasetRow[]>(() => {
    const byRunId = new Map<string, ImportedDataset>();
    const rows: UnifiedDatasetRow[] = [];

    for (const d of datasets) {
      if (d.simulation_run_id) {
        byRunId.set(d.simulation_run_id, d);
      }
      const linkedRun = runs.find((r) => r.id === d.simulation_run_id);
      const isSynth =
        d.dataset_format === "synthetic_simulator" ||
        linkedRun?.data_source_type === "synthetic";
      rows.push({
        rowKey: `ds-${d.id}`,
        datasetId: d.id,
        runId: d.simulation_run_id,
        name: linkedRun?.name ?? d.original_filename,
        dataType: isSynth ? "synthetic" : "real_public",
        source: d.source_provider,
        format: d.dataset_format,
        status: d.status,
        createdAt: d.created_at,
        recordsLabel: `${d.rows_imported.toLocaleString()} imported (${d.rows_read.toLocaleString()} read, ${d.rows_skipped.toLocaleString()} skipped)`,
        ownerUserId: d.owner_user_id ?? null,
        errorMessage: d.error_message,
        details: {
          original_filename: d.original_filename,
          bucket_minutes: d.bucket_minutes,
          sample_every_n: d.sample_every_n,
          service_filter: d.service_filter,
          provenance_notes: d.provenance_notes,
        },
      });
    }

    for (const r of runs) {
      if (byRunId.has(r.id)) continue;
      rows.push({
        rowKey: `run-${r.id}`,
        datasetId: null,
        runId: r.id,
        name: r.name,
        dataType: r.data_source_type === "real_public" ? "real_public" : "synthetic",
        source:
          r.source_dataset_name ??
          (r.data_source_type === "real_public"
            ? "Public Infrastructure Trace"
            : "CloudSleuth Synthetic Simulator"),
        format: r.data_source_type === "real_public" ? "real_trace" : "synthetic_simulator",
        status: "completed",
        createdAt: r.created_at,
        recordsLabel: `${r.interval_minutes}-min buckets (${new Date(r.start_time).toLocaleDateString()} – ${new Date(r.end_time).toLocaleDateString()})`,
        ownerUserId: null,
        errorMessage: null,
        details: {
          seed: r.seed,
          is_control: r.is_control,
          start_time: r.start_time,
          end_time: r.end_time,
          pricing_assumptions: r.pricing_assumptions,
        },
      });
    }

    return rows;
  }, [datasets, runs]);

  const runPreviewForFile = async (selectedFile: File) => {
    if (!ALLOWED_EXT_RE.test(selectedFile.name)) {
      setUploadMsg({
        kind: "err",
        text: "Unsupported file type. Choose a .csv, .csv.gz, .jsonl, or .jsonl.gz file.",
      });
      return;
    }
    if (selectedFile.size === 0) {
      setUploadMsg({ kind: "err", text: "The selected file is empty." });
      return;
    }
    if (selectedFile.size > MAX_CLIENT_BYTES) {
      setUploadMsg({ kind: "err", text: "File exceeds the 100 MB upload limit." });
      return;
    }

    setPreviewing(true);
    setUploadMsg(null);
    try {
      const fd = new FormData();
      fd.append("file", selectedFile);
      const res = await previewPublicDataset(fd);
      setPreview(res);
      setMapping(res.suggested_mapping ?? {});
      setDatasetFormat(res.detected_format || "auto");
    } catch (err) {
      setPreview(null);
      setUploadMsg({
        kind: "err",
        text: err instanceof Error ? err.message : "Preview failed.",
      });
    } finally {
      setPreviewing(false);
    }
  };

  const handleFilePicked = (selectedFile: File | null) => {
    setFile(selectedFile);
    setPreview(null);
    setMapping({});
    if (selectedFile) {
      if (!name.trim()) {
        setName(selectedFile.name.replace(/\.(csv|jsonl|ndjson|gz)+$/gi, ""));
      }
      void runPreviewForFile(selectedFile);
    }
  };

  const handleImport = async (e: FormEvent) => {
    e.preventDefault();
    if (!canImport) {
      setUploadMsg({
        kind: "err",
        text: "Your account has the 'viewer' role. Importing datasets requires 'operator' or 'admin'.",
      });
      return;
    }
    if (!file) {
      fileInputRef.current?.click();
      return;
    }
    setUploading(true);
    setUploadMsg(null);
    try {
      const formData = new FormData();
      formData.append("file", file);
      formData.append("name", name.trim() || file.name.replace(/\.(csv|jsonl|ndjson|gz)+$/gi, ""));
      formData.append("dataset_format", datasetFormat);
      formData.append("sample_every_n", String(sampleEveryN));
      formData.append("max_rows", String(maxRows));
      formData.append("bucket_minutes", String(bucketMinutes));
      if (serviceFilter.trim()) {
        formData.append("service_filter", serviceFilter.trim());
      }
      if (datasetFormat === "custom_mapped" || Object.keys(mapping).length > 0) {
        formData.append("column_mapping", JSON.stringify(mapping));
      }

      const imported = await importPublicDataset(formData);
      setUploadMsg({
        kind: "ok",
        text: `Imported ${imported.rows_imported} aggregated records from ${imported.source_provider} (${imported.dataset_format}).`,
      });
      setFile(null);
      setPreview(null);
      setName("");
      if (fileInputRef.current) fileInputRef.current.value = "";
      await refreshShell();
      if (imported.simulation_run_id) {
        setSelectedRunId(imported.simulation_run_id);
      }
      await loadDatasets();
    } catch (err) {
      setUploadMsg({
        kind: "err",
        text: err instanceof Error ? err.message : "Dataset import failed.",
      });
    } finally {
      setUploading(false);
    }
  };

  const handleDelete = async (row: UnifiedDatasetRow) => {
    if (!window.confirm(`Delete dataset '${row.name}' and all its metrics/incidents?`)) {
      return;
    }
    setDeletingKey(row.rowKey);
    setUploadMsg(null);
    try {
      if (row.datasetId) {
        await deleteImportedDataset(row.datasetId);
      } else if (row.runId) {
        await deleteSimulationRun(row.runId);
      }
      setUploadMsg({ kind: "ok", text: `Deleted dataset '${row.name}'.` });
      await refreshShell();
      await loadDatasets();
    } catch (err) {
      setUploadMsg({
        kind: "err",
        text: err instanceof Error ? err.message : "Failed to delete dataset.",
      });
    } finally {
      setDeletingKey(null);
    }
  };

  const handleSeedDemo = async () => {
    if (!canImport) {
      setUploadMsg({
        kind: "err",
        text: "Your account has the 'viewer' role. Loading synthetic demo datasets requires 'operator' or 'admin'.",
      });
      return;
    }
    setSeedingDemo(true);
    setUploadMsg(null);
    try {
      const res = await seedDemoDataset();
      setUploadMsg({ kind: "ok", text: res.message });
      await refreshShell();
      setSelectedRunId(res.simulation_run_id);
      await loadDatasets();
    } catch (err) {
      setUploadMsg({
        kind: "err",
        text: err instanceof Error ? err.message : "Failed to load synthetic demo dataset.",
      });
    } finally {
      setSeedingDemo(false);
    }
  };

  return (
    <div className="space-y-5">
      {/* Header + Primary Actions */}
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[#292F35] pb-3">
        <div>
          <h1 className="text-base font-semibold text-[#E8ECEF]">
            Data Sources
          </h1>
          <p className="text-xs text-[#929BA5]">
            Upload CSV/JSONL traces, preview and map columns, or load the synthetic demo dataset
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <input
            ref={fileInputRef}
            type="file"
            accept=".csv,.jsonl,.ndjson,.gz"
            onChange={(e) => handleFilePicked(e.target.files?.[0] ?? null)}
            className="hidden"
          />
          <button
            type="button"
            disabled={!canImport || previewing || uploading}
            title={canImport ? "Select a local CSV or JSONL trace file" : "Requires operator or admin role"}
            onClick={() => fileInputRef.current?.click()}
            className="rounded-sm border border-[#54B98B]/60 bg-[#54B98B]/15 px-3 py-1.5 font-mono text-xs font-medium text-[#54B98B] hover:bg-[#54B98B]/25 disabled:cursor-not-allowed disabled:opacity-50"
          >
            {previewing ? "Reading File..." : "Upload Dataset"}
          </button>
          <button
            type="button"
            disabled={!canImport || seedingDemo}
            title={canImport ? "Generate or load the synthetic demo dataset" : "Requires operator or admin role"}
            onClick={() => void handleSeedDemo()}
            className="rounded-sm border border-[#F0A34A]/60 bg-[#F0A34A]/10 px-3 py-1.5 font-mono text-xs font-medium text-[#F0A34A] hover:bg-[#F0A34A]/20 disabled:cursor-not-allowed disabled:opacity-50"
          >
            {seedingDemo ? "Loading Demo..." : "Load Synthetic Demo Dataset"}
          </button>
          <button
            type="button"
            onClick={() => {
              void refreshShell();
              void loadDatasets();
            }}
            className="rounded-sm border border-[#292F35] bg-[#171B1F] px-3 py-1.5 font-mono text-xs text-[#E8ECEF] hover:bg-[#292F35]"
          >
            Refresh
          </button>
        </div>
      </div>

      {/* Role restriction notice for Viewer */}
      {!canImport && (
        <div className="rounded-sm border border-[#F0A34A]/40 bg-[#F0A34A]/10 px-3 py-2 text-xs text-[#F0A34A]">
          <strong>Read-Only Viewer Role:</strong> Your account currently has the{" "}
          <span className="font-mono uppercase">{user?.roles.join(", ") || "viewer"}</span> role.
          Uploading, seeding, and deleting datasets require <span className="font-mono">operator</span> or{" "}
          <span className="font-mono">admin</span> permissions (enforced on the backend). Ask an administrator
          to upgrade your role in Users &amp; RBAC or via the backend CLI.
        </div>
      )}

      {/* Data integrity notice */}
      <div className="rounded-sm border border-[#292F35] bg-[#111417] px-3 py-2 text-[11px] text-[#929BA5]">
        <strong className="text-[#E8ECEF]">Data Integrity Guarantee:</strong> Uploaded traces are
        marked as <span className="font-mono text-[#54B98B]">REAL PUBLIC DATA</span>, while simulator runs
        are marked <span className="font-mono text-[#F0A34A]">SYNTHETIC DATA</span>. Missing metrics,
        cloud bills, deployments, and commits are never fabricated.
      </div>

      {/* Status message */}
      {uploadMsg && (
        <div
          className={`rounded-sm border px-3 py-2 text-xs ${
            uploadMsg.kind === "ok"
              ? "border-[#54B98B]/40 bg-[#54B98B]/10 text-[#54B98B]"
              : "border-[#EF625C]/40 bg-[#EF625C]/10 text-[#EF625C]"
          }`}
        >
          {uploadMsg.text}
        </div>
      )}

      {/* Staging / Preview / Column Mapping Panel (shown when a file is picked) */}
      {file && (
        <section className="space-y-4 rounded-sm border border-[#54B98B]/40 bg-[#171B1F] p-4">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[#292F35] pb-2">
            <div>
              <h2 className="text-xs font-semibold uppercase tracking-wider text-[#E8ECEF]">
                Staged File: <span className="font-mono text-[#54B98B]">{file.name}</span> (
                {(file.size / 1024).toFixed(1)} KB)
              </h2>
            </div>
            <button
              type="button"
              onClick={() => handleFilePicked(null)}
              className="font-mono text-[11px] text-[#929BA5] hover:text-[#E8ECEF]"
            >
              Clear File
            </button>
          </div>

          <form onSubmit={(e) => void handleImport(e)} className="grid grid-cols-1 gap-3 text-xs md:grid-cols-3">
            <div>
              <label className="block font-mono text-[10px] uppercase text-[#929BA5]">
                Dataset Name
              </label>
              <input
                type="text"
                required
                value={name}
                onChange={(e) => setName(e.target.value)}
                className="mt-1 w-full rounded-sm border border-[#292F35] bg-[#0B0D0F] px-2.5 py-1.5 text-[#E8ECEF]"
              />
            </div>

            <div>
              <label className="block font-mono text-[10px] uppercase text-[#929BA5]">
                Trace Format
              </label>
              <select
                value={datasetFormat}
                onChange={(e) => setDatasetFormat(e.target.value)}
                className="mt-1 w-full rounded-sm border border-[#292F35] bg-[#0B0D0F] px-2.5 py-1.5 font-mono text-[#E8ECEF]"
              >
                <option value="auto">Auto-detect</option>
                <option value="alibaba_ms_resource">Alibaba 2021 MSResource</option>
                <option value="alibaba_ms_callgraph">Alibaba 2021 MSCallGraph</option>
                <option value="alibaba_node">Alibaba 2021 Node</option>
                <option value="azure_vm_cpu">Azure Public Dataset VM CPU</option>
                <option value="custom_mapped">Custom Column Mapping</option>
              </select>
            </div>

            <div>
              <label className="block font-mono text-[10px] uppercase text-[#929BA5]">
                Aggregation Bucket (Minutes)
              </label>
              <input
                type="number"
                min={1}
                max={60}
                value={bucketMinutes}
                onChange={(e) => setBucketMinutes(Number(e.target.value) || 5)}
                className="mt-1 w-full rounded-sm border border-[#292F35] bg-[#0B0D0F] px-2.5 py-1.5 font-mono text-[#E8ECEF]"
              />
            </div>

            <div>
              <label className="block font-mono text-[10px] uppercase text-[#929BA5]">
                Sample Every N Rows
              </label>
              <input
                type="number"
                min={1}
                max={1000}
                value={sampleEveryN}
                onChange={(e) => setSampleEveryN(Number(e.target.value) || 1)}
                className="mt-1 w-full rounded-sm border border-[#292F35] bg-[#0B0D0F] px-2.5 py-1.5 font-mono text-[#E8ECEF]"
              />
            </div>

            <div>
              <label className="block font-mono text-[10px] uppercase text-[#929BA5]">
                Max Rows to Read
              </label>
              <input
                type="number"
                min={1}
                max={1000000}
                value={maxRows}
                onChange={(e) => setMaxRows(Number(e.target.value) || 100000)}
                className="mt-1 w-full rounded-sm border border-[#292F35] bg-[#0B0D0F] px-2.5 py-1.5 font-mono text-[#E8ECEF]"
              />
            </div>

            <div>
              <label className="block font-mono text-[10px] uppercase text-[#929BA5]">
                Optional Service Filter
              </label>
              <input
                type="text"
                placeholder="e.g., MS_101,MS_204"
                value={serviceFilter}
                onChange={(e) => setServiceFilter(e.target.value)}
                className="mt-1 w-full rounded-sm border border-[#292F35] bg-[#0B0D0F] px-2.5 py-1.5 font-mono text-[#E8ECEF]"
              />
            </div>

            {preview && datasetFormat === "custom_mapped" && (
              <div className="md:col-span-3 grid grid-cols-1 gap-2 rounded-sm border border-[#292F35] bg-[#111417] p-3 sm:grid-cols-3">
                {MAPPING_TARGETS.map((t) => (
                  <div key={t.key}>
                    <label className="block font-mono text-[10px] uppercase text-[#929BA5]">
                      {t.label}
                    </label>
                    <select
                      value={mapping[t.key] ?? ""}
                      onChange={(e) =>
                        setMapping((prev) => ({ ...prev, [t.key]: e.target.value }))
                      }
                      className="mt-1 w-full rounded-sm border border-[#292F35] bg-[#0B0D0F] px-2 py-1 font-mono text-[11px] text-[#E8ECEF]"
                    >
                      <option value="">-- Unmapped --</option>
                      {preview.columns.map((c) => (
                        <option key={c} value={c}>
                          {c}
                        </option>
                      ))}
                    </select>
                  </div>
                ))}
              </div>
            )}

            <div className="md:col-span-3 flex items-center justify-end gap-2">
              <button
                type="button"
                disabled={previewing}
                onClick={() => void runPreviewForFile(file)}
                className="rounded-sm border border-[#292F35] bg-[#111417] px-3 py-1.5 font-mono text-xs text-[#E8ECEF] hover:bg-[#292F35]"
              >
                {previewing ? "Refreshing Preview..." : "Refresh Preview"}
              </button>
              <button
                type="submit"
                disabled={uploading || !canImport}
                className="rounded-sm border border-[#54B98B]/60 bg-[#54B98B]/20 px-4 py-1.5 font-mono text-xs font-medium text-[#54B98B] hover:bg-[#54B98B]/30 disabled:opacity-50"
              >
                {uploading ? "Importing..." : "Confirm & Import Dataset"}
              </button>
            </div>
          </form>

          {preview && (
            <div className="space-y-2 border-t border-[#292F35] pt-3">
              <div className="font-mono text-[11px] text-[#929BA5]">
                Preview ({preview.columns.length} columns · detected{" "}
                <span className="text-[#54B98B]">{preview.detected_format}</span>):
              </div>
              <div className="overflow-x-auto rounded-sm border border-[#292F35]">
                <table className="w-full text-left font-mono text-[11px]">
                  <thead className="border-b border-[#292F35] bg-[#111417] text-[#929BA5]">
                    <tr>
                      {preview.columns.map((c) => (
                        <th key={c} className="px-2.5 py-1.5">
                          {c}
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[#292F35]">
                    {preview.sample_rows.slice(0, 5).map((r, idx) => (
                      <tr key={idx}>
                        {preview.columns.map((c) => (
                          <td key={c} className="px-2.5 py-1 text-[#E8ECEF]">
                            {String(r[c] ?? "")}
                          </td>
                        ))}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}
        </section>
      )}

      {error && <ErrorPanel message={error} onRetry={() => void loadDatasets()} />}

      {/* Unified Dataset Catalog Table */}
      {loading && unifiedRows.length === 0 ? (
        <LoadingPanel label="Loading data sources..." />
      ) : unifiedRows.length === 0 ? (
        <EmptyPanel
          title="No Datasets Available"
          description="Click 'Upload Dataset' to import a CSV/JSONL trace or click 'Load Synthetic Demo Dataset' to generate sample infrastructure data."
        />
      ) : (
        <section className="rounded-sm border border-[#292F35] bg-[#171B1F]">
          <div className="border-b border-[#292F35] px-4 py-2.5">
            <h2 className="text-xs font-semibold uppercase tracking-wider text-[#E8ECEF]">
              Available Datasets ({unifiedRows.length})
            </h2>
          </div>
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="border-b border-[#292F35] bg-[#111417] font-mono text-[11px] uppercase text-[#929BA5]">
                <tr>
                  <th className="px-4 py-2">Dataset</th>
                  <th className="px-4 py-2">Type & Source</th>
                  <th className="px-4 py-2">Records</th>
                  <th className="px-4 py-2">Status</th>
                  <th className="px-4 py-2">Created</th>
                  <th className="px-4 py-2 text-right">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#292F35] font-mono">
                {unifiedRows.map((row) => {
                  const isActive = row.runId !== null && row.runId === selectedRunId;
                  const canDelete =
                    canImport &&
                    (isAdmin || (user?.user_id && row.ownerUserId === user.user_id));
                  const isExpanded = expandedKey === row.rowKey;

                  return (
                    <Fragment key={row.rowKey}>
                      <tr className="hover:bg-[#111417]/60">
                        <td className="px-4 py-2.5">
                          <div className="flex items-center gap-2">
                            <span className="text-[#E8ECEF]">{row.name}</span>
                            {isActive && (
                              <span className="rounded-sm border border-[#54B98B]/50 bg-[#54B98B]/15 px-1.5 py-0.5 text-[10px] text-[#54B98B]">
                                ACTIVE
                              </span>
                            )}
                          </div>
                          {row.errorMessage && (
                            <div className="mt-1 text-[11px] text-[#EF625C]">{row.errorMessage}</div>
                          )}
                        </td>
                        <td className="px-4 py-2.5">
                          <span
                            className={`inline-block rounded-sm border px-1.5 py-0.5 text-[10px] uppercase ${
                              row.dataType === "real_public"
                                ? "border-[#54B98B]/50 bg-[#54B98B]/10 text-[#54B98B]"
                                : "border-[#F0A34A]/50 bg-[#F0A34A]/10 text-[#F0A34A]"
                            }`}
                          >
                            {row.dataType === "real_public" ? "Real Public" : "Synthetic"}
                          </span>
                          <div className="mt-1 text-[11px] text-[#929BA5]">{row.source}</div>
                        </td>
                        <td className="px-4 py-2.5 text-[11px] text-[#E8ECEF]">
                          {row.recordsLabel}
                        </td>
                        <td className="px-4 py-2.5">
                          <StatusBadge value={row.status} />
                        </td>
                        <td className="px-4 py-2.5 text-[11px] text-[#929BA5]">
                          {new Date(row.createdAt).toLocaleString()}
                        </td>
                        <td className="px-4 py-2.5 text-right space-x-1.5 whitespace-nowrap">
                          {row.runId && !isActive && (
                            <button
                              type="button"
                              onClick={() => setSelectedRunId(row.runId)}
                              className="rounded-sm border border-[#54B98B]/50 bg-[#54B98B]/10 px-2 py-1 text-[11px] text-[#54B98B] hover:bg-[#54B98B]/20"
                            >
                              Select
                            </button>
                          )}
                          <button
                            type="button"
                            onClick={() => setExpandedKey(isExpanded ? null : row.rowKey)}
                            className="rounded-sm border border-[#292F35] bg-[#111417] px-2 py-1 text-[11px] text-[#E8ECEF] hover:bg-[#292F35]"
                          >
                            {isExpanded ? "Hide" : "Details"}
                          </button>
                          {canDelete && (
                            <button
                              type="button"
                              disabled={deletingKey === row.rowKey}
                              onClick={() => void handleDelete(row)}
                              className="rounded-sm border border-[#EF625C]/50 bg-[#EF625C]/10 px-2 py-1 text-[11px] text-[#EF625C] hover:bg-[#EF625C]/20 disabled:opacity-50"
                            >
                              {deletingKey === row.rowKey ? "Deleting..." : "Delete"}
                            </button>
                          )}
                        </td>
                      </tr>
                      {isExpanded && (
                        <tr key={`${row.rowKey}-details`} className="bg-[#0B0D0F]/70">
                          <td colSpan={6} className="px-4 py-3 text-[11px] text-[#929BA5]">
                            <div className="mb-1 text-[#E8ECEF]">
                              Format: <span className="text-[#54B98B]">{row.format}</span>
                              {row.runId && (
                                <span className="ml-4">Run ID: {row.runId}</span>
                              )}
                            </div>
                            <pre className="overflow-x-auto whitespace-pre-wrap text-[11px] text-[#929BA5]">
                              {JSON.stringify(row.details, null, 2)}
                            </pre>
                          </td>
                        </tr>
                      )}
                    </Fragment>
                  );
                })}
              </tbody>
            </table>
          </div>
        </section>
      )}
    </div>
  );
}
