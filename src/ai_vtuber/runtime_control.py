"""Small localhost-only control protocol for the desktop live console."""

from __future__ import annotations

import asyncio
import inspect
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
        welcome_settings_callback: Callable[[dict[str, Any]], Any] | None = None,
        director_command_callback: Callable[[str, str], Any] | None = None,
        stage_command_callback: Callable[[str, dict[str, Any]], Any] | None = None,
    ):
        self.audio = audio
        self.host = host
        self.port = int(port)
        self.logger = logger or logging.getLogger("ai_vtuber")
        self.shutdown_callback = shutdown_callback
        self.welcome_settings_callback = welcome_settings_callback
        self.director_command_callback = director_command_callback
        self.stage_command_callback = stage_command_callback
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
        if command == "set_welcome_settings":
            if self.welcome_settings_callback is None:
                raise ValueError("viewer welcome is unavailable")
            settings = self.welcome_settings_callback(request)
            if inspect.isawaitable(settings):
                settings = await settings
            return {"ok": True, "welcome": settings}
        if command == "director_command":
            if self.director_command_callback is None:
                raise ValueError("director control is unavailable")
            mode = str(request.get("mode", "")).strip().casefold()
            if mode not in {"repeat", "dialogue", "instruction"}:
                raise ValueError("director mode must be repeat, dialogue, or instruction")
            text = str(request.get("text", "")).strip()
            if not text:
                raise ValueError("director text must not be empty")
            if len(text) > 500:
                raise ValueError("director text must not exceed 500 characters")
            result = self.director_command_callback(mode, text)
            if inspect.isawaitable(result):
                result = await result
            return {"ok": True, "director": result}
        if command in {
            "get_stage_status",
            "set_autonomy",
            "hold_autonomy",
            "resume_autonomy",
            "suggest_topic",
            "emergency_stop",
        }:
            if self.stage_command_callback is None:
                raise ValueError("stage control is unavailable")
            if command == "set_autonomy" and not isinstance(request.get("enabled"), bool):
                raise ValueError("enabled must be a boolean")
            if command == "suggest_topic":
                topic = str(request.get("topic", "")).strip()
                if not topic:
                    raise ValueError("suggested topic must not be empty")
                if len(topic) > 200:
                    raise ValueError("suggested topic must not exceed 200 characters")
                request = {**request, "topic": topic}
            result = self.stage_command_callback(command, request)
            if inspect.isawaitable(result):
                result = await result
            return {"ok": True, "stage": result}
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
