"""Resolve the operator project root in editable and installed environments."""

from __future__ import annotations

import os
from pathlib import Path


def get_project_root() -> Path:
    """Return the directory that owns local config, data, output, and scripts."""
    configured = os.getenv("NYX_LIVE_ROOT", "").strip()
    if configured:
        return Path(configured).expanduser().resolve()

    source_root = Path(__file__).resolve().parents[2]
    if (source_root / "pyproject.toml").is_file():
        return source_root

    return Path.cwd().resolve()
