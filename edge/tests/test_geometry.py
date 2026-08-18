"""Geometry primitives — the metric foundation everything else stands on.

If the homography or the foot point is wrong, density, speed, loitering
radius and the stampede precursor are all quietly wrong together, and nothing
downstream can detect that. These are the cheapest tests in the project and
they guard the most.
"""

from __future__ import annotations

import numpy as np
import pytest

from netra_edge.geometry import (
    Homography,
    bearing_degrees,
    box_ground_area,
    foot_point,
    point_in_polygon,
    segment_side,
)


class TestHomography:
    def test_from_list_rejects_wrong_length(self):
        with pytest.raises(ValueError, match="9 values"):
            Homography.from_list([1.0, 0.0, 0.0])

    def test_identity_is_flagged(self):
        assert Homography.identity().is_identity
        assert not Homography.from_list(
            [0.004, 0, -2.1, 0, 0.004, -1.4, 0, 0.0009, 1.0]
        ).is_identity

    def test_scaling_homography_maps_pixels_to_metres(self):
        # 100 px per metre, no rotation or perspective.
        h = Homography.from_list([0.01, 0, 0, 0, 0.01, 0, 0, 0, 1.0])
        assert h.project_point(500.0, 300.0) == pytest.approx((5.0, 3.0))

    def test_translation_is_applied(self):
        h = Homography.from_list([0.01, 0, -2.0, 0, 0.01, -1.0, 0, 0, 1.0])
        assert h.project_point(500.0, 300.0) == pytest.approx((3.0, 2.0))

    def test_horizon_points_yield_nan_not_infinity(self):
        """w ≈ 0 is a point at the horizon. It must not become a huge float.

        Returning inf here would put a phantom track kilometres away and drag
        the zone's mean speed and flow bearing with it.
        """
        h = Homography.from_list([1.0, 0, 0, 0, 1.0, 0, 0, 1.0, 0.0])
        x, y = h.project_point(10.0, 0.0)
        assert np.isnan(x) and np.isnan(y)

    def test_projection_is_vectorised_consistently(self):
        h = Homography.from_list([0.01, 0, -2.0, 0, 0.02, -1.0, 0, 0.0001, 1.0])
        points = np.array([[100.0, 200.0], [640.0, 480.0], [12.0, 900.0]])
        batch = h.project(points)
        for i, (px, py) in enumerate(points):
            assert batch[i] == pytest.approx(h.project_point(px, py))


class TestFootPoint:
    def test_uses_bottom_centre_not_centroid(self):
        """The centroid sits at chest height and projects behind the person."""
        assert foot_point((100.0, 50.0, 200.0, 250.0)) == (150.0, 250.0)

    def test_ground_area_of_a_known_box(self):
        h = Homography.from_list([0.01, 0, 0, 0, 0.01, 0, 0, 0, 1.0])
        # 100x200 px at 100 px/m → 1.0 x 2.0 m → 2 m².
        area = box_ground_area((0.0, 0.0, 100.0, 200.0), h)
        assert area == pytest.approx(2.0)

    def test_ground_area_is_zero_when_projection_fails(self):
        h = Homography.from_list([1.0, 0, 0, 0, 1.0, 0, 0, 1.0, 0.0])
        assert box_ground_area((0.0, 0.0, 10.0, 10.0), h) == 0.0


class TestPointInPolygon:
    SQUARE = [[0.0, 0.0], [10.0, 0.0], [10.0, 10.0], [0.0, 10.0]]

    def test_inside_and_outside(self):
        assert point_in_polygon(5.0, 5.0, self.SQUARE)
        assert not point_in_polygon(15.0, 5.0, self.SQUARE)
        assert not point_in_polygon(5.0, -1.0, self.SQUARE)

    def test_degenerate_polygon_is_never_inside(self):
        assert not point_in_polygon(1.0, 1.0, [[0.0, 0.0], [1.0, 1.0]])
        assert not point_in_polygon(1.0, 1.0, [])

    def test_concave_polygon_notch_excludes_points(self):
        # A 'C' shape: the notch on the right must read as outside.
        c_shape = [
            [0.0, 0.0], [10.0, 0.0], [10.0, 3.0],
            [4.0, 3.0], [4.0, 7.0], [10.0, 7.0],
            [10.0, 10.0], [0.0, 10.0],
        ]
        assert point_in_polygon(2.0, 5.0, c_shape)
        assert not point_in_polygon(8.0, 5.0, c_shape)


class TestSegmentSide:
    LINE = ((0.0, 0.0), (10.0, 0.0))

    def test_sign_flips_across_the_line(self):
        above = segment_side(5.0, -3.0, *self.LINE)
        below = segment_side(5.0, 3.0, *self.LINE)
        assert (above > 0) != (below > 0)

    def test_point_on_the_line_is_zero(self):
        assert segment_side(5.0, 0.0, *self.LINE) == 0.0


class TestBearing:
    @pytest.mark.parametrize(
        "dx, dy, expected",
        [
            (0.0, -1.0, 0),     # ground +y is south, so -y is north
            (1.0, 0.0, 90),
            (0.0, 1.0, 180),
            (-1.0, 0.0, 270),
        ],
    )
    def test_cardinal_directions(self, dx, dy, expected):
        assert bearing_degrees(dx, dy) == expected

    def test_result_is_always_a_compass_angle(self):
        for angle in range(0, 360, 7):
            radians = np.radians(angle)
            result = bearing_degrees(np.sin(radians), -np.cos(radians))
            assert 0 <= result < 360
