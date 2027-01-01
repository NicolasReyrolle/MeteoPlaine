# SPDX-License-Identifier: AGPL-3.0-or-later

"""Console output helpers: verbose hour-by-hour and ranked recommendations."""

from __future__ import annotations

from typing import Any

from meteoplaine.score import ScoringConfig, summarize_site

NO_MESO_TAG = "CONFIANCE_REDUITE | SANS_MESO"
NO_MESO_BADGE = f" [{NO_MESO_TAG}]"

MARGINAL_REASON_LABELS: dict[str, str] = {
    "fog_severe": "brouillard",
    "ceiling_margin_low": "plafond limite",
    "gust_warn": "rafales",
    "combined_below_go": "score<65",
    "transition_unestablished": "transition non etablie",
    "low_confidence": "confiance faible",
    "arome_missing": "AROME absent",
}


def format_marginal_reasons(reasons: list[str] | None) -> str:
    """Format marginal reason codes as a concise comma-separated French string."""
    if not reasons:
        return ""
    return ", ".join(MARGINAL_REASON_LABELS.get(r, r) for r in reasons)


def _hour_tags(h: dict[str, Any]) -> str:
    marginal_str = format_marginal_reasons(h.get("marginal_reasons"))
    parts = [
        " LIM" if h.get("ceiling_limit") else "",
        " OFF" if h.get("meso_both_off_sector") else "",
        " GFS_G_IGN" if h.get("gfs_gust_ignored") else "",
        " NO_PBL" if not h.get("pbl_available", True) else "",
        f" [pourquoi: {marginal_str}]" if h.get("status") == "MARGINAL" and marginal_str else "",
    ]
    return "".join(parts)


def _verbose_site_header(site: dict[str, Any]) -> str:
    """Format the header line tags for a site in verbose output."""
    tags: list[str] = []
    if not site["official"]:
        tags.append("[NON-OFFICIEL]")
    if site.get("failed_models"):
        tags.append(f"[ERR:{','.join(site['failed_models'])}]")
    if site.get("unavailable_models"):
        tags.append(f"[UNAVAIL:{','.join(site['unavailable_models'])}]")
    if site.get("no_meso_models"):
        tags.append(NO_MESO_BADGE.strip())
    if site.get("low_confidence"):
        tags.append("[LOW_CONF]")
    if site.get("elevation_missing"):
        tags.append("[ELEV_MANQUANTE]")
    if site.get("pbl_missing"):
        tags.append("[PBL_MANQUANTE]")
    suffix = f" {' '.join(tags)}" if tags else ""
    return (
        f"{site['name']}{suffix}: "
        f"feas_max={site['best_feasibility_score']} "
        f"aero_max={site['best_aerology_score']} combined_max={site['best_combined_score']} "
        f"fog_lock={site['any_fog_lock']}"
    )


def _format_ceiling_margin(h: dict[str, Any]) -> str:
    """Format ceiling margin in meters or 'n/a' when unavailable."""
    margin = h.get("ceiling_margin_m")
    return f"{margin:.0f}m" if isinstance(margin, (int, float)) else "n/a"


def print_verbose(scored: dict[str, Any]) -> None:
    """Print detailed hour-by-hour breakdown for all sites."""
    _print_horizon_warning(scored)
    _print_elevation_warnings(scored)
    _print_pbl_warnings(scored)
    for site in scored["sites"]:
        print(_verbose_site_header(site))
        for h in site["hours"]:
            margin_str = _format_ceiling_margin(h)
            pbl_val = h.get("pbl_rising")
            pbl_str = "n/a" if pbl_val is None else str(pbl_val)
            print(
                f"  {h['hour']} -> {h['status']:8s}{_hour_tags(h)} feas={h['feasibility_score']:5.1f} "
                f"aero={h['aerology_score']:5.1f} dir={h['dir_score']:5.1f} vis={h['visibility_score']:5.1f} "
                f"comb={h['combined_score']:5.1f} gust_max={h['max_gust_kmh']:4.1f} "
                f"gust_med={h['median_gust_kmh']:4.1f} "
                f"disp={h['dispersion_penalty']:.2f} cloud_eff={h['cloud_low_eff_pct']:5.1f}% "
                f"ceil={margin_str} trans={h['transition_established']} pbl={pbl_str}"
            )


def _print_elevation_warnings(scored: dict[str, Any]) -> None:
    """Warn explicitly which sites or models are missing elevation data."""
    sites_missing = scored.get("sites_missing_elevation") or []
    if sites_missing:
        print(
            "[AVERTISSEMENT] Altitude de decollage (elevation_m) manquante "
            f"(calcul plafond neutre) : {', '.join(sites_missing)}."
        )

    model_missing = scored.get("missing_model_elevations") or {}
    if model_missing:
        grouped_sets = {tuple(sorted(models)) for models in model_missing.values()}
        if len(grouped_sets) == 1 and len(model_missing) > 1:
            common_models = ", ".join(next(iter(grouped_sets)))
            print(
                "[AVERTISSEMENT] Altitude modele (model_elevation_m) manquante "
                f"(calcul plafond neutre) pour {len(model_missing)} sites : {common_models}."
            )
        else:
            details = "; ".join(
                f"{site_name} ({', '.join(models)})"
                for site_name, models in sorted(model_missing.items())
            )
            print(
                "[AVERTISSEMENT] Altitude modele (model_elevation_m) manquante "
                f"(calcul plafond neutre) : {details}."
            )


def _print_pbl_warnings(scored: dict[str, Any]) -> None:
    """Warn explicitly when boundary layer height (pbl_m) is missing for transition checks."""
    sites_missing = scored.get("sites_missing_pbl") or []
    if not sites_missing:
        return
    total_sites = len(scored.get("sites") or [])
    if total_sites > 1 and len(sites_missing) == total_sites:
        print(
            "[AVERTISSEMENT] Hauteur de couche limite (pbl_m, fournie par gfs_seamless) "
            f"manquante sur les {len(sites_missing)} sites (controle de transition PBL neutre)."
        )
    else:
        print(
            "[AVERTISSEMENT] Hauteur de couche limite (pbl_m, fournie par gfs_seamless) "
            f"manquante (controle de transition PBL neutre) : {', '.join(sites_missing)}."
        )


def _print_horizon_warning(scored: dict[str, Any]) -> None:
    """Print a dedicated warning banner when meso-scale models are unavailable (long-range)."""
    unavail = scored.get("unavailable_models") or []
    if scored.get("no_meso_models"):
        models_label = f" ({', '.join(unavail)})" if unavail else ""
        print(
            f"[ATTENTION] Prevision long terme / confiance reduite : "
            f"aucun modele meso-echelle disponible{models_label}."
        )
    elif unavail:
        print(f"[INFO] Modeles hors horizon / sans donnees : {', '.join(unavail)}.")


def _site_tags(site: dict[str, Any], summary: dict[str, Any]) -> str:
    tags: list[str] = []
    if not site["official"]:
        tags.append("NON-OFFICIEL")
    if site["xc_star"]:
        tags.append("XC*")
    if site.get("no_meso_models"):
        tags.append(NO_MESO_TAG)
    if not summary["has_clear_window"] and summary["has_ceiling_limit"]:
        tags.append("PLAFOND_LIMITE")
    if site.get("failed_models"):
        tags.append(f"ERR:{','.join(site['failed_models'])}")
    return f" [{' | '.join(tags)}]" if tags else ""


def _window_suffix(w: dict[str, Any]) -> str:
    notes: list[str] = []
    if w.get("ceiling_limit") and w["fog_locked"]:
        notes.append("plafond limite")
    elif w["fog_locked"]:
        notes.append("brouillard")
    if w.get("best_status") == "MARGINAL":
        reasons_str = format_marginal_reasons(w.get("marginal_reasons"))
        if reasons_str:
            notes.append(reasons_str)
    return f" ({'; '.join(notes)})" if notes else ""


def _sort_key(item: tuple[dict[str, Any], dict[str, Any]]) -> tuple:
    site, summary = item
    return (
        summary["best_priority"],
        int(summary["has_clear_window"]),
        summary["best_feas"],
        summary["best_comb"],
        summary["best_aero"],
        -int(site.get("drive_min", 999)),
    )


def _classify_site(
    site: dict[str, Any],
    summary: dict[str, Any],
) -> str:
    if site.get("low_confidence"):
        return "low_conf"
    if not summary["flyable"]:
        return "skipped"
    if summary["has_clear_window"] and summary["has_sustained_clear_window"]:
        return "recommended"
    if summary["has_clear_window"]:
        return "isolated_clear"
    if summary["has_ceiling_limit"]:
        return "ceiling_limit"
    return "fog_only"


def _print_recommended(recommended: list[tuple[dict[str, Any], dict[str, Any]]]) -> None:
    if not recommended:
        print("Aucun site hors brouillard ou plafond limite sur la fenetre.")
        return
    for rank, (site, summary) in enumerate(recommended, start=1):
        win_parts = [
            f"{w['label']} {w['best_status']}{_window_suffix(w)}" for w in summary["windows"]
        ]
        print(
            f"{rank:2d}. {site['name']}{_site_tags(site, summary)} ({site['drive_min']} min) "
            f"-> {summary['best_status']} | feas={summary['best_feas']:.1f} "
            f"comb={summary['best_comb']:.1f} aero={summary['best_aero']:.1f} | "
            f"{' ; '.join(win_parts)}"
        )


def _print_isolated_clear(items: list[tuple[dict[str, Any], dict[str, Any]]]) -> None:
    print(f"\nCreneaux isoles / a confirmer ({len(items)}) :")
    for site, summary in items:
        win_parts = [
            f"{w['label']} {w['best_status']}{_window_suffix(w)}" for w in summary["windows"]
        ]
        badge = NO_MESO_BADGE if site.get("no_meso_models") else ""
        print(
            f"  - {site['name']}{badge} ({site['drive_min']} min) | "
            f"feas={summary['best_feas']:.1f} aero={summary['best_aero']:.1f} | "
            f"{' ; '.join(win_parts)}"
        )


def _print_ceiling_limit(items: list[tuple[dict[str, Any], dict[str, Any]]]) -> None:
    print(f"\nPlafond limite uniquement ({len(items)}) :")
    for site, summary in items:
        win_parts = [
            f"{w['label']} {w['best_status']}{_window_suffix(w)}" for w in summary["windows"]
        ]
        print(
            f"  - {site['name']}{_site_tags(site, summary)} ({site['drive_min']} min) | "
            f"feas={summary['best_feas']:.1f} aero={summary['best_aero']:.1f} | "
            f"{' ; '.join(win_parts)}"
        )


def _print_fog_only(items: list[tuple[dict[str, Any], dict[str, Any]]]) -> None:
    print(f"\nSous plafond / brouillard uniquement ({len(items)}) :")
    for site, summary in items:
        win_parts = [f"{w['label']}" for w in summary["windows"]]
        badge = NO_MESO_BADGE if site.get("no_meso_models") else ""
        print(
            f"  - {site['name']}{badge} ({site['drive_min']} min) | "
            f"feas={summary['best_feas']:.1f} aero={summary['best_aero']:.1f} | "
            f"{' ; '.join(win_parts)}"
        )


def _print_low_conf(items: list[tuple[dict[str, Any], dict[str, Any]]]) -> None:
    print("\nDonnees incompletes (non classes) :")
    for site, summary in items:
        errs = ",".join(site.get("failed_models", []))
        status = summary["best_status"] if summary["flyable"] else "NO_GO"
        print(f"  - {site['name']} [LOW_CONF | err:{errs}] -> {status}")


def _skipped_label(site: dict[str, Any]) -> str:
    label = site["name"]
    if site.get("failed_models"):
        label = f"{label} [err:{','.join(site['failed_models'])}]"
    return label


def print_recommendations(scored: dict[str, Any], cfg: ScoringConfig) -> None:
    """Print ranked recommendations, isolated clear windows, ceiling-limit, fog-only, low-confidence, and skipped."""
    buckets: dict[str, list] = {
        "recommended": [],
        "isolated_clear": [],
        "ceiling_limit": [],
        "fog_only": [],
        "low_conf": [],
        "skipped": [],
    }

    for site in scored["sites"]:
        summary = summarize_site(site, cfg=cfg)
        key = _classify_site(site, summary)
        value = _skipped_label(site) if key == "skipped" else (site, summary)
        buckets[key].append(value)

    for key in ("recommended", "isolated_clear", "ceiling_limit", "fog_only"):
        buckets[key].sort(key=_sort_key, reverse=True)

    print(f"=== Recommandations {scored['date']} ({scored['window']}) ===")
    _print_horizon_warning(scored)
    _print_elevation_warnings(scored)
    _print_pbl_warnings(scored)
    _print_recommended(buckets["recommended"])
    if buckets["isolated_clear"]:
        _print_isolated_clear(buckets["isolated_clear"])
    if buckets["ceiling_limit"]:
        _print_ceiling_limit(buckets["ceiling_limit"])
    if buckets["fog_only"]:
        _print_fog_only(buckets["fog_only"])
    if buckets["low_conf"]:
        _print_low_conf(buckets["low_conf"])
    if buckets["skipped"]:
        print(f"\nNon recommandes ({len(buckets['skipped'])}) : {', '.join(buckets['skipped'])}")
