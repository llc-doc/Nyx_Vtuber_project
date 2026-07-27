"""Compatibility wrapper for post-session memory maintenance."""

from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from ai_vtuber.memory_cli import main  # noqa: E402


if __name__ == "__main__":
    raise SystemExit(main())
