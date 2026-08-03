"""Deterministic interpolation and take composition."""

from __future__ import annotations

from bisect import bisect_right
from collections.abc import Iterable

from .channels import clamp_channel
from .models import MotionTake, Sample


def sample_take(take: MotionTake, timestamp: float) -> dict[str, float]:
    """Linearly sample every declared channel, holding missing values."""
    time = max(0.0, min(take.duration, float(timestamp)))
    samples = take.samples
    times = [sample.time for sample in samples]
    right_index = bisect_right(times, time)
    if right_index <= 0:
        return dict(samples[0].values)
    if right_index >= len(samples):
        return dict(samples[-1].values)
    left = samples[right_index - 1]
    right = samples[right_index]
    span = right.time - left.time
    ratio = 0.0 if span <= 0 else (time - left.time) / span
    values: dict[str, float] = {}
    for channel in take.channels:
        start = left.values.get(channel)
        if start is None:
            start = next(
                (sample.values[channel] for sample in reversed(samples[:right_index]) if channel in sample.values),
                0.0,
            )
        end = right.values.get(channel, start)
        values[channel] = clamp_channel(channel, start + (end - start) * ratio)
    return values


def overdub_take(
    base: MotionTake,
    overlay: MotionTake,
    channels: Iterable[str],
    *,
    take_id: str,
    name: str = "Overdub",
) -> MotionTake:
    """Replace selected channels with an overlay while retaining all other tracks."""
    owned = set(channels)
    if not owned or not owned.issubset(set(overlay.channels)):
        raise ValueError("overdub channels must be present in the overlay take")
    duration = max(base.duration, overlay.duration)
    timeline = sorted(
        {
            min(duration, sample.time)
            for sample in (*base.samples, *overlay.samples)
            if sample.time <= duration
        }
        | {0.0, duration}
    )
    samples: list[Sample] = []
    for timestamp in timeline:
        values = sample_take(base, min(timestamp, base.duration))
        overlay_values = sample_take(overlay, min(timestamp, overlay.duration))
        for channel in owned:
            values[channel] = overlay_values[channel]
        samples.append(Sample.create(timestamp, values))
    return MotionTake.create(
        take_id,
        samples,
        name=name,
        channels=set(base.channels) | owned,
        raw=True,
    )
