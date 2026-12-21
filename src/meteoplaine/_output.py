"""Console output helpers: verbose hour-by-hour and ranked recommendations."""

from __future__ import annotations

from typing import Any

from meteoplaine.score import STATUS_PRIORITY, ScoringConfig, summarize_site


def _hour_tags(h: dict[str, Any]) -> str:
    parts = [" LIM" if h.get("ceiling_limit") else "", " OFF" if h.get("meso_both_off_sector") else "", " GFS_G_IGN" if h.get("gfs_gust_ignored") else ""]
    return "".join(parts)


def print_verbose(scored: dict[str, Any]) -> None:
    """Print detailed hour-by-hour breakdown for all sites."""
    for site in scored["sites"]:
        tag = "" if site["official"] else " [NON-OFFICIEL]"
        err_tag = f" [ERR:{','.join(site['failed_models'])}]" if site.get("failed_models") else ""
        conf_tag = " [LOW_CONF]" if site.get("low_confidence") else ""
        print(
            f"{site['name']}{tag}{err_tag}{conf_tag}: feas_max={site['best_feasibility_score']} "
            f"aero_max={site['best_aerology_score']} combined_max={site['best_combined_score']} "
            f"fog_lock={site['any_fog_lock']}"
        )
        for h in site["hours"]:
            print(
                f"  {h['hour']} -> {h['status']:8s}{_hour_tags(h)} feas={h['feasibility_score']:5.1f} "
                f"aero={h['aerology_score']:5.1f} dir={h['dir_score']:5.1f} vis={h['visibility_score']:5.1f} "
                f"comb={h['combined_score']:5.1f} gust_max={h['max_gust_kmh']:4.1f} "
                f"gust_med={h['median_gust_kmh']:4.1f} "
                f"disp={h['dispersion_penalty']:.2f} cloud_eff={h['cloud_low_eff_pct']:5.1f}% "
                f"trans={h['transition_established']}"
            )


def print_recommendations(scored: dict[str, Any], cfg: ScoringConfig) -> None:
    """Print ranked recommendations, isolated clear windows, fog-only sites, low-confidence, and skipped."""
    recommended: list[tuple[dict[str, Any], dict[str, Any]]] = []
    isolated_clear: list[tuple[dict[str, Any], dict[str, Any]]] = []
    fog_only: list[tuple[dict[str, Any], dict[str, Any]]] = []
    low_conf: list[tuple[dict[str, Any], dict[str, Any]]] = []
    skipped: list[str] = []

    for site in scored["sites"]:
        summary = summarize_site(site, cfg=cfg)
        label = site["name"]
        if site.get("failed_models"):
            label = f"{label} [err:{','.join(site['failed_models'])}]"

        if site.get("low_confidence"):
            low_conf.append((site, summary))
        elif not summary["flyable"]:
            skipped.append(label)
        elif summary["has_clear_window"] and summary["has_sustained_clear_window"]:
            recommended.append((site, summary))
        elif summary["has_clear_window"]:
            isolated_clear.append((site, summary))
        else:
            fog_only.append((site, summary))

    sort_key = lambda item: (
        item[1]["best_priority"],
        int(item[1]["has_clear_window"]),
        item[1]["best_feas"],
        item[1]["best_comb"],
        item[1]["best_aero"],
        -int(item[0].get("drive_min", 999)),
    )

    recommended.sort(key=sort_key, reverse=True)
    isolated_clear.sort(key=sort_key, reverse=True)
    fog_only.sort(key=sort_key, reverse=True)

    print(f"=== Recommandations {scored['date']} ({scored['window']}) ===")
    if not recommended:
        print("Aucun site hors brouillard ou plafond limite sur la fenetre.")
    else:
        for rank, (site, summary) in enumerate(recommended, start=1):
            tags: list[str] = []
            if not site["official"]:
                tags.append("NON-OFFICIEL")
            if site["xc_star"]:
                tags.append("XC*")
            if not summary["has_clear_window"] and summary["has_ceiling_limit"]:
                tags.append("PLAFOND_LIMITE")
            if site.get("failed_models"):
                tags.append(f"ERR:{','.join(site['failed_models'])}")
            tag_str = f" [{' | '.join(tags)}]" if tags else ""

            win_parts = []
            for w in summary["windows"]:
                suffix = ""
                if w.get("ceiling_limit") and w["fog_locked"]:
                    suffix = " (plafond limite)"
                elif w["fog_locked"]:
                    suffix = " (brouillard)"
                win_parts.append(f"{w['label']} {w['best_status']}{suffix}")
            print(
                f"{rank:2d}. {site['name']}{tag_str} ({site['drive_min']} min) "
                f"-> {summary['best_status']} | feas={summary['best_feas']:.1f} "
                f"comb={summary['best_comb']:.1f} aero={summary['best_aero']:.1f} | "
                f"{' ; '.join(win_parts)}"
            )

    if isolated_clear:
        print(f"\nCreneaux isoles / a confirmer ({len(isolated_clear)}) :")
        for site, summary in isolated_clear:
            win_parts = [f"{w['label']} {w['best_status']}" for w in summary["windows"]]
            print(
                f"  - {site['name']} ({site['drive_min']} min) | "
                f"feas={summary['best_feas']:.1f} aero={summary['best_aero']:.1f} | "
                f"{' ; '.join(win_parts)}"
            )

    if fog_only:
        print(f"\nSous plafond / brouillard uniquement ({len(fog_only)}) :")
        for site, summary in fog_only:
            win_parts = [f"{w['label']}" for w in summary["windows"]]
            print(
                f"  - {site['name']} ({site['drive_min']} min) | "
                f"feas={summary['best_feas']:.1f} aero={summary['best_aero']:.1f} | "
                f"{' ; '.join(win_parts)}"
            )

    if low_conf:
        print("\nDonnees incompletes (non classes) :")
        for site, summary in low_conf:
            errs = ",".join(site.get("failed_models", []))
            status = summary["best_status"] if summary["flyable"] else "NO_GO"
            print(f"  - {site['name']} [LOW_CONF | err:{errs}] -> {status}")

    if skipped:
        print(f"\nNon recommandes ({len(skipped)}) : {', '.join(skipped)}")
