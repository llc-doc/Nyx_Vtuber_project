"""Run Motion Deck directly from the source checkout."""

from pathlib import Path
import sys

PROJECT_ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from motiondeck.cli import main  # noqa: E402


raise SystemExit(main(["studio"]))
