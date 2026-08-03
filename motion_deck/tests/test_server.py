from __future__ import annotations

import asyncio
import pytest
from aiohttp.test_utils import TestClient, TestServer

from motiondeck.assets import save_asset
from motiondeck.example import example_asset
from motiondeck.library import AssetLibrary
from motiondeck.mixer import MotionPlayer
from motiondeck.server import MotionAPIServer


class FakeOutput:
    async def inject(self, values, *, intensity=1): pass
    async def trigger_event(self, event): pass
    async def release(self, channels): pass


def test_api_requires_token_and_validates_play(tmp_path):
    async def scenario():
        save_asset(example_asset(), tmp_path / "example.vtmotion")
        library = AssetLibrary(tmp_path)
        assert library.scan() == {}
        player = MotionPlayer(FakeOutput(), library.get, fps=120)
        api = MotionAPIServer(library, player)
        client = TestClient(TestServer(api.app))
        await client.start_server()
        try:
            assert (await client.get("/v1/assets")).status == 401
            headers = {"X-MotionDeck-Token": api.token}
            response = await client.get("/v1/assets", headers=headers)
            assert (await response.json())["assets"][0]["asset_id"] == "example.curious-tilt"
            bad = await client.post("/v1/play", headers=headers, json={"asset_id": "example.curious-tilt", "evil": True})
            assert bad.status == 400
            good = await client.post("/v1/play", headers=headers, json={"asset_id": "example.curious-tilt", "request_id": "api-test", "speed": 4})
            assert good.status == 202
            assert (await good.json())["accepted"] is True
        finally:
            await player.close()
            await client.close()
    asyncio.run(scenario())


def test_server_rejects_non_loopback_bind(tmp_path):
    library = AssetLibrary(tmp_path)
    player = MotionPlayer(FakeOutput(), library.get)
    with pytest.raises(ValueError, match="localhost"):
        MotionAPIServer(library, player, host="0.0.0.0")


def test_websocket_reports_actual_lifecycle(tmp_path):
    async def scenario():
        save_asset(example_asset(), tmp_path / "example.vtmotion")
        library = AssetLibrary(tmp_path)
        library.scan()
        player = MotionPlayer(FakeOutput(), library.get, fps=120)
        api = MotionAPIServer(library, player)
        player.event_sink = api.publish
        client = TestClient(TestServer(api.app))
        await client.start_server()
        headers = {"X-MotionDeck-Token": api.token}
        try:
            socket = await client.ws_connect("/v1/events", headers=headers)
            response = await client.post(
                "/v1/play", headers=headers,
                json={"asset_id": "example.curious-tilt", "request_id": "events", "speed": 4},
            )
            assert response.status == 202
            started = await socket.receive_json(timeout=1)
            completed = await socket.receive_json(timeout=1)
            assert (started["type"], completed["type"]) == ("started", "completed")
            assert completed["request_id"] == "events"
            await socket.close()
        finally:
            await player.close()
            await client.close()
    asyncio.run(scenario())
