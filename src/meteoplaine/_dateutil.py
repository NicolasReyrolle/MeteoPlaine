# SPDX-License-Identifier: AGPL-3.0-or-later

"""Date parsing utilities for CLI arguments."""

from __future__ import annotations

import datetime
import re

__all__ = ["parse_date"]

# Matches D, D+0, D+1, D+2, ... (no leading zeros required)
_RELATIVE_RE = re.compile(r"^[Dd](?:\+(\d+))?$")

_ALIASES: dict[str, int] = {
    "today": 0,
    "tomorrow": 1,
}


def parse_date(value: str) -> str:
    """Resolve a date argument to an ISO-format date string (YYYY-MM-DD).

    Accepted formats:
    - ``YYYY-MM-DD``: used as-is after validation.
    - ``today`` / ``tomorrow``: aliases for D+0 and D+1.
    - ``D`` or ``D+N``: today plus N days (N ≥ 0, e.g. ``D+3`` → 3 days from today).

    Raises ``ValueError`` with a human-readable message when the input is invalid.
    """
    if value in _ALIASES:
        offset = _ALIASES[value]
        return (datetime.date.today() + datetime.timedelta(days=offset)).isoformat()

    m = _RELATIVE_RE.match(value)
    if m:
        offset = int(m.group(1)) if m.group(1) is not None else 0
        return (datetime.date.today() + datetime.timedelta(days=offset)).isoformat()

    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise ValueError(
            f"--date must be YYYY-MM-DD, 'today', 'tomorrow', 'D', or 'D+N' (e.g. D+2): {value!r}"
        )
    try:
        datetime.date.fromisoformat(value)
    except ValueError:
        raise ValueError(f"--date is not a valid calendar date: {value!r}") from None
    return value
