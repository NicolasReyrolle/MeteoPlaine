---
description: "Use when writing or editing tests under tests/. Covers fixture rules, injection conventions, and floating-point comparisons."
applyTo: "tests/**"
excludeAgent: "code-review"
---

# Testing

## Fixtures and frozen snapshots

- Never modify existing files under `tests/fixtures/flights/`. These are frozen forecast snapshots used for offline regression tests.
- If a frozen snapshot contains incorrect data that a bug fix depends on, do not edit it. Add a new snapshot file with a descriptive name (e.g. `tests/fixtures/flights/<date>_v2.json`) and point the new test at it, then note the superseded snapshot in the test docstring.
- For new regression scenarios, add a new entry to `tests/fixtures/flights/journal.json` and commit the corresponding frozen snapshot.

## Injection over mocking

- Tests must never hit the network. Inject `urlopen_fn` and `sleep_fn` into fetch functions instead of patching `urllib.request.urlopen` globally.
- Use closures that capture call counts and sleep lists to assert retry behavior:

  ```python
  calls = 0
  sleeps: list[float] = []
  def fake_urlopen(url, timeout, context): ...
  result = _request_json_with_retry(..., urlopen_fn=fake_urlopen, sleep_fn=sleeps.append)
  ```

## Test structure

- Use `unittest.TestCase` subclasses (compatible with pytest). Use `setUp` to create a default `ScoringConfig()` as `self.cfg`.
- Use `setUpClass` for expensive shared state (e.g. loading and scoring frozen snapshots once per class).
- Use `self.subTest(entry_id=...)` in journal tests so all entries run even if some fail.
- Use small factory helpers with sensible defaults (`_model_row`, `_all_models`, `_site`) to keep test bodies concise. Define them at module level, not inside test classes.
- Split composite assertions (`assert a and b`) into separate assertions for clearer failure messages.

## Float comparisons

- Never compare floating-point scores with `==` unless the value is the direct output of `round()` (which is the case for `sector_score` and `wind_score`). Use `assertAlmostEqual` or threshold assertions (`assertGreater`, `assertLess`) for intermediate computed values.

## TDD policy

- Write a failing test before the fix or implementation for every bug fix and new scoring function. Skip test-first only when the code cannot be exercised in isolation, and note the reason in the commit message.
- For trivial refactors, renames, or doc-only changes, add or update tests only if the change alters a return value, raised exception, or public function signature.
