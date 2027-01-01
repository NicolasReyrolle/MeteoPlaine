# SPDX-License-Identifier: AGPL-3.0-or-later

"""Render a self-contained mobile-first HTML page from scored MeteoPlaine JSON files."""

from __future__ import annotations

import argparse
import datetime
import importlib.metadata
import json
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from jinja2 import Environment, PackageLoader, select_autoescape

from meteoplaine._output import format_marginal_reasons
from meteoplaine._pathguard import validate_confined_path, validate_cwd_path
from meteoplaine.fetch import DEFAULT_SITES_PATH, load_sites
from meteoplaine.score import STATUS_PRIORITY, ScoringConfig, summarize_site

PARIS_TZ = ZoneInfo("Europe/Paris")
DEFAULT_OUTPUT_PATH = Path("index.html")
DEFAULT_TEMPLATE_NAME = "index.html.j2"

DAY_SLOTS: tuple[tuple[str, str, int], ...] = (
    ("today", "Aujourd'hui", 0),
    ("tomorrow", "Demain", 1),
    ("day2", "J+2", 2),
)

_CARDINAL_POINTS = ("N", "NE", "E", "SE", "S", "SO", "O", "NO")
_FRENCH_WEEKDAYS = ("lun.", "mar.", "mer.", "jeu.", "ven.", "sam.", "dim.")
_FRENCH_MONTHS = (
    "",
    "janv.",
    "févr.",
    "mars",
    "avr.",
    "mai",
    "juin",
    "juil.",
    "août",
    "sept.",
    "oct.",
    "nov.",
    "déc.",
)

_STATUS_META: dict[str, tuple[str, str]] = {
    "GO": ("go", "GO"),
    "MARGINAL": ("marginal", "MARGINAL"),
    "SOUP_ONLY": ("soup-only", "SOUP_ONLY"),
    "NO_GO": ("no-go", "NO_GO"),
}


def get_app_version() -> str:
    """Return the installed package version from importlib.metadata."""
    return importlib.metadata.version("meteoplaine")


def format_french_date(date_str: str | None) -> str:
    """Format an ISO date YYYY-MM-DD as a compact French label (e.g. 'ven. 1 janv.')."""
    if not date_str:
        return ""
    try:
        d = datetime.date.fromisoformat(date_str)
    except ValueError:
        return date_str
    return f"{_FRENCH_WEEKDAYS[d.weekday()]} {d.day} {_FRENCH_MONTHS[d.month]}"


def _deg_to_cardinal(deg: float) -> str:
    idx = round((deg % 360.0) / 45.0) % 8
    return _CARDINAL_POINTS[idx]


def format_sectors(sectors: list[dict[str, Any]]) -> list[dict[str, str]]:
    """Convert numeric wind sectors into readable French cardinal ranges."""
    formatted: list[dict[str, str]] = []
    for sec in sectors:
        try:
            min_deg = float(sec["min_deg"])
            max_deg = float(sec["max_deg"])
        except (KeyError, TypeError, ValueError):
            continue
        role = str(sec.get("role", "primary"))
        cardinal = f"{_deg_to_cardinal(min_deg)}–{_deg_to_cardinal(max_deg)}"
        degrees = f"{min_deg:.0f}°–{max_deg:.0f}°"
        formatted.append(
            {
                "label": f"{cardinal} ({degrees})",
                "role": role,
                "role_label": {
                    "primary": "Principal",
                    "alt": "Alternatif",
                    "tolerance": "Tolérance",
                }.get(role, role),
            }
        )
    return formatted


def _format_window_local(window: dict[str, Any]) -> str:
    start_local = str(window["start"])
    end_int = int(window["end_int"]) % 24
    return f"{start_local}–{end_int:02d}:00"


def _build_confidence(site: dict[str, Any]) -> dict[str, str]:
    if site.get("low_confidence"):
        return {"level": "low", "icon": "○", "label": "Confiance faible"}
    if site.get("no_meso_models") or site.get("reduced_confidence"):
        return {"level": "reduced", "icon": "◐", "label": "Confiance réduite"}
    return {"level": "high", "icon": "●", "label": "Confiance élevée"}


def _build_model_alerts(site: dict[str, Any]) -> list[dict[str, str]]:
    alerts: list[dict[str, str]] = []
    if site.get("no_meso_models"):
        alerts.append({"kind": "warn", "label": "Sans modèle méso"})
    if site.get("low_confidence"):
        alerts.append({"kind": "danger", "label": "Données incomplètes"})
    if site.get("failed_models"):
        alerts.append({"kind": "danger", "label": f"Erreurs : {', '.join(site['failed_models'])}"})
    if site.get("unavailable_models"):
        alerts.append(
            {"kind": "info", "label": f"Indispo : {', '.join(site['unavailable_models'])}"}
        )
    missing_models = sorted(
        set(site.get("missing_expected_models") or [])
        - set(site.get("failed_models") or [])
        - set(site.get("unavailable_models") or [])
    )
    if missing_models:
        alerts.append({"kind": "warn", "label": f"Modèles manquants : {', '.join(missing_models)}"})
    if site.get("elevation_missing"):
        alerts.append({"kind": "info", "label": "Altitude déco manquante"})
    if site.get("pbl_missing"):
        alerts.append({"kind": "info", "label": "PBL manquante"})
    return alerts


def _build_weather_alerts(
    summary: dict[str, Any],
    hours: list[dict[str, Any]],
    cfg: ScoringConfig,
) -> list[dict[str, str]]:
    alerts: list[dict[str, str]] = []
    if any(float(h.get("max_gust_kmh", 0.0)) >= cfg.gust_warn_kmh for h in hours):
        peak_gust = max(float(h.get("max_gust_kmh", 0.0)) for h in hours)
        alerts.append({"kind": "warn", "label": f"Rafales {peak_gust:.0f} km/h"})
    if any(h.get("fog_locked") for h in hours):
        alerts.append({"kind": "warn", "label": "Brouillard / stratus"})
    if not summary["has_clear_window"] and summary["has_ceiling_limit"]:
        alerts.append({"kind": "warn", "label": "Plafond limite"})
    if any(float(h.get("max_precip_mm", 0.0)) >= 0.5 for h in hours):
        alerts.append({"kind": "danger", "label": "Précipitations"})
    if any(h.get("gfs_gust_ignored") for h in hours):
        alerts.append({"kind": "info", "label": "Rafale GFS isolée ignorée"})
    if any(h.get("meso_both_off_sector") for h in hours):
        alerts.append({"kind": "info", "label": "Méso hors secteur"})
    return alerts


def _build_site_alerts(
    site: dict[str, Any],
    summary: dict[str, Any],
    hours: list[dict[str, Any]],
    cfg: ScoringConfig,
) -> list[dict[str, str]]:
    return [
        *_build_model_alerts(site),
        *_build_weather_alerts(summary, hours, cfg),
    ]


def _build_global_banners(scored: dict[str, Any]) -> list[dict[str, str]]:
    banners: list[dict[str, str]] = []
    unavail = scored.get("unavailable_models") or []
    if scored.get("no_meso_models"):
        suffix = f" ({', '.join(unavail)})" if unavail else ""
        banners.append(
            {
                "kind": "warn",
                "text": (
                    "Prévision long terme / confiance réduite : "
                    f"aucun modèle méso-échelle disponible{suffix}."
                ),
            }
        )
    elif unavail:
        banners.append(
            {
                "kind": "info",
                "text": f"Modèles hors horizon ou indisponibles : {', '.join(unavail)}.",
            }
        )
    sites_missing_elev = scored.get("sites_missing_elevation") or []
    if sites_missing_elev:
        banners.append(
            {
                "kind": "info",
                "text": (
                    "Altitude de décollage manquante (calcul plafond neutre) : "
                    f"{', '.join(sites_missing_elev)}."
                ),
            }
        )
    sites_missing_pbl = scored.get("sites_missing_pbl") or []
    if sites_missing_pbl:
        banners.append(
            {
                "kind": "info",
                "text": (
                    "Hauteur de couche limite (pbl_m) absente pour "
                    f"{len(sites_missing_pbl)} site(s) (contrôle PBL neutre)."
                ),
            }
        )
    return banners


def _prepare_hour(h: dict[str, Any]) -> dict[str, Any]:
    status = str(h.get("status", "NO_GO"))
    status_slug, status_label = _STATUS_META.get(status, ("no-go", status))
    margin = h.get("ceiling_margin_m")
    margin_str = f"{margin:.0f} m" if isinstance(margin, (int, float)) else "n/a"
    pbl_rising = h.get("pbl_rising")
    if pbl_rising is None:
        pbl_label = "n/a"
    elif pbl_rising:
        pbl_label = "↑"
    else:
        pbl_label = "↓"
    local_hour = str(h.get("hour", ""))
    marginal_reasons_str = (
        format_marginal_reasons(h.get("marginal_reasons")) if status == "MARGINAL" else ""
    )
    return {
        "local_hour": local_hour,
        "status": status,
        "status_slug": status_slug,
        "status_label": status_label,
        "marginal_reasons_str": marginal_reasons_str,
        "feasibility_score": float(h.get("feasibility_score", 0.0)),
        "aerology_score": float(h.get("aerology_score", 0.0)),
        "dir_score": float(h.get("dir_score", 0.0)),
        "visibility_score": float(h.get("visibility_score", 0.0)),
        "combined_score": float(h.get("combined_score", 0.0)),
        "max_gust_kmh": float(h.get("max_gust_kmh", 0.0)),
        "median_gust_kmh": float(h.get("median_gust_kmh", 0.0)),
        "cloud_low_eff_pct": float(h.get("cloud_low_eff_pct", 0.0)),
        "max_precip_mm": float(h.get("max_precip_mm", 0.0)),
        "ceiling_margin_str": margin_str,
        "transition_established": bool(h.get("transition_established", False)),
        "pbl_label": pbl_label,
        "fog_locked": bool(h.get("fog_locked", False)),
        "ceiling_limit": bool(h.get("ceiling_limit", False)),
    }


def _site_sort_key(card: dict[str, Any]) -> tuple[Any, ...]:
    return (
        int(not card["low_confidence"]),
        int(card["is_flyable"]),
        int(card["best_priority"]),
        int(card["has_clear_window"]),
        float(card["best_feasibility_score"]),
        float(card["best_combined_score"]),
        float(card["best_aerology_score"]),
        -int(card["drive_min"]),
    )


def _prepare_window(w: dict[str, Any]) -> dict[str, Any]:
    is_marginal = w.get("best_status") == "MARGINAL"
    return {
        "label": _format_window_local(w),
        "best_status": str(w["best_status"]),
        "fog_locked": bool(w.get("fog_locked", False)),
        "ceiling_limit": bool(w.get("ceiling_limit", False)),
        "marginal_reasons_str": format_marginal_reasons(w.get("marginal_reasons"))
        if is_marginal
        else "",
    }


def _collect_marginal_reasons(windows: list[dict[str, Any]]) -> list[str]:
    seen: list[str] = []
    for w in windows:
        if w.get("best_status") == "MARGINAL":
            for reason in w.get("marginal_reasons") or []:
                if reason not in seen:
                    seen.append(reason)
    return seen


def _prepare_site_card(
    site: dict[str, Any],
    cfg: ScoringConfig,
) -> dict[str, Any]:
    summary = summarize_site(site, cfg=cfg)
    raw_hours = list(site.get("hours") or [])
    prepared_hours = [_prepare_hour(h) for h in raw_hours]
    best_status = str(summary["best_status"])
    status_slug, status_label = _STATUS_META.get(best_status, ("no-go", best_status))
    windows_local = [_prepare_window(w) for w in summary["windows"]]
    marginal_reasons = (
        _collect_marginal_reasons(summary["windows"]) if best_status == "MARGINAL" else []
    )
    return {
        "name": str(site.get("name", "")),
        "country": str(site.get("country", "")),
        "drive_min": int(site.get("drive_min", 0)),
        "official": bool(site.get("official", True)),
        "xc_star": bool(site.get("xc_star", False)),
        "low_confidence": bool(site.get("low_confidence", False)),
        "is_flyable": bool(summary["flyable"]),
        "is_no_go": best_status == "NO_GO",
        "best_status": best_status,
        "status_slug": status_slug,
        "status_label": status_label,
        "marginal_reasons_str": format_marginal_reasons(marginal_reasons),
        "best_priority": int(STATUS_PRIORITY.get(best_status, 0)),
        "has_clear_window": bool(summary["has_clear_window"]),
        "has_ceiling_limit": bool(summary["has_ceiling_limit"]),
        "best_feasibility_score": float(site.get("best_feasibility_score", 0.0)),
        "best_combined_score": float(site.get("best_combined_score", 0.0)),
        "best_aerology_score": float(site.get("best_aerology_score", 0.0)),
        "windows": windows_local,
        "confidence": _build_confidence(site),
        "alerts": _build_site_alerts(site, summary, raw_hours, cfg),
        "hours": prepared_hours,
    }


def _config_from_scored(scored: dict[str, Any], include_soup_only: bool) -> ScoringConfig:
    raw_cfg = scored.get("config")
    valid_fields = ScoringConfig.__dataclass_fields__
    kwargs: dict[str, Any] = {}
    if isinstance(raw_cfg, dict):
        kwargs = {k: v for k, v in raw_cfg.items() if k in valid_fields}
    if include_soup_only:
        kwargs["include_soup_only"] = True
    return ScoringConfig(**kwargs)


def _prepare_day_tab(
    slot_id: str,
    title: str,
    scored: dict[str, Any] | None,
    expected_date: str,
    include_soup_only: bool,
) -> dict[str, Any]:
    if scored is None:
        return {
            "id": slot_id,
            "title": title,
            "date": expected_date,
            "date_label": format_french_date(expected_date),
            "available": False,
            "window_label": "",
            "banners": [],
            "sites": [],
            "flyable_count": 0,
            "no_go_count": 0,
        }
    date_str = str(scored.get("date") or expected_date)
    cfg = _config_from_scored(scored, include_soup_only=include_soup_only)
    cards = [_prepare_site_card(s, cfg) for s in (scored.get("sites") or [])]
    cards.sort(key=_site_sort_key, reverse=True)
    no_go_count = sum(1 for c in cards if c["is_no_go"])
    return {
        "id": slot_id,
        "title": title,
        "date": date_str,
        "date_label": format_french_date(date_str),
        "available": True,
        "window_label": str(scored.get("window") or ""),
        "banners": _build_global_banners(scored),
        "sites": cards,
        "flyable_count": len(cards) - no_go_count,
        "no_go_count": no_go_count,
    }


def classify_day_slots(
    datasets: list[dict[str, Any]],
    reference_date: datetime.date,
) -> dict[str, dict[str, Any] | None]:
    """Assign scored datasets to today/tomorrow/day2 slots by ISO date."""
    expected_dates = {
        slot_id: (reference_date + datetime.timedelta(days=offset)).isoformat()
        for slot_id, _title, offset in DAY_SLOTS
    }
    by_date: dict[str, dict[str, Any]] = {}
    for ds in datasets:
        date_val = ds.get("date")
        if isinstance(date_val, str) and date_val:
            by_date[date_val] = ds

    return {slot_id: by_date.get(expected_dates[slot_id]) for slot_id, _title, _offset in DAY_SLOTS}


def prepare_directory_sites(sites: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Build display rows for the reference directory tab."""
    rows: list[dict[str, Any]] = []
    for site in sites:
        lat = site.get("lat")
        lon = site.get("lon")
        coords = (
            f"{float(lat):.3f}, {float(lon):.3f}"
            if isinstance(lat, (int, float)) and isinstance(lon, (int, float))
            else "n/a"
        )
        elev = site.get("elevation_m")
        rows.append(
            {
                "name": str(site.get("name", "")),
                "country": str(site.get("country", "")),
                "drive_min": int(site.get("drive_min", 0)),
                "elevation_str": f"{int(elev)} m" if isinstance(elev, (int, float)) else "n/a",
                "official": bool(site.get("official", True)),
                "xc_star": bool(site.get("xc_star", False)),
                "sectors": format_sectors(site.get("sectors") or []),
                "coords": coords,
            }
        )
    rows.sort(key=lambda r: r["name"].casefold())
    return rows


def render_html(
    datasets: list[dict[str, Any]],
    directory_sites: list[dict[str, Any]],
    *,
    reference_date: datetime.date | None = None,
    generated_at: datetime.datetime | None = None,
    include_soup_only: bool = False,
) -> str:
    """Render the complete self-contained HTML page from scored datasets."""
    now_paris = (generated_at or datetime.datetime.now(PARIS_TZ)).astimezone(PARIS_TZ)
    ref_date = reference_date or now_paris.date()
    slot_map = classify_day_slots(datasets, ref_date)

    days = [
        _prepare_day_tab(
            slot_id=slot_id,
            title=title,
            scored=slot_map[slot_id],
            expected_date=(ref_date + datetime.timedelta(days=offset)).isoformat(),
            include_soup_only=include_soup_only,
        )
        for slot_id, title, offset in DAY_SLOTS
    ]

    env = Environment(
        loader=PackageLoader("meteoplaine", "templates"),
        autoescape=select_autoescape(["html", "j2"]),
        trim_blocks=True,
        lstrip_blocks=True,
    )
    template = env.get_template(DEFAULT_TEMPLATE_NAME)
    return template.render(
        days=days,
        directory_sites=prepare_directory_sites(directory_sites),
        generated_at_label=now_paris.strftime("%d/%m/%Y à %H:%M"),
        generated_at_iso=now_paris.isoformat(timespec="minutes"),
        app_version=get_app_version(),
    )


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Render a self-contained mobile-first HTML page from scored JSON files."
    )
    parser.add_argument(
        "inputs",
        nargs="+",
        type=Path,
        help="One or more scored JSON files (output of meteoplaine-score -o).",
    )
    parser.add_argument(
        "-o",
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT_PATH,
        help=f"Output HTML file path (default: {DEFAULT_OUTPUT_PATH}).",
    )
    parser.add_argument(
        "--sites",
        type=Path,
        default=DEFAULT_SITES_PATH,
        help=f"Site catalogue JSON for the directory tab (default: {DEFAULT_SITES_PATH}).",
    )
    parser.add_argument(
        "--reference-date",
        default=None,
        help="Reference date YYYY-MM-DD for Today/Tomorrow/J+2 mapping (default: today Paris).",
    )
    parser.add_argument(
        "--include-soup-only",
        action="store_true",
        help="Include SOUP_ONLY windows in summary labels and ranking.",
    )
    args = parser.parse_args()

    datasets: list[dict[str, Any]] = []
    for raw_path in args.inputs:
        input_path = validate_cwd_path(raw_path, "inputs")
        datasets.append(json.loads(input_path.read_text(encoding="utf-8")))

    if args.sites == DEFAULT_SITES_PATH:
        sites_path = validate_confined_path(args.sites, DEFAULT_SITES_PATH.parent, "--sites")
    else:
        sites_path = validate_cwd_path(args.sites, "--sites")
    directory_sites = load_sites(sites_path)

    ref_date: datetime.date | None = None
    if args.reference_date is not None:
        try:
            ref_date = datetime.date.fromisoformat(args.reference_date)
        except ValueError:
            parser.error(f"Invalid --reference-date: {args.reference_date!r} (expected YYYY-MM-DD)")

    html = render_html(
        datasets,
        directory_sites,
        reference_date=ref_date,
        include_soup_only=args.include_soup_only,
    )

    output_path = validate_cwd_path(args.output, "--output")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(html, encoding="utf-8")
    print(f"Rendered {len(datasets)} forecast file(s) to {output_path}")


if __name__ == "__main__":
    main()
