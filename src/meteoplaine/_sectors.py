# SPDX-License-Identifier: AGPL-3.0-or-later

"""Sector geometry, legacy sector parsing, and wind-direction scoring helpers."""

from __future__ import annotations

import math
import re
from typing import TYPE_CHECKING, Any

from meteoplaine._values import clean_float

if TYPE_CHECKING:
    from meteoplaine.score import ScoringConfig

ROLE_WEIGHTS: dict[str, float] = {
    "primary": 1.0,
    "alt": 0.85,
    "tolerance": 0.70,
}

COMPASS_DEG: dict[str, float] = {
    "N": 0.0,
    "NNE": 22.5,
    "NE": 45.0,
    "ENE": 67.5,
    "E": 90.0,
    "ESE": 112.5,
    "SE": 135.0,
    "SSE": 157.5,
    "S": 180.0,
    "SSO": 202.5,
    "SSW": 202.5,
    "SO": 225.0,
    "SW": 225.0,
    "OSO": 247.5,
    "WSW": 247.5,
    "O": 270.0,
    "W": 270.0,
    "ONO": 292.5,
    "WNW": 292.5,
    "NO": 315.0,
    "NW": 315.0,
    "NNO": 337.5,
    "NNW": 337.5,
}


def normalize_deg(deg: float) -> float:
    """Normalize an angle into [0, 360)."""
    return deg % 360.0


def angle_in_sector(deg: float, min_deg: float, max_deg: float) -> bool:
    """Return True if deg lies inside [min_deg, max_deg], handling 360/0 wrap-around."""
    d = normalize_deg(deg)
    lo = normalize_deg(min_deg)
    hi = normalize_deg(max_deg)
    if lo <= hi:
        return lo <= d <= hi
    return d >= lo or d <= hi


def circular_distance_to_sector(deg: float, min_deg: float, max_deg: float) -> float:
    """Return shortest angular distance in degrees outside [min_deg, max_deg] (0 if inside)."""
    if angle_in_sector(deg, min_deg, max_deg):
        return 0.0
    d = normalize_deg(deg)
    lo = normalize_deg(min_deg)
    hi = normalize_deg(max_deg)
    diff_lo = abs((d - lo + 180.0) % 360.0 - 180.0)
    diff_hi = abs((d - hi + 180.0) % 360.0 - 180.0)
    return min(diff_lo, diff_hi)


def _expand_compass_range(
    start_deg: float,
    end_deg: float,
    half_width: float = 22.5,
) -> tuple[float, float]:
    """Expand a compass arc from start_deg to end_deg clockwise."""
    lo = normalize_deg(start_deg - half_width)
    hi = normalize_deg(end_deg + half_width)
    return lo, hi


def _parse_sector_chunk(chunk: str, role: str) -> list[dict[str, Any]]:
    """Parse a single compass chunk (range like 'N-E' or individual tokens) into sector dicts."""
    cleaned = chunk.strip().upper()
    if not cleaned:
        return []

    range_match = re.fullmatch(r"([A-Z]{1,3})\s*-\s*([A-Z]{1,3})", cleaned)
    if range_match:
        start, end = range_match.group(1), range_match.group(2)
        if start not in COMPASS_DEG or end not in COMPASS_DEG:
            return []
        lo, hi = _expand_compass_range(COMPASS_DEG[start], COMPASS_DEG[end])
        return [{"min_deg": lo, "max_deg": hi, "role": role}]

    return [
        {
            "min_deg": normalize_deg(COMPASS_DEG[token] - 22.5),
            "max_deg": normalize_deg(COMPASS_DEG[token] + 22.5),
            "role": role,
        }
        for token in re.findall(r"\b[A-Z]{1,3}\b", cleaned)
        if token in COMPASS_DEG
    ]


def _parse_sector_part(part: str, role: str) -> list[dict[str, Any]]:
    """Parse slash/comma-separated compass chunks for a given role."""
    parsed: list[dict[str, Any]] = []
    for chunk in re.split(r"[/,]", part):
        parsed.extend(_parse_sector_chunk(chunk, role))
    return parsed


def parse_sectors(site: dict[str, Any]) -> list[dict[str, Any]]:
    """Support structured sector dicts and legacy French/English sector strings."""
    raw_sectors = site.get("sectors")
    if isinstance(raw_sectors, list):
        return [s for s in raw_sectors if isinstance(s, dict)]

    if not isinstance(raw_sectors, str) or not raw_sectors.strip():
        return []

    text = raw_sectors.strip()
    notes = re.findall(r"\(([^)]+)\)", text)
    main_part = re.sub(r"\([^)]+\)", "", text).strip()

    parsed = _parse_sector_part(main_part, "primary")
    for note in notes:
        role = "tolerance" if "tol" in note.lower() else "alt"
        parsed.extend(_parse_sector_part(note, role))

    return parsed


def sector_score(
    dir_deg: float | None,
    wind_kmh: float | None,
    sectors: list[dict[str, Any]],
    cfg: ScoringConfig,
) -> float:
    """Score wind direction: site geometry comes from `sectors`; scoring adds only a short smoothing margin."""
    if dir_deg is None or not sectors:
        return 60.0

    falloff = max(cfg.sector_falloff_deg, 1.0)
    floor = max(0.0, min(100.0, cfg.sector_outside_floor))
    best = 0.0
    min_dist = 180.0

    for sec in sectors:
        min_deg = float(sec["min_deg"])
        max_deg = float(sec["max_deg"])
        role = str(sec.get("role", "primary"))
        role_factor = ROLE_WEIGHTS.get(role, 0.75)

        dist = circular_distance_to_sector(dir_deg, min_deg, max_deg)
        min_dist = min(min_dist, dist)

        if math.isclose(dist, 0.0, abs_tol=1e-9):
            raw = 100.0
        elif dist <= falloff:
            raw = floor + (100.0 - floor) * (1.0 - dist / falloff)
        else:
            extra = min(1.0, (dist - falloff) / 40.0)
            raw = floor * ((1.0 - extra) ** 2.0)

        best = max(best, raw * role_factor)

    wind = clean_float(wind_kmh)
    if (
        wind is not None
        and wind < cfg.low_wind_dir_damping_kmh
        and min_dist <= 10.0
        and best >= 50.0
    ):
        damp = max(0.0, min(1.0, wind / max(cfg.low_wind_dir_damping_kmh, 1.0)))
        best = 70.0 * (1.0 - damp * 0.40) + best * (damp * 0.40)

    return round(best, 1)
