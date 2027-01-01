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

from meteoplaine._output import print_recommendations
from meteoplaine.score import ScoringConfig, score_dataset, score_hour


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
            "12:00",
            rows,
            self.sectors,
            [600.0],
            [],
            False,
            20,
            self.cfg,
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
            "12:00",
            ideal_rows,
            self.sectors,
            [600.0],
            [],
            False,
            20,
            self.cfg,
            takeoff_elevation_m=420.0,
        )
        marg_rows = self._rows_with_lcl(model_elevation_m=370.0, temp_c=10.0, dewpoint_c=9.0)
        marg = score_hour(
            "12:00",
            marg_rows,
            self.sectors,
            [600.0],
            [],
            False,
            20,
            self.cfg,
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
            "12:00",
            rows,
            self.sectors,
            [600.0],
            [],
            False,
            20,
            self.cfg,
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
            "12:00",
            rows,
            self.sectors,
            [180.0],
            [],
            False,
            20,
            self.cfg,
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
