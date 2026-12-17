"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useState, type ReactNode } from "react";
import { useSimulation } from "@/components/SimulationProvider";
import { StatusBadge } from "@/components/StatusBadge";

const BASE_NAV_ITEMS = [
  { href: "/", label: "Overview" },
  { href: "/incidents", label: "Incidents" },
  { href: "/costs", label: "Cost Intelligence" },
  { href: "/deployments", label: "Deployments" },
  { href: "/datasets", label: "Data Sources" },
  { href: "/remediation", label: "Remediation" },
];

export function AppShell({ children }: { children: ReactNode }) {
  const pathname = usePathname();
  const {
    runs,
    selectedRunId,
    setSelectedRunId,
    health,
    healthError,
    user,
    authLoading,
    refreshShell,
    handleLogout,
  } = useSimulation();
  const [mobileNavOpen, setMobileNavOpen] = useState(false);

  if (pathname === "/login" || pathname === "/verify-email" || pathname === "/reset-password") {
    return <div className="min-h-screen bg-[#0B0D0F] text-[#E8ECEF]">{children}</div>;
  }

  if (authLoading || !user) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-[#0B0D0F] font-mono text-xs text-[#929BA5]">
        Verifying session...
      </div>
    );
  }

  const navItems = user.permissions.includes("users:manage")
    ? [...BASE_NAV_ITEMS, { href: "/admin", label: "Users & RBAC" }]
    : BASE_NAV_ITEMS;

  const isHealthy = health?.status === "ok" && health.database.status === "connected";
  const activeRun = runs.find((r) => r.id === selectedRunId) ?? null;
  const isRealData = activeRun?.data_source_type === "real_public";

  const sidebarContent = (
    <div className="flex h-full flex-col justify-between">
      <div>
        {/* Brand header */}
        <div className="border-b border-[#292F35] px-4 py-4">
          <div className="flex items-center gap-2.5">
            <div className="flex h-7 w-7 items-center justify-center rounded-sm border border-[#54B98B]/50 bg-[#54B98B]/10 font-mono text-xs font-bold text-[#54B98B]">
              CS
            </div>
            <div>
              <div className="text-sm font-semibold tracking-tight text-[#E8ECEF]">
                CloudSleuth
              </div>
              <div className="font-mono text-[10px] uppercase tracking-wider text-[#929BA5]">
                Infra Intelligence
              </div>
            </div>
          </div>
        </div>

        {/* Navigation */}
        <nav aria-label="Primary Navigation" className="space-y-0.5 px-2 py-3">
          {navItems.map((item) => {
            const active =
              item.href === "/"
                ? pathname === "/"
                : pathname.startsWith(item.href);
            return (
              <Link
                key={item.href}
                href={item.href}
                onClick={() => setMobileNavOpen(false)}
                className={`block rounded-sm border px-3 py-2 text-xs font-medium transition focus:outline-none focus:ring-1 focus:ring-[#54B98B] ${
                  active
                    ? "border-[#292F35] bg-[#171B1F] text-[#E8ECEF]"
                    : "border-transparent text-[#929BA5] hover:bg-[#171B1F]/60 hover:text-[#E8ECEF]"
                }`}
              >
                {item.label}
              </Link>
            );
          })}
        </nav>

        {/* Dataset selector */}
        <div className="border-t border-[#292F35] px-4 py-3">
          <label
            htmlFor="sim-run-select"
            className="block font-mono text-[10px] uppercase tracking-wider text-[#929BA5]"
          >
            Simulation Dataset
          </label>
          <select
            id="sim-run-select"
            value={selectedRunId ?? ""}
            onChange={(e) => setSelectedRunId(e.target.value || null)}
            className="mt-1.5 w-full rounded-sm border border-[#292F35] bg-[#0B0D0F] px-2 py-1.5 font-mono text-xs text-[#E8ECEF] focus:border-[#54B98B] focus:outline-none"
          >
            {runs.length === 0 ? (
              <option value="">No datasets found</option>
            ) : (
              runs.map((r) => (
                <option key={r.id} value={r.id}>
                  {r.data_source_type === "real_public" ? "[REAL] " : "[SIM] "}
                  {r.name}
                </option>
              ))
            )}
          </select>
          {activeRun && (
            <div className="mt-2 flex items-center justify-between gap-2">
              <span
                className={`inline-block rounded-sm border px-1.5 py-0.5 font-mono text-[10px] font-medium uppercase ${
                  isRealData
                    ? "border-[#54B98B]/50 bg-[#54B98B]/10 text-[#54B98B]"
                    : "border-[#F0A34A]/50 bg-[#F0A34A]/10 text-[#F0A34A]"
                }`}
              >
                {isRealData ? "Real Public Data" : "Synthetic Data"}
              </span>
              {activeRun.source_dataset_name && (
                <span className="truncate font-mono text-[10px] text-[#929BA5]">
                  {activeRun.source_dataset_name}
                </span>
              )}
            </div>
          )}
        </div>

        {/* Authenticated User Info */}
        <div className="border-t border-[#292F35] px-4 py-3 space-y-2">
          <div className="flex items-center justify-between gap-2">
            <span className="font-mono text-[10px] uppercase tracking-wider text-[#929BA5]">
              Signed In
            </span>
            <StatusBadge value={user.roles[0] ?? "viewer"} />
          </div>
          <div className="truncate text-xs font-medium text-[#E8ECEF]">
            {user.full_name}
          </div>
          <div className="truncate font-mono text-[11px] text-[#929BA5]">
            {user.email}
          </div>
          <button
            type="button"
            onClick={() => void handleLogout()}
            className="w-full rounded-sm border border-[#292F35] bg-[#0B0D0F] px-2.5 py-1 font-mono text-[11px] text-[#929BA5] hover:border-[#EF625C]/50 hover:text-[#EF625C]"
          >
            Sign Out
          </button>
        </div>
      </div>

      {/* Environment & Backend status */}
      <div className="border-t border-[#292F35] px-4 py-3 text-xs">
        <div className="flex items-center justify-between">
          <span className="font-mono text-[10px] uppercase tracking-wider text-[#929BA5]">
            Environment
          </span>
          <span className="font-mono text-[11px] text-[#E8ECEF]">
            {health?.environment ?? "unknown"}
          </span>
        </div>
        <div className="mt-2 flex items-center justify-between">
          <span className="font-mono text-[10px] uppercase tracking-wider text-[#929BA5]">
            Backend / DB
          </span>
          {health ? (
            <StatusBadge value={isHealthy ? "connected" : "degraded"} />
          ) : (
            <StatusBadge value={healthError ? "disconnected" : "degraded"} />
          )}
        </div>
        <button
          type="button"
          onClick={() => void refreshShell()}
          className="mt-2.5 w-full rounded-sm border border-[#292F35] bg-[#171B1F] px-2.5 py-1 font-mono text-[11px] text-[#929BA5] hover:text-[#E8ECEF] focus:outline-none focus:ring-1 focus:ring-[#54B98B]"
        >
          Sync Status
        </button>
      </div>
    </div>
  );

  return (
    <div className="flex min-h-screen bg-[#0B0D0F] text-[#E8ECEF]">
      {/* Desktop sidebar */}
      <aside className="hidden w-60 shrink-0 border-r border-[#292F35] bg-[#111417] lg:block">
        <div className="sticky top-0 h-screen overflow-y-auto">
          {sidebarContent}
        </div>
      </aside>

      {/* Mobile drawer */}
      {mobileNavOpen && (
        <div className="fixed inset-0 z-40 flex lg:hidden">
          <div
            className="fixed inset-0 bg-black/70"
            onClick={() => setMobileNavOpen(false)}
          />
          <aside className="relative z-50 w-64 border-r border-[#292F35] bg-[#111417]">
            {sidebarContent}
          </aside>
        </div>
      )}

      {/* Main content */}
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex items-center justify-between border-b border-[#292F35] bg-[#111417] px-4 py-2.5 lg:hidden">
          <span className="font-mono text-sm font-semibold text-[#E8ECEF]">
            CloudSleuth
          </span>
          <button
            type="button"
            onClick={() => setMobileNavOpen((prev) => !prev)}
            className="rounded-sm border border-[#292F35] bg-[#171B1F] px-2.5 py-1 font-mono text-xs text-[#E8ECEF]"
          >
            {mobileNavOpen ? "Close" : "Menu"}
          </button>
        </header>

        <main className="mx-auto w-full max-w-7xl flex-1 p-4 sm:p-6">
          {children}
        </main>
      </div>
    </div>
  );
}
