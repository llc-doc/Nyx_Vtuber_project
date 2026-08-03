from __future__ import annotations

import zipfile

import pytest

from motiondeck.assets import load_asset, save_asset
from motiondeck.example import example_asset
from motiondeck.models import MotionTake, Sample


def test_roundtrip_and_hash(tmp_path):
    path = save_asset(example_asset(), tmp_path / "fixture")
    loaded = load_asset(path)
    assert loaded.manifest.asset_id == "example.curious-tilt"
    assert loaded.published_take.channels == ("head.pitch", "head.yaw")


def test_package_rejects_traversal(tmp_path):
    path = tmp_path / "bad.vtmotion"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("../manifest.json", "{}")
        archive.writestr("motion.json", "{}")
    with pytest.raises(ValueError, match="unsafe path"):
        load_asset(path)


def test_package_rejects_tampered_motion(tmp_path):
    path = save_asset(example_asset(), tmp_path / "good.vtmotion")
    tampered = tmp_path / "tampered.vtmotion"
    with zipfile.ZipFile(path) as source, zipfile.ZipFile(tampered, "w") as target:
        target.writestr("manifest.json", source.read("manifest.json"))
        target.writestr("motion.json", source.read("motion.json") + b" ")
    with pytest.raises(ValueError, match="hash"):
        load_asset(tampered)


def test_model_rejects_unknown_channel_and_non_monotonic_samples():
    with pytest.raises(ValueError, match="unsupported motion channel"):
        Sample.create(0, {"shell.command": 1})
    with pytest.raises(ValueError, match="strictly increasing"):
        MotionTake.create("take001", [Sample.create(0, {"head.yaw": 0}), Sample.create(0, {"head.yaw": 1})])
    with pytest.raises(ValueError, match="finite"):
        Sample.create(0, {"head.yaw": float("nan")})
