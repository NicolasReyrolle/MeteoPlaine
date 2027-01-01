# SPDX-License-Identifier: AGPL-3.0-or-later

from __future__ import annotations

import contextlib
import datetime
import http.client
import io
import json
import ssl
import sys
import tempfile
import unittest
import urllib.error
import urllib.parse
from email.message import Message
from pathlib import Path
from typing import Any, Self, cast
from unittest.mock import patch

SRC_DIR = Path(__file__).resolve().parents[1] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from meteoplaine._pathguard import validate_confined_path, validate_cwd_path
from meteoplaine.fetch import (
    DEFAULT_SITES_PATH,
    build_forecast_url,
    fetch_all_forecasts,
    fetch_batch_model,
    is_retryable_error,
    load_sites,
    main,
    request_json_with_retry,
    retry_delay_seconds,
)


def _site(name: str, lat: float, lon: float, drive_min: int = 20) -> dict[str, Any]:
    return {
        "name": name,
        "country": "FR",
        "lat": lat,
        "lon": lon,
        "drive_min": drive_min,
        "sectors": [{"min_deg": 180.0, "max_deg": 270.0, "role": "primary"}],
        "official": True,
        "xc_star": False,
    }


def _open_meteo_payload(wind: float) -> dict[str, Any]:
    return {
        "hourly": {
            "time": ["2026-12-20T09:00", "2026-12-20T10:00", "2026-12-20T11:00"],
            "wind_speed_10m": [wind - 2.0, wind, wind + 1.0],
            "wind_gusts_10m": [wind + 5.0, wind + 6.0, wind + 7.0],
            "wind_direction_10m": [200, 210, 220],
            "precipitation": [0.0, 0.0, 0.1],
            "cloud_cover_low": [20, 30, 40],
            "boundary_layer_height": [None, 500.0, 600.0],
        }
    }


class _FakeResponse:
    def __init__(self, payload: Any) -> None:
        self._body = json.dumps(payload).encode("utf-8")

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *args: object) -> None:
        return None


def _http_error(code: int, headers: dict[str, str] | None = None) -> urllib.error.HTTPError:
    msg = Message()
    for k, v in (headers or {}).items():
        msg[k] = v
    return urllib.error.HTTPError(
        "https://api.open-meteo.com/v1/forecast",
        code,
        "err",
        msg,
        io.BytesIO(b""),
    )


class TestValidateCwdPath(unittest.TestCase):
    def test_path_inside_cwd_is_accepted(self) -> None:
        cwd = Path.cwd()
        path = cwd / "meteo_plaine_2026-12-20.json"
        result = validate_cwd_path(path, "--output")
        self.assertEqual(result, path.resolve())

    def test_traversal_outside_cwd_is_rejected(self) -> None:
        traversal = Path.cwd() / ".." / ".." / "etc" / "passwd"
        with self.assertRaises(ValueError):
            validate_cwd_path(traversal, "--output")

    def test_absolute_path_outside_cwd_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            validate_cwd_path(Path("/tmp/evil.json"), "input_json")


class TestValidateSitesPath(unittest.TestCase):
    def test_path_inside_allowed_dir_is_accepted(self) -> None:
        allowed = Path("/tmp/sites")
        path = Path("/tmp/sites/sites-parapente.json")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
        result = validate_confined_path(path, allowed, "--sites-file")
        self.assertEqual(result, path.resolve())

    def test_traversal_outside_allowed_dir_is_rejected(self) -> None:
        allowed = Path("/tmp/sites")
        traversal = Path("/tmp/sites/../../../etc/passwd")
        with self.assertRaises(ValueError, msg="path traversal must be rejected"):
            validate_confined_path(traversal, allowed, "--sites-file")

    def test_sibling_directory_is_rejected(self) -> None:
        allowed = Path("/tmp/sites")
        sibling = Path("/tmp/other/sites-parapente.json")
        with self.assertRaises(ValueError):
            validate_confined_path(sibling, allowed, "--sites-file")


class TestUrlAndRetryHelpers(unittest.TestCase):
    def test_build_forecast_url_multi_site(self) -> None:
        sites = [_site("A", 49.4, 6.1), _site("B", 49.5, 6.2)]
        url = build_forecast_url(sites, "icon_d2", "2026-12-20")
        parsed = urllib.parse.urlparse(url)
        qs = urllib.parse.parse_qs(parsed.query)
        self.assertEqual(qs["latitude"], ["49.4,49.5"])
        self.assertEqual(qs["longitude"], ["6.1,6.2"])
        self.assertEqual(qs["models"], ["icon_d2"])
        self.assertEqual(qs["start_date"], ["2026-12-20"])
        self.assertIn("latitude=49.4,49.5", url)

    def test_retryable_error_classification(self) -> None:
        self.assertTrue(is_retryable_error(ssl.SSLError("handshake timed out")))
        self.assertTrue(is_retryable_error(TimeoutError("timed out")))
        self.assertTrue(is_retryable_error(urllib.error.URLError("timeout")))
        self.assertTrue(is_retryable_error(http.client.RemoteDisconnected("closed")))
        self.assertTrue(is_retryable_error(_http_error(429)))
        self.assertTrue(is_retryable_error(_http_error(503)))

        self.assertFalse(is_retryable_error(_http_error(400)))
        self.assertFalse(is_retryable_error(_http_error(404)))
        self.assertFalse(is_retryable_error(ValueError("bad schema")))

    def test_retry_delay_backoff_and_retry_after(self) -> None:
        d0 = retry_delay_seconds(0, TimeoutError(), 1.0, jitter_fn=lambda a, b: 0.0)
        d1 = retry_delay_seconds(1, TimeoutError(), 1.0, jitter_fn=lambda a, b: 0.0)
        d2 = retry_delay_seconds(2, TimeoutError(), 1.0, jitter_fn=lambda a, b: 0.0)
        self.assertEqual((d0, d1, d2), (1.0, 2.0, 4.0))

        ra_err = _http_error(429, headers={"Retry-After": "3.5"})
        self.assertEqual(retry_delay_seconds(0, ra_err, 1.0, jitter_fn=lambda a, b: 0.5), 3.5)

        capped_err = _http_error(429, headers={"Retry-After": "999"})
        self.assertEqual(retry_delay_seconds(0, capped_err, 1.0), 30.0)


class TestRequestWithRetry(unittest.TestCase):
    def test_retries_transient_ssl_error_then_succeeds(self) -> None:
        calls = 0
        sleeps: list[float] = []

        def fake_urlopen(url: str, timeout: float, context: Any) -> _FakeResponse:
            nonlocal calls
            calls += 1
            if calls < 3:
                raise urllib.error.URLError(ssl.SSLError("The handshake operation timed out"))
            return _FakeResponse({"ok": True})

        result = request_json_with_retry(
            "https://example.test",
            retries=3,
            backoff=0.5,
            urlopen_fn=fake_urlopen,
            sleep_fn=sleeps.append,
        )
        self.assertEqual(result, {"ok": True})
        self.assertEqual(calls, 3)
        self.assertEqual(len(sleeps), 2)
        self.assertGreater(sleeps[1], sleeps[0])

    def test_non_retryable_http_error_fails_immediately(self) -> None:
        calls = 0
        sleeps: list[float] = []

        def fake_urlopen(url: str, timeout: float, context: Any) -> _FakeResponse:
            nonlocal calls
            calls += 1
            raise _http_error(400)

        with self.assertRaises(urllib.error.HTTPError):
            request_json_with_retry(
                "https://example.test",
                retries=3,
                backoff=1.0,
                urlopen_fn=fake_urlopen,
                sleep_fn=sleeps.append,
            )
        self.assertEqual(calls, 1)
        self.assertEqual(sleeps, [])

    def test_raises_after_exhausting_retries(self) -> None:
        calls = 0
        sleeps: list[float] = []

        def fake_urlopen(url: str, timeout: float, context: Any) -> _FakeResponse:
            nonlocal calls
            calls += 1
            raise TimeoutError("timed out")

        with self.assertRaises(TimeoutError):
            request_json_with_retry(
                "https://example.test",
                retries=2,
                backoff=0.25,
                urlopen_fn=fake_urlopen,
                sleep_fn=sleeps.append,
            )
        self.assertEqual(calls, 3)
        self.assertEqual(len(sleeps), 2)


class TestBatchAndConcurrentFetching(unittest.TestCase):
    def test_batch_multi_site_single_request_and_partial_api_error(self) -> None:
        sites = [_site("A", 49.4, 6.1), _site("B", 49.5, 6.2), _site("C", 49.6, 6.3)]
        urls_called: list[str] = []

        def fake_urlopen(url: str, timeout: float, context: Any) -> _FakeResponse:
            urls_called.append(url)
            return _FakeResponse(
                [
                    _open_meteo_payload(10.0),
                    {"error": True, "reason": "out of domain"},
                    _open_meteo_payload(18.0),
                ]
            )

        results = fetch_batch_model(
            sites,
            "meteofrance_arome_france",
            "2026-12-20",
            10,
            11,
            retries=1,
            backoff=0.0,
            urlopen_fn=fake_urlopen,
            sleep_fn=lambda _: None,
        )
        self.assertEqual(len(urls_called), 1)
        self.assertIsInstance(results[0], list)
        rows0 = cast(list[dict[str, Any]], results[0])
        self.assertEqual([r["hour"] for r in rows0], ["10:00", "11:00"])
        self.assertEqual(rows0[0]["wind_kmh"], 10.0)
        self.assertEqual(results[1], {"error": "out of domain"})
        rows2 = cast(list[dict[str, Any]], results[2])
        self.assertEqual(rows2[0]["wind_kmh"], 18.0)

    def test_batch_failure_records_error_for_all_sites_no_fallback(self) -> None:
        """A batch-level failure records the error for every site in the batch.
        No per-site fallback requests are issued; exactly one URL is called."""
        sites = [_site("Good", 49.4, 6.1), _site("Bad", 99.9, 6.2)]
        urls_called: list[str] = []

        def fake_urlopen(url: str, timeout: float, context: Any) -> _FakeResponse:
            urls_called.append(url)
            raise _http_error(429)

        results = fetch_batch_model(
            sites,
            "icon_d2",
            "2026-12-20",
            10,
            11,
            retries=0,
            backoff=0.0,
            urlopen_fn=fake_urlopen,
            sleep_fn=lambda _: None,
        )
        # Only one batch request; no per-site fallback.
        self.assertEqual(len(urls_called), 1)
        # Both sites receive an error record.
        self.assertEqual(len(results), 2)
        for result in results:
            self.assertIsInstance(result, dict)
            self.assertIn("error", result)

    def test_single_site_batch_accepts_list_payload(self) -> None:
        sites = [_site("Solo", 49.4, 6.1)]

        def fake_urlopen(url: str, timeout: float, context: Any) -> _FakeResponse:
            return _FakeResponse([_open_meteo_payload(15.0)])

        results = fetch_batch_model(
            sites,
            "ecmwf_ifs025",
            "2026-12-20",
            10,
            10,
            urlopen_fn=fake_urlopen,
            sleep_fn=lambda _: None,
        )
        self.assertEqual(len(results), 1)
        rows0 = cast(list[dict[str, Any]], results[0])
        self.assertEqual(rows0[0]["wind_kmh"], 15.0)

    def test_single_site_batch_accepts_dict_payload(self) -> None:
        """Open-Meteo returns a plain dict (not a list) for single-coordinate requests."""
        sites = [_site("Solo", 49.4, 6.1)]

        def fake_urlopen(url: str, timeout: float, context: Any) -> _FakeResponse:
            return _FakeResponse(_open_meteo_payload(15.0))

        results = fetch_batch_model(
            sites,
            "ecmwf_ifs025",
            "2026-12-20",
            10,
            10,
            urlopen_fn=fake_urlopen,
            sleep_fn=lambda _: None,
        )
        self.assertEqual(len(results), 1)
        rows0 = cast(list[dict[str, Any]], results[0])
        self.assertEqual(rows0[0]["wind_kmh"], 15.0)

    def test_fetch_all_forecasts_preserves_order_with_concurrency(self) -> None:
        sites = [_site("S1", 49.1, 6.1), _site("S2", 49.2, 6.2), _site("S3", 49.3, 6.3)]
        models = ["icon_d2", "gfs_seamless"]

        def fake_urlopen(url: str, timeout: float, context: Any) -> _FakeResponse:
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
            lats = qs["latitude"][0].split(",")
            model = qs["models"][0]
            offset = 10.0 if model == "icon_d2" else 20.0
            payloads = [_open_meteo_payload(offset + float(lat) - 49.0) for lat in lats]
            return _FakeResponse(payloads)

        entries, batch_count, error_count = fetch_all_forecasts(
            sites,
            models,
            "2026-12-20",
            10,
            10,
            batch_size=2,
            max_workers=3,
            urlopen_fn=fake_urlopen,
            sleep_fn=lambda _: None,
        )
        self.assertEqual(batch_count, 4)
        self.assertEqual(error_count, 0)
        self.assertEqual([e["name"] for e in entries], ["S1", "S2", "S3"])
        self.assertAlmostEqual(entries[0]["forecasts"]["icon_d2"][0]["wind_kmh"], 10.1)
        self.assertAlmostEqual(entries[2]["forecasts"]["gfs_seamless"][0]["wind_kmh"], 20.3)

    def test_fetch_all_forecasts_propagates_elevation_m(self) -> None:
        sites = [{**_site("S1", 49.1, 6.1), "elevation_m": 420}]

        def fake_urlopen(url: str, timeout: float, context: Any) -> _FakeResponse:
            return _FakeResponse([_open_meteo_payload(10.0)])

        entries, _, error_count = fetch_all_forecasts(
            sites,
            ["icon_d2"],
            "2026-12-20",
            10,
            10,
            urlopen_fn=fake_urlopen,
            sleep_fn=lambda _: None,
        )
        self.assertEqual(error_count, 0)
        self.assertEqual(entries[0]["elevation_m"], 420)

    def test_fetch_captures_model_elevation_and_temp_dewpoint(self) -> None:
        sites = [{**_site("S1", 49.1, 6.1), "elevation_m": 420}]
        urls_called: list[str] = []

        def fake_urlopen(url: str, timeout: float, context: Any) -> _FakeResponse:
            urls_called.append(url)
            payload = _open_meteo_payload(14.0)
            payload["elevation"] = 350.0
            payload["hourly"]["temperature_2m"] = [8.0, 10.0, 12.0]
            payload["hourly"]["dew_point_2m"] = [6.0, 7.0, 8.0]
            return _FakeResponse([payload])

        entries, _, error_count = fetch_all_forecasts(
            sites,
            ["icon_d2"],
            "2026-12-20",
            10,
            11,
            urlopen_fn=fake_urlopen,
            sleep_fn=lambda _: None,
        )
        self.assertEqual(error_count, 0)
        self.assertIn("temperature_2m", urls_called[0])
        self.assertIn("dew_point_2m", urls_called[0])
        row = entries[0]["forecasts"]["icon_d2"][0]
        self.assertEqual(row["model_elevation_m"], 350.0)
        self.assertEqual(row["temp_c"], 10.0)
        self.assertEqual(row["dewpoint_c"], 7.0)

    def test_default_sites_file_has_valid_elevation_m(self) -> None:
        sites = load_sites(DEFAULT_SITES_PATH)
        self.assertEqual(len(sites), 33)
        for site in sites:
            elev = site.get("elevation_m")
            self.assertIsInstance(elev, int, f"Missing/invalid elevation_m for {site['name']}")
            self.assertNotIsInstance(elev, bool, f"Invalid bool elevation_m for {site['name']}")
            self.assertGreater(elev, 0, f"Non-positive elevation_m for {site['name']}")


class TestMainCliValidation(unittest.TestCase):
    def _run_main_expecting_error(self, argv: list[str]) -> str:
        stderr = io.StringIO()
        with (
            patch("sys.argv", ["meteoplaine-fetch", *argv]),
            patch("meteoplaine.fetch.fetch_all_forecasts") as mock_fetch,
            contextlib.redirect_stderr(stderr),
            self.assertRaises(SystemExit) as ctx,
        ):
            main()
        self.assertEqual(ctx.exception.code, 2)
        mock_fetch.assert_not_called()
        return stderr.getvalue()

    def test_invalid_date_format_rejected(self) -> None:
        for bad_date in ("not-a-date", "20261227", "2026-1-5", "2026/12/27"):
            with self.subTest(date=bad_date):
                err = self._run_main_expecting_error(["--date", bad_date])
                self.assertIn("--date must be", err)

    def test_invalid_calendar_date_rejected(self) -> None:
        for bad_date in ("2026-02-30", "2026-13-01", "2026-00-10"):
            with self.subTest(date=bad_date):
                err = self._run_main_expecting_error(["--date", bad_date])
                self.assertIn("--date is not a valid calendar date", err)

    def test_invalid_start_bounds_rejected(self) -> None:
        for start in ("-1", "24"):
            with self.subTest(start=start):
                err = self._run_main_expecting_error(["--date", "2026-12-27", "--start", start])
                self.assertIn("--start must be between 0 and 23", err)

    def test_invalid_end_bounds_rejected(self) -> None:
        for end in ("-1", "24"):
            with self.subTest(end=end):
                err = self._run_main_expecting_error(["--date", "2026-12-27", "--end", end])
                self.assertIn("--end must be between 0 and 23", err)

    def test_start_greater_than_end_rejected(self) -> None:
        err = self._run_main_expecting_error(
            ["--date", "2026-12-27", "--start", "18", "--end", "10"]
        )
        self.assertIn("--start must be <= --end", err)

    def test_valid_date_and_hour_bounds_accepted(self) -> None:
        for start, end in (("0", "23"), ("12", "12")):
            with (
                self.subTest(start=start, end=end),
                tempfile.TemporaryDirectory(dir=Path.cwd()) as tmp,
            ):
                out_file = Path(tmp) / "out.json"
                with (
                    patch(
                        "sys.argv",
                        [
                            "meteoplaine-fetch",
                            "--date",
                            "2026-12-27",
                            "--start",
                            start,
                            "--end",
                            end,
                            "-o",
                            str(out_file),
                        ],
                    ),
                    patch("meteoplaine.fetch.load_sites", return_value=[]),
                    patch(
                        "meteoplaine.fetch.fetch_all_forecasts",
                        return_value=([], 0, 0),
                    ) as mock_fetch,
                    contextlib.redirect_stdout(io.StringIO()),
                ):
                    main()
                mock_fetch.assert_called_once()
                self.assertTrue(out_file.exists())

    def test_relative_date_D_plus_N_accepted(self) -> None:
        """D, D+0, D+1, today, tomorrow should all be accepted and resolved to YYYY-MM-DD."""
        for alias in ("D", "D+0", "D+1", "D+2", "today", "tomorrow"):
            with (
                self.subTest(alias=alias),
                tempfile.TemporaryDirectory(dir=Path.cwd()) as tmp,
            ):
                out_file = Path(tmp) / "out.json"
                with (
                    patch(
                        "sys.argv",
                        ["meteoplaine-fetch", "--date", alias, "-o", str(out_file)],
                    ),
                    patch("meteoplaine.fetch.load_sites", return_value=[]),
                    patch(
                        "meteoplaine.fetch.fetch_all_forecasts",
                        return_value=([], 0, 0),
                    ) as mock_fetch,
                    contextlib.redirect_stdout(io.StringIO()),
                ):
                    main()
                mock_fetch.assert_called_once()
                # Resolved date must be a valid ISO date.
                call_date = mock_fetch.call_args[0][2]
                datetime.date.fromisoformat(call_date)


if __name__ == "__main__":
    unittest.main()
