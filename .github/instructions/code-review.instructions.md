---
description: "Instructions for Copilot code review on GitHub pull requests only."
applyTo: "**"
excludeAgent: "coding-agent"
---

# Copilot Code Review

Be concise. Comment only on issues worth a developer's time; stay silent otherwise. Do not summarize the PR or praise code.

## Report only

- Bugs and logic errors (wrong results, unhandled edge cases, regressions, float equality on computed values).
- Security issues in HTTP/JSON handling: Open-Meteo responses must be validated before use (check for `"error"` key, unexpected types, missing fields); never trust raw API payloads without guards.
- Missing or broken tests for changed scoring logic or fetch behavior.

## Do not comment on

- Formatting, naming, import order, or type-annotation style: ruff already enforces these.
- Generated or transient files: `meteo_plaine_*.json` (local forecast outputs), `*.egg-info/`, `.mypy_cache/`, `__pycache__/`.
- Documentation-only or comment-only changes.
- Commit message or PR title wording.
- Optional refactors, speculative improvements, or issues in code the PR did not change.

## Rules

- One comment per distinct root cause; do not repeat it on every occurrence.
- Only suggest a fix when you are confident it is correct.
