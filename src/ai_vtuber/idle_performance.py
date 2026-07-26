"""Local, zero-LLM idle performance planning for an ActionRegistry."""

from __future__ import annotations

from dataclasses import dataclass
import random
from typing import Any

from .action_registry import ActionAtom, ActionRegistry


@dataclass(frozen=True)
class IdlePoolEntry:
    atom_id: str
    weight: float = 1.0


@dataclass(frozen=True)
class IdlePerformanceSettings:
    enabled: bool = True
    idle_after_seconds: float = 6.0
    interval_min_seconds: float = 8.0
    interval_max_seconds: float = 15.0
    expression_chance: float = 0.72
    motion_chance: float = 0.88
    combination_chance: float = 0.58
    amplitude_min: float = 0.85
    amplitude_max: float = 1.35
    hold_min_seconds: float = 1.6
    hold_max_seconds: float = 3.4
    expression_repeats: int = 1
    motion_repeats: int = 1
    recent_window: int = 4
    expressions: tuple[IdlePoolEntry, ...] = ()
    motions: tuple[IdlePoolEntry, ...] = ()

    @classmethod
    def from_mapping(
        cls,
        raw: dict[str, Any] | None,
        *,
        legacy_actions: tuple[str, ...] = (),
        legacy_idle_after: float = 5.0,
        legacy_interval: float = 8.0,
        legacy_recent_window: int = 3,
    ) -> "IdlePerformanceSettings":
        value = raw if isinstance(raw, dict) else {}

        def number(key: str, default: float, low: float, high: float) -> float:
            try:
                parsed = float(value.get(key, default))
            except (TypeError, ValueError):
                parsed = default
            return max(low, min(high, parsed))

        def pool(key: str, fallback: tuple[str, ...] = ()) -> tuple[IdlePoolEntry, ...]:
            items = value.get(key)
            if not isinstance(items, list):
                items = [{"atom": item, "weight": 1.0} for item in fallback]
            result: list[IdlePoolEntry] = []
            seen: set[str] = set()
            for item in items:
                if isinstance(item, str):
                    atom_id, weight = item.strip(), 1.0
                elif isinstance(item, dict):
                    atom_id = str(item.get("atom", "")).strip()
                    try:
                        weight = float(item.get("weight", 1.0))
                    except (TypeError, ValueError):
                        weight = 1.0
                else:
                    continue
                if atom_id and atom_id not in seen and weight > 0:
                    seen.add(atom_id)
                    result.append(IdlePoolEntry(atom_id, max(0.1, min(10.0, weight))))
            return tuple(result)

        interval_min = number(
            "interval_min_seconds", legacy_interval, 1.0, 120.0,
        )
        interval_max = number(
            "interval_max_seconds", max(legacy_interval, interval_min), 1.0, 120.0,
        )
        amplitude_min = number("amplitude_min", 0.85, 0.1, 2.0)
        amplitude_max = number("amplitude_max", 1.35, 0.1, 2.0)
        hold_min = number("hold_min_seconds", 1.6, 0.2, 15.0)
        hold_max = number("hold_max_seconds", 3.4, 0.2, 15.0)
        try:
            recent_window = int(
                value.get("recent_window", legacy_recent_window) or 1
            )
        except (TypeError, ValueError):
            recent_window = legacy_recent_window
        try:
            expression_repeats = int(value.get("expression_repeats", 1) or 1)
        except (TypeError, ValueError):
            expression_repeats = 1
        try:
            motion_repeats = int(value.get("motion_repeats", 1) or 1)
        except (TypeError, ValueError):
            motion_repeats = 1
        return cls(
            enabled=bool(value.get("enabled", True)),
            idle_after_seconds=number(
                "idle_after_seconds", legacy_idle_after, 1.0, 600.0,
            ),
            interval_min_seconds=min(interval_min, interval_max),
            interval_max_seconds=max(interval_min, interval_max),
            expression_chance=number("expression_chance", 0.72, 0.0, 1.0),
            motion_chance=number("motion_chance", 0.88, 0.0, 1.0),
            combination_chance=number("combination_chance", 0.58, 0.0, 1.0),
            amplitude_min=min(amplitude_min, amplitude_max),
            amplitude_max=max(amplitude_min, amplitude_max),
            hold_min_seconds=min(hold_min, hold_max),
            hold_max_seconds=max(hold_min, hold_max),
            expression_repeats=max(1, min(4, expression_repeats)),
            motion_repeats=max(1, min(6, motion_repeats)),
            recent_window=max(1, min(20, recent_window)),
            expressions=pool("expressions", legacy_actions),
            motions=pool("motions"),
        )


@dataclass(frozen=True)
class IdlePerformanceEvent:
    expression: ActionAtom | None
    motion: ActionAtom | None
    motion_scale: float
    expression_hold_seconds: float
    expression_repeats: int
    motion_repeats: int
    next_interval_seconds: float


class IdlePerformancePlanner:
    """Choose varied, bounded idle beats without understanding dialogue."""

    def __init__(
        self,
        settings: IdlePerformanceSettings,
        *,
        random_source: random.Random | None = None,
    ) -> None:
        self.settings = settings
        self.random = random_source or random.Random()
        self._recent_expressions: list[str] = []
        self._recent_motions: list[str] = []

    def reset_recent(self) -> None:
        self._recent_expressions.clear()
        self._recent_motions.clear()

    def next_interval(self) -> float:
        return self.random.uniform(
            self.settings.interval_min_seconds,
            self.settings.interval_max_seconds,
        )

    def _available(
        self,
        entries: tuple[IdlePoolEntry, ...],
        registry: ActionRegistry,
        *,
        executor: str,
    ) -> list[tuple[ActionAtom, float]]:
        result: list[tuple[ActionAtom, float]] = []
        for entry in entries:
            atom = registry.atom(entry.atom_id)
            if (
                atom is not None
                and atom.executor == executor
                and not atom.explicit_only
            ):
                result.append((atom, entry.weight))
        return result

    def _choose(
        self,
        candidates: list[tuple[ActionAtom, float]],
        recent: list[str],
    ) -> ActionAtom | None:
        if not candidates:
            return None
        filtered = [item for item in candidates if item[0].id not in recent]
        if not filtered:
            recent.clear()
            filtered = candidates
        chosen = self.random.choices(
            [item[0] for item in filtered],
            weights=[item[1] for item in filtered],
            k=1,
        )[0]
        recent.append(chosen.id)
        del recent[:-self.settings.recent_window]
        return chosen

    def choose(self, registry: ActionRegistry) -> IdlePerformanceEvent | None:
        expressions = self._available(
            self.settings.expressions, registry, executor="hotkey",
        )
        motions = self._available(
            self.settings.motions, registry, executor="curve",
        )
        if not expressions and not motions:
            return None

        want_expression = bool(expressions) and (
            self.random.random() < self.settings.expression_chance
        )
        want_motion = bool(motions) and (
            self.random.random() < self.settings.motion_chance
        )
        if want_expression and want_motion and (
            self.random.random() >= self.settings.combination_chance
        ):
            if self.random.random() < 0.5:
                want_expression = False
            else:
                want_motion = False
        if not want_expression and not want_motion:
            if expressions and motions:
                total = self.settings.expression_chance + self.settings.motion_chance
                want_expression = self.random.random() < (
                    self.settings.expression_chance / max(0.01, total)
                )
                want_motion = not want_expression
            else:
                want_expression, want_motion = bool(expressions), bool(motions)

        expression = self._choose(
            expressions, self._recent_expressions,
        ) if want_expression else None
        motion = self._choose(
            motions, self._recent_motions,
        ) if want_motion else None
        return IdlePerformanceEvent(
            expression=expression,
            motion=motion,
            motion_scale=self.random.uniform(
                self.settings.amplitude_min, self.settings.amplitude_max,
            ),
            expression_hold_seconds=self.random.uniform(
                self.settings.hold_min_seconds, self.settings.hold_max_seconds,
            ),
            expression_repeats=self.settings.expression_repeats,
            motion_repeats=self.settings.motion_repeats,
            next_interval_seconds=self.next_interval(),
        )
