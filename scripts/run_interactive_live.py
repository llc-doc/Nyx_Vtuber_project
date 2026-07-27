"""Compatibility wrapper for running the Nyx Live worker from a source checkout."""

from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
for dependency_dir in (ROOT / ".deps", ROOT / ".tts_deps"):
    if dependency_dir.exists():
        sys.path.append(str(dependency_dir))

from ai_vtuber.runtime import run  # noqa: E402


if __name__ == "__main__":
    run()
