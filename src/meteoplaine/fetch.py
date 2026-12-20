#!/usr/bin/env python3
"""Fetch hourly multi-model forecasts from Open-Meteo for plain paragliding sites."""

from __future__ import annotations

import argparse
import json
import os
import ssl
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

MODELS = [
    "meteofrance_arome_france",
    "icon_d2",
    "ecmwf_ifs025",
    "gfs_seamless",
]

DEFAULT_SITES_PATH = Path(__file__).resolve().parents[2] / "sites-parapente.json"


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
        raise ValueError(f"Expected a JSON list in {sites_path}")
    return data


def fetch_site_model(
    site: dict[str, Any],
    model: str,
    target_date: str,
    start_hour: int,
    end_hour: int,
) -> list[dict[str, Any]]:
    """Fetch hourly weather data for a single site and model filtered to target_date."""
    params = {
        "latitude": site["lat"],
        "longitude": site["lon"],
        "hourly": (
            "wind_speed_10m,wind_gusts_10m,wind_direction_10m,"
            "precipitation,cloud_cover_low,boundary_layer_height"
        ),
        "wind_speed_unit": "kmh",
        "timezone": "Europe/Paris",
        "start_date": target_date,
        "end_date": target_date,
        "models": model,
    }
    url = f"https://api.open-meteo.com/v1/forecast?{urllib.parse.urlencode(params)}"
    with urllib.request.urlopen(url, timeout=15, context=SSL_CONTEXT) as resp:
        payload = json.loads(resp.read().decode("utf-8"))

    hourly = payload.get("hourly", {})
    times = hourly.get("time", [])
    n = len(times)
    winds = hourly.get("wind_speed_10m", [None] * n)
    gusts = hourly.get("wind_gusts_10m", [None] * n)
    dirs = hourly.get("wind_direction_10m", [None] * n)
    precips = hourly.get("precipitation", [None] * n)
    clouds = hourly.get("cloud_cover_low", [None] * n)
    pbls = hourly.get("boundary_layer_height", [None] * n)

    rows: list[dict[str, Any]] = []
    for i, ts in enumerate(times):
        hour = int(ts[11:13])
        if not (start_hour <= hour <= end_hour):
            continue
        rows.append(
            {
                "hour": ts[11:16],
                "wind_kmh": winds[i],
                "gust_kmh": gusts[i],
                "dir_deg": dirs[i],
                "precip_mm": precips[i],
                "cloud_low_pct": clouds[i],
                "pbl_m": pbls[i],
            }
        )
    return rows


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Fetch hourly Open-Meteo data for paragliding plain sites."
    )
    parser.add_argument("--date", required=True, help="Target date in YYYY-MM-DD format")
    parser.add_argument("--start", type=int, default=10, help="Start hour (default: 10)")
    parser.add_argument("--end", type=int, default=17, help="End hour (default: 17)")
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
        "-o",
        "--output",
        type=Path,
        default=None,
        help="Output JSON file path (default: meteo_plaine_<date>.json)",
    )
    args = parser.parse_args()

    sites = load_sites(args.sites_file)
    if args.max_drive is not None:
        sites = [s for s in sites if int(s.get("drive_min", 9999)) <= args.max_drive]

    output_path = args.output or Path(f"meteo_plaine_{args.date}.json")
    output_path.parent.mkdir(parents=True, exist_ok=True)

    result: dict[str, Any] = {
        "date": args.date,
        "window": f"{args.start:02d}h-{args.end:02d}h",
        "models": args.models,
        "sites": [],
    }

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

        for model in args.models:
            try:
                site_entry["forecasts"][model] = fetch_site_model(
                    site, model, args.date, args.start, args.end
                )
            except Exception as exc:
                site_entry["forecasts"][model] = {"error": str(exc)}
        result["sites"].append(site_entry)

    output_path.write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"Saved {len(result['sites'])} sites forecast to {output_path}")


if __name__ == "__main__":
    main()
