---
description: "Use when working with Open-Meteo API responses, JSON payloads, or touching src/meteoplaine/. Covers data validation and numeric handling."
applyTo: "src/meteoplaine/**"
excludeAgent: "code-review"
---

# Data Handling

## Open-Meteo API responses

- Always check for an `"error"` key in API payloads before accessing data fields. Record errors as `{"error": str(exc)}` in the forecast dict; never silently drop them.
- Validate that batch responses are lists of the expected length before indexing. If the shape is wrong, raise a `ValueError` with the model name and the actual vs. expected count.
- Never assume a field is present in an hourly payload. Use `.get("field", [None] * n)` with a safe default when extracting arrays from `hourly`.

## Numeric handling

- Use `_clean_float(val)` (defined in `score.py`) to convert any raw API value to `float | None`. It guards against `None`, `bool`, non-finite values, and conversion errors.
- Never compare floating-point scores with `==` in scoring logic; use threshold comparisons (`>=`, `<`) with the relevant `ScoringConfig` field.
- Angles must be normalized through `normalize_deg(deg)` before any sector comparison to avoid wrap-around bugs.
- Do not introduce `math.nan` or `math.inf` into scoring results; use `None` to represent missing data and propagate it explicitly.
