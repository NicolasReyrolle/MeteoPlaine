# MeteoPlaine - AI Coding Agent Instructions

## Rule precedence

Order: safety and platform policy > explicit user request > this file and `.github/instructions/` > general style preferences. For same-level conflicts or ambiguous requests, choose the simplest option and state the assumption.

## Project overview

**Purpose**: CLI tool that fetches multi-model hourly weather forecasts from Open-Meteo and scores 28 paragliding flatland/gentle-relief sites (France, Germany, Luxembourg, Belgium) to produce a daily ranked recommendation.

**Core modules**:

- `src/meteoplaine/fetch.py` - CLI entry point `meteoplaine-fetch`; concurrent batched HTTP fetching with retry/backoff; outputs `meteo_plaine_<date>.json`
- `src/meteoplaine/score.py` - CLI entry point `meteoplaine-score`; `ScoringConfig` frozen dataclass; pure scoring functions (`sector_score`, `wind_score`, `effective_low_cloud`, `effective_gusts`, `score_hour`); aggregation (`score_dataset`, `summarize_site`)
- `src/meteoplaine/_output.py` - presentation layer (`print_verbose`, `print_recommendations`); no scoring logic
- `docs/scoring.md` - accessible explanation of the scoring rules, `ScoringConfig` thresholds, status decision tree, and `MARGINAL` reasons
- `sites-parapente.json` - catalogue of 28 sites (name, lat, lon, sectors, drive_min, …)
- `tests/test_fetch.py` - unit tests: URL building, retry classification, batch/fallback, concurrency ordering
- `tests/test_score.py` - unit tests: sector geometry, wind scoring, fog/gust logic, hour scoring, window merging
- `tests/test_flight_journal.py` - offline regression tests replaying `score_dataset` against frozen snapshots in `tests/fixtures/flights/`
- `tests/test_integration_live.py` - optional live network test (skipped unless `RUN_LIVE_TESTS=1`)
- `pyproject.toml` - build, CLI scripts, ruff (`line-length=100`, `target-version="py311"`), pytest config

**Data flow**: `meteoplaine-fetch --date YYYY-MM-DD` → concurrent Open-Meteo batch requests → `meteo_plaine_<date>.json` → `meteoplaine-score <file>` → ranked site recommendations on stdout.

## Git workflow

Always work on a dedicated branch, never directly on `main`. Branch naming: `<type>/<short-description>` or `<type>/issue-<n>-<short-description>` (e.g. `feat/issue-21-relative-date-cli`, `fix/score-missing-models`). Open a pull request to merge back to `main`.

## Development commands

- Setup (Windows): `.\.venv\Scripts\Activate.ps1`
- Fetch forecasts: `meteoplaine-fetch --date 2026-12-20` (or `PYTHONPATH=src python -m meteoplaine.fetch --date 2026-12-20`)
- Score: `meteoplaine-score meteo_plaine_2026-12-20.json --verbose`
- Tests: `pytest` or `python -m unittest discover -s tests -v`
- Live integration test: `RUN_LIVE_TESTS=1 pytest tests/test_integration_live.py -v`
- Quality: `ruff format <files>`, `ruff check <files>` (scope rules: `instructions/coding-workflow.instructions.md`)
- If a required command cannot run in the current environment (e.g. Windows venv activation on another OS, or a missing dependency), do not claim the check passed. Name the skipped command and the reason in the response, and list it as a follow-up.

## License headers

- Start every new Python file with `# SPDX-License-Identifier: AGPL-3.0-or-later`.
- If a file has a shebang or encoding declaration, keep those first and place the SPDX header immediately after them.

## Topic-specific instructions

More detailed, path-scoped rules live under `.github/instructions/` and are auto-attached when editing matching files:

- [parsing-security.instructions.md](instructions/parsing-security.instructions.md) - `src/meteoplaine/**` (JSON/Open-Meteo data handling, numeric safety)
- [testing.instructions.md](instructions/testing.instructions.md) - `tests/**` (injection pattern, frozen snapshots, float comparisons)
- [commit-messages.instructions.md](instructions/commit-messages.instructions.md) - Conventional Commits policy
- [coding-workflow.instructions.md](instructions/coding-workflow.instructions.md) - `src/**`, `tests/**` (before/during/after coding, size and complexity limits, `ScoringConfig` placement, validation scope)

## Issue creation

Every GitHub issue must have the `Priority` and `Effort` fields set via the GitHub issue fields API (`PATCH /repos/{owner}/{repo}/issues/{number}` with `issue_field_values`). Do not put priority or effort in the issue body.

- **Priority** : `High` (bloquant ou impact fort sur l'usage quotidien), `Medium` (amélioration utile), `Low` (nice-to-have ou exploratoire).
- **Effort** : `High` (> 1 jour), `Medium` (quelques heures à 1 jour), `Low` (< 2 heures).

Field IDs for this repository: `Priority` = `51979664`, `Effort` = `51979667`. Values are string option names (`"High"`, `"Medium"`, `"Low"`).

If the priority or effort cannot be determined confidently, state an explicit assumption and explain the reasoning.

## Definition of done

A task is complete when all of the following are true:

1. Requested behavior is implemented.
2. Whenever scoring logic, `ScoringConfig` thresholds/defaults, status rules (including `MARGINAL` reasons), or ranking/windowing behavior change, `docs/scoring.md` is updated to stay accurate.
3. Changed files are `ruff check` clean (configured in `pyproject.toml`), or existing unrelated issues are explicitly called out. Do not introduce new warnings in touched code.
4. Relevant tests pass.
5. Any new assumptions, trade-offs, or follow-ups are clearly reported.
