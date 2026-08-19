export type Severity = "info" | "low" | "medium" | "high" | "critical";

export type IncidentState =
  | "new"
  | "acknowledged"
  | "dispatched"
  | "resolved"
  | "false_positive";

export interface ZoneLive {
  zone_id: number;
  code: string;
  name: string;
  head_count: number;
  density: number;
  density_warn: number;
  density_crit: number;
  status: "normal" | "warning" | "critical" | "stale";
  mean_speed: number | null;
  flow_in: number;
  flow_out: number;
  updated_at: string | null;
}

export interface Incident {
  id: string;
  opened_at: string;
  closed_at: string | null;
  kind: string;
  severity: Severity;
  state: IncidentState;
  zone_id: number | null;
  title: string;
  summary: string | null;
  sop_key: string | null;
  event_count: number;
}

export interface ZoneMetric {
  at: string;
  zone_id: number;
  head_count: number;
  density: number;
  flow_in: number;
  flow_out: number;
  mean_speed: number | null;
}

export interface Device {
  id: string;
  kind: string;
  name: string;
  zone_id: number | null;
  model: string | null;
  firmware?: string | null;
  state: "online" | "degraded" | "offline" | "maintenance";
  last_seen_at: string | null;
  /**
   * Free-form per-device config from the DB. For cameras this carries the URLs
   * the console needs: `mjpeg` (a stream an <img> can render), `snapshot` (a
   * single JPEG, refreshed on a timer as a ~1 fps fallback) and `rtsp` (what
   * the edge node opens, which a browser cannot play).
   */
  config?: Record<string, unknown> & {
    role?: string;
    rtsp?: string;
    mjpeg?: string;
    snapshot?: string;
    control?: string;
    fps?: number;
    resolution?: string;
  };
}

export interface Recording {
  id: string;
  camera_id: string;
  name: string;
  created_at: string;
  url: string;
  size_bytes: number;
}

export interface Fixture {
  id: string;
  name: string;
  zone_id: number | null;
  relay_channel: number | null;
  dimmable: boolean;
  rated_watts: number | null;
  mode: "auto" | "on" | "off" | "schedule" | "emergency";
  level: number;
  last_command_at: string | null;
}

export interface Gate {
  id: string;
  name: string;
  zone_id: number | null;
  camera_id: string | null;
  fail_mode: string;
  unlock_ms: number;
  is_locked: boolean;
}

export interface SystemHealth {
  status: "ok" | "degraded" | "down";
  site_id: string;
  version: string;
  database: boolean;
  mqtt: boolean;
  object_store: boolean;
  vector_store: boolean;
  devices_online: number;
  devices_total: number;
  open_incidents: number;
}

/** Fixed zone â†’ categorical slot. Never derived from array order. */
export const ZONE_SERIES: Record<number, string> = {
  1: "var(--series-1)",
  2: "var(--series-2)",
  3: "var(--series-3)",
};

export const SEVERITY_COLOR: Record<Severity, string> = {
  info: "var(--text-muted)",
  low: "var(--status-good)",
  medium: "var(--status-warning)",
  high: "var(--status-serious)",
  critical: "var(--status-critical)",
};

/** Status colour never travels alone â€” each ships with a glyph and a label. */
export const SEVERITY_GLYPH: Record<Severity, string> = {
  info: "â€¢",
  low: "â–ª",
  medium: "â–²",
  high: "â—†",
  critical: "â¬¤",
};

export type AnalysisState = "queued" | "running" | "done" | "failed";

export type Verdict =
  | "precursor_detected"
  | "elevated_risk"
  | "no_precursor"
  | "inconclusive";

export interface AnalysisJob {
  id: string;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  state: AnalysisState;
  filename: string;
  size_bytes: number;
  area_sqm: number | null;
  progress: number;
  verdict: Verdict | null;
  confidence: number | null;
  error: string | null;
  report?: AnalysisReport | null;
}

export interface AnalysisReport {
  video: string;
  verdict: Verdict;
  confidence: number;
  reasons: string[];
  calibration: {
    mode: "calibrated" | "approximate" | "uncalibrated";
    area_sqm: number | null;
    inert_rules: string[];
    note: string;
  };
  source: {
    fps: number;
    fps_assumed: boolean;
    resolution: string;
    duration_s: number;
    frames_total: number;
    frames_analysed: number;
    sample_every: number;
    detector: string;
  };
  peak: {
    head_count: number;
    density: number;
    min_mean_speed: number | null;
    max_mean_speed: number | null;
    min_coherence: number | null;
    max_coherence: number | null;
  };
  findings: {
    kind: string;
    severity: Severity;
    at_s: number;
    payload: Record<string, unknown>;
  }[];
  finding_counts: Record<string, number>;
  samples: {
    t: number;
    head_count: number;
    density: number;
    mean_speed: number | null;
    coherence: number;
  }[];
}

/* â”€â”€ Crowd capacity â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€ */

export interface CrowdGraphZone {
  zone_id: number;
  name: string;
  usable_area_sqm: number;
  queuing: boolean;
  sink: boolean;
  max_density: number;
  /** Null for an egress zone â€” an exit has no capacity and no headroom. */
  capacity_at_max: number | null;
  jam_capacity: number | null;
}

export interface CrowdGraphLink {
  src: number;
  dst: number;
  width_m: number;
  length_m: number;
  capacity_pps: number;
}

/**
 * Whether the topology was measured or invented.
 *
 * The model cannot tell: it computes just as confidently from a width typed into
 * a seed file as from one someone measured, and presents both as a number of
 * people to release. So the panel says which it is looking at.
 */
export interface CrowdProvenance {
  surveyed: boolean;
  unsurveyed_links: string[];
  estimated_areas: string[];
  gross_area_fallback: string[];
  warning?: string;
}

export interface CrowdGraph {
  zones: CrowdGraphZone[];
  links: CrowdGraphLink[];
  model: {
    critical_density: number;
    max_specific_flow_pps_per_m: number;
    note: string;
  };
  provenance: CrowdProvenance;
}

export interface CrowdZoneOutlook {
  zone_id: number;
  name: string;
  start_density: number;
  peak_density: number;
  peak_at_s: number;
  level_of_service: string;
  breaches: boolean;
  breach_at_s: number | null;
  headroom_persons: number | null;
  sink: boolean;
  egress_persons: number;
}

interface CrowdProjection {
  released: number;
  admitted: number;
  not_admitted: number;
  horizon_s: number;
  safe_cohort: number | null;
  reasons: string[];
  zones: CrowdZoneOutlook[];
  stale_zones: number[];
  provenance: CrowdProvenance;
}

export type CrowdStatus = "clear" | "watch" | "unknown" | "breach";

export interface CrowdOutlook extends CrowdProjection {
  verdict: string;
  status: CrowdStatus;
}

export type ReleaseVerdict = "safe" | "limit" | "deny";

export interface CrowdForecast extends CrowdProjection {
  verdict: ReleaseVerdict;
}

export interface ReleaseRequest {
  gate_zone: number;
  cohort: number;
  release_seconds: number;
  horizon_s: number;
}

/**
 * `unknown` is deliberately NOT styled as good news. Zones with no recent
 * metric are projected as empty, so a green light here would be computed from
 * absent data â€” see docs/15_Defects_and_Fixes.md D-27. It reads as a fault,
 * because that is what a silent camera is.
 */
export const CROWD_STATUS_STYLE: Record<
  CrowdStatus,
  { label: string; color: string; glyph: string; blurb: string }
> = {
  clear: {
    label: "Clear",
    color: "var(--status-good)",
    glyph: "â—",
    blurb: "Every zone reporting, none near the critical density.",
  },
  watch: {
    label: "Watch",
    color: "var(--status-warning)",
    glyph: "â–²",
    blurb: "A zone reaches the density where throughput starts to fall.",
  },
  unknown: {
    label: "Unknown",
    color: "var(--status-serious)",
    glyph: "â—†",
    blurb: "A zone has no recent metric. This outlook is incomplete.",
  },
  breach: {
    label: "Breach forecast",
    color: "var(--status-critical)",
    glyph: "â¬¤",
    blurb: "A zone crosses its safety ceiling with nothing released.",
  },
};

export const RELEASE_VERDICT_STYLE: Record<
  ReleaseVerdict,
  { label: string; color: string; glyph: string; blurb: string }
> = {
  safe: {
    label: "Safe to release",
    color: "var(--status-good)",
    glyph: "â—",
    blurb: "The whole cohort clears the horizon with no zone over its ceiling.",
  },
  limit: {
    label: "Release a smaller cohort",
    color: "var(--status-warning)",
    glyph: "â–²",
    blurb: "This many would breach. The figure below is what fits.",
  },
  deny: {
    label: "Hold the gate",
    color: "var(--status-critical)",
    glyph: "â¬¤",
    blurb: "A zone is already over its ceiling with nothing released.",
  },
};

/**
 * Verdicts carry a glyph and a label as well as a colour, because a verdict is
 * exactly the kind of thing someone screenshots and forwards.
 */
export const VERDICT_STYLE: Record<
  Verdict,
  { label: string; color: string; glyph: string; blurb: string }
> = {
  precursor_detected: {
    label: "Stampede precursor detected",
    color: "var(--status-critical)",
    glyph: "â¬¤",
    blurb: "Dense, stalled and still rising at the same moment.",
  },
  elevated_risk: {
    label: "Elevated risk",
    color: "var(--status-warning)",
    glyph: "â–²",
    blurb: "Flow departed from its own baseline, short of the full precursor.",
  },
  no_precursor: {
    label: "No precursor detected",
    color: "var(--status-good)",
    glyph: "â—",
    blurb: "Crowd tracked throughout; no precursor and no flow anomaly.",
  },
  inconclusive: {
    label: "Inconclusive",
    color: "var(--text-muted)",
    glyph: "â—‹",
    blurb: "The footage cannot support a verdict either way.",
  },
};

export interface Client {
  id: string;
  organization: string;
  contact_name: string;
  email: string;
  phone: string | null;
  status: string;
  created_at: string;
}