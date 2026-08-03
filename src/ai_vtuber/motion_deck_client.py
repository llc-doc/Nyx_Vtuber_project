"""Optional localhost adapter to the standalone Motion Deck runtime.

Nyx never receives arbitrary parameter-write or file APIs.  It may only list
installed assets, request a validated asset ID, and stop its own playback.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass
import json
import os
from pathlib import Path
from typing import Any
from uuid import uuid4

class MotionDeckUnavailable(RuntimeError):
    pass


@dataclass
class MotionDeckClient:
    base_url: str
    token: str
    timeout_seconds: float = 1.5

    @classmethod
    def discover(
        cls,
        *,
        runtime_file: str | Path | None = None,
        base_url: str = "",
        token: str = "",
    ) -> "MotionDeckClient":
        if base_url and token:
            return cls(base_url.rstrip("/"), token)
        path = Path(runtime_file) if runtime_file else Path(
            os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")
        ) / "MotionDeck" / "runtime.json"
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise MotionDeckUnavailable("Motion Deck is not running") from exc
        if value.get("schema") != "motiondeck-runtime-v1":
            raise MotionDeckUnavailable("Motion Deck runtime handshake is invalid")
        discovered_url = str(value.get("base_url", "")).rstrip("/")
        discovered_token = str(value.get("token", ""))
        if not discovered_url.startswith("http://127.0.0.1:") or not discovered_token:
            raise MotionDeckUnavailable("Motion Deck runtime handshake is unsafe")
        return cls(discovered_url, discovered_token)

    @property
    def headers(self) -> dict[str, str]:
        return {"X-MotionDeck-Token": self.token}

    async def _request(self, method: str, path: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        try:
            import aiohttp
        except ModuleNotFoundError as exc:
            raise MotionDeckUnavailable("install Nyx with the motion-deck extra") from exc
        timeout = aiohttp.ClientTimeout(total=self.timeout_seconds)
        try:
            async with aiohttp.ClientSession(timeout=timeout, headers=self.headers) as session:
                async with session.request(method, f"{self.base_url}{path}", json=payload) as response:
                    value = await response.json(content_type=None)
                    if response.status >= 400:
                        raise MotionDeckUnavailable(str(value))
                    return value
        except (aiohttp.ClientError, TimeoutError) as exc:
            raise MotionDeckUnavailable("Motion Deck became unavailable") from exc

    async def assets(self) -> frozenset[str]:
        value = await self._request("GET", "/v1/assets")
        return frozenset(
            str(item.get("asset_id")) for item in value.get("assets", [])
            if isinstance(item, dict) and item.get("asset_id")
        )

    async def play(self, asset_id: str, intensity: float = 1.0) -> dict[str, Any]:
        return await self._request("POST", "/v1/play", {
            "asset_id": str(asset_id), "intensity": float(intensity),
            "request_id": f"nyx:{uuid4().hex}",
        })

    async def stop_all(self) -> None:
        await self._request("POST", "/v1/stop", {"all": True})

    async def events(self) -> AsyncIterator[dict[str, Any]]:
        try:
            import aiohttp
        except ModuleNotFoundError as exc:
            raise MotionDeckUnavailable("install Nyx with the motion-deck extra") from exc
        timeout = aiohttp.ClientTimeout(total=None, sock_connect=self.timeout_seconds)
        try:
            async with aiohttp.ClientSession(timeout=timeout, headers=self.headers) as session:
                async with session.ws_connect(f"{self.base_url}/v1/events", heartbeat=20.0) as socket:
                    async for message in socket:
                        if message.type == aiohttp.WSMsgType.TEXT:
                            value = json.loads(message.data)
                            if isinstance(value, dict):
                                yield value
                        elif message.type in {aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.ERROR}:
                            break
        except (aiohttp.ClientError, TimeoutError, json.JSONDecodeError) as exc:
            raise MotionDeckUnavailable("Motion Deck event stream closed") from exc
