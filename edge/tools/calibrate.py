#!/usr/bin/env python3
"""Compute a camera's image→ground homography from four surveyed points.

Until a camera is calibrated it reports zero density and every crowd rule for
its zone is inert. This tool is what makes those rules live.

Usage
-----
Mark four points on the floor forming a rectangle of known size, note their
pixel coordinates in a captured frame, then:

    python tools/calibrate.py --camera CAM-01 \\
        --image-points "320,880 1600,880 1580,1240 340,1240" \\
        --world-points "0,0 4,0 4,3 0,3" \\
        --write-db

Points must be given in the same order in both lists, and must go around the
rectangle consistently (all clockwise or all anticlockwise). Crossing the
order produces a homography that silently mirrors the ground plane.
"""

from __future__ import annotations

import argparse
import os
import sys

import cv2
import numpy as np


def parse_points(text: str) -> np.ndarray:
    pairs = []
    for token in text.split():
        try:
            x, y = token.split(",")
            pairs.append((float(x), float(y)))
        except ValueError:
            raise SystemExit(f"bad point '{token}': expected 'x,y'")

    if len(pairs) < 4:
        raise SystemExit(f"need at least 4 points, got {len(pairs)}")
    return np.array(pairs, dtype=np.float64)


def validate(h: np.ndarray, image_pts: np.ndarray, world_pts: np.ndarray) -> float:
    """Reproject the input points and return the worst error in metres."""
    homogeneous = np.hstack([image_pts, np.ones((len(image_pts), 1))])
    projected = homogeneous @ h.T
    projected = projected[:, :2] / projected[:, 2:3]

    errors = np.linalg.norm(projected - world_pts, axis=1)
    return float(errors.max())


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--camera", required=True, help="device id, e.g. CAM-01")
    parser.add_argument(
        "--image-points", required=True,
        help='pixel coords: "x1,y1 x2,y2 x3,y3 x4,y4"',
    )
    parser.add_argument(
        "--world-points", required=True,
        help='ground coords in metres, same order: "0,0 4,0 4,3 0,3"',
    )
    parser.add_argument(
        "--write-db", action="store_true",
        help="write the result to camera_calibration",
    )
    parser.add_argument(
        "--database-url",
        default=os.getenv("DATABASE_URL", "postgresql://netra:netra@localhost:5432/netra"),
    )
    args = parser.parse_args()

    image_pts = parse_points(args.image_points)
    world_pts = parse_points(args.world_points)

    if len(image_pts) != len(world_pts):
        raise SystemExit(
            f"point count mismatch: {len(image_pts)} image vs "
            f"{len(world_pts)} world"
        )

    # findHomography with RANSAC tolerates one bad correspondence out of five
    # or more; with exactly four it degenerates to an exact solve.
    h, mask = cv2.findHomography(image_pts, world_pts, cv2.RANSAC, 5.0)
    if h is None:
        raise SystemExit(
            "could not compute a homography — check that the points are not "
            "collinear and that the two lists are in the same order"
        )

    worst = validate(h, image_pts, world_pts)

    print(f"\nCamera:      {args.camera}")
    print(f"Points used: {int(mask.sum())}/{len(image_pts)}")
    print("\nHomography (row-major):")
    for row in h:
        print("  " + "  ".join(f"{v: .6f}" for v in row))

    print(f"\nWorst reprojection error: {worst:.3f} m")
    if worst > 0.25:
        print(
            "  WARNING: over 25 cm. Density figures derived from this will be\n"
            "  unreliable. Re-measure the point correspondences before using it."
        )
    else:
        print("  Within tolerance.")

    # Scale check: a plausible indoor camera resolves 20–120 px per metre at
    # the reference plane. Well outside that usually means the world points
    # were entered in centimetres or feet.
    centre = image_pts.mean(axis=0)
    offset = centre + np.array([100.0, 0.0])
    pts = np.array([centre, offset])
    homogeneous = np.hstack([pts, np.ones((2, 1))])
    ground = homogeneous @ h.T
    ground = ground[:, :2] / ground[:, 2:3]
    metres_per_100px = float(np.linalg.norm(ground[1] - ground[0]))
    px_per_metre = 100.0 / metres_per_100px if metres_per_100px > 1e-9 else 0.0

    print(f"Scale at frame centre: {px_per_metre:.1f} px/m")
    if not 20.0 <= px_per_metre <= 120.0:
        print(
            "  WARNING: unusual scale. Check that world points are in METRES."
        )

    flat = [float(v) for v in h.flatten()]
    print("\nFor edge.yaml:")
    print("  homography: [" + ", ".join(f"{v:.6f}" for v in flat) + "]")

    if args.write_db:
        try:
            import psycopg
        except ImportError:
            raise SystemExit(
                "--write-db needs psycopg: pip install 'psycopg[binary]'"
            )

        with psycopg.connect(args.database_url) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO camera_calibration
                        (device_id, homography, px_per_metre, calibrated_at)
                    VALUES (%s, %s, %s, now())
                    ON CONFLICT (device_id) DO UPDATE
                       SET homography    = EXCLUDED.homography,
                           px_per_metre  = EXCLUDED.px_per_metre,
                           calibrated_at = now()
                    """,
                    (args.camera, flat, round(px_per_metre, 3)),
                )
            conn.commit()
        print(f"\nWritten to camera_calibration for {args.camera}.")
        print("Restart the edge node to pick it up.")

    print(
        "\nNext: validate against ground truth. Place 10 people in a marked\n"
        "10 m² area — reported density should read 1.0 ± 0.15 p/m².\n"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
