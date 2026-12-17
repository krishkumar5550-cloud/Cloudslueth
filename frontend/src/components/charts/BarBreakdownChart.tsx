"use client";

export interface BreakdownItem {
  label: string;
  sublabel: string;
  value: number;
  sharePct: number;
}

export function BarBreakdownChart({
  title,
  items,
  formatValue = (v) => `$${v.toFixed(2)}`,
}: {
  title: string;
  items: BreakdownItem[];
  formatValue?: (v: number) => string;
}) {
  if (!items || items.length === 0) {
    return (
      <div className="rounded-sm border border-[#292F35] bg-[#171B1F] p-4">
        <h3 className="mb-3 text-xs font-semibold uppercase tracking-wider text-[#E8ECEF]">
          {title}
        </h3>
        <p className="text-xs font-mono text-[#929BA5]">No cost breakdown records available.</p>
      </div>
    );
  }

  const maxVal = Math.max(...items.map((i) => i.value), 1);

  return (
    <div className="rounded-sm border border-[#292F35] bg-[#171B1F] p-4">
      <h3 className="mb-3 text-xs font-semibold uppercase tracking-wider text-[#E8ECEF]">
        {title}
      </h3>
      <div className="space-y-2.5">
        {items.slice(0, 10).map((item, idx) => {
          const pct = Math.max(2, (item.value / maxVal) * 100);
          return (
            <div key={`${item.label}-${item.sublabel}-${idx}`} className="text-xs">
              <div className="mb-1 flex items-center justify-between gap-2">
                <span className="truncate font-mono text-[#E8ECEF]">
                  {item.label}{" "}
                  <span className="text-[11px] text-[#929BA5]">({item.sublabel})</span>
                </span>
                <span className="shrink-0 font-mono text-[#E8ECEF]">
                  {formatValue(item.value)}{" "}
                  <span className="text-[#929BA5]">({item.sharePct.toFixed(1)}%)</span>
                </span>
              </div>
              <div className="h-2 w-full bg-[#0B0D0F]">
                <div
                  className="h-2 bg-[#54B98B]"
                  style={{ width: `${pct}%` }}
                />
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
}
