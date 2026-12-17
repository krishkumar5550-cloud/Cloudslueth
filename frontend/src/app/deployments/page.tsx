"use client";

import { useCallback, useEffect, useState } from "react";
import { useSimulation } from "@/components/SimulationProvider";
import { EmptyPanel, ErrorPanel, LoadingPanel } from "@/components/StateViews";
import { StatusBadge } from "@/components/StatusBadge";
import { fetchDeployments } from "@/lib/api-client";
import type { DeploymentDetail } from "@/lib/types";

export default function DeploymentsPage() {
  const { selectedRunId } = useSimulation();
  const [deployments, setDeployments] = useState<DeploymentDetail[]>([]);
  const [serviceFilter, setServiceFilter] = useState("");
  const [selected, setSelected] = useState<DeploymentDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const loadDeployments = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const rows = await fetchDeployments({
        simulationRunId: selectedRunId,
        serviceName: serviceFilter || undefined,
        limit: 100,
      });
      setDeployments(rows);
      setSelected((prev) =>
        prev ? rows.find((r) => r.id === prev.id) ?? rows[0] ?? null : rows[0] ?? null
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load deployments.");
    } finally {
      setLoading(false);
    }
  }, [selectedRunId, serviceFilter]);

  useEffect(() => {
    void loadDeployments();
  }, [loadDeployments]);

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[#292F35] pb-3">
        <div>
          <h1 className="text-base font-semibold text-[#E8ECEF]">
            Deployments & Commit History
          </h1>
          <p className="text-xs text-[#929BA5]">
            Production rollout timeline, commit diffs, and temporally nearby incidents
          </p>
        </div>

        <div className="flex items-center gap-2">
          <select
            aria-label="Filter deployments by service"
            value={serviceFilter}
            onChange={(e) => setServiceFilter(e.target.value)}
            className="rounded-sm border border-[#292F35] bg-[#111417] px-2.5 py-1 font-mono text-xs text-[#E8ECEF]"
          >
            <option value="">All Services</option>
            <option value="api-gateway">api-gateway</option>
            <option value="catalog-api">catalog-api</option>
            <option value="orders-api">orders-api</option>
            <option value="checkout-api">checkout-api</option>
            <option value="billing-reconciler">billing-reconciler</option>
            <option value="log-compactor">log-compactor</option>
          </select>
          <button
            type="button"
            onClick={() => void loadDeployments()}
            className="rounded-sm border border-[#292F35] bg-[#171B1F] px-3 py-1 font-mono text-xs text-[#E8ECEF] hover:bg-[#292F35]"
          >
            Refresh
          </button>
        </div>
      </div>

      {error && <ErrorPanel message={error} onRetry={() => void loadDeployments()} />}

      {loading ? (
        <LoadingPanel label="Loading deployment history..." />
      ) : deployments.length === 0 ? (
        <EmptyPanel
          title="No Deployments Recorded"
          description="No deployments match the selected service or dataset."
        />
      ) : (
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
          <div className="rounded-sm border border-[#292F35] bg-[#171B1F] lg:col-span-2">
            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead className="border-b border-[#292F35] bg-[#111417] font-mono text-[11px] uppercase text-[#929BA5]">
                  <tr>
                    <th className="px-3 py-2">Deployed At (UTC)</th>
                    <th className="px-3 py-2">Service</th>
                    <th className="px-3 py-2">Version</th>
                    <th className="px-3 py-2">Commit</th>
                    <th className="px-3 py-2">Nearby Incidents</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[#292F35]">
                  {deployments.map((d) => {
                    const active = selected?.id === d.id;
                    return (
                      <tr
                        key={d.id}
                        onClick={() => setSelected(d)}
                        className={`cursor-pointer transition ${
                          active ? "bg-[#292F35]/60" : "hover:bg-[#111417]/70"
                        }`}
                      >
                        <td className="px-3 py-2 font-mono text-[11px] text-[#929BA5]">
                          {new Date(d.deployed_at).toISOString().replace("T", " ").slice(0, 16)}
                        </td>
                        <td className="px-3 py-2 font-mono text-[#E8ECEF]">{d.service_name}</td>
                        <td className="px-3 py-2 font-mono text-[#E8ECEF]">{d.version}</td>
                        <td className="px-3 py-2 font-mono text-[11px] text-[#929BA5]">
                          {d.commit_sha.slice(0, 8)}
                        </td>
                        <td className="px-3 py-2">
                          {d.temporally_nearby_incidents.length > 0 ? (
                            <StatusBadge value="warning" />
                          ) : (
                            <span className="font-mono text-[11px] text-[#929BA5]">0</span>
                          )}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </div>

          {/* Detail panel */}
          <section className="rounded-sm border border-[#292F35] bg-[#171B1F] p-4 space-y-3">
            {!selected ? (
              <p className="text-xs text-[#929BA5]">Select a deployment to inspect details.</p>
            ) : (
              <>
                <div className="border-b border-[#292F35] pb-2">
                  <div className="font-mono text-xs font-semibold text-[#E8ECEF]">
                    {selected.deployment_id}
                  </div>
                  <div className="mt-0.5 font-mono text-[11px] text-[#929BA5]">
                    {selected.service_name} · {selected.version} · {selected.environment}
                  </div>
                </div>

                <dl className="space-y-1.5 font-mono text-xs">
                  <div>
                    <dt className="text-[10px] uppercase text-[#929BA5]">Commit SHA</dt>
                    <dd className="break-all text-[11px] text-[#E8ECEF]">{selected.commit_sha}</dd>
                  </div>
                  <div>
                    <dt className="text-[10px] uppercase text-[#929BA5]">Author / Deployed By</dt>
                    <dd className="text-[#E8ECEF]">
                      {selected.commit_author ?? selected.deployed_by}
                    </dd>
                  </div>
                  <div>
                    <dt className="text-[10px] uppercase text-[#929BA5]">Commit Message</dt>
                    <dd className="font-sans text-[#E8ECEF]">
                      {selected.commit_message ?? "No commit message available"}
                    </dd>
                  </div>
                  <div>
                    <dt className="text-[10px] uppercase text-[#929BA5]">Changed-File Metadata</dt>
                    <dd className="text-[#929BA5]">
                      {selected.files_changed ?? 0} files · +{selected.lines_added ?? 0} / -
                      {selected.lines_deleted ?? 0} lines
                    </dd>
                  </div>
                </dl>

                <div className="border-t border-[#292F35] pt-3">
                  <div className="font-mono text-[10px] uppercase text-[#929BA5]">
                    Temporally Nearby Incidents (±4h)
                  </div>
                  <p className="mt-0.5 text-[11px] text-[#929BA5]">
                    Temporal proximity does not prove causation; verify with investigation evidence.
                  </p>
                  {selected.temporally_nearby_incidents.length === 0 ? (
                    <p className="mt-2 text-xs text-[#929BA5]">None in ±4h window.</p>
                  ) : (
                    <div className="mt-2 space-y-2">
                      {selected.temporally_nearby_incidents.map((inc) => (
                        <div
                          key={inc.id}
                          className="rounded-sm border border-[#292F35] bg-[#111417] p-2 text-xs"
                        >
                          <div className="flex items-center justify-between">
                            <span className="font-mono text-[11px] text-[#E8ECEF]">
                              {inc.service_name}
                            </span>
                            <StatusBadge value={inc.severity} />
                          </div>
                          <p className="mt-1 text-[11px] text-[#929BA5]">{inc.title}</p>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              </>
            )}
          </section>
        </div>
      )}
    </div>
  );
}
