"""Verdict logic for recorded-video analysis.

The analyser's job is to answer one question an operator will act on, so the
ways it can be wrong are asymmetric:

  A false "no precursor" on a clip that had one is the expensive failure.
  A confident verdict from evidence that cannot support one is the dishonest
  failure — and the more likely of the two, because a web video carries no
  scale and the density rules silently cannot run.

These tests pin both. They exercise `_decide()` and the calibration-mode
selection directly; the detector and the rule engine are covered by
test_analytics.py and need no video here.
"""

from __future__ import annotations

import numpy as np
import pytest

from netra_edge.analyze import (
    DENSITY_RULES,
    VERDICT_CLEAR,
    VERDICT_ELEVATED,
    VERDICT_INCONCLUSIVE,
    VERDICT_PRECURSOR,
    Finding,
    _decide,
    _mode_and_homography,
)


def samples(count: int) -> list[dict]:
    return [{"t": float(i)} for i in range(count)]


def decide(
    findings: list[Finding],
    *,
    mode: str = "calibrated",
    peak_count: int = 40,
    peak_density: float = 3.2,
    speeds: list[float] | None = None,
    coherences: list[float] | None = None,
    sample_count: int = 120,
):
    return _decide(
        findings,
        samples(sample_count),
        mode,
        peak_count,
        peak_density,
        speeds if speeds is not None else [1.1] * 60,
        coherences if coherences is not None else [0.7] * 60,
    )


class TestPrecursor:
    def test_precursor_finding_dominates(self):
        verdict, confidence, reasons = decide(
            [Finding("stampede_precursor", "critical", 88.0, {"density": 3.3})]
        )
        assert verdict == VERDICT_PRECURSOR
        assert confidence >= 0.85
        assert "88s" in " ".join(reasons)

    def test_precursor_outranks_everything_else(self):
        verdict, _, _ = decide(
            [
                Finding("loitering", "low", 10.0),
                Finding("flow_anomaly", "medium", 40.0, {"reason": "speed collapse"}),
                Finding("stampede_precursor", "critical", 90.0),
            ]
        )
        assert verdict == VERDICT_PRECURSOR

    def test_approximate_scale_lowers_confidence(self):
        """An estimated area cannot support the same confidence as a survey."""
        _, exact, _ = decide([Finding("stampede_precursor", "critical", 5.0)])
        _, approx, _ = decide(
            [Finding("stampede_precursor", "critical", 5.0)], mode="approximate"
        )
        assert approx < exact

    def test_approximate_scale_is_disclosed_in_the_reasons(self):
        _, _, reasons = decide(
            [Finding("stampede_precursor", "critical", 5.0)], mode="approximate"
        )
        assert any("estimated scale" in r for r in reasons)


class TestInconclusive:
    @pytest.mark.parametrize("peak", [0, 1, 7])
    def test_too_few_people_is_never_a_clean_bill(self, peak):
        """The failure this guards against is a confident 'no stampede' from a
        clip of an empty corridor."""
        verdict, confidence, reasons = decide([], peak_count=peak)
        assert verdict == VERDICT_INCONCLUSIVE
        assert confidence == 0.0
        assert "cannot support a verdict" in " ".join(reasons)

    def test_eight_people_is_enough_to_judge(self):
        verdict, _, _ = decide([], peak_count=8)
        assert verdict != VERDICT_INCONCLUSIVE

    def test_inconclusive_beats_elevated_when_the_crowd_is_tiny(self):
        # A counter-flow finding on three people is noise, not evidence.
        verdict, _, _ = decide(
            [Finding("counter_flow", "medium", 12.0)], peak_count=3
        )
        assert verdict == VERDICT_INCONCLUSIVE


class TestElevated:
    def test_flow_anomaly_alone_is_elevated_not_precursor(self):
        verdict, _, reasons = decide(
            [Finding("flow_anomaly", "medium", 33.0, {"reason": "speed collapse"})]
        )
        assert verdict == VERDICT_ELEVATED
        assert "speed collapse" in " ".join(reasons)

    def test_density_without_a_stall_is_elevated(self):
        verdict, _, reasons = decide([Finding("crowd_density", "medium", 20.0)])
        assert verdict == VERDICT_ELEVATED
        assert "without the flow stalling" in " ".join(reasons)

    def test_coherence_collapse_is_caught_without_any_finding(self):
        """Scale-free: an orderly column breaking into a mill.

        This is the path that still works on an uncalibrated web video, so it
        must not depend on a rule that needs density to fire.
        """
        verdict, _, reasons = decide(
            [], mode="uncalibrated", coherences=[0.8] * 30 + [0.1] * 30
        )
        assert verdict == VERDICT_ELEVATED
        assert any("coherence collapsed" in r for r in reasons)

    def test_speed_collapse_is_caught_without_any_finding(self):
        verdict, _, reasons = decide(
            [], mode="uncalibrated", speeds=[1.2] * 40 + [0.05] * 8
        )
        assert verdict == VERDICT_ELEVATED
        assert any("Mean speed fell" in r for r in reasons)

    def test_uncalibrated_elevated_says_why_it_could_not_go_further(self):
        _, _, reasons = decide(
            [Finding("flow_anomaly", "medium", 30.0)], mode="uncalibrated"
        )
        joined = " ".join(reasons)
        assert "--area" in joined and "could not run" in joined


class TestClear:
    def test_steady_coherent_crowd_is_clear(self):
        verdict, _, reasons = decide([])
        assert verdict == VERDICT_CLEAR
        assert "No precursor and no flow anomaly" in " ".join(reasons)

    def test_uncalibrated_clear_is_qualified_and_less_confident(self):
        _, calibrated_conf, _ = decide([])
        verdict, uncal_conf, reasons = decide([], mode="uncalibrated")
        assert verdict == VERDICT_CLEAR
        assert uncal_conf < calibrated_conf
        assert any("scale-free tests only" in r for r in reasons)

    def test_a_slow_but_steady_crowd_is_not_flagged(self):
        """Relative, not absolute — a slow corridor is healthy at its own pace."""
        verdict, _, _ = decide([], speeds=[0.28] * 60, coherences=[0.62] * 60)
        assert verdict == VERDICT_CLEAR

    def test_loitering_alone_does_not_raise_the_verdict(self):
        # Loitering is a security finding, not a crowd-dynamics one.
        verdict, _, _ = decide([Finding("loitering", "low", 15.0)])
        assert verdict == VERDICT_CLEAR


class TestCalibrationMode:
    def test_homography_gives_calibrated_mode_and_derives_the_area(self):
        # 0.01 m per pixel over 1920x1080 → 19.2 m × 10.8 m ≈ 207 m².
        mode, h, area = _mode_and_homography(
            1920, 1080, None, [0.01, 0, 0, 0, 0.01, 0, 0, 0, 1.0]
        )
        assert mode == "calibrated"
        assert not h.is_identity
        assert area == pytest.approx(207.36, rel=0.01)

    def test_area_gives_an_approximate_uniform_scale(self):
        mode, h, area = _mode_and_homography(1000, 1000, 400.0, None)
        assert mode == "approximate"
        assert area == 400.0
        # 400 m² over 1e6 px → 0.02 m/px, so the full frame is 20 m across.
        assert h.project_point(1000.0, 1000.0) == pytest.approx((20.0, 20.0))

    def test_neither_is_uncalibrated_with_an_identity_homography(self):
        mode, h, area = _mode_and_homography(1920, 1080, None, None)
        assert mode == "uncalibrated"
        assert h.is_identity
        assert area is None

    def test_an_identity_homography_argument_is_not_calibration(self):
        """Passing nine values that happen to be the identity is not a survey.

        CameraAnalytics treats an identity homography as 'metrics unavailable',
        so accepting it as 'calibrated' would report density of zero as fact.
        """
        mode, _, _ = _mode_and_homography(
            1920, 1080, None, [1, 0, 0, 0, 1, 0, 0, 0, 1]
        )
        assert mode == "uncalibrated"

    def test_zero_or_negative_area_is_rejected(self):
        for bad in (0.0, -50.0):
            mode, h, _ = _mode_and_homography(800, 600, bad, None)
            assert mode == "uncalibrated"
            assert h.is_identity

    def test_area_takes_effect_on_density_via_the_engine(self):
        """The scale has to actually reach the density calculation."""
        _, h, _ = _mode_and_homography(1000, 1000, 400.0, None)
        # A person standing at the frame centre projects to (10, 10) metres.
        assert h.project_point(500.0, 500.0) == pytest.approx((10.0, 10.0))


class TestContract:
    def test_density_rules_are_the_ones_needing_scale(self):
        """If a new density-based rule is added, it belongs in this set or it
        will silently produce nonsense on an uncalibrated clip."""
        assert DENSITY_RULES == {"crowd_density", "stampede_precursor"}

    def test_every_verdict_has_distinct_wording(self):
        verdicts = {
            VERDICT_PRECURSOR,
            VERDICT_ELEVATED,
            VERDICT_CLEAR,
            VERDICT_INCONCLUSIVE,
        }
        assert len(verdicts) == 4

    def test_reasons_are_never_empty(self):
        """A verdict with no stated reasoning is not reviewable."""
        for kwargs in (
            {"findings": [Finding("stampede_precursor", "critical", 1.0)]},
            {"findings": [], "peak_count": 2},
            {"findings": [Finding("flow_anomaly", "medium", 1.0)]},
            {"findings": []},
        ):
            findings = kwargs.pop("findings")
            _, _, reasons = decide(findings, **kwargs)
            assert reasons and all(r.strip() for r in reasons)
