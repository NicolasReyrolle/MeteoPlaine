# MeteoPlaine — Technology Stack

## Language & Runtime

- Python 3.11+ (uses `X | Y` union types, `from __future__ import annotations`)
- Standard library only at runtime: `argparse`, `json`, `math`, `re`, `statistics`, `dataclasses`, `pathlib`, `concurrent.futures`, `urllib`, `ssl`
- Single external runtime dependency: `certifi>=2024.0.0` (SSL certificates)

## Build & Packaging

- `setuptools>=68` via `pyproject.toml` (PEP 517/518)
- `src` layout; `pip install -e .` for editable install
- Entry points: `meteoplaine-fetch` → `meteoplaine.fetch:main`, `meteoplaine-score` → `meteoplaine.score:main`

## Dev Dependencies

- `pytest>=8.0` — test runner (configured via `[tool.pytest.ini_options]`, `testpaths=["tests"]`, `pythonpath=["src"]`)
- `ruff>=0.6` — linter/formatter (`line-length=100`, `target-version="py311"`)

## External API

- Open-Meteo (free, no auth): `https://api.open-meteo.com/v1/forecast`
  - Models used: `meteofrance_arome_france`, `icon_d2`, `ecmwf_ifs025`, `gfs_seamless`
  - Variables: `wind_speed_10m`, `wind_gusts_10m`, `wind_direction_10m`, `cloud_cover_low`, `visibility`, `boundary_layer_height`

## Key Commands

```bash
# Setup
python -m venv .venv && .venv\Scripts\activate
pip install -e ".[dev]"

# Fetch forecasts
meteoplaine-fetch --date 2026-12-20
# or: PYTHONPATH=src python -m meteoplaine.fetch --date 2026-12-20

# Score & rank
meteoplaine-score meteo_plaine_2026-12-20.json --verbose

# Tests
pytest
python -m unittest discover -s tests -v
RUN_LIVE_TESTS=1 pytest tests/test_integration_live.py -v

# Lint
ruff check src tests
ruff format src tests
```

## Data Files

- `sites-parapente.json` — site catalogue (28 entries); fields: `name`, `lat`, `lon`, `sectors` (string or list), `drive_min`, optionally `elevation_m`
- `meteo_plaine_<date>.json` — generated forecast snapshots (gitignored in working dir, committed under `tests/fixtures/flights/` for frozen test data)
