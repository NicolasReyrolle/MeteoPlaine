from __future__ import annotations

import io
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path

SRC_DIR = Path(__file__).resolve().parents[1] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from meteoplaine._output import print_recommendations, print_verbose
from meteoplaine.score import (
    ScoringConfig,
    angle_in_sector,
    circular_distance_to_sector,
    effective_gusts,
    effective_low_cloud,
    merge_flyable_windows,
    parse_sectors,
    score_dataset,
    score_hour,
    sector_score,
    summarize_site,
    wind_score,
)


def _model_row(
    wind_kmh: float = 14.0,
    gust_kmh: float = 18.0,
    dir_deg: float = 225.0,
    precip_mm: float = 0.0,
    cloud_low_pct: float = 20.0,
    pbl_m: float | None = 800.0,
) -> dict[str, float | None]:
    return {
        "hour": "12:00",
        "wind_kmh": wind_kmh,
        "gust_kmh": gust_kmh,
        "dir_deg": dir_deg,
        "precip_mm": precip_mm,
        "cloud_low_pct": cloud_low_pct,
        "pbl_m": pbl_m,
    }


def _all_models(**kwargs: float | None) -> dict[str, dict[str, float | None]]:
    return {
        "meteofrance_arome_france": _model_row(**kwargs),
        "icon_d2": _model_row(**kwargs),
        "ecmwf_ifs025": _model_row(**kwargs),
        "gfs_seamless": _model_row(**kwargs),
    }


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
            "icon_d2": _model_row(
                wind_kmh=14.0, gust_kmh=18.0, dir_deg=225.0, cloud_low_pct=86.0
            ),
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
            "icon_d2": _model_row(
                wind_kmh=6.0, gust_kmh=8.0, dir_deg=225.0, cloud_low_pct=86.0
            ),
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
            "icon_d2": [
                _valid_row("12:00", wind_kmh=14.0, gust_kmh=18.0, cloud_low_pct=86.0)
            ],
            "ecmwf_ifs025": [
                _valid_row("12:00", wind_kmh=14.0, gust_kmh=18.0, cloud_low_pct=76.0)
            ],
            "gfs_seamless": [
                _valid_row("12:00", wind_kmh=14.0, gust_kmh=18.0, cloud_low_pct=10.0)
            ],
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
            "meteofrance_arome_france": _model_row(wind_kmh=14.0, gust_kmh=20.0, cloud_low_pct=10.0),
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
            "meteofrance_arome_france": _model_row(wind_kmh=13.0, gust_kmh=23.0, cloud_low_pct=10.0),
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
            "meteofrance_arome_france": _model_row(wind_kmh=15.0, gust_kmh=28.0, cloud_low_pct=10.0),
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


def _null_row(hour: str) -> dict[str, object]:
    return {
        "hour": hour,
        "wind_kmh": None,
        "gust_kmh": None,
        "dir_deg": None,
        "precip_mm": None,
        "cloud_low_pct": None,
        "pbl_m": None,
    }


def _valid_row(
    hour: str,
    wind_kmh: float = 15.0,
    gust_kmh: float = 18.0,
    dir_deg: float = 225.0,
    precip_mm: float = 0.0,
    cloud_low_pct: float = 15.0,
    pbl_m: float = 800.0,
) -> dict[str, object]:
    return {
        "hour": hour,
        "wind_kmh": wind_kmh,
        "gust_kmh": gust_kmh,
        "dir_deg": dir_deg,
        "precip_mm": precip_mm,
        "cloud_low_pct": cloud_low_pct,
        "pbl_m": pbl_m,
    }


class TestNullModelsHandling(unittest.TestCase):
    def setUp(self) -> None:
        self.cfg = ScoringConfig()

    def _dataset(self, forecasts: dict[str, object]) -> dict[str, object]:
        return {
            "date": "2026-12-26",
            "window": "10h-17h",
            "sites": [
                {
                    "name": "Site Test",
                    "country": "FR",
                    "drive_min": 25,
                    "official": True,
                    "xc_star": False,
                    "sectors": [{"min_deg": 202.5, "max_deg": 247.5, "role": "primary"}],
                    "forecasts": forecasts,
                }
            ],
        }

    def test_arome_only_all_null_is_unavailable_not_failed(self) -> None:
        data = self._dataset(
            {
                "meteofrance_arome_france": [_null_row("12:00"), _null_row("13:00")],
                "icon_d2": [_valid_row("12:00"), _valid_row("13:00")],
                "ecmwf_ifs025": [_valid_row("12:00"), _valid_row("13:00")],
                "gfs_seamless": [_valid_row("12:00"), _valid_row("13:00")],
            }
        )
        scored = score_dataset(data, self.cfg)
        site = scored["sites"][0]

        self.assertEqual(site["failed_models"], [])
        self.assertEqual(site["unavailable_models"], ["meteofrance_arome_france"])
        self.assertEqual(site["missing_expected_models"], ["meteofrance_arome_france"])
        self.assertFalse(site["low_confidence"])
        self.assertFalse(site["no_meso_models"])
        self.assertFalse(site["reduced_confidence"])

        h = site["hours"][0]
        self.assertTrue(h["arome_missing"])
        self.assertFalse(h["no_meso_models"])
        self.assertNotIn("meteofrance_arome_france", h["models_used"])
        self.assertGreater(h["aerology_score"], 85.0)
        self.assertEqual(h["status"], "MARGINAL")

    def test_arome_and_icon_all_null_allows_go_with_reduced_confidence(self) -> None:
        data = self._dataset(
            {
                "meteofrance_arome_france": [_null_row("12:00"), _null_row("13:00")],
                "icon_d2": [_null_row("12:00"), _null_row("13:00")],
                "ecmwf_ifs025": [_valid_row("12:00"), _valid_row("13:00")],
                "gfs_seamless": [_valid_row("12:00"), _valid_row("13:00")],
            }
        )
        scored = score_dataset(data, self.cfg)
        self.assertTrue(scored["no_meso_models"])
        self.assertTrue(scored["reduced_confidence"])
        self.assertEqual(
            scored["unavailable_models"],
            ["icon_d2", "meteofrance_arome_france"],
        )

        site = scored["sites"][0]
        self.assertEqual(site["failed_models"], [])
        self.assertEqual(
            site["unavailable_models"],
            ["icon_d2", "meteofrance_arome_france"],
        )
        self.assertFalse(site["low_confidence"])
        self.assertTrue(site["no_meso_models"])
        self.assertTrue(site["reduced_confidence"])

        h = site["hours"][0]
        self.assertEqual(h["models_used"], ["ecmwf_ifs025", "gfs_seamless"])
        self.assertTrue(h["transition_established"])
        self.assertTrue(h["no_meso_models"])
        self.assertTrue(h["reduced_confidence"])
        self.assertGreater(h["aerology_score"], 85.0)
        self.assertEqual(h["status"], "GO")

        buf = io.StringIO()
        with redirect_stdout(buf):
            print_recommendations(scored, self.cfg)
        out = buf.getvalue()
        self.assertIn("[ATTENTION] Prevision long terme / confiance reduite", out)
        self.assertIn("CONFIANCE_REDUITE | SANS_MESO", out)
        self.assertIn("1. Site Test", out)
        self.assertNotIn("Donnees incompletes (non classes)", out)

        vbuf = io.StringIO()
        with redirect_stdout(vbuf):
            print_verbose(scored)
        vout = vbuf.getvalue()
        self.assertIn("[ATTENTION] Prevision long terme / confiance reduite", vout)
        self.assertIn("[UNAVAIL:icon_d2,meteofrance_arome_france]", vout)
        self.assertIn("[CONFIANCE_REDUITE | SANS_MESO]", vout)

    def test_partial_null_rows_keeps_valid_hours(self) -> None:
        data = self._dataset(
            {
                "meteofrance_arome_france": [_null_row("12:00"), _valid_row("13:00")],
                "icon_d2": [_valid_row("12:00"), _valid_row("13:00")],
                "ecmwf_ifs025": [_valid_row("12:00"), _valid_row("13:00")],
                "gfs_seamless": [_valid_row("12:00"), _valid_row("13:00")],
            }
        )
        scored = score_dataset(data, self.cfg)
        site = scored["sites"][0]
        self.assertEqual(site["unavailable_models"], [])
        self.assertNotIn("meteofrance_arome_france", site["hours"][0]["models_used"])
        self.assertIn("meteofrance_arome_france", site["hours"][1]["models_used"])

    def test_null_meso_plus_one_technical_error_keeps_low_conf_false(self) -> None:
        data = self._dataset(
            {
                "meteofrance_arome_france": [_null_row("12:00")],
                "icon_d2": [_null_row("12:00")],
                "ecmwf_ifs025": {"error": "timeout"},
                "gfs_seamless": [_valid_row("12:00")],
            }
        )
        scored = score_dataset(data, self.cfg)
        site = scored["sites"][0]
        self.assertEqual(site["failed_models"], ["ecmwf_ifs025"])
        self.assertEqual(
            site["unavailable_models"],
            ["icon_d2", "meteofrance_arome_france"],
        )
        self.assertFalse(site["low_confidence"])
        self.assertTrue(site["no_meso_models"])

    def test_score_hour_skips_none_wind_and_dir_values(self) -> None:
        sectors = [{"min_deg": 202.5, "max_deg": 247.5, "role": "primary"}]
        rows = {
            "meteofrance_arome_france": {
                "hour": "12:00",
                "wind_kmh": None,
                "gust_kmh": None,
                "dir_deg": None,
                "precip_mm": None,
                "cloud_low_pct": None,
                "pbl_m": None,
            },
            "ecmwf_ifs025": _valid_row("12:00", wind_kmh=15.0, gust_kmh=18.0, dir_deg=225.0),
            "gfs_seamless": _valid_row("12:00", wind_kmh=15.0, gust_kmh=18.0, dir_deg=225.0),
        }
        res = score_hour("12:00", rows, sectors, [600.0], [], False, 20, self.cfg)
        self.assertEqual(res["dir_score"], 100.0)
        self.assertGreater(res["aerology_score"], 80.0)


class TestCeilingMarginAndPlafondLimite(unittest.TestCase):
    def setUp(self) -> None:
        self.cfg = ScoringConfig()
        self.sectors = [{"min_deg": 202.5, "max_deg": 247.5, "role": "primary"}]

    def _rows_with_lcl(
        self,
        *,
        model_elevation_m: float | None = 350.0,
        temp_c: float | None = 12.0,
        dewpoint_c: float | None = 10.0,
        pbl_m: float | None = 800.0,
        cloud_low_pct: float = 15.0,
    ) -> dict[str, dict[str, object]]:
        row_base: dict[str, object] = {
            "hour": "12:00",
            "wind_kmh": 15.0,
            "gust_kmh": 18.0,
            "dir_deg": 225.0,
            "precip_mm": 0.0,
            "cloud_low_pct": cloud_low_pct,
            "pbl_m": pbl_m,
            "temp_c": temp_c,
            "dewpoint_c": dewpoint_c,
        }
        if model_elevation_m is not None:
            row_base["model_elevation_m"] = model_elevation_m
        return {
            "meteofrance_arome_france": dict(row_base),
            "icon_d2": dict(row_base),
            "ecmwf_ifs025": dict(row_base),
            "gfs_seamless": dict(row_base),
        }

    def test_margin_above_100m_is_go_and_not_limited(self) -> None:
        # model_elev 350 + LCL 125*(12-10)=250 -> 600m MSL; takeoff 420m -> margin 180m
        rows = self._rows_with_lcl(model_elevation_m=350.0, temp_c=12.0, dewpoint_c=10.0)
        res = score_hour(
            "12:00", rows, self.sectors, [600.0], [], False, 20, self.cfg,
            takeoff_elevation_m=420.0,
        )
        self.assertEqual(res["ceiling_margin_m"], 180.0)
        self.assertEqual(res["ceiling_margin_source"], "lcl")
        self.assertFalse(res["ceiling_margin_low"])
        self.assertFalse(res["ceiling_margin_critical"])
        self.assertFalse(res["ceiling_limit"])
        self.assertEqual(res["status"], "GO")

    def test_margin_between_50m_and_100m_is_marginal_and_penalized(self) -> None:
        # model_elev 370 + LCL 125*(10-9)=125 -> 495m MSL; takeoff 420m -> margin 75m
        ideal_rows = self._rows_with_lcl(model_elevation_m=370.0, temp_c=12.0, dewpoint_c=10.0)
        ideal = score_hour(
            "12:00", ideal_rows, self.sectors, [600.0], [], False, 20, self.cfg,
            takeoff_elevation_m=420.0,
        )
        marg_rows = self._rows_with_lcl(model_elevation_m=370.0, temp_c=10.0, dewpoint_c=9.0)
        marg = score_hour(
            "12:00", marg_rows, self.sectors, [600.0], [], False, 20, self.cfg,
            takeoff_elevation_m=420.0,
        )
        self.assertEqual(marg["ceiling_margin_m"], 75.0)
        self.assertTrue(marg["ceiling_margin_low"])
        self.assertFalse(marg["ceiling_margin_critical"])
        self.assertTrue(marg["ceiling_limit"])
        self.assertEqual(marg["status"], "MARGINAL")
        self.assertLess(marg["combined_score"], ideal["combined_score"])

    def test_margin_below_50m_forces_no_go(self) -> None:
        # model_elev 320 + LCL 125*(10-9)=125 -> 445m MSL; takeoff 420m -> margin 25m
        rows = self._rows_with_lcl(model_elevation_m=320.0, temp_c=10.0, dewpoint_c=9.0)
        res = score_hour(
            "12:00", rows, self.sectors, [600.0], [], False, 20, self.cfg,
            takeoff_elevation_m=420.0,
        )
        self.assertEqual(res["ceiling_margin_m"], 25.0)
        self.assertTrue(res["ceiling_margin_low"])
        self.assertTrue(res["ceiling_margin_critical"])
        self.assertTrue(res["ceiling_limit"])
        self.assertEqual(res["status"], "NO_GO")

    def test_pbl_fallback_when_temp_and_dewpoint_missing(self) -> None:
        # model_elev 300 + pbl 200 = 500m MSL; takeoff 420m -> margin 80m
        rows = self._rows_with_lcl(
            model_elevation_m=300.0, temp_c=None, dewpoint_c=None, pbl_m=200.0
        )
        res = score_hour(
            "12:00", rows, self.sectors, [180.0], [], False, 20, self.cfg,
            takeoff_elevation_m=420.0,
        )
        self.assertEqual(res["ceiling_margin_m"], 80.0)
        self.assertEqual(res["ceiling_margin_source"], "pbl")
        self.assertEqual(res["status"], "MARGINAL")
        self.assertTrue(res["ceiling_limit"])

    def test_missing_elevation_warnings_name_site_and_model(self) -> None:
        row_ok = {
            "hour": "12:00",
            "wind_kmh": 15.0,
            "gust_kmh": 18.0,
            "dir_deg": 225.0,
            "precip_mm": 0.0,
            "cloud_low_pct": 15.0,
            "pbl_m": 800.0,
            "temp_c": 12.0,
            "dewpoint_c": 10.0,
            "model_elevation_m": 350.0,
        }
        row_no_elev = dict(row_ok)
        del row_no_elev["model_elevation_m"]
        data = {
            "date": "2026-12-26",
            "window": "10h-17h",
            "sites": [
                {
                    "name": "Site Sans Elev Deco",
                    "country": "FR",
                    "drive_min": 20,
                    "official": True,
                    "xc_star": False,
                    "sectors": self.sectors,
                    "forecasts": {
                        "meteofrance_arome_france": [dict(row_ok)],
                        "icon_d2": [dict(row_ok)],
                        "ecmwf_ifs025": [dict(row_ok)],
                        "gfs_seamless": [dict(row_ok)],
                    },
                },
                {
                    "name": "Site Elev Modele Partielle",
                    "country": "FR",
                    "drive_min": 25,
                    "elevation_m": 420,
                    "official": True,
                    "xc_star": False,
                    "sectors": self.sectors,
                    "forecasts": {
                        "meteofrance_arome_france": [dict(row_ok)],
                        "icon_d2": [dict(row_no_elev)],
                        "ecmwf_ifs025": [dict(row_ok)],
                        "gfs_seamless": [dict(row_ok)],
                    },
                },
            ],
        }
        scored = score_dataset(data, self.cfg)
        self.assertEqual(scored["sites_missing_elevation"], ["Site Sans Elev Deco"])
        self.assertEqual(
            scored["missing_model_elevations"],
            {"Site Elev Modele Partielle": ["icon_d2"]},
        )

        # Site without takeoff elevation stays neutral (GO)
        site_no_elev = next(s for s in scored["sites"] if s["name"] == "Site Sans Elev Deco")
        self.assertTrue(site_no_elev["elevation_missing"])
        self.assertIsNone(site_no_elev["hours"][0]["ceiling_margin_m"])
        self.assertEqual(site_no_elev["hours"][0]["status"], "GO")

        buf = io.StringIO()
        with redirect_stdout(buf):
            print_recommendations(scored, self.cfg)
        out = buf.getvalue()
        self.assertIn("Site Sans Elev Deco", out)
        self.assertIn("elevation_m", out)
        self.assertIn("Site Elev Modele Partielle (icon_d2)", out)

    def test_plafond_limite_section_and_tag_are_displayed(self) -> None:
        # model_elev 370 + LCL 125*(10-9)=125 -> 495m MSL; takeoff 420m -> margin 75m
        rows = self._rows_with_lcl(model_elevation_m=370.0, temp_c=10.0, dewpoint_c=9.0)
        data = {
            "date": "2026-12-26",
            "window": "10h-17h",
            "sites": [
                {
                    "name": "Sion-Vaudemont",
                    "country": "FR",
                    "drive_min": 40,
                    "elevation_m": 420,
                    "official": True,
                    "xc_star": False,
                    "sectors": self.sectors,
                    "forecasts": {m: [dict(r)] for m, r in rows.items()},
                }
            ],
        }
        scored = score_dataset(data, self.cfg)
        buf = io.StringIO()
        with redirect_stdout(buf):
            print_recommendations(scored, self.cfg)
        out = buf.getvalue()
        self.assertIn("Plafond limite uniquement (1)", out)
        self.assertIn("PLAFOND_LIMITE", out)
        self.assertIn("Sion-Vaudemont", out)


if __name__ == "__main__":
    unittest.main()
