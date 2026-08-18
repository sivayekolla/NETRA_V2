"use client";

import { Sparkline } from "./Sparkline";

interface Props {
  label: string;
  value: string | number;
  unit?: string;
  /** Status is shown as glyph + colour + label, never colour alone. */
  status?: "good" | "warning" | "serious" | "critical" | "neutral";
  statusLabel?: string;
  detail?: string;
  /** Trend samples, newest last. */
  trend?: number[];
  /** Stroke for the trend. Never the violet accent — see globals.css. */
  trendColor?: string;
  /** Signed change vs a named period, e.g. { value: -12.4, period: "15 min" }. */
  delta?: { value: number; period: string; upIsGood?: boolean } | null;
  /** Renders larger, as the one figure the view leads with. Use once. */
  hero?: boolean;
  icon?: React.ReactNode;
}

const STATUS_COLOR: Record<string, string> = {
  good: "var(--status-good)",
  warning: "var(--status-warning)",
  serious: "var(--status-serious)",
  critical: "var(--status-critical)",
  neutral: "var(--text-muted)",
};

const STATUS_GLYPH: Record<string, string> = {
  good: "●",
  warning: "▲",
  serious: "◆",
  critical: "⬤",
  neutral: "○",
};

export function StatTile({
  label,
  value,
  unit,
  status = "neutral",
  statusLabel,
  detail,
  trend,
  trendColor = "var(--text-muted)",
  delta,
  hero = false,
  icon,
}: Props) {
  // Direction × whether up is good. A rising crowd count is not good news, so
  // the caller says which way is which rather than the tile assuming up=green.
  const upIsGood = delta?.upIsGood ?? true;
  const deltaGood = delta ? delta.value >= 0 === upIsGood : true;
  const deltaColor = !delta
    ? "var(--text-muted)"
    : delta.value === 0
      ? "var(--text-muted)"
      : deltaGood
        ? "var(--status-good)"
        : "var(--status-serious)";

  return (
    <div className="card flex flex-col gap-3 p-4">
      <div className="flex items-start justify-between gap-2">
        <div className="flex items-center gap-2">
          {icon && (
            <span
              className="grid h-7 w-7 place-items-center rounded-lg"
              style={{ background: "var(--accent-soft)", color: "var(--accent-ink)" }}
              aria-hidden
            >
              {icon}
            </span>
          )}
          <span className="text-xs" style={{ color: "var(--text-muted)" }}>
            {label}
          </span>
        </div>

        {delta && (
          <span
            className="chip tabular"
            style={{ color: deltaColor, fontSize: 11, padding: "2px 8px" }}
            title={`vs ${delta.period} ago`}
          >
            <span aria-hidden>{delta.value > 0 ? "↑" : delta.value < 0 ? "↓" : "→"}</span>
            {Math.abs(delta.value).toFixed(1)}%
          </span>
        )}
      </div>

      <div className="flex items-end justify-between gap-3">
        <div className="flex items-baseline gap-1.5">
          {/*
            Proportional figures, not tabular: tabular-nums gives every digit
            the width of a '0', which makes a large standalone value look
            loose. Tabular is for columns that must align.
          */}
          <span
            className={`${hero ? "text-5xl" : "text-3xl"} font-semibold leading-none`}
            style={{ color: "var(--text-primary)" }}
          >
            {value}
          </span>
          {unit && (
            <span className="text-sm" style={{ color: "var(--text-secondary)" }}>
              {unit}
            </span>
          )}
        </div>

        {trend && trend.length > 1 && (
          <Sparkline points={trend} color={trendColor} width={hero ? 132 : 104} height={34} />
        )}
      </div>

      {(statusLabel || detail) && (
        <div className="flex flex-col gap-1">
          {statusLabel && (
            <div className="flex items-center gap-1.5 text-xs">
              <span
                aria-hidden
                className={status === "critical" ? "pulse-critical" : undefined}
                style={{ color: STATUS_COLOR[status] }}
              >
                {STATUS_GLYPH[status]}
              </span>
              <span style={{ color: "var(--text-secondary)" }}>{statusLabel}</span>
            </div>
          )}
          {detail && (
            <div className="text-xs" style={{ color: "var(--text-muted)" }}>
              {detail}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
