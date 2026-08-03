from __future__ import annotations

import pytest

from motiondeck.models import MotionTake, Sample
from motiondeck.processing import ensure_neutral_ends, simplify_take, smooth_take
from motiondeck.recorder import MotionRecorder
from motiondeck.sampling import overdub_take, sample_take


def take(identifier, channel, values):
    return MotionTake.create(identifier, [Sample.create(t, {channel: v}) for t, v in values])


def test_recorder_uses_monotonic_relative_time():
    ticks = iter([10.0, 10.1, 10.2])
    recorder = MotionRecorder(lambda: next(ticks))
    recorder.start(["head.yaw"])
    recorder.capture({"head.yaw": 0.5})
    result = recorder.stop("take001")
    assert result.samples[0].time == 0
    assert result.samples[1].time == pytest.approx(0.1)


def test_overdub_keeps_untouched_channels():
    base = MotionTake.create("base", [
        Sample.create(0, {"head.yaw": 0, "body.yaw": 0.2}),
        Sample.create(1, {"head.yaw": 1, "body.yaw": 0.6}),
    ])
    overlay = take("over", "head.yaw", [(0, -1), (1, 0)])
    mixed = overdub_take(base, overlay, ["head.yaw"], take_id="mixed")
    halfway = sample_take(mixed, 0.5)
    assert halfway["head.yaw"] == pytest.approx(-0.5)
    assert halfway["body.yaw"] == pytest.approx(0.4)


def test_processing_preserves_raw_extrema_and_locked_beat():
    raw = take("raw", "head.pitch", [(0, 0), (0.2, 0.2), (0.4, 1), (0.6, 0.2), (1, 0)])
    smooth = smooth_take(raw, take_id="smooth")
    edited = simplify_take(raw, tolerance=0.2, locked_times=[0.2], take_id="edited")
    assert raw.samples[2].values["head.pitch"] == 1
    assert smooth is not raw
    kept = [sample.time for sample in edited.samples]
    assert 0.0 in kept and 0.2 in kept and 0.4 in kept and 1.0 in kept
    neutral = ensure_neutral_ends(raw, take_id="neutral")
    assert neutral.samples[0].values["head.pitch"] == 0
    assert neutral.samples[-1].values["head.pitch"] == 0
