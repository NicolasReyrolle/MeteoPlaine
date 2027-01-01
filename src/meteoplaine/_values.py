# SPDX-License-Identifier: AGPL-3.0-or-later

"""Shared numeric parsing helpers for scoring modules."""

from __future__ import annotations

import math
from typing import Any


def clean_float(val: Any) -> float | None:
    """Convert val to a finite float, returning None for booleans, None, or non-finite values."""
    if val is None or isinstance(val, bool):
        return None
    try:
        num = float(val)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(num):
        return None
    return num
