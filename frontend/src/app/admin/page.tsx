"use client";

import { useCallback, useEffect, useState } from "react";
import { useSimulation } from "@/components/SimulationProvider";
import { EmptyPanel, ErrorPanel, LoadingPanel } from "@/components/StateViews";
import { StatusBadge } from "@/components/StatusBadge";
import {
  approveRoleRequest,
  fetchAdminUsers,
  fetchRoleAuditLogs,
  fetchSecurityAuditLogs,
  rejectRoleRequest,
  updateUserRole,
  updateUserStatus,
} from "@/lib/api-client";
import type { AdminUser, RoleAuditEntry, SecurityAuditEntry } from "@/lib/types";

const AVAILABLE_ROLES = ["viewer", "operator", "admin"];

export default function AdminUsersPage() {
  const { user: currentUser, refreshShell } = useSimulation();
  const [users, setUsers] = useState<AdminUser[]>([]);
  const [roleAudits, setRoleAudits] = useState<RoleAuditEntry[]>([]);
  const [securityAudits, setSecurityAudits] = useState<SecurityAuditEntry[]>([]);
  const [auditTab, setAuditTab] = useState<"role" | "security">("role");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [actionMsg, setActionMsg] = useState<{ kind: "ok" | "err"; text: string } | null>(null);
  const [busyUserId, setBusyUserId] = useState<string | null>(null);

  const isAdmin = currentUser?.permissions.includes("users:manage") ?? false;

  const loadData = useCallback(async () => {
    if (!isAdmin) {
      setLoading(false);
      return;
    }
    setLoading(true);
    setError(null);
    try {
      const [userRows, roleRows, secRows] = await Promise.all([
        fetchAdminUsers(),
        fetchRoleAuditLogs(),
        fetchSecurityAuditLogs(),
      ]);
      setUsers(userRows);
      setRoleAudits(roleRows);
      setSecurityAudits(secRows);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load user management data.");
    } finally {
      setLoading(false);
    }
  }, [isAdmin]);

  useEffect(() => {
    void loadData();
  }, [loadData]);

  const handleRoleChange = async (target: AdminUser, nextRole: string) => {
    const currentRole = target.assigned_role || target.roles[0] || "viewer";
    if (nextRole === currentRole) return;
    if (!window.confirm(`Change ${target.email} assigned role from ${currentRole.toUpperCase()} to ${nextRole.toUpperCase()}?`)) {
      return;
    }
    setBusyUserId(target.id);
    setActionMsg(null);
    try {
      const updated = await updateUserRole(target.id, nextRole);
      setUsers((prev) => prev.map((u) => (u.id === target.id ? updated : u)));
      setActionMsg({
        kind: "ok",
        text: `Updated ${updated.email} assigned role to ${nextRole.toUpperCase()}.`,
      });
      await Promise.all([loadData(), refreshShell()]);
    } catch (err) {
      setActionMsg({
        kind: "err",
        text: err instanceof Error ? err.message : "Failed to update user role.",
      });
    } finally {
      setBusyUserId(null);
    }
  };

  const handleApproveRequest = async (target: AdminUser) => {
    if (
      !window.confirm(
        `Approve ${target.email}'s request for ${target.requested_role.toUpperCase()} access?`
      )
    ) {
      return;
    }
    setBusyUserId(target.id);
    setActionMsg(null);
    try {
      const updated = await approveRoleRequest(target.id);
      setUsers((prev) => prev.map((u) => (u.id === target.id ? updated : u)));
      setActionMsg({
        kind: "ok",
        text: `Approved ${updated.requested_role.toUpperCase()} request for ${updated.email}.`,
      });
      await loadData();
    } catch (err) {
      setActionMsg({
        kind: "err",
        text: err instanceof Error ? err.message : "Failed to approve role request.",
      });
    } finally {
      setBusyUserId(null);
    }
  };

  const handleRejectRequest = async (target: AdminUser) => {
    if (
      !window.confirm(
        `Reject ${target.email}'s request for ${target.requested_role.toUpperCase()} access? They will remain ${target.assigned_role.toUpperCase()}.`
      )
    ) {
      return;
    }
    setBusyUserId(target.id);
    setActionMsg(null);
    try {
      const updated = await rejectRoleRequest(target.id);
      setUsers((prev) => prev.map((u) => (u.id === target.id ? updated : u)));
      setActionMsg({
        kind: "ok",
        text: `Rejected ${updated.requested_role.toUpperCase()} request for ${updated.email}.`,
      });
      await loadData();
    } catch (err) {
      setActionMsg({
        kind: "err",
        text: err instanceof Error ? err.message : "Failed to reject role request.",
      });
    } finally {
      setBusyUserId(null);
    }
  };

  const handleToggleActive = async (target: AdminUser) => {
    const nextActive = !target.is_active;
    if (
      !window.confirm(
        `${nextActive ? "Activate" : "Disable"} account for ${target.email}?`
      )
    ) {
      return;
    }
    setBusyUserId(target.id);
    setActionMsg(null);
    try {
      const updated = await updateUserStatus(target.id, nextActive);
      setUsers((prev) => prev.map((u) => (u.id === target.id ? updated : u)));
      setActionMsg({
        kind: "ok",
        text: `${updated.email} is now ${nextActive ? "active" : "disabled"}.`,
      });
      await loadData();
    } catch (err) {
      setActionMsg({
        kind: "err",
        text: err instanceof Error ? err.message : "Failed to update account status.",
      });
    } finally {
      setBusyUserId(null);
    }
  };

  if (!isAdmin) {
    return (
      <div className="space-y-4">
        <h1 className="text-lg font-semibold text-[#E8ECEF]">User Management</h1>
        <ErrorPanel
          title="Administrator Access Required"
          message="Your current role does not include users:manage permission. Only verified administrators can manage users, role requests, and audit logs."
        />
      </div>
    );
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4 border-b border-[#292F35] pb-4">
        <div>
          <h1 className="text-lg font-semibold text-[#E8ECEF]">
            User Management &amp; Access Control
          </h1>
          <p className="text-xs text-[#929BA5]">
            Review pending role requests, assign authoritative RBAC roles, and inspect security audit trails.
          </p>
        </div>
        <button
          type="button"
          onClick={() => void loadData()}
          className="rounded-sm border border-[#292F35] bg-[#171B1F] px-3 py-1.5 font-mono text-xs text-[#E8ECEF] hover:border-[#54B98B]/50"
        >
          Refresh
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

      {loading ? (
        <LoadingPanel label="Loading users and audit logs..." />
      ) : error ? (
        <ErrorPanel title="User Management Error" message={error} onRetry={() => void loadData()} />
      ) : users.length === 0 ? (
        <EmptyPanel title="No Users Found" description="No registered users exist in PostgreSQL." />
      ) : (
        <div className="overflow-x-auto rounded-sm border border-[#292F35] bg-[#171B1F]">
          <table className="w-full text-left text-xs">
            <thead className="border-b border-[#292F35] bg-[#111417] font-mono text-[10px] uppercase tracking-wider text-[#929BA5]">
              <tr>
                <th className="px-3 py-2.5">User</th>
                <th className="px-3 py-2.5">Verification</th>
                <th className="px-3 py-2.5">Assigned Role</th>
                <th className="px-3 py-2.5">Requested Role</th>
                <th className="px-3 py-2.5">Request Status</th>
                <th className="px-3 py-2.5">Account</th>
                <th className="px-3 py-2.5">Registered</th>
                <th className="px-3 py-2.5">Admin Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[#292F35]">
              {users.map((u) => {
                const isSelf = currentUser?.user_id === u.id;
                const currentRole = u.assigned_role || u.roles[0] || "viewer";
                const isPendingReq = u.role_request_status === "PENDING";
                return (
                  <tr key={u.id} className="hover:bg-[#111417]/60">
                    <td className="px-3 py-2.5">
                      <div className="font-medium text-[#E8ECEF]">
                        {u.full_name}{" "}
                        {isSelf && (
                          <span className="ml-1 font-mono text-[10px] text-[#54B98B]">(you)</span>
                        )}
                      </div>
                      <div className="font-mono text-[11px] text-[#929BA5]">{u.email}</div>
                    </td>
                    <td className="px-3 py-2.5">
                      <StatusBadge value={u.is_verified ? "verified" : "unverified"} />
                    </td>
                    <td className="px-3 py-2.5 font-mono text-[11px] uppercase text-[#E8ECEF]">
                      {currentRole}
                    </td>
                    <td className="px-3 py-2.5 font-mono text-[11px] uppercase text-[#929BA5]">
                      {u.requested_role}
                    </td>
                    <td className="px-3 py-2.5">
                      <StatusBadge value={u.role_request_status.toLowerCase()} />
                    </td>
                    <td className="px-3 py-2.5">
                      <StatusBadge value={u.is_active ? "active" : "disabled"} />
                    </td>
                    <td className="px-3 py-2.5 font-mono text-[11px] text-[#929BA5]">
                      {new Date(u.created_at).toLocaleDateString()}
                    </td>
                    <td className="px-3 py-2.5">
                      <div className="flex flex-wrap items-center gap-2">
                        {isPendingReq && !isSelf && (
                          <>
                            <button
                              type="button"
                              disabled={busyUserId === u.id}
                              onClick={() => void handleApproveRequest(u)}
                              className="rounded-sm border border-[#54B98B]/50 bg-[#54B98B]/15 px-2 py-1 font-mono text-[10px] text-[#54B98B] hover:bg-[#54B98B]/25 disabled:opacity-40"
                            >
                              Approve {u.requested_role.toUpperCase()}
                            </button>
                            <button
                              type="button"
                              disabled={busyUserId === u.id}
                              onClick={() => void handleRejectRequest(u)}
                              className="rounded-sm border border-[#EF625C]/40 bg-[#EF625C]/10 px-2 py-1 font-mono text-[10px] text-[#EF625C] hover:bg-[#EF625C]/20 disabled:opacity-40"
                            >
                              Reject
                            </button>
                          </>
                        )}
                        <select
                          aria-label={`Assign role for ${u.email}`}
                          disabled={isSelf || busyUserId === u.id}
                          value={currentRole}
                          onChange={(e) => void handleRoleChange(u, e.target.value)}
                          className="rounded-sm border border-[#292F35] bg-[#0B0D0F] px-2 py-1 font-mono text-[11px] uppercase text-[#E8ECEF] disabled:opacity-40"
                        >
                          {AVAILABLE_ROLES.map((r) => (
                            <option key={r} value={r}>
                              {r.toUpperCase()}
                            </option>
                          ))}
                        </select>
                        <button
                          type="button"
                          disabled={isSelf || busyUserId === u.id}
                          onClick={() => void handleToggleActive(u)}
                          className="rounded-sm border border-[#292F35] bg-[#0B0D0F] px-2 py-1 font-mono text-[10px] text-[#929BA5] hover:border-[#F0A34A]/50 hover:text-[#E8ECEF] disabled:opacity-40"
                        >
                          {u.is_active ? "Disable" : "Activate"}
                        </button>
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}

      {/* Audit Logs */}
      <div className="space-y-3">
        <div className="flex items-center gap-2 border-b border-[#292F35] pb-2">
          <button
            type="button"
            onClick={() => setAuditTab("role")}
            className={`rounded-sm border px-3 py-1 font-mono text-xs ${
              auditTab === "role"
                ? "border-[#54B98B]/50 bg-[#54B98B]/15 text-[#54B98B]"
                : "border-[#292F35] bg-[#171B1F] text-[#929BA5]"
            }`}
          >
            Role Change Audit ({roleAudits.length})
          </button>
          <button
            type="button"
            onClick={() => setAuditTab("security")}
            className={`rounded-sm border px-3 py-1 font-mono text-xs ${
              auditTab === "security"
                ? "border-[#54B98B]/50 bg-[#54B98B]/15 text-[#54B98B]"
                : "border-[#292F35] bg-[#171B1F] text-[#929BA5]"
            }`}
          >
            Security Audit Log ({securityAudits.length})
          </button>
        </div>

        {auditTab === "role" ? (
          roleAudits.length === 0 ? (
            <EmptyPanel
              title="No Role Changes Logged"
              description="Role promotions, demotions, and request approvals appear here."
            />
          ) : (
            <div className="overflow-x-auto rounded-sm border border-[#292F35] bg-[#171B1F]">
              <table className="w-full text-left text-xs">
                <thead className="border-b border-[#292F35] bg-[#111417] font-mono text-[10px] uppercase tracking-wider text-[#929BA5]">
                  <tr>
                    <th className="px-3 py-2">Timestamp</th>
                    <th className="px-3 py-2">Actor</th>
                    <th className="px-3 py-2">Target User</th>
                    <th className="px-3 py-2">Old Role</th>
                    <th className="px-3 py-2">New Role</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[#292F35]">
                  {roleAudits.map((a) => (
                    <tr key={a.id}>
                      <td className="px-3 py-2 font-mono text-[11px] text-[#929BA5]">
                        {new Date(a.created_at).toLocaleString()}
                      </td>
                      <td className="px-3 py-2 font-mono text-[11px] text-[#E8ECEF]">
                        {a.actor_email}
                      </td>
                      <td className="px-3 py-2 font-mono text-[11px] text-[#E8ECEF]">
                        {a.target_email}
                      </td>
                      <td className="px-3 py-2 font-mono text-[11px] uppercase text-[#929BA5]">
                        {a.old_role}
                      </td>
                      <td className="px-3 py-2 font-mono text-[11px] uppercase text-[#54B98B]">
                        {a.new_role}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )
        ) : securityAudits.length === 0 ? (
          <EmptyPanel
            title="No Security Audit Events"
            description="Registrations, logins, verifications, password resets, and role changes appear here."
          />
        ) : (
          <div className="overflow-x-auto rounded-sm border border-[#292F35] bg-[#171B1F]">
            <table className="w-full text-left text-xs">
              <thead className="border-b border-[#292F35] bg-[#111417] font-mono text-[10px] uppercase tracking-wider text-[#929BA5]">
                <tr>
                  <th className="px-3 py-2">Timestamp</th>
                  <th className="px-3 py-2">Action</th>
                  <th className="px-3 py-2">Actor</th>
                  <th className="px-3 py-2">Target</th>
                  <th className="px-3 py-2">Result</th>
                  <th className="px-3 py-2">Detail</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#292F35]">
                {securityAudits.map((s) => (
                  <tr key={s.id}>
                    <td className="px-3 py-2 font-mono text-[11px] text-[#929BA5]">
                      {new Date(s.created_at).toLocaleString()}
                    </td>
                    <td className="px-3 py-2 font-mono text-[11px] text-[#E8ECEF]">{s.action}</td>
                    <td className="px-3 py-2 font-mono text-[11px] text-[#929BA5]">
                      {s.actor_email ?? "system"}
                    </td>
                    <td className="px-3 py-2 font-mono text-[11px] text-[#929BA5]">
                      {s.target_record}
                    </td>
                    <td className="px-3 py-2">
                      <StatusBadge value={s.result} />
                    </td>
                    <td className="px-3 py-2 text-[11px] text-[#929BA5]">{s.detail ?? "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
}
