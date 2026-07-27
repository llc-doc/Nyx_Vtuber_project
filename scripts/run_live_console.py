"""Launch the Qt Quick AI VTuber operator console."""

import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
SOURCE = str(ROOT / "src")
sys.path.insert(0, SOURCE)
os.environ.setdefault("NYX_LIVE_ROOT", str(ROOT))
os.environ["PYTHONPATH"] = os.pathsep.join(
    part
    for part in (SOURCE, os.environ.get("PYTHONPATH", ""))
    if part
)

from ai_vtuber.live_console import main  # noqa: E402


if __name__ == "__main__":
    raise SystemExit(main())
