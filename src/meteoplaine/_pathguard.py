# SPDX-License-Identifier: AGPL-3.0-or-later

"""Path traversal guards for CLI argument validation."""

from __future__ import annotations

from pathlib import Path


def validate_cwd_path(path: Path, flag: str) -> Path:
    """Resolve path and reject traversal outside the current working directory."""
    resolved = path.resolve()
    cwd = Path.cwd().resolve()
    if not resolved.is_relative_to(cwd):
        raise ValueError(f"{flag} must be inside the working directory {cwd} (got {resolved})")
    return resolved


def validate_confined_path(path: Path, allowed_dir: Path, flag: str) -> Path:
    """Resolve path and reject traversal outside allowed_dir."""
    resolved = path.resolve()
    allowed = allowed_dir.resolve()
    if not resolved.is_relative_to(allowed):
        raise ValueError(f"{flag} must be inside {allowed} (got {resolved})")
    return resolved
