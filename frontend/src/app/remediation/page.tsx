"use client";

import { useCallback, useEffect, useState } from "react";
import { useSimulation } from "@/components/SimulationProvider";
import { EmptyPanel, ErrorPanel, LoadingPanel } from "@/components/StateViews";
import { StatusBadge } from "@/components/StatusBadge";
import {
  approveProposal,
  createProposal,
  executeProposal,
  fetchInvestigations,
  fetchProposalDetail,
  fetchProposals,
  rejectProposal,
} from "@/lib/api-client";
import type {
  Investigation,
  RemediationProposal,
  RemediationProposalDetail,
} from "@/lib/types";

const STATUS_TABS = [
  { key: "all", label: "All" },
  { key: "pending_approval", label: "Pending Approval" },
  { key: "approved", label: "Approved" },
  { key: "completed", label: "Completed" },
  { key: "rejected", label: "Rejected" },
  { key: "verification_failed", label: "Verification Failed" },
  { key: "failed", label: "Failed" },
];

export default function RemediationPage() {
  const { selectedRunId, operatorName, apiKey, user } = useSimulation();
  const canPropose = user?.permissions.includes("remediation:propose") ?? false;
  const canApprove = user?.permissions.includes("remediation:approve") ?? false;
  const canExecute = user?.permissions.includes("remediation:execute") ?? false;
  const [proposals, setProposals] = useState<RemediationProposal[]>([]);
  const [completedInvs, setCompletedInvs] = useState<Investigation[]>([]);
  const [selectedInvId, setSelectedInvId] = useState("");
  const [statusFilter, setStatusFilter] = useState("all");
  const [selectedDetail, setSelectedDetail] = useState<RemediationProposalDetail | null>(null);
  const [rejectReason, setRejectReason] = useState("");
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [feedback, setFeedback] = useState<{ kind: "ok" | "err"; text: string } | null>(null);

  const loadProposals = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [props, invs] = await Promise.all([
        fetchProposals({
          simulationRunId: selectedRunId,
          status: statusFilter === "all" ? undefined : statusFilter,
          limit: 100,
        }),
        fetchInvestigations({ simulationRunId: selectedRunId, limit: 50 }),
      ]);
      setProposals(props);
      const eligible = invs.filter((i) => i.status === "completed");
      setCompletedInvs(eligible);
      if (!selectedInvId && eligible.length > 0) {
        setSelectedInvId(eligible[0].id);
      }
      if (props.length > 0) {
        const targetId =
          selectedDetail && props.some((p) => p.id === selectedDetail.id)
            ? selectedDetail.id
            : props[0].id;
        const det = await fetchProposalDetail(targetId);
        setSelectedDetail(det);
      } else {
        setSelectedDetail(null);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load remediation proposals.");
    } finally {
      setLoading(false);
    }
  }, [selectedRunId, statusFilter]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    void loadProposals();
  }, [loadProposals]);

  const selectProposal = async (id: string) => {
    setFeedback(null);
    try {
      const det = await fetchProposalDetail(id);
      setSelectedDetail(det);
    } catch (err) {
      setFeedback({
        kind: "err",
        text: err instanceof Error ? err.message : "Failed to load proposal details.",
      });
    }
  };

  const authOpts = apiKey ? { apiKey } : undefined;

  const handleCreateProposal = async () => {
    if (!selectedInvId) return;
    setBusy(true);
    setFeedback(null);
    try {
      const created = await createProposal(selectedInvId, authOpts);
      setFeedback({
        kind: "ok",
        text: `Created proposal ${created.id.slice(0, 8)} (${created.action_type}).`,
      });
      await loadProposals();
      await selectProposal(created.id);
    } catch (err) {
      setFeedback({
        kind: "err",
        text: err instanceof Error ? err.message : "Failed to create proposal.",
      });
    } finally {
      setBusy(false);
    }
  };

  const handleApprove = async () => {
    if (!selectedDetail) return;
    setBusy(true);
    setFeedback(null);
    try {
      await approveProposal(selectedDetail.id, operatorName || "oncall.operator", authOpts);
      setFeedback({ kind: "ok", text: `Proposal approved by ${operatorName}.` });
      await loadProposals();
      await selectProposal(selectedDetail.id);
    } catch (err) {
      setFeedback({
        kind: "err",
        text: err instanceof Error ? err.message : "Approval failed.",
      });
    } finally {
      setBusy(false);
    }
  };

  const handleReject = async () => {
    if (!selectedDetail) return;
    setBusy(true);
    setFeedback(null);
    try {
      await rejectProposal(
        selectedDetail.id,
        operatorName || "oncall.operator",
        rejectReason || "Rejected by operator",
        authOpts
      );
      setRejectReason("");
      setFeedback({ kind: "ok", text: `Proposal rejected by ${operatorName}.` });
      await loadProposals();
      await selectProposal(selectedDetail.id);
    } catch (err) {
      setFeedback({
        kind: "err",
        text: err instanceof Error ? err.message : "Rejection failed.",
      });
    } finally {
      setBusy(false);
    }
  };

  const handleExecute = async () => {
    if (!selectedDetail) return;
    setBusy(true);
    setFeedback(null);
    try {
      const exe = await executeProposal(
        selectedDetail.id,
        operatorName || "oncall.operator",
        authOpts
      );
      setFeedback({
        kind: exe.status === "succeeded" ? "ok" : "err",
        text: `Execution finished with status '${exe.status}'.`,
      });
      await loadProposals();
      await selectProposal(selectedDetail.id);
    } catch (err) {
      setFeedback({
        kind: "err",
        text: err instanceof Error ? err.message : "Execution failed.",
      });
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[#292F35] pb-3">
        <div>
          <h1 className="text-base font-semibold text-[#E8ECEF]">
            Safe Remediation Control
          </h1>
          <p className="text-xs text-[#929BA5]">
            Human-approved allowlisted simulator actions, recovery verification, and audit trail
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {canPropose && completedInvs.length > 0 && (
            <>
              <select
                aria-label="Select completed investigation"
                value={selectedInvId}
                onChange={(e) => setSelectedInvId(e.target.value)}
                className="rounded-sm border border-[#292F35] bg-[#111417] px-2.5 py-1 font-mono text-xs text-[#E8ECEF]"
              >
                {completedInvs.map((inv) => (
                  <option key={inv.id} value={inv.id}>
                    Inv {inv.id.slice(0, 8)}
                  </option>
                ))}
              </select>
              <button
                type="button"
                disabled={busy || !selectedInvId}
                onClick={() => void handleCreateProposal()}
                className="rounded-sm border border-[#54B98B]/50 bg-[#54B98B]/10 px-3 py-1 font-mono text-xs text-[#54B98B] hover:bg-[#54B98B]/20 disabled:opacity-50"
              >
                + Propose from Investigation
              </button>
            </>
          )}
          <button
            type="button"
            onClick={() => void loadProposals()}
            className="rounded-sm border border-[#292F35] bg-[#171B1F] px-3 py-1 font-mono text-xs text-[#E8ECEF] hover:bg-[#292F35]"
          >
            Refresh
          </button>
        </div>
      </div>

      {/* Status tabs */}
      <div className="flex flex-wrap gap-1 border-b border-[#292F35] pb-2">
        {STATUS_TABS.map((t) => (
          <button
            key={t.key}
            type="button"
            onClick={() => setStatusFilter(t.key)}
            className={`rounded-sm px-3 py-1 font-mono text-xs ${
              statusFilter === t.key
                ? "bg-[#292F35] text-[#E8ECEF]"
                : "text-[#929BA5] hover:text-[#E8ECEF]"
            }`}
          >
            {t.label}
          </button>
        ))}
      </div>

      {feedback && (
        <div
          className={`rounded-sm border px-3 py-2 text-xs ${
            feedback.kind === "ok"
              ? "border-[#54B98B]/40 bg-[#54B98B]/10 text-[#54B98B]"
              : "border-[#EF625C]/40 bg-[#EF625C]/10 text-[#EF625C]"
          }`}
        >
          {feedback.text}
        </div>
      )}

      {error && <ErrorPanel message={error} onRetry={() => void loadProposals()} />}

      {loading ? (
        <LoadingPanel label="Loading remediation proposals..." />
      ) : proposals.length === 0 ? (
        <EmptyPanel
          title="No Remediation Proposals"
          description="Generate a proposal from a completed investigation or switch status filter."
        />
      ) : (
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
          {/* Proposal List */}
          <div className="rounded-sm border border-[#292F35] bg-[#171B1F]">
            <div className="divide-y divide-[#292F35]">
              {proposals.map((p) => {
                const active = selectedDetail?.id === p.id;
                return (
                  <button
                    key={p.id}
                    type="button"
                    onClick={() => void selectProposal(p.id)}
                    className={`w-full p-3 text-left transition ${
                      active ? "bg-[#292F35]/60" : "hover:bg-[#111417]/70"
                    }`}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-mono text-xs font-medium text-[#E8ECEF]">
                        {p.action_type}
                      </span>
                      <StatusBadge value={p.status} />
                    </div>
                    <div className="mt-1 font-mono text-[11px] text-[#929BA5]">
                      {p.affected_service} · {p.confidence_level}
                    </div>
                    <p className="mt-1 line-clamp-2 text-[11px] text-[#E8ECEF]/80">
                      {p.problem_description}
                    </p>
                  </button>
                );
              })}
            </div>
          </div>

          {/* Proposal Review & Execution Panel */}
          {selectedDetail && (
            <section className="rounded-sm border border-[#292F35] bg-[#171B1F] p-4 space-y-4 lg:col-span-2">
              <div className="flex flex-wrap items-start justify-between gap-3 border-b border-[#292F35] pb-3">
                <div>
                  <div className="flex items-center gap-2">
                    <h2 className="font-mono text-sm font-semibold text-[#E8ECEF]">
                      {selectedDetail.action_type}
                    </h2>
                    <StatusBadge value={selectedDetail.status} />
                  </div>
                  <p className="mt-1 font-mono text-[11px] text-[#929BA5]">
                    Proposal {selectedDetail.id} · Service: {selectedDetail.affected_service} ·
                    Confidence: {selectedDetail.confidence_level} (
                    {(selectedDetail.confidence_score * 100).toFixed(0)}%)
                  </p>
                </div>
              </div>

              <div className="grid grid-cols-1 gap-3 text-xs md:grid-cols-2">
                <InfoBox label="Problem" text={selectedDetail.problem_description} />
                <InfoBox label="Reason" text={selectedDetail.reason} />
                <InfoBox label="Expected Result" text={selectedDetail.expected_result} />
                <InfoBox label="Potential Risks" text={selectedDetail.potential_risks} />
              </div>

              <div className="rounded-sm border border-[#292F35] bg-[#111417] p-3 text-xs">
                <div className="font-mono text-[10px] uppercase text-[#929BA5]">
                  Action Parameters & Supporting Evidence
                </div>
                <pre className="mt-1 overflow-x-auto font-mono text-[11px] text-[#E8ECEF]">
                  {JSON.stringify(selectedDetail.action_parameters, null, 2)}
                </pre>
                <p className="mt-2 break-all font-mono text-[11px] text-[#929BA5]">
                  Evidence: {selectedDetail.supporting_evidence.join(", ") || "None"}
                </p>
              </div>

              {/* Human Approval / Execution Controls */}
              {selectedDetail.status === "pending_approval" && (
                <div className="space-y-2 rounded-sm border border-[#F0A34A]/40 bg-[#F0A34A]/5 p-3">
                  <div className="font-mono text-[11px] text-[#F0A34A]">
                    {canApprove
                      ? `Human Approval Required (acting as: ${operatorName})`
                      : "Pending Administrator Approval (Admin role required to approve or reject)"}
                  </div>
                  {canApprove && (
                    <div className="flex flex-wrap items-center gap-2">
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => void handleApprove()}
                        className="rounded-sm border border-[#54B98B]/60 bg-[#54B98B]/15 px-3 py-1.5 font-mono text-xs text-[#54B98B] hover:bg-[#54B98B]/25 disabled:opacity-50"
                      >
                        Approve Proposal
                      </button>
                      <input
                        type="text"
                        placeholder="Rejection reason (optional)"
                        value={rejectReason}
                        onChange={(e) => setRejectReason(e.target.value)}
                        className="flex-1 rounded-sm border border-[#292F35] bg-[#0B0D0F] px-2.5 py-1.5 text-xs text-[#E8ECEF]"
                      />
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => void handleReject()}
                        className="rounded-sm border border-[#EF625C]/60 bg-[#EF625C]/15 px-3 py-1.5 font-mono text-xs text-[#EF625C] hover:bg-[#EF625C]/25 disabled:opacity-50"
                      >
                        Reject
                      </button>
                    </div>
                  )}
                </div>
              )}

              {selectedDetail.status === "approved" && (
                <div className="flex flex-wrap items-center justify-between gap-3 rounded-sm border border-[#54B98B]/40 bg-[#54B98B]/5 p-3">
                  <div className="text-xs text-[#E8ECEF]">
                    Approved by <span className="font-mono">{selectedDetail.approved_by}</span>.
                    {canExecute
                      ? " Ready for simulated execution."
                      : " Operator or Admin role required to execute."}
                  </div>
                  {canExecute && (
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => void handleExecute()}
                      className="rounded-sm border border-[#54B98B] bg-[#54B98B]/20 px-3.5 py-1.5 font-mono text-xs font-medium text-[#54B98B] hover:bg-[#54B98B]/30 disabled:opacity-50"
                    >
                      {busy ? "Executing..." : "Execute on Simulator"}
                    </button>
                  )}
                </div>
              )}

              {/* Execution & Verification Results */}
              {selectedDetail.execution && (
                <div className="space-y-3 rounded-sm border border-[#292F35] bg-[#111417] p-3 text-xs">
                  <div className="flex items-center justify-between">
                    <span className="font-mono text-[11px] uppercase text-[#E8ECEF]">
                      Execution & Recovery Verification
                    </span>
                    <StatusBadge value={selectedDetail.execution.status} />
                  </div>

                  {selectedDetail.execution.verification_result && (
                    <div className="rounded-sm border border-[#292F35] bg-[#0B0D0F] p-2.5 font-mono text-[11px]">
                      <div className="text-[#E8ECEF]">
                        {String(selectedDetail.execution.verification_result.summary ?? "")}
                      </div>
                      <pre className="mt-1.5 overflow-x-auto text-[#929BA5]">
                        {JSON.stringify(selectedDetail.execution.verification_result, null, 2)}
                      </pre>
                    </div>
                  )}

                  <div className="grid grid-cols-1 gap-2 md:grid-cols-2">
                    <div>
                      <div className="font-mono text-[10px] uppercase text-[#929BA5]">
                        Before Simulator State
                      </div>
                      <pre className="mt-1 overflow-x-auto rounded-sm border border-[#292F35] bg-[#0B0D0F] p-2 font-mono text-[10px] text-[#929BA5]">
                        {JSON.stringify(selectedDetail.execution.before_state, null, 2)}
                      </pre>
                    </div>
                    <div>
                      <div className="font-mono text-[10px] uppercase text-[#929BA5]">
                        After Simulator State
                      </div>
                      <pre className="mt-1 overflow-x-auto rounded-sm border border-[#292F35] bg-[#0B0D0F] p-2 font-mono text-[10px] text-[#54B98B]">
                        {JSON.stringify(selectedDetail.execution.after_state, null, 2)}
                      </pre>
                    </div>
                  </div>
                </div>
              )}

              {/* Audit History */}
              <div className="rounded-sm border border-[#292F35] bg-[#111417] p-3">
                <div className="mb-2 font-mono text-[10px] uppercase text-[#929BA5]">
                  Immutable Audit History
                </div>
                <div className="divide-y divide-[#292F35] font-mono text-[11px]">
                  {selectedDetail.audit_logs.map((log) => (
                    <div key={log.id} className="flex flex-wrap items-center justify-between gap-2 py-1.5">
                      <div>
                        <span className="text-[#E8ECEF]">{log.event_type}</span>{" "}
                        <span className="text-[#929BA5]">by {log.actor}</span>
                      </div>
                      <span className="text-[#929BA5]">
                        {new Date(log.created_at).toISOString().replace("T", " ").slice(0, 19)}
                      </span>
                    </div>
                  ))}
                </div>
              </div>
            </section>
          )}
        </div>
      )}
    </div>
  );
}

function InfoBox({ label, text }: { label: string; text: string }) {
  return (
    <div className="rounded-sm border border-[#292F35] bg-[#111417] p-3">
      <div className="font-mono text-[10px] uppercase text-[#929BA5]">{label}</div>
      <p className="mt-1 text-[#E8ECEF]">{text}</p>
    </div>
  );
}
