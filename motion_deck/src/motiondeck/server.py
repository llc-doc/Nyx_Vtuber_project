"""Authenticated localhost control API for AI and broadcast-tool clients."""

from __future__ import annotations

import re
import secrets
from typing import Any

from aiohttp import web

from .library import AssetLibrary
from .mixer import MotionPlayer

REQUEST_ID = re.compile(r"^[A-Za-z0-9._:-]{1,96}$")


class MotionAPIServer:
    def __init__(self, library: AssetLibrary, player: MotionPlayer, *, host: str = "127.0.0.1", port: int = 17321):
        if host not in {"127.0.0.1", "::1", "localhost"}:
            raise ValueError("Motion API may only bind to localhost")
        self.library, self.player = library, player
        self.host, self.port = host, int(port)
        self.token = secrets.token_urlsafe(32)
        self.app = web.Application(middlewares=[self._authenticate])
        self.app.add_routes([
            web.get("/v1/capabilities", self.capabilities),
            web.get("/v1/assets", self.assets),
            web.post("/v1/play", self.play),
            web.post("/v1/stop", self.stop),
            web.get("/v1/state", self.state),
            web.get("/v1/events", self.events),
        ])
        self.runner: web.AppRunner | None = None
        self.site: web.TCPSite | None = None
        self._websockets: set[web.WebSocketResponse] = set()

    @web.middleware
    async def _authenticate(self, request: web.Request, handler):
        supplied = request.headers.get("X-MotionDeck-Token", "")
        authorization = request.headers.get("Authorization", "")
        if authorization.startswith("Bearer "):
            supplied = authorization[7:]
        if not secrets.compare_digest(supplied, self.token):
            raise web.HTTPUnauthorized(text="Motion Deck session token is required")
        return await handler(request)

    async def capabilities(self, _request: web.Request) -> web.Response:
        return web.json_response({"api": "motiondeck-v1", "playback": True, "events": True,
                                  "interrupt_policies": ["replace", "queue", "blend_add", "ignore_if_busy", "hold_to_play", "toggle_loop"]})

    async def assets(self, _request: web.Request) -> web.Response:
        return web.json_response({"assets": [
            {"asset_id": item.manifest.asset_id, "name": item.manifest.name,
             "duration": item.duration, "channels": list(item.published_take.channels),
             "intents": list(item.manifest.intents)}
            for item in self.library.list()
        ]})

    async def _json(self, request: web.Request) -> dict[str, Any]:
        try:
            data = await request.json()
        except Exception as exc:
            raise web.HTTPBadRequest(text="request body must be JSON") from exc
        if not isinstance(data, dict):
            raise web.HTTPBadRequest(text="request body must be an object")
        return data

    async def play(self, request: web.Request) -> web.Response:
        data = await self._json(request)
        allowed = {"asset_id", "intensity", "speed", "request_id", "interrupt_policy"}
        if set(data) - allowed:
            raise web.HTTPBadRequest(text="play request contains unsupported fields")
        asset_id = str(data.get("asset_id", ""))
        request_id = str(data.get("request_id", "")) or None
        if not asset_id or (request_id and not REQUEST_ID.fullmatch(request_id)):
            raise web.HTTPBadRequest(text="asset_id or request_id is invalid")
        try:
            result = await self.player.play(
                asset_id, intensity=float(data.get("intensity", 1.0)),
                speed=float(data.get("speed", 1.0)), request_id=request_id,
                interrupt_policy=data.get("interrupt_policy"),
            )
        except KeyError as exc:
            raise web.HTTPNotFound(text=str(exc)) from exc
        except (TypeError, ValueError) as exc:
            raise web.HTTPBadRequest(text=str(exc)) from exc
        return web.json_response(result, status=202 if result.get("accepted") else 409)

    async def stop(self, request: web.Request) -> web.Response:
        data = await self._json(request)
        if set(data) - {"request_id", "channel", "all"}:
            raise web.HTTPBadRequest(text="stop request contains unsupported fields")
        if not any(data.get(key) for key in ("request_id", "channel", "all")):
            raise web.HTTPBadRequest(text="stop requires request_id, channel, or all")
        stopped = await self.player.stop(
            str(data.get("request_id")) if data.get("request_id") else None,
            str(data.get("channel")) if data.get("channel") else None,
            all=bool(data.get("all", False)),
        )
        return web.json_response({"stopped": stopped})

    async def state(self, _request: web.Request) -> web.Response:
        return web.json_response(self.player.state())

    async def events(self, request: web.Request) -> web.WebSocketResponse:
        socket = web.WebSocketResponse(heartbeat=20.0)
        await socket.prepare(request)
        self._websockets.add(socket)
        try:
            async for _message in socket:
                pass
        finally:
            self._websockets.discard(socket)
        return socket

    async def publish(self, event: dict[str, Any]) -> None:
        dead: list[web.WebSocketResponse] = []
        for socket in self._websockets:
            try:
                await socket.send_json(event)
            except Exception:
                dead.append(socket)
        for socket in dead:
            self._websockets.discard(socket)

    async def start(self) -> None:
        self.runner = web.AppRunner(self.app, access_log=None)
        await self.runner.setup()
        self.site = web.TCPSite(self.runner, self.host, self.port)
        await self.site.start()
        if self.port == 0 and self.site._server and self.site._server.sockets:
            self.port = int(self.site._server.sockets[0].getsockname()[1])

    async def close(self) -> None:
        for socket in list(self._websockets):
            await socket.close()
        if self.runner:
            await self.runner.cleanup()
        self.runner = self.site = None
