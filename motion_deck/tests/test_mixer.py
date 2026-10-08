from __future__ import annotations

import asyncio

from motiondeck.example import example_asset
from motiondeck.mixer import MotionPlayer


class FakeOutput:
    def __init__(self):
        self.frames = []
        self.releases = []
        self.events = []

    async def inject(self, values, *, intensity=1.0):
        self.frames.append(dict(values))

    async def trigger_event(self, event):
        self.events.append(event)

    async def release(self, channels):
        self.releases.append(set(channels))


def test_player_lifecycle_and_release():
    async def scenario():
        asset = example_asset()
        output = FakeOutput()
        events = []
        player = MotionPlayer(output, lambda _asset_id: asset, fps=120, event_sink=events.append)
        result = await player.play(asset.manifest.asset_id, speed=4, request_id="one")
        assert result["state"] == "started"
        await asyncio.sleep(0.25)
        assert any(event["type"] == "completed" for event in events)
        assert output.frames
        assert output.releases[-1] == {"head.yaw", "head.pitch"}
        await player.close()
    asyncio.run(scenario())


def test_replace_queue_and_ignore_busy_are_truthful():
    async def scenario():
        asset = example_asset()
        output = FakeOutput()
        player = MotionPlayer(output, lambda _asset_id: asset, fps=120)
        await player.play(asset.manifest.asset_id, speed=0.1, request_id="first")
        ignored = await player.play(asset.manifest.asset_id, request_id="ignored", interrupt_policy="ignore_if_busy")
        queued = await player.play(asset.manifest.asset_id, request_id="queued", interrupt_policy="queue")
        replaced = await player.play(asset.manifest.asset_id, request_id="replacement", interrupt_policy="replace")
        assert ignored == {"accepted": False, "request_id": "ignored", "reason": "busy"}
        assert queued["state"] == "queued"
        assert replaced["state"] == "started"
        assert {item["request_id"] for item in player.state()["active"]} == {"replacement"}
        await player.close()
    asyncio.run(scenario())
