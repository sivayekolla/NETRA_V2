"""SQLAlchemy ORM models.

These mirror db/init/01_schema.sql. The SQL file is the source of truth for
DDL (hypertables, continuous aggregates and retention policies can't be
expressed in the ORM); these classes exist so the API layer has typed access.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime, time

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    Numeric,
    SmallInteger,
    Text,
    Time,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import (
    ARRAY,
    ENUM,
    INET,
    JSONB,
    MACADDR,
    UUID,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base

# ── Enum types. create_type=False: the SQL migration already made them. ──

EventKind = ENUM(
    "crowd_density", "flow_anomaly", "counter_flow", "stampede_precursor",
    "loitering", "line_crossing", "zone_intrusion", "fallen_person",
    "abandoned_object", "face_match", "acoustic_scream",
    "acoustic_glass_break", "acoustic_impact", "tamper", "gate_denied",
    "gate_forced", "device_offline", "health_degraded",
    name="event_kind", create_type=False,
)
Severity = ENUM(
    "info", "low", "medium", "high", "critical",
    name="severity", create_type=False,
)
IncidentState = ENUM(
    "new", "acknowledged", "dispatched", "resolved", "false_positive",
    name="incident_state", create_type=False,
)
DeviceKind = ENUM(
    "camera", "edge_node", "mcu_node", "light_fixture", "gate", "mic_array",
    name="device_kind", create_type=False,
)
DeviceState = ENUM(
    "online", "degraded", "offline", "maintenance",
    name="device_state", create_type=False,
)
UserRole = ENUM(
    "viewer", "operator", "supervisor", "admin",
    name="user_role", create_type=False,
)
LampMode = ENUM(
    "auto", "on", "off", "schedule", "emergency",
    name="lamp_mode", create_type=False,
)
AnalysisState = ENUM(
    "queued", "running", "done", "failed",
    name="analysis_state", create_type=False,
)


def _uuid_pk() -> Mapped[uuid.UUID]:
    return mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )


# ── Identity ───────────────────────────────────────────────────

class User(Base):
    __tablename__ = "users"

    id: Mapped[uuid.UUID] = _uuid_pk()
    email: Mapped[str] = mapped_column(Text, unique=True, nullable=False)
    full_name: Mapped[str] = mapped_column(Text, nullable=False)
    password_hash: Mapped[str] = mapped_column(Text, nullable=False)
    role: Mapped[str] = mapped_column(UserRole, nullable=False, default="viewer")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    mfa_secret: Mapped[str | None] = mapped_column(Text)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class Client(Base):
    __tablename__ = "clients"

    id: Mapped[uuid.UUID] = _uuid_pk()
    organization: Mapped[str] = mapped_column(Text, nullable=False)
    contact_name: Mapped[str] = mapped_column(Text, nullable=False)
    email: Mapped[str] = mapped_column(Text, unique=True, nullable=False)
    phone: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, nullable=False, default="active")
    password_hash: Mapped[str] = mapped_column(Text, nullable=False)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

class AuditLog(Base):
    __tablename__ = "audit_log"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    action: Mapped[str] = mapped_column(Text, nullable=False)
    object_type: Mapped[str | None] = mapped_column(Text)
    object_id: Mapped[str | None] = mapped_column(Text)
    detail: Mapped[dict] = mapped_column(JSONB, default=dict)
    ip: Mapped[str | None] = mapped_column(INET)


# ── Topology ───────────────────────────────────────────────────

class Zone(Base):
    __tablename__ = "zones"

    id: Mapped[int] = mapped_column(SmallInteger, primary_key=True)
    code: Mapped[str] = mapped_column(Text, unique=True, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    area_sqm: Mapped[float] = mapped_column(Numeric(8, 2), nullable=False)
    density_warn: Mapped[float] = mapped_column(Numeric(4, 2), default=2.50)
    density_crit: Mapped[float] = mapped_column(Numeric(4, 2), default=4.00)
    # Capacity-model columns. NULL usable area falls back to area_sqm, which
    # flatters the model — /crowd/outlook says so when it happens.
    usable_area_sqm: Mapped[float | None] = mapped_column(Numeric(9, 2))
    is_queuing: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    max_density: Mapped[float] = mapped_column(
        Numeric(4, 2), nullable=False, default=4.00
    )
    # A way out of the site rather than a piece of it. Needs no camera, so it is
    # exempt from the metric-freshness check the other zones are held to.
    is_egress: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    # False means usable_area_sqm was estimated, not measured.
    area_surveyed: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    devices: Mapped[list[Device]] = relationship(back_populates="zone")


class ZoneLink(Base):
    """A directed route between two zones, as the capacity graph sees it.

    Deliberately not a `relationship` on Zone: two foreign keys into the same
    table need explicit disambiguation, and nothing in the API wants to walk
    the graph through the ORM — `crowdgraph.CrowdGraph` builds its own
    adjacency from a flat SELECT.
    """

    __tablename__ = "zone_links"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    src_zone_id: Mapped[int] = mapped_column(
        SmallInteger, ForeignKey("zones.id", ondelete="CASCADE"), nullable=False
    )
    dst_zone_id: Mapped[int] = mapped_column(
        SmallInteger, ForeignKey("zones.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str | None] = mapped_column(Text)
    # CLEAR width at the narrowest point, not the corridor's nominal width.
    width_m: Mapped[float] = mapped_column(Numeric(5, 2), nullable=False)
    length_m: Mapped[float] = mapped_column(Numeric(6, 2), nullable=False)
    # False means these dimensions came from a seed file, not a tape measure.
    surveyed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    surveyed_at: Mapped[date | None] = mapped_column(Date)
    surveyed_by: Mapped[str | None] = mapped_column(Text)

    __table_args__ = (
        CheckConstraint("src_zone_id <> dst_zone_id", name="no_self_link"),
        UniqueConstraint("src_zone_id", "dst_zone_id"),
    )


class Device(Base):
    __tablename__ = "devices"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    kind: Mapped[str] = mapped_column(DeviceKind, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    zone_id: Mapped[int | None] = mapped_column(
        SmallInteger, ForeignKey("zones.id", ondelete="SET NULL")
    )
    ip_address: Mapped[str | None] = mapped_column(INET)
    mac_address: Mapped[str | None] = mapped_column(MACADDR)
    model: Mapped[str | None] = mapped_column(Text)
    firmware: Mapped[str | None] = mapped_column(Text)
    state: Mapped[str] = mapped_column(DeviceState, default="offline")
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    config: Mapped[dict] = mapped_column(JSONB, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    zone: Mapped[Zone | None] = relationship(back_populates="devices")


class CameraCalibration(Base):
    __tablename__ = "camera_calibration"

    device_id: Mapped[str] = mapped_column(
        Text, ForeignKey("devices.id", ondelete="CASCADE"), primary_key=True
    )
    # Row-major 3x3 image→ground homography.
    homography: Mapped[list[float] | None] = mapped_column(ARRAY(Numeric))
    px_per_metre: Mapped[float | None] = mapped_column(Numeric(8, 3))
    tripwires: Mapped[list] = mapped_column(JSONB, default=list)
    restricted: Mapped[list] = mapped_column(JSONB, default=list)
    privacy_mask: Mapped[list] = mapped_column(JSONB, default=list)
    calibrated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    calibrated_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )


# ── Events & incidents ─────────────────────────────────────────

class Event(Base):
    __tablename__ = "events"

    # Composite PK matches the hypertable partitioning key.
    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), primary_key=True, server_default=func.now()
    )
    kind: Mapped[str] = mapped_column(EventKind, nullable=False)
    severity: Mapped[str] = mapped_column(Severity, default="info")
    device_id: Mapped[str | None] = mapped_column(
        Text, ForeignKey("devices.id", ondelete="SET NULL")
    )
    zone_id: Mapped[int | None] = mapped_column(
        SmallInteger, ForeignKey("zones.id", ondelete="SET NULL")
    )
    confidence: Mapped[float | None] = mapped_column(Float)
    track_id: Mapped[int | None] = mapped_column(Integer)
    payload: Mapped[dict] = mapped_column(JSONB, default=dict)
    snapshot_key: Mapped[str | None] = mapped_column(Text)
    clip_key: Mapped[str | None] = mapped_column(Text)
    incident_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("incidents.id", ondelete="SET NULL")
    )


class Incident(Base):
    __tablename__ = "incidents"

    id: Mapped[uuid.UUID] = _uuid_pk()
    opened_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    kind: Mapped[str] = mapped_column(EventKind, nullable=False)
    severity: Mapped[str] = mapped_column(Severity, nullable=False)
    state: Mapped[str] = mapped_column(IncidentState, default="new")
    zone_id: Mapped[int | None] = mapped_column(
        SmallInteger, ForeignKey("zones.id", ondelete="SET NULL")
    )
    title: Mapped[str] = mapped_column(Text, nullable=False)
    summary: Mapped[str | None] = mapped_column(Text)
    sop_key: Mapped[str | None] = mapped_column(Text)
    assigned_to: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    acknowledged_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    resolution: Mapped[str | None] = mapped_column(Text)
    event_count: Mapped[int] = mapped_column(Integer, default=0)


class ZoneMetric(Base):
    __tablename__ = "zone_metrics"

    zone_id: Mapped[int] = mapped_column(
        SmallInteger, ForeignKey("zones.id", ondelete="CASCADE"), primary_key=True
    )
    at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), primary_key=True, server_default=func.now()
    )
    head_count: Mapped[int] = mapped_column(Integer, default=0)
    density: Mapped[float] = mapped_column(Numeric(6, 3), default=0)
    flow_in: Mapped[int] = mapped_column(Integer, default=0)
    flow_out: Mapped[int] = mapped_column(Integer, default=0)
    mean_speed: Mapped[float | None] = mapped_column(Numeric(5, 2))
    flow_bearing: Mapped[int | None] = mapped_column(SmallInteger)


# ── FRS ────────────────────────────────────────────────────────

class FaceSubject(Base):
    __tablename__ = "face_subjects"

    id: Mapped[uuid.UUID] = _uuid_pk()
    display_name: Mapped[str] = mapped_column(Text, nullable=False)
    category: Mapped[str] = mapped_column(Text, nullable=False)
    external_ref: Mapped[str | None] = mapped_column(Text)
    consent_ref: Mapped[str | None] = mapped_column(Text)
    consent_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    enrolled_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    enrolled_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    notes: Mapped[str | None] = mapped_column(Text)

    templates: Mapped[list[FaceTemplate]] = relationship(
        back_populates="subject", cascade="all, delete-orphan"
    )


class FaceTemplate(Base):
    __tablename__ = "face_templates"

    id: Mapped[uuid.UUID] = _uuid_pk()
    subject_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("face_subjects.id", ondelete="CASCADE")
    )
    vector_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), unique=True, nullable=False
    )
    model: Mapped[str] = mapped_column(Text, default="arcface-r100")
    quality: Mapped[float | None] = mapped_column(Float)
    image_key: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    subject: Mapped[FaceSubject] = relationship(back_populates="templates")


class FaceMatch(Base):
    __tablename__ = "face_matches"

    id: Mapped[uuid.UUID] = _uuid_pk()
    at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    subject_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("face_subjects.id", ondelete="SET NULL")
    )
    device_id: Mapped[str | None] = mapped_column(
        Text, ForeignKey("devices.id", ondelete="SET NULL")
    )
    distance: Mapped[float] = mapped_column(Float, nullable=False)
    matched: Mapped[bool] = mapped_column(Boolean, nullable=False)
    snapshot_key: Mapped[str | None] = mapped_column(Text)
    gate_opened: Mapped[bool] = mapped_column(Boolean, default=False)
    reviewed_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    review_verdict: Mapped[str | None] = mapped_column(Text)


# ── LMS ────────────────────────────────────────────────────────

class LightFixture(Base):
    __tablename__ = "light_fixtures"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    zone_id: Mapped[int | None] = mapped_column(
        SmallInteger, ForeignKey("zones.id", ondelete="SET NULL")
    )
    controller_id: Mapped[str | None] = mapped_column(
        Text, ForeignKey("devices.id", ondelete="SET NULL")
    )
    relay_channel: Mapped[int | None] = mapped_column(SmallInteger)
    dimmable: Mapped[bool] = mapped_column(Boolean, default=False)
    rated_watts: Mapped[int | None] = mapped_column(SmallInteger)
    mode: Mapped[str] = mapped_column(LampMode, default="auto")
    level: Mapped[int] = mapped_column(SmallInteger, default=0)
    last_command_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        UniqueConstraint("controller_id", "relay_channel"),
        CheckConstraint("level BETWEEN 0 AND 100"),
    )


class LightSchedule(Base):
    __tablename__ = "light_schedules"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    fixture_id: Mapped[str | None] = mapped_column(
        Text, ForeignKey("light_fixtures.id", ondelete="CASCADE")
    )
    zone_id: Mapped[int | None] = mapped_column(
        SmallInteger, ForeignKey("zones.id", ondelete="CASCADE")
    )
    on_at: Mapped[time | None] = mapped_column(Time)
    off_at: Mapped[time | None] = mapped_column(Time)
    solar_on: Mapped[str | None] = mapped_column(Text)
    solar_off: Mapped[str | None] = mapped_column(Text)
    level: Mapped[int] = mapped_column(SmallInteger, default=100)
    # Bit 0 = Monday .. bit 6 = Sunday. 127 = every day.
    days_mask: Mapped[int] = mapped_column(SmallInteger, default=127)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)


class LightTelemetry(Base):
    __tablename__ = "light_telemetry"

    fixture_id: Mapped[str] = mapped_column(
        Text, ForeignKey("light_fixtures.id", ondelete="CASCADE"), primary_key=True
    )
    at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), primary_key=True, server_default=func.now()
    )
    level: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    watts: Mapped[float | None] = mapped_column(Numeric(7, 2))
    voltage: Mapped[float | None] = mapped_column(Numeric(6, 2))
    fault: Mapped[bool] = mapped_column(Boolean, default=False)


# ── Access control ─────────────────────────────────────────────

class Gate(Base):
    __tablename__ = "gates"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    zone_id: Mapped[int | None] = mapped_column(
        SmallInteger, ForeignKey("zones.id", ondelete="SET NULL")
    )
    controller_id: Mapped[str | None] = mapped_column(
        Text, ForeignKey("devices.id", ondelete="SET NULL")
    )
    camera_id: Mapped[str | None] = mapped_column(
        Text, ForeignKey("devices.id", ondelete="SET NULL")
    )
    fail_mode: Mapped[str] = mapped_column(Text, default="fail_safe")
    unlock_ms: Mapped[int] = mapped_column(Integer, default=3000)
    is_locked: Mapped[bool] = mapped_column(Boolean, default=True)


class GateEvent(Base):
    __tablename__ = "gate_events"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    gate_id: Mapped[str] = mapped_column(
        Text, ForeignKey("gates.id", ondelete="CASCADE"), nullable=False
    )
    subject_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("face_subjects.id", ondelete="SET NULL")
    )
    decision: Mapped[str] = mapped_column(Text, nullable=False)
    reason: Mapped[str | None] = mapped_column(Text)
    match_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("face_matches.id", ondelete="SET NULL")
    )
    operator_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )


# ── Acoustic & health ──────────────────────────────────────────

class AcousticEvent(Base):
    __tablename__ = "acoustic_events"

    id: Mapped[uuid.UUID] = _uuid_pk()
    at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    device_id: Mapped[str | None] = mapped_column(
        Text, ForeignKey("devices.id", ondelete="SET NULL")
    )
    zone_id: Mapped[int | None] = mapped_column(
        SmallInteger, ForeignKey("zones.id", ondelete="SET NULL")
    )
    label: Mapped[str] = mapped_column(Text, nullable=False)
    confidence: Mapped[float] = mapped_column(Float, nullable=False)
    spl_db: Mapped[float | None] = mapped_column(Numeric(5, 1))
    bearing_deg: Mapped[int | None] = mapped_column(SmallInteger)
    audio_key: Mapped[str | None] = mapped_column(Text)


class DeviceHealth(Base):
    __tablename__ = "device_health"

    device_id: Mapped[str] = mapped_column(
        Text, ForeignKey("devices.id", ondelete="CASCADE"), primary_key=True
    )
    at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), primary_key=True, server_default=func.now()
    )
    cpu_pct: Mapped[float | None] = mapped_column(Float)
    mem_pct: Mapped[float | None] = mapped_column(Float)
    gpu_pct: Mapped[float | None] = mapped_column(Float)
    temp_c: Mapped[float | None] = mapped_column(Float)
    disk_pct: Mapped[float | None] = mapped_column(Float)
    uptime_s: Mapped[int | None] = mapped_column(BigInteger)
    fps: Mapped[float | None] = mapped_column(Float)
    dropped_frames: Mapped[int | None] = mapped_column(Integer)
    rssi_dbm: Mapped[int | None] = mapped_column(SmallInteger)
    extra: Mapped[dict] = mapped_column(JSONB, default=dict)


class AgentRun(Base):
    __tablename__ = "agent_runs"

    id: Mapped[uuid.UUID] = _uuid_pk()
    agent: Mapped[str] = mapped_column(Text, nullable=False)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(Text, default="running")
    findings: Mapped[list] = mapped_column(JSONB, default=list)
    actions: Mapped[list] = mapped_column(JSONB, default=list)
    tokens_used: Mapped[int | None] = mapped_column(Integer)
    model: Mapped[str | None] = mapped_column(Text)
    error: Mapped[str | None] = mapped_column(Text)


class AnalysisJob(Base):
    """An offline stampede analysis of an uploaded recording.

    A table rather than a broker message: the analysis takes minutes, the
    operator expects to close the tab and come back, and the verdict is
    evidence that outlives the session that asked for it.

    `verdict` and `confidence` are denormalised out of `report` so the queue
    can be listed and sorted without deserialising every report.
    """

    __tablename__ = "analysis_jobs"

    id: Mapped[uuid.UUID] = _uuid_pk()
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    state: Mapped[str] = mapped_column(AnalysisState, default="queued")

    filename: Mapped[str] = mapped_column(Text, nullable=False)
    object_key: Mapped[str] = mapped_column(Text, nullable=False)
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)

    # NULL means no scene scale was supplied, so persons/m² is unknowable and
    # the density rules cannot run. The report says so rather than guessing.
    area_sqm: Mapped[float | None] = mapped_column(Numeric(9, 2))
    homography: Mapped[list[float] | None] = mapped_column(ARRAY(Numeric))

    progress: Mapped[float] = mapped_column(Numeric(4, 3), default=0)
    verdict: Mapped[str | None] = mapped_column(Text)
    confidence: Mapped[float | None] = mapped_column(Numeric(4, 3))
    report: Mapped[dict | None] = mapped_column(JSONB)
    error: Mapped[str | None] = mapped_column(Text)

    requested_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
