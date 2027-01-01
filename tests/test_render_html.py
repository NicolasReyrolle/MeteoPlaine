# SPDX-License-Identifier: AGPL-3.0-or-later

"""Unit tests for meteoplaine.render_html."""

from __future__ import annotations

import datetime
import html as html_lib
import importlib.metadata
import json
import sys
from pathlib import Path
from typing import Any

from meteoplaine.render_html import (
    PARIS_TZ,
    _format_window_local,
    classify_day_slots,
    format_french_date,
    format_sectors,
    main,
    prepare_directory_sites,
    render_html,
)


def _make_hour(
    hour: str = "12:00",
    status: str = "GO",
    feasibility: float = 78.5,
    aerology: float = 82.0,
    combined: float = 80.0,
    gust_max: float = 18.0,
    cloud_eff: float = 20.0,
    fog_locked: bool = False,
    ceiling_limit: bool = False,
    ceiling_margin_low: bool = False,
    max_precip_mm: float = 0.0,
    ceiling_margin_m: float | None = 250.0,
    pbl_rising: bool | None = True,
    marginal_reasons: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "hour": hour,
        "status": status,
        "marginal_reasons": list(marginal_reasons or []),
        "feasibility_score": feasibility,
        "aerology_score": aerology,
        "dir_score": 90.0,
        "visibility_score": 85.0,
        "combined_score": combined,
        "max_gust_kmh": gust_max,
        "median_gust_kmh": max(0.0, gust_max - 2.0),
        "cloud_low_eff_pct": cloud_eff,
        "fog_locked": fog_locked,
        "ceiling_limit": ceiling_limit,
        "ceiling_margin_low": ceiling_margin_low,
        "ceiling_margin_m": ceiling_margin_m,
        "max_precip_mm": max_precip_mm,
        "transition_established": True,
        "pbl_rising": pbl_rising,
        "arome_missing": False,
        "gfs_gust_ignored": False,
        "meso_both_off_sector": False,
    }


def _make_site(
    name: str,
    hours: list[dict[str, Any]],
    *,
    drive_min: int = 15,
    official: bool = True,
    xc_star: bool = False,
    no_meso_models: bool = False,
    low_confidence: bool = False,
    failed_models: list[str] | None = None,
    unavailable_models: list[str] | None = None,
    elevation_missing: bool = False,
    pbl_missing: bool = False,
) -> dict[str, Any]:
    best_feas = max((h["feasibility_score"] for h in hours), default=0.0)
    best_comb = max((h["combined_score"] for h in hours), default=0.0)
    best_aero = max((h["aerology_score"] for h in hours), default=0.0)
    return {
        "name": name,
        "country": "FR",
        "drive_min": drive_min,
        "elevation_m": None if elevation_missing else 350.0,
        "elevation_missing": elevation_missing,
        "pbl_missing": pbl_missing,
        "official": official,
        "xc_star": xc_star,
        "failed_models": failed_models or [],
        "unavailable_models": unavailable_models or [],
        "no_meso_models": no_meso_models,
        "reduced_confidence": no_meso_models,
        "low_confidence": low_confidence,
        "best_feasibility_score": best_feas,
        "best_combined_score": best_comb,
        "best_aerology_score": best_aero,
        "any_fog_lock": any(h["fog_locked"] for h in hours),
        "hours": hours,
    }


def _sample_directory() -> list[dict[str, Any]]:
    return [
        {
            "name": "Volmerange-les-Mines",
            "country": "FR",
            "lat": 49.442,
            "lon": 6.085,
            "elevation_m": 420,
            "drive_min": 5,
            "official": True,
            "xc_star": False,
            "sectors": [
                {"min_deg": 67.5, "max_deg": 135.0, "role": "primary"},
                {"min_deg": 22.5, "max_deg": 67.5, "role": "tolerance"},
            ],
        },
        {
            "name": "Stromberg (Contz-les-Bains)",
            "country": "FR",
            "lat": 49.457,
            "lon": 6.356,
            "elevation_m": 236,
            "drive_min": 30,
            "official": False,
            "xc_star": True,
            "sectors": [{"min_deg": 225.0, "max_deg": 270.0, "role": "primary"}],
        },
    ]


def test_format_window_local_preserves_scored_hours() -> None:
    assert _format_window_local({"start": "11:00", "end_int": 13}) == "11:00–13:00"
    assert _format_window_local({"start": "23:00", "end_int": 24}) == "23:00–00:00"


def test_format_french_date() -> None:
    assert format_french_date("2027-01-01") == "ven. 1 janv."
    assert format_french_date("") == ""


def test_format_sectors_and_directory_sorting() -> None:
    sectors = format_sectors(
        [
            {"min_deg": 90, "max_deg": 180, "role": "primary"},
            {"min_deg": 45, "max_deg": 90, "role": "tolerance"},
        ]
    )
    assert sectors[0]["label"] == "E–S (90°–180°)"
    assert sectors[1]["role_label"] == "Tolérance"

    rows = prepare_directory_sites(_sample_directory())
    assert [r["name"] for r in rows] == ["Stromberg (Contz-les-Bains)", "Volmerange-les-Mines"]
    assert rows[0]["xc_star"] is True
    assert rows[0]["official"] is False


def test_classify_day_slots_maps_by_date() -> None:
    ref = datetime.date(2027, 1, 1)
    datasets = [
        {"date": "2027-01-03", "sites": []},
        {"date": "2027-01-01", "sites": []},
        {"date": "2027-01-10", "sites": []},
    ]
    slots = classify_day_slots(datasets, ref)
    assert slots["today"] is not None
    assert slots["today"]["date"] == "2027-01-01"
    assert slots["tomorrow"] is None
    assert slots["day2"] is not None
    assert slots["day2"]["date"] == "2027-01-03"


def test_render_html_full_features() -> None:
    ref = datetime.date(2027, 1, 1)
    generated = datetime.datetime(2027, 1, 1, 18, 30, tzinfo=PARIS_TZ)
    scored_today = {
        "date": "2027-01-01",
        "window": "08h-16h",
        "no_meso_models": False,
        "unavailable_models": ["icon_d2"],
        "sites_missing_elevation": ["SiteB"],
        "sites_missing_pbl": ["SiteA"],
        "sites": [
            _make_site(
                "SiteGo",
                [_make_hour("11:00", "GO", 82.5), _make_hour("12:00", "GO", 84.0)],
                drive_min=10,
                xc_star=True,
            ),
            _make_site(
                "SiteMarginal",
                [
                    _make_hour(
                        "13:00",
                        "MARGINAL",
                        55.0,
                        gust_max=28.0,
                        ceiling_limit=True,
                        ceiling_margin_low=True,
                        marginal_reasons=["ceiling_margin_low", "gust_warn"],
                    )
                ],
                drive_min=25,
                official=False,
                failed_models=["meteofrance_arome_france"],
            ),
            _make_site(
                "SiteNoGo",
                [_make_hour("10:00", "NO_GO", 12.0, max_precip_mm=2.0)],
                drive_min=5,
            ),
        ],
    }
    scored_day2 = {
        "date": "2027-01-03",
        "window": "08h-16h",
        "no_meso_models": True,
        "unavailable_models": ["meteofrance_arome_france", "icon_d2"],
        "sites": [
            _make_site(
                "SiteSoup",
                [_make_hour("12:00", "SOUP_ONLY", 45.0, fog_locked=True)],
                no_meso_models=True,
            )
        ],
    }

    html = render_html(
        [scored_today, scored_day2],
        _sample_directory(),
        reference_date=ref,
        generated_at=generated,
        include_soup_only=True,
    )

    # Accessible 4-tab layout & dates
    unescaped = html_lib.unescape(html)
    assert 'role="tablist"' in html
    assert "Aujourd'hui" in unescaped
    assert "Demain" in html
    assert "J+2" in html
    assert "Tous les sites" in html
    assert "ven. 1 janv." in html
    assert "sam. 2 janv." in html
    assert "dim. 3 janv." in html

    # Default tab switching JS at 19h, dark mode, share button
    assert 'nowHour >= 19 ? "tomorrow" : "today"' in html
    assert "prefers-color-scheme: dark" in html
    assert "navigator.share" in html
    assert "navigator.clipboard" in html

    # Statuses, scored hours are already in Europe/Paris (no shift)
    assert "SiteGo" in html
    assert "11:00–13:00" in html
    assert "fenêtre solaire 08h-16h UTC" not in html
    assert "84.0" in html
    assert "GO" in html
    assert "MARGINAL" in html
    assert "À vérifier : plafond limite, rafales" in html
    assert "SOUP_ONLY" in html
    assert "NO_GO" in html
    assert "XC*" in html
    assert "NON-OFFICIEL" in html
    assert "Rafales 28 km/h" in html
    assert "Plafond limite" in html
    assert "Précipitations" in html

    # NO_GO hidden by default
    assert 'data-nogo="true"' in html
    assert "Afficher les NO_GO" in html

    # Missing tomorrow empty state & global banners
    assert "Aucune donnée scorée disponible pour Demain" in html
    assert "Modèles hors horizon ou indisponibles : icon_d2." in html
    assert "aucun modèle méso-échelle disponible" in html

    # Directory tab contains site metadata from catalogue
    assert "Volmerange-les-Mines" in html
    assert "420 m" in html
    assert "49.442, 6.085" in html

    # Top disclaimer banner
    assert "il ne remplace pas ta propre analyse météo" in html
    assert 'class="banner disclaimer-banner"' in html

    # Footer with timestamp, package version, full disclaimer, and recommended links
    assert "01/01/2027 à 18:30 (Europe/Paris)" in html
    assert importlib.metadata.version("meteoplaine") in html
    assert "Avertissement &amp; Mentions" in html
    assert "La responsabilité de l’analyse météo incombe exclusivement à chaque" in html
    assert "Liens recommandés pour vérifier la météo en détail" in html
    assert "SOFIA-Briefing" in html
    assert "Météo-Parapente" in html


def test_render_html_escapes_untrusted_site_names() -> None:
    ref = datetime.date(2027, 1, 1)
    scored = {
        "date": "2027-01-01",
        "window": "08h-16h",
        "sites": [_make_site("<script>alert(1)</script>", [_make_hour()])],
    }
    html = render_html([scored], [], reference_date=ref)
    assert "<script>alert(1)</script>" not in html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html


def test_render_cli_writes_output_file(tmp_path: Path, monkeypatch: Any) -> None:
    monkeypatch.chdir(tmp_path)
    scored_path = tmp_path / "scored.json"
    sites_path = tmp_path / "sites.json"
    output_path = tmp_path / "out" / "index.html"

    scored_payload = {
        "date": "2027-01-01",
        "window": "08h-16h",
        "sites": [_make_site("TestSite", [_make_hour()])],
    }
    scored_path.write_text(json.dumps(scored_payload), encoding="utf-8")
    sites_path.write_text(json.dumps(_sample_directory()), encoding="utf-8")

    monkeypatch.setattr(
        sys,
        "argv",
        [
            "meteoplaine-render",
            "scored.json",
            "--sites",
            "sites.json",
            "--reference-date",
            "2027-01-01",
            "-o",
            "out/index.html",
        ],
    )
    main()

    assert output_path.exists()
    content = output_path.read_text(encoding="utf-8")
    assert "TestSite" in content
    assert "Volmerange-les-Mines" in content


def test_render_cli_default_sites_from_subdirectory(tmp_path: Path, monkeypatch: Any) -> None:
    subdir = tmp_path / "subdir"
    subdir.mkdir()
    monkeypatch.chdir(subdir)
    scored_path = subdir / "scored.json"
    output_path = subdir / "index.html"

    scored_payload = {
        "date": "2027-01-01",
        "window": "08h-16h",
        "sites": [_make_site("TestSite", [_make_hour()])],
    }
    scored_path.write_text(json.dumps(scored_payload), encoding="utf-8")

    monkeypatch.setattr(
        sys,
        "argv",
        [
            "meteoplaine-render",
            "scored.json",
            "--reference-date",
            "2027-01-01",
            "-o",
            "index.html",
        ],
    )
    main()

    assert output_path.exists()
    content = output_path.read_text(encoding="utf-8")
    assert "Volmerange-les-Mines" in content
