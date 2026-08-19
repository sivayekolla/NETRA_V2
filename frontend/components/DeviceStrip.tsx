"use client";

import { useState } from "react";
import { api } from "@/lib/api";
import type { Device, Gate } from "@/lib/types";

function proxyControl(control: string): string {
  if (typeof window === "undefined") return control;
  const parsed = new URL(control);
  if (parsed.hostname === "localhost" || parsed.hostname === "127.0.0.1") {
    return new URL(`/camera${parsed.pathname}${parsed.search}`, window.location.origin).toString();
  }
  return control;
}

const STATE_STYLE: Record<Device["state"], { color: string; label: string }> = {
  online: { color: "var(--status-good)", label: "Online" },
  degraded: { color: "var(--status-warning)", label: "Degraded" },
  offline: { color: "var(--status-critical)", label: "Offline" },
  maintenance: { color: "var(--text-muted)", label: "Maintenance" },
};

export function DeviceStrip({ devices, gates, onChanged, onOpenCamera }: {
  devices: Device[];
  gates: Gate[];
  onChanged: () => void;
  onOpenCamera: (camera: Device) => void;
}) {
  const [busy, setBusy] = useState<string | null>(null);
  const [cameraEnabled, setCameraEnabled] = useState<Record<string, boolean>>({});
  const [pendingPower, setPendingPower] = useState<{ device: Device; enabled: boolean } | null>(null);
  const [password, setPassword] = useState("");
  const [powerError, setPowerError] = useState<string | null>(null);

  const commandGate = async (gate: Gate, action: string) => {
    setBusy(gate.id);
    try { await api.commandGate(gate.id, action, "manual override from console"); onChanged(); }
    catch (error) { console.error(error); }
    finally { setBusy(null); }
  };

  const setCameraPower = async () => {
    if (!pendingPower) return;
    const { device, enabled } = pendingPower;
    const control = device.config?.control;
    if (!control || typeof control !== "string") return;
    setBusy(device.id);
    setPowerError(null);
    try {
      await api.verifyPassword(password);
      const response = await fetch(proxyControl(control), { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ enabled }) });
      if (!response.ok) throw new Error("camera bridge rejected the command");
      setCameraEnabled((current) => ({ ...current, [device.id]: enabled }));
      setPendingPower(null);
      setPassword("");
    } catch (error) {
      setPowerError(error instanceof Error ? error.message : "Could not change camera power");
    } finally { setBusy(null); }
  };

  return <>
    <div className="card">
    <div className="flex items-center justify-between gap-2 border-b px-4 py-3" style={{ borderColor: "var(--border-hairline)" }}>
      <h2 className="text-sm font-semibold">Devices &amp; access</h2>
      <span className="text-xs" style={{ color: "var(--text-muted)" }}>{devices.filter((d) => d.state === "online").length}/{devices.length} online</span>
    </div>
    <div className="grid grid-cols-1 gap-2 p-3 sm:grid-cols-2">
      {devices.map((device) => {
        const style = STATE_STYLE[device.state];
        const isCamera = device.kind === "camera";
        const controlled = isCamera && typeof device.config?.control === "string";
        const enabled = cameraEnabled[device.id] ?? true;
        return <div key={device.id} className="rounded-lg p-3" style={{ background: "var(--surface-2)" }}>
          <div className="flex items-center gap-2">
            <span className="text-sm">{device.id}</span>
            <span className="h-2 w-2 rounded-full" style={{ background: enabled ? style.color : "var(--text-muted)" }} />
            <span className="ml-auto text-xs" style={{ color: "var(--text-secondary)" }}>{enabled ? style.label : "Off"}</span>
          </div>
          <div className="mt-0.5 truncate text-xs" style={{ color: "var(--text-muted)" }}>{device.name}</div>
          {isCamera && <div className="mt-3 flex gap-2">
            <button onClick={() => onOpenCamera(device)} disabled={!enabled} className="rounded px-2 py-1 text-xs disabled:opacity-40" style={{ background: "var(--accent)", color: "#fff" }}>Play live</button>
            {controlled && <button onClick={() => { setPowerError(null); setPassword(""); setPendingPower({ device, enabled: !enabled }); }} disabled={busy === device.id} className="rounded px-2 py-1 text-xs disabled:opacity-40" style={{ background: "var(--surface-3)", color: "var(--text-secondary)" }}>{enabled ? "Turn off" : "Turn on"}</button>}
          </div>}
        </div>;
      })}
    </div>
    {gates.length > 0 && <div className="border-t px-4 py-3" style={{ borderColor: "var(--border-hairline)" }}>
      {gates.map((gate) => <div key={gate.id} className="flex flex-wrap items-center gap-2">
        <span className="text-sm">{gate.name}</span><span className="text-xs" style={{ color: "var(--text-muted)" }}>{gate.is_locked ? "Locked" : "Unlocked"} · {gate.fail_mode}</span>
        <div className="ml-auto flex gap-1.5"><button disabled={busy === gate.id} onClick={() => commandGate(gate, "unlock")} className="rounded px-2 py-1 text-xs disabled:opacity-40" style={{ background: "var(--surface-2)" }}>Unlock</button><button disabled={busy === gate.id} onClick={() => commandGate(gate, "lock")} className="rounded px-2 py-1 text-xs disabled:opacity-40" style={{ background: "var(--surface-2)" }}>Lock</button></div>
      </div>)}
    </div>}
    </div>
    {pendingPower && <div className="fixed inset-0 z-50 grid place-items-center bg-black/60 p-4">
      <form onSubmit={(event) => { event.preventDefault(); setCameraPower(); }} className="card w-full max-w-sm p-5">
        <h3 className="text-sm font-semibold">Confirm camera action</h3>
        <p className="mt-1 text-xs" style={{ color: "var(--text-muted)" }}>Enter your password to turn {pendingPower.enabled ? "on" : "off"} {pendingPower.device.id}. Password confirmation is required every time.</p>
        <input type="password" autoFocus required value={password} onChange={(event) => setPassword(event.target.value)} className="mt-4 w-full rounded border px-3 py-2 text-sm" style={{ background: "var(--page-plane)", borderColor: "var(--border-hairline)", color: "var(--text-primary)" }} />
        {powerError && <p className="mt-2 text-xs" style={{ color: "var(--status-critical)" }}>{powerError}</p>}
        <div className="mt-4 flex justify-end gap-2">
          <button type="button" onClick={() => { setPendingPower(null); setPassword(""); setPowerError(null); }} className="rounded px-3 py-1.5 text-xs" style={{ background: "var(--surface-2)", color: "var(--text-secondary)" }}>Cancel</button>
          <button type="submit" disabled={!password || busy === pendingPower.device.id} className="rounded px-3 py-1.5 text-xs font-medium disabled:opacity-40" style={{ background: "var(--accent)", color: "#fff" }}>{busy === pendingPower.device.id ? "Checking..." : "Confirm"}</button>
        </div>
      </form>
    </div>}
  </>;
}