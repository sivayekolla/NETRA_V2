"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useRouter } from "next/navigation";

import { CameraManager } from "@/components/CameraManager";
import { ClientPortal } from "@/components/ClientPortal";
import { CameraModal } from "@/components/CameraModal";
import { DensityChart } from "@/components/DensityChart";
import { DensityControl } from "@/components/DensityControl";
import { DeviceStrip } from "@/components/DeviceStrip";
import { IncidentQueue } from "@/components/IncidentQueue";
import { LiveCameraGrid } from "@/components/LiveCameraGrid";
import { Playback } from "@/components/Playback";
import { RiskPanel } from "@/components/RiskPanel";
import { StatTile } from "@/components/StatTile";
import { StampedePrediction } from "@/components/StampedePrediction";
import { ApiError, api, clearTokens, getToken } from "@/lib/api";
import { useLiveFeed } from "@/lib/useLiveFeed";
import { ZONE_SERIES } from "@/lib/types";
import type {
  Client,
  Device,
  Gate,
  Incident,
  SystemHealth,
  ZoneLive,
  ZoneMetric,
} from "@/lib/types";

/** Slow-changing data is polled; alarms arrive over the websocket. */
const AUTO_REFRESH_MS = 20_000;
const SPARK_POINTS = 24;

/** Even-spaced downsample to at most `count` points, keeping first and last. */
function sample(values: number[], count = SPARK_POINTS): number[] {
  if (values.length <= count) return values;
  const step = (values.length - 1) / (count - 1);
  return Array.from({ length: count }, (_, i) => values[Math.round(i * step)]);
}

/** Percent change across a series, or null when there is nothing to compare. */
function changePct(values: number[]): number | null {
  if (values.length < 2) return null;
  const first = values[0];
  const last = values[values.length - 1];
  if (first === 0) return last === 0 ? 0 : null;
  return ((last - first) / Math.abs(first)) * 100;
}

const NAV = [
  { id: "overview", label: "Live feed", icon: "Ã¢â€“Â¦" },
  { id: "cameras", label: "Cameras", icon: "Ã¢â€”â€°" },
  { id: "playback", label: "Playback", icon: "Ã¢â€“Â¶" },
  { id: "density", label: "Crowd density", icon: "Ã¢â€”Â " },
  { id: "zones", label: "Zones", icon: "Ã¢â€“Â¤" },
  { id: "devices", label: "Devices & access", icon: "Ã¢â€“Â£" },
  { id: "alarms", label: "Alarm queue", icon: "Ã¢â€”Ë†" },
];

export default function Dashboard() {
  const router = useRouter();

  const [zones, setZones] = useState<ZoneLive[]>([]);
  const [clients, setClients] = useState<Client[]>([]);
  const [history, setHistory] = useState<Record<number, ZoneMetric[]>>({});
  const [incidents, setIncidents] = useState<Incident[]>([]);
  const [devices, setDevices] = useState<Device[]>([]);
  const [gates, setGates] = useState<Gate[]>([]);
  const [health, setHealth] = useState<SystemHealth | null>(null);
  const [minutes, setMinutes] = useState(30);
  const [openCamera, setOpenCamera] = useState<Device | null>(null);
  const [section, setSection] = useState("devices");
  const [loading, setLoading] = useState(true);

  const minutesRef = useRef(minutes);
  minutesRef.current = minutes;

  useEffect(() => {
    if (!getToken()) router.replace("/login");
  }, [router]);

  const handleApiError = useCallback((error: unknown) => {
    if (error instanceof ApiError && error.status === 401) {
      clearTokens();
      router.replace("/login");
      return;
    }
    console.error(error);
  }, [router]);
  const refreshIncidents = useCallback(async () => {
    try {
      setIncidents(await api.incidents());
    } catch (error) {
      handleApiError(error);
    }
  }, [handleApiError]);

  const refreshSlow = useCallback(async () => {
    try {
      const [d, g, h] = await Promise.all([
        api.devices(),
        api.gates(),
        api.health(),
      ]);
      setDevices(d);
      setGates(g);
      setHealth(h);
    } catch (error) {
      handleApiError(error);
    }
  }, [handleApiError]);

  const refreshZones = useCallback(async () => {
    try {
      const live = await api.zonesLive();
      setZones(live);

      const series = await Promise.all(
        live.map((z) => api.zoneHistory(z.zone_id, minutesRef.current)),
      );
      setHistory(
        Object.fromEntries(live.map((z, i) => [z.zone_id, series[i]])),
      );
    } catch (error) {
      handleApiError(error);
    }
  }, [handleApiError]);

  useEffect(() => {
    // Don't poll without a token. The redirect above is queued, not
    // immediate, so on a cold visit this effect would otherwise fire six
    // unauthenticated requests, take six 401s, and clear tokens on the way
    // out Ã¢â‚¬â€ a burst of console errors on every first load.
    if (!getToken()) return;

    const refreshDashboard = async () => {
      await Promise.all([refreshZones(), refreshIncidents(), refreshSlow()]);
      setLoading(false);
    };
    refreshDashboard();

    const dashboardTimer = setInterval(refreshDashboard, AUTO_REFRESH_MS);
    return () => clearInterval(dashboardTimer);
  }, [refreshZones, refreshIncidents, refreshSlow]);

  // Refetch history immediately when the operator changes the time range.
  useEffect(() => {
    if (!getToken()) return;
    refreshZones();
  }, [minutes, refreshZones]);

  const connected = useLiveFeed(
    useCallback(
      (message) => {
        switch (message.topic) {
          case "incident.opened":
          case "incident.updated":
          case "incident.escalated":
            refreshIncidents();
            break;
          case "lms.fixture":
          case "gate.command":
          case "gate.granted":
          case "device.state":
            refreshSlow();
            break;
          case "zone.thresholds":
            // Another console retuned a zone; adopt the new bands.
            refreshZones();
            break;
          case "desync":
            // We fell behind the stream Ã¢â‚¬â€ reconcile from REST rather than
            // trusting locally patched state.
            refreshIncidents();
            refreshSlow();
            refreshZones();
            break;
        }
      },
      [refreshIncidents, refreshSlow, refreshZones],
    ),
  );

  const worstZone = zones.reduce<ZoneLive | null>(
    (worst, z) => (!worst || z.density > worst.density ? z : worst),
    null,
  );
  const totalHeads = zones.reduce((sum, z) => sum + z.head_count, 0);
  const criticalCount = incidents.filter(
    (i) => i.severity === "critical" || i.severity === "high",
  ).length;

  // Site-wide occupancy over time: sum the per-zone head counts index-wise.
  // Trimming to the shortest series keeps the sum from stepping down whenever
  // one zone has fewer samples than the others.
  const headsTrend = useMemo(() => {
    const series = Object.values(history).filter((s) => s.length > 1);
    if (series.length === 0) return [];
    const length = Math.min(...series.map((s) => s.length));
    return sample(
      Array.from({ length }, (_, i) =>
        series.reduce((sum, s) => sum + s[s.length - length + i].head_count, 0),
      ),
    );
  }, [history]);

  const peakTrend = useMemo(() => {
    if (!worstZone) return [];
    return sample((history[worstZone.zone_id] ?? []).map((m) => m.density));
  }, [history, worstZone]);

  const cameras = devices.filter((d) => d.kind === "camera");
  const rangeLabel = `${minutes} min`;
  const viewTitle = NAV.find((item) => item.id === section)?.label ?? "Command overview";

  const signOut = () => {
    clearTokens();
    router.replace("/login");
  };

  const goto = (id: string) => {
    setSection(id);
  };

  if (loading) {
    return <main className="grid min-h-screen place-items-center p-6"><div className="card w-full max-w-md p-6"><div className="spin h-5 w-5 rounded-full border-2 border-current border-r-transparent" style={{ color: "var(--accent-ink)" }} /><h1 className="mt-4 text-lg font-semibold">Loading command console</h1><p className="mt-1 text-sm" style={{ color: "var(--text-muted)" }}>Connecting to live cameras, zones, and alarms.</p></div></main>;
  }

  return (
    <div className="flex min-h-screen">
      {/* Ã¢â€â‚¬Ã¢â€â‚¬ Sidebar Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬ */}
      <aside
        className="sticky top-0 hidden h-screen w-[232px] shrink-0 flex-col justify-between border-r p-4 lg:flex"
        style={{ borderColor: "var(--border-hairline)", background: "var(--surface-1)" }}
      >
        <div>
          <div className="flex items-center gap-2.5 px-1">
            <span
              className="grid h-9 w-9 place-items-center rounded-xl text-sm font-bold"
              style={{ background: "var(--accent)", color: "#fff" }}
              aria-hidden
            >
              N
            </span>
            <div>
              <div className="text-sm font-semibold leading-tight">NETRA</div>
              <div className="text-[11px]" style={{ color: "var(--text-muted)" }}>
                ICCC
              </div>
            </div>
          </div>

          <nav className="mt-6 flex flex-col gap-0.5" aria-label="Sections">
            {NAV.map((item) => {
              const active = section === item.id;
              return (
                <button
                  key={item.id}
                  onClick={() => goto(item.id)}
                  aria-current={active ? "true" : undefined}
                  className="flex items-center gap-2.5 rounded-xl px-3 py-2 text-left text-sm transition-colors"
                  style={{
                    background: active ? "var(--accent-soft)" : "transparent",
                    color: active ? "var(--accent-ink)" : "var(--text-secondary)",
                  }}
                >
                  <span aria-hidden style={{ width: 14 }}>
                    {item.icon}
                  </span>
                  {item.label}
                  {item.id === "alarms" && incidents.length > 0 && (
                    <span
                      className="ml-auto rounded-full px-1.5 text-[10px] font-medium"
                      style={{
                        background:
                          criticalCount > 0
                            ? "var(--status-critical)"
                            : "var(--surface-3)",
                        color: criticalCount > 0 ? "#fff" : "var(--text-secondary)",
                      }}
                    >
                      {incidents.length}
                    </span>
                  )}
                </button>
              );
            })}
          </nav>

          {cameras.length > 0 && (
            <div className="mt-6">
              <div
                className="px-3 text-[11px] uppercase tracking-wide"
                style={{ color: "var(--text-faint)" }}
              >
                Cameras
              </div>
              <div className="mt-1.5 flex flex-col gap-0.5">
                {cameras.map((camera) => (
                  <button
                    key={camera.id}
                    onClick={() => setOpenCamera(camera)}
                    className="flex items-center gap-2 rounded-lg px-3 py-1.5 text-left text-xs"
                    style={{ color: "var(--text-secondary)" }}
                    aria-label={`Open live feed for ${camera.id}`}
                  >
                    <span
                      aria-hidden
                      className="h-1.5 w-1.5 rounded-full"
                      style={{
                        background:
                          camera.state === "online"
                            ? "var(--status-good)"
                            : "var(--status-critical)",
                      }}
                    />
                    <span className="truncate">{camera.id}</span>
                    <span
                      className="ml-auto"
                      aria-hidden
                      style={{ color: "var(--accent-ink)" }}
                    >
                      Ã¢â€“Â¶
                    </span>
                  </button>
                ))}
              </div>
            </div>
          )}
        </div>

        <div className="flex flex-col gap-2">
          <div
            className="rounded-xl p-3 text-xs"
            style={{ background: "var(--surface-2)", color: "var(--text-muted)" }}
          >
            <div className="flex items-center gap-1.5">
              <span
                aria-hidden
                className={connected ? undefined : "pulse-critical"}
                style={{
                  color: connected ? "var(--status-good)" : "var(--status-critical)",
                }}
              >
                {connected ? "Ã¢â€”Â" : "Ã¢Â¬Â¤"}
              </span>
              <span style={{ color: "var(--text-secondary)" }}>
                {connected ? "Live feed connected" : "Live feed down"}
              </span>
            </div>
            <div className="mt-1.5">
              {health?.site_id ?? "Ã¢â‚¬â€"} Ã‚Â· v{health?.version ?? "Ã¢â‚¬â€"}
            </div>
          </div>
          <button
            onClick={signOut}
            className="rounded-xl px-3 py-2 text-xs"
            style={{ background: "var(--surface-2)", color: "var(--text-secondary)" }}
          >
            Sign out
          </button>
        </div>
      </aside>

      {/* Ã¢â€â‚¬Ã¢â€â‚¬ Main Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬ */}
      <main className="min-w-0 flex-1 p-4 lg:p-6">
        <header className="mb-5 flex flex-wrap items-end justify-between gap-3">
          <div>
            <h1 className="text-xl font-semibold">{viewTitle}</h1>
            <p className="mt-0.5 text-xs" style={{ color: "var(--text-muted)" }}>
              {zones.length} zones Ã‚Â· {devices.length} devices Ã‚Â· last {rangeLabel}
            </p>
          </div>
          <div className="flex items-center gap-2 lg:hidden">
            <span className="chip">
              <span
                aria-hidden
                style={{
                  color: connected ? "var(--status-good)" : "var(--status-critical)",
                }}
              >
                {connected ? "Ã¢â€”Â" : "Ã¢Â¬Â¤"}
              </span>
              {connected ? "Live" : "Down"}
            </span>
            <button
              onClick={signOut}
              className="rounded-lg px-2.5 py-1 text-xs"
              style={{ background: "var(--surface-2)", color: "var(--text-secondary)" }}
            >
              Sign out
            </button>
          </div>
        </header>

        {section === "overview" && <>
          <LiveCameraGrid cameras={cameras} onOpen={setOpenCamera} />
          <section className="mt-5 grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-4">
            <StatTile hero icon="Ã¢â€”Â" label="People on site" value={totalHeads} trend={headsTrend} detail={`across ${zones.length} zones`} />
            <StatTile icon="Ã¢â€”Â " label="Peak density" value={worstZone ? worstZone.density.toFixed(2) : "-"} unit="p/m2" trend={peakTrend} trendColor={worstZone ? (ZONE_SERIES[worstZone.zone_id] ?? "var(--text-muted)") : undefined} status={worstZone?.status === "critical" ? "critical" : worstZone?.status === "warning" ? "warning" : "good"} statusLabel={worstZone?.name} />
            <StatTile icon="Ã¢â€”Ë†" label="Open alarms" value={incidents.length} status={criticalCount > 0 ? "critical" : "good"} statusLabel={criticalCount > 0 ? `${criticalCount} high priority` : "Nominal"} />
            <StatTile icon="Ã¢â€“Â£" label="Devices online" value={health ? `${health.devices_online}/${health.devices_total}` : "-"} status={health && health.devices_online < health.devices_total ? "warning" : "good"} statusLabel={health && health.devices_online < health.devices_total ? "Some offline" : "All reporting"} />
          </section>
        </>}
        {section === "clients" && <ClientPortal clients={clients} onRegistered={refreshSlow} />}
        {section === "cameras" && <section className="space-y-5"><LiveCameraGrid cameras={cameras} onOpen={setOpenCamera} /><div className="card p-4 text-xs" style={{ color: "var(--text-muted)" }}>Each tile is a camera. Select one to open its full live feed with the current people-detection overlay.</div></section>}
        {section === "playback" && <Playback />}
        {section === "density" && <section className="grid gap-5 2xl:grid-cols-2"><DensityChart zones={zones} history={history} minutes={minutes} onMinutesChange={setMinutes} /><StampedePrediction zones={zones} history={history} /></section>}
        {section === "zones" && <section className="space-y-5"><RiskPanel zones={zones} incidents={incidents} cameras={cameras} history={history} /><div className="grid gap-3 md:grid-cols-3">{zones.map((zone) => <DensityControl key={zone.zone_id} zone={zone} onSaved={refreshZones} />)}</div></section>}
        {section === "devices" && <section className="space-y-5"><CameraManager zones={zones} onAdded={refreshSlow} /><DeviceStrip devices={devices} gates={gates} onChanged={refreshSlow} onOpenCamera={setOpenCamera} /></section>}
        {section === "alarms" && <section className="mx-auto max-w-4xl"><IncidentQueue incidents={incidents} cameras={cameras} onChanged={refreshIncidents} /></section>}      </main>

      <CameraModal camera={openCamera} onClose={() => setOpenCamera(null)} />
    </div>
  );
}
