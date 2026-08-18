"use client";

import { useState } from "react";
import { api } from "@/lib/api";
import type { Device, Gate } from "@/lib/types";

const STATE_STYLE: Record<
  Device["state"],
  { color: string; glyph: string; label: string }
> = {
  online: { color: "var(--status-good)", glyph: "●", label: "Online" },
  degraded: { color: "var(--status-warning)", glyph: "▲", label: "Degraded" },
  offline: { color: "var(--status-critical)", glyph: "⬤", label: "Offline" },
  maintenance: { color: "var(--text-muted)", glyph: "○", label: "Maintenance" },
};

const KIND_ICON: Record<string, string> = {
  camera: "▣",
  edge_node: "◆",
  mcu_node: "▤",
  mic_array: "◉",
};

export function DeviceStrip({
  devices,
  gates,
  onChanged,
  onOpenCamera,
}: {
  devices: Device[];
  gates: Gate[];
  onChanged: () => void;
  /** Cameras are clickable; everything else is a status row. */
  onOpenCamera: (camera: Device) => void;
}) {
  const [busy, setBusy] = useState<string | null>(null);

  const commandGate = async (gate: Gate, action: string) => {
    setBusy(gate.id);
    try {
      await api.commandGate(gate.id, action, "manual override from console");
      onChanged();
    } catch (error) {
      console.error(error);
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="card">
      <div
        className="flex items-center justify-between gap-2 border-b px-4 py-3"
        style={{ borderColor: "var(--border-hairline)" }}
      >
        <h2 className="text-sm font-semibold">Devices &amp; access</h2>
        <span className="text-xs" style={{ color: "var(--text-muted)" }}>
          {devices.filter((d) => d.state === "online").length}/{devices.length} online
        </span>
      </div>

      <div className="grid grid-cols-1 gap-2 p-3 sm:grid-cols-2">
        {devices.map((device) => {
          const style = STATE_STYLE[device.state];
          const isCamera = device.kind === "camera";

          const inner = (
            <>
              <div className="flex items-center gap-2">
                <span aria-hidden style={{ color: "var(--text-faint)" }}>
                  {KIND_ICON[device.kind] ?? "▪"}
                </span>
                <span className="text-sm">{device.id}</span>
                <span
                  aria-hidden
                  className={device.state === "offline" ? "pulse-critical" : undefined}
                  style={{ color: style.color, fontSize: 10 }}
                >
                  {style.glyph}
                </span>
                <span
                  className="ml-auto text-xs"
                  style={{ color: "var(--text-secondary)" }}
                >
                  {style.label}
                </span>
              </div>
              <div
                className="mt-0.5 truncate text-xs"
                style={{ color: "var(--text-muted)" }}
              >
                {device.name}
              </div>
              {isCamera && (
                <div
                  className="mt-1.5 flex items-center gap-1 text-xs"
                  style={{ color: "var(--accent-ink)" }}
                >
                  <span aria-hidden>▶</span> View live feed
                </div>
              )}
            </>
          );

          // A camera is a button because clicking it does something. Everything
          // else is a div — a row you cannot activate should not be focusable.
          return isCamera ? (
            <button
              key={device.id}
              onClick={() => onOpenCamera(device)}
              className="rounded-xl p-3 text-left transition-colors"
              style={{ background: "var(--surface-2)" }}
              onMouseEnter={(e) => {
                e.currentTarget.style.background = "var(--surface-3)";
              }}
              onMouseLeave={(e) => {
                e.currentTarget.style.background = "var(--surface-2)";
              }}
              aria-label={`Open live feed for ${device.id}, ${device.name}`}
            >
              {inner}
            </button>
          ) : (
            <div
              key={device.id}
              className="rounded-xl p-3"
              style={{ background: "var(--surface-2)" }}
            >
              {inner}
            </div>
          );
        })}
      </div>

      {gates.length > 0 && (
        <div
          className="border-t px-4 py-3"
          style={{ borderColor: "var(--border-hairline)" }}
        >
          {gates.map((gate) => (
            <div key={gate.id} className="flex flex-wrap items-center gap-2">
              <span
                aria-hidden
                style={{
                  color: gate.is_locked
                    ? "var(--text-muted)"
                    : "var(--status-warning)",
                }}
              >
                {gate.is_locked ? "🔒" : "🔓"}
              </span>
              <span className="text-sm">{gate.name}</span>
              <span className="text-xs" style={{ color: "var(--text-muted)" }}>
                {gate.is_locked ? "Locked" : "Unlocked"} · {gate.fail_mode}
              </span>

              <div className="ml-auto flex gap-1.5">
                <button
                  disabled={busy === gate.id}
                  onClick={() => commandGate(gate, "unlock")}
                  className="rounded-lg px-2.5 py-1 text-xs disabled:opacity-40"
                  style={{ background: "var(--surface-2)", color: "var(--text-secondary)" }}
                >
                  Unlock
                </button>
                <button
                  disabled={busy === gate.id}
                  onClick={() => commandGate(gate, "lock")}
                  className="rounded-lg px-2.5 py-1 text-xs disabled:opacity-40"
                  style={{ background: "var(--surface-2)", color: "var(--text-secondary)" }}
                >
                  Lock
                </button>
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
