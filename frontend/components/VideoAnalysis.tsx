"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { api, getToken } from "@/lib/api";
import { Sparkline } from "./Sparkline";
import { SEVERITY_COLOR, VERDICT_STYLE } from "@/lib/types";
import type { AnalysisJob } from "@/lib/types";

/** While anything is queued or running, poll this often. */
const BUSY_POLL_MS = 3000;
const IDLE_POLL_MS = 20_000;

const ACCEPT = ".mp4,.mov,.avi,.mkv,.webm,.m4v,.mpg,.mpeg";
const MAX_BYTES = 2 * 1024 * 1024 * 1024;

function mb(bytes: number): string {
  return bytes > 1e9
    ? `${(bytes / 1e9).toFixed(2)} GB`
    : `${(bytes / 1e6).toFixed(1)} MB`;
}

function clock(seconds: number): string {
  const m = Math.floor(seconds / 60);
  const s = Math.floor(seconds % 60);
  return `${m}:${s.toString().padStart(2, "0")}`;
}

/**
 * Upload a recording and get a stampede verdict.
 *
 * The scene-area field is the load-bearing input and the reason this panel
 * explains itself as much as it does. Persons per m² cannot be recovered from
 * pixels alone — 40 people is a quiet concourse or a lethal crush depending on
 * whether they occupy 400 m² or 20 m² — so without an area the density rules,
 * including the stampede precursor itself, cannot run. The panel says that
 * before the upload rather than burying it in the result.
 */
export function VideoAnalysis() {
  const [jobs, setJobs] = useState<AnalysisJob[]>([]);
  const [selected, setSelected] = useState<AnalysisJob | null>(null);
  const [file, setFile] = useState<File | null>(null);
  const [area, setArea] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [dragging, setDragging] = useState(false);
  const input = useRef<HTMLInputElement>(null);

  const refresh = useCallback(async () => {
    // The shell's redirect to /login is queued, not immediate, so without this
    // a cold visit fires an unauthenticated request whose 401 clears the
    // tokens on its way out. Same defect as D-24, one panel later.
    if (!getToken()) return;
    try {
      setJobs(await api.analyses());
    } catch (e) {
      console.error(e);
    }
  }, []);

  useEffect(() => {
    refresh();
  }, [refresh]);

  // Back off when nothing is in flight: a finished queue does not need a
  // request every three seconds for the rest of the shift.
  const active = jobs.some((j) => j.state === "queued" || j.state === "running");
  useEffect(() => {
    const timer = setInterval(refresh, active ? BUSY_POLL_MS : IDLE_POLL_MS);
    return () => clearInterval(timer);
  }, [active, refresh]);

  // Keep the open report in step with the queue as it progresses.
  useEffect(() => {
    if (!selected) return;
    const fresh = jobs.find((j) => j.id === selected.id);
    if (fresh && fresh.state !== selected.state) void open(fresh.id);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [jobs]);

  const open = async (id: string) => {
    try {
      setSelected(await api.analysis(id));
    } catch (e) {
      console.error(e);
    }
  };

  const choose = (chosen: File | null) => {
    setError(null);
    if (chosen && chosen.size > MAX_BYTES) {
      setError(`${mb(chosen.size)} exceeds the 2 GB limit.`);
      return;
    }
    setFile(chosen);
  };

  const submit = async () => {
    if (!file) return;
    setBusy(true);
    setError(null);
    try {
      const parsed = area.trim() === "" ? null : Number(area);
      if (parsed !== null && (!Number.isFinite(parsed) || parsed < 1)) {
        setError("Scene area must be at least 1 m², or left blank.");
        return;
      }
      await api.uploadAnalysis(file, parsed);
      setFile(null);
      setArea("");
      if (input.current) input.current.value = "";
      await refresh();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Upload failed.");
    } finally {
      setBusy(false);
    }
  };

  const remove = async (id: string) => {
    try {
      await api.deleteAnalysis(id);
      if (selected?.id === id) setSelected(null);
      await refresh();
    } catch (e) {
      console.error(e);
    }
  };

  return (
    <div className="card">
      <div
        className="flex flex-wrap items-center justify-between gap-2 border-b px-4 py-3"
        style={{ borderColor: "var(--border-hairline)" }}
      >
        <div>
          <h2 className="text-sm font-semibold">Recorded video analysis</h2>
          <p className="mt-0.5 text-xs" style={{ color: "var(--text-muted)" }}>
            Upload footage and get a stampede-precursor verdict
          </p>
        </div>
        {jobs.length > 0 && (
          <span className="chip" style={{ fontSize: 11 }}>
            {jobs.length} analysed
          </span>
        )}
      </div>

      {/* ── Upload ─────────────────────────────────────────────── */}
      <div className="p-4">
        <div
          onDragOver={(e) => {
            e.preventDefault();
            setDragging(true);
          }}
          onDragLeave={() => setDragging(false)}
          onDrop={(e) => {
            e.preventDefault();
            setDragging(false);
            choose(e.dataTransfer.files?.[0] ?? null);
          }}
          className="rounded-xl border-2 border-dashed p-5 text-center transition-colors"
          style={{
            borderColor: dragging ? "var(--accent)" : "var(--border-strong)",
            background: dragging ? "var(--accent-soft)" : "var(--surface-2)",
          }}
        >
          <input
            ref={input}
            type="file"
            accept={ACCEPT}
            className="hidden"
            onChange={(e) => choose(e.target.files?.[0] ?? null)}
          />
          <p className="text-sm" style={{ color: "var(--text-secondary)" }}>
            {file ? file.name : "Drop a video here, or"}{" "}
            {!file && (
              <button
                onClick={() => input.current?.click()}
                style={{ color: "var(--accent-ink)" }}
              >
                browse
              </button>
            )}
          </p>
          <p className="mt-1 text-xs" style={{ color: "var(--text-muted)" }}>
            {file
              ? mb(file.size)
              : "mp4, mov, avi, mkv, webm · up to 2 GB"}
          </p>
          {file && (
            <button
              onClick={() => choose(null)}
              className="mt-2 text-xs"
              style={{ color: "var(--text-muted)" }}
            >
              Choose a different file
            </button>
          )}
        </div>

        <label className="mt-3 block text-xs" style={{ color: "var(--text-secondary)" }}>
          Scene area in m² <span style={{ color: "var(--text-faint)" }}>(optional)</span>
          <input
            type="number"
            min={1}
            step={10}
            value={area}
            onChange={(e) => setArea(e.target.value)}
            placeholder="e.g. 400 — the floor area the frame covers"
            className="mt-1 w-full rounded-lg px-3 py-2 text-sm"
            style={{
              background: "var(--surface-2)",
              border: "1px solid var(--border-hairline)",
              color: "var(--text-primary)",
            }}
          />
        </label>

        <p className="mt-2 text-xs leading-relaxed" style={{ color: "var(--text-muted)" }}>
          {area.trim() === "" ? (
            <>
              <span aria-hidden style={{ color: "var(--status-warning)" }}>▲ </span>
              Without an area, persons/m² is unknowable, so the density rules —
              including the stampede precursor itself — cannot run. You will
              still get the scale-free signals: head count, directional
              coherence, and speed against the clip&apos;s own baseline.
            </>
          ) : (
            <>Density will be estimated assuming a roughly overhead view. An
              oblique camera needs a surveyed homography.</>
          )}
        </p>

        {error && (
          <p className="mt-2 text-xs" style={{ color: "var(--status-critical)" }}>
            <span aria-hidden>⬤ </span>
            {error}
          </p>
        )}

        <button
          onClick={submit}
          disabled={!file || busy}
          className="mt-3 w-full rounded-lg px-3 py-2 text-sm font-medium disabled:opacity-40"
          style={{ background: "var(--accent)", color: "#fff" }}
        >
          {busy ? "Uploading…" : "Analyse for stampede"}
        </button>
      </div>

      {/* ── Queue ──────────────────────────────────────────────── */}
      {jobs.length > 0 && (
        <div
          className="thin-scroll max-h-[280px] overflow-auto border-t"
          style={{ borderColor: "var(--border-hairline)" }}
        >
          {jobs.map((job) => {
            const style = job.verdict ? VERDICT_STYLE[job.verdict] : null;
            return (
              <div
                key={job.id}
                className="flex items-center gap-3 border-b px-4 py-2.5 last:border-b-0"
                style={{ borderColor: "var(--border-hairline)" }}
              >
                <button
                  onClick={() => open(job.id)}
                  className="min-w-0 flex-1 text-left"
                  aria-label={`Open report for ${job.filename}`}
                >
                  <div className="flex items-center gap-2">
                    {style ? (
                      <span aria-hidden style={{ color: style.color, fontSize: 10 }}>
                        {style.glyph}
                      </span>
                    ) : (
                      <span
                        className="spin inline-block h-3 w-3 rounded-full border-2"
                        style={{
                          borderColor: "var(--surface-3)",
                          borderTopColor: "var(--accent-ink)",
                        }}
                        aria-hidden
                      />
                    )}
                    <span className="truncate text-sm">{job.filename}</span>
                  </div>
                  <div className="mt-0.5 text-xs" style={{ color: "var(--text-muted)" }}>
                    {job.state === "running"
                      ? `Analysing… ${Math.round(job.progress * 100)}%`
                      : job.state === "queued"
                        ? "Queued"
                        : job.state === "failed"
                          ? (job.error ?? "Failed").slice(0, 60)
                          : `${style?.label}${
                              job.confidence != null
                                ? ` · confidence ${job.confidence.toFixed(2)}`
                                : ""
                            }`}
                  </div>
                  {job.state === "running" && (
                    <div
                      className="mt-1.5 h-1 overflow-hidden rounded-full"
                      style={{ background: "var(--surface-3)" }}
                    >
                      <div
                        className="h-full rounded-full transition-all"
                        style={{
                          width: `${job.progress * 100}%`,
                          background: "var(--accent)",
                        }}
                      />
                    </div>
                  )}
                </button>
                <button
                  onClick={() => remove(job.id)}
                  className="text-xs"
                  style={{ color: "var(--text-faint)" }}
                  aria-label={`Delete ${job.filename}`}
                  title="Delete the job and its video"
                >
                  ✕
                </button>
              </div>
            );
          })}
        </div>
      )}

      {selected?.report && (
        <Report job={selected} onClose={() => setSelected(null)} />
      )}
    </div>
  );
}

function Report({ job, onClose }: { job: AnalysisJob; onClose: () => void }) {
  const report = job.report!;
  const style = VERDICT_STYLE[report.verdict];
  const { calibration: cal, source, peak } = report;

  const density = report.samples.map((s) => s.density);
  const counts = report.samples.map((s) => s.head_count);
  const coherence = report.samples.map((s) => s.coherence);

  return (
    <div
      className="border-t p-4"
      style={{ borderColor: "var(--border-hairline)", background: "var(--surface-2)" }}
    >
      <div className="flex items-start justify-between gap-3">
        <div>
          <div className="flex items-center gap-2">
            <span
              aria-hidden
              className={report.verdict === "precursor_detected" ? "pulse-critical" : undefined}
              style={{ color: style.color }}
            >
              {style.glyph}
            </span>
            <h3 className="text-sm font-semibold" style={{ color: style.color }}>
              {style.label}
            </h3>
            <span className="chip tabular" style={{ fontSize: 11 }}>
              confidence {report.confidence.toFixed(2)}
            </span>
          </div>
          <p className="mt-1 text-xs" style={{ color: "var(--text-muted)" }}>
            {report.video} · {source.resolution} · {source.fps} fps ·{" "}
            {clock(source.duration_s)} · {source.frames_analysed} frames via{" "}
            {source.detector}
          </p>
        </div>
        <button
          onClick={onClose}
          className="rounded-lg px-2 py-1 text-xs"
          style={{ background: "var(--surface-3)", color: "var(--text-secondary)" }}
        >
          Close
        </button>
      </div>

      {/* Calibration is stated before any number, because it decides which of
          them mean anything. */}
      <div
        className="mt-3 rounded-lg p-3 text-xs"
        style={{
          background: "var(--surface-1)",
          border: `1px solid ${
            cal.mode === "uncalibrated"
              ? "var(--status-warning)"
              : "var(--border-hairline)"
          }`,
        }}
      >
        <div className="flex items-center gap-1.5">
          <span
            aria-hidden
            style={{
              color:
                cal.mode === "calibrated"
                  ? "var(--status-good)"
                  : "var(--status-warning)",
            }}
          >
            {cal.mode === "calibrated" ? "●" : "▲"}
          </span>
          <span className="font-medium">Calibration: {cal.mode}</span>
          {cal.area_sqm && (
            <span style={{ color: "var(--text-muted)" }}>· {cal.area_sqm} m²</span>
          )}
        </div>
        <p className="mt-1.5 leading-relaxed" style={{ color: "var(--text-secondary)" }}>
          {cal.note}
        </p>
        {cal.inert_rules.length > 0 && (
          <p className="mt-1.5" style={{ color: "var(--text-muted)" }}>
            Rules that could not run: {cal.inert_rules.join(", ")}
          </p>
        )}
        {source.fps_assumed && (
          <p className="mt-1.5" style={{ color: "var(--status-warning)" }}>
            ▲ Frame rate was unreadable; 25 fps assumed, so every time-based
            threshold is approximate.
          </p>
        )}
      </div>

      <div className="mt-3">
        <div className="text-xs font-medium" style={{ color: "var(--text-secondary)" }}>
          Why
        </div>
        <ul className="mt-1.5 space-y-1">
          {report.reasons.map((reason, i) => (
            <li key={i} className="flex gap-2 text-xs leading-relaxed">
              <span aria-hidden style={{ color: "var(--text-faint)" }}>·</span>
              <span style={{ color: "var(--text-secondary)" }}>{reason}</span>
            </li>
          ))}
        </ul>
      </div>

      <div className="mt-4 grid gap-3 sm:grid-cols-3">
        <Metric
          label="Head count"
          value={String(peak.head_count)}
          detail="peak tracked"
          trend={counts}
          color="var(--series-1)"
        />
        <Metric
          label="Density"
          value={cal.mode === "uncalibrated" ? "n/a" : peak.density.toFixed(2)}
          detail={cal.mode === "uncalibrated" ? "no scale supplied" : "peak p/m²"}
          trend={cal.mode === "uncalibrated" ? [] : density}
          color="var(--series-2)"
        />
        <Metric
          label="Coherence"
          value={
            peak.min_coherence != null && peak.max_coherence != null
              ? `${peak.min_coherence.toFixed(2)}–${peak.max_coherence.toFixed(2)}`
              : "—"
          }
          detail="direction agreement"
          trend={coherence}
          color="var(--series-3)"
        />
      </div>

      {report.findings.length > 0 && (
        <div className="mt-4">
          <div className="text-xs font-medium" style={{ color: "var(--text-secondary)" }}>
            Timeline
          </div>
          <div className="thin-scroll mt-1.5 max-h-40 overflow-auto">
            {report.findings.slice(0, 40).map((finding, i) => (
              <div
                key={i}
                className="flex items-center gap-2 py-1 text-xs"
                style={{ color: "var(--text-secondary)" }}
              >
                <span className="tabular" style={{ color: "var(--text-muted)", width: 44 }}>
                  {clock(finding.at_s)}
                </span>
                <span aria-hidden style={{ color: SEVERITY_COLOR[finding.severity], fontSize: 9 }}>
                  ⬤
                </span>
                <span>{finding.kind.replace(/_/g, " ")}</span>
              </div>
            ))}
          </div>
          {report.findings.length > 40 && (
            <p className="mt-1 text-xs" style={{ color: "var(--text-faint)" }}>
              {report.findings.length - 40} more not shown
            </p>
          )}
        </div>
      )}
    </div>
  );
}

function Metric({
  label,
  value,
  detail,
  trend,
  color,
}: {
  label: string;
  value: string;
  detail: string;
  trend: number[];
  color: string;
}) {
  return (
    <div className="rounded-lg p-3" style={{ background: "var(--surface-1)" }}>
      <div className="text-xs" style={{ color: "var(--text-muted)" }}>
        {label}
      </div>
      <div className="mt-1 text-xl font-semibold">{value}</div>
      <div className="text-xs" style={{ color: "var(--text-faint)" }}>
        {detail}
      </div>
      {trend.length > 1 && (
        <Sparkline points={trend} color={color} width={150} height={30} className="mt-1.5" />
      )}
    </div>
  );
}
