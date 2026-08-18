-- ═══════════════════════════════════════════════════════════════
-- NETRA-3 schema
-- PostgreSQL 16 + TimescaleDB. Runs once on first container boot.
-- ═══════════════════════════════════════════════════════════════

CREATE EXTENSION IF NOT EXISTS timescaledb;
CREATE EXTENSION IF NOT EXISTS "uuid-ossp";
CREATE EXTENSION IF NOT EXISTS citext;
CREATE EXTENSION IF NOT EXISTS postgis;

-- ── Enumerations ───────────────────────────────────────────────

CREATE TYPE event_kind AS ENUM (
    'crowd_density',
    'flow_anomaly',
    'counter_flow',
    'stampede_precursor',
    'loitering',
    'line_crossing',
    'zone_intrusion',
    'fallen_person',
    'abandoned_object',
    'face_match',
    'acoustic_scream',
    'acoustic_glass_break',
    'acoustic_impact',
    'tamper',
    'gate_denied',
    'gate_forced',
    'device_offline',
    'health_degraded'
);

CREATE TYPE severity AS ENUM ('info', 'low', 'medium', 'high', 'critical');

CREATE TYPE incident_state AS ENUM (
    'new', 'acknowledged', 'dispatched', 'resolved', 'false_positive'
);

CREATE TYPE device_kind AS ENUM (
    'camera', 'edge_node', 'mcu_node', 'light_fixture', 'gate', 'mic_array'
);

CREATE TYPE device_state AS ENUM ('online', 'degraded', 'offline', 'maintenance');

CREATE TYPE user_role AS ENUM ('viewer', 'operator', 'supervisor', 'admin');

CREATE TYPE lamp_mode AS ENUM ('auto', 'on', 'off', 'schedule', 'emergency');

-- ── Identity & access ──────────────────────────────────────────

CREATE TABLE users (
    id              UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    email           CITEXT UNIQUE NOT NULL,
    full_name       TEXT NOT NULL,
    password_hash   TEXT NOT NULL,
    role            user_role NOT NULL DEFAULT 'viewer',
    is_active       BOOLEAN NOT NULL DEFAULT TRUE,
    mfa_secret      TEXT,
    last_login_at   TIMESTAMPTZ,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE audit_log (
    id          BIGSERIAL PRIMARY KEY,
    at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    user_id     UUID REFERENCES users(id) ON DELETE SET NULL,
    action      TEXT NOT NULL,
    object_type TEXT,
    object_id   TEXT,
    detail      JSONB NOT NULL DEFAULT '{}'::jsonb,
    ip          INET
);
CREATE INDEX audit_log_at_idx ON audit_log (at DESC);
CREATE INDEX audit_log_user_idx ON audit_log (user_id, at DESC);

-- ── Site topology ──────────────────────────────────────────────

CREATE TABLE zones (
    id           SMALLSERIAL PRIMARY KEY,
    code         TEXT UNIQUE NOT NULL,          -- 'Z-CONCOURSE'
    name         TEXT NOT NULL,
    -- Metric floor area used to convert head count to persons/m².
    area_sqm     NUMERIC(8,2) NOT NULL CHECK (area_sqm > 0),
    -- Density thresholds in persons per square metre.
    density_warn NUMERIC(4,2) NOT NULL DEFAULT 2.50,
    density_crit NUMERIC(4,2) NOT NULL DEFAULT 4.00,
    geom         GEOMETRY(Polygon, 4326),
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE devices (
    id           TEXT PRIMARY KEY,              -- 'CAM-01', 'MCU-01'
    kind         device_kind NOT NULL,
    name         TEXT NOT NULL,
    zone_id      SMALLINT REFERENCES zones(id) ON DELETE SET NULL,
    ip_address   INET,
    mac_address  MACADDR,
    model        TEXT,
    firmware     TEXT,
    state        device_state NOT NULL DEFAULT 'offline',
    last_seen_at TIMESTAMPTZ,
    location     GEOMETRY(Point, 4326),
    config       JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX devices_zone_idx ON devices (zone_id);
CREATE INDEX devices_state_idx ON devices (state);

-- Per-camera calibration: homography to ground plane, tripwires, masks.
CREATE TABLE camera_calibration (
    device_id     TEXT PRIMARY KEY REFERENCES devices(id) ON DELETE CASCADE,
    -- Row-major 3x3 image→ground homography.
    homography    NUMERIC[9],
    -- Pixels per metre at the reference plane, for sanity checks.
    px_per_metre  NUMERIC(8,3),
    tripwires     JSONB NOT NULL DEFAULT '[]'::jsonb,
    restricted    JSONB NOT NULL DEFAULT '[]'::jsonb,
    privacy_mask  JSONB NOT NULL DEFAULT '[]'::jsonb,
    calibrated_at TIMESTAMPTZ,
    calibrated_by UUID REFERENCES users(id) ON DELETE SET NULL
);

-- ── Events (hypertable) ────────────────────────────────────────

CREATE TABLE events (
    id          UUID NOT NULL DEFAULT uuid_generate_v4(),
    at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    kind        event_kind NOT NULL,
    severity    severity NOT NULL DEFAULT 'info',
    device_id   TEXT REFERENCES devices(id) ON DELETE SET NULL,
    zone_id     SMALLINT REFERENCES zones(id) ON DELETE SET NULL,
    -- Detector confidence, 0..1.
    confidence  REAL CHECK (confidence >= 0 AND confidence <= 1),
    track_id    INTEGER,
    -- Freeform detector payload: bbox, density value, bearing, flow vector.
    payload     JSONB NOT NULL DEFAULT '{}'::jsonb,
    snapshot_key TEXT,
    clip_key     TEXT,
    incident_id  UUID,
    PRIMARY KEY (id, at)
);

SELECT create_hypertable('events', 'at', chunk_time_interval => INTERVAL '1 day');

CREATE INDEX events_kind_at_idx     ON events (kind, at DESC);
CREATE INDEX events_zone_at_idx     ON events (zone_id, at DESC);
CREATE INDEX events_device_at_idx   ON events (device_id, at DESC);
CREATE INDEX events_severity_at_idx ON events (severity, at DESC)
    WHERE severity IN ('high', 'critical');
CREATE INDEX events_incident_idx    ON events (incident_id) WHERE incident_id IS NOT NULL;
CREATE INDEX events_payload_gin     ON events USING GIN (payload);

-- ── Incidents (operator-facing correlation of events) ──────────

CREATE TABLE incidents (
    id            UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    opened_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    closed_at     TIMESTAMPTZ,
    kind          event_kind NOT NULL,
    severity      severity NOT NULL,
    state         incident_state NOT NULL DEFAULT 'new',
    zone_id       SMALLINT REFERENCES zones(id) ON DELETE SET NULL,
    title         TEXT NOT NULL,
    summary       TEXT,
    -- Standard operating procedure surfaced to the operator.
    sop_key       TEXT,
    assigned_to   UUID REFERENCES users(id) ON DELETE SET NULL,
    acknowledged_at TIMESTAMPTZ,
    acknowledged_by UUID REFERENCES users(id) ON DELETE SET NULL,
    resolution    TEXT,
    event_count   INTEGER NOT NULL DEFAULT 0,
    CONSTRAINT closed_needs_time CHECK (
        (state IN ('resolved','false_positive')) = (closed_at IS NOT NULL)
    )
);
CREATE INDEX incidents_state_idx  ON incidents (state, opened_at DESC);
CREATE INDEX incidents_zone_idx   ON incidents (zone_id, opened_at DESC);

ALTER TABLE events
    ADD CONSTRAINT events_incident_fk
    FOREIGN KEY (incident_id) REFERENCES incidents(id) ON DELETE SET NULL;

-- ── Crowd metrics rollup (hypertable) ──────────────────────────

CREATE TABLE zone_metrics (
    at            TIMESTAMPTZ NOT NULL DEFAULT now(),
    zone_id       SMALLINT NOT NULL REFERENCES zones(id) ON DELETE CASCADE,
    head_count    INTEGER NOT NULL DEFAULT 0,
    density       NUMERIC(6,3) NOT NULL DEFAULT 0,   -- persons / m²
    flow_in       INTEGER NOT NULL DEFAULT 0,
    flow_out      INTEGER NOT NULL DEFAULT 0,
    -- Mean speed of tracked persons, m/s. A collapse toward zero while
    -- density climbs is the stampede precursor signal.
    mean_speed    NUMERIC(5,2),
    flow_bearing  SMALLINT CHECK (flow_bearing BETWEEN 0 AND 359),
    PRIMARY KEY (zone_id, at)
);

SELECT create_hypertable('zone_metrics', 'at', chunk_time_interval => INTERVAL '1 day');

-- One-minute rollup for dashboards; raw rows arrive ~1 Hz.
CREATE MATERIALIZED VIEW zone_metrics_1m
WITH (timescaledb.continuous) AS
SELECT
    time_bucket(INTERVAL '1 minute', at) AS bucket,
    zone_id,
    AVG(head_count)::NUMERIC(8,2) AS avg_heads,
    MAX(head_count)               AS peak_heads,
    AVG(density)::NUMERIC(6,3)    AS avg_density,
    MAX(density)                  AS peak_density,
    SUM(flow_in)                  AS flow_in,
    SUM(flow_out)                 AS flow_out,
    AVG(mean_speed)::NUMERIC(5,2) AS avg_speed
FROM zone_metrics
GROUP BY bucket, zone_id
WITH NO DATA;

SELECT add_continuous_aggregate_policy('zone_metrics_1m',
    start_offset => INTERVAL '3 hours',
    end_offset   => INTERVAL '1 minute',
    schedule_interval => INTERVAL '1 minute');

-- ── Face Recognition (FRS) ─────────────────────────────────────
-- Embeddings live in Qdrant. Postgres holds identity + provenance so
-- the vector store can be rebuilt and so every match is auditable.

CREATE TABLE face_subjects (
    id            UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    display_name  TEXT NOT NULL,
    -- 'watchlist' subjects raise alarms; 'staff' subjects open gates.
    category      TEXT NOT NULL CHECK (category IN ('staff','watchlist','visitor','vip')),
    external_ref  TEXT,
    -- Legal basis for holding this biometric record (DPDP Act).
    consent_ref   TEXT,
    consent_expires_at TIMESTAMPTZ,
    is_active     BOOLEAN NOT NULL DEFAULT TRUE,
    enrolled_by   UUID REFERENCES users(id) ON DELETE SET NULL,
    enrolled_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    notes         TEXT
);
CREATE INDEX face_subjects_category_idx ON face_subjects (category) WHERE is_active;

CREATE TABLE face_templates (
    id          UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    subject_id  UUID NOT NULL REFERENCES face_subjects(id) ON DELETE CASCADE,
    -- Point id in the Qdrant collection.
    vector_id   UUID NOT NULL UNIQUE,
    model       TEXT NOT NULL DEFAULT 'arcface-r100',
    quality     REAL,
    image_key   TEXT,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX face_templates_subject_idx ON face_templates (subject_id);

CREATE TABLE face_matches (
    id          UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    subject_id  UUID REFERENCES face_subjects(id) ON DELETE SET NULL,
    device_id   TEXT REFERENCES devices(id) ON DELETE SET NULL,
    -- Cosine distance; lower is a closer match.
    distance    REAL NOT NULL,
    matched     BOOLEAN NOT NULL,
    snapshot_key TEXT,
    gate_opened BOOLEAN NOT NULL DEFAULT FALSE,
    reviewed_by UUID REFERENCES users(id) ON DELETE SET NULL,
    review_verdict TEXT CHECK (review_verdict IN ('confirmed','rejected','unsure'))
);
CREATE INDEX face_matches_at_idx      ON face_matches (at DESC);
CREATE INDEX face_matches_subject_idx ON face_matches (subject_id, at DESC);

-- ── Light Management System (LMS) ──────────────────────────────

CREATE TABLE light_fixtures (
    id            TEXT PRIMARY KEY,             -- 'LT-01'
    name          TEXT NOT NULL,
    zone_id       SMALLINT REFERENCES zones(id) ON DELETE SET NULL,
    -- Which MCU drives it, and on which relay channel (1..4).
    controller_id TEXT REFERENCES devices(id) ON DELETE SET NULL,
    relay_channel SMALLINT CHECK (relay_channel BETWEEN 1 AND 4),
    dimmable      BOOLEAN NOT NULL DEFAULT FALSE,
    rated_watts   SMALLINT,
    mode          lamp_mode NOT NULL DEFAULT 'auto',
    -- Current commanded level, 0..100. 0 = off.
    level         SMALLINT NOT NULL DEFAULT 0 CHECK (level BETWEEN 0 AND 100),
    location      GEOMETRY(Point, 4326),
    last_command_at TIMESTAMPTZ,
    UNIQUE (controller_id, relay_channel)
);

CREATE TABLE light_schedules (
    id          SERIAL PRIMARY KEY,
    fixture_id  TEXT REFERENCES light_fixtures(id) ON DELETE CASCADE,
    zone_id     SMALLINT REFERENCES zones(id) ON DELETE CASCADE,
    -- Either a clock time or a solar offset, not both.
    on_at       TIME,
    off_at      TIME,
    solar_on    TEXT CHECK (solar_on IN ('sunset','sunset+30','sunset-30')),
    solar_off   TEXT CHECK (solar_off IN ('sunrise','sunrise+30','sunrise-30')),
    level       SMALLINT NOT NULL DEFAULT 100 CHECK (level BETWEEN 0 AND 100),
    days_mask   SMALLINT NOT NULL DEFAULT 127,  -- bit 0 = Monday
    enabled     BOOLEAN NOT NULL DEFAULT TRUE,
    CONSTRAINT one_target CHECK ((fixture_id IS NULL) <> (zone_id IS NULL))
);

CREATE TABLE light_telemetry (
    at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    fixture_id  TEXT NOT NULL REFERENCES light_fixtures(id) ON DELETE CASCADE,
    level       SMALLINT NOT NULL,
    -- Measured draw lets us spot a failed lamp: commanded on, ~0 W actual.
    watts       NUMERIC(7,2),
    voltage     NUMERIC(6,2),
    fault       BOOLEAN NOT NULL DEFAULT FALSE,
    PRIMARY KEY (fixture_id, at)
);
SELECT create_hypertable('light_telemetry', 'at', chunk_time_interval => INTERVAL '7 days');

-- ── Access control / turnstile gates ───────────────────────────

CREATE TABLE gates (
    id            TEXT PRIMARY KEY,             -- 'GATE-01'
    name          TEXT NOT NULL,
    zone_id       SMALLINT REFERENCES zones(id) ON DELETE SET NULL,
    controller_id TEXT REFERENCES devices(id) ON DELETE SET NULL,
    camera_id     TEXT REFERENCES devices(id) ON DELETE SET NULL,
    -- Fail-safe gates unlock on power loss (fire code); fail-secure lock.
    fail_mode     TEXT NOT NULL DEFAULT 'fail_safe'
                  CHECK (fail_mode IN ('fail_safe','fail_secure')),
    unlock_ms     INTEGER NOT NULL DEFAULT 3000,
    is_locked     BOOLEAN NOT NULL DEFAULT TRUE
);

CREATE TABLE gate_events (
    id          BIGSERIAL PRIMARY KEY,
    at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    gate_id     TEXT NOT NULL REFERENCES gates(id) ON DELETE CASCADE,
    subject_id  UUID REFERENCES face_subjects(id) ON DELETE SET NULL,
    decision    TEXT NOT NULL CHECK (decision IN ('granted','denied','forced','tailgate','manual')),
    reason      TEXT,
    match_id    UUID REFERENCES face_matches(id) ON DELETE SET NULL,
    operator_id UUID REFERENCES users(id) ON DELETE SET NULL
);
CREATE INDEX gate_events_at_idx ON gate_events (at DESC);
CREATE INDEX gate_events_gate_idx ON gate_events (gate_id, at DESC);

-- ── Acoustic node telemetry ────────────────────────────────────

CREATE TABLE acoustic_events (
    id          UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    device_id   TEXT REFERENCES devices(id) ON DELETE SET NULL,
    zone_id     SMALLINT REFERENCES zones(id) ON DELETE SET NULL,
    label       TEXT NOT NULL,                  -- scream, glass_break, impact
    confidence  REAL NOT NULL,
    spl_db      NUMERIC(5,1),
    -- Direction of arrival from GCC-PHAT, degrees clockwise from node north.
    bearing_deg SMALLINT CHECK (bearing_deg BETWEEN 0 AND 359),
    audio_key   TEXT
);
CREATE INDEX acoustic_events_at_idx ON acoustic_events (at DESC);

-- ── Device health (hypertable) ─────────────────────────────────

CREATE TABLE device_health (
    at           TIMESTAMPTZ NOT NULL DEFAULT now(),
    device_id    TEXT NOT NULL REFERENCES devices(id) ON DELETE CASCADE,
    cpu_pct      REAL,
    mem_pct      REAL,
    gpu_pct      REAL,
    temp_c       REAL,
    disk_pct     REAL,
    uptime_s     BIGINT,
    fps          REAL,
    -- Frames the pipeline had to drop to keep up. Non-zero means overload.
    dropped_frames INTEGER,
    rssi_dbm     SMALLINT,
    extra        JSONB NOT NULL DEFAULT '{}'::jsonb,
    PRIMARY KEY (device_id, at)
);
SELECT create_hypertable('device_health', 'at', chunk_time_interval => INTERVAL '1 day');

-- ── Agent base bookkeeping ─────────────────────────────────────

CREATE TABLE agent_runs (
    id          UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    agent       TEXT NOT NULL,
    started_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at TIMESTAMPTZ,
    status      TEXT NOT NULL DEFAULT 'running'
                CHECK (status IN ('running','ok','warn','error')),
    findings    JSONB NOT NULL DEFAULT '[]'::jsonb,
    actions     JSONB NOT NULL DEFAULT '[]'::jsonb,
    tokens_used INTEGER,
    model       TEXT,
    error       TEXT
);
CREATE INDEX agent_runs_agent_idx ON agent_runs (agent, started_at DESC);

-- ── Retention ──────────────────────────────────────────────────
-- Raw 1 Hz metrics compress after a week and drop after 90 days; the
-- 1-minute rollup is what dashboards read beyond that.

SELECT add_retention_policy('device_health',  INTERVAL '30 days');
SELECT add_retention_policy('zone_metrics',   INTERVAL '90 days');
SELECT add_retention_policy('light_telemetry',INTERVAL '180 days');

ALTER TABLE events SET (timescaledb.compress, timescaledb.compress_segmentby = 'zone_id');
SELECT add_compression_policy('events', INTERVAL '7 days');

-- ── Trigger: keep incident.event_count honest ──────────────────

CREATE OR REPLACE FUNCTION bump_incident_event_count() RETURNS TRIGGER AS $$
BEGIN
    IF NEW.incident_id IS NOT NULL THEN
        UPDATE incidents
           SET event_count = event_count + 1
         WHERE id = NEW.incident_id;
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER events_bump_incident
    AFTER INSERT ON events
    FOR EACH ROW EXECUTE FUNCTION bump_incident_event_count();

-- ── Recorded-video analysis ────────────────────────────────────
--
-- A job queue for offline stampede analysis of uploaded footage. Deliberately
-- a table rather than a broker topic: an analysis takes minutes, the operator
-- expects to close the tab and come back, and the result is evidence that has
-- to outlive the session that requested it.
--
-- Not a hypertable — these are a handful of rows per day, not telemetry.

CREATE TYPE analysis_state AS ENUM ('queued','running','done','failed');

CREATE TABLE analysis_jobs (
    id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    started_at    TIMESTAMPTZ,
    finished_at   TIMESTAMPTZ,
    state         analysis_state NOT NULL DEFAULT 'queued',
    filename      TEXT NOT NULL,
    object_key    TEXT NOT NULL,
    size_bytes    BIGINT NOT NULL,
    -- Operator-supplied scene scale. NULL means the density rules cannot run,
    -- which the report states rather than guessing a number.
    area_sqm      NUMERIC(9,2),
    homography    NUMERIC[],
    progress      NUMERIC(4,3) NOT NULL DEFAULT 0,
    -- Verdict is denormalised out of `report` so the queue can be listed and
    -- sorted without deserialising every report.
    verdict       TEXT,
    confidence    NUMERIC(4,3),
    report        JSONB,
    error         TEXT,
    requested_by  UUID REFERENCES users(id) ON DELETE SET NULL
);

CREATE INDEX analysis_jobs_state_idx ON analysis_jobs (state, created_at);
CREATE INDEX analysis_jobs_created_idx ON analysis_jobs (created_at DESC);

-- ── Capacity topology ──────────────────────────────────────────
--
-- The site as a graph of capacity nodes and metered routes, which is what
-- backend/app/services/crowdgraph.py reasons over. Separate from the camera
-- layout on purpose: a zone is a piece of floor with an area and a safe
-- density, and it may be watched by one camera, four, or none.

ALTER TABLE zones
    ADD COLUMN IF NOT EXISTS usable_area_sqm NUMERIC(9,2),
    ADD COLUMN IF NOT EXISTS is_queuing      BOOLEAN NOT NULL DEFAULT false,
    ADD COLUMN IF NOT EXISTS max_density     NUMERIC(4,2) NOT NULL DEFAULT 4.00,
    ADD COLUMN IF NOT EXISTS is_egress       BOOLEAN NOT NULL DEFAULT false;

COMMENT ON COLUMN zones.is_egress IS
    'This row is a way OUT of the site — a fire exit, side passage or set of '
    'street doors — not a piece of floor within it. People who reach it have '
    'left: it never fills, never congests, never breaches, and needs no camera '
    'or metric. Its throughput comes from the width of the zone_links feeding '
    'it, so an exit is modelled by its door, not by a drain rate.';

COMMENT ON COLUMN zones.usable_area_sqm IS
    'Floor a person can actually stand on: gross area minus pillars, barriers '
    'and dead space against walls. NULL falls back to area_sqm, which flatters '
    'the capacity model.';
COMMENT ON COLUMN zones.max_density IS
    'Safety ceiling in persons/m2. Distinct from the physical jam density of '
    '5.4 — breaches are judged against this, the simulation is clamped at that.';

CREATE TABLE IF NOT EXISTS zone_links (
    id          SERIAL PRIMARY KEY,
    src_zone_id SMALLINT NOT NULL REFERENCES zones(id) ON DELETE CASCADE,
    dst_zone_id SMALLINT NOT NULL REFERENCES zones(id) ON DELETE CASCADE,
    name        TEXT,
    -- CLEAR width at the narrowest point. A 4 m corridor with a 1.2 m gate in
    -- it is a 1.2 m link: the gate is what meters the flow.
    width_m     NUMERIC(5,2) NOT NULL CHECK (width_m > 0),
    length_m    NUMERIC(6,2) NOT NULL CHECK (length_m > 0),
    CONSTRAINT no_self_link CHECK (src_zone_id <> dst_zone_id),
    UNIQUE (src_zone_id, dst_zone_id)
);

CREATE INDEX IF NOT EXISTS zone_links_src_idx ON zone_links (src_zone_id);

-- Whether these dimensions came off a survey or out of a seed file.
--
-- Defaults to false, which is the honest default: the shipped topology is
-- illustrative. The arithmetic on top of it is sound, and that is exactly what
-- makes an unsurveyed graph dangerous — /crowd/forecast will render "release at
-- most 256" from invented widths with no more hesitation than from measured
-- ones. Consumers surface this; see 18_Crowd_Capacity_Model.md §8.
ALTER TABLE zone_links
    ADD COLUMN IF NOT EXISTS surveyed    BOOLEAN NOT NULL DEFAULT false,
    ADD COLUMN IF NOT EXISTS surveyed_at DATE,
    ADD COLUMN IF NOT EXISTS surveyed_by TEXT;

ALTER TABLE zones
    ADD COLUMN IF NOT EXISTS area_surveyed BOOLEAN NOT NULL DEFAULT false;

COMMENT ON COLUMN zone_links.surveyed IS
    'TRUE only when width_m and length_m were physically measured on site. The '
    'clear width at the narrowest point decides where the bottleneck is, so an '
    'unsurveyed value invalidates every forecast downstream of it.';
COMMENT ON COLUMN zones.area_surveyed IS
    'TRUE only when usable_area_sqm was measured rather than estimated from '
    'gross area.';
