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

from _score_helpers import all_models as _all_models
from _score_helpers import model_row as _model_row
from _score_helpers import null_row as _null_row
from _score_helpers import valid_row as _valid_row

from meteoplaine._output import print_recommendations, print_verbose
from meteoplaine.score import (
    ScoringConfig,
    is_transition_established,
    score_dataset,
    score_hour,
)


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


class TestPblAvailability(unittest.TestCase):
    def setUp(self) -> None:
        self.cfg = ScoringConfig()
        self.sectors = [{"min_deg": 202.5, "max_deg": 247.5, "role": "primary"}]

    def test_first_hour_without_prev_pbl_is_neutral_none(self) -> None:
        rows = _all_models(wind_kmh=14.0, pbl_m=500.0)
        established, strong_count, pbl_rising = is_transition_established(rows, [], self.cfg)
        self.assertTrue(established)
        self.assertEqual(strong_count, 4)
        self.assertIsNone(pbl_rising)

    def test_missing_pbl_returns_none_and_remains_non_blocking(self) -> None:
        rows = _all_models(wind_kmh=14.0, pbl_m=None)
        established, strong_count, pbl_rising = is_transition_established(rows, [600.0], self.cfg)
        self.assertTrue(established)
        self.assertEqual(strong_count, 4)
        self.assertIsNone(pbl_rising)

        res = score_hour("12:00", rows, self.sectors, [600.0], [], False, 20, self.cfg)
        self.assertFalse(res["pbl_available"])
        self.assertIsNone(res["pbl_rising"])
        self.assertTrue(res["transition_established"])
        self.assertEqual(res["status"], "GO")

    def test_gfs_only_pbl_marks_available_and_applies_tolerance(self) -> None:
        rows = _all_models(wind_kmh=14.0, pbl_m=None)
        rows["gfs_seamless"] = _model_row(wind_kmh=14.0, pbl_m=270.0)

        # prev 300 m (< established_min_m=400) → early-day check applies
        # 270 / 300 == 0.90 (exact default tolerance) -> pbl_rising=True
        res_ok = score_hour("12:00", rows, self.sectors, [300.0], [], False, 20, self.cfg)
        self.assertTrue(res_ok["pbl_available"])
        self.assertTrue(res_ok["pbl_rising"])
        self.assertTrue(res_ok["transition_established"])

        # 265 / 300 < 0.90 -> drop exceeds tolerance → early-day check blocks
        rows["gfs_seamless"] = _model_row(wind_kmh=14.0, pbl_m=265.0)
        res_drop = score_hour("12:00", rows, self.sectors, [300.0], [], False, 20, self.cfg)
        self.assertTrue(res_drop["pbl_available"])
        self.assertFalse(res_drop["pbl_rising"])
        self.assertFalse(res_drop["transition_established"])
        self.assertEqual(res_drop["status"], "MARGINAL")

    def test_custom_transition_pbl_min_ratio_is_honored(self) -> None:
        strict_cfg = ScoringConfig(transition_pbl_min_ratio=0.95)
        rows = _all_models(wind_kmh=14.0, pbl_m=None)
        # prev 300 m (< established_min_m=400) → early-day check applies with strict ratio
        rows["gfs_seamless"] = _model_row(wind_kmh=14.0, pbl_m=270.0)

        # 270 / 300 = 0.90 < 0.95 (strict) → pbl_rising=False
        established, _, pbl_rising = is_transition_established(rows, [300.0], strict_cfg)
        self.assertFalse(pbl_rising)
        self.assertFalse(established)

    def test_dataset_and_output_warn_when_pbl_missing(self) -> None:
        row_no_pbl = {"hour": "12:00", **_model_row(wind_kmh=15.0, gust_kmh=18.0, pbl_m=None)}
        data = {
            "date": "2026-12-27",
            "window": "10h-17h",
            "sites": [
                {
                    "name": "Site Sans PBL",
                    "country": "FR",
                    "drive_min": 30,
                    "official": True,
                    "xc_star": False,
                    "sectors": self.sectors,
                    "forecasts": {
                        "meteofrance_arome_france": [dict(row_no_pbl)],
                        "icon_d2": [dict(row_no_pbl)],
                        "ecmwf_ifs025": [dict(row_no_pbl)],
                        "gfs_seamless": {"error": "timeout"},
                    },
                }
            ],
        }
        scored = score_dataset(data, self.cfg)
        self.assertEqual(scored["sites_missing_pbl"], ["Site Sans PBL"])
        self.assertTrue(scored["sites"][0]["pbl_missing"])

        rec_buf = io.StringIO()
        with redirect_stdout(rec_buf):
            print_recommendations(scored, self.cfg)
        rec_out = rec_buf.getvalue()
        self.assertIn("[AVERTISSEMENT]", rec_out)
        self.assertIn("pbl_m", rec_out)
        self.assertIn("gfs_seamless", rec_out)
        self.assertIn("Site Sans PBL", rec_out)

        verb_buf = io.StringIO()
        with redirect_stdout(verb_buf):
            print_verbose(scored)
        verb_out = verb_buf.getvalue()
        self.assertIn("[PBL_MANQUANTE]", verb_out)
        self.assertIn("NO_PBL", verb_out)
        self.assertIn("pbl=n/a", verb_out)


if __name__ == "__main__":
    unittest.main()
