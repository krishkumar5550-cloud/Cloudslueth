"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { useSimulation } from "@/components/SimulationProvider";
import { EmptyPanel, ErrorPanel, LoadingPanel } from "@/components/StateViews";
import { StatusBadge } from "@/components/StatusBadge";
import { BarBreakdownChart } from "@/components/charts/BarBreakdownChart";
import { TimeSeriesChart } from "@/components/charts/TimeSeriesChart";
import { fetchCostIntelligence } from "@/lib/api-client";
import type { CostIntelligenceResponse } from "@/lib/types";

const TIME_RANGES = [
  { label: "24h", hours: 24 },
  { label: "72h", hours: 72 },
  { label: "7d", hours: 168 },
  { label: "14d (All)", hours: null },
];

export default function CostIntelligencePage() {
  const { selectedRunId } = useSimulation();
  const [hours, setHours] = useState<number | null>(null);
  const [data, setData] = useState<CostIntelligenceResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const loadCosts = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await fetchCostIntelligence({
        simulationRunId: selectedRunId,
        hours,
      });
      setData(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load cost intelligence.");
    } finally {
      setLoading(false);
    }
  }, [selectedRunId, hours]);

  useEffect(() => {
    void loadCosts();
  }, [loadCosts]);

  const costChartData = useMemo(
    () =>
      data?.cost_over_time.map((p) => ({
        timestamp: p.timestamp,
        cost: p.total_cost_usd,
      })) ?? [],
    [data]
  );

  const serviceBreakdownItems = useMemo(
    () =>
      data?.service_breakdown.map((s) => ({
        label: s.service_name,
        sublabel: s.service_category,
        value: s.total_cost_usd,
        sharePct: s.share_pct,
      })) ?? [],
    [data]
  );

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[#292F35] pb-3">
        <div>
          <h1 className="text-base font-semibold text-[#E8ECEF]">
            Cost Intelligence
          </h1>
          <p className="text-xs text-[#929BA5]">
            Simulated infrastructure spending, incident cost impact, and pricing model assumptions
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <div className="inline-flex rounded-sm border border-[#292F35] bg-[#111417]">
            {TIME_RANGES.map((tr) => (
              <button
                key={tr.label}
                type="button"
                onClick={() => setHours(tr.hours)}
                className={`px-2.5 py-1 font-mono text-[11px] ${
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
            onClick={() => void loadCosts()}
            className="rounded-sm border border-[#292F35] bg-[#171B1F] px-3 py-1 font-mono text-xs text-[#E8ECEF] hover:bg-[#292F35]"
          >
            Refresh
          </button>
        </div>
      </div>

      <div className="rounded-sm border border-[#292F35] bg-[#111417] px-3 py-2 text-[11px] text-[#929BA5]">
        <strong className="text-[#E8ECEF]">Simulation Pricing Notice:</strong> All costs and
        30-day projections below are derived from explicit CloudSleuth simulator pricing
        assumptions, not live cloud provider billing invoices.
      </div>

      {error && <ErrorPanel message={error} onRetry={() => void loadCosts()} />}

      {loading && !data ? (
        <LoadingPanel label="Loading cost intelligence..." />
      ) : !data || !data.simulation_run_id ? (
        <EmptyPanel
          title="No Cost Records Found"
          description="Select or generate a simulation dataset to inspect cost trends."
        />
      ) : (
        <>
          <div className="grid grid-cols-2 gap-3 lg:grid-cols-5">
            <CostKpi label="Total Simulated Cost" value={`$${data.total_cost_usd.toFixed(2)}`} />
            <CostKpi label="Avg Daily Cost" value={`$${data.daily_cost_usd.toFixed(2)}`} />
            <CostKpi label="Avg Hourly Cost" value={`$${data.hourly_cost_usd.toFixed(4)}`} />
            <CostKpi
              label="Est. Monthly Projection"
              value={`$${data.estimated_monthly_projection_usd.toFixed(2)}`}
              sub="30-day linear estimate"
            />
            <CostKpi
              label="Incident Additional Cost"
              value={`$${data.incident_additional_cost_usd.toFixed(2)}`}
              sub="From completed investigations"
              highlight={data.incident_additional_cost_usd > 0}
            />
          </div>

          <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
            <TimeSeriesChart
              title="Cost Over Time"
              data={costChartData}
              series={[{ key: "cost", label: "Hourly Cost", color: "#54B98B" }]}
              unitLabel="USD / hr"
              formatValue={(v) => `$${v.toFixed(2)}`}
            />

            <BarBreakdownChart
              title="Service & Category Cost Breakdown"
              items={serviceBreakdownItems}
            />
          </div>

          {/* Cost Comparison Table */}
          <section className="rounded-sm border border-[#292F35] bg-[#171B1F]">
            <div className="border-b border-[#292F35] px-4 py-2.5">
              <h2 className="text-xs font-semibold uppercase tracking-wider text-[#E8ECEF]">
                Service Cost Comparison
              </h2>
            </div>
            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead className="border-b border-[#292F35] bg-[#111417] font-mono text-[11px] uppercase text-[#929BA5]">
                  <tr>
                    <th className="px-4 py-2">Service</th>
                    <th className="px-4 py-2">Category</th>
                    <th className="px-4 py-2 text-right">Avg Hourly</th>
                    <th className="px-4 py-2 text-right">Total Cost</th>
                    <th className="px-4 py-2 text-right">Share</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[#292F35] font-mono">
                  {data.service_breakdown.map((row, idx) => (
                    <tr key={`${row.service_name}-${row.service_category}-${idx}`}>
                      <td className="px-4 py-2 text-[#E8ECEF]">{row.service_name}</td>
                      <td className="px-4 py-2 text-[#929BA5]">{row.service_category}</td>
                      <td className="px-4 py-2 text-right">${row.avg_hourly_cost_usd.toFixed(4)}</td>
                      <td className="px-4 py-2 text-right text-[#E8ECEF]">
                        ${row.total_cost_usd.toFixed(2)}
                      </td>
                      <td className="px-4 py-2 text-right text-[#929BA5]">
                        {row.share_pct.toFixed(1)}%
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>

          <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
            {/* Incident Cost Analysis */}
            <section className="rounded-sm border border-[#292F35] bg-[#171B1F] p-4">
              <h2 className="mb-3 text-xs font-semibold uppercase tracking-wider text-[#E8ECEF]">
                Incident-Related Cost Analysis (Estimated)
              </h2>
              {data.incident_costs.length === 0 ? (
                <p className="text-xs text-[#929BA5]">No incidents recorded in this dataset.</p>
              ) : (
                <div className="overflow-x-auto">
                  <table className="w-full text-left font-mono text-xs">
                    <thead className="border-b border-[#292F35] text-[11px] text-[#929BA5]">
                      <tr>
                        <th className="py-1.5">Service</th>
                        <th className="py-1.5">Severity</th>
                        <th className="py-1.5 text-right">Est. Extra Cost</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-[#292F35]">
                      {data.incident_costs.map((ic) => (
                        <tr key={ic.incident_id}>
                          <td className="py-2 text-[#E8ECEF]">{ic.service_name}</td>
                          <td className="py-2">
                            <StatusBadge value={ic.severity} />
                          </td>
                          <td className="py-2 text-right text-[#F0A34A]">
                            ${ic.estimated_additional_cost_usd.toFixed(4)}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </section>

            {/* Pricing Assumptions */}
            <section className="rounded-sm border border-[#292F35] bg-[#171B1F] p-4">
              <h2 className="mb-3 text-xs font-semibold uppercase tracking-wider text-[#E8ECEF]">
                Simulator Pricing Assumptions (USD)
              </h2>
              <dl className="divide-y divide-[#292F35] font-mono text-xs">
                {Object.entries(data.pricing_assumptions).map(([k, v]) => (
                  <div key={k} className="flex items-center justify-between py-1.5">
                    <dt className="text-[#929BA5]">{k}</dt>
                    <dd className="text-[#E8ECEF]">${Number(v).toFixed(5)}</dd>
                  </div>
                ))}
              </dl>
            </section>
          </div>
        </>
      )}
    </div>
  );
}

function CostKpi({
  label,
  value,
  sub,
  highlight = false,
}: {
  label: string;
  value: string;
  sub?: string;
  highlight?: boolean;
}) {
  return (
    <div className="rounded-sm border border-[#292F35] bg-[#171B1F] p-3">
      <div className="font-mono text-[10px] uppercase tracking-wider text-[#929BA5]">
        {label}
      </div>
      <div
        className={`mt-1 font-mono text-lg font-semibold ${
          highlight ? "text-[#F0A34A]" : "text-[#E8ECEF]"
        }`}
      >
        {value}
      </div>
      {sub && <div className="mt-0.5 text-[11px] text-[#929BA5]">{sub}</div>}
    </div>
  );
}
