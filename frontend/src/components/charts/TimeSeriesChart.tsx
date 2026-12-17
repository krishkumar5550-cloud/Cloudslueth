"use client";

import { useState } from "react";

export interface SeriesConfig {
  key: string;
  label: string;
  color: string;
  unit?: string;
}

export interface ChartDatum {
  timestamp: string;
  [key: string]: number | string;
}

interface TimeSeriesChartProps {
  title: string;
  subtitle?: string;
  data: ChartDatum[];
  series: SeriesConfig[];
  unitLabel: string;
  formatValue?: (val: number) => string;
  height?: number;
}

export function TimeSeriesChart({
  title,
  subtitle,
  data,
  series,
  unitLabel,
  formatValue = (v) => v.toFixed(2),
  height = 200,
}: TimeSeriesChartProps) {
  const [hoverIdx, setHoverIdx] = useState<number | null>(null);

  if (!data || data.length === 0) {
    return (
      <div className="rounded-sm border border-[#292F35] bg-[#171B1F] p-4">
        <div className="mb-3 flex items-baseline justify-between">
          <div>
            <h3 className="text-xs font-semibold uppercase tracking-wider text-[#E8ECEF]">
              {title}
            </h3>
            {subtitle && <p className="text-[11px] text-[#929BA5]">{subtitle}</p>}
          </div>
          <span className="font-mono text-[11px] text-[#929BA5]">{unitLabel}</span>
        </div>
        <div className="flex h-40 items-center justify-center border border-dashed border-[#292F35] bg-[#0B0D0F]/50 text-xs font-mono text-[#929BA5]">
          No telemetry records in selected window
        </div>
      </div>
    );
  }

  const width = 640;
  const padL = 54;
  const padR = 16;
  const padT = 14;
  const padB = 28;
  const plotW = width - padL - padR;
  const plotH = height - padT - padB;

  const allValues: number[] = [];
  for (const row of data) {
    for (const s of series) {
      const v = row[s.key];
      if (typeof v === "number" && Number.isFinite(v)) {
        allValues.push(v);
      }
    }
  }

  const minVal = allValues.length ? Math.min(0, ...allValues) : 0;
  const rawMax = allValues.length ? Math.max(...allValues) : 1;
  const maxVal = rawMax <= minVal ? minVal + 1 : rawMax * 1.1;

  const xFor = (idx: number) =>
    data.length === 1
      ? padL + plotW / 2
      : padL + (idx / (data.length - 1)) * plotW;

  const yFor = (val: number) =>
    padT + plotH - ((val - minVal) / (maxVal - minVal)) * plotH;

  const yTicks = [0, 0.5, 1].map((t) => minVal + t * (maxVal - minVal));

  const formatTime = (iso: string) => {
    const d = new Date(iso);
    return `${String(d.getUTCMonth() + 1).padStart(2, "0")}/${String(
      d.getUTCDate()
    ).padStart(2, "0")} ${String(d.getUTCHours()).padStart(2, "0")}:00`;
  };

  const activeDatum = hoverIdx !== null ? data[hoverIdx] : null;

  return (
    <div className="rounded-sm border border-[#292F35] bg-[#171B1F] p-4">
      <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
        <div>
          <h3 className="text-xs font-semibold uppercase tracking-wider text-[#E8ECEF]">
            {title}
          </h3>
          {subtitle && <p className="text-[11px] text-[#929BA5]">{subtitle}</p>}
        </div>
        <div className="flex flex-wrap items-center gap-3">
          {series.map((s) => (
            <span key={s.key} className="inline-flex items-center gap-1.5 text-[11px] text-[#929BA5]">
              <span
                className="inline-block h-2 w-2 rounded-xs"
                style={{ backgroundColor: s.color }}
              />
              {s.label}
            </span>
          ))}
          <span className="font-mono text-[11px] text-[#929BA5]">({unitLabel})</span>
        </div>
      </div>

      <div className="relative">
        <svg
          viewBox={`0 0 ${width} ${height}`}
          className="h-auto w-full select-none"
          role="img"
          aria-label={title}
          onMouseLeave={() => setHoverIdx(null)}
        >
          {yTicks.map((tick, idx) => {
            const y = yFor(tick);
            return (
              <g key={idx}>
                <line
                  x1={padL}
                  y1={y}
                  x2={width - padR}
                  y2={y}
                  stroke="#292F35"
                  strokeDasharray="2 2"
                  strokeWidth={1}
                />
                <text
                  x={padL - 6}
                  y={y + 3}
                  textAnchor="end"
                  fill="#929BA5"
                  fontSize="10"
                  fontFamily="monospace"
                >
                  {formatValue(tick)}
                </text>
              </g>
            );
          })}

          {series.map((s) => {
            const pts = data
              .map((row, idx) => {
                const v = row[s.key];
                if (typeof v !== "number" || !Number.isFinite(v)) return null;
                return `${xFor(idx).toFixed(1)},${yFor(v).toFixed(1)}`;
              })
              .filter(Boolean)
              .join(" ");

            return (
              <polyline
                key={s.key}
                fill="none"
                stroke={s.color}
                strokeWidth={1.75}
                points={pts}
              />
            );
          })}

          {/* X-axis boundary labels */}
          <text
            x={padL}
            y={height - 6}
            textAnchor="start"
            fill="#929BA5"
            fontSize="10"
            fontFamily="monospace"
          >
            {formatTime(data[0].timestamp)} UTC
          </text>
          <text
            x={width - padR}
            y={height - 6}
            textAnchor="end"
            fill="#929BA5"
            fontSize="10"
            fontFamily="monospace"
          >
            {formatTime(data[data.length - 1].timestamp)} UTC
          </text>

          {/* Hover crosshair + hit targets */}
          {hoverIdx !== null && (
            <line
              x1={xFor(hoverIdx)}
              y1={padT}
              x2={xFor(hoverIdx)}
              y2={padT + plotH}
              stroke="#929BA5"
              strokeWidth={1}
              strokeDasharray="3 3"
            />
          )}

          {data.map((_, idx) => {
            const segW = plotW / Math.max(1, data.length);
            return (
              <rect
                key={idx}
                x={xFor(idx) - segW / 2}
                y={padT}
                width={Math.max(4, segW)}
                height={plotH}
                fill="transparent"
                onMouseEnter={() => setHoverIdx(idx)}
              />
            );
          })}
        </svg>

        {activeDatum && (
          <div className="mt-1 flex flex-wrap items-center justify-between gap-2 rounded-sm border border-[#292F35] bg-[#0B0D0F] px-2.5 py-1 font-mono text-[11px] text-[#E8ECEF]">
            <span className="text-[#929BA5]">
              {new Date(activeDatum.timestamp).toISOString().replace("T", " ").slice(0, 16)} UTC
            </span>
            <div className="flex flex-wrap gap-3">
              {series.map((s) => {
                const v = activeDatum[s.key];
                return (
                  <span key={s.key} style={{ color: s.color }}>
                    {s.label}: {typeof v === "number" ? formatValue(v) : "N/A"}
                  </span>
                );
              })}
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
