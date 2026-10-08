"""User-writable Motion Deck paths with portable-mode support."""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import sys


@dataclass(frozen=True)
class AppPaths:
    root: Path
    assets: Path
    profiles: Path
    config: Path
    token: Path
    runtime: Path

    @classmethod
    def discover(cls) -> "AppPaths":
        executable = Path(sys.executable).resolve().parent
        portable = executable / "motiondeck-portable.txt"
        if portable.exists():
            root = executable / "MotionDeckData"
        else:
            base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
            root = base / "MotionDeck"
        result = cls(
            root, root / "assets", root / "profiles", root / "config.json",
            root / "vts-token.txt", root / "runtime.json",
        )
        result.assets.mkdir(parents=True, exist_ok=True)
        result.profiles.mkdir(parents=True, exist_ok=True)
        return result
