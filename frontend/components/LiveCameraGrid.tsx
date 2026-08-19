"use client";

import { useState } from "react";
import type { Device } from "@/lib/types";

function browserReachable(url: string): string {
  if (typeof window === "undefined") return url;
  const parsed = new URL(url);
  if (parsed.hostname === "localhost" || parsed.hostname === "127.0.0.1") {
    return new URL(`/camera${parsed.pathname}${parsed.search}`, window.location.origin).toString();
  }
  return parsed.toString();
}

function preview(camera: Device): string | null {
  const config = camera.config ?? {};
  if (typeof config.mjpeg === "string" && config.mjpeg) return browserReachable(config.mjpeg);
  if (typeof config.snapshot === "string" && config.snapshot) return browserReachable(config.snapshot);
  return null;
}

export function LiveCameraGrid({ cameras, onOpen }: { cameras: Device[]; onOpen: (camera: Device) => void }) {
  const [zoom, setZoom] = useState<Record<string, number>>({});
  const feeds = cameras.filter((camera) => preview(camera));
  const unavailable = cameras.length - feeds.length;

  return (
    <section className="card overflow-hidden">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b px-4 py-3" style={{ borderColor: "var(--border-hairline)" }}>
        <div>
          <h2 className="text-sm font-semibold">Live cameras</h2>
          <p className="mt-0.5 text-xs" style={{ color: "var(--text-muted)" }}>
            {feeds.length} active feed{feeds.length === 1 ? "" : "s"}{unavailable ? ` · ${unavailable} unavailable` : ""}
          </p>
        </div>
        <span className="text-xs" style={{ color: "var(--text-muted)" }}>Use + and - to zoom</span>
      </div>

      {feeds.length === 0 ? (
        <div className="grid min-h-64 place-items-center p-8 text-center text-sm" style={{ color: "var(--text-muted)" }}>
          No live camera feed is available.
        </div>
      ) : (
        <div className={`grid gap-px bg-[var(--border-hairline)] ${feeds.length === 1 ? "grid-cols-1" : "sm:grid-cols-2"}`}>
          {feeds.map((camera) => {
            const src = preview(camera)!;
            const online = camera.state === "online";
            const scale = zoom[camera.id] ?? 1;
            const adjust = (event: React.MouseEvent, delta: number) => {
              event.stopPropagation();
              setZoom((current) => ({
                ...current,
                [camera.id]: Math.min(2.5, Math.max(1, +(scale + delta).toFixed(1))),
              }));
            };

            return (
              <article key={camera.id} className="relative aspect-video overflow-hidden" style={{ background: "#050507" }}>
                <img src={src} alt={`Live preview from ${camera.name}`} className="absolute inset-0 h-full w-full object-cover transition-transform duration-200" style={{ transform: `scale(${scale})` }} />
                <button onClick={() => onOpen(camera)} className="absolute inset-0 z-10" aria-label={`Open ${camera.name} live feed`} />

                <div className="pointer-events-none absolute inset-x-0 top-0 z-20 flex items-center justify-between p-3 text-xs text-white" style={{ background: "linear-gradient(rgba(0,0,0,.78), transparent)" }}>
                  <span className="flex items-center gap-2"><span className="h-2 w-2 rounded-full" style={{ background: online ? "var(--status-good)" : "var(--status-critical)" }} />{camera.id}</span>
                  <span>{online ? "ONLINE" : camera.state.toUpperCase()}</span>
                </div>

                <div className="absolute right-2 top-9 z-30 flex overflow-hidden rounded border" style={{ borderColor: "rgba(255,255,255,.35)", background: "rgba(0,0,0,.65)" }}>
                  <button onClick={(event) => adjust(event, -0.2)} disabled={scale <= 1} className="h-7 w-7 text-sm text-white disabled:opacity-40" aria-label={`Zoom out ${camera.name}`}>-</button>
                  <span className="grid h-7 min-w-10 place-items-center border-x px-1 text-[10px] text-white" style={{ borderColor: "rgba(255,255,255,.25)" }}>{Math.round(scale * 100)}%</span>
                  <button onClick={(event) => adjust(event, 0.2)} disabled={scale >= 2.5} className="h-7 w-7 text-sm text-white disabled:opacity-40" aria-label={`Zoom in ${camera.name}`}>+</button>
                </div>

                <div className="pointer-events-none absolute inset-x-0 bottom-0 z-20 p-3" style={{ background: "linear-gradient(transparent, rgba(0,0,0,.86))" }}>
                  <div className="truncate text-sm text-white">{camera.name}</div>
                  <div className="mt-1 text-xs text-white/70">{camera.zone_id ? `Zone ${camera.zone_id}` : "Unassigned"} · {scale === 1 ? "Fit" : "Zoomed"}</div>
                </div>
              </article>
            );
          })}
        </div>
      )}
    </section>
  );
}