"""Independent VTube Studio Public API output adapter."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any, Callable

from .models import MotionEvent
from .profile import ModelProfile


class VTSWebSocketClient:
    """Small protocol client that avoids pyvts' unrelated OpenCV dependency."""

    def __init__(self, *, plugin_info: dict[str, Any], vts_api_info: dict[str, Any]):
        self.plugin_info = plugin_info
        self.api_info = vts_api_info
        self.token_path = Path(str(plugin_info["authentication_token_path"]))
        self.websocket: Any | None = None
        self.token = ""

    async def connect(self) -> None:
        import websockets
        self.websocket = await websockets.connect(
            f"ws://{self.api_info['host']}:{self.api_info['port']}",
            open_timeout=3.0,
        )

    def get_connection_status(self) -> int:
        return int(self.websocket is not None)

    async def request(self, payload: dict[str, Any]) -> dict[str, Any]:
        if self.websocket is None:
            raise ConnectionError("VTube Studio websocket is not connected")
        await self.websocket.send(json.dumps(payload, separators=(",", ":")))
        response = json.loads(await self.websocket.recv())
        if not isinstance(response, dict):
            raise RuntimeError("VTube Studio returned a non-object response")
        return response

    async def request_authenticate_token(self) -> None:
        try:
            self.token = self.token_path.read_text(encoding="utf-8").strip()
        except OSError:
            self.token = ""
        if self.token:
            return
        data = {
            "pluginName": str(self.plugin_info["plugin_name"]),
            "pluginDeveloper": str(self.plugin_info["developer"]),
        }
        icon = self.plugin_info.get("plugin_icon")
        if icon:
            data["pluginIcon"] = str(icon)
        response = await self.request(VTubeStudioOutput._request(
            "AuthenticationTokenRequest", data, "motiondeck-auth-token",
        ))
        self.token = str(response.get("data", {}).get("authenticationToken", ""))
        if not self.token:
            raise PermissionError("VTube Studio did not issue a plugin token")
        self.token_path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.token_path.with_suffix(".tmp")
        temp.write_text(self.token, encoding="utf-8")
        temp.replace(self.token_path)

    async def request_authenticate(self) -> bool:
        response = await self.request(VTubeStudioOutput._request(
            "AuthenticationRequest",
            {
                "pluginName": str(self.plugin_info["plugin_name"]),
                "pluginDeveloper": str(self.plugin_info["developer"]),
                "authenticationToken": self.token,
            },
            "motiondeck-authenticate",
        ))
        return bool(response.get("data", {}).get("authenticated", False))

    async def close(self) -> None:
        if self.websocket is not None:
            await self.websocket.close()
        self.websocket = None


class VTubeStudioOutput:
    def __init__(
        self,
        profile: ModelProfile,
        *,
        token_path: str | Path,
        host: str = "127.0.0.1",
        port: int = 8001,
        client_factory: Callable[..., Any] | None = None,
    ):
        self.profile = profile
        self.token_path = Path(token_path)
        self.host, self.port = host, int(port)
        self.client_factory = client_factory
        self.client: Any | None = None
        self._lock = asyncio.Lock()
        self.connected = False
        self._last_mapped: dict[str, tuple[float, float]] = {}

    @property
    def ready(self) -> bool:
        return self.connected and self.client is not None

    @staticmethod
    def _request(message_type: str, data: dict[str, Any], request_id: str) -> dict[str, Any]:
        return {"apiName": "VTubeStudioPublicAPI", "apiVersion": "1.0",
                "requestID": request_id, "messageType": message_type, "data": data}

    async def connect(self) -> dict[str, Any]:
        self.token_path.parent.mkdir(parents=True, exist_ok=True)
        if self.client_factory is None:
            factory = VTSWebSocketClient
        else:
            factory = self.client_factory
        self.client = factory(
            plugin_info={"plugin_name": "Motion Deck", "developer": "Motion Deck Contributors",
                         "authentication_token_path": str(self.token_path)},
            vts_api_info={"version": "1.0", "name": "VTubeStudioPublicAPI",
                          "host": self.host, "port": self.port},
        )
        await self.client.connect()
        if getattr(self.client, "get_connection_status", lambda: 0)() != 1:
            raise ConnectionError(f"VTube Studio API is unavailable at ws://{self.host}:{self.port}")
        try:
            await self.client.request_authenticate_token()
            authenticated = await self.client.request_authenticate()
            if not authenticated:
                raise PermissionError("VTube Studio did not authorize Motion Deck")
            self.connected = True
            model = await self.current_model()
            current_id = str(model.get("modelID", ""))
            if self.profile.model_id and current_id and self.profile.model_id != current_id:
                raise RuntimeError(
                    "the selected Motion Deck profile belongs to a different VTS model"
                )
            if self.profile.mode == "isolated":
                await self.ensure_custom_parameters()
            return model
        except Exception:
            await self.close()
            raise

    async def current_model(self) -> dict[str, Any]:
        response = await self._send("CurrentModelRequest", {}, "motiondeck-current-model")
        return dict(response.get("data", {}))

    async def available_parameters(self) -> list[dict[str, Any]]:
        response = await self._send("InputParameterListRequest", {}, "motiondeck-parameters")
        data = response.get("data", {})
        return list(data.get("defaultParameters", [])) + list(data.get("customParameters", []))

    async def ensure_custom_parameters(self) -> None:
        available = await self.available_parameters()
        existing = {
            str(item.get("name") or item.get("id") or item.get("parameterName") or "")
            for item in available if isinstance(item, dict)
        }
        seen: set[str] = set()
        for channel, binding in self.profile.channels.items():
            if binding.input in seen or binding.input in existing:
                continue
            seen.add(binding.input)
            await self._send("ParameterCreationRequest", {
                "parameterName": binding.input,
                "explanation": f"Nyx and Motion Deck shared input for {channel}",
                "min": binding.minimum, "max": binding.maximum, "defaultValue": 0.0,
            }, f"motiondeck-create-{binding.input.lower()}")

    async def _send(self, message_type: str, data: dict[str, Any], request_id: str) -> dict[str, Any]:
        if self.client is None:
            raise ConnectionError("Motion Deck is not connected to VTube Studio")
        async with self._lock:
            response = await self.client.request(self._request(message_type, data, request_id))
        if response.get("messageType") == "APIError":
            raise RuntimeError(str(response.get("data", {})))
        return response

    async def inject(self, values: dict[str, float], *, intensity: float = 1.0) -> None:
        mapped = self.profile.map_values({key: value * intensity for key, value in values.items()})
        if not mapped:
            return
        self._last_mapped.update(mapped)
        await self._send("InjectParameterDataRequest", {
            "faceFound": True, "mode": "set",
            "parameterValues": [
                {"id": parameter, "value": value, "weight": weight}
                for parameter, (value, weight) in mapped.items()
            ],
        }, "motiondeck-frame")

    async def trigger_event(self, event: MotionEvent) -> None:
        if event.kind == "marker":
            return
        binding = self.profile.events.get(event.target)
        kind = binding.kind if binding else event.kind.replace(".", "_")
        target = binding.target if binding else event.target
        if kind in {"vts_hotkey", "hotkey_trigger"}:
            await self._send("HotkeyTriggerRequest", {"hotkeyID": target}, "motiondeck-hotkey")
        elif kind in {"vts_expression", "expression_activate", "expression_deactivate"}:
            await self._send("ExpressionActivationRequest", {
                "expressionFile": target, "fadeTime": float(event.payload.get("fade", 0.15)),
                "active": kind != "expression_deactivate",
            }, "motiondeck-expression")

    async def release(self, channels: set[str]) -> None:
        parameter_names = {
            binding.input for channel, binding in self.profile.channels.items()
            if channel in channels
        }
        mapped = {
            parameter: self._last_mapped.get(parameter, (0.0, 1.0))
            for parameter in parameter_names
        }
        if mapped and self.connected:
            for factor in (0.66, 0.33, 0.0):
                await self._send("InjectParameterDataRequest", {
                    "faceFound": True, "mode": "set",
                    "parameterValues": [
                        {"id": parameter, "value": value, "weight": weight * factor}
                        for parameter, (value, weight) in mapped.items()
                    ],
                }, "motiondeck-release")
                if factor:
                    await asyncio.sleep(0.045)
            for parameter in parameter_names:
                self._last_mapped.pop(parameter, None)

    async def test_pulse(self, channel: str, value: float = 0.5) -> None:
        await self.inject({channel: value})
        await asyncio.sleep(0.25)
        await self.release({channel})

    async def close(self) -> None:
        if self.client is not None:
            try:
                await self.client.close()
            except Exception:
                pass
        self.client = None
        self.connected = False
