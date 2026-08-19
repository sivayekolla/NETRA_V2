"""Pydantic request/response models."""

from __future__ import annotations

import uuid
from datetime import datetime, time
from typing import Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    field_validator,
    model_validator,
)

Severity = Literal["info", "low", "medium", "high", "critical"]
IncidentState = Literal[
    "new", "acknowledged", "dispatched", "resolved", "false_positive"
]
Role = Literal["viewer", "operator", "supervisor", "admin"]


class ORM(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# â”€â”€ Auth â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8)


class TokenPair(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in: int


class RefreshRequest(BaseModel):
    """Body for POST /auth/refresh.

    A body, not a query parameter. Declared as a bare `str` argument the token
    became a query parameter, which put a credential valid for
    REFRESH_TOKEN_TTL_DAYS into every uvicorn access log line, any reverse
    proxy log in front of it, and the browser's history.
    """

    refresh_token: str


class UserOut(ORM):
    id: uuid.UUID
    email: str
    full_name: str
    role: Role
    is_active: bool
    last_login_at: datetime | None


class UserCreate(BaseModel):
    email: EmailStr
    full_name: str
    password: str = Field(min_length=12)
    role: Role = "viewer"


# â”€â”€ Topology â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

class ZoneOut(ORM):
    id: int
    code: str
    name: str
    area_sqm: float
    density_warn: float
    density_crit: float


class ZoneThresholdsIn(BaseModel):
    """Operator-adjustable crowd density thresholds for one zone.

    Bounded rather than free: a threshold of 0 would alarm on an empty floor
    and one above 12 p/mÂ² is past the density at which a crowd can physically
    stand, so either is a typo rather than an intent. The console's slider
    tracks these bounds.
    """

    density_warn: float = Field(gt=0.1, le=12.0)
    density_crit: float = Field(gt=0.1, le=12.0)

    @model_validator(mode="after")
    def crit_above_warn(self) -> ZoneThresholdsIn:
        # Inverted thresholds would classify a zone 'warning' at a density it
        # had already called 'critical' â€” zones_live() tests crit first, so the
        # warning band would silently never be reachable.
        if self.density_crit <= self.density_warn:
            raise ValueError("density_crit must be above density_warn")
        return self


class DeviceOut(ORM):
    id: str
    kind: str
    name: str
    zone_id: int | None
    model: str | None
    firmware: str | None
    state: str
    last_seen_at: datetime | None
    config: dict[str, Any]


class CameraCreate(BaseModel):
    """Manual camera inventory entry for USB, IP and RTSP sources."""

    id: str = Field(pattern=r"^CAM-[A-Za-z0-9_-]{1,32}$")
    name: str = Field(min_length=2, max_length=120)
    zone_id: int | None = None
    source_type: Literal["usb", "mjpeg", "snapshot", "rtsp"]
    source_url: str | None = Field(default=None, max_length=2048)
    camera_index: int | None = Field(default=None, ge=0, le=32)
    model: str | None = Field(default=None, max_length=120)

    @model_validator(mode="after")
    def source_matches_type(self) -> "CameraCreate":
        if self.source_type == "usb":
            if self.camera_index is None:
                raise ValueError("camera_index is required for a USB camera")
        elif not self.source_url or not self.source_url.startswith(("rtsp://", "http://", "https://")):
            raise ValueError("source_url must be a valid rtsp, http, or https URL")
        return self

class DeviceStreamIn(BaseModel):
    """Browser-viewable endpoints supplied by a local camera bridge."""

    mjpeg: str | None = None
    snapshot: str | None = None
    control: str | None = None

    @field_validator("mjpeg", "snapshot", "control")
    @classmethod
    def browser_url(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if not value.startswith(("http://", "https://")):
            raise ValueError("stream URLs must use http or https")
        return value


# â”€â”€ Events â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

class EventIn(BaseModel):
    """Payload the edge node publishes over MQTT or POSTs to /events."""

    kind: str
    severity: Severity = "info"
    device_id: str | None = None
    zone_id: int | None = None
    confidence: float | None = Field(default=None, ge=0, le=1)
    track_id: int | None = None
    payload: dict[str, Any] = Field(default_factory=dict)
    snapshot_key: str | None = None
    clip_key: str | None = None
    at: datetime | None = None


class EventOut(ORM):
    id: uuid.UUID
    at: datetime
    kind: str
    severity: Severity
    device_id: str | None
    zone_id: int | None
    confidence: float | None
    track_id: int | None
    payload: dict[str, Any]
    snapshot_key: str | None
    clip_key: str | None
    incident_id: uuid.UUID | None


# â”€â”€ Incidents â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

class IncidentOut(ORM):
    id: uuid.UUID
    opened_at: datetime
    closed_at: datetime | None
    kind: str
    severity: Severity
    state: IncidentState
    zone_id: int | None
    title: str
    summary: str | None
    sop_key: str | None
    assigned_to: uuid.UUID | None
    acknowledged_at: datetime | None
    resolution: str | None
    event_count: int


class IncidentAck(BaseModel):
    note: str | None = None


class IncidentResolve(BaseModel):
    resolution: str = Field(min_length=3)
    false_positive: bool = False


# â”€â”€ Metrics â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

class ZoneMetricIn(BaseModel):
    zone_id: int
    head_count: int = Field(ge=0)
    density: float = Field(ge=0)
    flow_in: int = 0
    flow_out: int = 0
    mean_speed: float | None = None
    flow_bearing: int | None = Field(default=None, ge=0, le=359)
    at: datetime | None = None


class ZoneMetricOut(ORM):
    at: datetime
    zone_id: int
    head_count: int
    density: float
    flow_in: int
    flow_out: int
    mean_speed: float | None
    flow_bearing: int | None


class ZoneLive(BaseModel):
    """Current state of a zone, as the ICCC console renders it."""

    zone_id: int
    code: str
    name: str
    head_count: int
    density: float
    density_warn: float
    density_crit: float
    status: Literal["normal", "warning", "critical", "stale"]
    mean_speed: float | None
    flow_in: int
    flow_out: int
    updated_at: datetime | None


# â”€â”€ FRS â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

class SubjectCreate(BaseModel):
    display_name: str = Field(min_length=1)
    category: Literal["staff", "watchlist", "visitor", "vip"]
    external_ref: str | None = None
    consent_ref: str | None = None
    consent_expires_at: datetime | None = None
    notes: str | None = None

    @field_validator("consent_ref")
    @classmethod
    def consent_required_for_non_watchlist(
        cls, v: str | None, info
    ) -> str | None:
        # Watchlist entries rest on a lawful-interest basis rather than
        # consent; everyone else needs a recorded consent reference.
        category = info.data.get("category")
        if category in {"staff", "visitor", "vip"} and not v:
            raise ValueError(
                f"consent_ref is required when enrolling a '{category}' subject"
            )
        return v


class SubjectOut(ORM):
    id: uuid.UUID
    display_name: str
    category: str
    external_ref: str | None
    consent_expires_at: datetime | None
    is_active: bool
    enrolled_at: datetime
    template_count: int = 0


class FaceMatchOut(ORM):
    id: uuid.UUID
    at: datetime
    subject_id: uuid.UUID | None
    subject_name: str | None = None
    device_id: str | None
    distance: float
    matched: bool
    snapshot_key: str | None
    gate_opened: bool


class FaceProbe(BaseModel):
    """A 512-d embedding produced by the edge FRS worker."""

    device_id: str
    embedding: list[float] = Field(min_length=128, max_length=1024)
    quality: float | None = None
    snapshot_key: str | None = None

    @field_validator("embedding")
    @classmethod
    def finite(cls, v: list[float]) -> list[float]:
        if any(x != x or x in (float("inf"), float("-inf")) for x in v):
            raise ValueError("embedding contains NaN or infinity")
        return v


# â”€â”€ LMS â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

class FixtureOut(ORM):
    id: str
    name: str
    zone_id: int | None
    controller_id: str | None
    relay_channel: int | None
    dimmable: bool
    rated_watts: int | None
    mode: str
    level: int
    last_command_at: datetime | None


class FixtureCommand(BaseModel):
    level: int = Field(ge=0, le=100)
    mode: Literal["auto", "on", "off", "schedule", "emergency"] = "on"
    reason: str | None = None


class ScheduleIn(BaseModel):
    fixture_id: str | None = None
    zone_id: int | None = None
    on_at: time | None = None
    off_at: time | None = None
    solar_on: Literal["sunset", "sunset+30", "sunset-30"] | None = None
    solar_off: Literal["sunrise", "sunrise+30", "sunrise-30"] | None = None
    level: int = Field(default=100, ge=0, le=100)
    days_mask: int = Field(default=127, ge=0, le=127)
    enabled: bool = True

    @field_validator("zone_id")
    @classmethod
    def exactly_one_target(cls, v: int | None, info) -> int | None:
        if (info.data.get("fixture_id") is None) == (v is None):
            raise ValueError("set exactly one of fixture_id or zone_id")
        return v


# â”€â”€ Gates â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

class GateOut(ORM):
    id: str
    name: str
    zone_id: int | None
    camera_id: str | None
    fail_mode: str
    unlock_ms: int
    is_locked: bool


class GateCommand(BaseModel):
    action: Literal["unlock", "lock", "hold_open"]
    reason: str = Field(min_length=3)
    duration_ms: int | None = Field(default=None, ge=500, le=600_000)


# â”€â”€ Acoustic & health â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

class AcousticIn(BaseModel):
    device_id: str
    label: str
    confidence: float = Field(ge=0, le=1)
    spl_db: float | None = None
    bearing_deg: int | None = Field(default=None, ge=0, le=359)
    audio_key: str | None = None
    at: datetime | None = None


class HealthIn(BaseModel):
    device_id: str
    cpu_pct: float | None = None
    mem_pct: float | None = None
    gpu_pct: float | None = None
    temp_c: float | None = None
    disk_pct: float | None = None
    uptime_s: int | None = None
    fps: float | None = None
    dropped_frames: int | None = None
    rssi_dbm: int | None = None
    extra: dict[str, Any] = Field(default_factory=dict)


class SystemHealth(BaseModel):
    status: Literal["ok", "degraded", "down"]
    site_id: str
    version: str
    database: bool
    mqtt: bool
    object_store: bool
    vector_store: bool
    devices_online: int
    devices_total: int
    open_incidents: int


# â”€â”€ Recorded-video analysis â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

class AnalysisOut(ORM):
    id: uuid.UUID
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    state: Literal["queued", "running", "done", "failed"]
    filename: str
    size_bytes: int
    area_sqm: float | None
    progress: float
    verdict: str | None
    confidence: float | None
    error: str | None


class AnalysisDetail(AnalysisOut):
    """The full report. Separate from AnalysisOut so listing the queue does
    not serialise a per-second sample series for every row."""

    report: dict[str, Any] | None


class AnalysisClaim(BaseModel):
    """What the worker sends back as it goes."""

    progress: float = Field(ge=0, le=1)


class AnalysisResult(BaseModel):
    state: Literal["done", "failed"]
    report: dict[str, Any] | None = None
    error: str | None = None

    @model_validator(mode="after")
    def result_matches_state(self) -> AnalysisResult:
        # A 'done' job with no report, or a 'failed' one with no reason, is a
        # row nobody can act on.
        if self.state == "done" and not self.report:
            raise ValueError("a completed analysis must carry a report")
        if self.state == "failed" and not self.error:
            raise ValueError("a failed analysis must carry an error")
        return self

class ClientCreate(BaseModel):
    organization: str = Field(min_length=2, max_length=160)
    contact_name: str = Field(min_length=2, max_length=120)
    email: EmailStr
    phone: str | None = Field(default=None, max_length=40)


class ClientRegisterOut(ORM):
    initial_password: str


class ClientOut(ORM):
    id: uuid.UUID
    organization: str
    contact_name: str
    email: str
    phone: str | None
    status: str
    created_at: datetime
class ClientLogin(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8)


class ClientToken(BaseModel):
    access_token: str
    expires_in: int


class ClientFeedOut(BaseModel):
    id: str
    name: str
    zone_id: int | None
    state: str
    mjpeg: str | None
    snapshot: str | None


class RecordingOut(BaseModel):
    id: str
    camera_id: str
    name: str
    created_at: datetime
    url: str
    size_bytes: int