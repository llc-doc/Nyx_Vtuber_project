"""Low-latency latest-value delivery for manual VTS control."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Protocol


class ManualOutput(Protocol):
    async def inject(self, values: dict[str, float], *, intensity: float = 1.0) -> None: ...

    async def release(self, channels: set[str]) -> None: ...


class LatestFrameDispatcher:
    """Coalesce pointer events so VTS never has to replay stale coordinates."""

    def __init__(
        self,
        loop: asyncio.AbstractEventLoop,
        output: ManualOutput,
        snapshot: Callable[[], dict[str, float]],
        on_error: Callable[[Exception], None] | None = None,
    ):
        self.loop = loop
        self.output = output
        self.snapshot = snapshot
        self.on_error = on_error
        self._event = asyncio.Event()
        self._pending_release: set[str] = set()
        self._task: asyncio.Task[None] | None = None
        self._closing = False

    async def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._run())

    def notify(self, *, release: set[str] | None = None) -> None:
        releases = set(release or ())

        def mark_dirty() -> None:
            self._pending_release.update(releases)
            self._event.set()

        self.loop.call_soon_threadsafe(mark_dirty)

    async def _run(self) -> None:
        while True:
            await self._event.wait()
            self._event.clear()
            if self._closing:
                return
            releases = set(self._pending_release)
            self._pending_release.clear()
            try:
                await self.output.inject(dict(self.snapshot()))
                if releases:
                    await self.output.release(releases)
            except Exception as exc:
                if self.on_error is not None:
                    self.on_error(exc)

    async def close(self) -> None:
        self._closing = True
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
