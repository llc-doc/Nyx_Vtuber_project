from __future__ import annotations

import asyncio
import pytest

from motiondeck.profile import quick_profile
from motiondeck.vts import VTSWebSocketClient, VTubeStudioOutput


class FakeClient:
    def __init__(self, **_kwargs):
        self.requests = []
        self.closed = False

    async def connect(self): pass
    def get_connection_status(self): return 1
    async def request_authenticate_token(self): pass
    async def request_authenticate(self): return True
    async def close(self): self.closed = True
    async def request(self, request):
        self.requests.append(request)
        if request["messageType"] == "CurrentModelRequest":
            return {"messageType": "CurrentModelResponse", "data": {"modelID": "m", "modelName": "Fixture"}}
        return {"messageType": request["messageType"].replace("Request", "Response"), "data": {}}


class WrongModelClient(FakeClient):
    async def request(self, request):
        response = await super().request(request)
        if request["messageType"] == "CurrentModelRequest":
            response["data"]["modelID"] = "other"
        return response


def test_vts_adapter_auth_maps_and_releases(tmp_path):
    async def scenario():
        output = VTubeStudioOutput(quick_profile(), token_path=tmp_path / "token", client_factory=FakeClient)
        model = await output.connect()
        assert model["modelID"] == "m"
        await output.inject({"head.yaw": 0.5})
        injection = output.client.requests[-1]
        assert injection["data"]["parameterValues"] == [{"id": "FaceAngleX", "value": 15.0, "weight": 1.0}]
        await output.release({"head.yaw"})
        assert output.client.requests[-1]["data"]["parameterValues"][0]["weight"] == 0.0
        await output.close()
    asyncio.run(scenario())


def test_vts_adapter_refuses_profile_for_another_model(tmp_path):
    async def scenario():
        output = VTubeStudioOutput(
            quick_profile("expected"), token_path=tmp_path / "token",
            client_factory=WrongModelClient,
        )
        with pytest.raises(RuntimeError, match="different VTS model"):
            await output.connect()
    asyncio.run(scenario())


def test_direct_websocket_client_uses_persisted_token(tmp_path):
    async def scenario():
        token = tmp_path / "token.txt"
        token.write_text("saved-token", encoding="utf-8")
        client = VTSWebSocketClient(
            plugin_info={
                "plugin_name": "Motion Deck", "developer": "Tests",
                "authentication_token_path": str(token),
            },
            vts_api_info={"host": "127.0.0.1", "port": 8001},
        )
        requests = []
        async def request(payload):
            requests.append(payload)
            return {"data": {"authenticated": True}}
        client.request = request
        await client.request_authenticate_token()
        assert await client.request_authenticate() is True
        assert requests[0]["messageType"] == "AuthenticationRequest"
        assert requests[0]["data"]["authenticationToken"] == "saved-token"
    asyncio.run(scenario())
