"""Image ↔ ground-plane geometry.

Everything the analytics layer reasons about — density in persons per square
metre, walking speed in metres per second, loitering radius — needs real-world
units. A pixel distance is meaningless on its own: two people ten pixels apart
at the top of a corridor shot are metres apart, while ten pixels at the bottom
is arm's length.

The bridge is a homography: a 3x3 matrix mapping the camera's image plane to
the ground plane. Calibrate it once per camera from four known points on the
floor (see tools/calibrate.py) and every downstream metric becomes metric.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class Homography:
    """Image → ground-plane transform, in metres."""

    matrix: np.ndarray  # 3x3

    @classmethod
    def from_list(cls, values: list[float]) -> Homography:
        if len(values) != 9:
            raise ValueError(f"homography needs 9 values, got {len(values)}")
        return cls(np.asarray(values, dtype=np.float64).reshape(3, 3))

    @classmethod
    def identity(cls) -> Homography:
        """Uncalibrated fallback: 1 pixel == 1 metre.

        Distances will be nonsense, so callers should treat an identity
        homography as 'metrics unavailable' rather than trusting the numbers.
        """
        return cls(np.eye(3, dtype=np.float64))

    @property
    def is_identity(self) -> bool:
        return bool(np.allclose(self.matrix, np.eye(3)))

    def project(self, points: np.ndarray) -> np.ndarray:
        """Map Nx2 image points to Nx2 ground points in metres."""
        pts = np.asarray(points, dtype=np.float64).reshape(-1, 2)
        homogeneous = np.hstack([pts, np.ones((len(pts), 1))])
        out = homogeneous @ self.matrix.T

        # Guard the projective divide: points on or behind the horizon give
        # w ≈ 0 and would blow up to infinity.
        w = out[:, 2:3]
        w = np.where(np.abs(w) < 1e-9, np.nan, w)
        return out[:, :2] / w

    def project_point(self, x: float, y: float) -> tuple[float, float]:
        result = self.project(np.array([[x, y]]))[0]
        return float(result[0]), float(result[1])


def foot_point(bbox: tuple[float, float, float, float]) -> tuple[float, float]:
    """The point on the ground a person occupies.

    Use the bottom-centre of the box, not the centroid — the centroid sits at
    chest height and projects to a spot behind where the person is standing.
    """
    x1, _y1, x2, y2 = bbox
    return ((x1 + x2) / 2.0, y2)


def box_ground_area(
    bbox: tuple[float, float, float, float], h: Homography
) -> float:
    """Approximate ground footprint of a detection, in square metres."""
    x1, y1, x2, y2 = bbox
    corners = np.array([[x1, y2], [x2, y2], [x2, y1], [x1, y1]])
    g = h.project(corners)
    if np.isnan(g).any():
        return 0.0

    # Shoelace formula.
    x, y = g[:, 0], g[:, 1]
    return float(0.5 * abs(np.dot(x, np.roll(y, 1)) - np.dot(y, np.roll(x, 1))))


def point_in_polygon(x: float, y: float, polygon: list[list[float]]) -> bool:
    """Ray-casting test. Polygon is a list of [x, y] image points."""
    inside = False
    n = len(polygon)
    if n < 3:
        return False

    j = n - 1
    for i in range(n):
        xi, yi = polygon[i]
        xj, yj = polygon[j]
        if (yi > y) != (yj > y):
            x_cross = (xj - xi) * (y - yi) / (yj - yi + 1e-12) + xi
            if x < x_cross:
                inside = not inside
        j = i
    return inside


def segment_side(
    px: float, py: float, p1: tuple[float, float], p2: tuple[float, float]
) -> float:
    """Signed side of the line p1→p2 that (px, py) falls on.

    Sign flips when a point crosses the line, which is how tripwires detect
    a crossing and its direction.
    """
    return (p2[0] - p1[0]) * (py - p1[1]) - (p2[1] - p1[1]) * (px - p1[0])


def bearing_degrees(dx: float, dy: float) -> int:
    """Compass bearing of a ground-plane displacement.

    Ground +y points south in our convention, so north is -y.
    """
    angle = np.degrees(np.arctan2(dx, -dy))
    return int(round(angle)) % 360
