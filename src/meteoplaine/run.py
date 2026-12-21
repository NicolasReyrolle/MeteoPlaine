"""Unified fetch+score command: fetches only when the forecast file is missing or stale."""

from __future__ import annotations

import argparse
import datetime
import json
import time
from pathlib import Path
from typing import Any

from meteoplaine._pathguard import validate_cwd_path
from meteoplaine.fetch import (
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
    sites_path: Path = DEFAULT_SITES_PATH,
    max_drive: int | None = None,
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
        sites, MODELS, date, 10, 17
    )
    result: dict[str, Any] = {
        "date": date,
        "window": "10h-17h",
        "models": MODELS,
        "sites": site_entries,
    }
    forecasts_dir.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(
        f"Saved {len(site_entries)} sites to {out} ({batch_count} batches, {error_count} errors)"
    )
    return out


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Fetch (if needed) and score plain paragliding forecasts."
    )
    parser.add_argument(
        "--date",
        default="today",
        help="Target date: YYYY-MM-DD, 'today' or 'tomorrow' (default: today)",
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
    parser.add_argument("--verbose", action="store_true")
    parser.add_argument("--include-soup-only", action="store_true")
    parser.add_argument(
        "-o", "--output", type=Path, default=None, help="Export scored JSON"
    )
    args = parser.parse_args()

    forecasts_dir = validate_cwd_path(args.forecasts_dir, "--forecasts-dir")

    aliases = {"today": 0, "tomorrow": 1}
    if args.date in aliases:
        date = (
            datetime.date.today() + datetime.timedelta(days=aliases[args.date])
        ).isoformat()
    else:
        date = args.date

    forecast_file = ensure_forecast(
        date, forecasts_dir, args.max_age, max_drive=args.max_drive
    )

    payload = json.loads(forecast_file.read_text(encoding="utf-8"))
    cfg = ScoringConfig(include_soup_only=args.include_soup_only)
    scored = score_dataset(payload, cfg)

    if args.output:
        output_path = validate_cwd_path(args.output, "--output")
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(
            json.dumps(scored, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    from meteoplaine._output import print_recommendations, print_verbose

    if args.verbose:
        print_verbose(scored)
    else:
        print_recommendations(scored, cfg=cfg)


if __name__ == "__main__":
    main()
