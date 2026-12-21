# MeteoPlaine — Product Overview

## Purpose

Decision-support tool for paragliding pilots targeting flatland and gentle-relief sites. It fetches multi-model hourly weather forecasts and produces a ranked list of flyable sites for a given day, integrating safety margins appropriate for low-altitude soaring.

## Key Features

- Multi-model forecast aggregation (Météo-France AROME, ICON-D2, ECMWF IFS, GFS Seamless) via Open-Meteo API
- Concurrent batched HTTP fetching with retry/backoff (eliminates SSL timeout failures)
- Hourly scoring per site: wind speed/direction, gusts, fog/low ceiling, inter-model dispersion
- Site sector geometry: structured dicts or legacy compass-string parsing (e.g. "NW-NE (SO tol)")
- Status classification per hour: GO / MARGINAL / SOUP_ONLY / NO_GO
- Daily site ranking with drive-time penalty and confidence indicators
- CLI entry points: `meteoplaine-fetch` and `meteoplaine-score`
- JSON output at every stage (forecast snapshot → scored results)

## Target Users

Paragliding pilots in France, Germany, Luxembourg, and Belgium flying 28 catalogued flatland/gentle-relief sites.

## Use Cases

1. Morning planning: fetch forecasts for a target date, score all sites, pick the best reachable one.
2. Offline replay: frozen forecast snapshots in `tests/fixtures/flights/` allow validation against real flight days.
3. Parameter tuning: all scoring thresholds exposed as `ScoringConfig` fields and CLI flags.
