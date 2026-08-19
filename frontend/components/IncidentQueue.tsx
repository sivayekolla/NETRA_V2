"use client";

import { useState } from "react";
import { api } from "@/lib/api";
import type { Device, Incident } from "@/lib/types";
import { SEVERITY_COLOR, SEVERITY_GLYPH } from "@/lib/types";

interface Props {
  incidents: Incident[];
  cameras: Device[];
  onChanged: () => void;
}

const SEVERITY_ORDER = ["critical", "high", "medium", "low", "info"] as const;

/** SOP prompts shown alongside the alarm, so the operator isn't guessing. */
const SOP_TEXT: Record<string, string> = {
  "SOP-CROWD-01":
    "Halt inbound flow at the entry. Open all egress routes. Announce hold. Dispatch marshals to the dense zone.",
  "SOP-CROWD-02": "Monitor. Position a marshal. Prepare to meter entry if density keeps rising.",
  "SOP-MED-01": "Dispatch first aid. Slew PTZ to the location. Clear a path for the medical team.",
  "SOP-SEC-01": "Do not approach. Track on camera. Notify the security supervisor and log the sighting.",
  "SOP-SEC-02": "Slew PTZ to bearing. Dispatch the nearest guard. Review the 30 s pre-roll clip.",
  "SOP-SEC-03": "Cordon a 10 m radius. Do not touch. Escalate to the bomb disposal protocol if unclaimed.",
  "SOP-SEC-04": "Lock the gate. Dispatch a guard. Pull the gate event log for the last 5 minutes.",
  "SOP-SEC-05": "Verify on camera before dispatch — check for authorised maintenance first.",
  "SOP-MNT-01": "Check the PoE switch port and the UPS. Escalate to the network team after 10 minutes.",
  "SOP-MNT-02": "Physically inspect the enclosure. Preserve the tamper timestamp for the incident record.",
};

export function IncidentQueue({ incidents, cameras, onChanged }: Props) {
  const [busy, setBusy] = useState<string | null>(null);
  const [expanded, setExpanded] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [severity, setSeverity] = useState("all");

  const sorted = [...incidents].sort((a, b) => {
    const bySeverity =
      SEVERITY_ORDER.indexOf(a.severity) - SEVERITY_ORDER.indexOf(b.severity);
    if (bySeverity !== 0) return bySeverity;
    return new Date(b.opened_at).getTime() - new Date(a.opened_at).getTime();
  });

  const filtered = sorted.filter((incident) => {
    const haystack = `${incident.title} ${incident.summary ?? ""} ${incident.sop_key ?? ""}`.toLowerCase();
    return (severity === "all" || incident.severity === severity) && haystack.includes(query.trim().toLowerCase());
  });
  const act = async (id: string, fn: () => Promise<unknown>) => {
    setBusy(id);
    try {
      await fn();
      onChanged();
    } catch (error) {
      console.error(error);
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="card flex h-full flex-col">
      <div
        className="flex items-center justify-between border-b px-4 py-3"
        style={{ borderColor: "var(--border-hairline)" }}
      >
        <h2 className="text-sm font-semibold">Alarm queue</h2>
        <span className="text-xs tabular" style={{ color: "var(--text-muted)" }}>
          {incidents.length} open
        </span>
      </div>

      <div className="border-b p-3" style={{ borderColor: "var(--border-hairline)" }}>
        <div className="flex gap-2">
          <input value={query} onChange={(event) => setQuery(event.target.value)} placeholder="Search alerts" className="min-w-0 flex-1 rounded px-2 py-1.5 text-xs" style={{ background: "var(--surface-2)", color: "var(--text-primary)" }} />
          <select value={severity} onChange={(event) => setSeverity(event.target.value)} className="rounded px-2 py-1.5 text-xs" style={{ background: "var(--surface-2)", color: "var(--text-secondary)" }}>
            <option value="all">All</option><option value="critical">Critical</option><option value="high">High</option><option value="medium">Medium</option><option value="low">Low</option>
          </select>
        </div>
      </div>

      <div className="thin-scroll flex-1 overflow-auto">
        {filtered.length === 0 && (
          <div
            className="p-6 text-center text-sm"
            style={{ color: "var(--text-muted)" }}
          >
            {incidents.length === 0 ? "No open incidents." : "No incidents match this filter."}
          </div>
        )}

        {filtered.map((incident) => {
          const color = SEVERITY_COLOR[incident.severity];
          const isOpen = expanded === incident.id;
          const cameraNames = cameras.filter((camera) => camera.zone_id === incident.zone_id).map((camera) => camera.name);

          return (
            <div
              key={incident.id}
              className="border-b px-4 py-3"
              style={{ borderColor: "var(--border-hairline)" }}
            >
              <button
                className="flex w-full items-start gap-2 text-left"
                onClick={() => setExpanded(isOpen ? null : incident.id)}
              >
                <span
                  aria-hidden
                  className={
                    incident.severity === "critical" ? "pulse-critical" : undefined
                  }
                  style={{ color, lineHeight: "1.2rem" }}
                >
                  {SEVERITY_GLYPH[incident.severity]}
                </span>

                <span className="flex-1">
                  <span
                    className="block text-sm"
                    style={{ color: "var(--text-primary)" }}
                  >
                    {incident.title}
                  </span>
                  <span
                    className="mt-0.5 block text-xs"
                    style={{ color: "var(--text-muted)" }}
                  >
                    {incident.severity.toUpperCase()} ·{" "}
                    {new Date(incident.opened_at).toLocaleTimeString()} ·{" "}
                    {incident.event_count} event
                    {incident.event_count === 1 ? "" : "s"} · {incident.state}
                  </span>
                  {cameraNames.length > 0 && <span className="mt-0.5 block text-xs" style={{ color: "var(--text-secondary)" }}>Camera: {cameraNames.join(", ")}</span>}
                </span>
              </button>

              {isOpen && (
                <div className="mt-3 space-y-3 pl-6">
                  {incident.summary && (
                    <p
                      className="whitespace-pre-line text-xs"
                      style={{ color: "var(--text-secondary)" }}
                    >
                      {incident.summary}
                    </p>
                  )}

                  {incident.sop_key && SOP_TEXT[incident.sop_key] && (
                    <div
                      className="rounded border p-2 text-xs"
                      style={{
                        background: "var(--page-plane)",
                        borderColor: "var(--border-hairline)",
                        color: "var(--text-secondary)",
                      }}
                    >
                      <span
                        className="font-semibold"
                        style={{ color: "var(--text-primary)" }}
                      >
                        {incident.sop_key}
                      </span>
                      <p className="mt-1">{SOP_TEXT[incident.sop_key]}</p>
                    </div>
                  )}

                  <div className="flex flex-wrap gap-2">
                    {incident.state === "new" && (
                      <ActionButton
                        disabled={busy === incident.id}
                        onClick={() =>
                          act(incident.id, () => api.ackIncident(incident.id))
                        }
                      >
                        Acknowledge
                      </ActionButton>
                    )}
                    {incident.state !== "dispatched" && (
                      <ActionButton
                        disabled={busy === incident.id}
                        onClick={() =>
                          act(incident.id, () =>
                            api.dispatchIncident(incident.id),
                          )
                        }
                      >
                        Dispatch
                      </ActionButton>
                    )}
                    <ActionButton
                      disabled={busy === incident.id}
                      onClick={() =>
                        act(incident.id, () =>
                          api.resolveIncident(
                            incident.id,
                            "Resolved from console",
                          ),
                        )
                      }
                    >
                      Resolve
                    </ActionButton>
                    <ActionButton
                      disabled={busy === incident.id}
                      onClick={() =>
                        act(incident.id, () =>
                          api.resolveIncident(
                            incident.id,
                            "Marked false positive",
                            true,
                          ),
                        )
                      }
                    >
                      False positive
                    </ActionButton>
                  </div>
                </div>
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
}

function ActionButton({
  children,
  onClick,
  disabled,
}: {
  children: React.ReactNode;
  onClick: () => void;
  disabled?: boolean;
}) {
  return (
    <button
      onClick={onClick}
      disabled={disabled}
      className="rounded border px-2.5 py-1 text-xs transition-opacity disabled:opacity-40"
      style={{
        borderColor: "var(--border-hairline)",
        color: "var(--text-secondary)",
      }}
    >
      {children}
    </button>
  );
}
