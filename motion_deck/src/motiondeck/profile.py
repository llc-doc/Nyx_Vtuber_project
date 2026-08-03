"""Per-model mapping from portable channels and semantic events to VTS inputs."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field, replace
import json
import math
from pathlib import Path
from typing import Any

from .channels import CANONICAL_CHANNELS, clamp_channel

PROFILE_SCHEMA = "motiondeck-profile-v1"

NYX_INPUT_NAMES = {
    "head.yaw": "AIHeadX",
    "head.pitch": "AIHeadY",
    "head.roll": "AIHeadZ",
    "body.yaw": "AIBodyX",
    "body.pitch": "AIBodyY",
    "body.roll": "AIBodyZ",
    "gaze.x": "EyeRightX",
    "gaze.y": "EyeRightY",
    "eye.left": "EyeOpenLeft",
    "eye.right": "EyeOpenRight",
    "face.smile": "MouthSmile",
    "breath": "AIBreath",
}


@dataclass(frozen=True)
class ChannelBinding:
    input: str
    scale: float = 1.0
    invert: bool = False
    offset: float = 0.0
    minimum: float = -1.0
    maximum: float = 1.0
    weight: float = 1.0
    fade_in_ms: int = 120
    fade_out_ms: int = 180

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> "ChannelBinding":
        if not isinstance(value, dict):
            raise ValueError("channel binding must be an object")
        input_name = str(value.get("input", "")).strip()
        if not input_name or len(input_name) > 64:
            raise ValueError("channel binding input is missing or too long")
        clamp = value.get("clamp", [-1.0, 1.0])
        if not isinstance(clamp, list) or len(clamp) != 2:
            raise ValueError("channel clamp must contain minimum and maximum")
        low, high = float(clamp[0]), float(clamp[1])
        if low >= high:
            raise ValueError("channel clamp minimum must be below maximum")
        scale = float(value.get("scale", 1.0))
        offset = float(value.get("offset", 0.0))
        weight = float(value.get("weight", 1.0))
        if not all(math.isfinite(item) for item in (low, high, scale, offset, weight)):
            raise ValueError("channel binding numeric values must be finite")
        return cls(
            input=input_name,
            scale=scale,
            invert=bool(value.get("invert", False)),
            offset=offset,
            minimum=low,
            maximum=high,
            weight=max(0.0, min(1.0, weight)),
            fade_in_ms=max(0, min(5000, int(value.get("fade_in_ms", 120)))),
            fade_out_ms=max(0, min(5000, int(value.get("fade_out_ms", 180)))),
        )

    def map_value(self, channel: str, value: float) -> float:
        portable = clamp_channel(channel, value)
        mapped = portable * (-self.scale if self.invert else self.scale) + self.offset
        return max(self.minimum, min(self.maximum, mapped))

    def to_dict(self) -> dict[str, Any]:
        return {
            "input": self.input,
            "scale": self.scale,
            "invert": self.invert,
            "offset": self.offset,
            "clamp": [self.minimum, self.maximum],
            "weight": self.weight,
            "fade_in_ms": self.fade_in_ms,
            "fade_out_ms": self.fade_out_ms,
        }


@dataclass(frozen=True)
class EventBinding:
    kind: str
    target: str

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> "EventBinding":
        if not isinstance(value, dict):
            raise ValueError("event binding must be an object")
        kind = str(value.get("kind", "")).strip()
        target = str(value.get("target", "")).strip()
        if kind not in {"vts_hotkey", "vts_expression"} or not target:
            raise ValueError("event binding is unsupported or missing its target")
        return cls(kind, target)


@dataclass(frozen=True)
class ModelProfile:
    model_id: str
    name: str
    mode: str
    channels: dict[str, ChannelBinding]
    events: dict[str, EventBinding] = field(default_factory=dict)
    schema: str = PROFILE_SCHEMA

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> "ModelProfile":
        if not isinstance(value, dict) or value.get("schema") != PROFILE_SCHEMA:
            raise ValueError("unsupported Motion Deck model profile")
        mode = str(value.get("mode", "isolated")).strip()
        if mode not in {"quick", "isolated"}:
            raise ValueError("profile mode must be quick or isolated")
        channels_raw = value.get("channels")
        events_raw = value.get("events", {})
        if not isinstance(channels_raw, dict) or not isinstance(events_raw, dict):
            raise ValueError("profile channels and events must be objects")
        channels: dict[str, ChannelBinding] = {}
        for channel, binding in channels_raw.items():
            name = str(channel).strip()
            if name not in CANONICAL_CHANNELS:
                raise ValueError(f"unsupported profile channel: {name}")
            channels[name] = ChannelBinding.from_dict(binding)
        if not channels:
            raise ValueError("profile must map at least one channel")
        return cls(
            model_id=str(value.get("model_id", "")).strip(),
            name=str(value.get("name", "")).strip() or "Unnamed model",
            mode=mode,
            channels=channels,
            events={str(key): EventBinding.from_dict(item) for key, item in events_raw.items()},
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "model_id": self.model_id,
            "name": self.name,
            "mode": self.mode,
            "channels": {channel: binding.to_dict() for channel, binding in self.channels.items()},
            "events": {key: asdict(binding) for key, binding in self.events.items()},
        }

    def map_values(self, values: dict[str, float]) -> dict[str, tuple[float, float]]:
        result: dict[str, tuple[float, float]] = {}
        for channel, value in values.items():
            binding = self.channels.get(channel)
            if binding is not None:
                result[binding.input] = (binding.map_value(channel, value), binding.weight)
        return result

    @classmethod
    def load(cls, path: str | Path) -> "ModelProfile":
        return cls.from_dict(json.loads(Path(path).read_text(encoding="utf-8")))

    def save(self, path: str | Path) -> Path:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(self.to_dict(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return target


def quick_profile(model_id: str = "", name: str = "Standard VTS inputs") -> ModelProfile:
    """Create a no-custom-parameter profile for standard VTS input names."""
    bindings = {
        "head.yaw": ChannelBinding("FaceAngleX", scale=30.0, minimum=-30.0, maximum=30.0),
        "head.pitch": ChannelBinding("FaceAngleY", scale=30.0, minimum=-30.0, maximum=30.0),
        "head.roll": ChannelBinding("FaceAngleZ", scale=30.0, minimum=-30.0, maximum=30.0),
        "body.yaw": ChannelBinding("BodyAngleX", scale=10.0, minimum=-10.0, maximum=10.0),
        "body.pitch": ChannelBinding("BodyAngleY", scale=10.0, minimum=-10.0, maximum=10.0),
        "body.roll": ChannelBinding("BodyAngleZ", scale=10.0, minimum=-10.0, maximum=10.0),
        "gaze.x": ChannelBinding("EyeRightX", minimum=-1.0, maximum=1.0),
        "gaze.y": ChannelBinding("EyeRightY", minimum=-1.0, maximum=1.0),
        "eye.left": ChannelBinding("EyeOpenLeft", minimum=0.0, maximum=1.0),
        "eye.right": ChannelBinding("EyeOpenRight", minimum=0.0, maximum=1.0),
        "face.smile": ChannelBinding("MouthSmile", minimum=0.0, maximum=1.0),
    }
    return ModelProfile(model_id, name, "quick", bindings)


def isolated_profile(model_id: str = "", name: str = "Nyx-compatible isolated inputs") -> ModelProfile:
    """Reuse Nyx's existing normalized inputs so a model needs one VTS mapping."""
    bindings = {
        channel: ChannelBinding(
            input_name,
            minimum=0.0 if channel in {"eye.left", "eye.right", "eye.blink", "face.smile", "breath"} else -1.0,
            maximum=1.0,
        )
        for channel, input_name in NYX_INPUT_NAMES.items()
    }
    return ModelProfile(model_id, name, "isolated", bindings)


def migrate_legacy_md_profile(profile: ModelProfile) -> ModelProfile | None:
    """Convert the 0.1 MD* input namespace while preserving user calibration."""
    if profile.mode != "isolated" or not any(
        binding.input.startswith("MD") for binding in profile.channels.values()
    ):
        return None
    channels: dict[str, ChannelBinding] = {}
    for channel, binding in profile.channels.items():
        if binding.input.startswith("MD"):
            replacement = NYX_INPUT_NAMES.get(channel)
            if replacement is None:
                # Nyx has no separate aggregate blink input. Left/right eye
                # tracks remain available and preserve the same capability.
                continue
            binding = replace(binding, input=replacement)
        channels[channel] = binding
    return replace(profile, name="Nyx-compatible shared inputs", channels=channels)
