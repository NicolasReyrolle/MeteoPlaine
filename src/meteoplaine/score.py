"""Score hourly multi-model plain paragliding forecasts with strict fog, gust, direction, and coverage guards."""

from __future__ import annotations

import argparse
import json
import math
import re
import statistics
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from meteoplaine._pathguard import validate_cwd_path

MESO_MODELS = {"meteofrance_arome_france", "icon_d2"}
WEATHER_FIELDS = (
    "wind_kmh",
    "gust_kmh",
    "dir_deg",
    "precip_mm",
    "cloud_low_pct",
    "pbl_m",
    "temp_c",
    "dewpoint_c",
)
EXPECTED_MODELS = (
    "meteofrance_arome_france",
    "icon_d2",
    "ecmwf_ifs025",
    "gfs_seamless",
)

ROLE_WEIGHTS: dict[str, float] = {
    "primary": 1.0,
    "alt": 0.85,
    "tolerance": 0.70,
}

# Keep SOUP_ONLY below MARGINAL so fog-locked ridges do not top recommendations.
STATUS_PRIORITY: dict[str, int] = {
    "GO": 3,
    "MARGINAL": 2,
    "SOUP_ONLY": 1,
    "NO_GO": 0,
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


@dataclass(frozen=True)
class ScoringConfig:
    fog_lock_threshold_pct: float = 85.0
    fog_hard_threshold_pct: float = 92.0
    fog_lock_min_models: int = 2
    fog_combined_multiplier: float = 0.45
    fog_hard_multiplier: float = 0.50
    fog_vis_cap: float = 12.0
    transition_wind_kmh: float = 11.0
    transition_min_models: int = 2
    transition_aero_multiplier: float = 0.88
    target_wind_min_kmh: float = 10.0
    target_wind_max_kmh: float = 22.0
    low_wind_dir_damping_kmh: float = 12.0
    wind_weight: float = 0.80
    dir_weight: float = 0.20
    max_gust_spread_kmh: float = 14.0
    gust_warn_kmh: float = 26.0
    hard_max_gust_kmh: float = 32.0
    gust_consensus_threshold_kmh: float = 32.0
    gust_consensus_min_models: int = 2
    gust_meso_confirm_min_models: int = 2
    gust_hard_margin_kmh: float = 4.0
    sector_falloff_deg: float = 12.0
    sector_outside_floor: float = 15.0
    min_dir_score: float = 15.0
    meso_off_primary_deg: float = 25.0
    min_combined_score: float = 25.0
    min_unestablished_aero: float = 32.0
    min_aero_score: float = 30.0
    min_clear_window_hours: int = 2
    visibility_penalty_weight: float = 0.50
    dispersion_penalty_max: float = 0.22
    missing_arome_penalty: float = 0.12
    low_conf_max_failed_models: int = 2
    drive_penalty_per_min: float = 0.08
    drive_penalty_cap: float = 8.0
    ceiling_limit_min_aero: float = 55.0
    ceiling_limit_max_cloud_pct: float = 85.0
    ceiling_margin_ideal_m: float = 100.0
    ceiling_margin_marginal_m: float = 50.0
    ceiling_margin_penalty_max: float = 15.0
    end_hour_exclusive: int | None = None
    include_soup_only: bool = False


def _clean_float(val: Any) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    try:
        num = float(val)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(num):
        return None
    return num


def _has_weather_data(row: dict[str, Any]) -> bool:
    """Return True if at least one meteorological field in the row is a valid finite number."""
    return any(_clean_float(row.get(field)) is not None for field in WEATHER_FIELDS)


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


def parse_sectors(site: dict[str, Any]) -> list[dict[str, Any]]:
    """Support structured sector dicts and legacy French/English sector strings."""
    raw_sectors = site.get("sectors")
    if isinstance(raw_sectors, list):
        return [s for s in raw_sectors if isinstance(s, dict)]

    if not isinstance(raw_sectors, str) or not raw_sectors.strip():
        return []

    parsed: list[dict[str, Any]] = []
    text = raw_sectors.strip()

    notes = re.findall(r"\(([^)]+)\)", text)
    main_part = re.sub(r"\([^)]+\)", "", text).strip()

    def add_tokens(part: str, role: str) -> None:
        chunks = re.split(r"[/,]", part)
        for chunk in chunks:
            chunk = chunk.strip()
            if not chunk:
                continue
            range_match = re.fullmatch(r"([A-Z]{1,3})\s*-\s*([A-Z]{1,3})", chunk.upper())
            if range_match:
                a, b = range_match.group(1), range_match.group(2)
                if a in COMPASS_DEG and b in COMPASS_DEG:
                    lo, hi = _expand_compass_range(COMPASS_DEG[a], COMPASS_DEG[b])
                    parsed.append({"min_deg": lo, "max_deg": hi, "role": role})
                continue
            for token in re.findall(r"\b[A-Z]{1,3}\b", chunk.upper()):
                if token in COMPASS_DEG:
                    deg = COMPASS_DEG[token]
                    parsed.append(
                        {
                            "min_deg": normalize_deg(deg - 22.5),
                            "max_deg": normalize_deg(deg + 22.5),
                            "role": role,
                        }
                    )

    add_tokens(main_part, "primary")
    for note in notes:
        role = "tolerance" if "tol" in note.lower() else "alt"
        add_tokens(note, role)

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

        if dist == 0.0:
            raw = 100.0
        elif dist <= falloff:
            raw = floor + (100.0 - floor) * (1.0 - dist / falloff)
        else:
            extra = min(1.0, (dist - falloff) / 40.0)
            raw = floor * ((1.0 - extra) ** 2.0)

        best = max(best, raw * role_factor)

    wind = _clean_float(wind_kmh)
    if wind is not None and wind < cfg.low_wind_dir_damping_kmh and min_dist <= 10.0 and best >= 50.0:
        damp = max(0.0, min(1.0, wind / max(cfg.low_wind_dir_damping_kmh, 1.0)))
        best = 70.0 * (1.0 - damp * 0.40) + best * (damp * 0.40)

    return round(best, 1)


def wind_score(wind_kmh: float | None, gust_kmh: float | None, cfg: ScoringConfig) -> float:
    """Score mean wind, gust spread, warning ramp, and hard gust ceiling on a 0..100 scale."""
    wind = _clean_float(wind_kmh)
    gust = _clean_float(gust_kmh)
    if wind is None or wind < 0.0:
        return 0.0

    if wind < cfg.target_wind_min_kmh:
        base = max(0.0, (wind / cfg.target_wind_min_kmh) * 72.0)
    elif wind <= cfg.target_wind_max_kmh:
        base = 100.0
    else:
        base = max(0.0, 100.0 - (wind - cfg.target_wind_max_kmh) * 6.0)

    if gust is not None and gust >= 0.0:
        spread = max(0.0, gust - wind)
        gust_factor = max(0.25, 1.0 - (spread / max(cfg.max_gust_spread_kmh * 2.0, 1.0)))
        base *= gust_factor

        if gust > cfg.gust_warn_kmh:
            warn_span = max(cfg.hard_max_gust_kmh - cfg.gust_warn_kmh, 1.0)
            warn_ratio = min(1.0, (gust - cfg.gust_warn_kmh) / warn_span)
            base *= max(0.35, 1.0 - warn_ratio * 0.55)

        if gust > cfg.hard_max_gust_kmh:
            excess = gust - cfg.hard_max_gust_kmh
            base *= max(0.10, 1.0 - excess * 0.09)

    return round(base, 1)


def effective_low_cloud(
    model_rows: dict[str, dict[str, Any]],
    cfg: ScoringConfig,
) -> tuple[float, bool, str]:
    """Compute effective low cloud cover while guarding against GFS clearing artifacts."""
    meso_high = [
        val
        for m in MESO_MODELS
        if m in model_rows and (val := _clean_float(model_rows[m].get("cloud_low_pct"))) is not None
    ]
    meso_locked_count = sum(1 for v in meso_high if v >= cfg.fog_lock_threshold_pct)
    fog_locked = meso_locked_count >= cfg.fog_lock_min_models

    candidates: list[float] = []
    for model, row in model_rows.items():
        val = _clean_float(row.get("cloud_low_pct"))
        if val is None:
            continue
        if fog_locked and model == "gfs_seamless":
            continue
        candidates.append(max(0.0, min(100.0, val)))

    if not candidates:
        return 50.0, False, "no_cloud_data"

    mean_cloud = sum(candidates) / len(candidates)
    reason = "meso_fog_lock_gfs_ignored" if fog_locked else "multi_model_mean"
    return round(mean_cloud, 1), fog_locked, reason


def effective_gusts(
    model_rows: dict[str, dict[str, Any]],
    cfg: ScoringConfig,
) -> tuple[list[float], bool, str]:
    """Return gust values for safety guards while ignoring unconfirmed GFS spikes."""
    meso_gusts = [
        g
        for m in MESO_MODELS
        if m in model_rows
        and (g := _clean_float(model_rows[m].get("gust_kmh"))) is not None
        and g >= 0.0
    ]
    gfs_gust = (
        _clean_float(model_rows["gfs_seamless"].get("gust_kmh"))
        if "gfs_seamless" in model_rows
        else None
    )

    gfs_ignored = False
    if (
        gfs_gust is not None
        and gfs_gust >= 0.0
        and len(meso_gusts) >= cfg.gust_meso_confirm_min_models
    ):
        max_meso = max(meso_gusts)
        unconfirmed_warn = (
            gfs_gust > cfg.gust_warn_kmh and max_meso <= cfg.gust_warn_kmh
        )
        unconfirmed_hard = (
            gfs_gust > cfg.gust_consensus_threshold_kmh
            and max_meso <= cfg.gust_consensus_threshold_kmh
        )
        gfs_ignored = unconfirmed_warn or unconfirmed_hard

    candidates: list[float] = []
    for model, row in model_rows.items():
        val = _clean_float(row.get("gust_kmh"))
        if val is None or val < 0.0:
            continue
        if gfs_ignored and model == "gfs_seamless":
            continue
        candidates.append(val)

    reason = "meso_gust_guard_gfs_ignored" if gfs_ignored else "all_models"
    return candidates, gfs_ignored, reason


def model_dispersion_penalty(model_rows: dict[str, dict[str, Any]], cfg: ScoringConfig) -> float:
    """Compute a multiplicative penalty (0..dispersion_penalty_max) for strong inter-model wind spread."""
    winds = [
        w
        for row in model_rows.values()
        if (w := _clean_float(row.get("wind_kmh"))) is not None and w >= 0.0
    ]
    if len(winds) < 2:
        return 0.0
    spread = max(winds) - min(winds)
    ratio = max(0.0, min(1.0, (spread - 8.0) / 14.0))
    return round(ratio * cfg.dispersion_penalty_max, 3)


def is_transition_established(
    model_rows: dict[str, dict[str, Any]],
    prev_pbl_values: list[float],
    cfg: ScoringConfig,
) -> tuple[bool, int, bool]:
    """Check whether wind transition is genuinely established across models."""
    strong_models = [
        m
        for m, row in model_rows.items()
        if (w := _clean_float(row.get("wind_kmh"))) is not None and w >= cfg.transition_wind_kmh
    ]
    has_meso_available = any(m in MESO_MODELS for m in model_rows)
    has_meso = (not has_meso_available) or any(m in MESO_MODELS for m in strong_models)

    curr_pbl = [
        p
        for row in model_rows.values()
        if (p := _clean_float(row.get("pbl_m"))) is not None and p >= 0.0
    ]
    pbl_rising = True
    if prev_pbl_values and curr_pbl:
        pbl_rising = (sum(curr_pbl) / len(curr_pbl)) >= (
            sum(prev_pbl_values) / len(prev_pbl_values) * 0.9
        )

    established = (
        len(strong_models) >= cfg.transition_min_models
        and has_meso
        and pbl_rising
    )
    return established, len(strong_models), pbl_rising


def _model_ceiling_margins(
    row: dict[str, Any],
    model_elev: float,
    takeoff_elevation_m: float,
) -> tuple[float | None, float | None]:
    """Compute (lcl_margin_m, pbl_margin_m) above takeoff for a single model row."""
    temp_c = _clean_float(row.get("temp_c"))
    dewpoint_c = _clean_float(row.get("dewpoint_c"))
    lcl_margin = (
        model_elev + max(0.0, 125.0 * (temp_c - dewpoint_c)) - takeoff_elevation_m
        if temp_c is not None and dewpoint_c is not None
        else None
    )
    pbl_m = _clean_float(row.get("pbl_m"))
    pbl_margin = (
        model_elev + pbl_m - takeoff_elevation_m
        if pbl_m is not None and pbl_m >= 0.0
        else None
    )
    return lcl_margin, pbl_margin


def _resolve_ceiling_flags(margin_m: float | None, cfg: ScoringConfig) -> tuple[bool, bool]:
    """Return (margin_low, margin_critical) flags for a resolved ceiling margin."""
    if margin_m is None:
        return False, False
    if margin_m < cfg.ceiling_margin_marginal_m:
        return True, True
    return margin_m < cfg.ceiling_margin_ideal_m, False


def _mean_or_none(values: list[float]) -> float | None:
    """Return rounded mean of non-empty values, or None."""
    return round(sum(values) / len(values), 1) if values else None


def _resolve_model_elevation(
    model: str,
    row: dict[str, Any],
    model_elevations: dict[str, float] | None,
) -> float | None:
    """Resolve model grid elevation from row metadata or the optional per-model map."""
    model_elev = _clean_float(row.get("model_elevation_m"))
    if model_elev is not None:
        return model_elev
    if model_elevations is not None:
        return _clean_float(model_elevations.get(model))
    return None


def _select_ceiling_source(
    lcl_mean: float | None,
    pbl_mean: float | None,
) -> tuple[float | None, str | None]:
    """Prefer LCL ceiling margin when available, otherwise fall back to PBL."""
    if lcl_mean is not None:
        return lcl_mean, "lcl"
    if pbl_mean is not None:
        return pbl_mean, "pbl"
    return None, None


def compute_ceiling_clearance(
    model_rows: dict[str, dict[str, Any]],
    takeoff_elevation_m: float | None,
    cfg: ScoringConfig,
    model_elevations: dict[str, float] | None = None,
) -> dict[str, Any]:
    """Compute estimated ceiling clearance above takeoff using LCL (preferred) or PBL fallback.

    Uses model_elevation_m + AGL_height - takeoff_elevation_m (Open-Meteo heights are AGL).
    When takeoff or model elevation is missing, returns a neutral result with diagnostics.
    """
    missing_elevation_models: list[str] = []
    lcl_margins: list[float] = []
    pbl_margins: list[float] = []

    for model, row in model_rows.items():
        model_elev = _resolve_model_elevation(model, row, model_elevations)
        if model_elev is None:
            missing_elevation_models.append(model)
            continue
        if takeoff_elevation_m is None:
            continue

        lcl_m, pbl_m = _model_ceiling_margins(row, model_elev, takeoff_elevation_m)
        if lcl_m is not None:
            lcl_margins.append(lcl_m)
        if pbl_m is not None:
            pbl_margins.append(pbl_m)

    lcl_mean = _mean_or_none(lcl_margins)
    pbl_mean = _mean_or_none(pbl_margins)
    margin_m, source = _select_ceiling_source(lcl_mean, pbl_mean)
    margin_low, margin_critical = _resolve_ceiling_flags(margin_m, cfg)

    return {
        "ceiling_margin_m": margin_m,
        "ceiling_margin_source": source,
        "lcl_margin_m": lcl_mean,
        "pbl_margin_m": pbl_mean,
        "ceiling_margin_low": margin_low,
        "ceiling_margin_critical": margin_critical,
        "elevation_missing": takeoff_elevation_m is None,
        "missing_elevation_models": sorted(set(missing_elevation_models)),
    }


def compute_feasibility_score(
    combined_score: float,
    aerology_score: float,
    drive_min: Any,
    cfg: ScoringConfig,
) -> float:
    """Blend combined and aerology scores with a capped travel-time penalty."""
    base = 0.65 * combined_score + 0.35 * aerology_score
    drive = _clean_float(drive_min)
    if drive is not None and drive > 0.0:
        penalty = min(cfg.drive_penalty_cap, drive * cfg.drive_penalty_per_min)
        base = max(0.0, base - penalty)
    return round(base, 1)


def score_hour(
    hour: str,
    model_rows: dict[str, dict[str, Any]],
    sectors: list[dict[str, Any]],
    prev_pbl_values: list[float],
    failed_models: list[str],
    low_confidence: bool,
    drive_min: Any,
    cfg: ScoringConfig,
    unavailable_models: list[str] | None = None,
    takeoff_elevation_m: float | None = None,
    model_elevations: dict[str, float] | None = None,
) -> dict[str, Any]:
    """Score a single forecast hour across available models."""
    unavailable_unique = sorted(set(unavailable_models or []))
    wind_scores = [
        wind_score(row.get("wind_kmh"), row.get("gust_kmh"), cfg)
        for row in model_rows.values()
        if _clean_float(row.get("wind_kmh")) is not None
    ]
    dir_scores = [
        sector_score(dir_val, row.get("wind_kmh"), sectors, cfg)
        for row in model_rows.values()
        if (dir_val := _clean_float(row.get("dir_deg"))) is not None
    ]
    precips = [
        max(0.0, p)
        for row in model_rows.values()
        if (p := _clean_float(row.get("precip_mm"))) is not None
    ]
    all_gusts = [
        g
        for row in model_rows.values()
        if (g := _clean_float(row.get("gust_kmh"))) is not None and g >= 0.0
    ]
    gusts, gfs_gust_ignored, gust_rule = effective_gusts(model_rows, cfg)

    gust_over_consensus = sum(1 for g in gusts if g > cfg.gust_consensus_threshold_kmh)
    gust_consensus_breach = gust_over_consensus >= cfg.gust_consensus_min_models
    median_gust = statistics.median(gusts) if gusts else 0.0
    raw_max_gust = max(all_gusts) if all_gusts else 0.0

    primary_sectors = [s for s in sectors if s.get("role", "primary") == "primary"]
    ref_sectors = primary_sectors if primary_sectors else sectors

    def _min_primary_dist(dir_val: float | None) -> float | None:
        if dir_val is None or not ref_sectors:
            return None
        return min(
            circular_distance_to_sector(
                dir_val, float(s["min_deg"]), float(s["max_deg"])
            )
            for s in ref_sectors
        )

    meso_dists = [
        d
        for m in MESO_MODELS
        if m in model_rows
        and (d := _min_primary_dist(_clean_float(model_rows[m].get("dir_deg")))) is not None
    ]
    meso_both_off_sector = (
        len(meso_dists) >= 2 and all(d > cfg.meso_off_primary_deg for d in meso_dists)
    )

    mean_wind_score = sum(wind_scores) / len(wind_scores) if wind_scores else 0.0
    mean_dir_score = sum(dir_scores) / len(dir_scores) if dir_scores else 60.0

    weight_sum = max(cfg.wind_weight + cfg.dir_weight, 1e-6)
    w_norm = cfg.wind_weight / weight_sum
    d_norm = cfg.dir_weight / weight_sum
    raw_aero = w_norm * mean_wind_score + d_norm * mean_dir_score

    disp_pen = model_dispersion_penalty(model_rows, cfg)
    aerology_score = raw_aero * (1.0 - disp_pen)

    cloud_eff, fog_locked, cloud_reason = effective_low_cloud(model_rows, cfg)
    max_precip = max(precips) if precips else 0.0
    max_gust = max(gusts) if gusts else 0.0

    fog_hard = cloud_eff >= cfg.fog_hard_threshold_pct
    fog_severe = fog_locked or fog_hard

    visibility_score = max(0.0, 100.0 - cloud_eff * 1.10 - min(max_precip * 30.0, 50.0))
    if fog_locked:
        visibility_score = min(visibility_score, cfg.fog_vis_cap)
    if fog_hard:
        visibility_score = 0.0
    visibility_score = round(visibility_score, 1)

    established, strong_count, pbl_rising = is_transition_established(
        model_rows, prev_pbl_values, cfg
    )
    if not established:
        aerology_score *= cfg.transition_aero_multiplier

    no_meso_models = not any(m in MESO_MODELS for m in model_rows)
    reduced_confidence = no_meso_models
    arome_missing = (
        "meteofrance_arome_france" in failed_models
        or "meteofrance_arome_france" in unavailable_unique
        or "meteofrance_arome_france" not in model_rows
    )
    coverage_factor = 1.0 - (cfg.missing_arome_penalty if arome_missing else 0.0)
    if len(model_rows) <= 1:
        coverage_factor *= 0.80
    elif low_confidence:
        coverage_factor *= 0.88

    aerology_score = round(aerology_score, 1)
    vis_w = max(0.0, min(0.85, cfg.visibility_penalty_weight))
    combined = (
        aerology_score * (1.0 - vis_w)
        + visibility_score * vis_w
    ) * coverage_factor

    ceiling_info = compute_ceiling_clearance(
        model_rows,
        takeoff_elevation_m,
        cfg,
        model_elevations=model_elevations,
    )
    ceiling_margin_m = ceiling_info["ceiling_margin_m"]
    ceiling_margin_low = bool(ceiling_info["ceiling_margin_low"])
    ceiling_margin_critical = bool(ceiling_info["ceiling_margin_critical"])

    if fog_locked:
        combined *= cfg.fog_combined_multiplier
    if fog_hard:
        combined *= cfg.fog_hard_multiplier
    if ceiling_margin_critical:
        combined *= 0.50
    elif ceiling_margin_low and ceiling_margin_m is not None:
        span = max(cfg.ceiling_margin_ideal_m - cfg.ceiling_margin_marginal_m, 1.0)
        ratio = max(0.0, min(1.0, (cfg.ceiling_margin_ideal_m - ceiling_margin_m) / span))
        combined = max(0.0, combined - ratio * cfg.ceiling_margin_penalty_max)
    combined = round(combined, 1)
    feasibility = compute_feasibility_score(combined, aerology_score, drive_min, cfg)

    if (
        max_precip >= 0.5
        or mean_dir_score < cfg.min_dir_score
        or meso_both_off_sector
        or aerology_score < cfg.min_aero_score
        or (not established and aerology_score < cfg.min_unestablished_aero)
        or combined < cfg.min_combined_score
        or max_gust > cfg.hard_max_gust_kmh + cfg.gust_hard_margin_kmh
        or gust_consensus_breach
        or median_gust > cfg.hard_max_gust_kmh
        or fog_hard
        or visibility_score == 0.0
        or (fog_locked and cloud_eff >= 88.0)
        or ceiling_margin_critical
    ):
        status = "NO_GO"
    elif fog_locked and aerology_score >= 60.0:
        status = "SOUP_ONLY"
    elif (
        not fog_severe
        and not ceiling_margin_low
        and not low_confidence
        and combined >= 65.0
        and established
        and (not arome_missing or no_meso_models)
        and max_gust <= cfg.gust_warn_kmh
    ):
        status = "GO"
    else:
        status = "MARGINAL"

    low_cloud_ceiling_limit = (
        status != "NO_GO"
        and not fog_locked
        and aerology_score >= cfg.ceiling_limit_min_aero
        and (cloud_eff > 80.0 or visibility_score < 15.0)
        and cloud_eff <= cfg.ceiling_limit_max_cloud_pct
    )
    ceiling_limit = ceiling_margin_low or low_cloud_ceiling_limit

    return {
        "hour": hour,
        "models_used": sorted(model_rows.keys()),
        "failed_models": sorted(failed_models),
        "unavailable_models": unavailable_unique,
        "arome_missing": arome_missing,
        "no_meso_models": no_meso_models,
        "reduced_confidence": reduced_confidence,
        "low_confidence": low_confidence,
        "dispersion_penalty": disp_pen,
        "dir_score": round(mean_dir_score, 1),
        "meso_both_off_sector": meso_both_off_sector,
        "aerology_score": aerology_score,
        "visibility_score": visibility_score,
        "combined_score": combined,
        "feasibility_score": feasibility,
        "cloud_low_eff_pct": cloud_eff,
        "fog_locked": fog_locked,
        "fog_hard": fog_hard,
        "ceiling_limit": ceiling_limit,
        "ceiling_margin_m": ceiling_margin_m,
        "ceiling_margin_source": ceiling_info["ceiling_margin_source"],
        "lcl_margin_m": ceiling_info["lcl_margin_m"],
        "pbl_margin_m": ceiling_info["pbl_margin_m"],
        "ceiling_margin_low": ceiling_margin_low,
        "ceiling_margin_critical": ceiling_margin_critical,
        "elevation_missing": ceiling_info["elevation_missing"],
        "missing_elevation_models": ceiling_info["missing_elevation_models"],
        "cloud_rule": cloud_reason,
        "transition_established": established,
        "strong_models_count": strong_count,
        "pbl_rising": pbl_rising,
        "max_precip_mm": round(max_precip, 2),
        "max_gust_kmh": round(max_gust, 1),
        "raw_max_gust_kmh": round(raw_max_gust, 1),
        "median_gust_kmh": round(median_gust, 1),
        "gust_consensus_breach": gust_consensus_breach,
        "gfs_gust_ignored": gfs_gust_ignored,
        "gust_rule": gust_rule,
        "status": status,
    }


def _hour_in_window(hour: str, end_hour_exclusive: int | None) -> bool:
    if end_hour_exclusive is None:
        return True
    try:
        return int(hour[:2]) < end_hour_exclusive
    except (ValueError, TypeError):
        return True


def score_dataset(data: dict[str, Any], cfg: ScoringConfig) -> dict[str, Any]:
    """Score all sites in a fetched forecast JSON payload."""
    scored_sites: list[dict[str, Any]] = []

    for site in data.get("sites", []):
        forecasts = site.get("forecasts", {})
        by_hour: dict[str, dict[str, dict[str, Any]]] = {}
        failed_models: list[str] = []
        unavailable_models: list[str] = []
        available_models: set[str] = set()

        for model, payload in forecasts.items():
            if isinstance(payload, dict) and "error" in payload:
                failed_models.append(model)
                continue
            if not isinstance(payload, list):
                failed_models.append(model)
                continue
            has_valid_row = False
            for row in payload:
                if not isinstance(row, dict):
                    continue
                hour = row.get("hour")
                if not hour or not _hour_in_window(str(hour), cfg.end_hour_exclusive):
                    continue
                if not _has_weather_data(row):
                    continue
                by_hour.setdefault(str(hour), {})[model] = row
                has_valid_row = True
            if has_valid_row:
                available_models.add(model)
            else:
                unavailable_models.append(model)

        failed_unique = sorted(set(failed_models))
        unavailable_unique = sorted(set(unavailable_models))
        low_confidence = len(failed_unique) >= cfg.low_conf_max_failed_models
        no_meso_models = not any(m in MESO_MODELS for m in available_models)
        reduced_confidence = no_meso_models

        sectors = parse_sectors(site)
        hours_scored: list[dict[str, Any]] = []
        prev_pbl: list[float] = []
        drive_min = site.get("drive_min")
        takeoff_elev = _clean_float(site.get("elevation_m"))
        raw_model_elevs = site.get("model_elevations")
        model_elevs = raw_model_elevs if isinstance(raw_model_elevs, dict) else None
        missing_model_elev_set: set[str] = set()

        for hour in sorted(by_hour.keys()):
            model_rows = by_hour[hour]
            entry = score_hour(
                hour,
                model_rows,
                sectors,
                prev_pbl,
                failed_unique,
                low_confidence,
                drive_min,
                cfg,
                unavailable_models=unavailable_unique,
                takeoff_elevation_m=takeoff_elev,
                model_elevations=model_elevs,
            )
            missing_model_elev_set.update(entry.get("missing_elevation_models", []))
            hours_scored.append(entry)
            prev_pbl = [
                p
                for r in model_rows.values()
                if (p := _clean_float(r.get("pbl_m"))) is not None and p >= 0.0
            ]

        best_aero = max((h["aerology_score"] for h in hours_scored), default=0.0)
        best_combined = max((h["combined_score"] for h in hours_scored), default=0.0)
        best_feas = max((h["feasibility_score"] for h in hours_scored), default=0.0)
        any_fog_lock = any(h["fog_locked"] for h in hours_scored)
        missing_expected = [
            m
            for m in EXPECTED_MODELS
            if m not in forecasts or m in failed_unique or m in unavailable_unique
        ]
        missing_model_elev_models = sorted(missing_model_elev_set)

        scored_sites.append(
            {
                "name": site.get("name"),
                "country": site.get("country"),
                "drive_min": drive_min,
                "elevation_m": takeoff_elev,
                "elevation_missing": takeoff_elev is None,
                "missing_model_elevation_models": missing_model_elev_models,
                "official": bool(site.get("official", True)),
                "xc_star": bool(site.get("xc_star", False)),
                "failed_models": failed_unique,
                "unavailable_models": unavailable_unique,
                "missing_expected_models": missing_expected,
                "no_meso_models": no_meso_models,
                "reduced_confidence": reduced_confidence,
                "low_confidence": low_confidence,
                "best_aerology_score": best_aero,
                "best_combined_score": best_combined,
                "best_feasibility_score": best_feas,
                "any_fog_lock": any_fog_lock,
                "hours": hours_scored,
            }
        )

    scored_sites.sort(key=lambda s: s["best_feasibility_score"], reverse=True)
    dataset_unavailable = sorted(
        {m for s in scored_sites for m in s.get("unavailable_models", [])}
    )
    dataset_no_meso = any(s.get("no_meso_models", False) for s in scored_sites)
    dataset_reduced_conf = any(
        s.get("reduced_confidence", False) for s in scored_sites
    )
    sites_missing_elevation = sorted(
        str(s["name"]) for s in scored_sites if s.get("elevation_missing")
    )
    missing_model_elevations = {
        str(s["name"]): list(s["missing_model_elevation_models"])
        for s in scored_sites
        if s.get("missing_model_elevation_models")
    }
    return {
        "date": data.get("date"),
        "window": data.get("window"),
        "no_meso_models": dataset_no_meso,
        "reduced_confidence": dataset_reduced_conf,
        "unavailable_models": dataset_unavailable,
        "sites_missing_elevation": sites_missing_elevation,
        "missing_model_elevations": missing_model_elevations,
        "config": cfg.__dict__,
        "sites": scored_sites,
    }


def merge_flyable_windows(
    hours: list[dict[str, Any]],
    include_soup_only: bool,
) -> list[dict[str, Any]]:
    """Group consecutive flyable hours into contiguous time windows."""
    allowed_statuses = {"GO", "MARGINAL", "SOUP_ONLY"} if include_soup_only else {"GO", "MARGINAL"}
    windows: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None

    for h in hours:
        status = h["status"]
        if status not in allowed_statuses:
            if current is not None:
                windows.append(current)
                current = None
            continue

        hour_int = int(h["hour"][:2])
        if current is None or hour_int != current["end_int"]:
            if current is not None:
                windows.append(current)
            current = {
                "start": h["hour"],
                "end_int": hour_int + 1,
                "statuses": [status],
                "aero_scores": [h["aerology_score"]],
                "vis_scores": [h["visibility_score"]],
                "comb_scores": [h["combined_score"]],
                "feas_scores": [h["feasibility_score"]],
                "fog_locked": h["fog_locked"],
                "ceiling_limit": bool(h.get("ceiling_limit", False)),
                "arome_missing": h["arome_missing"],
            }
        else:
            current["end_int"] = hour_int + 1
            current["statuses"].append(status)
            current["aero_scores"].append(h["aerology_score"])
            current["vis_scores"].append(h["visibility_score"])
            current["comb_scores"].append(h["combined_score"])
            current["feas_scores"].append(h["feasibility_score"])
            current["fog_locked"] = current["fog_locked"] or h["fog_locked"]
            current["ceiling_limit"] = current["ceiling_limit"] or bool(h.get("ceiling_limit", False))
            current["arome_missing"] = current["arome_missing"] or h["arome_missing"]

    if current is not None:
        windows.append(current)

    for w in windows:
        w["label"] = f"{w['start']}-{w['end_int']:02d}:00"
        w["best_status"] = max(w["statuses"], key=lambda s: STATUS_PRIORITY[s])
        w["best_aero"] = max(w["aero_scores"])
        w["best_vis"] = max(w["vis_scores"])
        w["best_comb"] = max(w["comb_scores"])
        w["best_feas"] = max(w["feas_scores"])
    return windows


def summarize_site(site: dict[str, Any], cfg: ScoringConfig) -> dict[str, Any]:
    """Build a compact recommendation summary separating clear, isolated, ceiling-limit, and fog-locked windows."""
    windows = merge_flyable_windows(site["hours"], include_soup_only=cfg.include_soup_only)
    if not windows:
        return {
            "flyable": False,
            "has_clear_window": False,
            "has_sustained_clear_window": False,
            "max_clear_hours": 0,
            "has_ceiling_limit": False,
            "best_status": "NO_GO",
            "best_priority": 0,
            "best_feas": 0.0,
            "best_comb": 0.0,
            "best_aero": 0.0,
            "windows": [],
        }

    clear_hours = {
        h["hour"]
        for h in site["hours"]
        if not h["fog_locked"]
        and h["visibility_score"] >= 15.0
        and h["cloud_low_eff_pct"] <= 80.0
        and not h.get("ceiling_margin_low", False)
    }
    clear_windows = [
        w
        for w in windows
        if any(
            f"{hr:02d}:00" in clear_hours
            for hr in range(int(w["start"][:2]), w["end_int"])
        )
    ]
    clear_lengths = [
        w["end_int"] - int(w["start"][:2])
        for w in clear_windows
    ]
    max_clear_hours = max(clear_lengths, default=0)
    has_sustained_clear_window = max_clear_hours >= cfg.min_clear_window_hours

    ceiling_limit_windows = [w for w in windows if w.get("ceiling_limit")]

    pool = clear_windows if clear_windows else (ceiling_limit_windows if ceiling_limit_windows else windows)
    best_win = max(
        pool,
        key=lambda w: (
            STATUS_PRIORITY[w["best_status"]],
            w["best_feas"],
            w["best_comb"],
            w["best_aero"],
        ),
    )
    return {
        "flyable": True,
        "has_clear_window": bool(clear_windows),
        "has_sustained_clear_window": has_sustained_clear_window,
        "max_clear_hours": max_clear_hours,
        "has_ceiling_limit": bool(ceiling_limit_windows),
        "best_status": best_win["best_status"],
        "best_priority": STATUS_PRIORITY[best_win["best_status"]],
        "best_feas": best_win["best_feas"],
        "best_comb": best_win["best_comb"],
        "best_aero": best_win["best_aero"],
        "windows": windows,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Score fetched plain paragliding forecasts.")
    parser.add_argument("input_json", type=Path, help="Path to meteo_plaine_<date>.json")
    parser.add_argument("-o", "--output", type=Path, default=None, help="Optional output JSON path")
    parser.add_argument("--fog-lock-pct", type=float, default=85.0)
    parser.add_argument("--fog-hard-pct", type=float, default=92.0)
    parser.add_argument("--fog-mult", type=float, default=0.45)
    parser.add_argument("--transition-wind", type=float, default=11.0)
    parser.add_argument("--transition-aero-mult", type=float, default=0.88)
    parser.add_argument("--wind-weight", type=float, default=0.80)
    parser.add_argument("--dir-weight", type=float, default=0.20)
    parser.add_argument("--vis-weight", type=float, default=0.50)
    parser.add_argument("--gust-warn", type=float, default=26.0)
    parser.add_argument("--hard-max-gust", type=float, default=32.0)
    parser.add_argument("--gust-consensus-threshold", type=float, default=32.0)
    parser.add_argument("--gust-consensus-min-models", type=int, default=2)
    parser.add_argument("--gust-hard-margin", type=float, default=4.0)
    parser.add_argument("--min-dir-score", type=float, default=15.0)
    parser.add_argument("--meso-off-deg", type=float, default=25.0)
    parser.add_argument("--drive-penalty-per-min", type=float, default=0.08)
    parser.add_argument("--drive-penalty-cap", type=float, default=8.0)
    parser.add_argument("--ceiling-limit-aero", type=float, default=55.0)
    parser.add_argument("--ceiling-limit-cloud", type=float, default=85.0)
    parser.add_argument("--ceiling-margin-ideal", type=float, default=100.0)
    parser.add_argument("--ceiling-margin-marginal", type=float, default=50.0)
    parser.add_argument("--end-hour", type=int, default=None, help="Exclusive upper hour bound")
    parser.add_argument("--low-conf-errors", type=int, default=2)
    parser.add_argument("--sector-falloff", type=float, default=12.0)
    parser.add_argument("--sector-floor", type=float, default=15.0)
    parser.add_argument("--min-combined-score", type=float, default=25.0)
    parser.add_argument("--min-unestablished-aero", type=float, default=32.0)
    parser.add_argument("--min-aero-score", type=float, default=30.0)
    parser.add_argument("--min-clear-hours", type=int, default=2)
    parser.add_argument(
        "--include-soup-only",
        action="store_true",
        help="Include SOUP_ONLY windows in recommendations",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="Print detailed hour-by-hour scores instead of ranked recommendations",
    )
    args = parser.parse_args()

    cfg = ScoringConfig(
        fog_lock_threshold_pct=args.fog_lock_pct,
        fog_hard_threshold_pct=args.fog_hard_pct,
        fog_combined_multiplier=args.fog_mult,
        transition_wind_kmh=args.transition_wind,
        transition_aero_multiplier=args.transition_aero_mult,
        wind_weight=args.wind_weight,
        dir_weight=args.dir_weight,
        visibility_penalty_weight=args.vis_weight,
        gust_warn_kmh=args.gust_warn,
        hard_max_gust_kmh=args.hard_max_gust,
        gust_consensus_threshold_kmh=args.gust_consensus_threshold,
        gust_consensus_min_models=args.gust_consensus_min_models,
        gust_hard_margin_kmh=args.gust_hard_margin,
        sector_falloff_deg=args.sector_falloff,
        sector_outside_floor=args.sector_floor,
        min_dir_score=args.min_dir_score,
        meso_off_primary_deg=args.meso_off_deg,
        min_combined_score=args.min_combined_score,
        min_unestablished_aero=args.min_unestablished_aero,
        min_aero_score=args.min_aero_score,
        min_clear_window_hours=args.min_clear_hours,
        drive_penalty_per_min=args.drive_penalty_per_min,
        drive_penalty_cap=args.drive_penalty_cap,
        ceiling_limit_min_aero=args.ceiling_limit_aero,
        ceiling_limit_max_cloud_pct=args.ceiling_limit_cloud,
        ceiling_margin_ideal_m=args.ceiling_margin_ideal,
        ceiling_margin_marginal_m=args.ceiling_margin_marginal,
        end_hour_exclusive=args.end_hour,
        low_conf_max_failed_models=args.low_conf_errors,
        include_soup_only=args.include_soup_only,
    )

    input_json = validate_cwd_path(args.input_json, "input_json")
    payload = json.loads(input_json.read_text(encoding="utf-8"))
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
