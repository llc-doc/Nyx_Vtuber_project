import asyncio
import random

from ai_vtuber.action_registry import ActionAtom, ActionRegistry
from ai_vtuber.idle_performance import (
    IdlePerformanceEvent,
    IdlePerformancePlanner,
    IdlePerformanceSettings,
    IdlePoolEntry,
)
from ai_vtuber.pipeline import VtuberPipeline


def _registry() -> ActionRegistry:
    atoms = {
        "smile_a": ActionAtom(
            "smile_a", "expression_hotkey", "hotkey", "face", "toggle",
            action_id="smile_a", verified=True,
        ),
        "smile_b": ActionAtom(
            "smile_b", "expression_hotkey", "hotkey", "face", "toggle",
            action_id="smile_b", verified=True,
        ),
        "move_a": ActionAtom(
            "move_a", "parameter_curve", "curve", "head", "oneshot",
            curve_id="move_a", duration_seconds=0.05, verified=True,
        ),
        "move_b": ActionAtom(
            "move_b", "parameter_curve", "curve", "body", "oneshot",
            curve_id="move_b", duration_seconds=0.05, verified=True,
        ),
    }
    registry = ActionRegistry(atoms=atoms, require_verified=True)
    registry._rebuild_enabled_sets()
    return registry


def test_idle_planner_combines_expression_and_motion_with_varied_scale():
    settings = IdlePerformanceSettings(
        expression_chance=1.0,
        motion_chance=1.0,
        combination_chance=1.0,
        amplitude_min=1.25,
        amplitude_max=1.25,
        hold_min_seconds=2.0,
        hold_max_seconds=2.0,
        expression_repeats=2,
        motion_repeats=3,
        interval_min_seconds=9.0,
        interval_max_seconds=9.0,
        recent_window=1,
        expressions=(IdlePoolEntry("smile_a"), IdlePoolEntry("smile_b")),
        motions=(IdlePoolEntry("move_a"), IdlePoolEntry("move_b")),
    )
    planner = IdlePerformancePlanner(
        settings, random_source=random.Random(4),
    )
    first = planner.choose(_registry())
    second = planner.choose(_registry())

    assert first is not None and second is not None
    assert first.expression is not None and first.motion is not None
    assert first.motion_scale == 1.25
    assert first.expression_hold_seconds == 2.0
    assert first.expression_repeats == 2
    assert first.motion_repeats == 3
    assert first.next_interval_seconds == 9.0
    assert second.expression.id != first.expression.id
    assert second.motion.id != first.motion.id


def test_idle_settings_clamp_ranges_and_keep_legacy_pool():
    settings = IdlePerformanceSettings.from_mapping(
        {
            "interval_min_seconds": 30,
            "interval_max_seconds": 10,
            "amplitude_min": 1.8,
            "amplitude_max": 0.4,
            "expression_chance": 5,
            "expression_repeats": 99,
            "motion_repeats": 0,
        },
        legacy_actions=("smile_a",),
    )
    assert settings.interval_min_seconds == 10
    assert settings.interval_max_seconds == 30
    assert settings.amplitude_min == 0.4
    assert settings.amplitude_max == 1.8
    assert settings.expression_chance == 1.0
    assert settings.expression_repeats == 4
    assert settings.motion_repeats == 1
    assert settings.expressions == (IdlePoolEntry("smile_a"),)


def test_pipeline_idle_event_runs_expression_and_scaled_motion(tmp_path):
    class FakeVTS:
        def __init__(self):
            self.actions = []
            self.gestures = []
            self.active = set()
            self.resets = 0

        async def reset_model_expressions(self):
            self.resets += 1
            self.active.clear()

        async def trigger_action(self, action):
            self.actions.append(action)
            if action in self.active:
                self.active.remove(action)
            else:
                self.active.add(action)

        async def trigger_gesture(self, curve, scale=1.0):
            self.gestures.append((curve, scale))

        def is_action_active(self, action):
            return action in self.active

    async def scenario():
        fake = FakeVTS()
        pipeline = VtuberPipeline(
            None, None, None, fake, None, tmp_path,
            idle_performance={"enabled": True},
            action_registry=_registry(),
        )
        event = IdlePerformanceEvent(
            expression=_registry().atoms["smile_a"],
            motion=_registry().atoms["move_a"],
            motion_scale=1.4,
            expression_hold_seconds=0.2,
            expression_repeats=2,
            motion_repeats=3,
            next_interval_seconds=10.0,
        )
        await pipeline._run_idle_event(event, 20.0)
        assert fake.resets == 2
        assert fake.actions == ["smile_a", "smile_a", "smile_a", "smile_a"]
        assert fake.gestures == [
            ("move_a", 1.4), ("move_a", 1.4), ("move_a", 1.4),
        ]
        await pipeline._cancel_idle_cleanups()

    asyncio.run(scenario())
