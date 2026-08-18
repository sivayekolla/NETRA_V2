-- ═══════════════════════════════════════════════════════════════
-- NETRA-3 seed: the 3-camera reference site.
-- Idempotent — safe to re-run.
-- ═══════════════════════════════════════════════════════════════

INSERT INTO zones (code, name, area_sqm, density_warn, density_crit) VALUES
    ('Z-ENTRY',     'Entry Corridor',   48.00, 2.00, 3.50),
    ('Z-CONCOURSE', 'Main Concourse',  180.00, 2.50, 4.00),
    ('Z-GATE',      'Access Gate',      22.00, 1.50, 3.00)
ON CONFLICT (code) DO NOTHING;

-- ── Devices ────────────────────────────────────────────────────

-- Camera config carries three kinds of URL, because they serve different
-- consumers and only one of them is the browser:
--
--   rtsp      what the edge node opens (pipeline.py → cv2.VideoCapture)
--   mjpeg     a multipart/x-mixed-replace stream the console can put in an
--             <img> with no player, no plugin and no transcode. ESP32-CAM
--             serves this natively, which is why the NETRA-Nano build in
--             docs/17 uses it; most ONVIF cameras also expose one.
--   snapshot  a single JPEG. The console refreshes it on a timer when no
--             mjpeg URL exists — a 1 fps fallback, labelled as such rather
--             than passed off as live video.
--
-- The mjpeg/snapshot paths below are VENDOR-SPECIFIC and differ between
-- models and even firmware revisions. Confirm each against its camera's own
-- documentation before an install; a wrong path fails as a broken image, and
-- the console says so explicitly rather than showing a blank tile.
INSERT INTO devices (id, kind, name, zone_id, model, config) VALUES
    ('CAM-01', 'camera',
     'Entry Corridor — flow',
     (SELECT id FROM zones WHERE code = 'Z-ENTRY'),
     'CP PLUS CP-UNC-TA41L3C-VMDS 4MP bullet',
     '{"role":"flow","rtsp":"rtsp://192.168.10.11:554/stream1","fps":15,"resolution":"2560x1440","mjpeg":"http://192.168.10.11/cgi-bin/mjpg/video.cgi?channel=1&subtype=1","snapshot":"http://192.168.10.11/cgi-bin/snapshot.cgi?channel=1"}'),

    ('CAM-02', 'camera',
     'Main Concourse — overhead density',
     (SELECT id FROM zones WHERE code = 'Z-CONCOURSE'),
     'CP PLUS CP-UNC-VA41ZL4C 4MP dome',
     '{"role":"density","rtsp":"rtsp://192.168.10.12:554/stream1","fps":10,"resolution":"2560x1440","mjpeg":"http://192.168.10.12/cgi-bin/mjpg/video.cgi?channel=1&subtype=1","snapshot":"http://192.168.10.12/cgi-bin/snapshot.cgi?channel=1"}'),

    ('CAM-03', 'camera',
     'Access Gate — face recognition',
     (SELECT id FROM zones WHERE code = 'Z-GATE'),
     'Matrix SATATYA MIBR20FL28CWS 2MP',
     '{"role":"frs","rtsp":"rtsp://192.168.10.13:554/stream1","fps":20,"resolution":"1920x1080","mjpeg":"http://192.168.10.13/mjpeg/stream1","snapshot":"http://192.168.10.13/cgi-bin/snapshot.cgi"}'),

    ('EDGE-01', 'edge_node',
     'Zone edge inference node',
     (SELECT id FROM zones WHERE code = 'Z-CONCOURSE'),
     'Jetson Orin Nano 8GB / VVDN carrier',
     '{"max_streams":3,"engine":"yolov8s-int8","trt_workspace_mb":2048}'),

    ('MCU-01', 'mcu_node',
     'Field controller — acoustic, lighting, gate',
     (SELECT id FROM zones WHERE code = 'Z-GATE'),
     'STM32L476RGT3 custom board rev B',
     '{"uplink":"rs485-modbus","mic_channels":4,"relay_channels":4,"fw_slot":"A"}'),

    ('MIC-01', 'mic_array',
     'MEMS mic array — gate corridor',
     (SELECT id FROM zones WHERE code = 'Z-GATE'),
     '4x IMP34DT05 MEMS array',
     '{"host":"MCU-01","geometry":"square","spacing_mm":60,"fs_hz":16000}')
ON CONFLICT (id) DO NOTHING;

-- ── Camera calibration ─────────────────────────────────────────
-- Homographies below are placeholders from the bench rig. Re-run
-- tools/calibrate.py on site before acceptance testing; density
-- figures are meaningless until you do.

INSERT INTO camera_calibration (device_id, homography, px_per_metre, tripwires, restricted) VALUES
    ('CAM-01',
     ARRAY[0.0041,-0.0002,-2.11, 0.0001,0.0038,-1.42, 0.0000,0.0009,1.0]::NUMERIC[],
     42.500,
     '[{"id":"TW-1","name":"Entry line","p1":[320,880],"p2":[1600,880],"positive_dir":"south"}]',
     '[]'),

    ('CAM-02',
     ARRAY[0.0033,0.0001,-3.40, -0.0001,0.0034,-2.85, 0.0000,0.0006,1.0]::NUMERIC[],
     36.000,
     '[]',
     '[{"id":"RZ-1","name":"Plant room approach","polygon":[[1980,620],[2400,620],[2400,1180],[1980,1180]]}]'),

    ('CAM-03',
     ARRAY[0.0052,0.0000,-1.05, 0.0000,0.0050,-0.88, 0.0000,0.0011,1.0]::NUMERIC[],
     58.000,
     '[{"id":"TW-2","name":"Turnstile throat","p1":[640,700],"p2":[1280,700],"positive_dir":"north"}]',
     '[]')
ON CONFLICT (device_id) DO NOTHING;

-- ── Light fixtures (LMS) ───────────────────────────────────────
-- Four channels off MCU-01's relay bank.

INSERT INTO light_fixtures (id, name, zone_id, controller_id, relay_channel, dimmable, rated_watts) VALUES
    ('LT-01', 'Entry corridor row A',  (SELECT id FROM zones WHERE code='Z-ENTRY'),     'MCU-01', 1, TRUE,  72),
    ('LT-02', 'Concourse bay 1',       (SELECT id FROM zones WHERE code='Z-CONCOURSE'), 'MCU-01', 2, TRUE, 144),
    ('LT-03', 'Concourse bay 2',       (SELECT id FROM zones WHERE code='Z-CONCOURSE'), 'MCU-01', 3, TRUE, 144),
    ('LT-04', 'Gate area floodlight',  (SELECT id FROM zones WHERE code='Z-GATE'),      'MCU-01', 4, FALSE, 100)
ON CONFLICT (id) DO NOTHING;

INSERT INTO light_schedules (zone_id, solar_on, solar_off, level, enabled) VALUES
    ((SELECT id FROM zones WHERE code='Z-ENTRY'),     'sunset-30', 'sunrise+30', 80, TRUE),
    ((SELECT id FROM zones WHERE code='Z-CONCOURSE'), 'sunset-30', 'sunrise+30', 100, TRUE),
    ((SELECT id FROM zones WHERE code='Z-GATE'),      'sunset',    'sunrise',    100, TRUE);

-- ── Gate ───────────────────────────────────────────────────────

INSERT INTO gates (id, name, zone_id, controller_id, camera_id, fail_mode, unlock_ms) VALUES
    ('GATE-01', 'Main turnstile',
     (SELECT id FROM zones WHERE code = 'Z-GATE'),
     'MCU-01', 'CAM-03', 'fail_safe', 3000)
ON CONFLICT (id) DO NOTHING;

-- ── Capacity topology ──────────────────────────────────────────
-- What /crowd/graph, /crowd/outlook and /crowd/forecast reason over. The
-- reference site is a chain: entry corridor → concourse → gate.
--
-- EVERY DIMENSION BELOW IS ILLUSTRATIVE, NOT SURVEYED. They are plausible for a
-- 3-camera reference build and they are measurements of nowhere. Nothing here
-- sets `surveyed` or `area_surveyed`, so the API reports this topology as
-- unsurveyed and the console labels its own output accordingly. Clear those
-- flags only with a tape measure in hand: the clear width at the narrowest point
-- is what decides where the bottleneck is, and the model computes just as
-- confidently from a guess as from a measurement.

-- max_density is set explicitly and NOT aliased to density_crit. They look
-- like the same number and are not: density_crit is a console alarm threshold
-- that operators retune freely, and this deployment has already drifted it to
-- 5.30 for Z-ENTRY. As a *safety* ceiling that is nonsense — it sits above the
-- 4.0 crush density and a shade under the 5.4 jam density, so a forecast
-- judged against it would approve a release into a lethal crush and call it
-- safe. Every value here stays at or below CRUSH_DENSITY.
UPDATE zones SET
    usable_area_sqm = v.usable,
    is_queuing      = v.queuing,
    max_density     = v.ceiling
FROM (VALUES
    ('Z-ENTRY',      40.00, FALSE, 3.50),  -- 48 gross, less the dead strip along both walls
    ('Z-CONCOURSE', 155.00, FALSE, 4.00),  -- 180 gross, less pillars and planters
    ('Z-GATE',       18.00, TRUE,  3.00)   -- people stand and wait here: Fruin queuing bands
) AS v(code, usable, queuing, ceiling)
WHERE zones.code = v.code;

INSERT INTO zone_links (src_zone_id, dst_zone_id, name, width_m, length_m) VALUES
    ((SELECT id FROM zones WHERE code='Z-ENTRY'),
     (SELECT id FROM zones WHERE code='Z-CONCOURSE'),
     'Entry throat',      2.40, 20.00),
    -- 1.20 m is the turnstile, not the corridor: the narrowest point meters
    -- the flow, and this link is the site's bottleneck by design.
    ((SELECT id FROM zones WHERE code='Z-CONCOURSE'),
     (SELECT id FROM zones WHERE code='Z-GATE'),
     'Turnstile throat',  1.20, 18.00)
-- DO UPDATE, not DO NOTHING: link geometry is survey data, so this file is its
-- source of truth and re-running must correct drift rather than preserve it.
-- DO NOTHING is how a hand-edited database silently stayed out of step with
-- this file, which is the sort of divergence a capacity model cannot tolerate —
-- a stale width is a wrong bottleneck and every forecast downstream of it.
ON CONFLICT (src_zone_id, dst_zone_id) DO UPDATE SET
    name     = EXCLUDED.name,
    width_m  = EXCLUDED.width_m,
    length_m = EXCLUDED.length_m;

-- ── Side exits ─────────────────────────────────────────────────
--
-- The concourse has doors onto the street that no camera watches. They have to
-- be in the graph: leave them out and the model believes the only way out of
-- the concourse is the 1.20 m turnstile, which over-states every density
-- downstream of it and under-states how fast the hall can clear.
--
-- Modelled as a zone-plus-link and NOT as a drain rate on the concourse. A
-- drain empties at a fixed persons/second no matter how bad it gets at the
-- door; a link empties at what 1.80 m of clear width can actually pass, which
-- FALLS once the crowd in front of it packs past ~1.75 p/m². An exit that
-- quietly stops coping exactly when it is needed is the thing worth seeing.
--
-- area_sqm is required by the table and ignored for an egress row: a sink has
-- no density, so the number is a formality, not a survey.

INSERT INTO zones (code, name, area_sqm, usable_area_sqm, is_egress, density_warn, density_crit)
VALUES ('Z-EXIT-W', 'West street doors', 1.00, 1.00, TRUE, 9.99, 9.99)
ON CONFLICT (code) DO UPDATE SET
    name      = EXCLUDED.name,
    is_egress = TRUE;

INSERT INTO zone_links (src_zone_id, dst_zone_id, name, width_m, length_m) VALUES
    -- Two 0.90 m leaves, both held open during an evacuation.
    ((SELECT id FROM zones WHERE code='Z-CONCOURSE'),
     (SELECT id FROM zones WHERE code='Z-EXIT-W'),
     'West doors', 1.80, 12.00)
ON CONFLICT (src_zone_id, dst_zone_id) DO UPDATE SET
    name     = EXCLUDED.name,
    width_m  = EXCLUDED.width_m,
    length_m = EXCLUDED.length_m;
