import json
import logging
from pathlib import Path

from ai_vtuber.action_registry import ActionRegistry
from ai_vtuber.paths import get_project_root
from ai_vtuber.singing_catalog import SingingCatalog


ROOT = Path(__file__).resolve().parents[1]


def test_public_vts_example_loads_without_private_assets():
    example_dir = ROOT / "examples" / "vts"
    profile = json.loads(
        (example_dir / "model-profile.example.json").read_text(encoding="utf-8")
    )

    registry = ActionRegistry.load(profile, example_dir, logging.getLogger("test"))

    assert set(registry.atoms) == {"example_smile", "example_nod"}
    assert set(registry.macros) == {"happy.accept.medium"}
    assert registry.require_verified is True


def test_public_singing_example_has_a_valid_synthetic_voice():
    catalog = SingingCatalog(
        ROOT / "examples" / "singing" / "config.example.json"
    )

    voice = catalog.resolve_voice("example")
    assert voice.voice_id == "example_voice"
    assert voice.allowed_live_use is False
    assert voice.library_directory == "example_voice"


def test_project_root_can_be_explicitly_bound_for_installed_commands(
    monkeypatch,
    tmp_path,
):
    monkeypatch.setenv("NYX_LIVE_ROOT", str(tmp_path))

    assert get_project_root() == tmp_path.resolve()
