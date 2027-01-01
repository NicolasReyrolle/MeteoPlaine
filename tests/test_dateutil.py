# SPDX-License-Identifier: AGPL-3.0-or-later

"""Unit tests for meteoplaine._dateutil.parse_date."""

from __future__ import annotations

import datetime
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

SRC_DIR = Path(__file__).resolve().parents[1] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from meteoplaine._dateutil import parse_date

_TODAY = datetime.date(2026, 7, 10)
_TODAY_ISO = "2026-07-10"


def _patched_today(offset: int = 0) -> str:
    """Call parse_date with today patched to _TODAY."""
    with patch("meteoplaine._dateutil.datetime") as mock_dt:
        mock_dt.date.today.return_value = _TODAY
        mock_dt.timedelta = datetime.timedelta
        return parse_date(f"D+{offset}" if offset else "D")


class TestParseDateAbsolute(unittest.TestCase):
    def test_valid_iso_date_returned_unchanged(self) -> None:
        self.assertEqual(parse_date("2026-12-20"), "2026-12-20")

    def test_invalid_format_raises(self) -> None:
        for bad in ("20261220", "2026-1-5", "2026/12/20", "not-a-date"):
            with self.subTest(value=bad), self.assertRaises(ValueError):
                parse_date(bad)

    def test_invalid_calendar_date_raises(self) -> None:
        for bad in ("2026-02-30", "2026-13-01", "2026-00-10"):
            with self.subTest(value=bad), self.assertRaises(ValueError):
                parse_date(bad)


class TestParseDateAliases(unittest.TestCase):
    def test_today_resolves_to_today(self) -> None:
        with patch("meteoplaine._dateutil.datetime") as mock_dt:
            mock_dt.date.today.return_value = _TODAY
            mock_dt.timedelta = datetime.timedelta
            self.assertEqual(parse_date("today"), _TODAY_ISO)

    def test_tomorrow_resolves_to_today_plus_one(self) -> None:
        with patch("meteoplaine._dateutil.datetime") as mock_dt:
            mock_dt.date.today.return_value = _TODAY
            mock_dt.timedelta = datetime.timedelta
            self.assertEqual(parse_date("tomorrow"), "2026-07-11")


class TestParseDateRelative(unittest.TestCase):
    def test_D_resolves_to_today(self) -> None:
        with patch("meteoplaine._dateutil.datetime") as mock_dt:
            mock_dt.date.today.return_value = _TODAY
            mock_dt.timedelta = datetime.timedelta
            self.assertEqual(parse_date("D"), _TODAY_ISO)

    def test_D_lowercase_resolves_to_today(self) -> None:
        with patch("meteoplaine._dateutil.datetime") as mock_dt:
            mock_dt.date.today.return_value = _TODAY
            mock_dt.timedelta = datetime.timedelta
            self.assertEqual(parse_date("d"), _TODAY_ISO)

    def test_D_plus_zero_resolves_to_today(self) -> None:
        with patch("meteoplaine._dateutil.datetime") as mock_dt:
            mock_dt.date.today.return_value = _TODAY
            mock_dt.timedelta = datetime.timedelta
            self.assertEqual(parse_date("D+0"), _TODAY_ISO)

    def test_D_plus_one_resolves_to_tomorrow(self) -> None:
        with patch("meteoplaine._dateutil.datetime") as mock_dt:
            mock_dt.date.today.return_value = _TODAY
            mock_dt.timedelta = datetime.timedelta
            self.assertEqual(parse_date("D+1"), "2026-07-11")

    def test_D_plus_three_resolves_correctly(self) -> None:
        with patch("meteoplaine._dateutil.datetime") as mock_dt:
            mock_dt.date.today.return_value = _TODAY
            mock_dt.timedelta = datetime.timedelta
            self.assertEqual(parse_date("D+3"), "2026-07-13")

    def test_D_plus_large_offset(self) -> None:
        with patch("meteoplaine._dateutil.datetime") as mock_dt:
            mock_dt.date.today.return_value = _TODAY
            mock_dt.timedelta = datetime.timedelta
            self.assertEqual(parse_date("D+10"), "2026-07-20")

    def test_invalid_relative_format_raises(self) -> None:
        for bad in ("D-1", "D+", "D+1+2", "D1"):
            with self.subTest(value=bad), self.assertRaises(ValueError):
                parse_date(bad)


if __name__ == "__main__":
    unittest.main()
