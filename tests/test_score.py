# SPDX-License-Identifier: AGPL-3.0-or-later

from __future__ import annotations

import io
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path

SRC_DIR = Path(__file__).resolve().parents[1] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from _score_helpers import (
    all_models as _all_models,
)
from _score_helpers import (
    model_row as _model_row,
)
from _score_helpers import (
    valid_row as _valid_row,
)

from meteoplaine._output import print_recommendations
from meteoplaine.score import (
    ScoringConfig,
    angle_in_sector,
    circular_distance_to_sector,
    effective_gusts,
    effective_low_cloud,
    is_transition_established,
    merge_flyable_windows,
    parse_sectors,
    score_dataset,
    score_hour,
    sector_score,
    summarize_site,
    wind_score,
)


class TestSectorGeometryAndScore(unittest.TestCase):
    def setUp(self) -> None:
        self.cfg = ScoringConfig()

    def test_wrap_around_sector(self) -> None:
        self.assertTrue(angle_in_sector(350.0, 330.0, 30.0))
        self.assertTrue(angle_in_sector(10.0, 330.0, 30.0))
        self.assertFalse(angle_in_sector(90.0, 330.0, 30.0))
        self.assertEqual(circular_distance_to_sector(355.0, 330.0, 30.0), 0.0)
        self.assertAlmostEqual(circular_distance_to_sector(320.0, 330.0, 30.0), 10.0)

    def test_parse_legacy_sector_string(self) -> None:
        sectors = parse_sectors({"sectors": "SO-O (N tol)"})
        self.assertEqual(len(sectors), 2)
        self.assertEqual(sectors[0]["role"], "primary")
        self.assertEqual(sectors[1]["role"], "tolerance")

    def test_sector_score_inside_and_outside(self) -> None:
        sectors = [{"min_deg": 202.5, "max_deg": 247.5, "role": "primary"}]
        self.assertEqual(sector_score(225.0, 15.0, sectors, self.cfg), 100.0)
        edge = sector_score(253.5, 15.0, sectors, self.cfg)
        self.assertGreater(edge, self.cfg.sector_outside_floor)
        self.assertLess(edge, 100.0)
        far = sector_score(45.0, 15.0, sectors, self.cfg)
        self.assertEqual(far, 0.0)


class TestWindScore(unittest.TestCase):
    def setUp(self) -> None:
        self.cfg = ScoringConfig()

    def test_ideal_wind_low_gust_spread(self) -> None:
        score = wind_score(15.0, 15.0, self.cfg)
        self.assertEqual(score, 100.0)

    def test_missing_or_negative_wind(self) -> None:
        self.assertEqual(wind_score(None, 20.0, self.cfg), 0.0)
        self.assertEqual(wind_score(-3.0, 10.0, self.cfg), 0.0)

    def test_gust_spread_and_warn_penalty(self) -> None:
        calm_gust = wind_score(15.0, 18.0, self.cfg)
        strong_gust = wind_score(15.0, 30.0, self.cfg)
        hard_gust = wind_score(15.0, 38.0, self.cfg)
        self.assertGreater(calm_gust, strong_gust)
        self.assertGreater(strong_gust, hard_gust)


class TestEffectiveLowCloud(unittest.TestCase):
    def setUp(self) -> None:
        self.cfg = ScoringConfig()

    def test_meso_fog_lock_ignores_gfs_clearing(self) -> None:
        rows = {
            "meteofrance_arome_france": _model_row(cloud_low_pct=95.0),
            "icon_d2": _model_row(cloud_low_pct=90.0),
            "ecmwf_ifs025": _model_row(cloud_low_pct=85.0),
            "gfs_seamless": _model_row(cloud_low_pct=10.0),
        }
        cloud_eff, fog_locked, reason = effective_low_cloud(rows, self.cfg)
        self.assertTrue(fog_locked)
        self.assertEqual(reason, "meso_fog_lock_gfs_ignored")
        self.assertEqual(cloud_eff, 90.0)

    def test_no_fog_lock_uses_all_models_mean(self) -> None:
        rows = {
            "meteofrance_arome_france": _model_row(cloud_low_pct=90.0),
            "icon_d2": _model_row(cloud_low_pct=40.0),
            "ecmwf_ifs025": _model_row(cloud_low_pct=30.0),
            "gfs_seamless": _model_row(cloud_low_pct=20.0),
        }
        cloud_eff, fog_locked, reason = effective_low_cloud(rows, self.cfg)
        self.assertFalse(fog_locked)
        self.assertEqual(reason, "multi_model_mean")
        self.assertEqual(cloud_eff, 45.0)


class TestEffectiveGusts(unittest.TestCase):
    def setUp(self) -> None:
        self.cfg = ScoringConfig()

    def test_ignores_unconfirmed_gfs_hard_spike_when_meso_calm(self) -> None:
        rows = {
            "meteofrance_arome_france": _model_row(gust_kmh=20.0),
            "icon_d2": _model_row(gust_kmh=24.0),
            "ecmwf_ifs025": _model_row(gust_kmh=25.0),
            "gfs_seamless": _model_row(gust_kmh=40.0),
        }
        gusts, gfs_ignored, reason = effective_gusts(rows, self.cfg)
        self.assertTrue(gfs_ignored)
        self.assertEqual(reason, "meso_gust_guard_gfs_ignored")
        self.assertEqual(sorted(gusts), [20.0, 24.0, 25.0])

    def test_ignores_unconfirmed_gfs_warn_spike_when_meso_below_warn(self) -> None:
        rows = {
            "meteofrance_arome_france": _model_row(gust_kmh=22.0),
            "icon_d2": _model_row(gust_kmh=25.0),
            "ecmwf_ifs025": _model_row(gust_kmh=25.0),
            "gfs_seamless": _model_row(gust_kmh=31.0),
        }
        gusts, gfs_ignored, reason = effective_gusts(rows, self.cfg)
        self.assertTrue(gfs_ignored)
        self.assertEqual(reason, "meso_gust_guard_gfs_ignored")
        self.assertEqual(max(gusts), 25.0)

    def test_ignores_unconfirmed_gfs_hard_spike_with_ecmwf_over_consensus(self) -> None:
        rows = {
            "meteofrance_arome_france": _model_row(gust_kmh=23.0),
            "icon_d2": _model_row(gust_kmh=25.9),
            "ecmwf_ifs025": _model_row(gust_kmh=32.4),
            "gfs_seamless": _model_row(gust_kmh=37.1),
        }
        gusts, gfs_ignored, _ = effective_gusts(rows, self.cfg)
        self.assertTrue(gfs_ignored)
        self.assertEqual(sorted(gusts), [23.0, 25.9, 32.4])

    def test_keeps_gfs_when_meso_confirms_hard_gust(self) -> None:
        rows = {
            "meteofrance_arome_france": _model_row(gust_kmh=28.0),
            "icon_d2": _model_row(gust_kmh=33.0),
            "ecmwf_ifs025": _model_row(gust_kmh=30.0),
            "gfs_seamless": _model_row(gust_kmh=38.0),
        }
        gusts, gfs_ignored, reason = effective_gusts(rows, self.cfg)
        self.assertFalse(gfs_ignored)
        self.assertEqual(reason, "all_models")
        self.assertEqual(max(gusts), 38.0)

    def test_keeps_gfs_when_meso_confirms_warn_gust(self) -> None:
        rows = {
            "meteofrance_arome_france": _model_row(gust_kmh=24.0),
            "icon_d2": _model_row(gust_kmh=28.0),
            "ecmwf_ifs025": _model_row(gust_kmh=26.0),
            "gfs_seamless": _model_row(gust_kmh=30.0),
        }
        gusts, gfs_ignored, _ = effective_gusts(rows, self.cfg)
        self.assertFalse(gfs_ignored)
        self.assertEqual(max(gusts), 30.0)

    def test_keeps_gfs_when_only_one_meso_model_available(self) -> None:
        rows = {
            "icon_d2": _model_row(gust_kmh=22.0),
            "ecmwf_ifs025": _model_row(gust_kmh=24.0),
            "gfs_seamless": _model_row(gust_kmh=40.0),
        }
        gusts, gfs_ignored, _ = effective_gusts(rows, self.cfg)
        self.assertFalse(gfs_ignored)
        self.assertEqual(max(gusts), 40.0)

    def test_keeps_gfs_when_only_gfs_available(self) -> None:
        rows = {"gfs_seamless": _model_row(gust_kmh=40.0)}
        gusts, gfs_ignored, _ = effective_gusts(rows, self.cfg)
        self.assertFalse(gfs_ignored)
        self.assertEqual(gusts, [40.0])


class TestIsTransitionEstablished(unittest.TestCase):
    def setUp(self) -> None:
        self.cfg = ScoringConfig()

    def _rows(self, **model_winds: float) -> dict[str, dict[str, object]]:
        """Build model_rows with only wind_kmh set (pbl_m=None unless overridden)."""
        return {m: {"wind_kmh": w, "pbl_m": None} for m, w in model_winds.items()}

    def test_sufficient_wind_no_pbl_data_is_established(self) -> None:
        # 4 models above threshold, no PBL available → pbl_rising=None, established
        rows = self._rows(
            meteofrance_arome_france=12.0,
            icon_d2=14.0,
            ecmwf_ifs025=13.0,
            gfs_seamless=15.0,
        )
        est, count, pbl_rising = is_transition_established(rows, [], self.cfg)
        self.assertTrue(est)
        self.assertEqual(count, 4)
        self.assertIsNone(pbl_rising)

    def test_insufficient_wind_models_is_not_established(self) -> None:
        # Only 1 model above threshold (need ≥2)
        rows = self._rows(
            meteofrance_arome_france=5.0,
            icon_d2=12.0,
            ecmwf_ifs025=4.0,
            gfs_seamless=6.0,
        )
        est, count, _ = is_transition_established(rows, [], self.cfg)
        self.assertFalse(est)
        self.assertEqual(count, 1)

    def test_pbl_drop_below_ratio_blocks_transition(self) -> None:
        # PBL drops 200 → 150 m (ratio 0.75 < 0.9) with low previous PBL → not a retreat
        rows = {
            "meteofrance_arome_france": {"wind_kmh": 12.0, "pbl_m": None},
            "icon_d2": {"wind_kmh": 14.0, "pbl_m": None},
            "gfs_seamless": {"wind_kmh": 13.0, "pbl_m": 150.0},
        }
        est, _, pbl_rising = is_transition_established(rows, [200.0], self.cfg)
        self.assertFalse(pbl_rising)
        self.assertFalse(est)

    def test_pbl_stable_within_ratio_is_established(self) -> None:
        # PBL drops 200 → 185 m (ratio 0.925 ≥ 0.9) → pbl_rising=True
        rows = {
            "gfs_seamless": {"wind_kmh": 14.0, "pbl_m": 185.0},
            "meteofrance_arome_france": {"wind_kmh": 12.0, "pbl_m": None},
            "icon_d2": {"wind_kmh": 11.0, "pbl_m": None},
        }
        est, _, pbl_rising = is_transition_established(rows, [200.0], self.cfg)
        self.assertTrue(pbl_rising)
        self.assertTrue(est)

    def test_late_afternoon_retreat_bypasses_ratio_check(self) -> None:
        # PBL drops 555 → 345 m (ratio 0.62 < 0.9) but prev ≥ 400 m → late-afternoon retreat
        # pbl_rising should be None (neutral), not False, and transition established
        rows = {
            "meteofrance_arome_france": {"wind_kmh": 11.2, "pbl_m": None},
            "icon_d2": {"wind_kmh": 12.9, "pbl_m": None},
            "ecmwf_ifs025": {"wind_kmh": 13.7, "pbl_m": None},
            "gfs_seamless": {"wind_kmh": 17.0, "pbl_m": 345.0},
        }
        est, count, pbl_rising = is_transition_established(rows, [555.0], self.cfg)
        self.assertIsNone(pbl_rising)
        self.assertTrue(est)
        self.assertEqual(count, 4)

    def test_late_afternoon_retreat_disabled_when_threshold_zero(self) -> None:
        # With established_min_m=0, the late-afternoon bypass is disabled
        cfg_no_bypass = ScoringConfig(transition_pbl_established_min_m=0.0)
        rows = {
            "meteofrance_arome_france": {"wind_kmh": 11.2, "pbl_m": None},
            "icon_d2": {"wind_kmh": 12.9, "pbl_m": None},
            "gfs_seamless": {"wind_kmh": 17.0, "pbl_m": 345.0},
        }
        est, _, pbl_rising = is_transition_established(rows, [555.0], cfg_no_bypass)
        self.assertFalse(pbl_rising)
        self.assertFalse(est)

    def test_pbl_still_rising_above_established_threshold_is_not_bypass(self) -> None:
        # PBL rises 500 → 600 m (prev ≥ 400 m but curr > prev) → not a retreat → normal check
        rows = {
            "gfs_seamless": {"wind_kmh": 13.0, "pbl_m": 600.0},
            "meteofrance_arome_france": {"wind_kmh": 12.0, "pbl_m": None},
            "icon_d2": {"wind_kmh": 11.0, "pbl_m": None},
        }
        est, _, pbl_rising = is_transition_established(rows, [500.0], self.cfg)
        # curr_mean (600) >= prev_mean (500), so pbl_rising=True, not None
        self.assertTrue(pbl_rising)
        self.assertTrue(est)


class TestScoreHourPblRetreat(unittest.TestCase):
    """Regression test for issue #37: late-afternoon PBL decline must not force NO_GO."""

    def setUp(self) -> None:
        self.cfg = ScoringConfig()
        # SE sector matching dir_deg=111
        self.sectors = [{"min_deg": 90.0, "max_deg": 135.0, "role": "primary"}]

    def test_volmerange_16h_pbl_retreat_is_not_no_go(self) -> None:
        # Reproduces 2026-11-28 Volmerange 16h:
        # 4 models with wind 11.2–17.0 km/h, prev PBL (15h GFS) = 555 m, curr GFS = 345 m.
        # Before fix: pbl_rising=False → established=False → aero*0.88 → NO_GO.
        # After fix: late-afternoon retreat bypassed → established=True → MARGINAL.
        model_rows = {
            "meteofrance_arome_france": {
                "wind_kmh": 11.2,
                "gust_kmh": 30.6,
                "dir_deg": 111.0,
                "cloud_low_pct": 0.0,
                "precip_mm": 0.0,
                "pbl_m": None,
            },
            "icon_d2": {
                "wind_kmh": 12.9,
                "gust_kmh": 32.8,
                "dir_deg": 108.0,
                "cloud_low_pct": 0.0,
                "precip_mm": 0.0,
                "pbl_m": None,
            },
            "ecmwf_ifs025": {
                "wind_kmh": 13.7,
                "gust_kmh": 30.2,
                "dir_deg": 117.0,
                "cloud_low_pct": 0.0,
                "precip_mm": 0.0,
                "pbl_m": None,
            },
            "gfs_seamless": {
                "wind_kmh": 17.0,
                "gust_kmh": 35.3,
                "dir_deg": 111.0,
                "cloud_low_pct": 0.0,
                "precip_mm": 0.0,
                "pbl_m": 345.0,
            },
        }
        # prev_pbl from 15h GFS
        prev_pbl = [555.0]
        res = score_hour("16:00", model_rows, self.sectors, prev_pbl, [], False, 20, self.cfg)
        self.assertTrue(res["transition_established"])
        self.assertIsNone(res["pbl_rising"])
        # Aerology score must NOT have been multiplied by transition_aero_multiplier (0.88):
        # without penalisation, aero ≥ 30.0 (was 28.4 before the fix)
        self.assertGreaterEqual(res["aerology_score"], 30.0)


class TestScoreHour(unittest.TestCase):
    def setUp(self) -> None:
        self.cfg = ScoringConfig()
        self.sectors = [{"min_deg": 202.5, "max_deg": 247.5, "role": "primary"}]

    def test_clear_ideal_hour_is_go(self) -> None:
        rows = _all_models(wind_kmh=15.0, gust_kmh=18.0, dir_deg=225.0, cloud_low_pct=15.0)
        res = score_hour("12:00", rows, self.sectors, [600.0], [], False, 20, self.cfg)
        self.assertEqual(res["status"], "GO")
        self.assertFalse(res["fog_locked"])
        self.assertTrue(res["transition_established"])

    def test_precipitation_forces_no_go(self) -> None:
        rows = _all_models(precip_mm=0.6)
        res = score_hour("12:00", rows, self.sectors, [600.0], [], False, 20, self.cfg)
        self.assertEqual(res["status"], "NO_GO")

    def test_missing_arome_prevents_go(self) -> None:
        rows = _all_models()
        del rows["meteofrance_arome_france"]
        res = score_hour(
            "12:00",
            rows,
            self.sectors,
            [600.0],
            ["meteofrance_arome_france"],
            False,
            20,
            self.cfg,
        )
        self.assertTrue(res["arome_missing"])
        self.assertEqual(res["status"], "MARGINAL")

    def test_hard_fog_forces_no_go(self) -> None:
        rows = _all_models(cloud_low_pct=96.0)
        res = score_hour("12:00", rows, self.sectors, [600.0], [], False, 20, self.cfg)
        self.assertTrue(res["fog_locked"])
        self.assertTrue(res["fog_hard"])
        self.assertEqual(res["status"], "NO_GO")

    def test_fog_locked_good_aerology_below_88_is_soup_only(self) -> None:
        # Both meso models >= 85% lock fog; ECMWF at 76% keeps mean cloud_eff = 82.7% < 88%
        # (GFS clearing is ignored). combined_score stays < 25.0 due to fog penalty,
        # yet status must be SOUP_ONLY.
        rows = {
            "meteofrance_arome_france": _model_row(
                wind_kmh=14.0, gust_kmh=18.0, dir_deg=225.0, cloud_low_pct=86.0
            ),
            "icon_d2": _model_row(wind_kmh=14.0, gust_kmh=18.0, dir_deg=225.0, cloud_low_pct=86.0),
            "ecmwf_ifs025": _model_row(
                wind_kmh=14.0, gust_kmh=18.0, dir_deg=225.0, cloud_low_pct=76.0
            ),
            "gfs_seamless": _model_row(
                wind_kmh=14.0, gust_kmh=18.0, dir_deg=225.0, cloud_low_pct=10.0
            ),
        }
        res = score_hour("12:00", rows, self.sectors, [600.0], [], False, 20, self.cfg)
        self.assertTrue(res["fog_locked"])
        self.assertFalse(res["fog_hard"])
        self.assertLess(res["cloud_low_eff_pct"], 88.0)
        self.assertGreaterEqual(res["aerology_score"], 60.0)
        self.assertLess(res["combined_score"], self.cfg.min_combined_score)
        self.assertEqual(res["status"], "SOUP_ONLY")

    def test_fog_locked_cloud_at_or_above_88_stays_no_go(self) -> None:
        rows = {
            "meteofrance_arome_france": _model_row(cloud_low_pct=88.0),
            "icon_d2": _model_row(cloud_low_pct=89.0),
            "ecmwf_ifs025": _model_row(cloud_low_pct=87.0),
            "gfs_seamless": _model_row(cloud_low_pct=10.0),
        }
        res = score_hour("12:00", rows, self.sectors, [600.0], [], False, 20, self.cfg)
        self.assertTrue(res["fog_locked"])
        self.assertGreaterEqual(res["cloud_low_eff_pct"], 88.0)
        self.assertEqual(res["status"], "NO_GO")

    def test_fog_locked_weak_aerology_stays_no_go(self) -> None:
        rows = {
            "meteofrance_arome_france": _model_row(
                wind_kmh=6.0, gust_kmh=8.0, dir_deg=225.0, cloud_low_pct=86.0
            ),
            "icon_d2": _model_row(wind_kmh=6.0, gust_kmh=8.0, dir_deg=225.0, cloud_low_pct=86.0),
            "ecmwf_ifs025": _model_row(
                wind_kmh=6.0, gust_kmh=8.0, dir_deg=225.0, cloud_low_pct=76.0
            ),
            "gfs_seamless": _model_row(
                wind_kmh=6.0, gust_kmh=8.0, dir_deg=225.0, cloud_low_pct=10.0
            ),
        }
        res = score_hour("12:00", rows, self.sectors, [600.0], [], False, 20, self.cfg)
        self.assertTrue(res["fog_locked"])
        self.assertLess(res["cloud_low_eff_pct"], 88.0)
        self.assertLess(res["aerology_score"], 60.0)
        self.assertEqual(res["status"], "NO_GO")

    def test_soup_only_blocked_by_hard_precip(self) -> None:
        rows = {
            "meteofrance_arome_france": _model_row(precip_mm=0.6, cloud_low_pct=86.0),
            "icon_d2": _model_row(precip_mm=0.6, cloud_low_pct=86.0),
            "ecmwf_ifs025": _model_row(precip_mm=0.6, cloud_low_pct=76.0),
            "gfs_seamless": _model_row(precip_mm=0.6, cloud_low_pct=10.0),
        }
        res = score_hour("12:00", rows, self.sectors, [600.0], [], False, 20, self.cfg)
        self.assertTrue(res["fog_locked"])
        self.assertGreaterEqual(res["aerology_score"], 60.0)
        self.assertEqual(res["status"], "NO_GO")

    def test_include_soup_only_shows_window_in_recommendations(self) -> None:
        rows = {
            "meteofrance_arome_france": [
                _valid_row("12:00", wind_kmh=14.0, gust_kmh=18.0, cloud_low_pct=86.0)
            ],
            "icon_d2": [_valid_row("12:00", wind_kmh=14.0, gust_kmh=18.0, cloud_low_pct=86.0)],
            "ecmwf_ifs025": [_valid_row("12:00", wind_kmh=14.0, gust_kmh=18.0, cloud_low_pct=76.0)],
            "gfs_seamless": [_valid_row("12:00", wind_kmh=14.0, gust_kmh=18.0, cloud_low_pct=10.0)],
        }
        data = {
            "date": "2026-12-26",
            "window": "10h-17h",
            "sites": [
                {
                    "name": "Site Brouillard",
                    "country": "FR",
                    "drive_min": 25,
                    "official": True,
                    "xc_star": False,
                    "sectors": self.sectors,
                    "forecasts": rows,
                }
            ],
        }
        cfg_default = ScoringConfig(include_soup_only=False)
        scored_default = score_dataset(data, cfg_default)
        self.assertEqual(scored_default["sites"][0]["hours"][0]["status"], "SOUP_ONLY")
        buf_default = io.StringIO()
        with redirect_stdout(buf_default):
            print_recommendations(scored_default, cfg_default)
        out_default = buf_default.getvalue()
        self.assertNotIn("Sous plafond / brouillard uniquement", out_default)
        self.assertIn("Non recommandes (1) : Site Brouillard", out_default)

        cfg_soup = ScoringConfig(include_soup_only=True)
        scored_soup = score_dataset(data, cfg_soup)
        buf_soup = io.StringIO()
        with redirect_stdout(buf_soup):
            print_recommendations(scored_soup, cfg_soup)
        out_soup = buf_soup.getvalue()
        self.assertIn("Sous plafond / brouillard uniquement (1)", out_soup)
        self.assertIn("Site Brouillard", out_soup)
        self.assertIn("12:00-13:00", out_soup)

    def test_isolated_gfs_gust_spike_allows_go(self) -> None:
        rows = {
            "meteofrance_arome_france": _model_row(
                wind_kmh=14.0, gust_kmh=20.0, cloud_low_pct=10.0
            ),
            "icon_d2": _model_row(wind_kmh=14.0, gust_kmh=22.0, cloud_low_pct=10.0),
            "ecmwf_ifs025": _model_row(wind_kmh=14.0, gust_kmh=24.0, cloud_low_pct=10.0),
            "gfs_seamless": _model_row(wind_kmh=16.0, gust_kmh=40.0, cloud_low_pct=10.0),
        }
        res = score_hour("12:00", rows, self.sectors, [600.0], [], False, 20, self.cfg)
        self.assertTrue(res["gfs_gust_ignored"])
        self.assertEqual(res["gust_rule"], "meso_gust_guard_gfs_ignored")
        self.assertEqual(res["max_gust_kmh"], 24.0)
        self.assertEqual(res["raw_max_gust_kmh"], 40.0)
        self.assertEqual(res["status"], "GO")

    def test_isolated_gfs_and_ecmwf_do_not_breach_consensus_when_meso_calm(self) -> None:
        rows = {
            "meteofrance_arome_france": _model_row(
                wind_kmh=13.0, gust_kmh=23.0, cloud_low_pct=10.0
            ),
            "icon_d2": _model_row(wind_kmh=15.0, gust_kmh=25.9, cloud_low_pct=10.0),
            "ecmwf_ifs025": _model_row(wind_kmh=16.0, gust_kmh=32.4, cloud_low_pct=10.0),
            "gfs_seamless": _model_row(wind_kmh=20.0, gust_kmh=37.1, cloud_low_pct=10.0),
        }
        res = score_hour("11:00", rows, self.sectors, [600.0], [], False, 20, self.cfg)
        self.assertTrue(res["gfs_gust_ignored"])
        self.assertFalse(res["gust_consensus_breach"])
        self.assertEqual(res["max_gust_kmh"], 32.4)
        self.assertEqual(res["raw_max_gust_kmh"], 37.1)
        self.assertEqual(res["status"], "MARGINAL")

    def test_confirmed_hard_gust_forces_no_go(self) -> None:
        rows = {
            "meteofrance_arome_france": _model_row(
                wind_kmh=15.0, gust_kmh=28.0, cloud_low_pct=10.0
            ),
            "icon_d2": _model_row(wind_kmh=18.0, gust_kmh=34.0, cloud_low_pct=10.0),
            "ecmwf_ifs025": _model_row(wind_kmh=16.0, gust_kmh=33.0, cloud_low_pct=10.0),
            "gfs_seamless": _model_row(wind_kmh=19.0, gust_kmh=38.0, cloud_low_pct=10.0),
        }
        res = score_hour("12:00", rows, self.sectors, [600.0], [], False, 20, self.cfg)
        self.assertFalse(res["gfs_gust_ignored"])
        self.assertTrue(res["gust_consensus_breach"])
        self.assertEqual(res["status"], "NO_GO")


class TestWindowsAndSummary(unittest.TestCase):
    def setUp(self) -> None:
        self.cfg = ScoringConfig()

    def _hour_entry(
        self,
        hour: str,
        status: str,
        *,
        fog_locked: bool = False,
        vis: float = 70.0,
        cloud: float = 30.0,
        aero: float = 75.0,
        comb: float = 70.0,
        feas: float = 68.0,
        ceiling_limit: bool = False,
    ) -> dict[str, object]:
        return {
            "hour": hour,
            "status": status,
            "aerology_score": aero,
            "visibility_score": vis,
            "combined_score": comb,
            "feasibility_score": feas,
            "fog_locked": fog_locked,
            "ceiling_limit": ceiling_limit,
            "arome_missing": False,
            "cloud_low_eff_pct": cloud,
        }

    def test_merge_flyable_windows_splits_gaps(self) -> None:
        hours = [
            self._hour_entry("10:00", "NO_GO"),
            self._hour_entry("11:00", "MARGINAL"),
            self._hour_entry("12:00", "GO"),
            self._hour_entry("13:00", "NO_GO"),
            self._hour_entry("14:00", "MARGINAL"),
        ]
        windows = merge_flyable_windows(hours, include_soup_only=False)
        self.assertEqual([w["label"] for w in windows], ["11:00-13:00", "14:00-15:00"])
        self.assertEqual(windows[0]["best_status"], "GO")

    def test_summarize_site_sustained_clear_window(self) -> None:
        site = {
            "hours": [
                self._hour_entry("11:00", "MARGINAL"),
                self._hour_entry("12:00", "GO"),
                self._hour_entry("13:00", "NO_GO"),
            ]
        }
        summary = summarize_site(site, self.cfg)
        self.assertTrue(summary["flyable"])
        self.assertTrue(summary["has_clear_window"])
        self.assertTrue(summary["has_sustained_clear_window"])
        self.assertEqual(summary["max_clear_hours"], 2)
        self.assertEqual(summary["best_status"], "GO")

    def test_summarize_site_isolated_clear_window(self) -> None:
        site = {"hours": [self._hour_entry("14:00", "MARGINAL")]}
        summary = summarize_site(site, self.cfg)
        self.assertTrue(summary["flyable"])
        self.assertTrue(summary["has_clear_window"])
        self.assertFalse(summary["has_sustained_clear_window"])
        self.assertEqual(summary["max_clear_hours"], 1)

    def test_summarize_site_no_flyable_hours(self) -> None:
        site = {"hours": [self._hour_entry("10:00", "NO_GO")]}
        summary = summarize_site(site, self.cfg)
        self.assertFalse(summary["flyable"])
        self.assertEqual(summary["best_status"], "NO_GO")


def _make_dataset(forecasts: dict) -> dict:
    """Build a minimal score_dataset input with one site using the given forecasts dict."""
    return {
        "date": "2026-01-01",
        "window": "10h-17h",
        "sites": [
            {
                "name": "Test Site",
                "country": "FR",
                "drive_min": 30,
                "official": True,
                "xc_star": False,
                "sectors": [{"min_deg": 202.5, "max_deg": 247.5, "role": "primary"}],
                "forecasts": forecasts,
            }
        ],
    }


class TestScoreDatasetMissingModels(unittest.TestCase):
    """Issue #13: absent EXPECTED_MODELS keys must be counted in low_confidence."""

    def setUp(self) -> None:
        self.cfg = ScoringConfig()

    def _scored_site(self, forecasts: dict) -> dict:
        return score_dataset(_make_dataset(forecasts), self.cfg)["sites"][0]

    def _one_hour_forecast(self, model: str) -> list:
        return [_valid_row("12:00")]

    def test_all_expected_models_present_no_low_confidence(self) -> None:
        """Four EXPECTED_MODELS all present → low_confidence False, missing_expected empty."""
        forecasts = {
            m: [_valid_row("12:00")]
            for m in ["meteofrance_arome_france", "icon_d2", "ecmwf_ifs025", "gfs_seamless"]
        }
        site = self._scored_site(forecasts)
        self.assertFalse(site["low_confidence"])
        self.assertEqual(site["missing_expected_models"], [])

    def test_one_absent_expected_model_not_low_confidence(self) -> None:
        """One absent EXPECTED_MODEL (below low_conf_max_failed_models=2) → not low_confidence."""
        forecasts = {
            m: [_valid_row("12:00")]
            for m in ["meteofrance_arome_france", "icon_d2", "ecmwf_ifs025"]
        }
        site = self._scored_site(forecasts)
        self.assertIn("gfs_seamless", site["missing_expected_models"])
        self.assertFalse(site["low_confidence"])

    def test_two_absent_expected_models_triggers_low_confidence(self) -> None:
        """Two absent EXPECTED_MODELS (>= low_conf_max_failed_models=2) → low_confidence True."""
        forecasts = {m: [_valid_row("12:00")] for m in ["meteofrance_arome_france", "icon_d2"]}
        site = self._scored_site(forecasts)
        self.assertIn("ecmwf_ifs025", site["missing_expected_models"])
        self.assertIn("gfs_seamless", site["missing_expected_models"])
        self.assertTrue(site["low_confidence"])

    def test_one_failed_one_absent_triggers_low_confidence(self) -> None:
        """One erroring model + one absent EXPECTED_MODEL → combined count >= 2 → low_confidence."""
        forecasts = {
            "meteofrance_arome_france": [_valid_row("12:00")],
            "icon_d2": [_valid_row("12:00")],
            "ecmwf_ifs025": {"error": "timeout"},
            # gfs_seamless absent
        }
        site = self._scored_site(forecasts)
        self.assertIn("ecmwf_ifs025", site["failed_models"])
        self.assertIn("gfs_seamless", site["missing_expected_models"])
        self.assertTrue(site["low_confidence"])

    def test_missing_expected_models_distinct_from_failed_models(self) -> None:
        """Absent keys must appear in missing_expected_models, not failed_models."""
        forecasts = {
            "meteofrance_arome_france": [_valid_row("12:00")],
            "icon_d2": [_valid_row("12:00")],
            # ecmwf_ifs025 and gfs_seamless absent
        }
        site = self._scored_site(forecasts)
        self.assertNotIn("ecmwf_ifs025", site["failed_models"])
        self.assertNotIn("gfs_seamless", site["failed_models"])
        self.assertIn("ecmwf_ifs025", site["missing_expected_models"])
        self.assertIn("gfs_seamless", site["missing_expected_models"])

    def test_hour_level_low_confidence_propagated_from_dataset(self) -> None:
        """When low_confidence is True at site level, each scored hour must reflect it."""
        forecasts = {m: [_valid_row("12:00")] for m in ["meteofrance_arome_france", "icon_d2"]}
        site = self._scored_site(forecasts)
        self.assertTrue(site["low_confidence"])
        for h in site["hours"]:
            self.assertTrue(h["low_confidence"], f"hour {h['hour']} missing low_confidence=True")


class TestMarginalReasons(unittest.TestCase):
    """Issue #17: MARGINAL hours must explain why GO was not reached."""

    def setUp(self) -> None:
        self.cfg = ScoringConfig()
        self.sectors = [{"min_deg": 202.5, "max_deg": 247.5, "role": "primary"}]

    def _base_models(
        self,
        *,
        wind: float = 15.0,
        gust: float = 20.0,
        cloud: float = 15.0,
    ) -> dict[str, dict]:
        return {
            m: _valid_row("12:00", wind_kmh=wind, gust_kmh=gust, cloud_low_pct=cloud)
            for m in ("meteofrance_arome_france", "icon_d2", "ecmwf_ifs025", "gfs_seamless")
        }

    def test_go_hour_has_empty_marginal_reasons(self) -> None:
        res = score_hour(
            "12:00",
            self._base_models(),
            self.sectors,
            prev_pbl_values=[],
            failed_models=[],
            low_confidence=False,
            drive_min=15,
            cfg=self.cfg,
        )
        self.assertEqual(res["status"], "GO")
        self.assertEqual(res["marginal_reasons"], [])

    def test_gust_warn_sets_marginal_reason(self) -> None:
        res = score_hour(
            "12:00",
            self._base_models(gust=29.0),
            self.sectors,
            prev_pbl_values=[],
            failed_models=[],
            low_confidence=False,
            drive_min=15,
            cfg=self.cfg,
        )
        self.assertEqual(res["status"], "MARGINAL")
        self.assertIn("gust_warn", res["marginal_reasons"])

    def test_weather_reasons_precede_reliability_reasons(self) -> None:
        models = self._base_models(gust=29.0)
        models.pop("meteofrance_arome_france")
        res = score_hour(
            "12:00",
            models,
            self.sectors,
            prev_pbl_values=[],
            failed_models=["meteofrance_arome_france"],
            low_confidence=False,
            drive_min=15,
            cfg=self.cfg,
        )
        self.assertEqual(res["status"], "MARGINAL")
        self.assertIn("gust_warn", res["marginal_reasons"])
        self.assertIn("arome_missing", res["marginal_reasons"])
        self.assertLess(
            res["marginal_reasons"].index("gust_warn"),
            res["marginal_reasons"].index("arome_missing"),
        )

    def test_merge_flyable_windows_aggregates_marginal_reasons(self) -> None:
        hours = [
            {
                "hour": "11:00",
                "status": "MARGINAL",
                "aerology_score": 60.0,
                "visibility_score": 70.0,
                "combined_score": 60.0,
                "feasibility_score": 60.0,
                "fog_locked": False,
                "ceiling_limit": False,
                "arome_missing": False,
                "marginal_reasons": ["gust_warn"],
            },
            {
                "hour": "12:00",
                "status": "MARGINAL",
                "aerology_score": 60.0,
                "visibility_score": 70.0,
                "combined_score": 60.0,
                "feasibility_score": 60.0,
                "fog_locked": False,
                "ceiling_limit": False,
                "arome_missing": True,
                "marginal_reasons": ["gust_warn", "arome_missing"],
            },
        ]
        windows = merge_flyable_windows(hours, include_soup_only=False)
        self.assertEqual(windows[0]["marginal_reasons"], ["gust_warn", "arome_missing"])


if __name__ == "__main__":
    unittest.main()
