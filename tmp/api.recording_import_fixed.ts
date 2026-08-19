"use client";

import type {
  AnalysisJob,
  CrowdForecast,
  CrowdGraph,
  CrowdOutlook,
  Client,
  Device,
  Fixture,
  Gate,
  Incident,
  ReleaseRequest,
  Recording,
  SystemHealth,
  ZoneLive,
  ZoneMetric,
} from "./types";

const CONFIGURED_BASE = process.env.NEXT_PUBLIC_API_URL;
const BASE = (() => {
  if (typeof window === "undefined") return CONFIGURED_BASE ?? "http://localhost:8000";
  const configured = CONFIGURED_BASE ?? "";
  if (!configured || /\/\/(localhost|127\.0\.0\.1)(:|\/|$)/.test(configured)) {
    return window.location.origin;
  }
  return configured;
})();
const TOKEN_KEY = "netra.access_token";
const REFRESH_KEY = "netra.refresh_token";

export function getToken(): string | null {
  if (typeof window === "undefined") return null;
  return window.localStorage.getItem(TOKEN_KEY);
}

function getRefreshToken(): string | null {
  if (typeof window === "undefined") return null;
  return window.localStorage.getItem(REFRESH_KEY);
}

function setTokens(access: string, refresh: string) {
  window.localStorage.setItem(TOKEN_KEY, access);
  window.localStorage.setItem(REFRESH_KEY, refresh);
}

export function clearTokens() {
  window.localStorage.removeItem(TOKEN_KEY);
  window.localStorage.removeItem(REFRESH_KEY);
}

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
  ) {
    super(message);
  }
}

/**
 * Exchange the refresh token for a new pair.
 *
 * Deduplicated through a module-level promise: the dashboard fires six
 * requests in parallel on every slow poll, and without this a expiry would
 * start six concurrent refreshes, five of which would present a refresh token
 * that the first had already rotated away.
 */
let refreshInFlight: Promise<boolean> | null = null;

function refreshSession(): Promise<boolean> {
  if (refreshInFlight) return refreshInFlight;

  refreshInFlight = (async () => {
    const refresh_token = getRefreshToken();
    if (!refresh_token) return false;
    try {
      const response = await fetch(`${BASE}/api/v1/auth/refresh`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ refresh_token }),
      });
      if (!response.ok) return false;
      const body = await response.json();
      setTokens(body.access_token, body.refresh_token);
      return true;
    } catch {
      return false;
    } finally {
      // Cleared in a microtask so callers awaiting this settle against the
      // same promise before the next 401 starts a fresh attempt.
      queueMicrotask(() => {
        refreshInFlight = null;
      });
    }
  })();

  return refreshInFlight;
}

async function send(path: string, init: RequestInit): Promise<Response> {
  const token = getToken();
  return fetch(`${BASE}/api/v1${path}`, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
      ...init.headers,
    },
  });
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  let response = await send(path, init);

  if (response.status === 401) {
    // The access token lives for ACCESS_TOKEN_TTL_MINUTES (30 by default),
    // and the refresh token for a week. Spend the refresh token before
    // giving up: an ICCC console on a wall display must not drop to a login
    // form every half hour, unattended, while an incident is open.
    if (await refreshSession()) {
      response = await send(path, init);
    }

    if (response.status === 401) {
      // Refresh unavailable, rejected, or the retry failed too. Now it really
      // is over ÃƒÂ¢Ã¢â€šÂ¬Ã¢â‚¬Â drop the tokens so the shell bounces to login rather than
      // leaving the console showing stale data it can no longer refresh.
      clearTokens();
      throw new ApiError("session expired", 401);
    }
  }

  if (!response.ok) {
    let detail = response.statusText;
    try {
      const body = await response.json();
      detail = body.detail ?? detail;
    } catch {
      /* non-JSON error body */
    }
    throw new ApiError(detail, response.status);
  }

  if (response.status === 204) return undefined as T;
  return response.json() as Promise<T>;
}


/**
 * Multipart upload with the same 401-refresh behaviour as request().
 *
 * Cannot reuse request(): it sets Content-Type to application/json, and a
 * multipart body needs the browser to generate the boundary itself. Setting
 * that header by hand is the classic way to get a silently unparseable body.
 */
async function recordingBlob(path: string): Promise<Blob> {
  let response = await send(path, {});
  if (response.status === 401 && (await refreshSession())) response = await send(path, {});
  if (!response.ok) {
    if (response.status === 401) clearTokens();
    throw new ApiError(response.statusText || "Could not load recording", response.status);
  }
  return response.blob();
}
async function upload<T>(path: string, form: FormData): Promise<T> {
  const send = () =>
    fetch(`${BASE}/api/v1${path}`, {
      method: "POST",
      headers: getToken() ? { Authorization: `Bearer ${getToken()}` } : {},
      body: form,
    });

  let response = await send();
  if (response.status === 401 && (await refreshSession())) {
    response = await send();
  }
  if (!response.ok) {
    let detail = response.statusText;
    try {
      const body = await response.json();
      detail = typeof body.detail === "string" ? body.detail : detail;
    } catch {
      /* non-JSON error body */
    }
    throw new ApiError(detail, response.status);
  }
  return response.json() as Promise<T>;
}

export async function login(email: string, password: string): Promise<void> {
  const response = await fetch(`${BASE}/api/v1/auth/login`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ email, password }),
  });

  if (!response.ok) {
    throw new ApiError("incorrect email or password", response.status);
  }

  const body = await response.json();
  setTokens(body.access_token, body.refresh_token);
}

export const api = {
  recordings: () => request<Recording[]>("/recordings"),
  recordingBlob: (url: string) => recordingBlob(url.replace("/api/v1", "")),
  verifyPassword: (password: string) =>
    request<void>("/auth/verify-password", { method: "POST", body: JSON.stringify({ password }) }),
  health: () => request<SystemHealth>("/health/full"),
  clients: () => request<Client[]>("/clients"),
  registerClient: (body: { organization: string; contact_name: string; email: string; phone?: string }) => request<Client & { initial_password: string }>("/clients", { method: "POST", body: JSON.stringify(body) }),
  zonesLive: () => request<ZoneLive[]>("/zones/live"),
  zoneHistory: (zoneId: number, minutes = 30) =>
    request<ZoneMetric[]>(`/zones/${zoneId}/metrics?minutes=${minutes}`),
  incidents: (openOnly = true) =>
    request<Incident[]>(`/incidents?open_only=${openOnly}&limit=50`),
  ackIncident: (id: string, note?: string) =>
    request<Incident>(`/incidents/${id}/ack`, {
      method: "POST",
      body: JSON.stringify({ note: note ?? null }),
    }),
  dispatchIncident: (id: string) =>
    request<Incident>(`/incidents/${id}/dispatch`, { method: "POST" }),
  resolveIncident: (id: string, resolution: string, falsePositive = false) =>
    request<Incident>(`/incidents/${id}/resolve`, {
      method: "POST",
      body: JSON.stringify({ resolution, false_positive: falsePositive }),
    }),
  devices: () => request<Device[]>("/devices"),
  createCamera: (body: {
    id: string; name: string; zone_id: number | null; source_type: "usb" | "mjpeg" | "snapshot" | "rtsp"; source_url?: string; camera_index?: number; model?: string;
  }) => request<Device>("/devices/cameras", { method: "POST", body: JSON.stringify(body) }),
  analyses: () => request<AnalysisJob[]>("/analysis"),
  analysis: (id: string) => request<AnalysisJob>(`/analysis/${id}`),
  deleteAnalysis: (id: string) =>
    request<void>(`/analysis/${id}`, { method: "DELETE" }),
  uploadAnalysis: (file: File, areaSqm: number | null) => {
    const form = new FormData();
    form.append("file", file);
    // Omit the field entirely when unknown. Sending an empty string makes
    // pydantic reject the request, and sending 0 would be a lie about scale.
    if (areaSqm != null) form.append("area_sqm", String(areaSqm));
    return upload<AnalysisJob>("/analysis", form);
  },
  setZoneThresholds: (zoneId: number, warn: number, crit: number) =>
    request<{ id: number; density_warn: number; density_crit: number }>(
      `/zones/${zoneId}/thresholds`,
      {
        method: "PATCH",
        body: JSON.stringify({ density_warn: warn, density_crit: crit }),
      },
    ),
  fixtures: () => request<Fixture[]>("/lms/fixtures"),
  commandFixture: (id: string, level: number, mode: string, reason?: string) =>
    request<Fixture>(`/lms/fixtures/${id}/command`, {
      method: "POST",
      body: JSON.stringify({ level, mode, reason: reason ?? null }),
    }),
  lightFaults: () => request<Record<string, unknown>[]>("/lms/faults"),
  crowdGraph: () => request<CrowdGraph>("/crowd/graph"),
  crowdOutlook: (horizonS = 300) =>
    request<CrowdOutlook>(`/crowd/outlook?horizon_s=${horizonS}`),
  crowdForecast: (body: ReleaseRequest) =>
    request<CrowdForecast>("/crowd/forecast", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  gates: () => request<Gate[]>("/gates"),
  commandGate: (id: string, action: string, reason: string) =>
    request<Gate>(`/gates/${id}/command`, {
      method: "POST",
      body: JSON.stringify({ action, reason }),
    }),
};
