"""Async playback engine with channel ownership and interruption policies."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
import math
import time
import uuid
from typing import Any, Awaitable, Callable, Protocol

from .models import MotionAsset, MotionEvent
from .sampling import sample_take


class MotionOutput(Protocol):
    async def inject(self, values: dict[str, float], *, intensity: float = 1.0) -> None: ...
    async def trigger_event(self, event: MotionEvent) -> None: ...
    async def release(self, channels: set[str]) -> None: ...


EventSink = Callable[[dict[str, Any]], Awaitable[None] | None]


@dataclass
class Playback:
    request_id: str
    asset: MotionAsset
    intensity: float
    speed: float
    policy: str
    priority: int
    started_at: float
    fired_events: set[int] = field(default_factory=set)

    @property
    def channels(self) -> set[str]:
        return set(self.asset.published_take.channels)


class MotionPlayer:
    """Own all authored-motion channels and emit factual lifecycle events."""

    def __init__(
        self,
        output: MotionOutput,
        asset_lookup: Callable[[str], MotionAsset],
        *,
        fps: float = 30.0,
        clock: Callable[[], float] = time.monotonic,
        event_sink: EventSink | None = None,
    ):
        self.output = output
        self.asset_lookup = asset_lookup
        self.fps = max(10.0, min(120.0, float(fps)))
        self.clock = clock
        self.event_sink = event_sink
        self._active: dict[str, Playback] = {}
        self._queue: list[tuple[str, float, float, str, int]] = []
        self._cooldowns: dict[str, float] = {}
        self._task: asyncio.Task[None] | None = None
        self._lock = asyncio.Lock()
        self._wake = asyncio.Event()
        self._closed = False

    async def _emit(self, kind: str, playback: Playback | None = None, **extra: Any) -> None:
        event = {
            "type": kind,
            "request_id": playback.request_id if playback else extra.pop("request_id", ""),
            "asset_id": playback.asset.manifest.asset_id if playback else extra.pop("asset_id", ""),
            "timestamp": time.time(),
            **extra,
        }
        if self.event_sink:
            result = self.event_sink(event)
            if asyncio.iscoroutine(result):
                await result

    def _conflicts(self, channels: set[str]) -> list[Playback]:
        return [item for item in self._active.values() if item.channels & channels]

    async def play(
        self,
        asset_id: str,
        *,
        intensity: float = 1.0,
        speed: float = 1.0,
        request_id: str | None = None,
        interrupt_policy: str | None = None,
        priority: int = 60,
    ) -> dict[str, Any]:
        asset = self.asset_lookup(asset_id)
        request = request_id or uuid.uuid4().hex
        if not bool(getattr(self.output, "ready", True)):
            await self._emit(
                "rejected", request_id=request, asset_id=asset_id,
                reason="output_unavailable",
            )
            return {
                "accepted": False,
                "request_id": request,
                "reason": "output_unavailable",
            }
        raw_level, raw_rate = float(intensity), float(speed)
        if not math.isfinite(raw_level) or not math.isfinite(raw_rate):
            raise ValueError("intensity and speed must be finite")
        level = max(0.0, min(2.0, raw_level))
        rate = max(0.1, min(4.0, raw_rate))
        policy = interrupt_policy or asset.manifest.interrupt_policy
        if policy not in {"replace", "queue", "blend_add", "ignore_if_busy", "hold_to_play", "toggle_loop"}:
            raise ValueError("unsupported interrupt policy")
        now = self.clock()
        async with self._lock:
            if request in self._active or any(item[0] == request for item in self._queue):
                raise ValueError("request_id is already in use")
            ready_at = self._cooldowns.get(asset_id, 0.0)
            if now < ready_at:
                await self._emit("rejected", request_id=request, asset_id=asset_id, reason="cooldown")
                return {"accepted": False, "request_id": request, "reason": "cooldown"}
            conflicts = self._conflicts(set(asset.published_take.channels))
            if policy == "toggle_loop":
                same = next((item for item in conflicts if item.asset.manifest.asset_id == asset_id), None)
                if same:
                    await self._cancel_locked(same, "toggle")
                    return {"accepted": True, "request_id": same.request_id, "state": "cancelled"}
            if conflicts and policy == "ignore_if_busy":
                await self._emit("rejected", request_id=request, asset_id=asset_id, reason="busy")
                return {"accepted": False, "request_id": request, "reason": "busy"}
            if conflicts and policy == "queue":
                self._queue.append((request, level, rate, asset_id, priority))
                await self._emit("queued", request_id=request, asset_id=asset_id)
                self._ensure_loop()
                return {"accepted": True, "request_id": request, "state": "queued"}
            if conflicts and policy != "blend_add":
                for old in conflicts:
                    if priority < old.priority:
                        await self._emit("rejected", request_id=request, asset_id=asset_id, reason="priority")
                        return {"accepted": False, "request_id": request, "reason": "priority"}
                for old in conflicts:
                    await self._cancel_locked(
                        old, "replaced", set(asset.published_take.channels),
                    )
            playback = Playback(request, asset, level, rate, policy, priority, now)
            self._active[request] = playback
            await self._emit("started", playback)
            self._ensure_loop()
            self._wake.set()
            return {"accepted": True, "request_id": request, "state": "started"}

    def _ensure_loop(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._run(), name="motiondeck-player")

    async def _cancel_locked(
        self,
        playback: Playback,
        reason: str,
        preserve_channels: set[str] | None = None,
    ) -> None:
        self._active.pop(playback.request_id, None)
        remaining = (
            set().union(*(item.channels for item in self._active.values()))
            if self._active else set()
        )
        releasable = playback.channels - remaining - set(preserve_channels or ())
        if releasable:
            await self.output.release(releasable)
        await self._emit("cancelled", playback, reason=reason)

    async def stop(self, request_id: str | None = None, channel: str | None = None, *, all: bool = False) -> int:
        async with self._lock:
            targets = list(self._active.values()) if all else [
                item for item in self._active.values()
                if (request_id and item.request_id == request_id) or (channel and channel in item.channels)
            ]
            for item in targets:
                await self._cancel_locked(item, "stopped")
            if all:
                self._queue.clear()
            elif request_id:
                self._queue = [item for item in self._queue if item[0] != request_id]
            self._wake.set()
            return len(targets)

    async def _run(self) -> None:
        interval = 1.0 / self.fps
        while not self._closed:
            async with self._lock:
                if not self._active:
                    await self._start_queued_locked()
                active = list(self._active.values())
            if not active:
                self._wake.clear()
                try:
                    await asyncio.wait_for(self._wake.wait(), timeout=1.0)
                    continue
                except asyncio.TimeoutError:
                    if not self._active and not self._queue:
                        return
                    continue
            now = self.clock()
            combined: dict[str, float] = {}
            completed: list[Playback] = []
            failed: list[tuple[Playback, Exception]] = []
            for item in active:
                try:
                    elapsed = (now - item.started_at) * item.speed
                    duration = item.asset.duration
                    looping = item.asset.manifest.loop or item.policy == "toggle_loop"
                    if looping and duration > 0:
                        elapsed %= duration
                        item.fired_events.clear() if elapsed < interval * item.speed else None
                    elif elapsed >= duration:
                        elapsed = duration
                        completed.append(item)
                    values = sample_take(item.asset.published_take, elapsed)
                    for channel, value in values.items():
                        scaled = value * item.intensity
                        if item.policy == "blend_add":
                            combined[channel] = max(-1.0, min(1.0, combined.get(channel, 0.0) + scaled))
                        else:
                            combined[channel] = scaled
                    for index, event in enumerate(item.asset.events):
                        if index not in item.fired_events and event.time <= elapsed:
                            await self.output.trigger_event(event)
                            item.fired_events.add(index)
                except Exception as exc:
                    failed.append((item, exc))
            if combined:
                try:
                    await self.output.inject(combined)
                except Exception as exc:
                    failed.extend((item, exc) for item in active if item not in completed)
            async with self._lock:
                for item, exc in failed:
                    if item.request_id in self._active:
                        self._active.pop(item.request_id)
                        await self._emit("rejected", item, reason="output_error", detail=str(exc)[:240])
                for item in completed:
                    if item.request_id in self._active:
                        self._active.pop(item.request_id)
                        self._cooldowns[item.asset.manifest.asset_id] = now + item.asset.manifest.cooldown_seconds
                        remaining = (
                            set().union(*(active.channels for active in self._active.values()))
                            if self._active else set()
                        )
                        releasable = item.channels - remaining
                        if releasable:
                            await self.output.release(releasable)
                        await self._emit("completed", item)
                await self._start_queued_locked()
            await asyncio.sleep(interval)

    async def _start_queued_locked(self) -> None:
        for queued in list(self._queue):
            request, level, rate, asset_id, priority = queued
            asset = self.asset_lookup(asset_id)
            if self._conflicts(set(asset.published_take.channels)):
                continue
            self._queue.remove(queued)
            item = Playback(request, asset, level, rate, "queue", priority, self.clock())
            self._active[request] = item
            await self._emit("started", item)

    def state(self) -> dict[str, Any]:
        return {
            "active": [
                {"request_id": item.request_id, "asset_id": item.asset.manifest.asset_id,
                 "channels": sorted(item.channels), "policy": item.policy}
                for item in self._active.values()
            ],
            "queued": [{"request_id": item[0], "asset_id": item[3]} for item in self._queue],
        }

    async def close(self) -> None:
        self._closed = True
        await self.stop(all=True)
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
