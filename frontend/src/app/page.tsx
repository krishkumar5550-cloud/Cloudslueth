"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { useSimulation } from "@/components/SimulationProvider";
import { EmptyPanel, ErrorPanel, LoadingPanel } from "@/components/StateViews";
import { StatusBadge } from "@/components/StatusBadge";
import { TimeSeriesChart } from "@/components/charts/TimeSeriesChart";
import {
  fetchIncidents,
  fetchInvestigations,
  fetchOverview,
  fetchProposals,
} from "@/lib/api-client";
import type {
  Incident,
  Investigation,
  OverviewResponse,
  RemediationProposal,
} from "@/lib/types";

const TIME_RANGES = [
  { label: "24h", hours: 24 },
  { label: "72h", hours: 72 },
  { label: "7d", hours: 168 },
  { label: "14d (All)", hours: null },
];

export default function OverviewPage() {
  const { selectedRunId } = useSimulation();
  const [hours, setHours] = useState<number | null>(null);
  const [overview, setOverview] = useState<OverviewResponse | null>(null);
  const [recentIncidents, setRecentIncidents] = useState<Incident[]>([]);
  const [recentInvestigations, setRecentInvestigations] = useState<Investigation[]>([]);
  const [pendingProposals, setPendingProposals] = useState<RemediationProposal[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const loadData = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [ov, incs, invs, props] = await Promise.all([
        fetchOverview({ simulationRunId: selectedRunId, hours }),
        fetchIncidents({ simulationRunId: selectedRunId, limit: 5 }),
        fetchInvestigations({ simulationRunId: selectedRunId, limit: 5 }),
        fetchProposals({ simulationRunId: selectedRunId, status: "pending_approval", limit: 5 }),
      ]);
      setOverview(ov);
      setRecentIncidents(incs);
      setRecentInvestigations(invs);
      setPendingProposals(props);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load overview telemetry.");
    } finally {
      setLoading(false);
    }
  }, [selectedRunId, hours]);

  useEffect(() => {
    void loadData();
  }, [loadData]);

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[#292F35] pb-3">
        <div>
          <h1 className="text-base font-semibold text-[#E8ECEF]">
            Operational Overview
          </h1>
          <p className="text-xs text-[#929BA5]">
            Real-time infrastructure telemetry, anomaly status, and spending
            {overview?.run_name ? ` — ${overview.run_name}` : ""}
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <div className="inline-flex rounded-sm border border-[#292F35] bg-[#111417]">
            {TIME_RANGES.map((tr) => (
              <button
                key={tr.label}
                type="button"
                onClick={() => setHours(tr.hours)}
                className={`px-2.5 py-1 font-mono text-[11px] transition ${
                  hours === tr.hours
                    ? "bg-[#171B1F] text-[#E8ECEF]"
                    : "text-[#929BA5] hover:text-[#E8ECEF]"
                }`}
              >
                {tr.label}
              </button>
            ))}
          </div>
          <button
            type="button"
            onClick={() => void loadData()}
            disabled={loading}
            className="rounded-sm border border-[#292F35] bg-[#171B1F] px-3 py-1 font-mono text-xs text-[#E8ECEF] hover:bg-[#292F35] disabled:opacity-50"
          >
            {loading ? "Refreshing..." : "Refresh"}
          </button>
        </div>
      </div>

      {error && <ErrorPanel message={error} onRetry={() => void loadData()} />}

      {loading && !overview ? (
        <LoadingPanel label="Loading operational overview..." />
      ) : !overview || !overview.simulation_run_id ? (
        <EmptyPanel
          title="No Simulation Dataset Available"
          description="Generate a synthetic infrastructure dataset using the simulator CLI to populate metrics, logs, and incidents."
        />
      ) : (
        <>
          {/* KPI Strip */}
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-6">
            <KpiCard
              label="Total Cost (Sim)"
              value={`$${overview.total_cost_usd.toFixed(2)}`}
              sub="Simulated spend"
            />
            <KpiCard
              label="Current Hourly"
              value={`$${overview.current_hourly_spend_usd.toFixed(3)}`}
              sub="Latest hour"
            />
            <KpiCard
              label="Est. Daily Spend"
              value={`$${overview.estimated_daily_spend_usd.toFixed(2)}`}
              sub="24h run-rate"
            />
            <KpiCard
              label="Active Incidents"
              value={String(overview.active_incidents)}
              tone={overview.active_incidents > 0 ? "warning" : "healthy"}
              sub={`${overview.critical_incidents} critical`}
            />
            <KpiCard
              label="Service Health"
              value={`${overview.services_healthy}/${overview.services_healthy + overview.services_degraded}`}
              tone={overview.services_degraded > 0 ? "warning" : "healthy"}
              sub={`${overview.services_degraded} degraded`}
            />
            <KpiCard
              label="Pending Approvals"
              value={String(overview.pending_remediation_approvals)}
              tone={overview.pending_remediation_approvals > 0 ? "warning" : "neutral"}
              sub="Remediation queue"
            />
          </div>

          {/* 4 Charts */}
          <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
            <TimeSeriesChart
              title="Infrastructure Cost Over Time"
              data={overview.cost_series.map((c) => ({
                timestamp: c.timestamp,
                cost: c.total_cost_usd,
              }))}
              series={[{ key: "cost", label: "Hourly Cost", color: "#54B98B" }]}
              unitLabel="USD / hr"
              formatValue={(v) => `$${v.toFixed(2)}`}
            />
            <TimeSeriesChart
              title="API Request Volume"
              data={overview.traffic_series.map((t) => ({
                timestamp: t.timestamp,
                requests: t.request_count,
              }))}
              series={[{ key: "requests", label: "Requests", color: "#E8ECEF" }]}
              unitLabel="req / hr"
              formatValue={(v) => Math.round(v).toLocaleString()}
            />
            <TimeSeriesChart
              title="API Error Rate"
              data={overview.traffic_series.map((t) => ({
                timestamp: t.timestamp,
                error_pct: Number((t.error_rate * 100).toFixed(2)),
              }))}
              series={[{ key: "error_pct", label: "Error Rate", color: "#EF625C" }]}
              unitLabel="%"
              formatValue={(v) => `${v.toFixed(1)}%`}
            />
            <TimeSeriesChart
              title="Compute CPU & Memory Usage"
              data={overview.compute_series.map((c) => ({
                timestamp: c.timestamp,
                cpu: c.avg_cpu_pct,
                mem: c.avg_memory_pct,
              }))}
              series={[
                { key: "cpu", label: "Avg CPU", color: "#F0A34A" },
                { key: "mem", label: "Avg Memory", color: "#54B98B" },
              ]}
              unitLabel="%"
              formatValue={(v) => `${v.toFixed(1)}%`}
            />
          </div>

          {/* Service Health Table */}
          <section className="rounded-sm border border-[#292F35] bg-[#171B1F]">
            <div className="border-b border-[#292F35] px-4 py-2.5">
              <h2 className="text-xs font-semibold uppercase tracking-wider text-[#E8ECEF]">
                Service Health Matrix
              </h2>
            </div>
            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead className="border-b border-[#292F35] bg-[#111417] font-mono text-[11px] uppercase text-[#929BA5]">
                  <tr>
                    <th className="px-4 py-2">Service</th>
                    <th className="px-4 py-2">Status</th>
                    <th className="px-4 py-2 text-right">CPU</th>
                    <th className="px-4 py-2 text-right">Memory</th>
                    <th className="px-4 py-2 text-right">Requests</th>
                    <th className="px-4 py-2 text-right">Error Rate</th>
                    <th className="px-4 py-2 text-right">Hourly Cost</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[#292F35]">
                  {overview.service_health.map((svc) => (
                    <tr key={svc.service_name} className="hover:bg-[#111417]/60">
                      <td className="px-4 py-2 font-mono text-[#E8ECEF]">
                        {svc.service_name}{" "}
                        <span className="text-[10px] text-[#929BA5]">
                          ({svc.resource_type})
                        </span>
                      </td>
                      <td className="px-4 py-2">
                        <StatusBadge value={svc.status} />
                      </td>
                      <td className="px-4 py-2 text-right font-mono">
                        {svc.cpu_utilization_pct.toFixed(1)}%
                      </td>
                      <td className="px-4 py-2 text-right font-mono">
                        {svc.memory_utilization_pct.toFixed(1)}%
                      </td>
                      <td className="px-4 py-2 text-right font-mono">
                        {svc.request_volume.toLocaleString()}
                      </td>
                      <td className="px-4 py-2 text-right font-mono">
                        {(svc.error_rate * 100).toFixed(2)}%
                      </td>
                      <td className="px-4 py-2 text-right font-mono">
                        ${svc.hourly_cost_usd.toFixed(4)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>

          {/* Bottom 3 operational feeds */}
          <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
            <FeedPanel
              title="Recent Anomaly Detections"
              linkHref="/incidents"
              linkLabel="View all"
              emptyText="No anomalies detected."
            >
              {recentIncidents.map((inc) => (
                <div key={inc.id} className="border-b border-[#292F35] py-2 last:border-b-0">
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-mono text-xs text-[#E8ECEF]">
                      {inc.service_name}
                    </span>
                    <StatusBadge value={inc.severity} />
                  </div>
                  <p className="mt-1 truncate text-[11px] text-[#929BA5]">{inc.title}</p>
                </div>
              ))}
            </FeedPanel>

            <FeedPanel
              title="Recent Investigations"
              linkHref="/incidents"
              linkLabel="Open incidents"
              emptyText="No investigations run yet."
            >
              {recentInvestigations.map((inv) => (
                <div key={inv.id} className="border-b border-[#292F35] py-2 last:border-b-0">
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-mono text-[11px] text-[#E8ECEF]">
                      {inv.id.slice(0, 8)}
                    </span>
                    <StatusBadge value={inv.status} />
                  </div>
                  <p className="mt-1 font-mono text-[11px] text-[#929BA5]">
                    {inv.provider_name} / {inv.model_name}
                  </p>
                </div>
              ))}
            </FeedPanel>

            <FeedPanel
              title="Pending Remediation Approvals"
              linkHref="/remediation"
              linkLabel="Review queue"
              emptyText="No proposals awaiting approval."
            >
              {pendingProposals.map((prop) => (
                <div key={prop.id} className="border-b border-[#292F35] py-2 last:border-b-0">
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-mono text-xs text-[#E8ECEF]">
                      {prop.action_type}
                    </span>
                    <StatusBadge value={prop.status} />
                  </div>
                  <p className="mt-1 truncate text-[11px] text-[#929BA5]">
                    {prop.affected_service} — {prop.confidence_level} confidence
                  </p>
                </div>
              ))}
            </FeedPanel>
          </div>
        </>
      )}
    </div>
  );
}

function KpiCard({
  label,
  value,
  sub,
  tone = "neutral",
}: {
  label: string;
  value: string;
  sub: string;
  tone?: "healthy" | "warning" | "critical" | "neutral";
}) {
  const valueColor =
    tone === "healthy"
      ? "text-[#54B98B]"
      : tone === "warning"
      ? "text-[#F0A34A]"
      : tone === "critical"
      ? "text-[#EF625C]"
      : "text-[#E8ECEF]";
  return (
    <div className="rounded-sm border border-[#292F35] bg-[#171B1F] p-3">
      <div className="font-mono text-[10px] uppercase tracking-wider text-[#929BA5]">
        {label}
      </div>
      <div className={`mt-1 font-mono text-lg font-semibold ${valueColor}`}>
        {value}
      </div>
      <div className="mt-0.5 text-[11px] text-[#929BA5]">{sub}</div>
    </div>
  );
}

function FeedPanel({
  title,
  linkHref,
  linkLabel,
  emptyText,
  children,
}: {
  title: string;
  linkHref: string;
  linkLabel: string;
  emptyText: string;
  children: React.ReactNode[];
}) {
  return (
    <section className="rounded-sm border border-[#292F35] bg-[#171B1F] p-4">
      <div className="mb-2 flex items-center justify-between border-b border-[#292F35] pb-2">
        <h3 className="text-xs font-semibold uppercase tracking-wider text-[#E8ECEF]">
          {title}
        </h3>
        <Link
          href={linkHref}
          className="font-mono text-[11px] text-[#54B98B] hover:underline"
        >
          {linkLabel} →
        </Link>
      </div>
      {children.length === 0 ? (
        <p className="py-3 text-xs text-[#929BA5]">{emptyText}</p>
      ) : (
        <div>{children}</div>
      )}
    </section>
  );
}
