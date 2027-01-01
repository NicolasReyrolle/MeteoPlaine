# SPDX-License-Identifier: AGPL-3.0-or-later

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parents[1]
SRC_DIR = ROOT_DIR / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from meteoplaine.score import ScoringConfig, score_dataset, summarize_site

FLIGHTS_DIR = Path(__file__).resolve().parent / "fixtures" / "flights"
JOURNAL_PATH = FLIGHTS_DIR / "journal.json"


def _load_journal() -> list[dict[str, Any]]:
    data = json.loads(JOURNAL_PATH.read_text(encoding="utf-8"))
    if not isinstance(data, list):
        raise TypeError(f"Expected a JSON list in {JOURNAL_PATH}")
    return data


def _rank_key(summary: dict[str, Any], site: dict[str, Any]) -> tuple[Any, ...]:
    return (
        summary["best_priority"],
        int(summary["has_clear_window"]),
        summary["best_feas"],
        summary["best_comb"],
        summary["best_aero"],
        -int(site.get("drive_min", 999)),
    )


def _hours_in_window(hours: list[dict[str, Any]], window: list[str]) -> list[dict[str, Any]]:
    start_h, end_h = int(window[0][:2]), int(window[1][:2])
    return [h for h in hours if start_h <= int(h["hour"][:2]) <= end_h]


class TestFlightJournal(unittest.TestCase):
    """Offline regression tests replaying score_dataset against real annotated flight days."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.cfg = ScoringConfig()
        cls.journal = _load_journal()
        cls._scored_cache: dict[str, dict[str, Any]] = {}

    def _get_scored(self, forecast_file: str) -> dict[str, Any]:
        if forecast_file not in self._scored_cache:
            path = FLIGHTS_DIR / forecast_file
            payload = json.loads(path.read_text(encoding="utf-8"))
            self._scored_cache[forecast_file] = score_dataset(payload, self.cfg)
        return self._scored_cache[forecast_file]

    def _severity(self, entry: dict[str, Any], statuses: list[str]) -> str:
        if not entry["observed"].get("flyable", True) and "GO" in statuses:
            return "[FAUX POSITIF CRITIQUE]"
        return "[À CALIBRER]"

    def _assert_entry(self, entry: dict[str, Any]) -> None:
        forecast_file = entry.get("forecast_file")
        if not forecast_file:
            self.skipTest(
                f"Snapshot manquant ({entry.get('source', 'pending_backfill')}) pour {entry['id']}"
            )

        scored = self._get_scored(forecast_file)
        sites_by_name = {s["name"]: s for s in scored["sites"]}
        site_name = entry["site"]
        self.assertIn(
            site_name, sites_by_name, f"Site absent du snapshot {forecast_file}: {site_name}"
        )

        site = sites_by_name[site_name]
        window = entry["window"]
        selected_hours = _hours_in_window(site["hours"], window)
        self.assertTrue(
            selected_hours,
            f"Aucune heure dans la fenêtre {window} pour {site_name} ({forecast_file})",
        )

        statuses = [h["status"] for h in selected_hours]
        severity = self._severity(entry, statuses)
        expect = entry.get("expect", {})
        detail = [
            (h["hour"], h["status"], h["aerology_score"], h["fog_locked"]) for h in selected_hours
        ]

        if "any_hour_status_in" in expect:
            allowed = set(expect["any_hour_status_in"])
            self.assertTrue(
                any(s in allowed for s in statuses),
                f"{severity} {entry['id']}: attendu au moins une heure dans {sorted(allowed)} "
                f"sur {window[0]}-{window[1]}, obtenu {detail}",
            )

        if "all_hours_status_in" in expect:
            allowed = set(expect["all_hours_status_in"])
            self.assertTrue(
                all(s in allowed for s in statuses),
                f"{severity} {entry['id']}: attendu toutes les heures dans {sorted(allowed)} "
                f"sur {window[0]}-{window[1]}, obtenu {detail}",
            )

        if "forbidden_statuses" in expect:
            forbidden = set(expect["forbidden_statuses"])
            found = [h["hour"] for h in selected_hours if h["status"] in forbidden]
            self.assertFalse(
                found,
                f"{severity} {entry['id']}: statuts interdits {sorted(forbidden)} "
                f"trouvés aux heures {found} ({detail})",
            )

        if "expect_fog_locked" in expect:
            any_fog = any(bool(h["fog_locked"]) for h in selected_hours)
            if expect["expect_fog_locked"]:
                self.assertTrue(
                    any_fog,
                    f"{severity} {entry['id']}: brouillard verrouillé attendu sur {window}, "
                    f"obtenu {detail}",
                )
            else:
                self.assertFalse(
                    any_fog,
                    f"{severity} {entry['id']}: aucun brouillard verrouillé attendu sur {window}, "
                    f"obtenu {detail}",
                )

        if "min_aerology_score" in expect:
            best_aero = max(h["aerology_score"] for h in selected_hours)
            self.assertGreaterEqual(
                best_aero,
                float(expect["min_aerology_score"]),
                f"{severity} {entry['id']}: aerology_score max {best_aero} < "
                f"{expect['min_aerology_score']} sur {window}",
            )

        if "outranks" in expect or "max_rank" in expect:
            summaries = {s["name"]: summarize_site(s, self.cfg) for s in scored["sites"]}
            target_key = _rank_key(summaries[site_name], site)

            for other_name in expect.get("outranks", []):
                self.assertIn(other_name, sites_by_name, f"Site témoin absent: {other_name}")
                other_key = _rank_key(summaries[other_name], sites_by_name[other_name])
                self.assertGreater(
                    target_key,
                    other_key,
                    f"{severity} {entry['id']}: {site_name} ({target_key}) devrait devancer "
                    f"{other_name} ({other_key})",
                )

            if "max_rank" in expect:
                ranked = sorted(
                    scored["sites"],
                    key=lambda s: _rank_key(summaries[s["name"]], s),
                    reverse=True,
                )
                rank = next(i for i, s in enumerate(ranked, start=1) if s["name"] == site_name)
                self.assertLessEqual(
                    rank,
                    int(expect["max_rank"]),
                    f"{severity} {entry['id']}: rang {rank} > max_rank {expect['max_rank']} "
                    f"pour {site_name}",
                )

    def test_journal_entries(self) -> None:
        self.assertTrue(self.journal, "journal.json ne doit pas être vide")
        for entry in self.journal:
            with self.subTest(entry_id=entry["id"]):
                self._assert_entry(entry)


if __name__ == "__main__":
    unittest.main()
