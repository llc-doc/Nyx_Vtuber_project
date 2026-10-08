"""Synthetic CC0 fixture used for first-run testing."""

from __future__ import annotations

from .models import MotionAsset, MotionManifest, MotionTake, Sample


def example_asset() -> MotionAsset:
    take = MotionTake.create("main", [
        Sample.create(0.0, {"head.yaw": 0.0, "head.pitch": 0.0}),
        Sample.create(0.18, {"head.yaw": -0.42, "head.pitch": 0.10}),
        Sample.create(0.42, {"head.yaw": -0.32, "head.pitch": 0.18}),
        Sample.create(0.72, {"head.yaw": 0.0, "head.pitch": 0.0}),
    ], name="Curious tilt", channels=("head.yaw", "head.pitch"), raw=False)
    manifest = MotionManifest.create(
        "example.curious-tilt", "Curious tilt (CC0)", "Motion Deck Contributors",
        license="CC0-1.0", intents=("curious", "listen"), emotions=("curious",),
        cooldown_seconds=0.35,
    )
    return MotionAsset.create(manifest, (take,), "main")
