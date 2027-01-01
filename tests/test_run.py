# SPDX-License-Identifier: AGPL-3.0-or-later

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

import datetime
import os

from meteoplaine.run import DEFAULT_MAX_AGE_HOURS, ensure_forecast, forecast_path, is_stale, main


def _resolve_validate_path(path: Path, _flag: str) -> Path:
    del _flag
    return path.resolve()


class TestForecastPath(unittest.TestCase):
    def test_returns_expected_filename(self) -> None:
        p = forecast_path("2026-12-20", Path("forecasts"))
        self.assertEqual(p, Path("forecasts") / "meteo_plaine_2026-12-20.json")


class TestIsStale(unittest.TestCase):
    def test_missing_file_is_stale(self) -> None:
        self.assertTrue(is_stale(Path("nonexistent_file_xyz.json"), 3.0))

    def test_fresh_file_is_not_stale(self) -> None:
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
    _models: list[str],
    _date: str,
    _start: int,
    _end: int,
    **_kwargs: Any,
) -> tuple[list[dict[str, Any]], int, int]:
    del _models, _date, _start, _end, _kwargs
    entries: list[dict[str, Any]] = [{"name": s["name"], "forecasts": {}} for s in sites]
    return entries, 1, 0


class TestEnsureForecast(unittest.TestCase):
    def test_writes_json_when_file_missing(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            forecasts_dir = Path(tmp)
            sites_path = forecasts_dir / "sites.json"
            sites_path.write_text(json.dumps([_minimal_site()]), encoding="utf-8")

            with patch("meteoplaine.run.fetch_all_forecasts", side_effect=_fake_fetch_all):
                out = ensure_forecast(
                    "2026-12-20", forecasts_dir, 3.0, 10, 17, sites_path=sites_path
                )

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

            def _should_not_be_called(*_args: Any, **_kwargs: Any) -> Any:
                nonlocal fetch_called
                del _args, _kwargs
                fetch_called = True
                return [], 0, 0

            with patch("meteoplaine.run.fetch_all_forecasts", side_effect=_should_not_be_called):
                result = ensure_forecast("2026-12-20", forecasts_dir, 3.0, 10, 17)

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
                ensure_forecast(
                    "2026-12-20", forecasts_dir, 3.0, 10, 17, sites_path=sites_path, max_drive=60
                )

            self.assertEqual(len(captured[0]), 1)
            self.assertEqual(captured[0][0]["name"], "Near")


class TestEnsureForecastExtra(unittest.TestCase):
    def test_written_json_has_expected_structure(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            forecasts_dir = Path(tmp)
            sites_path = forecasts_dir / "sites.json"
            sites_path.write_text(json.dumps([_minimal_site()]), encoding="utf-8")

            with patch("meteoplaine.run.fetch_all_forecasts", side_effect=_fake_fetch_all):
                out = ensure_forecast(
                    "2026-12-20", forecasts_dir, 3.0, 10, 17, sites_path=sites_path
                )

            payload = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(payload["window"], "10h-17h")
            self.assertIn("models", payload)
            self.assertIsInstance(payload["models"], list)

    def test_refetches_when_file_is_stale(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            forecasts_dir = Path(tmp)
            sites_path = forecasts_dir / "sites.json"
            sites_path.write_text(json.dumps([_minimal_site()]), encoding="utf-8")
            out = forecast_path("2026-12-20", forecasts_dir)
            out.write_text(json.dumps({"date": "2026-12-20", "sites": []}), encoding="utf-8")
            old_mtime = time.time() - 4 * 3600
            os.utime(out, (old_mtime, old_mtime))

            fetch_called = False

            def _track(*args: object, **kwargs: object) -> tuple[list[dict[str, Any]], int, int]:
                nonlocal fetch_called
                fetch_called = True
                return _fake_fetch_all(*args, **kwargs)  # type: ignore[arg-type]

            with patch("meteoplaine.run.fetch_all_forecasts", side_effect=_track):
                ensure_forecast("2026-12-20", forecasts_dir, 3.0, 10, 17, sites_path=sites_path)

            self.assertTrue(fetch_called)

    def test_creates_forecasts_dir_if_missing(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            forecasts_dir = Path(tmp) / "new_subdir"
            sites_path = Path(tmp) / "sites.json"
            sites_path.write_text(json.dumps([_minimal_site()]), encoding="utf-8")

            with patch("meteoplaine.run.fetch_all_forecasts", side_effect=_fake_fetch_all):
                out = ensure_forecast(
                    "2026-12-20", forecasts_dir, 3.0, 10, 17, sites_path=sites_path
                )

            self.assertTrue(forecasts_dir.is_dir())
            self.assertTrue(out.exists())


_MINIMAL_PAYLOAD: dict[str, Any] = {
    "date": "2026-12-20",
    "window": "10h-17h",
    "models": [],
    "sites": [],
}


class TestMain(unittest.TestCase):
    def _run_main(self, argv: list[str], forecasts_dir: Path, payload: dict[str, Any]) -> None:
        forecast_file = forecast_path("2026-12-20", forecasts_dir)
        forecast_file.write_text(json.dumps(payload), encoding="utf-8")
        with patch("sys.argv", ["meteoplaine-run"] + argv):
            main()

    def test_today_alias_resolves_to_iso_date(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            forecasts_dir = Path(tmp)
            today = datetime.date.today().isoformat()
            forecast_file = forecast_path(today, forecasts_dir)
            forecast_file.write_text(
                json.dumps({**_MINIMAL_PAYLOAD, "date": today}), encoding="utf-8"
            )

            with (
                patch(
                    "sys.argv",
                    ["meteoplaine-run", "--date", "today", "--forecasts-dir", tmp],
                ),
                patch(
                    "meteoplaine.run.validate_cwd_path",
                    side_effect=_resolve_validate_path,
                ),
                patch("meteoplaine.run.fetch_all_forecasts") as mock_fetch,
            ):
                main()
            mock_fetch.assert_not_called()

    def test_tomorrow_alias_resolves_to_iso_date(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            forecasts_dir = Path(tmp)
            tomorrow = (datetime.date.today() + datetime.timedelta(days=1)).isoformat()
            forecast_file = forecast_path(tomorrow, forecasts_dir)
            forecast_file.write_text(
                json.dumps({**_MINIMAL_PAYLOAD, "date": tomorrow}), encoding="utf-8"
            )

            with (
                patch(
                    "sys.argv", ["meteoplaine-run", "--date", "tomorrow", "--forecasts-dir", tmp]
                ),
                patch(
                    "meteoplaine.run.validate_cwd_path",
                    side_effect=_resolve_validate_path,
                ),
                patch("meteoplaine.run.fetch_all_forecasts") as mock_fetch,
            ):
                main()
            mock_fetch.assert_not_called()

    def test_output_flag_writes_scored_json(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            forecasts_dir = Path(tmp)
            output_path = Path(tmp) / "scored.json"
            forecast_file = forecast_path("2026-12-20", forecasts_dir)
            forecast_file.write_text(json.dumps(_MINIMAL_PAYLOAD), encoding="utf-8")

            with (
                patch(
                    "sys.argv",
                    [
                        "meteoplaine-run",
                        "--date",
                        "2026-12-20",
                        "--forecasts-dir",
                        tmp,
                        "-o",
                        str(output_path),
                    ],
                ),
                patch(
                    "meteoplaine.run.validate_cwd_path",
                    side_effect=_resolve_validate_path,
                ),
            ):
                main()

            self.assertTrue(output_path.exists())
            scored = json.loads(output_path.read_text(encoding="utf-8"))
            self.assertEqual(scored["date"], "2026-12-20")

    def test_verbose_flag_calls_print_verbose(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            forecasts_dir = Path(tmp)
            forecast_file = forecast_path("2026-12-20", forecasts_dir)
            forecast_file.write_text(json.dumps(_MINIMAL_PAYLOAD), encoding="utf-8")

            with (
                patch(
                    "sys.argv",
                    [
                        "meteoplaine-run",
                        "--date",
                        "2026-12-20",
                        "--forecasts-dir",
                        tmp,
                        "--verbose",
                    ],
                ),
                patch(
                    "meteoplaine.run.validate_cwd_path",
                    side_effect=_resolve_validate_path,
                ),
                patch("meteoplaine._output.print_verbose") as mock_verbose,
                patch("meteoplaine._output.print_recommendations") as mock_rec,
            ):
                main()

            mock_verbose.assert_called_once()
            mock_rec.assert_not_called()

    def test_include_soup_only_passed_to_config(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            forecasts_dir = Path(tmp)
            forecast_file = forecast_path("2026-12-20", forecasts_dir)
            forecast_file.write_text(json.dumps(_MINIMAL_PAYLOAD), encoding="utf-8")

            captured_cfg: list[Any] = []

            def _capture_cfg(_scored: Any, cfg: Any) -> None:
                del _scored
                captured_cfg.append(cfg)

            with (
                patch(
                    "sys.argv",
                    [
                        "meteoplaine-run",
                        "--date",
                        "2026-12-20",
                        "--forecasts-dir",
                        tmp,
                        "--include-soup-only",
                    ],
                ),
                patch(
                    "meteoplaine.run.validate_cwd_path",
                    side_effect=_resolve_validate_path,
                ),
                patch("meteoplaine._output.print_recommendations", side_effect=_capture_cfg),
            ):
                main()

            self.assertTrue(captured_cfg[0].include_soup_only)


if __name__ == "__main__":
    unittest.main()
