---
description: "Use when creating a git commit or writing a pull request title. Covers the Conventional Commits policy."
applyTo: "**"
excludeAgent: "code-review"
---

# Commit Message Policy

- Use Conventional Commits for every commit message.
- Pull request titles should also follow Conventional Commits format.
- Allowed format: `<type>(<optional-scope>): <description>`.
- For breaking changes, append `!` after the type or scope (e.g. `feat(score)!: rename ScoringConfig field`) and add a footer line starting with `BREAKING CHANGE:` that describes the change.
- Allowed types (exhaustive): `build`, `chore`, `ci`, `docs`, `feat`, `fix`, `perf`, `refactor`, `revert`, `style`, `test`.
- Do not use any type not in this list.
- Examples: `feat(score): add ceiling_limit_min_aero threshold`, `fix(fetch): guard empty batch payload`, `test(journal): add 2026-11-28 snapshot`.
- Do not create commits with non-conventional messages.
- If a requested commit message does not match the required format, rewrite it to the closest valid `<type>(<optional-scope>): <description>` form, tell the user the rewritten message, and commit only after confirmation. If the correct type cannot be determined, ask the user which type to use before committing.
