# MeteoPlaine — Project Structure

## Directory Layout

```text
MeteoPlaine/
├── pyproject.toml              # Build, CLI scripts, ruff (line-length=100, py311), pytest config
├── requirements.txt            # Runtime: certifi>=2024.0.0 only
├── sites-parapente.json        # 28 site definitions (name, lat, lon, sectors, drive_min, …)
├── forecasts/                  # Cached forecast JSON files (gitignored)
├── src/meteoplaine/
│   ├── __init__.py             # Package marker
│   ├── fetch.py                # CLI: download forecasts → forecasts/meteo_plaine_<date>.json
│   ├── score.py                # CLI: score forecast JSON → ranked recommendations
│   ├── run.py                  # CLI: unified fetch+score (meteoplaine-run), cache-aware
│   └── _output.py              # Presentation layer (print_recommendations, formatting)
└── tests/
    ├── fixtures/flights/       # Frozen forecast snapshots + journal.json (real flight days)
    ├── test_fetch.py           # Unit tests: batching, retry, concurrency
    ├── test_score.py           # Unit tests: sector_score, wind_score, score_hour, …
    ├── test_flight_journal.py  # Offline terrain validation against frozen snapshots
    └── test_integration_live.py # Optional live network test (RUN_LIVE_TESTS=1)
```

## Core Components

### run.py

- `is_stale(path, max_age_hours)` — checks file existence and mtime
- `ensure_forecast(date, dir, max_age)` — conditional fetch, prints cache hit message
- `main()` — resolves `today`/`tomorrow` aliases, calls `ensure_forecast` then `score_dataset`
- Entry point: `meteoplaine-run` (default date: today, default max-age: 3h, default dir: `forecasts/`)

### fetch.py

- Builds Open-Meteo batch URLs (multi-site, multi-model)
- `ThreadPoolExecutor` with bounded `max_workers` for concurrent requests
- Exponential backoff with jitter on transient failures
- Outputs a single JSON: `{date, sites: [{name, forecasts: {model: {hourly: {…}}}}]}`

### score.py

- `ScoringConfig` frozen dataclass — all numeric thresholds in one place
- Pure scoring functions: `sector_score`, `wind_score`, `effective_low_cloud`, `score_hour`
- Aggregation: `score_dataset` → per-site hourly rows → `summarize_site` → ranked list
- `parse_sectors` handles both structured dicts and legacy French/English compass strings

### _output.py

- Separated presentation from scoring logic
- `print_recommendations` renders the ranked table to stdout
- Supports `--verbose` (full hourly breakdown) and `--output` (JSON export)

## Architectural Patterns

- **Strict separation**: fetch (I/O) → score (pure computation) → output (presentation)
- **Config object**: `ScoringConfig` is the single source of truth for all thresholds; passed explicitly through the call chain
- **Frozen snapshots**: test fixtures decouple validation from live API availability
- **src layout**: package under `src/meteoplaine/`, installed editable via `pip install -e .`
