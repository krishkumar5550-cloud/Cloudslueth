"use client";

interface StatusBadgeProps {
  value: string;
}

const STYLES: Record<string, string> = {
  healthy: "border-[#54B98B]/40 bg-[#54B98B]/10 text-[#54B98B]",
  ok: "border-[#54B98B]/40 bg-[#54B98B]/10 text-[#54B98B]",
  connected: "border-[#54B98B]/40 bg-[#54B98B]/10 text-[#54B98B]",
  completed: "border-[#54B98B]/40 bg-[#54B98B]/10 text-[#54B98B]",
  succeeded: "border-[#54B98B]/40 bg-[#54B98B]/10 text-[#54B98B]",
  resolved: "border-[#54B98B]/40 bg-[#54B98B]/10 text-[#54B98B]",
  high: "border-[#F0A34A]/40 bg-[#F0A34A]/10 text-[#F0A34A]",
  warning: "border-[#F0A34A]/40 bg-[#F0A34A]/10 text-[#F0A34A]",
  degraded: "border-[#F0A34A]/40 bg-[#F0A34A]/10 text-[#F0A34A]",
  medium: "border-[#F0A34A]/40 bg-[#F0A34A]/10 text-[#F0A34A]",
  pending_approval: "border-[#F0A34A]/40 bg-[#F0A34A]/10 text-[#F0A34A]",
  approved: "border-[#54B98B]/40 bg-[#54B98B]/10 text-[#54B98B]",
  executing: "border-[#F0A34A]/40 bg-[#F0A34A]/10 text-[#F0A34A]",
  insufficient_evidence: "border-[#F0A34A]/40 bg-[#F0A34A]/10 text-[#F0A34A]",
  critical: "border-[#EF625C]/40 bg-[#EF625C]/10 text-[#EF625C]",
  failed: "border-[#EF625C]/40 bg-[#EF625C]/10 text-[#EF625C]",
  verification_failed: "border-[#EF625C]/40 bg-[#EF625C]/10 text-[#EF625C]",
  rejected: "border-[#EF625C]/40 bg-[#EF625C]/10 text-[#EF625C]",
  disconnected: "border-[#EF625C]/40 bg-[#EF625C]/10 text-[#EF625C]",
};

export function StatusBadge({ value }: StatusBadgeProps) {
  const key = value.toLowerCase();
  const cls =
    STYLES[key] ?? "border-[#292F35] bg-[#111417] text-[#929BA5]";
  return (
    <span
      className={`inline-flex items-center rounded-sm border px-2 py-0.5 font-mono text-[11px] font-medium uppercase tracking-wide ${cls}`}
    >
      {value.replace(/_/g, " ")}
    </span>
  );
}
