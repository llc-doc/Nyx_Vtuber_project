"""Strict in-memory models for portable Motion Deck assets."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import math
import re
from typing import Any, Iterable

from .channels import (
    ALLOWED_EVENT_KINDS,
    ALLOWED_INTERRUPT_POLICIES,
    CANONICAL_CHANNELS,
    clamp_channel,
)

ASSET_ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9._-]{2,63}$")
SCHEMA = "motiondeck-asset-v1"
MAX_DURATION_SECONDS = 120.0
MAX_SAMPLES_PER_TAKE = 120 * 120
MAX_TAKES = 16
MAX_EVENTS = 512


def _clean_strings(values: Iterable[Any], limit: int = 32) -> tuple[str, ...]:
    result: list[str] = []
    for value in values:
        text = str(value).strip()
        if text and text not in result:
            result.append(text)
        if len(result) >= limit:
            break
    return tuple(result)


@dataclass(frozen=True)
class Sample:
    time: float
    values: dict[str, float]

    @classmethod
    def create(cls, time: float, values: dict[str, Any]) -> "Sample":
        timestamp = float(time)
        if not 0.0 <= timestamp <= MAX_DURATION_SECONDS:
            raise ValueError("sample time is outside the supported duration")
        if not isinstance(values, dict) or not values:
            raise ValueError("sample requires at least one channel value")
        normalized: dict[str, float] = {}
        for channel, value in values.items():
            name = str(channel).strip()
            if name not in CANONICAL_CHANNELS:
                raise ValueError(f"unsupported motion channel: {name}")
            normalized[name] = clamp_channel(name, float(value))
        return cls(timestamp, normalized)

    def to_list(self) -> list[Any]:
        return [round(self.time, 6), dict(self.values)]


@dataclass(frozen=True)
class MotionEvent:
    time: float
    kind: str
    target: str
    payload: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def create(
        cls,
        time: float,
        kind: str,
        target: str,
        payload: dict[str, Any] | None = None,
    ) -> "MotionEvent":
        timestamp = float(time)
        event_kind = str(kind).strip()
        event_target = str(target).strip()
        if not 0.0 <= timestamp <= MAX_DURATION_SECONDS:
            raise ValueError("event time is outside the supported duration")
        if event_kind not in ALLOWED_EVENT_KINDS:
            raise ValueError(f"unsupported motion event: {event_kind}")
        if not event_target or len(event_target) > 128:
            raise ValueError("motion event target is missing or too long")
        data = dict(payload or {})
        if any(key in data for key in {"command", "script", "path", "url"}):
            raise ValueError("motion events cannot contain executable or external targets")
        return cls(timestamp, event_kind, event_target, data)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class MotionTake:
    take_id: str
    name: str
    samples: tuple[Sample, ...]
    channels: tuple[str, ...]
    raw: bool = True

    @classmethod
    def create(
        cls,
        take_id: str,
        samples: Iterable[Sample],
        *,
        name: str = "Take",
        channels: Iterable[str] | None = None,
        raw: bool = True,
    ) -> "MotionTake":
        identifier = str(take_id).strip()
        if not ASSET_ID_PATTERN.fullmatch(identifier):
            raise ValueError("take_id must use lowercase portable identifier characters")
        materialized = tuple(samples)
        if not 2 <= len(materialized) <= MAX_SAMPLES_PER_TAKE:
            raise ValueError("a take requires 2 to 14400 samples")
        times = [sample.time for sample in materialized]
        if times[0] != 0.0 or any(right <= left for left, right in zip(times, times[1:])):
            raise ValueError("take samples must start at zero with strictly increasing times")
        if times[-1] > MAX_DURATION_SECONDS:
            raise ValueError("take duration exceeds the supported limit")
        inferred = {
            channel for sample in materialized for channel in sample.values
        }
        declared = set(channels or inferred)
        if not declared or not declared.issubset(CANONICAL_CHANNELS):
            raise ValueError("take declares unsupported or empty channels")
        if inferred - declared:
            raise ValueError("take samples contain undeclared channels")
        return cls(identifier, str(name).strip() or identifier, materialized, tuple(sorted(declared)), bool(raw))

    @property
    def duration(self) -> float:
        return self.samples[-1].time

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.take_id,
            "name": self.name,
            "raw": self.raw,
            "channels": list(self.channels),
            "samples": [sample.to_list() for sample in self.samples],
        }

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> "MotionTake":
        if not isinstance(value, dict):
            raise ValueError("take must be an object")
        samples_raw = value.get("samples")
        if not isinstance(samples_raw, list):
            raise ValueError("take samples must be a list")
        samples: list[Sample] = []
        for item in samples_raw:
            if not isinstance(item, list) or len(item) != 2 or not isinstance(item[1], dict):
                raise ValueError("invalid take sample")
            samples.append(Sample.create(item[0], item[1]))
        return cls.create(
            str(value.get("id", "")),
            samples,
            name=str(value.get("name", "")),
            channels=value.get("channels") if isinstance(value.get("channels"), list) else None,
            raw=bool(value.get("raw", True)),
        )


@dataclass(frozen=True)
class MotionManifest:
    asset_id: str
    name: str
    author: str
    version: str = "1.0.0"
    license: str = "All-Rights-Reserved"
    intents: tuple[str, ...] = ()
    emotions: tuple[str, ...] = ()
    suitable_scenes: tuple[str, ...] = ()
    unsuitable_scenes: tuple[str, ...] = ()
    interrupt_policy: str = "replace"
    cooldown_seconds: float = 0.0
    default_intensity: float = 1.0
    loop: bool = False
    schema: str = SCHEMA
    motion_sha256: str = ""

    @classmethod
    def create(cls, asset_id: str, name: str, author: str, **values: Any) -> "MotionManifest":
        identifier = str(asset_id).strip()
        if not ASSET_ID_PATTERN.fullmatch(identifier):
            raise ValueError("asset_id must use lowercase portable identifier characters")
        display_name = str(name).strip()
        creator = str(author).strip()
        if not display_name or len(display_name) > 96:
            raise ValueError("asset name is missing or too long")
        if not creator or len(creator) > 96:
            raise ValueError("asset author is missing or too long")
        policy = str(values.get("interrupt_policy", "replace")).strip()
        if policy not in ALLOWED_INTERRUPT_POLICIES:
            raise ValueError("unsupported interrupt policy")
        cooldown = float(values.get("cooldown_seconds", 0.0))
        intensity = float(values.get("default_intensity", 1.0))
        if not math.isfinite(cooldown) or not math.isfinite(intensity):
            raise ValueError("manifest numeric values must be finite")
        return cls(
            asset_id=identifier,
            name=display_name,
            author=creator,
            version=str(values.get("version", "1.0.0")).strip() or "1.0.0",
            license=str(values.get("license", "All-Rights-Reserved")).strip(),
            intents=_clean_strings(values.get("intents", ())),
            emotions=_clean_strings(values.get("emotions", ())),
            suitable_scenes=_clean_strings(values.get("suitable_scenes", ())),
            unsuitable_scenes=_clean_strings(values.get("unsuitable_scenes", ())),
            interrupt_policy=policy,
            cooldown_seconds=max(0.0, min(3600.0, cooldown)),
            default_intensity=max(0.0, min(2.0, intensity)),
            loop=bool(values.get("loop", False)),
            schema=str(values.get("schema", SCHEMA)),
            motion_sha256=str(values.get("motion_sha256", "")).strip(),
        )

    def to_dict(self) -> dict[str, Any]:
        result = asdict(self)
        for key in ("intents", "emotions", "suitable_scenes", "unsuitable_scenes"):
            result[key] = list(result[key])
        return result

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> "MotionManifest":
        if not isinstance(value, dict):
            raise ValueError("manifest must be an object")
        if value.get("schema", SCHEMA) != SCHEMA:
            raise ValueError("unsupported Motion Deck asset schema")
        return cls.create(
            str(value.get("asset_id", "")),
            str(value.get("name", "")),
            str(value.get("author", "")),
            **{key: item for key, item in value.items() if key not in {"asset_id", "name", "author"}},
        )


@dataclass(frozen=True)
class MotionAsset:
    manifest: MotionManifest
    takes: tuple[MotionTake, ...]
    published_take_id: str
    events: tuple[MotionEvent, ...] = ()
    neutral: dict[str, float] = field(default_factory=dict)

    @classmethod
    def create(
        cls,
        manifest: MotionManifest,
        takes: Iterable[MotionTake],
        published_take_id: str,
        *,
        events: Iterable[MotionEvent] = (),
        neutral: dict[str, Any] | None = None,
    ) -> "MotionAsset":
        materialized = tuple(takes)
        if not 1 <= len(materialized) <= MAX_TAKES:
            raise ValueError("an asset requires 1 to 16 takes")
        identifiers = [take.take_id for take in materialized]
        if len(identifiers) != len(set(identifiers)):
            raise ValueError("take IDs must be unique")
        selected = str(published_take_id).strip()
        if selected not in identifiers:
            raise ValueError("published take does not exist")
        event_items = tuple(sorted(events, key=lambda item: item.time))
        if len(event_items) > MAX_EVENTS:
            raise ValueError("asset contains too many events")
        duration = next(take.duration for take in materialized if take.take_id == selected)
        if any(event.time > duration for event in event_items):
            raise ValueError("event occurs after the published take")
        neutral_values = {
            str(channel): clamp_channel(str(channel), float(value))
            for channel, value in (neutral or {}).items()
        }
        return cls(manifest, materialized, selected, event_items, neutral_values)

    @property
    def published_take(self) -> MotionTake:
        return next(take for take in self.takes if take.take_id == self.published_take_id)

    @property
    def duration(self) -> float:
        return self.published_take.duration

    def motion_dict(self) -> dict[str, Any]:
        return {
            "schema": SCHEMA,
            "published_take_id": self.published_take_id,
            "neutral": dict(self.neutral),
            "takes": [take.to_dict() for take in self.takes],
            "events": [event.to_dict() for event in self.events],
        }

    @classmethod
    def from_dicts(cls, manifest: dict[str, Any], motion: dict[str, Any]) -> "MotionAsset":
        if not isinstance(motion, dict) or motion.get("schema") != SCHEMA:
            raise ValueError("unsupported motion payload schema")
        takes_raw = motion.get("takes")
        events_raw = motion.get("events", [])
        if not isinstance(takes_raw, list) or not isinstance(events_raw, list):
            raise ValueError("motion takes and events must be lists")
        return cls.create(
            MotionManifest.from_dict(manifest),
            [MotionTake.from_dict(item) for item in takes_raw],
            str(motion.get("published_take_id", "")),
            events=[
                MotionEvent.create(
                    item.get("time", 0.0),
                    item.get("kind", ""),
                    item.get("target", ""),
                    item.get("payload") if isinstance(item.get("payload"), dict) else {},
                )
                for item in events_raw
                if isinstance(item, dict)
            ],
            neutral=motion.get("neutral") if isinstance(motion.get("neutral"), dict) else {},
        )
