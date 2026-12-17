"use client";

/**
 * Charts follow the dataviz method: one series per chart in the validated
 * series-1 cobalt, status colors only for status (always with icon + label),
 * thin marks with rounded data ends, recessive grid, hover tooltips, and a
 * data table for every chart.
 */

import { CheckCircle2, CircleHelp, CircleMinus, XCircle, type LucideIcon } from "lucide-react";
import type { ReactNode } from "react";
import {
  Area,
  AreaChart,
  Bar,
  BarChart,
  CartesianGrid,
  LabelList,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";

const SERIES = "var(--viz-series-1)";
const GRID = "var(--viz-grid)";
const INK2 = "var(--viz-ink-2)";

function TooltipBox({ title, children }: { title: ReactNode; children: ReactNode }) {
  return (
    <div className="rounded-md border bg-popover px-3 py-2 text-xs text-popover-foreground shadow-md">
      <div className="font-medium">{title}</div>
      <div className="mt-0.5 text-muted-foreground">{children}</div>
    </div>
  );
}

export function DataTable({
  caption,
  columns,
  rows,
}: {
  caption: string;
  columns: string[];
  rows: (string | number)[][];
}) {
  return (
    <details className="mt-2 text-sm">
      <summary className="cursor-pointer text-xs text-muted-foreground hover:text-foreground">
        Show data table
      </summary>
      <table className="mt-2 w-full text-left text-xs">
        <caption className="sr-only">{caption}</caption>
        <thead>
          <tr>
            {columns.map((c) => (
              <th key={c} scope="col" className="border-b py-1 pr-2 font-medium">
                {c}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row, i) => (
            <tr key={i}>
              {row.map((cell, j) => (
                <td key={j} className="border-b py-1 pr-2 tabular-nums">
                  {cell}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </details>
  );
}

export interface BarDatum {
  label: string;
  value: number | null; // null = not assessed
  hint?: string;
}

/** Horizontal bars, one series, value at the tip. */
export function HBarChart({
  data,
  max,
  unit = "",
  ariaLabel,
  valueLabel = "Score",
}: {
  data: BarDatum[];
  max: number;
  unit?: string;
  ariaLabel: string;
  valueLabel?: string;
}) {
  // Recharts draws no label for a zero-length bar, so a not-assessed row says so in
  // its category label instead; the tooltip and data table say it too.
  const rows = data.map((d) => ({
    ...d,
    axisLabel: d.value === null ? `${d.label} (not assessed)` : d.label,
    plotted: d.value ?? 0,
    tip: d.value === null ? "" : `${d.value}${unit}`,
  }));
  const height = Math.max(120, rows.length * 40 + 24);
  return (
    <figure aria-label={ariaLabel}>
      <div style={{ height }} role="img" aria-label={ariaLabel}>
        <ResponsiveContainer width="100%" height="100%">
          <BarChart data={rows} layout="vertical" margin={{ top: 4, right: 56, bottom: 4, left: 8 }}>
            <CartesianGrid horizontal={false} stroke={GRID} strokeWidth={1} />
            <XAxis
              type="number"
              domain={[0, max]}
              tick={{ fill: INK2, fontSize: 11 }}
              axisLine={false}
              tickLine={false}
            />
            <YAxis
              type="category"
              dataKey="axisLabel"
              width={170}
              tick={{ fill: "currentColor", fontSize: 12 }}
              axisLine={false}
              tickLine={false}
            />
            <Tooltip
              cursor={{ fill: "var(--muted)", opacity: 0.5 }}
              content={({ active, payload }) => {
                const d = active ? (payload?.[0]?.payload as BarDatum | undefined) : undefined;
                if (!d) return null;
                return (
                  <TooltipBox title={d.label}>
                    {d.value === null ? "Not assessed" : `${valueLabel}: ${d.value}${unit}`}
                    {d.hint ? <div>{d.hint}</div> : null}
                  </TooltipBox>
                );
              }}
            />
            <Bar dataKey="plotted" fill={SERIES} barSize={16} radius={[0, 4, 4, 0]} isAnimationActive={false}>
              <LabelList
                dataKey="tip"
                position="right"
                className="fill-foreground text-xs tabular-nums"
              />
            </Bar>
          </BarChart>
        </ResponsiveContainer>
      </div>
      <DataTable
        caption={ariaLabel}
        columns={["Item", valueLabel]}
        rows={data.map((d) => [d.label, d.value === null ? "Not assessed" : `${d.value}${unit}`])}
      />
    </figure>
  );
}

export interface PointDatum {
  x: string; // display label (date)
  y: number;
  title?: string;
}

/** A single trend line with end-value label, crosshair tooltip and table. */
export function TrendChart({
  data,
  max,
  ariaLabel,
  valueLabel = "Score",
}: {
  data: PointDatum[];
  max: number;
  ariaLabel: string;
  valueLabel?: string;
}) {
  return (
    <figure aria-label={ariaLabel}>
      <div className="h-56" role="img" aria-label={ariaLabel}>
        <ResponsiveContainer width="100%" height="100%">
          <AreaChart data={data} margin={{ top: 16, right: 32, bottom: 4, left: 0 }}>
            <CartesianGrid vertical={false} stroke={GRID} strokeWidth={1} />
            <XAxis dataKey="x" tick={{ fill: INK2, fontSize: 11 }} axisLine={{ stroke: "var(--viz-axis)" }} tickLine={false} />
            <YAxis domain={[0, max]} width={32} tick={{ fill: INK2, fontSize: 11 }} axisLine={false} tickLine={false} />
            <Tooltip
              cursor={{ stroke: "var(--viz-axis)", strokeWidth: 1 }}
              content={({ active, payload }) => {
                const d = active ? (payload?.[0]?.payload as PointDatum | undefined) : undefined;
                if (!d) return null;
                return (
                  <TooltipBox title={d.title ?? d.x}>
                    {valueLabel}: {d.y}
                  </TooltipBox>
                );
              }}
            />
            <Area
              type="linear"
              dataKey="y"
              fill={SERIES}
              fillOpacity={0.07}
              stroke={SERIES}
              strokeWidth={2}
              strokeLinecap="round"
              strokeLinejoin="round"
              dot={{ r: 3.5, fill: "var(--card)", fillOpacity: 1, stroke: SERIES, strokeWidth: 2 }}
              activeDot={{ r: 6, fill: SERIES, stroke: "var(--card)", strokeWidth: 2 }}
              isAnimationActive={false}
            >
              <LabelList
                dataKey="y"
                position="top"
                className="fill-foreground text-xs tabular-nums"
                content={({ x, y, value, index }) =>
                  index === data.length - 1 ? (
                    <text x={Number(x)} y={Number(y) - 10} textAnchor="middle" className="fill-foreground text-xs">
                      {String(value)}
                    </text>
                  ) : null
                }
              />
            </Area>
          </AreaChart>
        </ResponsiveContainer>
      </div>
      <DataTable
        caption={ariaLabel}
        columns={["When", valueLabel]}
        rows={data.map((d) => [d.title ?? d.x, d.y])}
      />
    </figure>
  );
}

export interface MeterDatum {
  key: string;
  label: string;
  weight: string;
  value: number | null; // null = not assessed
  color: string;
  note?: string | null;
}

/** Labelled meters out of 100; every value is written out, so no table is needed. */
export function ScoreMeters({ data }: { data: MeterDatum[] }) {
  return (
    <ul className="space-y-4">
      {data.map((d) => (
        <li key={d.key}>
          <div className="mb-1.5 flex items-baseline justify-between gap-3 text-[13.5px]">
            <span>
              {d.label} <span className="text-muted-foreground">· {d.weight}</span>
            </span>
            <span className="shrink-0 font-mono text-[12.5px] tabular-nums">{d.value ?? "Not assessed"}</span>
          </div>
          <div className="h-2 overflow-hidden rounded bg-muted" aria-hidden>
            {d.value ? <div className="h-full rounded" style={{ width: `${d.value}%`, background: d.color }} /> : null}
          </div>
          {d.note ? <p className="mt-1 text-xs text-muted-foreground">{d.note}</p> : null}
        </li>
      ))}
    </ul>
  );
}

// ------------------------------------------------------------------ skill status

export const MATCH_STATUS: Record<
  string,
  { label: string; color: string; icon: LucideIcon; textClass: string }
> = {
  matched: { label: "Matched", color: "var(--viz-good)", icon: CheckCircle2, textClass: "text-success" },
  partial: { label: "Partial", color: "var(--viz-warning)", icon: CircleMinus, textClass: "text-warning" },
  missing: { label: "Missing", color: "var(--viz-critical)", icon: XCircle, textClass: "text-destructive" },
  unverifiable: {
    label: "Can't verify",
    color: "var(--viz-neutral)",
    icon: CircleHelp,
    textClass: "text-muted-foreground",
  },
};

/** One stacked bar of skill statuses: 2px surface gaps, legend with icons and counts. */
export function StatusBar({ counts }: { counts: Record<string, number> }) {
  const entries = Object.entries(MATCH_STATUS)
    .map(([key, info]) => ({ key, info, count: counts[key] ?? 0 }))
    .filter((e) => e.count > 0);
  const total = entries.reduce((n, e) => n + e.count, 0);
  if (!total) return null;
  return (
    <figure aria-label="Skills by match status">
      <div className="flex h-2 w-full gap-[2px] overflow-hidden rounded-full" aria-hidden>
        {entries.map((e) => (
          <div
            key={e.key}
            title={`${e.info.label}: ${e.count}`}
            style={{ width: `${(e.count / total) * 100}%`, background: e.info.color }}
          />
        ))}
      </div>
      <figcaption>
        <ul className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-xs">
          {entries.map((e) => {
            const Icon = e.info.icon;
            return (
              <li key={e.key} className="flex items-center gap-1">
                <Icon className={`size-3.5 ${e.info.textClass}`} aria-hidden />
                <span>
                  {e.info.label} <span className="tabular-nums text-muted-foreground">{e.count}</span>
                </span>
              </li>
            );
          })}
        </ul>
      </figcaption>
    </figure>
  );
}
