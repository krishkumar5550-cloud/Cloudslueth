"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { useSimulation } from "@/components/SimulationProvider";
import { EmptyPanel, ErrorPanel, LoadingPanel } from "@/components/StateViews";
import { StatusBadge } from "@/components/StatusBadge";
import {
  fetchIncidentContext,
  fetchIncidentEvidence,
  fetchIncidentInvestigations,
  fetchIncidents,
  fetchInvestigationReport,
  runDetectionForRun,
  startInvestigation,
} from "@/lib/api-client";
import type {
  AnomalyEvidence,
  Incident,
  IncidentContext,
  Investigation,
  InvestigationReport,
} from "@/lib/types";

const SEVERITY_ORDER: Record<string, number> = {
  critical: 4,
  high: 3,
  medium: 2,
  low: 1,
};

const PAGE_SIZE = 10;

export default function IncidentsPage() {
  const { selectedRunId, apiKey, user } = useSimulation();
  const [incidents, setIncidents] = useState<Incident[]>([]);
  const [detecting, setDetecting] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [search, setSearch] = useState("");
  const [debouncedSearch, setDebouncedSearch] = useState("");
  const [severityFilter, setSeverityFilter] = useState("all");
  const [statusFilter, setStatusFilter] = useState("all");
  const [sortBy, setSortBy] = useState<"newest" | "oldest" | "severity" | "z_score">("newest");
  const [page, setPage] = useState(0);

  const [selectedIncident, setSelectedIncident] = useState<Incident | null>(null);
  const [detailTab, setDetailTab] = useState<"report" | "evidence" | "metrics" | "logs" | "deployments">("report");
  const [detailLoading, setDetailLoading] = useState(false);
  const [detailError, setDetailError] = useState<string | null>(null);
  const [anomalyEvidence, setAnomalyEvidence] = useState<AnomalyEvidence[]>([]);
  const [contextData, setContextData] = useState<IncidentContext | null>(null);
  const [investigations, setInvestigations] = useState<Investigation[]>([]);
  const [report, setReport] = useState<InvestigationReport | null>(null);
  const [actionMsg, setActionMsg] = useState<{ kind: "ok" | "err"; text: string } | null>(null);
  const [investigating, setInvestigating] = useState(false);

  const loadIncidents = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const rows = await fetchIncidents({
        simulationRunId: selectedRunId,
        limit: 200,
      });
      setIncidents(rows);
      setPage(0);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load incidents.");
    } finally {
      setLoading(false);
    }
  }, [selectedRunId]);

  useEffect(() => {
    void loadIncidents();
  }, [loadIncidents]);

  const loadIncidentDetails = useCallback(async (inc: Incident) => {
    setSelectedIncident(inc);
    setDetailLoading(true);
    setDetailError(null);
    setActionMsg(null);
    try {
      const [ev, ctx, invs] = await Promise.all([
        fetchIncidentEvidence(inc.id),
        fetchIncidentContext(inc.id),
        fetchIncidentInvestigations(inc.id),
      ]);
      setAnomalyEvidence(ev);
      setContextData(ctx);
      setInvestigations(invs);

      const withReport = invs.find(
        (i) => i.status === "completed" || i.status === "insufficient_evidence"
      );
      if (withReport) {
        try {
          const rep = await fetchInvestigationReport(withReport.id);
          setReport(rep);
        } catch {
          setReport(null);
        }
      } else {
        setReport(null);
      }
    } catch (err) {
      setDetailError(
        err instanceof Error ? err.message : "Failed to load incident details."
      );
    } finally {
      setDetailLoading(false);
    }
  }, []);

  const handleRunDetection = async () => {
    if (!selectedRunId) return;
    setDetecting(true);
    setError(null);
    try {
      await runDetectionForRun(selectedRunId);
      await loadIncidents();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to run anomaly detection.");
    } finally {
      setDetecting(false);
    }
  };

  const handleRunInvestigation = async () => {
    if (!selectedIncident) return;
    setInvestigating(true);
    setActionMsg(null);
    try {
      const inv = await startInvestigation(
        selectedIncident.id,
        false,
        apiKey ? { apiKey } : undefined
      );
      setActionMsg({
        kind: "ok",
        text: `Investigation ${inv.id.slice(0, 8)} finished with status '${inv.status}'.`,
      });
      await loadIncidentDetails(selectedIncident);
    } catch (err) {
      setActionMsg({
        kind: "err",
        text: err instanceof Error ? err.message : "Failed to start investigation.",
      });
    } finally {
      setInvestigating(false);
    }
  };

  useEffect(() => {
    const timer = setTimeout(() => {
      setDebouncedSearch(search);
    }, 200);
    return () => clearTimeout(timer);
  }, [search]);

  const filtered = useMemo(() => {
    const q = debouncedSearch.trim().toLowerCase();
    return incidents
      .filter((i) => {
        if (severityFilter !== "all" && i.severity !== severityFilter) return false;
        if (statusFilter !== "all" && i.status !== statusFilter) return false;
        if (
          q &&
          !i.service_name.toLowerCase().includes(q) &&
          !i.title.toLowerCase().includes(q) &&
          !i.trigger_reason.toLowerCase().includes(q)
        ) {
          return false;
        }
        return true;
      })
      .sort((a, b) => {
        if (sortBy === "oldest") {
          return new Date(a.start_time).getTime() - new Date(b.start_time).getTime();
        }
        if (sortBy === "severity") {
          return (SEVERITY_ORDER[b.severity] ?? 0) - (SEVERITY_ORDER[a.severity] ?? 0);
        }
        if (sortBy === "z_score") {
          return b.peak_z_score - a.peak_z_score;
        }
        return new Date(b.start_time).getTime() - new Date(a.start_time).getTime();
      });
  }, [incidents, debouncedSearch, severityFilter, statusFilter, sortBy]);

  const totalPages = Math.max(1, Math.ceil(filtered.length / PAGE_SIZE));
  const paged = filtered.slice(page * PAGE_SIZE, (page + 1) * PAGE_SIZE);

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[#292F35] pb-3">
        <div>
          <h1 className="text-base font-semibold text-[#E8ECEF]">
            Incident Management
          </h1>
          <p className="text-xs text-[#929BA5]">
            Detected anomalies, multi-metric evidence, and AI root-cause investigation reports
          </p>
        </div>
        <div className="flex items-center gap-2">
          {user?.permissions.includes("detection:run") && selectedRunId && (
            <button
              type="button"
              disabled={detecting}
              onClick={() => void handleRunDetection()}
              className="rounded-sm border border-[#54B98B]/60 bg-[#54B98B]/15 px-3 py-1 font-mono text-xs text-[#54B98B] hover:bg-[#54B98B]/25 disabled:opacity-50"
            >
              {detecting ? "Detecting..." : "Run Anomaly Detection"}
            </button>
          )}
          <button
            type="button"
            onClick={() => void loadIncidents()}
            className="rounded-sm border border-[#292F35] bg-[#171B1F] px-3 py-1 font-mono text-xs text-[#E8ECEF] hover:bg-[#292F35]"
          >
            Refresh
          </button>
        </div>
      </div>

      {/* Filters */}
      <div className="grid grid-cols-1 gap-2 rounded-sm border border-[#292F35] bg-[#171B1F] p-3 sm:grid-cols-4">
        <input
          type="search"
          placeholder="Search service, title, reason..."
          value={search}
          onChange={(e) => {
            setSearch(e.target.value);
            setPage(0);
          }}
          className="rounded-sm border border-[#292F35] bg-[#0B0D0F] px-2.5 py-1.5 text-xs text-[#E8ECEF] placeholder-[#929BA5] focus:border-[#54B98B] focus:outline-none"
        />
        <select
          aria-label="Filter by severity"
          value={severityFilter}
          onChange={(e) => {
            setSeverityFilter(e.target.value);
            setPage(0);
          }}
          className="rounded-sm border border-[#292F35] bg-[#0B0D0F] px-2.5 py-1.5 font-mono text-xs text-[#E8ECEF]"
        >
          <option value="all">Severity: All</option>
          <option value="critical">Critical</option>
          <option value="high">High</option>
          <option value="medium">Medium</option>
          <option value="low">Low</option>
        </select>
        <select
          aria-label="Filter by status"
          value={statusFilter}
          onChange={(e) => {
            setStatusFilter(e.target.value);
            setPage(0);
          }}
          className="rounded-sm border border-[#292F35] bg-[#0B0D0F] px-2.5 py-1.5 font-mono text-xs text-[#E8ECEF]"
        >
          <option value="all">Status: All</option>
          <option value="open">Open</option>
          <option value="resolved">Resolved</option>
        </select>
        <select
          aria-label="Sort incidents"
          value={sortBy}
          onChange={(e) =>
            setSortBy(e.target.value as "newest" | "oldest" | "severity" | "z_score")
          }
          className="rounded-sm border border-[#292F35] bg-[#0B0D0F] px-2.5 py-1.5 font-mono text-xs text-[#E8ECEF]"
        >
          <option value="newest">Sort: Newest first</option>
          <option value="oldest">Sort: Oldest first</option>
          <option value="severity">Sort: Highest severity</option>
          <option value="z_score">Sort: Peak Z-score</option>
        </select>
      </div>

      {error && <ErrorPanel message={error} onRetry={() => void loadIncidents()} />}

      {loading ? (
        <LoadingPanel label="Loading detected incidents..." />
      ) : filtered.length === 0 ? (
        <EmptyPanel
          title="No Matching Incidents"
          description="No detected incidents match the current filters or dataset."
        />
      ) : (
        <div className="rounded-sm border border-[#292F35] bg-[#171B1F]">
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="border-b border-[#292F35] bg-[#111417] font-mono text-[11px] uppercase text-[#929BA5]">
                <tr>
                  <th className="px-4 py-2">Service</th>
                  <th className="px-4 py-2">Severity</th>
                  <th className="px-4 py-2">Status</th>
                  <th className="px-4 py-2">Start Time (UTC)</th>
                  <th className="px-4 py-2 text-right">Peak Z</th>
                  <th className="px-4 py-2">Summary</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#292F35]">
                {paged.map((inc) => {
                  const active = selectedIncident?.id === inc.id;
                  return (
                    <tr
                      key={inc.id}
                      onClick={() => void loadIncidentDetails(inc)}
                      className={`cursor-pointer transition ${
                        active ? "bg-[#292F35]/60" : "hover:bg-[#111417]/70"
                      }`}
                    >
                      <td className="px-4 py-2 font-mono text-[#E8ECEF]">
                        {inc.service_name}
                      </td>
                      <td className="px-4 py-2">
                        <StatusBadge value={inc.severity} />
                      </td>
                      <td className="px-4 py-2">
                        <StatusBadge value={inc.status} />
                      </td>
                      <td className="px-4 py-2 font-mono text-[11px] text-[#929BA5]">
                        {new Date(inc.start_time).toISOString().replace("T", " ").slice(0, 16)}
                      </td>
                      <td className="px-4 py-2 text-right font-mono">
                        {inc.peak_z_score.toFixed(2)}
                      </td>
                      <td className="max-w-xs truncate px-4 py-2 text-[#E8ECEF]">
                        {inc.title}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>

          <div className="flex items-center justify-between border-t border-[#292F35] px-4 py-2 font-mono text-[11px] text-[#929BA5]">
            <span>
              Showing {paged.length} of {filtered.length} incidents (Page {page + 1}/{totalPages})
            </span>
            <div className="flex gap-2">
              <button
                type="button"
                disabled={page === 0}
                onClick={() => setPage((p) => Math.max(0, p - 1))}
                className="rounded-sm border border-[#292F35] px-2.5 py-1 text-[#E8ECEF] disabled:opacity-40"
              >
                Prev
              </button>
              <button
                type="button"
                disabled={page + 1 >= totalPages}
                onClick={() => setPage((p) => Math.min(totalPages - 1, p + 1))}
                className="rounded-sm border border-[#292F35] px-2.5 py-1 text-[#E8ECEF] disabled:opacity-40"
              >
                Next
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Incident Detail Panel */}
      {selectedIncident && (
        <section className="rounded-sm border border-[#292F35] bg-[#171B1F] p-4 space-y-4">
          <div className="flex flex-wrap items-start justify-between gap-3 border-b border-[#292F35] pb-3">
            <div>
              <div className="flex flex-wrap items-center gap-2">
                <h2 className="text-sm font-semibold text-[#E8ECEF]">
                  {selectedIncident.title}
                </h2>
                <StatusBadge value={selectedIncident.severity} />
                <StatusBadge value={selectedIncident.status} />
              </div>
              <p className="mt-1 font-mono text-[11px] text-[#929BA5]">
                ID: {selectedIncident.id} · Service: {selectedIncident.service_name} · Detected:{" "}
                {new Date(selectedIncident.created_at).toISOString()}
              </p>
              <p className="mt-2 text-xs text-[#E8ECEF]/90">
                {selectedIncident.trigger_reason}
              </p>
            </div>

            <button
              type="button"
              onClick={() => void handleRunInvestigation()}
              disabled={investigating}
              className="rounded-sm border border-[#54B98B]/50 bg-[#54B98B]/10 px-3 py-1.5 font-mono text-xs text-[#54B98B] hover:bg-[#54B98B]/20 disabled:opacity-50"
            >
              {investigating ? "Investigating..." : "Run AI Investigation"}
            </button>
          </div>

          {actionMsg && (
            <div
              className={`rounded-sm border px-3 py-2 text-xs ${
                actionMsg.kind === "ok"
                  ? "border-[#54B98B]/40 bg-[#54B98B]/10 text-[#54B98B]"
                  : "border-[#EF625C]/40 bg-[#EF625C]/10 text-[#EF625C]"
              }`}
            >
              {actionMsg.text}
            </div>
          )}

          {detailError && <ErrorPanel message={detailError} />}

          {/* Tabs */}
          <div className="flex flex-wrap gap-1 border-b border-[#292F35] pb-2">
            {(
              [
                ["report", "Investigation Report"],
                ["evidence", `Anomaly Evidence (${anomalyEvidence.length})`],
                ["metrics", `Metrics (${contextData?.related_metrics.length ?? 0})`],
                ["logs", `Logs & DB (${(contextData?.related_logs.length ?? 0) + (contextData?.related_db_queries.length ?? 0)})`],
                ["deployments", `Deployments (${contextData?.related_deployments.length ?? 0})`],
              ] as const
            ).map(([key, label]) => (
              <button
                key={key}
                type="button"
                onClick={() => setDetailTab(key)}
                className={`rounded-sm px-3 py-1 font-mono text-xs ${
                  detailTab === key
                    ? "bg-[#292F35] text-[#E8ECEF]"
                    : "text-[#929BA5] hover:text-[#E8ECEF]"
                }`}
              >
                {label}
              </button>
            ))}
          </div>

          {detailLoading ? (
            <LoadingPanel label="Loading incident context and investigation..." />
          ) : detailTab === "report" ? (
            !report ? (
              <EmptyPanel
                title="No Investigation Report Yet"
                description={
                  investigations.length > 0
                    ? `Latest investigation status: ${investigations[0].status}${
                        investigations[0].error_message
                          ? ` — ${investigations[0].error_message}`
                          : ""
                      }`
                    : "Click 'Run AI Investigation' above to analyze metrics, logs, and deployments."
                }
              />
            ) : (
              <div className="space-y-4 text-xs">
                {report.investigation_status === "insufficient_evidence" && (
                  <div className="rounded-sm border border-[#F0A34A]/50 bg-[#F0A34A]/10 p-3 text-[#F0A34A]">
                    <strong>Insufficient Evidence:</strong> {report.likely_root_cause}
                  </div>
                )}

                <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
                  <div className="rounded-sm border border-[#292F35] bg-[#111417] p-3">
                    <div className="font-mono text-[10px] uppercase text-[#929BA5]">
                      Observed Anomaly
                    </div>
                    <p className="mt-1 text-[#E8ECEF]">
                      {report.structured_report.observed_anomaly}
                    </p>
                  </div>
                  <div className="rounded-sm border border-[#292F35] bg-[#111417] p-3">
                    <div className="font-mono text-[10px] uppercase text-[#929BA5]">
                      Historical Baseline
                    </div>
                    <p className="mt-1 text-[#E8ECEF]">
                      {report.structured_report.historical_baseline}
                    </p>
                  </div>
                </div>

                <div className="grid grid-cols-1 gap-3 md:grid-cols-3">
                  <div className="rounded-sm border border-[#292F35] bg-[#111417] p-3 md:col-span-2">
                    <div className="font-mono text-[10px] uppercase text-[#929BA5]">
                      Likely Root Cause
                    </div>
                    <p className="mt-1 font-medium text-[#E8ECEF]">
                      {report.likely_root_cause}
                    </p>
                    <p className="mt-2 text-[#929BA5]">
                      <span className="font-mono text-[10px] uppercase">Next step:</span>{" "}
                      {report.recommended_next_step}
                    </p>
                  </div>
                  <div className="rounded-sm border border-[#292F35] bg-[#111417] p-3 space-y-1.5">
                    <div className="flex items-center justify-between">
                      <span className="font-mono text-[10px] uppercase text-[#929BA5]">
                        Confidence
                      </span>
                      <StatusBadge value={report.confidence_level} />
                    </div>
                    <div className="font-mono text-sm text-[#E8ECEF]">
                      Score: {(report.confidence_score * 100).toFixed(0)}%
                    </div>
                    <p className="text-[11px] text-[#929BA5]">
                      {report.confidence_explanation}
                    </p>
                    <div className="border-t border-[#292F35] pt-1.5 font-mono text-[11px] text-[#E8ECEF]">
                      Est. Additional Cost: ${report.estimated_additional_cost_usd.toFixed(4)}
                    </div>
                  </div>
                </div>

                {/* Facts vs Hypotheses */}
                <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
                  <div className="rounded-sm border border-[#292F35] bg-[#111417] p-3">
                    <div className="mb-2 font-mono text-[10px] uppercase text-[#54B98B]">
                      Verified Facts (Directly Observed)
                    </div>
                    {report.structured_report.facts.length === 0 ? (
                      <p className="text-[#929BA5]">No verified facts recorded.</p>
                    ) : (
                      <ul className="space-y-2">
                        {report.structured_report.facts.map((f, idx) => (
                          <li key={idx} className="border-l-2 border-[#54B98B] pl-2">
                            <p className="text-[#E8ECEF]">{f.statement}</p>
                            <p className="mt-0.5 font-mono text-[10px] text-[#929BA5]">
                              Sources: {f.evidence_source_ids.join(", ") || "None"}
                            </p>
                          </li>
                        ))}
                      </ul>
                    )}
                  </div>

                  <div className="rounded-sm border border-[#292F35] bg-[#111417] p-3">
                    <div className="mb-2 font-mono text-[10px] uppercase text-[#F0A34A]">
                      Hypotheses & Alternative Explanations
                    </div>
                    <ul className="space-y-2">
                      {report.structured_report.hypotheses.map((h, idx) => (
                        <li key={idx} className="border-l-2 border-[#F0A34A] pl-2">
                          <p className="text-[#E8ECEF]">{h.statement}</p>
                          <p className="mt-0.5 font-mono text-[10px] text-[#929BA5]">
                            {h.kind} · supported={String(h.is_supported)}
                          </p>
                        </li>
                      ))}
                    </ul>
                    {report.structured_report.alternative_explanations.length > 0 && (
                      <div className="mt-3 border-t border-[#292F35] pt-2">
                        <div className="font-mono text-[10px] uppercase text-[#929BA5]">
                          Alternative Explanations
                        </div>
                        <ul className="mt-1 list-disc pl-4 text-[#929BA5]">
                          {report.structured_report.alternative_explanations.map((alt, i) => (
                            <li key={i}>{alt}</li>
                          ))}
                        </ul>
                      </div>
                    )}
                  </div>
                </div>

                <div className="rounded-sm border border-[#292F35] bg-[#111417] p-3">
                  <div className="font-mono text-[10px] uppercase text-[#929BA5]">
                    Verified Evidence Source IDs
                  </div>
                  <p className="mt-1 break-all font-mono text-[11px] text-[#E8ECEF]">
                    {report.evidence_source_ids.join(", ") || "None"}
                  </p>
                </div>
              </div>
            )
          ) : detailTab === "evidence" ? (
            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead className="border-b border-[#292F35] bg-[#111417] font-mono text-[11px] uppercase text-[#929BA5]">
                  <tr>
                    <th className="px-3 py-2">Timestamp</th>
                    <th className="px-3 py-2">Metric</th>
                    <th className="px-3 py-2 text-right">Baseline</th>
                    <th className="px-3 py-2 text-right">Observed</th>
                    <th className="px-3 py-2 text-right">Z-Score</th>
                    <th className="px-3 py-2">Explanation</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[#292F35]">
                  {anomalyEvidence.map((ev) => (
                    <tr key={ev.id}>
                      <td className="px-3 py-2 font-mono text-[11px] text-[#929BA5]">
                        {new Date(ev.timestamp).toISOString().slice(11, 19)}
                      </td>
                      <td className="px-3 py-2 font-mono text-[#E8ECEF]">{ev.metric_name}</td>
                      <td className="px-3 py-2 text-right font-mono">{ev.baseline_median.toFixed(2)}</td>
                      <td className="px-3 py-2 text-right font-mono text-[#F0A34A]">
                        {ev.observed_value.toFixed(2)}
                      </td>
                      <td className="px-3 py-2 text-right font-mono">{ev.z_score.toFixed(2)}</td>
                      <td className="px-3 py-2 text-[#929BA5]">{ev.explanation}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : detailTab === "metrics" ? (
            <div className="overflow-x-auto">
              <table className="w-full text-left font-mono text-[11px]">
                <thead className="border-b border-[#292F35] bg-[#111417] text-[#929BA5]">
                  <tr>
                    <th className="px-3 py-2">Timestamp</th>
                    <th className="px-3 py-2 text-right">CPU %</th>
                    <th className="px-3 py-2 text-right">Mem %</th>
                    <th className="px-3 py-2 text-right">IOPS</th>
                    <th className="px-3 py-2 text-right">Cache Hit %</th>
                    <th className="px-3 py-2 text-right">Queue</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[#292F35]">
                  {(contextData?.related_metrics ?? []).map((m) => (
                    <tr key={m.id}>
                      <td className="px-3 py-1.5 text-[#929BA5]">{m.timestamp}</td>
                      <td className="px-3 py-1.5 text-right">{m.cpu_utilization_pct}</td>
                      <td className="px-3 py-1.5 text-right">{m.memory_utilization_pct}</td>
                      <td className="px-3 py-1.5 text-right">{m.disk_iops}</td>
                      <td className="px-3 py-1.5 text-right">{m.cache_hit_rate_pct ?? "—"}</td>
                      <td className="px-3 py-1.5 text-right">{m.queue_depth}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : detailTab === "logs" ? (
            <div className="space-y-3">
              <div className="overflow-x-auto">
                <table className="w-full text-left font-mono text-[11px]">
                  <thead className="border-b border-[#292F35] bg-[#111417] text-[#929BA5]">
                    <tr>
                      <th className="px-3 py-2">Time</th>
                      <th className="px-3 py-2">Endpoint</th>
                      <th className="px-3 py-2">Status</th>
                      <th className="px-3 py-2 text-right">Reqs</th>
                      <th className="px-3 py-2 text-right">Retries</th>
                      <th className="px-3 py-2 text-right">Latency</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[#292F35]">
                    {(contextData?.related_logs ?? []).map((l) => (
                      <tr key={l.id}>
                        <td className="px-3 py-1.5 text-[#929BA5]">{l.timestamp}</td>
                        <td className="px-3 py-1.5">
                          {l.http_method} {l.endpoint}
                        </td>
                        <td className="px-3 py-1.5">
                          <span className={l.status_code >= 400 ? "text-[#EF625C]" : "text-[#54B98B]"}>
                            {l.status_code}
                          </span>
                        </td>
                        <td className="px-3 py-1.5 text-right">{l.request_count}</td>
                        <td className="px-3 py-1.5 text-right">{l.retry_count}</td>
                        <td className="px-3 py-1.5 text-right">{l.latency_ms} ms</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          ) : (
            <div className="space-y-2">
              {(contextData?.related_deployments ?? []).length === 0 ? (
                <p className="text-xs text-[#929BA5]">
                  No deployments recorded for {selectedIncident.service_name} near this incident.
                </p>
              ) : (
                (contextData?.related_deployments ?? []).map((d) => (
                  <div
                    key={d.id}
                    className="rounded-sm border border-[#292F35] bg-[#111417] p-3 font-mono text-xs"
                  >
                    <div className="flex justify-between">
                      <span className="text-[#E8ECEF]">
                        {d.deployment_id} ({d.version})
                      </span>
                      <span className="text-[#929BA5]">{d.deployed_at}</span>
                    </div>
                    <p className="mt-1 text-[11px] text-[#929BA5]">
                      Commit {d.commit_sha.slice(0, 8)} by {d.deployed_by}:{" "}
                      {d.commit_message ?? "No message"}
                    </p>
                  </div>
                ))
              )}
            </div>
          )}
        </section>
      )}
    </div>
  );
}
