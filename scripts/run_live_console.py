"""Launch the Qt Quick AI VTuber operator console."""

from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from ai_vtuber.live_console import main


if __name__ == "__main__":
    raise SystemExit(main())
