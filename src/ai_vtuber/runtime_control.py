"""Small localhost-only control protocol for the desktop live console."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Callable
from typing import Any

from .audio_player import AudioPlayer


class RuntimeControlServer:
    """Accept newline-delimited JSON commands from the local operator UI."""

    def __init__(
        self,
        audio: AudioPlayer,
        host: str = "127.0.0.1",
        port: int = 0,
        logger: logging.Logger | None = None,
        shutdown_callback: Callable[[], Any] | None = None,
    ):
        self.audio = audio
        self.host = host
        self.port = int(port)
        self.logger = logger or logging.getLogger("ai_vtuber")
        self.shutdown_callback = shutdown_callback
        self._server: asyncio.Server | None = None

    async def start(self) -> int:
        self._server = await asyncio.start_server(self._handle_client, self.host, self.port)
        socket = self._server.sockets[0]
        self.port = int(socket.getsockname()[1])
        self.logger.info("UI control ready host=%s port=%s", self.host, self.port)
        return self.port

    async def close(self) -> None:
        if self._server is None:
            return
        self._server.close()
        await self._server.wait_closed()
        self._server = None

    @staticmethod
    def _volume(value: Any) -> float:
        number = float(value)
        if not 0.0 <= number <= 1.0:
            raise ValueError("volume must be between 0 and 1")
        return number

    async def _dispatch(self, request: dict[str, Any]) -> dict[str, Any]:
        command = str(request.get("command", "")).strip()
        if command == "ping":
            return {"ok": True, "status": "live"}
        if command == "set_tts_volume":
            volume = self._volume(request.get("value"))
            await self.audio.set_tts_volume(volume)
            return {"ok": True, "tts_volume": volume}
        if command == "set_song_volume":
            volume = self._volume(request.get("value"))
            await self.audio.set_song_master_volume(volume)
            return {"ok": True, "song_volume": volume}
        if command == "shutdown":
            if self.shutdown_callback is not None:
                asyncio.get_running_loop().call_soon(self.shutdown_callback)
            return {"ok": True, "status": "stopping"}
        raise ValueError(f"unknown command: {command or '<empty>'}")

    async def _handle_client(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter,
    ) -> None:
        try:
            while line := await reader.readline():
                try:
                    payload = json.loads(line.decode("utf-8"))
                    if not isinstance(payload, dict):
                        raise ValueError("request must be a JSON object")
                    response = await self._dispatch(payload)
                except (ValueError, TypeError, json.JSONDecodeError) as exc:
                    response = {"ok": False, "error": str(exc)}
                writer.write(
                    json.dumps(response, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
                    + b"\n"
                )
                await writer.drain()
        except (ConnectionError, asyncio.CancelledError):
            pass
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except ConnectionError:
                pass
