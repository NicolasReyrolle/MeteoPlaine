# SPDX-License-Identifier: AGPL-3.0-or-later

from __future__ import annotations

import os
import sys
import unittest
from datetime import date, timedelta
from pathlib import Path

SRC_DIR = Path(__file__).resolve().parents[1] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from meteoplaine.fetch import (
    DEFAULT_SITES_PATH,
    MODELS,
    fetch_all_forecasts,
    load_sites,
)
from meteoplaine.score import STATUS_PRIORITY, ScoringConfig, score_dataset


@unittest.skipUnless(
    os.environ.get("RUN_LIVE_TESTS") == "1",
    "Définir RUN_LIVE_TESTS=1 pour exécuter les tests d'intégration réseau Open-Meteo.",
)
class TestLiveIntegration(unittest.TestCase):
    """Optional end-to-end contract test: Open-Meteo fetch -> score_dataset."""

    def test_fetch_and_score_contract(self) -> None:
        sites = load_sites(DEFAULT_SITES_PATH)[:2]
        target_date = (date.today() + timedelta(days=1)).isoformat()

        site_entries, batch_count, error_count = fetch_all_forecasts(
            sites,
            MODELS,
            target_date,
            10,
            17,
            batch_size=10,
            max_workers=2,
        )
        self.assertEqual(len(site_entries), 2)
        self.assertEqual(batch_count, len(MODELS))
        self.assertLess(error_count, len(sites) * len(MODELS))

        payload = {
            "date": target_date,
            "window": "10h-17h",
            "models": MODELS,
            "sites": site_entries,
        }
        scored = score_dataset(payload, ScoringConfig())
        self.assertEqual(len(scored["sites"]), 2)

        for site in scored["sites"]:
            self.assertIn("hours", site)
            for hour in site["hours"]:
                self.assertIn(hour["status"], STATUS_PRIORITY)
                for key in (
                    "aerology_score",
                    "visibility_score",
                    "combined_score",
                    "feasibility_score",
                ):
                    self.assertGreaterEqual(hour[key], 0.0)
                    self.assertLessEqual(hour[key], 100.0)


if __name__ == "__main__":
    unittest.main()
