# SPDX-License-Identifier: AGPL-3.0-or-later

from __future__ import annotations


def model_row(
    wind_kmh: float = 14.0,
    gust_kmh: float = 18.0,
    dir_deg: float = 225.0,
    precip_mm: float = 0.0,
    cloud_low_pct: float = 20.0,
    pbl_m: float | None = 800.0,
) -> dict[str, float | None]:
    return {
        "hour": "12:00",
        "wind_kmh": wind_kmh,
        "gust_kmh": gust_kmh,
        "dir_deg": dir_deg,
        "precip_mm": precip_mm,
        "cloud_low_pct": cloud_low_pct,
        "pbl_m": pbl_m,
    }


def all_models(**kwargs: float | None) -> dict[str, dict[str, float | None]]:
    return {
        "meteofrance_arome_france": model_row(**kwargs),
        "icon_d2": model_row(**kwargs),
        "ecmwf_ifs025": model_row(**kwargs),
        "gfs_seamless": model_row(**kwargs),
    }


def null_row(hour: str) -> dict[str, object]:
    return {
        "hour": hour,
        "wind_kmh": None,
        "gust_kmh": None,
        "dir_deg": None,
        "precip_mm": None,
        "cloud_low_pct": None,
        "pbl_m": None,
    }


def valid_row(
    hour: str,
    wind_kmh: float = 15.0,
    gust_kmh: float = 18.0,
    dir_deg: float = 225.0,
    precip_mm: float = 0.0,
    cloud_low_pct: float = 15.0,
    pbl_m: float = 800.0,
) -> dict[str, object]:
    return {
        "hour": hour,
        "wind_kmh": wind_kmh,
        "gust_kmh": gust_kmh,
        "dir_deg": dir_deg,
        "precip_mm": precip_mm,
        "cloud_low_pct": cloud_low_pct,
        "pbl_m": pbl_m,
    }
