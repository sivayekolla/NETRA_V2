"use client";

import { useCallback, useEffect, useMemo, useState } from "react";

import { ApiError, api, getToken } from "@/lib/api";
import {
  CROWD_STATUS_STYLE,
  RELEASE_VERDICT_STYLE,
} from "@/lib/types";
import type {
  CrowdForecast,
  CrowdGraph,
  CrowdOutlook,
  CrowdZoneOutlook,
} from "@/lib/types";

/**
 * The outlook is the continuous monitor, so it polls. Slower than the 2 s zone
 * poll: it simulates 300 s of pedestrian dynamics for every zone on every call,
 * and a five-second-stale projection of the next five minutes is still a
 * projection of the next five minutes.
 */
const OUTLOOK_POLL_MS = 5000;

const RELEASE_WINDOWS = [30, 60, 120, 240];
const HORIZONS = [180, 300, 600];

function seconds(value: number): string {
  return value >= 60 ? `${Math.round(value / 60)} min` : `${value}s`;
}

/** Level of service is a letter, but F is not "slightly worse than E". */
function losColor(letter: string): string {
  if (letter === "F") return "var(--status-critical)";
  if (letter === "E") return "var(--status-serious)";
  if (letter === "D") return "var(--status-warning)";
  return "var(--status-good)";
}

/**
 * `staleZones` are rendered as "no data" rather than as their numbers.
 *
 * The API projects a zone with no recent metric as EMPTY, so its row would
 * otherwise read 0.00 p/m², level of service A, "holds" — in green. That is a
 * reassuring row assembled from nothing, which is D-27 again one level down:
 * the status chip says Unknown while the table underneath it says fine. A
 * silent camera has no density, so the row shows none.
 */
function ZoneRows({
  zones,
  horizonS,
  staleZones = [],
}: {
  zones: CrowdZoneOutlook[];
  horizonS: number;
  staleZones?: number[];
}) {
  const stale = new Set(staleZones);
  return (
    <table className="w-full text-xs tabular">
      <thead>
        <tr style={{ color: "var(--text-faint)" }}>
          <th className="py-1.5 pr-2 text-left font-normal">Zone</th>
          <th className="py-1.5 pr-2 text-right font-normal">Peak</th>
          <th className="py-1.5 pr-2 text-center font-normal">LoS</th>
          {/* Headroom is measured at the END of the horizon, by which time a
              zone that breached on the way may have drained again. Unlabelled,
              it reads as current headroom and contradicts the breach beside
              it. */}
          <th
            className="py-1.5 pr-2 text-right font-normal"
            title="Spare capacity at the end of the horizon, not now"
          >
            Headroom at +{seconds(horizonS)}
          </th>
          <th className="py-1.5 text-left font-normal">Outcome</th>
        </tr>
      </thead>
      <tbody>
        {zones.map((zone) => {
          const noData = stale.has(zone.zone_id);
          const dash = <span style={{ color: "var(--text-faint)" }}>—</span>;
          return (
          <tr
            key={zone.zone_id}
            className="border-t"
            style={{ borderColor: "var(--border-hairline)" }}
          >
            <td className="py-2 pr-2" style={{ color: "var(--text-secondary)" }}>
              {zone.name}
              {zone.sink && (
                <span
                  className="ml-1.5 rounded px-1 text-[10px] uppercase"
                  style={{
                    background: "var(--surface-3)",
                    color: "var(--text-muted)",
                  }}
                >
                  exit
                </span>
              )}
            </td>

            {/* An exit has no density by definition — a number here would be a
                lie about a place people are leaving through. */}
            <td className="py-2 pr-2 text-right">
              {zone.sink || noData ? (
                dash
              ) : (
                <>
                  {zone.peak_density.toFixed(2)}
                  <span className="ml-0.5" style={{ color: "var(--text-faint)" }}>
                    p/m²
                  </span>
                </>
              )}
            </td>

            <td className="py-2 pr-2 text-center">
              {zone.sink || noData ? (
                dash
              ) : (
                <span
                  className="rounded px-1.5 py-0.5 font-semibold"
                  style={{
                    background: "var(--surface-2)",
                    color: losColor(zone.level_of_service),
                  }}
                >
                  {zone.level_of_service}
                </span>
              )}
            </td>

            <td className="py-2 pr-2 text-right" style={{ color: "var(--text-muted)" }}>
              {zone.headroom_persons === null || noData
                ? "—"
                : `${Math.round(zone.headroom_persons)}`}
            </td>

            <td className="py-2">
              {noData ? (
                <span style={{ color: "var(--status-serious)" }}>
                  <span aria-hidden>◆</span> no recent metric
                </span>
              ) : zone.sink ? (
                <span style={{ color: "var(--text-secondary)" }}>
                  {Math.round(zone.egress_persons)} left the site
                </span>
              ) : zone.breaches ? (
                <span style={{ color: "var(--status-critical)" }}>
                  <span aria-hidden>⬤</span> breaches
                  {zone.breach_at_s !== null && ` at +${Math.round(zone.breach_at_s)}s`}
                </span>
              ) : (
                <span style={{ color: "var(--text-muted)" }}>
                  <span aria-hidden>●</span> holds
                </span>
              )}
            </td>
          </tr>
          );
        })}
      </tbody>
    </table>
  );
}

/**
 * Site capacity: the continuous outlook, and the question a gate operator asks
 * before opening.
 *
 * The panel leads with `safe_cohort` because that is the answer to the question
 * actually being asked. "Will 500 breach?" is a yes/no an operator can argue
 * with; "release at most 256, or hold the rate below 4.27 per second" is
 * something they can act on. The reasons the API returns are rendered in full
 * and never truncated — an operator told only "no" overrides it, and every
 * refusal here is a refusal to move people who are already waiting.
 */
export function CapacityForecast() {
  const [graph, setGraph] = useState<CrowdGraph | null>(null);
  const [outlook, setOutlook] = useState<CrowdOutlook | null>(null);
  const [forecast, setForecast] = useState<CrowdForecast | null>(null);

  const [gateZone, setGateZone] = useState<number | null>(null);
  const [cohort, setCohort] = useState("500");
  const [releaseSeconds, setReleaseSeconds] = useState(60);
  const [horizonS, setHorizonS] = useState(300);

  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [unavailable, setUnavailable] = useState<string | null>(null);

  // Only real floor can be released into. Offering an exit in this list would
  // be offering an action the API rejects with a 422.
  const gateOptions = useMemo(
    () => (graph?.zones ?? []).filter((z) => !z.sink),
    [graph],
  );

  // Never fetch without a token. The shell's redirect to /login is queued, not
  // immediate, so on a cold visit this panel would otherwise fire two
  // unauthenticated requests — and the 401 path clears the tokens on its way
  // out, which is D-24 all over again.
  useEffect(() => {
    if (!getToken()) return;
    let alive = true;
    api
      .crowdGraph()
      .then((g) => {
        if (!alive) return;
        setGraph(g);
        setGateZone((current) => current ?? g.zones.find((z) => !z.sink)?.zone_id ?? null);
      })
      .catch((e) => {
        if (!alive) return;
        // 409 is "no zones are configured" — a setup state worth explaining
        // rather than an empty panel. A 401 is not ours to report: the shell is
        // already bouncing to login.
        if (e instanceof ApiError && e.status === 409) setUnavailable(e.message);
        else console.error(e);
      });
    return () => {
      alive = false;
    };
  }, []);

  const refreshOutlook = useCallback(async () => {
    if (!getToken()) return;
    try {
      setOutlook(await api.crowdOutlook(horizonS));
    } catch (e) {
      console.error(e);
    }
  }, [horizonS]);

  useEffect(() => {
    if (unavailable || !getToken()) return;
    refreshOutlook();
    const timer = setInterval(refreshOutlook, OUTLOOK_POLL_MS);
    return () => clearInterval(timer);
  }, [refreshOutlook, unavailable]);

  const run = async () => {
    if (gateZone === null) return;
    const parsed = Number(cohort);
    if (!Number.isFinite(parsed) || parsed <= 0) {
      setError("Cohort must be a positive number of people.");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      setForecast(
        await api.crowdForecast({
          gate_zone: gateZone,
          cohort: parsed,
          release_seconds: releaseSeconds,
          horizon_s: horizonS,
        }),
      );
    } catch (e) {
      // A 409 here is the API refusing to forecast into a zone whose occupancy
      // is unknown. That is a real answer and the operator needs the wording.
      setForecast(null);
      setError(e instanceof Error ? e.message : "Forecast failed.");
    } finally {
      setBusy(false);
    }
  };

  if (unavailable) {
    return (
      <div className="card p-4">
        <h2 className="text-sm font-semibold">Gate release forecast</h2>
        <p className="mt-1 text-xs" style={{ color: "var(--text-muted)" }}>
          {unavailable}. Configure the capacity topology — zones with a usable
          area, and a <code>zone_links</code> row per route — to enable this.
        </p>
      </div>
    );
  }

  const status = outlook ? CROWD_STATUS_STYLE[outlook.status] : null;
  const verdict = forecast ? RELEASE_VERDICT_STYLE[forecast.verdict] : null;
  const gateName =
    gateOptions.find((z) => z.zone_id === gateZone)?.name ?? "the gate";

  return (
    <div className="card">
      <div
        className="flex flex-wrap items-center justify-between gap-2 border-b px-4 py-3"
        style={{ borderColor: "var(--border-hairline)" }}
      >
        <div>
          <h2 className="text-sm font-semibold">Site capacity &amp; gate release</h2>
          <p className="mt-0.5 text-xs" style={{ color: "var(--text-muted)" }}>
            Can the receiving zones absorb a release?
          </p>
        </div>

        {status && (
          <span
            className="chip"
            style={{ fontSize: 11, borderColor: status.color }}
            title={status.blurb}
          >
            <span aria-hidden style={{ color: status.color }}>
              {status.glyph}
            </span>
            <span style={{ color: "var(--text-primary)" }}>{status.label}</span>
          </span>
        )}
      </div>

      {/* An unsurveyed topology produces numbers as confident-looking as a
          surveyed one. Say so once, at the top, before any figure is read. */}
      {graph && !graph.provenance.surveyed && (
        <div
          className="flex flex-wrap items-baseline gap-x-2 gap-y-1 border-b px-4 py-2 text-xs"
          style={{
            borderColor: "var(--border-hairline)",
            background: "var(--surface-2)",
            color: "var(--text-secondary)",
          }}
        >
          <span aria-hidden style={{ color: "var(--status-warning)" }}>
            ▲
          </span>
          <strong>Topology not surveyed.</strong>
          <span>
            {graph.provenance.warning ??
              "Dimensions are illustrative until measured on site."}
          </span>
          {graph.provenance.unsurveyed_links.length > 0 && (
            <span style={{ color: "var(--text-muted)" }}>
              Unmeasured routes: {graph.provenance.unsurveyed_links.join(", ")}.
            </span>
          )}
          {graph.provenance.gross_area_fallback.length > 0 && (
            <span style={{ color: "var(--text-muted)" }}>
              Using gross area for {graph.provenance.gross_area_fallback.join(", ")},
              which over-states usable floor.
            </span>
          )}
        </div>
      )}

      {/* ── Continuous outlook ─────────────────────────────────── */}
      <div className="p-4">
        <div className="flex flex-wrap items-baseline justify-between gap-2">
          <div className="text-xs uppercase tracking-wide" style={{ color: "var(--text-faint)" }}>
            Outlook · next {seconds(horizonS)}, releasing nothing
          </div>
          {graph && (
            <div className="text-[11px] tabular" style={{ color: "var(--text-faint)" }}>
              throughput peaks at {graph.model.critical_density.toFixed(2)} p/m² ·{" "}
              {graph.model.max_specific_flow_pps_per_m.toFixed(2)} p/m/s
            </div>
          )}
        </div>

        {status && (
          <p className="mt-1.5 text-xs" style={{ color: "var(--text-secondary)" }}>
            {status.blurb}
          </p>
        )}

        {/* Stale zones are projected as EMPTY, so this caveat is load-bearing:
            without it the table below reads as measurement. */}
        {outlook && outlook.stale_zones.length > 0 && (
          <div
            className="mt-2 rounded-xl px-3 py-2 text-xs"
            style={{
              background: "var(--surface-2)",
              color: "var(--text-secondary)",
              borderLeft: "3px solid var(--status-serious)",
            }}
          >
            {outlook.stale_zones.length} zone
            {outlook.stale_zones.length === 1 ? "" : "s"} reported no metric and
            {" "}
            <strong>were projected as empty</strong>. Treat this outlook as
            incomplete, not as an all-clear.
          </div>
        )}

        {outlook && outlook.zones.length > 0 && (
          <div className="mt-2">
            <ZoneRows
              zones={outlook.zones}
              horizonS={outlook.horizon_s}
              staleZones={outlook.stale_zones}
            />
          </div>
        )}
      </div>

      {/* ── Release form ───────────────────────────────────────── */}
      <div
        className="border-t px-4 py-4"
        style={{ borderColor: "var(--border-hairline)", background: "var(--surface-2)" }}
      >
        <div className="text-xs uppercase tracking-wide" style={{ color: "var(--text-faint)" }}>
          Plan a release
        </div>

        <div className="mt-3 grid gap-3 sm:grid-cols-2">
          <label className="block">
            <span className="text-xs" style={{ color: "var(--text-muted)" }}>
              Release into
            </span>
            <select
              value={gateZone ?? ""}
              onChange={(e) => setGateZone(Number(e.target.value))}
              className="mt-1 w-full rounded-lg px-2.5 py-1.5 text-sm"
              style={{
                background: "var(--surface-3)",
                color: "var(--text-primary)",
                border: "1px solid var(--border-hairline)",
              }}
            >
              {gateOptions.map((zone) => (
                <option key={zone.zone_id} value={zone.zone_id}>
                  {zone.name} · ceiling {zone.max_density.toFixed(1)} p/m²
                </option>
              ))}
            </select>
          </label>

          <label className="block">
            <span className="text-xs" style={{ color: "var(--text-muted)" }}>
              People
            </span>
            <input
              type="number"
              min={1}
              max={100000}
              value={cohort}
              onChange={(e) => setCohort(e.target.value)}
              className="mt-1 w-full rounded-lg px-2.5 py-1.5 text-sm tabular"
              style={{
                background: "var(--surface-3)",
                color: "var(--text-primary)",
                border: "1px solid var(--border-hairline)",
              }}
            />
          </label>
        </div>

        <div className="mt-3 grid gap-3 sm:grid-cols-2">
          <div>
            <span className="text-xs" style={{ color: "var(--text-muted)" }}>
              Over
            </span>
            <div className="mt-1 flex gap-1">
              {RELEASE_WINDOWS.map((value) => (
                <button
                  key={value}
                  onClick={() => setReleaseSeconds(value)}
                  aria-pressed={releaseSeconds === value}
                  className="flex-1 rounded-lg px-2 py-1.5 text-xs"
                  style={{
                    background:
                      releaseSeconds === value ? "var(--accent-soft)" : "var(--surface-3)",
                    color:
                      releaseSeconds === value
                        ? "var(--accent-ink)"
                        : "var(--text-secondary)",
                  }}
                >
                  {seconds(value)}
                </button>
              ))}
            </div>
          </div>

          <div>
            <span className="text-xs" style={{ color: "var(--text-muted)" }}>
              Look ahead
            </span>
            <div className="mt-1 flex gap-1">
              {HORIZONS.map((value) => (
                <button
                  key={value}
                  onClick={() => setHorizonS(value)}
                  aria-pressed={horizonS === value}
                  className="flex-1 rounded-lg px-2 py-1.5 text-xs"
                  style={{
                    background:
                      horizonS === value ? "var(--accent-soft)" : "var(--surface-3)",
                    color:
                      horizonS === value ? "var(--accent-ink)" : "var(--text-secondary)",
                  }}
                >
                  {seconds(value)}
                </button>
              ))}
            </div>
          </div>
        </div>

        <p className="mt-2.5 text-[11px]" style={{ color: "var(--text-faint)" }}>
          Metering is the lever: the same cohort is often safe if it arrives
          slowly enough for the receiving zone to drain.
        </p>

        <button
          onClick={run}
          disabled={busy || gateZone === null}
          className="mt-3 w-full rounded-xl px-3 py-2 text-sm font-medium"
          style={{
            background: busy ? "var(--surface-3)" : "var(--accent)",
            color: busy ? "var(--text-muted)" : "#fff",
            cursor: busy ? "wait" : "pointer",
          }}
        >
          {busy ? "Forecasting…" : `Forecast release into ${gateName}`}
        </button>

        {error && (
          <div
            className="mt-3 rounded-xl px-3 py-2 text-xs"
            style={{
              background: "var(--surface-3)",
              color: "var(--text-secondary)",
              borderLeft: "3px solid var(--status-serious)",
            }}
          >
            {error}
          </div>
        )}
      </div>

      {/* ── Result ─────────────────────────────────────────────── */}
      {forecast && verdict && (
        <div className="border-t p-4" style={{ borderColor: "var(--border-hairline)" }}>
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div>
              <div className="flex items-center gap-2">
                <span aria-hidden style={{ color: verdict.color, fontSize: 15 }}>
                  {verdict.glyph}
                </span>
                <span className="text-sm font-semibold">{verdict.label}</span>
              </div>
              <p className="mt-0.5 text-xs" style={{ color: "var(--text-muted)" }}>
                {verdict.blurb}
              </p>
            </div>

            {/* The hero figure is the number an operator acts on, not the
                number they asked about. */}
            {forecast.safe_cohort !== null && (
              <div className="text-right">
                <div className="text-[11px] uppercase tracking-wide" style={{ color: "var(--text-faint)" }}>
                  Release at most
                </div>
                <div className="text-3xl font-semibold leading-tight" style={{ color: verdict.color }}>
                  {Math.round(forecast.safe_cohort)}
                </div>
                {releaseSeconds > 0 && forecast.safe_cohort > 0 && (
                  <div className="text-[11px] tabular" style={{ color: "var(--text-muted)" }}>
                    ≤ {(forecast.safe_cohort / releaseSeconds).toFixed(2)} people/second
                  </div>
                )}
                {/* This figure is the thing that gets screenshotted and
                    forwarded, so the caveat travels with it rather than sitting
                    only in a banner further up. */}
                {!forecast.provenance.surveyed && (
                  <div className="text-[11px]" style={{ color: "var(--status-warning)" }}>
                    from unsurveyed dimensions
                  </div>
                )}
              </div>
            )}
          </div>

          {/* People who never got through the gate are still outside it, which
              is its own hazard and one the graph cannot see. */}
          {forecast.not_admitted > 1 && (
            <div
              className="mt-3 rounded-xl px-3 py-2 text-xs"
              style={{
                background: "var(--surface-2)",
                color: "var(--text-secondary)",
                borderLeft: "3px solid var(--status-warning)",
              }}
            >
              <strong className="tabular">{Math.round(forecast.not_admitted)}</strong> of{" "}
              <span className="tabular">{Math.round(forecast.released)}</span> would still
              be outside the gate at +{seconds(forecast.horizon_s)}. That queue is a
              hazard this model does not see.
            </div>
          )}

          {forecast.reasons.length > 0 && (
            <ul className="mt-3 space-y-1.5">
              {forecast.reasons.map((reason, i) => (
                <li
                  key={i}
                  className="flex gap-2 text-xs"
                  style={{ color: "var(--text-secondary)" }}
                >
                  <span aria-hidden style={{ color: "var(--text-faint)" }}>
                    ·
                  </span>
                  {reason}
                </li>
              ))}
            </ul>
          )}

          <div className="mt-3">
            <ZoneRows
              zones={forecast.zones}
              horizonS={forecast.horizon_s}
              staleZones={forecast.stale_zones}
            />
          </div>
        </div>
      )}
    </div>
  );
}
