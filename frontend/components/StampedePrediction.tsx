"use client";

import { useMemo } from "react";
import type { ZoneLive, ZoneMetric } from "@/lib/types";

interface Props {
  zones: ZoneLive[];
  history: Record<number, ZoneMetric[]>;
}

type Risk = "normal" | "watch" | "high" | "critical";

function trend(zone: ZoneLive, samples: ZoneMetric[]) {
  const recent = samples.slice(-12);
  if (recent.length < 2) return { rise: 0, sudden: 0, eta: null as number | null };
  const first = recent[0];
  const last = recent[recent.length - 1];
  const spanMinutes = Math.max((new Date(last.at).getTime() - new Date(first.at).getTime()) / 60_000, 1 / 60);
  const rise = (last.density - first.density) / spanMinutes;
  const deltas = recent.slice(1).map((point, index) => {
    const previous = recent[index];
    const seconds = Math.max((new Date(point.at).getTime() - new Date(previous.at).getTime()) / 1000, 1);
    return (point.density - previous.density) / seconds;
  });
  const sudden = Math.max(0, ...deltas);
  const eta = rise > 0 && zone.density < zone.density_crit
    ? (zone.density_crit - zone.density) / rise
    : null;
  return { rise, sudden, eta };
}

function riskFor(zone: ZoneLive, rise: number, sudden: number): Risk {
  const thresholdRatio = zone.density / zone.density_crit;
  if (thresholdRatio >= 1 || (thresholdRatio >= 0.85 && rise >= 0.2)) return "critical";
  if (thresholdRatio >= 0.7 || rise >= 0.35 || sudden >= 0.025) return "high";
  if (thresholdRatio >= 0.5 || rise > 0.1) return "watch";
  return "normal";
}

const STYLE: Record<Risk, { label: string; color: string }> = {
  normal: { label: "Normal", color: "var(--status-good)" },
  watch: { label: "Watch", color: "var(--status-warning)" },
  high: { label: "High rise", color: "var(--status-serious)" },
  critical: { label: "Critical", color: "var(--status-critical)" },
};

export function StampedePrediction({ zones, history }: Props) {
  const rows = useMemo(() => zones.map((zone) => {
    const metrics = history[zone.zone_id] ?? [];
    const { rise, sudden, eta } = trend(zone, metrics);
    const risk = riskFor(zone, rise, sudden);
    return { zone, rise, sudden, eta, risk };
  }).sort((a, b) => STYLE[b.risk].label.localeCompare(STYLE[a.risk].label)), [zones, history]);

  const worst = rows[0];
  return (
    <section className="card p-4" aria-label="Stampede risk prediction">
      <div className="mb-4">
        <h2 className="text-sm font-semibold">Stampede risk prediction</h2>
        <p className="mt-0.5 text-xs" style={{ color: "var(--text-muted)" }}>
          Live density, threshold headroom and rate of rise
        </p>
      </div>
      {worst && (
        <div className="mb-4 border-l-2 pl-3" style={{ borderColor: STYLE[worst.risk].color }}>
          <div className="text-xs" style={{ color: STYLE[worst.risk].color }}>{STYLE[worst.risk].label}</div>
          <div className="mt-1 text-sm font-medium">{worst.zone.name}</div>
          <div className="mt-1 text-xs" style={{ color: "var(--text-secondary)" }}>
            {worst.eta == null ? "No current threshold crossing forecast" : `Critical threshold in about ${Math.max(1, Math.ceil(worst.eta))} min`}
          </div>
        </div>
      )}
      <div className="space-y-3">
        {rows.map(({ zone, rise, sudden, eta, risk }) => {
          const style = STYLE[risk];
          const thresholdPct = Math.min(100, (zone.density / zone.density_crit) * 100);
          return (
            <div key={zone.zone_id}>
              <div className="flex items-center gap-2 text-xs">
                <span className="h-2 w-2 rounded-full" style={{ background: style.color }} />
                <span className="min-w-0 flex-1 truncate">{zone.name}</span>
                <span style={{ color: style.color }}>{style.label}</span>
              </div>
              <div className="mt-1 h-1.5 overflow-hidden" style={{ background: "var(--surface-3)" }}>
                <div className="h-full" style={{ width: `${thresholdPct}%`, background: style.color }} />
              </div>
              <div className="mt-1 grid grid-cols-3 gap-2 text-xs tabular" style={{ color: "var(--text-muted)" }}>
                <span>{zone.head_count} people</span>
                <span>{rise >= 0 ? "+" : ""}{rise.toFixed(2)} p/m2/min</span>
                <span className="text-right">{eta == null ? "steady" : `${Math.max(1, Math.ceil(eta))} min`}</span>
              </div>
              {sudden >= 0.025 && <div className="mt-1 text-xs" style={{ color: "var(--status-serious)" }}>Sudden rise detected</div>}
            </div>
          );
        })}
      </div>
    </section>
  );
}