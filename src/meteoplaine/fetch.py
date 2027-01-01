# SPDX-License-Identifier: AGPL-3.0-or-later

"""Fetch hourly multi-model forecasts from Open-Meteo for plain paragliding sites."""

from __future__ import annotations

import argparse
import datetime
import http.client
import json
import os
import random
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

from meteoplaine._dateutil import parse_date
from meteoplaine._pathguard import validate_confined_path, validate_cwd_path
from meteoplaine._sun import solar_window

MODELS = [
    "meteofrance_arome_france",
    "icon_d2",
    "ecmwf_ifs025",
    "gfs_seamless",
]

HOURLY_FIELDS = (
    "wind_speed_10m,wind_gusts_10m,wind_direction_10m,"
    "precipitation,cloud_cover_low,boundary_layer_height,"
    "temperature_2m,dew_point_2m"
)

DEFAULT_SITES_PATH = Path(__file__).resolve().parents[2] / "sites-parapente.json"
DEFAULT_BATCH_SIZE = 30
DEFAULT_MAX_WORKERS = 4
DEFAULT_TIMEOUT_S = 20.0
DEFAULT_RETRIES = 3
DEFAULT_BACKOFF_S = 1.0
MAX_BACKOFF_S = 30.0

# Default reference location: Volmerange-les-Mines (FR).
# Used to compute the aeronautical-day window (sunrise − 30 min → sunset + 30 min)
# when --start / --end are not provided explicitly.
DEFAULT_REF_LAT = 49.442
DEFAULT_REF_LON = 6.085


def build_ssl_context() -> ssl.SSLContext:
    """Build an SSL context honoring SSL_CERT_FILE or certifi when available."""
    ca_file = os.environ.get("SSL_CERT_FILE")
    if ca_file and os.path.isfile(ca_file):
        return ssl.create_default_context(cafile=ca_file)
    try:
        import certifi  # type: ignore[import-not-found]

        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        return ssl.create_default_context()


SSL_CONTEXT = build_ssl_context()


def load_sites(sites_path: Path) -> list[dict[str, Any]]:
    """Load paragliding site definitions from JSON."""
    with sites_path.open("r", encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, list):
        raise TypeError(f"Expected a JSON list in {sites_path}")
    return data


def is_retryable_error(exc: Exception) -> bool:
    """Return True for transient network, SSL, timeout, rate-limit, or 5xx HTTP errors."""
    if isinstance(exc, urllib.error.HTTPError):
        return exc.code == 429 or 500 <= exc.code < 600
    return isinstance(
        exc,
        (
            urllib.error.URLError,
            TimeoutError,
            ssl.SSLError,
            OSError,
            http.client.HTTPException,
        ),
    )


def retry_delay_seconds(
    attempt: int,
    exc: Exception,
    backoff_base: float,
    jitter_fn: Callable[[float, float], float] = random.uniform,
) -> float:
    """Compute retry delay using Retry-After (if numeric) or exponential backoff with jitter."""
    if isinstance(exc, urllib.error.HTTPError) and exc.headers is not None:
        retry_after = exc.headers.get("Retry-After")
        if retry_after is not None:
            try:
                parsed = float(retry_after.strip())
                if parsed >= 0:
                    return min(parsed, MAX_BACKOFF_S)
            except ValueError:
                pass
    base_delay = min(backoff_base * (2**attempt), MAX_BACKOFF_S)
    jitter = jitter_fn(0.0, min(0.5, base_delay * 0.25)) if base_delay > 0 else 0.0
    return min(base_delay + jitter, MAX_BACKOFF_S)


def request_json_with_retry(
    url: str,
    *,
    timeout: float = DEFAULT_TIMEOUT_S,
    retries: int = DEFAULT_RETRIES,
    backoff: float = DEFAULT_BACKOFF_S,
    urlopen_fn: Callable[..., Any] = urllib.request.urlopen,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> Any:
    """Fetch and decode JSON from URL with exponential backoff retry on transient errors."""
    attempts = max(1, retries + 1)
    last_exc: Exception | None = None

    for attempt in range(attempts):
        try:
            with urlopen_fn(url, timeout=timeout, context=SSL_CONTEXT) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except Exception as exc:
            last_exc = exc
            if attempt >= attempts - 1 or not is_retryable_error(exc):
                raise
            delay = retry_delay_seconds(attempt, exc, backoff)
            if isinstance(exc, urllib.error.HTTPError):
                exc.close()
            sleep_fn(delay)

    assert last_exc is not None
    raise last_exc


def _parse_hourly_rows(
    payload: dict[str, Any],
    start_hour: int,
    end_hour: int,
) -> list[dict[str, Any]]:
    """Extract normalized hourly rows from a single-location Open-Meteo payload."""
    hourly = payload.get("hourly", {})
    times = hourly.get("time", [])
    n = len(times)
    winds = hourly.get("wind_speed_10m", [None] * n)
    gusts = hourly.get("wind_gusts_10m", [None] * n)
    dirs = hourly.get("wind_direction_10m", [None] * n)
    precips = hourly.get("precipitation", [None] * n)
    clouds = hourly.get("cloud_cover_low", [None] * n)
    pbls = hourly.get("boundary_layer_height", [None] * n)
    temps = hourly.get("temperature_2m", [None] * n)
    dewpoints = hourly.get("dew_point_2m", [None] * n)
    raw_elev = payload.get("elevation")
    model_elev: float | None = None
    if isinstance(raw_elev, (int, float)) and not isinstance(raw_elev, bool):
        model_elev = float(raw_elev)

    rows: list[dict[str, Any]] = []
    for i, ts in enumerate(times):
        hour = int(ts[11:13])
        if not (start_hour <= hour <= end_hour):
            continue
        row: dict[str, Any] = {
            "hour": ts[11:16],
            "wind_kmh": winds[i],
            "gust_kmh": gusts[i],
            "dir_deg": dirs[i],
            "precip_mm": precips[i],
            "cloud_low_pct": clouds[i],
            "pbl_m": pbls[i],
            "temp_c": temps[i],
            "dewpoint_c": dewpoints[i],
        }
        if model_elev is not None:
            row["model_elevation_m"] = model_elev
        rows.append(row)
    return rows


def build_forecast_url(sites: list[dict[str, Any]], model: str, target_date: str) -> str:
    """Build an Open-Meteo forecast URL for one or more sites and a single model."""
    params = {
        "latitude": ",".join(str(site["lat"]) for site in sites),
        "longitude": ",".join(str(site["lon"]) for site in sites),
        "hourly": HOURLY_FIELDS,
        "wind_speed_unit": "kmh",
        "timezone": "Europe/Paris",
        "start_date": target_date,
        "end_date": target_date,
        "models": model,
    }
    return f"https://api.open-meteo.com/v1/forecast?{urllib.parse.urlencode(params, safe=',')}"


def fetch_site_model(
    site: dict[str, Any],
    model: str,
    target_date: str,
    start_hour: int,
    end_hour: int,
    *,
    timeout: float = DEFAULT_TIMEOUT_S,
    retries: int = DEFAULT_RETRIES,
    backoff: float = DEFAULT_BACKOFF_S,
    urlopen_fn: Callable[..., Any] = urllib.request.urlopen,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> list[dict[str, Any]]:
    """Fetch hourly weather data for a single site and model filtered to target_date."""
    url = build_forecast_url([site], model, target_date)
    payload = request_json_with_retry(
        url,
        timeout=timeout,
        retries=retries,
        backoff=backoff,
        urlopen_fn=urlopen_fn,
        sleep_fn=sleep_fn,
    )
    if isinstance(payload, list):
        if len(payload) != 1:
            raise ValueError(f"Expected 1 payload for {site['name']}, got {len(payload)}")
        payload = payload[0]
    if not isinstance(payload, dict):
        raise TypeError(f"Unexpected payload type for {site['name']}: {type(payload).__name__}")
    if payload.get("error"):
        raise RuntimeError(str(payload.get("reason", "Open-Meteo API error")))
    return _parse_hourly_rows(payload, start_hour, end_hour)


def fetch_batch_model(
    sites: list[dict[str, Any]],
    model: str,
    target_date: str,
    start_hour: int,
    end_hour: int,
    *,
    timeout: float = DEFAULT_TIMEOUT_S,
    retries: int = DEFAULT_RETRIES,
    backoff: float = DEFAULT_BACKOFF_S,
    urlopen_fn: Callable[..., Any] = urllib.request.urlopen,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> list[list[dict[str, Any]] | dict[str, str]]:
    """Fetch hourly data for a batch of sites and a single model, with per-site fallback."""
    if not sites:
        return []
    if len(sites) == 1:
        try:
            return [
                fetch_site_model(
                    sites[0],
                    model,
                    target_date,
                    start_hour,
                    end_hour,
                    timeout=timeout,
                    retries=retries,
                    backoff=backoff,
                    urlopen_fn=urlopen_fn,
                    sleep_fn=sleep_fn,
                )
            ]
        except (
            OSError,
            ValueError,
            RuntimeError,
            urllib.error.URLError,
            http.client.HTTPException,
        ) as exc:
            return [{"error": str(exc)}]

    url = build_forecast_url(sites, model, target_date)
    try:
        payload = request_json_with_retry(
            url,
            timeout=timeout,
            retries=retries,
            backoff=backoff,
            urlopen_fn=urlopen_fn,
            sleep_fn=sleep_fn,
        )
        if not isinstance(payload, list) or len(payload) != len(sites):
            got = len(payload) if isinstance(payload, list) else type(payload).__name__
            raise ValueError(f"Expected list of {len(sites)} payloads for {model}, got {got}")

        results: list[list[dict[str, Any]] | dict[str, str]] = []
        for item in payload:
            if not isinstance(item, dict):
                results.append({"error": f"Unexpected payload item: {type(item).__name__}"})
            elif item.get("error"):
                results.append({"error": str(item.get("reason", "Open-Meteo API error"))})
            else:
                results.append(_parse_hourly_rows(item, start_hour, end_hour))
        return results
    except (OSError, ValueError, RuntimeError, urllib.error.URLError, http.client.HTTPException):
        # Isolate failing coordinates or recover partial data when a batch request fails.
        fallback_results: list[list[dict[str, Any]] | dict[str, str]] = []
        for site in sites:
            try:
                fallback_results.append(
                    fetch_site_model(
                        site,
                        model,
                        target_date,
                        start_hour,
                        end_hour,
                        timeout=timeout,
                        retries=retries,
                        backoff=backoff,
                        urlopen_fn=urlopen_fn,
                        sleep_fn=sleep_fn,
                    )
                )
            except (
                OSError,
                ValueError,
                RuntimeError,
                urllib.error.URLError,
                http.client.HTTPException,
            ) as site_exc:
                fallback_results.append({"error": str(site_exc)})
        return fallback_results


def _chunk_indices(total: int, batch_size: int) -> list[list[int]]:
    """Split range(total) into contiguous chunks of at most batch_size."""
    step = max(1, batch_size)
    return [list(range(i, min(i + step, total))) for i in range(0, total, step)]


def fetch_all_forecasts(
    sites: list[dict[str, Any]],
    models: list[str],
    target_date: str,
    start_hour: int,
    end_hour: int,
    *,
    batch_size: int = DEFAULT_BATCH_SIZE,
    max_workers: int = DEFAULT_MAX_WORKERS,
    timeout: float = DEFAULT_TIMEOUT_S,
    retries: int = DEFAULT_RETRIES,
    backoff: float = DEFAULT_BACKOFF_S,
    urlopen_fn: Callable[..., Any] = urllib.request.urlopen,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> tuple[list[dict[str, Any]], int, int]:
    """Fetch forecasts concurrently in batches, preserving site and model ordering.

    Returns (site_entries, batch_count, error_count).
    """
    site_entries: list[dict[str, Any]] = []
    for site in sites:
        site_entry: dict[str, Any] = {
            "name": site["name"],
            "country": site["country"],
            "drive_min": site["drive_min"],
            "sectors": site["sectors"],
            "official": bool(site.get("official", True)),
            "xc_star": bool(site.get("xc_star", False)),
            "forecasts": {},
        }
        if "note" in site:
            site_entry["note"] = site["note"]
        if "elevation_m" in site:
            site_entry["elevation_m"] = site["elevation_m"]
        site_entries.append(site_entry)

    chunks = _chunk_indices(len(sites), batch_size)
    tasks = [(model, idxs) for model in models for idxs in chunks]
    batch_count = len(tasks)
    if batch_count == 0:
        return site_entries, 0, 0

    workers = max(1, min(max_workers, batch_count))
    batch_outputs: dict[tuple[str, int], list[list[dict[str, Any]] | dict[str, str]]] = {}

    def _run_task(
        model: str,
        idxs: list[int],
    ) -> list[list[dict[str, Any]] | dict[str, str]]:
        return fetch_batch_model(
            [sites[i] for i in idxs],
            model,
            target_date,
            start_hour,
            end_hour,
            timeout=timeout,
            retries=retries,
            backoff=backoff,
            urlopen_fn=urlopen_fn,
            sleep_fn=sleep_fn,
        )

    with ThreadPoolExecutor(max_workers=workers) as executor:
        future_map = {
            executor.submit(_run_task, model, idxs): (model, idxs) for model, idxs in tasks
        }
        for future in as_completed(future_map):
            model, idxs = future_map[future]
            batch_outputs[(model, idxs[0])] = future.result()

    error_count = 0
    for model in models:
        for idxs in chunks:
            results = batch_outputs[(model, idxs[0])]
            for site_idx, res in zip(idxs, results):
                site_entries[site_idx]["forecasts"][model] = res
                if isinstance(res, dict) and "error" in res:
                    error_count += 1

    return site_entries, batch_count, error_count


def _add_window_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--start", type=int, default=None, help="Start hour (overrides solar window)"
    )
    parser.add_argument(
        "--end", type=int, default=None, help="End hour inclusive (overrides solar window)"
    )
    parser.add_argument(
        "--ref-lat",
        type=float,
        default=DEFAULT_REF_LAT,
        help=f"Reference latitude for solar window (default: {DEFAULT_REF_LAT})",
    )
    parser.add_argument(
        "--ref-lon",
        type=float,
        default=DEFAULT_REF_LON,
        help=f"Reference longitude for solar window (default: {DEFAULT_REF_LON})",
    )


def _add_fetch_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--models", nargs="+", default=MODELS, help="Open-Meteo model names")
    parser.add_argument(
        "--sites-file",
        type=Path,
        default=DEFAULT_SITES_PATH,
        help="Path to sites-parapente.json",
    )
    parser.add_argument(
        "--max-drive",
        type=int,
        default=None,
        help="Optional maximum drive_min filter",
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=DEFAULT_BATCH_SIZE,
        help=f"Sites per Open-Meteo batch request (default: {DEFAULT_BATCH_SIZE})",
    )
    parser.add_argument(
        "--max-workers",
        type=int,
        default=DEFAULT_MAX_WORKERS,
        help=f"Maximum concurrent HTTP requests (default: {DEFAULT_MAX_WORKERS})",
    )


def _add_request_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--timeout",
        type=float,
        default=DEFAULT_TIMEOUT_S,
        help=f"HTTP timeout per request in seconds (default: {DEFAULT_TIMEOUT_S})",
    )
    parser.add_argument(
        "--retries",
        type=int,
        default=DEFAULT_RETRIES,
        help=f"Retry attempts on transient errors (default: {DEFAULT_RETRIES})",
    )
    parser.add_argument(
        "--backoff",
        type=float,
        default=DEFAULT_BACKOFF_S,
        help=f"Base exponential backoff delay in seconds (default: {DEFAULT_BACKOFF_S})",
    )
    parser.add_argument(
        "-o",
        "--output",
        type=Path,
        default=None,
        help="Output JSON file path (default: meteo_plaine_<date>.json)",
    )


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Fetch hourly Open-Meteo data for paragliding plain sites."
    )
    parser.add_argument(
        "--date",
        required=True,
        help="Target date: YYYY-MM-DD, 'today', 'tomorrow', 'D', or 'D+N' (e.g. D+2)",
    )
    _add_window_arguments(parser)
    _add_fetch_arguments(parser)
    _add_request_arguments(parser)
    return parser


def _resolve_date(args: argparse.Namespace, parser: argparse.ArgumentParser) -> None:
    try:
        args.date = parse_date(args.date)
    except ValueError as exc:
        parser.error(str(exc))


def _resolve_window(
    args: argparse.Namespace, parser: argparse.ArgumentParser
) -> tuple[int, int]:
    manual_window = args.start is not None or args.end is not None
    if manual_window:
        start_hour = args.start if args.start is not None else 10
        end_hour = args.end if args.end is not None else 17
        print(
            f"Solar window calculation disabled: "
            f"using manual window {start_hour:02d}h-{end_hour:02d}h",
            file=sys.stderr,
        )
    else:
        try:
            date_obj = datetime.date.fromisoformat(args.date)
            start_hour, end_hour = solar_window(date_obj, args.ref_lat, args.ref_lon)
        except ValueError as exc:
            parser.error(f"Could not compute solar window: {exc}")
        print(
            f"Solar window for {args.date} at ({args.ref_lat}, {args.ref_lon}): "
            f"{start_hour:02d}h-{end_hour:02d}h (UTC, aeronautical day ±30 min)"
        )
    return start_hour, end_hour


def _validate_args(
    args: argparse.Namespace,
    start_hour: int,
    end_hour: int,
    parser: argparse.ArgumentParser,
) -> None:
    if not (0 <= start_hour <= 23):
        parser.error("--start must be between 0 and 23")
    if not (0 <= end_hour <= 23):
        parser.error("--end must be between 0 and 23")
    if start_hour > end_hour:
        parser.error("--start must be <= --end")
    if args.batch_size < 1:
        parser.error("--batch-size must be >= 1")
    if args.max_workers < 1:
        parser.error("--max-workers must be >= 1")
    if args.timeout <= 0:
        parser.error("--timeout must be > 0")
    if args.retries < 0:
        parser.error("--retries must be >= 0")
    if args.backoff < 0:
        parser.error("--backoff must be >= 0")


def _load_filtered_sites(args: argparse.Namespace) -> list[dict[str, Any]]:
    sites_path = validate_confined_path(
        args.sites_file, DEFAULT_SITES_PATH.parent, "--sites-file"
    )
    sites = load_sites(sites_path)
    if args.max_drive is not None:
        sites = [s for s in sites if int(s.get("drive_min", 9999)) <= args.max_drive]
    return sites


def _save_forecast(
    args: argparse.Namespace,
    start_hour: int,
    end_hour: int,
    site_entries: list[dict[str, Any]],
    batch_count: int,
    error_count: int,
) -> None:
    output_path = validate_cwd_path(
        args.output or Path(f"meteo_plaine_{args.date}.json"), "--output"
    )
    output_path.parent.mkdir(parents=True, exist_ok=True)
    result: dict[str, Any] = {
        "date": args.date,
        "window": f"{start_hour:02d}h-{end_hour:02d}h",
        "models": args.models,
        "sites": site_entries,
    }
    output_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(
        f"Saved {len(site_entries)} sites forecast to {output_path} "
        f"({batch_count} batches, {error_count} errors)"
    )
    if error_count:
        print(
            f"Warning: {error_count} site/model forecast(s) failed and were recorded with errors.",
            file=sys.stderr,
        )


def main() -> None:
    parser = _build_parser()
    args = parser.parse_args()
    _resolve_date(args, parser)
    start_hour, end_hour = _resolve_window(args, parser)
    _validate_args(args, start_hour, end_hour, parser)

    sites = _load_filtered_sites(args)
    site_entries, batch_count, error_count = fetch_all_forecasts(
        sites,
        args.models,
        args.date,
        start_hour,
        end_hour,
        batch_size=args.batch_size,
        max_workers=args.max_workers,
        timeout=args.timeout,
        retries=args.retries,
        backoff=args.backoff,
    )
    _save_forecast(args, start_hour, end_hour, site_entries, batch_count, error_count)


if __name__ == "__main__":
    main()
