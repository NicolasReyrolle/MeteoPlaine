from __future__ import annotations

import json
import sys
import time
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch

SRC_DIR = Path(__file__).resolve().parents[1] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from meteoplaine.run import DEFAULT_MAX_AGE_HOURS, ensure_forecast, forecast_path, is_stale


class TestForecastPath(unittest.TestCase):
    def test_returns_expected_filename(self) -> None:
        p = forecast_path("2026-12-20", Path("forecasts"))
        self.assertEqual(p, Path("forecasts") / "meteo_plaine_2026-12-20.json")


class TestIsStale(unittest.TestCase):
    def test_missing_file_is_stale(self) -> None:
        self.assertTrue(is_stale(Path("nonexistent_file_xyz.json"), 3.0))

    def test_fresh_file_is_not_stale(self, tmp_path: Path = None) -> None:  # type: ignore[assignment]
        import tempfile

        with tempfile.NamedTemporaryFile(delete=False, suffix=".json") as f:
            p = Path(f.name)
        try:
            self.assertFalse(is_stale(p, DEFAULT_MAX_AGE_HOURS))
        finally:
            p.unlink(missing_ok=True)

    def test_old_file_is_stale(self) -> None:
        import tempfile

        with tempfile.NamedTemporaryFile(delete=False, suffix=".json") as f:
            p = Path(f.name)
        try:
            old_mtime = time.time() - 4 * 3600
            import os

            os.utime(p, (old_mtime, old_mtime))
            self.assertTrue(is_stale(p, 3.0))
        finally:
            p.unlink(missing_ok=True)

    def test_max_age_zero_always_stale(self) -> None:
        import tempfile

        with tempfile.NamedTemporaryFile(delete=False, suffix=".json") as f:
            p = Path(f.name)
        try:
            self.assertTrue(is_stale(p, 0.0))
        finally:
            p.unlink(missing_ok=True)


def _minimal_site(name: str = "TestSite", drive_min: int = 30) -> dict[str, Any]:
    return {
        "name": name,
        "lat": 49.0,
        "lon": 6.0,
        "drive_min": drive_min,
        "sectors": [{"min_deg": 180.0, "max_deg": 270.0, "role": "primary"}],
    }


def _fake_fetch_all(
    sites: list[dict[str, Any]],
    models: list[str],
    date: str,
    start: int,
    end: int,
    **kwargs: Any,
) -> tuple[list[dict[str, Any]], int, int]:
    entries = [{"name": s["name"], "forecasts": {}} for s in sites]
    return entries, 1, 0


class TestEnsureForecast(unittest.TestCase):
    def test_writes_json_when_file_missing(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            forecasts_dir = Path(tmp)
            sites_path = forecasts_dir / "sites.json"
            sites_path.write_text(json.dumps([_minimal_site()]), encoding="utf-8")

            with patch("meteoplaine.run.fetch_all_forecasts", side_effect=_fake_fetch_all):
                out = ensure_forecast("2026-12-20", forecasts_dir, 3.0, sites_path=sites_path)

            self.assertTrue(out.exists())
            payload = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(payload["date"], "2026-12-20")
            self.assertEqual(len(payload["sites"]), 1)

    def test_returns_cached_file_without_fetching(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            forecasts_dir = Path(tmp)
            out = forecast_path("2026-12-20", forecasts_dir)
            out.write_text(json.dumps({"date": "2026-12-20", "sites": []}), encoding="utf-8")

            fetch_called = False

            def _should_not_be_called(*args: Any, **kwargs: Any) -> Any:
                nonlocal fetch_called
                fetch_called = True
                return [], 0, 0

            with patch("meteoplaine.run.fetch_all_forecasts", side_effect=_should_not_be_called):
                result = ensure_forecast("2026-12-20", forecasts_dir, 3.0)

            self.assertFalse(fetch_called)
            self.assertEqual(result, out)

    def test_max_drive_filters_sites(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            forecasts_dir = Path(tmp)
            sites_path = forecasts_dir / "sites.json"
            sites = [_minimal_site("Near", 30), _minimal_site("Far", 120)]
            sites_path.write_text(json.dumps(sites), encoding="utf-8")

            captured: list[list[dict[str, Any]]] = []

            def _capture(
                sites_arg: list[dict[str, Any]], *args: Any, **kwargs: Any
            ) -> tuple[list[dict[str, Any]], int, int]:
                captured.append(sites_arg)
                return _fake_fetch_all(sites_arg, *args, **kwargs)

            with patch("meteoplaine.run.fetch_all_forecasts", side_effect=_capture):
                ensure_forecast("2026-12-20", forecasts_dir, 3.0, sites_path=sites_path, max_drive=60)

            self.assertEqual(len(captured[0]), 1)
            self.assertEqual(captured[0][0]["name"], "Near")


if __name__ == "__main__":
    unittest.main()
