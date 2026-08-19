"use client";

import { useCallback, useEffect, useState } from "react";
import { ApiError, api } from "@/lib/api";
import type { Recording } from "@/lib/types";

function formatBytes(bytes: number): string {
  if (bytes < 1024 * 1024) return `${Math.max(1, Math.round(bytes / 1024))} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function formatWhen(value: string): string {
  return new Date(value).toLocaleString([], { dateStyle: "medium", timeStyle: "medium" });
}

export function Playback() {
  const [recordings, setRecordings] = useState<Recording[]>([]);
  const [selected, setSelected] = useState<Recording | null>(null);
  const [source, setSource] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadingClip, setLoadingClip] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const clips = await api.recordings();
      setRecordings(clips);
      setSelected((current) => clips.find((clip) => clip.id === current?.id) ?? clips[0] ?? null);
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : "Could not load local recordings.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { void refresh(); }, [refresh]);

  useEffect(() => {
    if (!selected) { setSource(null); return; }
    let active = true;
    let objectUrl: string | null = null;
    setLoadingClip(true);
    setError(null);
    void api.recordingBlob(selected.url)
      .then((blob) => {
        if (!active) return;
        objectUrl = URL.createObjectURL(blob);
        setSource(objectUrl);
      })
      .catch((cause) => {
        if (active) setError(cause instanceof Error ? cause.message : "Could not open recording.");
      })
      .finally(() => { if (active) setLoadingClip(false); });
    return () => {
      active = false;
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [selected?.id, selected?.url]);

  return (
    <section className="grid gap-5 xl:grid-cols-[320px_minmax(0,1fr)]">
      <aside className="card overflow-hidden">
        <div className="flex items-center justify-between border-b px-4 py-3" style={{ borderColor: "var(--border-hairline)" }}>
          <div><h2 className="text-sm font-semibold">Local alarm clips</h2><p className="mt-0.5 text-xs" style={{ color: "var(--text-muted)" }}>NETRA Review · newest first</p></div>
          <button onClick={() => void refresh()} className="rounded px-2 py-1 text-xs" style={{ background: "var(--surface-2)", color: "var(--text-secondary)" }}>Refresh</button>
        </div>
        {loading ? <p className="p-4 text-sm" style={{ color: "var(--text-muted)" }}>Loading clips…</p> : recordings.length === 0 ? <p className="p-4 text-sm" style={{ color: "var(--text-muted)" }}>No alarm clips yet. NETRA stores a 320p clip only when density rises suddenly or becomes critical.</p> : <div className="max-h-[62vh] overflow-y-auto p-2">
          {recordings.map((clip) => <button key={clip.id} onClick={() => setSelected(clip)} className="mb-1 w-full rounded-lg p-3 text-left" style={{ background: selected?.id === clip.id ? "var(--accent-soft)" : "transparent", color: "var(--text-secondary)" }}>
            <div className="flex items-center gap-2 text-xs font-semibold"><span className="rounded px-1.5 py-0.5" style={{ background: "var(--surface-2)", color: "var(--accent-ink)" }}>{clip.camera_id}</span><span className="truncate">{clip.name}</span></div>
            <div className="mt-1 text-[11px]" style={{ color: "var(--text-muted)" }}>{formatWhen(clip.created_at)} · {formatBytes(clip.size_bytes)}</div>
          </button>)}
        </div>}
      </aside>
      <div className="card overflow-hidden">
        <div className="border-b px-4 py-3" style={{ borderColor: "var(--border-hairline)" }}>
          <h2 className="text-sm font-semibold">Playback</h2>
          <p className="mt-0.5 text-xs" style={{ color: "var(--text-muted)" }}>{selected ? `${selected.camera_id} · ${formatWhen(selected.created_at)} · local 320p clip` : "Select an alarm clip"}</p>
        </div>
        <div className="grid min-h-[420px] place-items-center bg-black p-3">
          {loadingClip ? <p className="text-sm text-white/70">Loading local video…</p> : source ? <video key={source} src={source} controls autoPlay playsInline preload="auto" className="max-h-[65vh] w-full rounded object-contain" /> : <p className="max-w-md text-center text-sm text-white/70">Select a stored alarm clip to play it here. Clips are fetched from this machine and buffered in the browser for smooth local playback.</p>}
        </div>
        {error && <p className="border-t px-4 py-3 text-xs" style={{ borderColor: "var(--border-hairline)", color: "var(--status-serious)" }}>{error}</p>}
      </div>
    </section>
  );
}