"use client";

import { useMemo, useState } from "react";
import type { ZoneLive, ZoneMetric } from "@/lib/types";
import { ZONE_SERIES } from "@/lib/types";

interface Props {
  zones: ZoneLive[];
  /** Metric history keyed by zone id, oldest first. */
  history: Record<number, ZoneMetric[]>;
  minutes: number;
  onMinutesChange: (minutes: number) => void;
}

const WIDTH = 900;
const HEIGHT = 260;
const PAD = { top: 16, right: 68, bottom: 28, left: 44 };

const RANGES = [15, 30, 60, 180];

/**
 * Crowd density over time, one line per zone.
 *
 * One y-axis in persons/m² — all three zones share the unit, so they belong on
 * the same scale. Head count is a different measure and lives in its own tiles
 * rather than a second axis.
 *
 * The warning and critical thresholds differ per zone, so they can't be drawn
 * as single reference lines. Instead each zone's current standing against its
 * own thresholds is carried by the legend row and the stat tiles.
 */
export function DensityChart({ zones, history, minutes, onMinutesChange }: Props) {
  const [hoverX, setHoverX] = useState<number | null>(null);
  const [showTable, setShowTable] = useState(false);

  const series = useMemo(
    () =>
      zones
        .map((zone) => ({
          zone,
          color: ZONE_SERIES[zone.zone_id] ?? "var(--text-muted)",
          points: history[zone.zone_id] ?? [],
        }))
        .filter((s) => s.points.length > 0),
    [zones, history],
  );

  const { xMin, xMax, yMax, yStep } = useMemo(() => {
    const all = series.flatMap((s) => s.points);
    if (all.length === 0) {
      return { xMin: 0, xMax: 1, yMax: 1, yStep: 0.25 };
    }
    const times = all.map((p) => new Date(p.at).getTime());
    const peak = Math.max(...all.map((p) => p.density));

    // Snap the axis to a step from the 1/2/5 × 10ⁿ family so the gridlines
    // land on numbers a reader can hold in their head. Dividing the peak into
    // four equal parts gives ticks like 0.63 / 1.25 / 1.88, which are
    // arithmetically correct and useless to read off.
    const target = Math.max(peak * 1.15, 0.4) / 4;
    const magnitude = 10 ** Math.floor(Math.log10(target));
    const step =
      [1, 2, 2.5, 5, 10].find((m) => magnitude * m >= target)! * magnitude;

    return {
      xMin: Math.min(...times),
      xMax: Math.max(...times),
      yMax: Math.ceil(Math.max(peak * 1.15, step) / step) * step,
      yStep: step,
    };
  }, [series]);

  const plotW = WIDTH - PAD.left - PAD.right;
  const plotH = HEIGHT - PAD.top - PAD.bottom;

  const sx = (t: number) =>
    PAD.left + ((t - xMin) / Math.max(xMax - xMin, 1)) * plotW;
  const sy = (d: number) => PAD.top + plotH - (d / yMax) * plotH;

  const yTicks = useMemo(() => {
    const count = Math.round(yMax / yStep);
    // yStep is exact in the 1/2/5 family, but i*0.1 in binary floating point
    // is not — round to the step's own precision so labels never read 0.30000000000000004.
    const places = Math.max(0, -Math.floor(Math.log10(yStep)));
    return Array.from({ length: count + 1 }, (_, i) =>
      +(i * yStep).toFixed(places + 1),
    );
  }, [yMax, yStep]);

  const spanMs = Math.max(xMax - xMin, 1);

  /**
   * Tick labels sized to the span, not the nominal range.
   *
   * The selector says "30m" but the data may only cover the last 90 seconds —
   * after a restart, or on a fresh install. With an hour:minute format every
   * tick then renders the same string, and five identical labels read as a
   * broken axis rather than a short window.
   */
  const fmtTime = useMemo(() => {
    const opts: Intl.DateTimeFormatOptions =
      spanMs < 10 * 60_000
        ? { hour: "2-digit", minute: "2-digit", second: "2-digit" }
        : { hour: "2-digit", minute: "2-digit" };
    return (t: number) => new Date(t).toLocaleTimeString([], opts);
  }, [spanMs]);

  const xTicks = useMemo(() => {
    const raw = Array.from(
      { length: 5 },
      (_, i) => xMin + ((xMax - xMin) / 4) * i,
    );
    // Drop a tick whose label repeats its neighbour — better four ticks than
    // five with a duplicate.
    return raw.filter(
      (t, i) => i === 0 || fmtTime(t) !== fmtTime(raw[i - 1]),
    );
  }, [xMin, xMax, fmtTime]);

  // Nearest sample per series to the crosshair, for the tooltip.
  const hovered = useMemo(() => {
    if (hoverX === null || series.length === 0) return null;
    const t = xMin + ((hoverX - PAD.left) / plotW) * (xMax - xMin);

    const rows = series
      .map((s) => {
        let best = s.points[0];
        let bestDelta = Infinity;
        for (const p of s.points) {
          const delta = Math.abs(new Date(p.at).getTime() - t);
          if (delta < bestDelta) {
            bestDelta = delta;
            best = p;
          }
        }
        return { name: s.zone.name, color: s.color, point: best };
      })
      .sort((a, b) => b.point.density - a.point.density);

    return { t, rows };
  }, [hoverX, series, xMin, xMax, plotW]);

  // Axis label precision follows the step: a 0.5 step needs one decimal, a
  // 0.05 step needs two, and hardcoding either is wrong at the other scale.
  const yPlaces = Math.max(1, -Math.floor(Math.log10(yStep)));

  return (
    <div className="card p-4">
      {/* Filters sit in one row above the chart. */}
      <div className="mb-3 flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2
            className="text-sm font-semibold"
            style={{ color: "var(--text-primary)" }}
          >
            Crowd density by zone
          </h2>
          <p className="text-xs" style={{ color: "var(--text-muted)" }}>
            persons per m², last {minutes} minutes
          </p>
        </div>

        <div className="flex items-center gap-1">
          {RANGES.map((r) => (
            <button
              key={r}
              onClick={() => onMinutesChange(r)}
              className="rounded px-2 py-1 text-xs transition-colors"
              style={{
                background: r === minutes ? "var(--gridline)" : "transparent",
                color:
                  r === minutes
                    ? "var(--text-primary)"
                    : "var(--text-secondary)",
              }}
            >
              {r < 60 ? `${r}m` : `${r / 60}h`}
            </button>
          ))}
          <button
            onClick={() => setShowTable((v) => !v)}
            className="ml-2 rounded px-2 py-1 text-xs"
            style={{ color: "var(--text-secondary)" }}
          >
            {showTable ? "Chart" : "Table"}
          </button>
        </div>
      </div>

      {/* Legend — always present for two or more series. */}
      <div className="mb-2 flex flex-wrap gap-4">
        {series.map((s) => (
          <div key={s.zone.zone_id} className="flex items-center gap-1.5">
            <span
              aria-hidden
              className="inline-block h-2 w-2 rounded-full"
              style={{ background: s.color }}
            />
            <span className="text-xs" style={{ color: "var(--text-secondary)" }}>
              {s.zone.name}
            </span>
          </div>
        ))}
      </div>

      {showTable ? (
        <TableView series={series} />
      ) : series.length === 0 ? (
        <div
          className="flex h-[260px] items-center justify-center text-sm"
          style={{ color: "var(--text-muted)" }}
        >
          Waiting for metrics from the edge node…
        </div>
      ) : (
        <svg
          viewBox={`0 0 ${WIDTH} ${HEIGHT}`}
          className="w-full"
          role="img"
          aria-label="Crowd density over time by zone"
          onMouseMove={(e) => {
            const rect = e.currentTarget.getBoundingClientRect();
            const x = ((e.clientX - rect.left) / rect.width) * WIDTH;
            setHoverX(x >= PAD.left && x <= PAD.left + plotW ? x : null);
          }}
          onMouseLeave={() => setHoverX(null)}
        >
          {/* Recessive grid */}
          {yTicks.map((v) => (
            <g key={v}>
              <line
                x1={PAD.left}
                x2={PAD.left + plotW}
                y1={sy(v)}
                y2={sy(v)}
                stroke="var(--gridline)"
                strokeWidth={1}
              />
              <text
                x={PAD.left - 8}
                y={sy(v) + 4}
                textAnchor="end"
                fontSize={10}
                className="tabular"
                fill="var(--text-muted)"
              >
                {v.toFixed(yPlaces)}
              </text>
            </g>
          ))}

          {xTicks.map((t, i) => (
            <text
              key={i}
              x={sx(t)}
              y={HEIGHT - 8}
              textAnchor="middle"
              fontSize={10}
              className="tabular"
              fill="var(--text-muted)"
            >
              {fmtTime(t)}
            </text>
          ))}

          <line
            x1={PAD.left}
            x2={PAD.left + plotW}
            y1={PAD.top + plotH}
            y2={PAD.top + plotH}
            stroke="var(--baseline)"
            strokeWidth={1}
          />

          {/* Series — 2px lines */}
          {series.map((s) => {
            const d = s.points
              .map((p, i) => {
                const x = sx(new Date(p.at).getTime());
                const y = sy(p.density);
                return `${i === 0 ? "M" : "L"}${x.toFixed(1)},${y.toFixed(1)}`;
              })
              .join(" ");

            const last = s.points[s.points.length - 1];

            return (
              <g key={s.zone.zone_id}>
                <path
                  d={d}
                  fill="none"
                  stroke={s.color}
                  strokeWidth={2}
                  strokeLinejoin="round"
                  strokeLinecap="round"
                />
                {/* Direct label at the line end — three series, so all get one. */}
                <circle
                  cx={sx(new Date(last.at).getTime())}
                  cy={sy(last.density)}
                  r={4}
                  fill={s.color}
                  stroke="var(--surface-1)"
                  strokeWidth={2}
                />
                <text
                  x={PAD.left + plotW + 8}
                  y={sy(last.density) + 4}
                  fontSize={11}
                  className="tabular"
                  fill="var(--text-secondary)"
                >
                  {last.density.toFixed(2)}
                </text>
              </g>
            );
          })}

          {/* Crosshair */}
          {hoverX !== null && (
            <line
              x1={hoverX}
              x2={hoverX}
              y1={PAD.top}
              y2={PAD.top + plotH}
              stroke="var(--text-muted)"
              strokeWidth={1}
              strokeDasharray="3 3"
            />
          )}
        </svg>
      )}

      {hovered && !showTable && (
        <div
          className="mt-2 inline-block rounded border px-3 py-2 text-xs"
          style={{
            background: "var(--page-plane)",
            borderColor: "var(--border-hairline)",
          }}
        >
          <div className="mb-1 tabular" style={{ color: "var(--text-muted)" }}>
            {fmtTime(hovered.t)}
          </div>
          {hovered.rows.map((row) => (
            <div key={row.name} className="flex items-center gap-2">
              <span
                aria-hidden
                className="inline-block h-2 w-2 rounded-full"
                style={{ background: row.color }}
              />
              <span style={{ color: "var(--text-secondary)" }}>{row.name}</span>
              <span
                className="ml-auto tabular"
                style={{ color: "var(--text-primary)" }}
              >
                {row.point.density.toFixed(2)} p/m²
              </span>
              <span className="tabular" style={{ color: "var(--text-muted)" }}>
                {row.point.head_count} ppl
              </span>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

function TableView({
  series,
}: {
  series: { zone: ZoneLive; color: string; points: ZoneMetric[] }[];
}) {
  return (
    <div className="max-h-[260px] overflow-auto">
      <table className="w-full text-xs">
        <thead>
          <tr style={{ color: "var(--text-muted)" }}>
            <th className="p-1 text-left font-medium">Time</th>
            {series.map((s) => (
              <th key={s.zone.zone_id} className="p-1 text-right font-medium">
                {s.zone.name}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {(series[0]?.points ?? []).slice(-40).map((_, rowIndex, arr) => {
            const offset = (series[0]?.points.length ?? 0) - arr.length;
            const i = offset + rowIndex;
            return (
              <tr key={i} style={{ color: "var(--text-secondary)" }}>
                <td className="p-1 tabular">
                  {new Date(series[0].points[i].at).toLocaleTimeString()}
                </td>
                {series.map((s) => (
                  <td key={s.zone.zone_id} className="p-1 text-right tabular">
                    {s.points[i]?.density.toFixed(2) ?? "—"}
                  </td>
                ))}
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
