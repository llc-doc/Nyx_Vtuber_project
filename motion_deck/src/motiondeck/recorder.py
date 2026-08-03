"""Monotonic manual recorder with channel-scoped overdub support."""

from __future__ import annotations

import time
from typing import Callable, Iterable

from .channels import CANONICAL_CHANNELS
from .models import MAX_DURATION_SECONDS, MotionTake, Sample


class MotionRecorder:
    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self.clock = clock
        self._started_at: float | None = None
        self._channels: tuple[str, ...] = ()
        self._samples: list[Sample] = []
        self._last_values: dict[str, float] = {}

    @property
    def recording(self) -> bool:
        return self._started_at is not None

    @property
    def elapsed(self) -> float:
        return 0.0 if self._started_at is None else max(0.0, self.clock() - self._started_at)

    def start(self, channels: Iterable[str], initial: dict[str, float] | None = None) -> None:
        if self.recording:
            raise RuntimeError("a take is already being recorded")
        selected = tuple(dict.fromkeys(str(channel).strip() for channel in channels))
        if not selected or not set(selected).issubset(CANONICAL_CHANNELS):
            raise ValueError("recording channels are empty or unsupported")
        self._channels = selected
        self._samples = []
        self._last_values = {
            channel: float((initial or {}).get(channel, 0.0)) for channel in selected
        }
        self._started_at = self.clock()
        self.capture(self._last_values, timestamp=0.0)

    def capture(self, values: dict[str, float], *, timestamp: float | None = None) -> Sample:
        if self._started_at is None:
            raise RuntimeError("recording has not started")
        elapsed = self.elapsed if timestamp is None else float(timestamp)
        elapsed = max(0.0, min(MAX_DURATION_SECONDS, elapsed))
        if self._samples and elapsed <= self._samples[-1].time:
            if abs(elapsed - self._samples[-1].time) < 1e-9:
                elapsed = self._samples[-1].time + 1e-6
            else:
                raise ValueError("recorded sample times must increase")
        for channel, value in values.items():
            if channel in self._channels:
                self._last_values[channel] = float(value)
        sample = Sample.create(elapsed, dict(self._last_values))
        self._samples.append(sample)
        return sample

    def stop(self, take_id: str, *, name: str = "Take") -> MotionTake:
        if self._started_at is None:
            raise RuntimeError("recording has not started")
        if len(self._samples) == 1:
            self.capture(self._last_values, timestamp=max(1 / 60, self.elapsed))
        result = MotionTake.create(
            take_id,
            self._samples,
            name=name,
            channels=self._channels,
            raw=True,
        )
        self.cancel()
        return result

    def cancel(self) -> None:
        self._started_at = None
        self._channels = ()
        self._samples = []
        self._last_values = {}
