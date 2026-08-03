"""Canonical channel and event vocabulary shared by all Motion Deck adapters."""

from __future__ import annotations

import math

CANONICAL_CHANNELS = frozenset(
    {
        "head.yaw",
        "head.pitch",
        "head.roll",
        "body.yaw",
        "body.pitch",
        "body.roll",
        "gaze.x",
        "gaze.y",
        "eye.left",
        "eye.right",
        "eye.blink",
        "face.smile",
        "breath",
        "stage.position_x",
        "stage.position_y",
        "stage.rotation",
        "stage.scale",
    }
)

BIPOLAR_CHANNELS = frozenset(
    channel
    for channel in CANONICAL_CHANNELS
    if channel not in {"eye.left", "eye.right", "eye.blink", "face.smile", "breath"}
)

UNIPOLAR_CHANNELS = CANONICAL_CHANNELS - BIPOLAR_CHANNELS

ALLOWED_EVENT_KINDS = frozenset(
    {
        "expression.activate",
        "expression.deactivate",
        "hotkey.trigger",
        "marker",
    }
)

ALLOWED_INTERRUPT_POLICIES = frozenset(
    {"replace", "queue", "blend_add", "ignore_if_busy", "hold_to_play", "toggle_loop"}
)


def clamp_channel(channel: str, value: float) -> float:
    """Clamp a canonical value to its portable range."""
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("motion channel values must be finite")
    if channel in UNIPOLAR_CHANNELS:
        return max(0.0, min(1.0, number))
    if channel in BIPOLAR_CHANNELS:
        return max(-1.0, min(1.0, number))
    raise ValueError(f"unknown canonical channel: {channel}")
