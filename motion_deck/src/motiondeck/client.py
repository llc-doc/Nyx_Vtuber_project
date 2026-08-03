"""Small Python client for Nyx and third-party integrations."""

from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
from typing import Any
import uuid

import aiohttp


class MotionDeckUnavailable(RuntimeError):
    pass


@dataclass
class MotionDeckClient:
    base_url: str = "http://127.0.0.1:17321"
    token: str = ""
    timeout_seconds: float = 1.5

    @classmethod
    def discover(cls, runtime_file: str | Path | None = None) -> "MotionDeckClient":
        path = Path(runtime_file) if runtime_file else Path(
            os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")
        ) / "MotionDeck" / "runtime.json"
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise MotionDeckUnavailable("Motion Deck runtime discovery file is unavailable") from exc
        if value.get("schema") != "motiondeck-runtime-v1":
            raise MotionDeckUnavailable("Motion Deck runtime discovery file is invalid")
        return cls(str(value.get("base_url", "")), str(value.get("token", "")))

    async def _request(self, method: str, path: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        timeout = aiohttp.ClientTimeout(total=self.timeout_seconds)
        headers = {"X-MotionDeck-Token": self.token}
        try:
            async with aiohttp.ClientSession(timeout=timeout, headers=headers) as session:
                async with session.request(method, f"{self.base_url}{path}", json=payload) as response:
                    data = await response.json(content_type=None)
                    if response.status >= 400:
                        raise MotionDeckUnavailable(str(data))
                    return data
        except (aiohttp.ClientError, TimeoutError) as exc:
            raise MotionDeckUnavailable("Motion Deck is not running or reachable") from exc

    async def capabilities(self) -> dict[str, Any]:
        return await self._request("GET", "/v1/capabilities")

    async def assets(self) -> list[dict[str, Any]]:
        return list((await self._request("GET", "/v1/assets")).get("assets", []))

    async def play(self, asset_id: str, *, intensity: float = 1.0, speed: float = 1.0,
                   request_id: str | None = None, interrupt_policy: str | None = None) -> dict[str, Any]:
        payload: dict[str, Any] = {"asset_id": asset_id, "intensity": intensity, "speed": speed,
                                   "request_id": request_id or uuid.uuid4().hex}
        if interrupt_policy:
            payload["interrupt_policy"] = interrupt_policy
        return await self._request("POST", "/v1/play", payload)

    async def stop(self, *, request_id: str | None = None, channel: str | None = None, all: bool = False) -> int:
        payload = {key: value for key, value in {"request_id": request_id, "channel": channel, "all": all}.items() if value}
        return int((await self._request("POST", "/v1/stop", payload)).get("stopped", 0))
