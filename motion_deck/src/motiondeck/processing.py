"""Non-destructive smoothing and keyframe simplification for recorded takes."""

from __future__ import annotations

import math
from typing import Iterable

from .models import MotionTake, Sample
from .sampling import sample_take


def smooth_take(
    take: MotionTake,
    *,
    response_seconds: float = 0.055,
    take_id: str | None = None,
    name: str | None = None,
) -> MotionTake:
    """Apply a time-aware exponential low-pass filter without modifying the raw take."""
    response = max(0.001, min(1.0, float(response_seconds)))
    previous: dict[str, float] = {}
    previous_time = 0.0
    result: list[Sample] = []
    for index, sample in enumerate(take.samples):
        dt = sample.time - previous_time if index else 0.0
        alpha = 1.0 if index == 0 else 1.0 - math.exp(-dt / response)
        values: dict[str, float] = {}
        for channel in take.channels:
            current = sample.values.get(channel, previous.get(channel, 0.0))
            filtered = current if channel not in previous else previous[channel] + alpha * (current - previous[channel])
            values[channel] = filtered
            previous[channel] = filtered
        result.append(Sample.create(sample.time, values))
        previous_time = sample.time
    return MotionTake.create(
        take_id or f"{take.take_id}.smooth",
        result,
        name=name or f"{take.name} (smoothed)",
        channels=take.channels,
        raw=False,
    )


def _rdp_indices(points: list[tuple[float, float]], tolerance: float) -> set[int]:
    if len(points) <= 2:
        return set(range(len(points)))
    start_x, start_y = points[0]
    end_x, end_y = points[-1]
    dx, dy = end_x - start_x, end_y - start_y
    denominator = math.hypot(dx, dy)
    best_distance = -1.0
    best_index = 0
    for index, (x, y) in enumerate(points[1:-1], start=1):
        if denominator <= 1e-12:
            distance = math.hypot(x - start_x, y - start_y)
        else:
            distance = abs(dy * x - dx * y + end_x * start_y - end_y * start_x) / denominator
        if distance > best_distance:
            best_distance = distance
            best_index = index
    if best_distance <= tolerance:
        return {0, len(points) - 1}
    left = _rdp_indices(points[: best_index + 1], tolerance)
    right = _rdp_indices(points[best_index:], tolerance)
    return left | {best_index + index for index in right}


def simplify_take(
    take: MotionTake,
    *,
    tolerance: float = 0.012,
    locked_times: Iterable[float] = (),
    take_id: str | None = None,
    name: str | None = None,
) -> MotionTake:
    """Reduce samples while preserving extrema and explicitly locked performance beats."""
    threshold = max(0.0001, min(0.25, float(tolerance)))
    times = [sample.time for sample in take.samples]
    keep: set[int] = {0, len(times) - 1}
    for channel in take.channels:
        duration_scale = max(take.duration, 1e-9)
        points = [(sample.time / duration_scale, sample.values.get(channel, 0.0)) for sample in take.samples]
        keep.update(_rdp_indices(points, threshold))
        for index in range(1, len(points) - 1):
            before, current, after = points[index - 1][1], points[index][1], points[index + 1][1]
            if (current > before and current >= after) or (current < before and current <= after):
                keep.add(index)
    for locked in locked_times:
        target = max(0.0, min(take.duration, float(locked)))
        keep.add(min(range(len(times)), key=lambda index: abs(times[index] - target)))
    selected_times = [times[index] for index in sorted(keep)]
    samples = [Sample.create(timestamp, sample_take(take, timestamp)) for timestamp in selected_times]
    return MotionTake.create(
        take_id or f"{take.take_id}.edit",
        samples,
        name=name or f"{take.name} (edited)",
        channels=take.channels,
        raw=False,
    )


def ensure_neutral_ends(
    take: MotionTake,
    neutral: dict[str, float] | None = None,
    *,
    fade_in_seconds: float = 0.12,
    fade_out_seconds: float = 0.18,
    take_id: str | None = None,
) -> MotionTake:
    """Add explicit neutral start/end ramps while preserving the authored core."""
    baseline = {channel: float((neutral or {}).get(channel, 0.0)) for channel in take.channels}
    fade_in = max(0.0, min(2.0, float(fade_in_seconds)))
    fade_out = max(0.0, min(2.0, float(fade_out_seconds)))
    shift = fade_in
    samples = [] if fade_in == 0.0 else [Sample.create(0.0, baseline)]
    samples.extend(Sample.create(sample.time + shift, sample.values) for sample in take.samples)
    end_time = take.duration + shift + fade_out
    if end_time > take.duration + shift:
        samples.append(Sample.create(end_time, baseline))
    return MotionTake.create(
        take_id or f"{take.take_id}.neutral",
        samples,
        name=f"{take.name} (neutral ends)",
        channels=take.channels,
        raw=False,
    )
