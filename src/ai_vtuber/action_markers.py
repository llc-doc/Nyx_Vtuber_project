"""Streaming semantic action-marker parsing and non-blocking macro dispatch."""

from __future__ import annotations

from dataclasses import dataclass
import asyncio
import logging
import re
import time
from typing import Awaitable, Callable

from .action_registry import ActionAtom, ActionMacro, ActionRegistry, PerformanceIntent


PROTECTED_ACTIONS = frozenset({"remove_watermark", "remove_usage_hint"})
MARKER_RE = re.compile(r"^<ACT:([^>]{1,128})>$", re.IGNORECASE)
INTERNAL_MARKER_PREFIXES = ("<act:", "<exp:", "<pose:", "<prop:", "<mode:")
EXPLICIT_ACTION_RE = re.compile(
    r"^/(?:prop|mode)\s+([a-z][a-z0-9_]{0,63})\s+(on|off|toggle|enter|exit)$",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class ActionMarker:
    kind: str
    action: str
    intent: PerformanceIntent | None = None


@dataclass(frozen=True)
class SpeechSegment:
    text: str
    markers: tuple[ActionMarker, ...] = ()


@dataclass(frozen=True)
class ExplicitActionCommand:
    """Trusted operator request for an atom marked ``explicit_only``."""

    atom_id: str
    state: str


def parse_explicit_action_command(text: str) -> ExplicitActionCommand | None:
    """Parse the narrow terminal-only command grammar without NLP inference.

    The pipeline deliberately calls this only for terminal input.  Bilibili
    chat and LLM output cannot gain prop control merely by mentioning a word.
    """
    match = EXPLICIT_ACTION_RE.fullmatch(str(text or "").strip())
    if not match:
        return None
    atom_id, state = match.groups()
    normalized = "on" if state == "enter" else "off" if state == "exit" else state
    return ExplicitActionCommand(atom_id.casefold(), normalized.casefold())


class ActionMarkerParser:
    """Parse bounded semantic markers even when streaming splits them."""

    def __init__(self, logger: logging.Logger | None = None):
        self.logger = logger or logging.getLogger("ai_vtuber")
        self._pending = ""

    def feed(self, delta: str) -> tuple[str, list[ActionMarker]]:
        source = self._pending + str(delta or "")
        self._pending = ""
        clean: list[str] = []
        events: list[ActionMarker] = []
        while source:
            if source.startswith("<"):
                close = source.find(">")
                if close < 0:
                    self._pending = source[:129]
                    if len(source) > 129:
                        self.logger.warning("ACTION incomplete marker too long; dropped")
                        self._pending = ""
                        source = source[129:]
                        continue
                    break
                candidate = source[:close + 1]
                match = MARKER_RE.match(candidate)
                if match:
                    marker = self._parse_marker(match.group(1).strip(), candidate)
                    if marker is not None:
                        events.append(marker)
                    source = source[close + 1:]
                    continue
                if candidate.casefold().startswith(INTERNAL_MARKER_PREFIXES):
                    self.logger.warning("ACTION invalid marker=%s", candidate)
                    source = source[close + 1:]
                    continue
            clean.append(source[0])
            source = source[1:]
        return "".join(clean), events

    def _parse_marker(self, raw: str, candidate: str) -> ActionMarker | None:
        intent = PerformanceIntent.parse(raw)
        if intent is not None:
            return ActionMarker("act", intent.key, intent)
        self.logger.warning("ACTION invalid marker=%s", candidate)
        return None

    def flush(self) -> str:
        pending, self._pending = self._pending, ""
        if pending:
            self.logger.warning("ACTION incomplete marker dropped=%s", pending)
        return "" if pending.startswith("<") else pending


class ActionDispatcher:
    """Resolve semantic markers to pre-authored macros without blocking audio."""

    def __init__(
        self,
        trigger: Callable[[str], Awaitable[None]],
        logger: logging.Logger | None = None,
        available: Callable[[str], bool] | None = None,
        *,
        registry: ActionRegistry | None = None,
        trigger_gesture: Callable[[str], Awaitable[None]] | None = None,
        reset_gestures: Callable[[], None] | None = None,
        reset_expressions: Callable[[], Awaitable[None]] | None = None,
    ):
        self.trigger = trigger
        self.trigger_gesture = trigger_gesture
        self.registry = registry
        self.reset_gestures = reset_gestures
        self.reset_expressions = reset_expressions
        self.logger = logger or logging.getLogger("ai_vtuber")
        self.available = available or (lambda action: True)
        self._queue: asyncio.Queue[ActionMarker | ExplicitActionCommand | None] = asyncio.Queue(maxsize=32)
        self._task: asyncio.Task | None = None
        self._expiry_task: asyncio.Task | None = None
        self._macro_tasks: dict[asyncio.Task, ActionMacro] = {}
        self._atom_cleanup_tasks: dict[str, asyncio.Task] = {}
        self._last_triggered: dict[str, float] = {}
        self._active_by_channel: dict[str, ActionAtom] = {}
        self._generation = 0

    async def start(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._run())

    def submit(self, marker: ActionMarker) -> None:
        if marker.action in PROTECTED_ACTIONS:
            self.logger.warning("ACTION protected marker=%s suppressed", marker.action)
            return
        if self._expiry_task and not self._expiry_task.done():
            self._expiry_task.cancel()
            self._expiry_task = None
        try:
            self._queue.put_nowait(marker)
            self.logger.info("ACTION marker kind=%s action=%s", marker.kind, marker.action)
        except asyncio.QueueFull:
            self.logger.warning("ACTION queue full; dropped action=%s", marker.action)

    def submit_explicit(self, command: ExplicitActionCommand) -> None:
        """Queue a trusted command; the registry still enforces availability."""
        try:
            self._queue.put_nowait(command)
            self.logger.info("ACTION explicit command atom=%s state=%s", command.atom_id, command.state)
        except asyncio.QueueFull:
            self.logger.warning("ACTION queue full; dropped explicit atom=%s", command.atom_id)

    async def close(self) -> None:
        if self._task:
            await self._queue.put(None)
            await self._task
            self._task = None
        for task in tuple(self._macro_tasks):
            task.cancel()
        for task in tuple(self._macro_tasks):
            try:
                await task
            except asyncio.CancelledError:
                pass
        self._macro_tasks.clear()
        if self._expiry_task and not self._expiry_task.done():
            self._expiry_task.cancel()
            try:
                await self._expiry_task
            except asyncio.CancelledError:
                pass
        self._expiry_task = None
        for task in tuple(self._atom_cleanup_tasks.values()):
            task.cancel()
        self._atom_cleanup_tasks.clear()
        await self._clear_transient_states()

    async def _run(self) -> None:
        while True:
            marker = await self._queue.get()
            if marker is None:
                return
            try:
                if isinstance(marker, ExplicitActionCommand):
                    await self._run_explicit(marker)
                elif marker.intent is not None:
                    await self._start_intent(marker.intent)
                else:
                    self.logger.warning("ACTION non-semantic marker suppressed=%s", marker.action)
            except Exception:
                self.logger.exception("ACTION dispatch failed action=%s", getattr(marker, "action", getattr(marker, "atom_id", "unknown")))

    async def _run_explicit(self, command: ExplicitActionCommand) -> None:
        if self.registry is None:
            self.logger.warning("ACTION explicit command suppressed: no registry atom=%s", command.atom_id)
            return
        atom = self.registry.atom(command.atom_id)
        if atom is None or not atom.explicit_only:
            self.logger.warning("ACTION explicit command suppressed atom=%s", command.atom_id)
            return
        active = self._active_by_channel.get(atom.channel)
        if command.state == "off":
            if active and active.id == atom.id:
                await self._deactivate_atom(atom, reason="explicit_off")
            else:
                self.logger.info("ACTION explicit off ignored; atom not owned=%s", atom.id)
            return
        if command.state == "toggle" and active and active.id == atom.id:
            await self._deactivate_atom(atom, reason="explicit_toggle_off")
            return
        await self._execute_atom(atom, None, explicit=True)

    async def _start_intent(self, intent: PerformanceIntent) -> None:
        if self.registry is None:
            self.logger.warning("ACTION_RESOLVE miss intent=%s reason=no_registry", intent.key)
            return
        resolved = self.registry.resolve(intent)
        if resolved is None:
            self.logger.info("ACTION_RESOLVE miss intent=%s", intent.key)
            return
        macro = resolved.macro
        now = time.monotonic()
        if now - self._last_triggered.get(macro.id, 0.0) < macro.cooldown_seconds:
            self.logger.info("ACTION cooldown_suppressed macro=%s", macro.id)
            return
        channels = self._macro_channels(macro)
        for task, active_macro in tuple(self._macro_tasks.items()):
            if task.done() or not channels.intersection(self._macro_channels(active_macro)):
                continue
            if active_macro.priority > macro.priority and not active_macro.interruptible:
                self.logger.info(
                    "ACTION macro_conflict_suppressed macro=%s active=%s",
                    macro.id, active_macro.id,
                )
                return
            task.cancel()
            self.logger.info("ACTION macro_interrupted old=%s new=%s", active_macro.id, macro.id)
        self._last_triggered[macro.id] = now
        self.logger.info("ACTION_RESOLVE macro=%s resolution=%s", macro.id, resolved.resolution)
        task = asyncio.create_task(self._run_macro(macro))
        self._macro_tasks[task] = macro
        task.add_done_callback(lambda done: self._macro_tasks.pop(done, None))

    def _macro_channels(self, macro: ActionMacro) -> set[str]:
        if self.registry is None:
            return set()
        return {
            atom.channel
            for step in macro.steps
            if (atom := self.registry.atom(step.atom_id)) is not None
        }

    async def _run_macro(self, macro) -> None:
        started = time.monotonic()
        self.logger.info("ACTION_MACRO start macro=%s", macro.id)
        try:
            for step in macro.steps:
                delay = step.at_seconds - (time.monotonic() - started)
                if delay > 0:
                    await asyncio.sleep(delay)
                atom = self.registry.atom(step.atom_id) if self.registry else None
                if atom is None:
                    self.logger.warning("ACTION_STEP unavailable macro=%s atom=%s", macro.id, step.atom_id)
                    continue
                await self._execute_atom(atom, step.hold_seconds, macro.id)
        except asyncio.CancelledError:
            self.logger.info("ACTION_MACRO cancelled macro=%s", macro.id)
            raise
        except Exception:
            self.logger.exception("ACTION_MACRO failed macro=%s", macro.id)

    async def _execute_atom(self, atom: ActionAtom, hold_seconds: float | None,
                            owner_macro_id: str | None = None, explicit: bool = False) -> None:
        if atom.explicit_only and not explicit:
            self.logger.warning("ACTION explicit_only_suppressed atom=%s", atom.id)
            return
        now = time.monotonic()
        if now - self._last_triggered.get(atom.id, 0.0) < atom.cooldown_seconds:
            self.logger.info("ACTION cooldown_suppressed atom=%s", atom.id)
            return
        active = self._active_by_channel.get(atom.channel)
        if active and active.id == atom.id and atom.mode == "toggle":
            timeout = atom.default_hold_seconds if hold_seconds is None else hold_seconds
            if timeout > 0:
                self._schedule_atom_cleanup(atom, timeout)
            self.logger.info("ACTION retained_toggle atom=%s", atom.id)
            return
        if active and active.id != atom.id:
            if active.priority > atom.priority and not active.interruptible:
                self.logger.info("ACTION conflict_suppressed atom=%s active=%s", atom.id, active.id)
                return
            await self._deactivate_atom(active, reason=f"replaced_by={atom.id}")
        for conflict_id in atom.conflicts:
            conflict = next((active_atom for active_atom in self._active_by_channel.values()
                             if active_atom.id == conflict_id), None)
            if conflict:
                await self._deactivate_atom(conflict, reason=f"conflict_with={atom.id}")
        if atom.executor == "hotkey":
            if not self.available(atom.action_id):
                self.logger.warning("ACTION_STEP unavailable atom=%s action=%s", atom.id, atom.action_id)
                return
            await self.trigger(atom.action_id)
        elif atom.executor == "curve":
            if self.trigger_gesture is None:
                self.logger.warning("ACTION_STEP curve unavailable atom=%s", atom.id)
                return
            await self.trigger_gesture(atom.curve_id)
        else:
            self.logger.warning("ACTION_STEP unknown executor atom=%s", atom.id)
            return
        self._last_triggered[atom.id] = now
        self.logger.info("ACTION_STEP macro=%s atom=%s", owner_macro_id or "legacy", atom.id)
        if atom.mode == "toggle":
            self._active_by_channel[atom.channel] = atom
            timeout = atom.default_hold_seconds if hold_seconds is None else hold_seconds
            if timeout > 0:
                self._schedule_atom_cleanup(atom, timeout)

    def _schedule_atom_cleanup(self, atom: ActionAtom, delay_seconds: float) -> None:
        previous = self._atom_cleanup_tasks.pop(atom.id, None)
        if previous and not previous.done():
            previous.cancel()

        async def expire() -> None:
            try:
                await asyncio.sleep(delay_seconds)
                if self._active_by_channel.get(atom.channel) == atom:
                    await self._deactivate_atom(atom, reason="hold_elapsed")
            except asyncio.CancelledError:
                raise
            except Exception:
                self.logger.exception("ACTION cleanup failed atom=%s", atom.id)

        task = asyncio.create_task(expire())
        self._atom_cleanup_tasks[atom.id] = task

    async def _deactivate_atom(self, atom: ActionAtom, reason: str) -> None:
        task = self._atom_cleanup_tasks.pop(atom.id, None)
        if task and task is not asyncio.current_task() and not task.done():
            task.cancel()
        if atom.mode == "toggle" and atom.executor == "hotkey" and self.available(atom.action_id):
            await self.trigger(atom.action_id)
        if self._active_by_channel.get(atom.channel) == atom:
            self._active_by_channel.pop(atom.channel, None)
        self.logger.info("ACTION_CLEANUP atom=%s reason=%s", atom.id, reason)

    def end_turn(self) -> None:
        """Schedule targeted cleanup after the final spoken segment."""
        self._generation += 1
        generation = self._generation
        if self._expiry_task and not self._expiry_task.done():
            self._expiry_task.cancel()
        self._expiry_task = asyncio.create_task(self._expire(generation))

    async def reset_now(self) -> None:
        """Synchronously reset transient actions before a new dialogue turn."""
        self._generation += 1
        if self._expiry_task and not self._expiry_task.done():
            self._expiry_task.cancel()
            try:
                await self._expiry_task
            except asyncio.CancelledError:
                pass
        self._expiry_task = None
        await self._clear_transient_states()

    async def _expire(self, generation: int) -> None:
        try:
            await asyncio.sleep(2.0)
            if generation == self._generation:
                await self._clear_transient_states()
        except asyncio.CancelledError:
            raise
        except Exception:
            self.logger.exception("ACTION turn cleanup failed")

    async def _clear_transient_states(self) -> None:
        # Cancel delayed macro steps first, otherwise a queued step could
        # recreate an expression immediately after the reset.
        current = asyncio.current_task()
        pending_macros = [task for task in self._macro_tasks if task is not current and not task.done()]
        for task in pending_macros:
            task.cancel()
        if pending_macros:
            await asyncio.gather(*pending_macros, return_exceptions=True)
        self._macro_tasks.clear()
        for atom in tuple(self._active_by_channel.values()):
            await self._deactivate_atom(atom, reason="turn_end")
        self._active_by_channel.clear()
        if self.reset_gestures is not None:
            self.reset_gestures()
        if self.reset_expressions is not None:
            await self.reset_expressions()
            self.logger.info("ACTION_CLEANUP expressions=all")
        elif self.available("clear_expressions"):
            await self.trigger("clear_expressions")
            self.logger.info("ACTION_CLEANUP expressions=all")
