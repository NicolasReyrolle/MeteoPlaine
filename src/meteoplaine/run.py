# SPDX-License-Identifier: AGPL-3.0-or-later

"""Unified fetch+score command: fetches only when the forecast file is missing or stale."""

from __future__ import annotations

import argparse
import datetime
import json
import time
from pathlib import Path
from typing import Any

from meteoplaine._dateutil import parse_date
from meteoplaine._pathguard import validate_cwd_path
from meteoplaine._sun import solar_window
from meteoplaine.fetch import (
    DEFAULT_BACKOFF_S,
    DEFAULT_REF_LAT,
    DEFAULT_REF_LON,
    DEFAULT_RETRIES,
    DEFAULT_SITES_PATH,
    MODELS,
    fetch_all_forecasts,
    load_sites,
)
from meteoplaine.score import ScoringConfig, score_dataset

DEFAULT_FORECASTS_DIR = Path("forecasts")
DEFAULT_MAX_AGE_HOURS = 3


def forecast_path(date: str, forecasts_dir: Path) -> Path:
    return forecasts_dir / f"meteo_plaine_{date}.json"


def is_stale(path: Path, max_age_hours: float) -> bool:
    if not path.exists():
        return True
    age_s = time.time() - path.stat().st_mtime
    return age_s > max_age_hours * 3600


def ensure_forecast(
    date: str,
    forecasts_dir: Path,
    max_age_hours: float,
    start_hour: int,
    end_hour: int,
    sites_path: Path = DEFAULT_SITES_PATH,
    max_drive: int | None = None,
    retries: int = DEFAULT_RETRIES,
    backoff: float = DEFAULT_BACKOFF_S,
) -> Path:
    out = forecast_path(date, forecasts_dir)
    if not is_stale(out, max_age_hours):
        print(f"Using cached forecast: {out}")
        return out

    print(f"Fetching forecasts for {date}…")
    sites = load_sites(sites_path)
    if max_drive is not None:
        sites = [s for s in sites if int(s.get("drive_min", 9999)) <= max_drive]

    site_entries, batch_count, error_count = fetch_all_forecasts(
        sites, MODELS, date, start_hour, end_hour, retries=retries, backoff=backoff
    )
    result: dict[str, Any] = {
        "date": date,
        "window": f"{start_hour:02d}h-{end_hour:02d}h",
        "models": MODELS,
        "sites": site_entries,
    }
    forecasts_dir.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Saved {len(site_entries)} sites to {out} ({batch_count} batches, {error_count} errors)")
    return out


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Fetch (if needed) and score plain paragliding forecasts."
    )
    parser.add_argument(
        "--date",
        default="today",
        help="Target date: YYYY-MM-DD, 'today', 'tomorrow', 'D', or 'D+N' (e.g. D+2)",
    )
    parser.add_argument(
        "--max-age",
        type=float,
        default=DEFAULT_MAX_AGE_HOURS,
        help=f"Re-fetch if file is older than this many hours (default: {DEFAULT_MAX_AGE_HOURS})",
    )
    parser.add_argument(
        "--forecasts-dir",
        type=Path,
        default=DEFAULT_FORECASTS_DIR,
        help=f"Directory for forecast JSON files (default: {DEFAULT_FORECASTS_DIR})",
    )
    parser.add_argument("--max-drive", type=int, default=None)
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
    parser.add_argument("--verbose", action="store_true")
    parser.add_argument("--include-soup-only", action="store_true")
    parser.add_argument("-o", "--output", type=Path, default=None, help="Export scored JSON")
    args = parser.parse_args()

    forecasts_dir = validate_cwd_path(args.forecasts_dir, "--forecasts-dir")

    try:
        date = parse_date(args.date)
    except ValueError as exc:
        parser.error(str(exc))

    try:
        date_obj = datetime.date.fromisoformat(date)
        start_hour, end_hour = solar_window(date_obj, args.ref_lat, args.ref_lon)
    except ValueError as exc:
        parser.error(f"Could not compute solar window: {exc}")
    print(
        f"Solar window for {date} at ({args.ref_lat}, {args.ref_lon}): "
        f"{start_hour:02d}h-{end_hour:02d}h (UTC, aeronautical day ±30 min)"
    )

    forecast_file = ensure_forecast(
        date,
        forecasts_dir,
        args.max_age,
        start_hour,
        end_hour,
        max_drive=args.max_drive,
        retries=args.retries,
        backoff=args.backoff,
    )

    payload = json.loads(forecast_file.read_text(encoding="utf-8"))
    cfg = ScoringConfig(
        start_hour_inclusive=start_hour,
        end_hour_exclusive=end_hour,
        include_soup_only=args.include_soup_only,
    )
    scored = score_dataset(payload, cfg)

    if args.output:
        output_path = validate_cwd_path(args.output, "--output")
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(json.dumps(scored, ensure_ascii=False, indent=2), encoding="utf-8")

    from meteoplaine._output import print_recommendations, print_verbose

    if args.verbose:
        print_verbose(scored)
    else:
        print_recommendations(scored, cfg=cfg)


if __name__ == "__main__":
    main()
