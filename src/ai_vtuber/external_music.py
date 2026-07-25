"""Best-effort control of NetEase Cloud Music while local singing is active."""

from __future__ import annotations

from abc import ABC, abstractmethod
import asyncio
import json
import logging
from typing import Any


class ExternalMusicController(ABC):
    """Pause background music only when this process is responsible for it."""

    @abstractmethod
    async def pause_for_singing(self) -> bool:
        """Pause active music and return whether it must later be resumed."""

    @abstractmethod
    async def resume_after_singing(self) -> None:
        """Resume music only if ``pause_for_singing`` paused it."""

    async def close(self) -> None:
        """Release resources and restore music when necessary."""
        await self.resume_after_singing()


_ENSURE_STORE_JS = r"""
function ensureStore() {
    if (window._reduxStore) return true;
    const rootEl = document.querySelector('#root');
    const root = window._fiberRoot ||
        (rootEl && rootEl._reactRootContainer &&
         rootEl._reactRootContainer._internalRoot);
    if (!root) return false;
    const queue = [root.current || root];
    let visited = 0;
    while (queue.length && visited < 20000) {
        const node = queue.shift();
        if (!node) continue;
        visited += 1;
        if (node.memoizedProps && node.memoizedProps.store) {
            window._reduxStore = node.memoizedProps.store;
            return true;
        }
        if (node.stateNode && node.stateNode.store) {
            window._reduxStore = node.stateNode.store;
            return true;
        }
        let child = node.child;
        while (child) {
            queue.push(child);
            child = child.sibling;
        }
    }
    return false;
}
"""


class NeteaseCdpMusicController(ExternalMusicController):
    """Control the real NetEase player through its existing CDP listener.

    BiliNCM's stable HTTP API is used only to discover the configured CDP
    port. This controller never binds a port or starts NetEase; it connects as
    another client to the listener that NetEase already owns.
    """

    PAUSED_STATE = 1
    PLAYING_STATE = 2

    def __init__(
        self,
        bili_ncm_url: str = "http://127.0.0.1:5555",
        timeout_seconds: float = 5.0,
        logger: logging.Logger | None = None,
    ):
        self.bili_ncm_url = bili_ncm_url.rstrip("/")
        self.timeout_seconds = max(0.2, float(timeout_seconds))
        self.logger = logger or logging.getLogger("ai_vtuber")
        self._paused_by_singing = False
        self._operation_lock = asyncio.Lock()

    async def inspect_playback(self) -> dict[str, Any]:
        """Read the real NetEase playback state, not BiliNCM's queue switch."""
        port = await self._discover_cdp_port()
        state = await self._evaluate(
            port,
            f"""(() => {{
                {_ENSURE_STORE_JS}
                if (!ensureStore()) return {{ok: false, error: "redux store unavailable"}};
                const playing = window._reduxStore.getState().playing || {{}};
                return {{
                    ok: true,
                    playingState: playing.playingState,
                    trackId: playing.resourceTrackId || playing.onlineResourceId || "",
                    trackName: playing.resourceName || ""
                }};
            }})()""",
        )
        if not state.get("ok"):
            raise RuntimeError(str(state.get("error") or "无法读取网易云播放状态"))
        state["cdpPort"] = port
        state["playing"] = state.get("playingState") == self.PLAYING_STATE
        return state

    async def pause_for_singing(self) -> bool:
        async with self._operation_lock:
            if self._paused_by_singing:
                return True
            try:
                state = await self.inspect_playback()
                if not state["playing"]:
                    self.logger.info(
                        "EXTERNAL_MUSIC NetEase already paused "
                        "state=%s cdp_port=%s",
                        state.get("playingState"),
                        state.get("cdpPort"),
                    )
                    return False
                await self._dispatch_action(int(state["cdpPort"]), "pause")
                if not await self._wait_for_state(self.PAUSED_STATE):
                    raise RuntimeError("网易云没有进入暂停状态")
                self._paused_by_singing = True
                self.logger.info(
                    "EXTERNAL_MUSIC NetEase paused for singing cdp_port=%s",
                    state["cdpPort"],
                )
                return True
            except Exception as exc:
                self.logger.warning(
                    "EXTERNAL_MUSIC pause skipped: %s: %s",
                    type(exc).__name__,
                    exc,
                )
                return False

    async def resume_after_singing(self) -> None:
        async with self._operation_lock:
            if not self._paused_by_singing:
                return
            try:
                state = await self.inspect_playback()
                if state["playing"]:
                    self._paused_by_singing = False
                    self.logger.info("EXTERNAL_MUSIC NetEase already resumed")
                    return
                await self._dispatch_action(int(state["cdpPort"]), "resume")
                if not await self._wait_for_state(self.PLAYING_STATE):
                    raise RuntimeError("网易云没有恢复播放状态")
                self._paused_by_singing = False
                self.logger.info(
                    "EXTERNAL_MUSIC NetEase resumed after singing cdp_port=%s",
                    state["cdpPort"],
                )
            except Exception as exc:
                # Keep the flag set so close() or a later call can retry.
                self.logger.warning(
                    "EXTERNAL_MUSIC resume failed: %s: %s",
                    type(exc).__name__,
                    exc,
                )

    async def _wait_for_state(self, expected: int) -> bool:
        for _ in range(15):
            state = await self.inspect_playback()
            if state.get("playingState") == expected:
                return True
            await asyncio.sleep(0.1)
        return False

    async def _dispatch_action(self, port: int, action: str) -> None:
        if action not in {"pause", "resume"}:
            raise ValueError(f"unsupported NetEase action: {action}")
        result = await self._evaluate(
            port,
            f"""(() => {{
                {_ENSURE_STORE_JS}
                if (!ensureStore()) return {{ok: false, error: "redux store unavailable"}};
                window._reduxStore.dispatch({{
                    type: "async:action/doAction",
                    payload: {{
                        actionId: {json.dumps(action)},
                        data: {{eventType: "click"}}
                    }}
                }});
                return {{ok: true}};
            }})()""",
        )
        if not result.get("ok"):
            raise RuntimeError(str(result.get("error") or "网易云控制指令失败"))

    async def _discover_cdp_port(self) -> int:
        payload = await self._request_json(f"{self.bili_ncm_url}/api/config")
        config = payload.get("config")
        if not isinstance(config, dict):
            raise RuntimeError("BiliNCM 配置中缺少 config")
        try:
            port = int(config["CdpPort"])
        except (KeyError, TypeError, ValueError) as exc:
            raise RuntimeError("BiliNCM 配置中缺少有效的 CdpPort") from exc
        if not 1 <= port <= 65535:
            raise RuntimeError(f"BiliNCM CdpPort 超出范围: {port}")
        return port

    async def _evaluate(self, port: int, expression: str) -> dict[str, Any]:
        targets = await self._request_json(f"http://127.0.0.1:{port}/json")
        if not isinstance(targets, list):
            raise RuntimeError("网易云 CDP /json 返回格式无效")
        target = next(
            (
                item
                for item in targets
                if isinstance(item, dict)
                and item.get("type") == "page"
                and (
                    "orpheus" in str(item.get("url", ""))
                    or "music.163.com" in str(item.get("url", ""))
                )
            ),
            None,
        )
        websocket_url = target and target.get("webSocketDebuggerUrl")
        if not websocket_url:
            raise RuntimeError(f"端口 {port} 上没有网易云 CDP 页面")

        try:
            import aiohttp
        except ImportError as exc:
            raise RuntimeError("控制网易云需要安装 aiohttp") from exc

        timeout = aiohttp.ClientTimeout(total=self.timeout_seconds)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.ws_connect(str(websocket_url)) as websocket:
                await websocket.send_json(
                    {
                        "id": 1,
                        "method": "Runtime.evaluate",
                        "params": {
                            "expression": expression,
                            "returnByValue": True,
                            "awaitPromise": True,
                        },
                    }
                )
                async for message in websocket:
                    if message.type != aiohttp.WSMsgType.TEXT:
                        continue
                    response = json.loads(message.data)
                    if response.get("id") != 1:
                        continue
                    if response.get("error"):
                        raise RuntimeError(str(response["error"]))
                    result = response.get("result", {})
                    if result.get("exceptionDetails"):
                        details = result["exceptionDetails"]
                        raise RuntimeError(
                            str(details.get("text") or "网易云脚本执行失败")
                        )
                    value = result.get("result", {}).get("value")
                    return value if isinstance(value, dict) else {}
        raise RuntimeError("网易云 CDP 连接在返回结果前关闭")

    async def _request_json(self, url: str) -> Any:
        try:
            import aiohttp
        except ImportError as exc:
            raise RuntimeError("控制网易云需要安装 aiohttp") from exc

        timeout = aiohttp.ClientTimeout(total=self.timeout_seconds)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.get(url) as response:
                response.raise_for_status()
                return await response.json(content_type=None)
