---
description: "Use when writing or modifying code in src/ or tests/. Covers the before/during/after coding workflow, code size and complexity limits, ScoringConfig placement, and validation scope."
applyTo: "src/**,tests/**"
excludeAgent: "code-review"
---

# Coding Workflow

## Before coding

- Identify impacted files and adjacent tests.
- Reuse existing patterns and naming.
- Prefer minimal, targeted changes over broad refactors. The function complexity and length limits may require refactoring the affected function; the module size limit may require splitting the affected module.

## During coding

- Fix root cause; avoid cosmetic unrelated edits (the formatting step in "After coding" is the only exception, and it must not reformat files you did not change).
- Put every new scoring threshold, configurable default, or settings-candidate constant in `ScoringConfig` (`src/meteoplaine/score.py`) so it is the single source of truth for all numeric parameters. Do not define tunable constants in `fetch.py`, `_output.py`, or test files. Document each new field's meaning, units/range where relevant, and the behavioral consequences of changing it.
- Keep `_output.py` free of scoring logic. Presentation (formatting, printing) belongs there; computation belongs in `score.py`.
- Keep public APIs stable unless the task explicitly requests API changes.
- Use `# noqa: ...` or `# type: ignore` only when necessary and scoped to the smallest expression/line.
- Break down complex functions into smaller helpers. Maximum cyclomatic complexity of 15 per function, as measured by mccabe (ruff rule C901), and maximum cognitive complexity of 15 per function (Sonar rule S3776).
- Do not perform equality/inequality checks (`==`, `!=`) with floating-point values (Sonar rule S1244); use `math.isclose(...)` or ordered comparisons (`<=`, `>=`) instead.
- Do not nest conditional expressions (Sonar rule S3358); extract nested ternaries into independent statements.
- Keep functions under 50 lines. If a function must exceed 50 lines, state the reason in the response.
- Each module must contain fewer than 1000 lines of code, for source and test files. If a change would push a module to 1000 or more lines, split it into smaller modules by feature area before finishing, and report the split in the response. This rule overrides the "minimal, targeted changes" preference; limit the split to the affected module.
- In `__init__.py`, allow only import statements and `__all__` declarations.

## After coding

- Run `ruff format` on the files you changed (not whole directories), so untouched files are not reformatted.
- Analyze changed source and test files and fix reported issues before finishing. If an existing issue cannot be fixed within scope, report it explicitly.

## Validation scope (default)

- Validate changed files and directly affected tests first.
- Run wider suites (`pytest`, full lint) only when:
  - requested by the user, or
  - the change edits more than one of `src/meteoplaine/fetch.py`, `src/meteoplaine/score.py`, `src/meteoplaine/_output.py`, or changes a `ScoringConfig` field or a public function signature.
