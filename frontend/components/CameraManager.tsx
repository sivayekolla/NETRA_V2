"use client";

import { useState } from "react";
import { api } from "@/lib/api";
import type { ZoneLive } from "@/lib/types";

type SourceType = "usb" | "mjpeg" | "snapshot" | "rtsp";

export function CameraManager({ zones, onAdded }: { zones: ZoneLive[]; onAdded: () => void }) {
  const [open, setOpen] = useState(false);
  const [sourceType, setSourceType] = useState<SourceType>("usb");
  const [id, setId] = useState("CAM-04");
  const [name, setName] = useState("");
  const [zoneId, setZoneId] = useState("");
  const [sourceUrl, setSourceUrl] = useState("");
  const [cameraIndex, setCameraIndex] = useState("1");
  const [status, setStatus] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const browserPreview = sourceType === "mjpeg" || sourceType === "snapshot";

  const save = async () => {
    setBusy(true); setStatus(null);
    try {
      await api.createCamera({
        id: id.trim().toUpperCase(), name: name.trim(), zone_id: zoneId ? Number(zoneId) : null,
        source_type: sourceType, source_url: sourceType === "usb" ? undefined : sourceUrl.trim(),
        camera_index: sourceType === "usb" ? Number(cameraIndex) : undefined,
      });
      setStatus("Camera added to inventory."); setOpen(false); onAdded();
    } catch (error) { setStatus(error instanceof Error ? error.message : "Could not add camera"); }
    finally { setBusy(false); }
  };

  return <section className="card p-4">
    <div className="flex items-center justify-between gap-3"><div><h2 className="text-sm font-semibold">Camera inventory</h2><p className="mt-0.5 text-xs" style={{ color: "var(--text-muted)" }}>Add USB, RTSP, MJPEG, or snapshot cameras</p></div><button onClick={() => setOpen((value) => !value)} className="rounded px-3 py-1.5 text-xs font-medium" style={{ background: "var(--accent)", color: "#fff" }}>{open ? "Close" : "Add camera"}</button></div>
    {status && <p className="mt-3 text-xs" style={{ color: status.startsWith("Camera") ? "var(--status-good)" : "var(--status-serious)" }}>{status}</p>}
    {open && <div className="mt-4 grid gap-3 border-t pt-4 sm:grid-cols-2" style={{ borderColor: "var(--border-hairline)" }}>
      <label className="text-xs" style={{ color: "var(--text-secondary)" }}>Camera ID<input value={id} onChange={(event) => setId(event.target.value)} className="mt-1 w-full rounded px-2 py-1.5 text-sm" style={{ background: "var(--surface-3)" }} /></label>
      <label className="text-xs" style={{ color: "var(--text-secondary)" }}>Name<input value={name} onChange={(event) => setName(event.target.value)} placeholder="North entrance" className="mt-1 w-full rounded px-2 py-1.5 text-sm" style={{ background: "var(--surface-3)" }} /></label>
      <label className="text-xs" style={{ color: "var(--text-secondary)" }}>Zone<select value={zoneId} onChange={(event) => setZoneId(event.target.value)} className="mt-1 w-full rounded px-2 py-1.5 text-sm" style={{ background: "var(--surface-3)" }}><option value="">Unassigned</option>{zones.map((zone) => <option key={zone.zone_id} value={zone.zone_id}>{zone.name}</option>)}</select></label>
      <label className="text-xs" style={{ color: "var(--text-secondary)" }}>Source type<select value={sourceType} onChange={(event) => setSourceType(event.target.value as SourceType)} className="mt-1 w-full rounded px-2 py-1.5 text-sm" style={{ background: "var(--surface-3)" }}><option value="usb">USB webcam</option><option value="mjpeg">MJPEG stream</option><option value="snapshot">JPEG snapshot</option><option value="rtsp">RTSP / IP camera</option></select></label>
      {sourceType === "usb" ? <label className="text-xs" style={{ color: "var(--text-secondary)" }}>USB device index<input type="number" min="0" value={cameraIndex} onChange={(event) => setCameraIndex(event.target.value)} className="mt-1 w-full rounded px-2 py-1.5 text-sm" style={{ background: "var(--surface-3)" }} /></label> : <label className="sm:col-span-2 text-xs" style={{ color: "var(--text-secondary)" }}>Stream URL<input value={sourceUrl} onChange={(event) => setSourceUrl(event.target.value)} placeholder={sourceType === "rtsp" ? "rtsp://camera/stream" : "http://camera/stream"} className="mt-1 w-full rounded px-2 py-1.5 text-sm" style={{ background: "var(--surface-3)" }} /></label>}
      {browserPreview && sourceUrl && <div className="sm:col-span-2 overflow-hidden rounded" style={{ background: "#000" }}><img src={sourceUrl} alt="Camera preview" className="max-h-44 w-full object-contain" /></div>}
      <div className="sm:col-span-2 flex justify-end"><button disabled={busy || !name.trim()} onClick={save} className="rounded px-3 py-1.5 text-xs font-medium disabled:opacity-40" style={{ background: "var(--accent)", color: "#fff" }}>{busy ? "Saving..." : "Save camera"}</button></div>
    </div>}
  </section>;
}