import type { Device, Incident, ZoneLive, ZoneMetric } from "@/lib/types";

export function RiskPanel({ zones, incidents, cameras, history }: { zones: ZoneLive[]; incidents: Incident[]; cameras: Device[]; history: Record<number, ZoneMetric[]> }) {
  const criticalZones = zones.filter((zone) => zone.status === "critical");
  const warningZones = zones.filter((zone) => zone.status === "warning");
  const staleZones = zones.filter((zone) => zone.status === "stale");
  const offline = cameras.filter((camera) => camera.state === "offline");
  const highIncidents = incidents.filter((incident) => incident.severity === "critical" || incident.severity === "high");
  const rapidRises = zones.flatMap((zone) => {
    const points = history[zone.zone_id] ?? [];
    const latest = points.at(-1);
    if (!latest) return [];
    const cutoff = new Date(latest.at).getTime() - 30_000;
    const baseline = points.find((point) => new Date(point.at).getTime() >= cutoff) ?? latest;
    const people = latest.head_count - baseline.head_count;
    const density = latest.density - baseline.density;
    const seconds = Math.max(1, Math.round((new Date(latest.at).getTime() - new Date(baseline.at).getTime()) / 1000));
    return people >= 3 && density >= Math.max(0.08, zone.density_warn * 0.2) ? [{ zone, people, seconds }] : [];
  });
  const score = Math.min(100, criticalZones.length * 35 + warningZones.length * 16 + rapidRises.length * 48 + staleZones.length * 7 + offline.length * 5 + highIncidents.length * 18);
  const status = score >= 70 ? "Critical" : score >= 40 ? "High" : score >= 15 ? "Guarded" : "Stable";
  const color = score >= 70 ? "var(--status-critical)" : score >= 40 ? "var(--status-serious)" : score >= 15 ? "var(--status-warning)" : "var(--status-good)";
  const reasons = [
    ...rapidRises.map(({ zone, people, seconds }) => `${zone.name}: +${people} people in ${seconds}s`),
    criticalZones.length ? `${criticalZones.length} zone${criticalZones.length === 1 ? "" : "s"} above critical density` : null,
    warningZones.length ? `${warningZones.length} zone${warningZones.length === 1 ? "" : "s"} approaching threshold` : null,
    highIncidents.length ? `${highIncidents.length} high-priority active alert${highIncidents.length === 1 ? "" : "s"}` : null,
    offline.length ? `${offline.length} camera${offline.length === 1 ? "" : "s"} offline` : null,
    staleZones.length ? `${staleZones.length} zone${staleZones.length === 1 ? "" : "s"} without recent telemetry` : null,
  ].filter(Boolean) as string[];
  const recommendation = criticalZones.length || rapidRises.length ? "Verify the rise on the linked camera, meter inbound flow, and dispatch marshals." : highIncidents.length ? "Open the alert queue, verify on the linked camera, then dispatch or resolve." : offline.length ? "Restore the offline camera before relying on the affected zone." : "Continue monitoring live feeds and review density trends.";

  return <section className="card p-4">
    <div className="flex items-start justify-between gap-3"><div><h2 className="text-sm font-semibold">Operational risk</h2><p className="mt-0.5 text-xs" style={{ color: "var(--text-muted)" }}>Live explainable score</p></div><span className="text-xs font-medium" style={{ color }}>{status}</span></div>
    <div className="mt-5 flex items-end gap-3"><span className="text-5xl font-semibold tabular" style={{ color }}>{score}</span><span className="mb-1 text-xs" style={{ color: "var(--text-muted)" }}>/100</span></div>
    <div className="mt-3 h-2 overflow-hidden rounded-full" style={{ background: "var(--surface-3)" }}><div className="h-full transition-all duration-500" style={{ width: `${score}%`, background: color }} /></div>
    <div className="mt-4 space-y-2 text-xs" style={{ color: "var(--text-secondary)" }}>{reasons.length ? reasons.slice(0, 3).map((reason) => <div key={reason}>{reason}</div>) : <div>No active risk drivers.</div>}</div>
    <div className="mt-4 border-t pt-3 text-xs" style={{ borderColor: "var(--border-hairline)", color: "var(--text-secondary)" }}><span className="block font-medium" style={{ color: "var(--text-primary)" }}>Recommended action</span><span className="mt-1 block">{recommendation}</span></div>
  </section>;
}