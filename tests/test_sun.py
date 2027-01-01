# SPDX-License-Identifier: AGPL-3.0-or-later
"""Unit tests for src/meteoplaine/_sun.py.

Reference UTC times verified against api.sunrise-sunset.org (±1 min).
Note: timeanddate.com displays local time (CET/CEST for France/Belgium);
all expected values here are UTC.
"""

from __future__ import annotations

import datetime
import sys
import unittest
from pathlib import Path

SRC_DIR = Path(__file__).resolve().parents[1] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from meteoplaine._sun import solar_window, sunrise_sunset


def _assert_time_close(
    tc: unittest.TestCase,
    actual: datetime.time,
    exp_h: int,
    exp_m: int,
    label: str,
    tol_min: int = 3,
) -> None:
    actual_min = actual.hour * 60 + actual.minute
    exp_min = exp_h * 60 + exp_m
    diff = abs(actual_min - exp_min)
    tc.assertLessEqual(
        diff,
        tol_min,
        f"{label}: got {actual.hour:02d}:{actual.minute:02d}, "
        f"expected ~{exp_h:02d}:{exp_m:02d} (diff={diff} min)",
    )


class TestSunriseSunset(unittest.TestCase):
    """Verify sunrise/sunset against api.sunrise-sunset.org UTC values (±3 min tolerance)."""

    def test_summer_solstice_volmerange(self) -> None:
        # 21 Jun 2025 — Volmerange-les-Mines (lat=49.442, lon=6.085)
        # api.sunrise-sunset.org UTC: sunrise 03:29, sunset 19:45
        date = datetime.date(2025, 6, 21)
        rise, sset = sunrise_sunset(date, 49.442, 6.085)
        _assert_time_close(self, rise, 3, 29, "summer sunrise UTC")
        _assert_time_close(self, sset, 19, 45, "summer sunset UTC")

    def test_winter_solstice_volmerange(self) -> None:
        # 21 Dec 2024 — Volmerange-les-Mines
        # api.sunrise-sunset.org UTC: sunrise 07:29, sunset 15:38
        date = datetime.date(2024, 12, 21)
        rise, sset = sunrise_sunset(date, 49.442, 6.085)
        _assert_time_close(self, rise, 7, 29, "winter sunrise UTC")
        _assert_time_close(self, sset, 15, 38, "winter sunset UTC")

    def test_equinox_volmerange(self) -> None:
        # 20 Mar 2025 — Volmerange-les-Mines
        # api.sunrise-sunset.org UTC: sunrise 05:37, sunset 17:48
        date = datetime.date(2025, 3, 20)
        rise, sset = sunrise_sunset(date, 49.442, 6.085)
        _assert_time_close(self, rise, 5, 37, "equinox sunrise UTC")
        _assert_time_close(self, sset, 17, 48, "equinox sunset UTC")

    def test_known_date_coo(self) -> None:
        # 1 May 2025 — Coo, Belgium (lat=50.391, lon=5.875)
        # api.sunrise-sunset.org UTC: sunrise 04:10, sunset 18:56
        date = datetime.date(2025, 5, 1)
        rise, sset = sunrise_sunset(date, 50.391, 5.875)
        _assert_time_close(self, rise, 4, 10, "Coo May sunrise UTC")
        _assert_time_close(self, sset, 18, 56, "Coo May sunset UTC")


class TestSolarWindow(unittest.TestCase):
    """Verify solar_window floor/ceil rounding and margin application."""

    def test_summer_window_volmerange(self) -> None:
        # 21 Jun 2025: sunrise 03:29 UTC, sunset 19:45 UTC
        # -30 min margin: open at 02:59 → floor=2; +30 min: close at 20:15 → ceil=21
        date = datetime.date(2025, 6, 21)
        start, end = solar_window(date, 49.442, 6.085)
        self.assertEqual(start, 2)
        self.assertEqual(end, 21)

    def test_winter_window_volmerange(self) -> None:
        # 21 Dec 2024: sunrise 07:29 UTC, sunset 15:38 UTC
        # -30 min: open at 06:59 → floor=6; +30 min: close at 16:08 → ceil=17
        date = datetime.date(2024, 12, 21)
        start, end = solar_window(date, 49.442, 6.085)
        self.assertEqual(start, 6)
        self.assertEqual(end, 17)

    def test_zero_margins(self) -> None:
        # 21 Jun 2025 no margins: sunrise 03:29 → floor=3, sunset 19:45 → ceil=20
        date = datetime.date(2025, 6, 21)
        start, end = solar_window(
            date, 49.442, 6.085, margin_before_sunrise_min=0, margin_after_sunset_min=0
        )
        self.assertEqual(start, 3)
        self.assertEqual(end, 20)

    def test_exact_hour_boundary(self) -> None:
        # 20 Mar 2025: sunset 17:48 UTC; margin 12 min → 18:00 → ceil(18*60/60) = 18
        date = datetime.date(2025, 3, 20)
        _, end = solar_window(date, 49.442, 6.085, margin_after_sunset_min=12)
        self.assertEqual(end, 18)

    def test_exact_hour_no_ceil(self) -> None:
        # When margin-adjusted sunset lands exactly on the hour, ceil = that hour (no +1).
        # 20 Mar 2025: sunset 17:48 UTC; margin 12 min → 18:00 exactly → end=18 (not 19)
        date = datetime.date(2025, 3, 20)
        _, end = solar_window(date, 49.442, 6.085, margin_after_sunset_min=12)
        self.assertEqual(end, 18)

    def test_window_start_clamped_at_zero(self) -> None:
        # Very large margins must not produce a negative start hour.
        date = datetime.date(2025, 6, 21)
        start, _ = solar_window(date, 49.442, 6.085, margin_before_sunrise_min=300)
        self.assertGreaterEqual(start, 0)

    def test_window_end_clamped_at_23(self) -> None:
        # Very large margins must not produce end_hour > 23.
        date = datetime.date(2025, 6, 21)
        _, end = solar_window(date, 49.442, 6.085, margin_after_sunset_min=300)
        self.assertLessEqual(end, 23)


if __name__ == "__main__":
    unittest.main()
