"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import type { Device } from "@/lib/types";

interface Props {
  camera: Device | null;
  onClose: () => void;
}

/** How often the snapshot fallback refetches, ms. */
const SNAPSHOT_INTERVAL = 1000;

type Mode = "mjpeg" | "snapshot" | "none";

function pickMode(camera: Device): { mode: Mode; url: string | null } {
  const config = camera.config ?? {};
  // Prefer a real stream. mjpeg is multipart/x-mixed-replace, which an <img>
  // renders continuously with no player, no plugin and no transcode.
  if (typeof config.mjpeg === "string" && config.mjpeg) {
    return { mode: "mjpeg", url: config.mjpeg };
  }
  if (typeof config.snapshot === "string" && config.snapshot) {
    return { mode: "snapshot", url: config.snapshot };
  }
  return { mode: "none", url: null };
}

/**
 * How long to wait for a first frame before calling it dead, ms.
 *
 * An unreachable camera on a field VLAN does not refuse the connection — the
 * packets go nowhere and the request hangs until the browser's own TCP
 * timeout, which can be a minute or more. Without this the modal shows a
 * black rectangle with no explanation, and a stream that is still connecting
 * is indistinguishable from one that will never arrive.
 */
const CONNECT_TIMEOUT = 8000;

type Phase = "connecting" | "playing" | "failed";

export function CameraModal({ camera, onClose }: Props) {
  const [tick, setTick] = useState(0);
  const [phase, setPhase] = useState<Phase>("connecting");
  const dialog = useRef<HTMLDivElement>(null);
  const failed = phase === "failed";

  const reset = useCallback(() => {
    setPhase("connecting");
    setTick((t) => t + 1);
  }, []);

  useEffect(() => {
    setPhase("connecting");
    setTick(0);
  }, [camera?.id]);

  // Arm the deadline whenever we start waiting for a frame.
  useEffect(() => {
    if (!camera || phase !== "connecting") return;
    const timer = setTimeout(() => setPhase("failed"), CONNECT_TIMEOUT);
    return () => clearTimeout(timer);
  }, [camera, phase, tick]);

  useEffect(() => {
    if (!camera) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    // Move focus into the dialog so Escape and Tab land somewhere sensible.
    dialog.current?.focus();
    return () => window.removeEventListener("keydown", onKey);
  }, [camera, onClose]);

  const { mode, url } = camera ? pickMode(camera) : { mode: "none" as Mode, url: null };

  // The snapshot fallback is a timer, not a stream: refetch with a
  // cache-buster. Only run it while the modal is open and not failing, or a
  // dead camera turns into one request per second forever.
  useEffect(() => {
    if (!camera || mode !== "snapshot" || failed) return;
    const timer = setInterval(() => setTick((t) => t + 1), SNAPSHOT_INTERVAL);
    return () => clearInterval(timer);
  }, [camera, mode, failed]);

  if (!camera) return null;

  const config = camera.config ?? {};
  const offline = camera.state === "offline";
  const src =
    mode === "snapshot" && url
      ? `${url}${url.includes("?") ? "&" : "?"}_t=${tick}`
      : url;

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center p-4"
      style={{ background: "rgba(4, 4, 8, 0.78)", backdropFilter: "blur(3px)" }}
      onClick={onClose}
      role="presentation"
    >
      <div
        ref={dialog}
        tabIndex={-1}
        role="dialog"
        aria-modal="true"
        aria-label={`Live feed, ${camera.name}`}
        className="card w-full max-w-3xl overflow-hidden"
        style={{ background: "var(--surface-1)" }}
        onClick={(e) => e.stopPropagation()}
      >
        <div
          className="flex items-start justify-between gap-4 border-b p-4"
          style={{ borderColor: "var(--border-hairline)" }}
        >
          <div>
            <div className="flex items-center gap-2">
              <h2 className="text-sm font-semibold">{camera.id}</h2>
              <span
                className="chip"
                style={{
                  fontSize: 11,
                  padding: "2px 8px",
                  color: offline ? "var(--status-critical)" : "var(--status-good)",
                }}
              >
                <span aria-hidden>{offline ? "⬤" : "●"}</span>
                {camera.state}
              </span>
              {mode !== "none" && (
                <span className="chip" style={{ fontSize: 11, padding: "2px 8px" }}>
                  {mode === "mjpeg" ? "live MJPEG" : "snapshot · ~1 fps"}
                </span>
              )}
            </div>
            <p className="mt-1 text-xs" style={{ color: "var(--text-muted)" }}>
              {camera.name}
              {config.resolution ? ` · ${config.resolution}` : ""}
              {config.fps ? ` · ${config.fps} fps source` : ""}
            </p>
          </div>

          <button
            onClick={onClose}
            className="rounded-lg px-2 py-1 text-sm"
            style={{ background: "var(--surface-2)", color: "var(--text-secondary)" }}
            aria-label="Close live feed"
          >
            ✕
          </button>
        </div>

        <div
          className="relative grid place-items-center"
          style={{ background: "#000", minHeight: 340 }}
        >
          {mode === "none" ? (
            <div className="max-w-md p-8 text-center">
              <p className="text-sm" style={{ color: "var(--text-secondary)" }}>
                No browser-viewable stream is configured for this camera.
              </p>
              <p className="mt-2 text-xs" style={{ color: "var(--text-muted)" }}>
                The edge node reads it over RTSP, which a browser cannot play
                directly. Add an <code>mjpeg</code> or <code>snapshot</code> URL
                to the device config to view it here.
              </p>
              {typeof config.rtsp === "string" && (
                <p
                  className="mt-3 break-all rounded px-2 py-1 text-xs"
                  style={{ background: "var(--surface-2)", color: "var(--text-muted)" }}
                >
                  {config.rtsp}
                </p>
              )}
            </div>
          ) : failed ? (
            <div className="max-w-md p-8 text-center">
              <p className="text-sm" style={{ color: "var(--status-serious)" }}>
                <span aria-hidden>◆ </span>
                Stream did not load.
              </p>
              <p className="mt-2 text-xs" style={{ color: "var(--text-muted)" }}>
                {offline
                  ? "This camera is offline, so this is expected."
                  : "The camera is reporting online, so check that the path below is right for this model — vendor snapshot and MJPEG paths differ between models and firmware revisions."}
              </p>
              <p
                className="mt-3 break-all rounded px-2 py-1 text-xs"
                style={{ background: "var(--surface-2)", color: "var(--text-muted)" }}
              >
                {url}
              </p>
              <button
                onClick={reset}
                className="mt-4 rounded-lg px-3 py-1.5 text-xs font-medium"
                style={{ background: "var(--accent)", color: "#fff" }}
              >
                Retry
              </button>
            </div>
          ) : (
            <>
              {/* eslint-disable-next-line @next/next/no-img-element */}
              <img
                key={mode === "mjpeg" ? camera.id : `${camera.id}-${tick}`}
                src={src ?? undefined}
                alt={`Live feed from ${camera.name}`}
                onLoad={() => setPhase("playing")}
                onError={() => setPhase("failed")}
                className="max-h-[62vh] w-full object-contain"
              />
              {phase === "connecting" && (
                <div className="absolute inset-0 grid place-items-center text-center">
                  <div>
                    <span
                      className="spin inline-block h-6 w-6 rounded-full border-2"
                      style={{
                        borderColor: "var(--surface-3)",
                        borderTopColor: "var(--accent-ink)",
                      }}
                      aria-hidden
                    />
                    <p className="mt-3 text-sm" style={{ color: "var(--text-secondary)" }}>
                      Connecting…
                    </p>
                    <p className="mt-1 text-xs" style={{ color: "var(--text-muted)" }}>
                      {(() => {
                        try {
                          return new URL(url!).host;
                        } catch {
                          return url;
                        }
                      })()}
                    </p>
                  </div>
                </div>
              )}
            </>
          )}
        </div>

        <div
          className="flex items-center justify-between gap-3 border-t px-4 py-3 text-xs"
          style={{ borderColor: "var(--border-hairline)", color: "var(--text-muted)" }}
        >
          <span>
            {config.role ? `Role: ${config.role}` : ""}
            {camera.zone_id ? ` · Zone ${camera.zone_id}` : ""}
          </span>
          <span>
            {camera.last_seen_at
              ? `Last seen ${new Date(camera.last_seen_at).toLocaleTimeString()}`
              : "Never reported"}
          </span>
        </div>
      </div>
    </div>
  );
}
