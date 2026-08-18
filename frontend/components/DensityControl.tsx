"use client";

import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import { ZONE_SERIES, type ZoneLive } from "@/lib/types";

interface Props {
  zone: ZoneLive;
  onSaved: () => void;
}

/** Matches ZoneThresholdsIn on the backend, which rejects anything outside. */
const MIN = 0.2;
const MAX = 12;
const STEP = 0.1;

const STATUS_LABEL: Record<ZoneLive["status"], string> = {
  normal: "Normal",
  warning: "Warning",
  critical: "Critical",
  stale: "No data",
};

const STATUS_COLOR: Record<ZoneLive["status"], string> = {
  normal: "var(--status-good)",
  warning: "var(--status-warning)",
  critical: "var(--status-critical)",
  stale: "var(--text-muted)",
};

const STATUS_GLYPH: Record<ZoneLive["status"], string> = {
  normal: "●",
  warning: "▲",
  critical: "⬤",
  stale: "○",
};

/**
 * One zone: current density as a meter, and the two thresholds it is judged
 * against, adjustable.
 *
 * The meter's fill carries severity and its track is the same ramp a step
 * lighter, so the state reads across the whole bar rather than only where the
 * fill ends.
 *
 * These are the *command tier's* classification bands — what the console
 * calls normal, warning and critical. They are not the edge node's detection
 * thresholds, which live in edge.yaml and decide whether a stampede precursor
 * fires at all. Keeping them separate is deliberate: an operator retuning a
 * dashboard slider must not silently retune the detector.
 */
export function DensityControl({ zone, onSaved }: Props) {
  const [warn, setWarn] = useState(zone.density_warn);
  const [crit, setCrit] = useState(zone.density_crit);
  const [open, setOpen] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Adopt server values whenever they change underneath us — another console
  // may have retuned this zone, and the WebSocket tells us so.
  useEffect(() => {
    setWarn(zone.density_warn);
    setCrit(zone.density_crit);
  }, [zone.density_warn, zone.density_crit]);

  const dirty = warn !== zone.density_warn || crit !== zone.density_crit;
  const invalid = crit <= warn;

  const save = async () => {
    if (invalid) return;
    setSaving(true);
    setError(null);
    try {
      await api.setZoneThresholds(zone.zone_id, warn, crit);
      onSaved();
    } catch (e) {
      // 403 is the common one: changing alarm thresholds is supervisor-and-above.
      setError(
        e instanceof Error && e.message.toLowerCase().includes("forbidden")
          ? "Supervisor role required"
          : "Could not save",
      );
    } finally {
      setSaving(false);
    }
  };

  const reset = () => {
    setWarn(zone.density_warn);
    setCrit(zone.density_crit);
    setError(null);
  };

  const series = ZONE_SERIES[zone.zone_id] ?? "var(--series-1)";
  // Scale the meter to the critical threshold with headroom, so the fill has
  // somewhere to go when a zone goes past critical.
  const ceiling = Math.max(crit * 1.25, zone.density, 0.5);
  const pct = (v: number) => `${Math.min(100, (v / ceiling) * 100)}%`;

  return (
    <div className="card p-4">
      <div className="flex items-start justify-between gap-2">
        <div className="flex items-center gap-2">
          <span
            aria-hidden
            className="h-2 w-2 rounded-full"
            style={{ background: series }}
          />
          <span className="text-sm font-medium">{zone.name}</span>
        </div>
        <span className="flex items-center gap-1.5 text-xs">
          <span
            aria-hidden
            className={zone.status === "critical" ? "pulse-critical" : undefined}
            style={{ color: STATUS_COLOR[zone.status] }}
          >
            {STATUS_GLYPH[zone.status]}
          </span>
          <span style={{ color: "var(--text-secondary)" }}>
            {STATUS_LABEL[zone.status]}
          </span>
        </span>
      </div>

      <div className="mt-3 flex items-baseline gap-1.5">
        <span className="text-3xl font-semibold leading-none">
          {zone.density.toFixed(2)}
        </span>
        <span className="text-xs" style={{ color: "var(--text-secondary)" }}>
          p/m²
        </span>
        <span className="ml-auto text-xs" style={{ color: "var(--text-muted)" }}>
          {zone.head_count} people
          {zone.mean_speed != null && ` · ${zone.mean_speed.toFixed(2)} m/s`}
        </span>
      </div>

      {/* Meter. Fill = severity, track = the same ramp a step lighter. */}
      <div
        className="relative mt-3 h-1.5 overflow-hidden rounded-full"
        style={{ background: "var(--surface-3)" }}
        role="meter"
        aria-valuenow={zone.density}
        aria-valuemin={0}
        aria-valuemax={ceiling}
        aria-label={`${zone.name} density`}
      >
        <div
          className="absolute inset-y-0 left-0 rounded-full"
          style={{ width: pct(zone.density), background: STATUS_COLOR[zone.status] }}
        />
      </div>

      {/* Threshold ticks sit under the meter on the same scale, so the numbers
          below and the bar above are the same measurement. */}
      <div className="relative mt-1 h-4">
        <span
          className="absolute -translate-x-1/2 text-[10px]"
          style={{ left: pct(warn), color: "var(--status-warning)" }}
        >
          ▲{warn.toFixed(1)}
        </span>
        <span
          className="absolute -translate-x-1/2 text-[10px]"
          style={{ left: pct(crit), color: "var(--status-critical)" }}
        >
          ⬤{crit.toFixed(1)}
        </span>
      </div>

      <button
        onClick={() => setOpen((o) => !o)}
        className="mt-2 text-xs"
        style={{ color: "var(--accent-ink)" }}
        aria-expanded={open}
      >
        {open ? "Hide thresholds" : "Adjust thresholds"}
      </button>

      {open && (
        <div className="mt-3 flex flex-col gap-3">
          <label className="block text-xs" style={{ color: "var(--text-secondary)" }}>
            <span className="flex items-center justify-between">
              <span>Warning at</span>
              <span className="tabular" style={{ color: "var(--status-warning)" }}>
                {warn.toFixed(1)} p/m²
              </span>
            </span>
            <input
              type="range"
              className="slider mt-1.5"
              min={MIN}
              max={MAX}
              step={STEP}
              value={warn}
              onChange={(e) => setWarn(Number(e.target.value))}
              disabled={saving}
            />
          </label>

          <label className="block text-xs" style={{ color: "var(--text-secondary)" }}>
            <span className="flex items-center justify-between">
              <span>Critical at</span>
              <span className="tabular" style={{ color: "var(--status-critical)" }}>
                {crit.toFixed(1)} p/m²
              </span>
            </span>
            <input
              type="range"
              className="slider mt-1.5"
              min={MIN}
              max={MAX}
              step={STEP}
              value={crit}
              onChange={(e) => setCrit(Number(e.target.value))}
              disabled={saving}
            />
          </label>

          {invalid && (
            <p className="text-xs" style={{ color: "var(--status-serious)" }}>
              <span aria-hidden>◆ </span>
              Critical must be above warning — otherwise the warning band can
              never be reached.
            </p>
          )}
          {error && (
            <p className="text-xs" style={{ color: "var(--status-critical)" }}>
              <span aria-hidden>⬤ </span>
              {error}
            </p>
          )}

          <div className="flex items-center gap-2">
            <button
              onClick={save}
              disabled={!dirty || invalid || saving}
              className="rounded-lg px-3 py-1.5 text-xs font-medium disabled:opacity-40"
              style={{ background: "var(--accent)", color: "#fff" }}
            >
              {saving ? "Saving…" : "Save"}
            </button>
            {dirty && (
              <button
                onClick={reset}
                disabled={saving}
                className="rounded-lg px-3 py-1.5 text-xs"
                style={{ background: "var(--surface-2)", color: "var(--text-secondary)" }}
              >
                Reset
              </button>
            )}
            <span className="ml-auto text-[10px]" style={{ color: "var(--text-faint)" }}>
              Console bands only · not the edge detector
            </span>
          </div>
        </div>
      )}
    </div>
  );
}
