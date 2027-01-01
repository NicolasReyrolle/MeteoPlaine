# SPDX-License-Identifier: AGPL-3.0-or-later

"""Elevation-aware ceiling clearance computation (LCL with PBL fallback)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from meteoplaine._values import clean_float

if TYPE_CHECKING:
    from meteoplaine.score import ScoringConfig


def _model_ceiling_margins(
    row: dict[str, Any],
    model_elev: float,
    takeoff_elevation_m: float,
) -> tuple[float | None, float | None]:
    """Compute (lcl_margin_m, pbl_margin_m) above takeoff for a single model row."""
    temp_c = clean_float(row.get("temp_c"))
    dewpoint_c = clean_float(row.get("dewpoint_c"))
    lcl_margin = (
        model_elev + max(0.0, 125.0 * (temp_c - dewpoint_c)) - takeoff_elevation_m
        if temp_c is not None and dewpoint_c is not None
        else None
    )
    pbl_m = clean_float(row.get("pbl_m"))
    pbl_margin = (
        model_elev + pbl_m - takeoff_elevation_m if pbl_m is not None and pbl_m >= 0.0 else None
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
    model_elev = clean_float(row.get("model_elevation_m"))
    if model_elev is not None:
        return model_elev
    if model_elevations is not None:
        return clean_float(model_elevations.get(model))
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
