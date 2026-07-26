"""Model-scoped semantic action/motion registry and deterministic resolver.

The registry intentionally does not inspect Chinese chat text.  The LLM emits
small, validated emotion/intent and visible-motion coordinates next to the
phrase it is speaking; this module maps them to pre-authored, model-specific
action steps.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
import json
import logging
from pathlib import Path
from typing import Any, Iterable


EMOTION_IDS = frozenset({
    "neutral", "warm", "happy", "excited", "shy", "playful", "surprised",
    "confused", "curious", "embarrassed", "annoyed", "angry", "sad", "tired",
})
INTENT_IDS = frozenset({
    "greet", "farewell", "thank", "accept", "deny", "agree", "disagree",
    "refuse", "apologize", "comfort", "encourage", "tease", "complain",
    "question", "explain", "celebrate", "react",
})
INTENSITY_IDS = frozenset({"low", "medium", "high"})
STYLE_IDS = frozenset({"gentle", "tsundere", "dramatic", "deadpan", "cute", "serious"})
STYLE_DEFAULT_EMOTIONS = {
    "gentle": "warm",
    "tsundere": "shy",
    "dramatic": "excited",
    "deadpan": "neutral",
    "cute": "happy",
    "serious": "neutral",
}
MOTION_IDS = frozenset({
    "nod", "shake_head", "tilt_left", "tilt_right", "look_away", "look_down",
    "lean_forward", "recoil", "bounce", "sigh_drop",
})


@dataclass(frozen=True)
class PerformanceIntent:
    """A bounded semantic action request emitted inline by the LLM."""

    emotion: str
    intent: str
    intensity: str
    style: str | None = None

    @property
    def key(self) -> str:
        parts = (self.emotion, self.intent, self.intensity)
        return ".".join((*parts, self.style)) if self.style else ".".join(parts)

    @classmethod
    def parse(cls, value: str) -> "PerformanceIntent | None":
        parts = tuple(part.strip().casefold() for part in str(value or "").split("."))
        if len(parts) not in (3, 4) or any(not part for part in parts):
            return None
        emotion, intent, intensity = parts[:3]
        style = parts[3] if len(parts) == 4 else None
        if len(parts) == 3 and emotion in STYLE_DEFAULT_EMOTIONS:
            style = emotion
            emotion = STYLE_DEFAULT_EMOTIONS[style]
        if emotion not in EMOTION_IDS or intent not in INTENT_IDS or intensity not in INTENSITY_IDS:
            return None
        if style is not None and style not in STYLE_IDS:
            return None
        return cls(emotion, intent, intensity, style)


@dataclass(frozen=True)
class PhysicalMotion:
    """A bounded visible motion request emitted inline by the LLM."""

    motion: str
    intensity: str

    @property
    def key(self) -> str:
        return f"{self.motion}.{self.intensity}"

    @classmethod
    def parse(cls, value: str) -> "PhysicalMotion | None":
        parts = tuple(part.strip().casefold() for part in str(value or "").split("."))
        if len(parts) != 2 or any(not part for part in parts):
            return None
        motion, intensity = parts
        if motion not in MOTION_IDS or intensity not in INTENSITY_IDS:
            return None
        return cls(motion, intensity)


@dataclass(frozen=True)
class ActionAtom:
    id: str
    type: str
    executor: str
    channel: str
    mode: str
    display_name: str = ""
    action_id: str = ""
    curve_id: str = ""
    expression_file: str = ""
    fade_seconds: float = 0.25
    repeat_count: int = 1
    duration_seconds: float = 0.0
    default_hold_seconds: float = 0.0
    priority: int = 0
    cooldown_seconds: float = 0.0
    interruptible: bool = True
    explicit_only: bool = False
    conflicts: tuple[str, ...] = ()
    requires: tuple[str, ...] = ()
    verified: bool = False
    enabled: bool = True


@dataclass(frozen=True)
class MacroStep:
    atom_id: str
    at_seconds: float = 0.0
    hold_seconds: float | None = None


@dataclass(frozen=True)
class ActionMacro:
    id: str
    semantic: PerformanceIntent
    steps: tuple[MacroStep, ...]
    priority: int = 50
    interruptible: bool = True
    cooldown_seconds: float = 0.0
    fallbacks: tuple[str, ...] = ()
    verified: bool = False
    enabled: bool = True


@dataclass(frozen=True)
class ResolvedMacro:
    macro: ActionMacro
    resolution: str


@dataclass(frozen=True)
class CompositionLayer:
    """Reusable semantic layer made from already-verified action atoms."""

    steps: tuple[MacroStep, ...] = ()
    priority: int = 40
    cooldown_seconds: float = 1.5
    hold_scale: float = 1.0


@dataclass
class ActionRegistry:
    """Validated action assets for exactly one Live2D model."""

    atoms: dict[str, ActionAtom] = field(default_factory=dict)
    macros: dict[str, ActionMacro] = field(default_factory=dict)
    curves: dict[str, dict[str, Any]] = field(default_factory=dict)
    composition_layers: dict[str, dict[str, CompositionLayer]] = field(default_factory=dict)
    require_verified: bool = False
    logger: logging.Logger = field(default_factory=lambda: logging.getLogger("ai_vtuber"))
    _enabled_atoms: set[str] = field(default_factory=set, init=False)
    _enabled_macros: set[str] = field(default_factory=set, init=False)

    @classmethod
    def empty(cls, logger: logging.Logger | None = None) -> "ActionRegistry":
        return cls(logger=logger or logging.getLogger("ai_vtuber"))

    @classmethod
    def load(cls, model_settings: dict[str, Any], settings_dir: str | Path,
             logger: logging.Logger | None = None) -> "ActionRegistry":
        """Load registry files referenced by the active model configuration.

        Per-file errors leave the registry usable but empty; chat and TTS must
        continue even if an optional action asset is malformed.
        """
        log = logger or logging.getLogger("ai_vtuber")
        config = model_settings.get("action_registry", {})
        if not isinstance(config, dict):
            log.warning("ACTION_REGISTRY invalid model configuration; actions disabled")
            return cls.empty(log)
        base = Path(settings_dir)

        def read_json(relative: object, label: str) -> dict[str, Any]:
            if not relative:
                return {}
            path = Path(str(relative))
            if not path.is_absolute():
                path = base / path
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                log.warning("ACTION_REGISTRY %s unavailable path=%s error=%s", label, path, exc)
                return {}
            if not isinstance(raw, dict):
                log.warning("ACTION_REGISTRY %s must contain a JSON object path=%s", label, path)
                return {}
            return raw

        atoms_raw = read_json(config.get("atoms_file"), "atoms")
        macros_raw = read_json(config.get("macros_file"), "macros")
        curves_raw = read_json(config.get("curves_file"), "curves")
        composition_raw = read_json(config.get("composition_file"), "composition")
        expression_tuning_raw = read_json(
            config.get("expression_tuning_file"), "expression tuning",
        )
        acceptance_raw = read_json(config.get("acceptance_file"), "visual acceptance")
        accepted_atoms = {
            str(value) for value in acceptance_raw.get("accepted_atom_ids", ())
        }
        accepted_macros = {
            str(value) for value in acceptance_raw.get("accepted_macro_ids", ())
        }
        atoms = cls._parse_atoms(atoms_raw.get("atoms", ()), log)
        tuning_profiles = expression_tuning_raw.get("expressions", {})
        if isinstance(tuning_profiles, dict):
            atoms = {
                atom_id: replace(
                    atom,
                    expression_file=str(
                        tuning_profiles.get(atom_id, {}).get("file", "")
                    ),
                    fade_seconds=max(
                        0.0,
                        min(
                            2.0,
                            float(
                                tuning_profiles.get(atom_id, {}).get(
                                    "fade_seconds", 0.25,
                                )
                            ),
                        ),
                    ),
                    repeat_count=max(
                        1,
                        min(
                            6,
                            int(
                                tuning_profiles.get(atom_id, {}).get(
                                    "repeat_count", 1,
                                )
                            ),
                        ),
                    ),
                )
                if isinstance(tuning_profiles.get(atom_id), dict)
                else atom
                for atom_id, atom in atoms.items()
            }
        macros = cls._parse_macros(macros_raw.get("macros", ()), log)
        # Visual acceptance is the authoritative production gate.  Keep the
        # raw asset values conservative for tuning, then promote only IDs that
        # the operator explicitly accepted in the model-scoped manifest.
        atoms = {
            atom_id: replace(atom, verified=True) if atom_id in accepted_atoms else atom
            for atom_id, atom in atoms.items()
        }
        macros = {
            macro_id: replace(macro, verified=True) if macro_id in accepted_macros else macro
            for macro_id, macro in macros.items()
        }
        registry = cls(
            atoms=atoms,
            macros=macros,
            curves=cls._parse_curves(curves_raw.get("curves", ()), log),
            composition_layers=cls._parse_composition(composition_raw, log),
            require_verified=bool(config.get("require_verified", False)),
            logger=log,
        )
        registry._rebuild_enabled_sets()
        return registry

    @staticmethod
    def _parse_composition(raw: dict[str, Any], log: logging.Logger) -> dict[str, dict[str, CompositionLayer]]:
        """Parse reusable emotion/intent/style/intensity/motion layers.

        Layers reference atom IDs only; they never create a new VTS action.
        This keeps composition bounded by the verified atom registry.
        """
        result: dict[str, dict[str, CompositionLayer]] = {}
        if not isinstance(raw, dict):
            return result
        for layer_name in ("emotion", "intent", "style", "intensity", "motion"):
            layer_items = raw.get(f"{layer_name}_layers", {})
            if not isinstance(layer_items, dict):
                log.warning("ACTION_REGISTRY %s_layers must be an object", layer_name)
                continue
            parsed: dict[str, CompositionLayer] = {}
            for key, value in layer_items.items():
                if not isinstance(value, dict):
                    continue
                try:
                    steps = tuple(sorted((
                        MacroStep(
                            atom_id=str(step["atom"]).strip(),
                            at_seconds=max(0.0, float(step.get("at_seconds", 0.0))),
                            hold_seconds=(max(0.0, float(step["hold_seconds"])) if "hold_seconds" in step else None),
                        )
                        for step in value.get("steps", ())
                        if isinstance(step, dict) and str(step.get("atom", "")).strip()
                    ), key=lambda item: item.at_seconds))
                    parsed[str(key).casefold()] = CompositionLayer(
                        steps=steps,
                        priority=int(value.get("priority", 40)),
                        cooldown_seconds=max(0.0, float(value.get("cooldown_seconds", 1.5))),
                        hold_scale=max(0.1, float(value.get("hold_scale", 1.0))),
                    )
                except (TypeError, ValueError, KeyError) as exc:
                    log.warning("ACTION_REGISTRY invalid composition layer=%s.%s error=%s", layer_name, key, exc)
            result[layer_name] = parsed
        return result

    @staticmethod
    def _parse_atoms(items: object, log: logging.Logger) -> dict[str, ActionAtom]:
        result: dict[str, ActionAtom] = {}
        if not isinstance(items, list):
            log.warning("ACTION_REGISTRY atoms must be a list")
            return result
        for raw in items:
            if not isinstance(raw, dict):
                continue
            try:
                atom_id = str(raw["id"]).strip()
                executor = str(raw["executor"]).strip().casefold()
                action_id = str(raw.get("action_id", "")).strip()
                curve_id = str(raw.get("curve_id", "")).strip()
                if not atom_id or executor not in {"hotkey", "curve"}:
                    raise ValueError("missing id or unsupported executor")
                if executor == "hotkey" and not action_id:
                    raise ValueError("hotkey atom missing action_id")
                if executor == "curve" and not curve_id:
                    raise ValueError("curve atom missing curve_id")
                result[atom_id] = ActionAtom(
                    id=atom_id,
                    display_name=str(raw.get("display_name", atom_id)).strip() or atom_id,
                    type=str(raw.get("type", "expression_hotkey")),
                    executor=executor,
                    channel=str(raw.get("channel", "default")).strip() or "default",
                    mode=str(raw.get("mode", "oneshot")).strip().casefold(),
                    action_id=action_id,
                    curve_id=curve_id,
                    expression_file=str(raw.get("expression_file", "")).strip(),
                    fade_seconds=max(0.0, min(2.0, float(raw.get("fade_seconds", 0.25)))),
                    repeat_count=max(1, min(6, int(raw.get("repeat_count", 1)))),
                    duration_seconds=max(0.0, float(raw.get("duration_seconds", 0.0))),
                    default_hold_seconds=max(0.0, float(raw.get("default_hold_seconds", 0.0))),
                    priority=int(raw.get("priority", 0)),
                    cooldown_seconds=max(0.0, float(raw.get("cooldown_seconds", 0.0))),
                    interruptible=bool(raw.get("interruptible", True)),
                    explicit_only=bool(raw.get("explicit_only", False)),
                    conflicts=tuple(str(v) for v in raw.get("conflicts", ()) if str(v)),
                    requires=tuple(str(v) for v in raw.get("requires", ()) if str(v)),
                    verified=bool(raw.get("verified", False)),
                    enabled=bool(raw.get("enabled", True)),
                )
            except (KeyError, TypeError, ValueError) as exc:
                log.warning("ACTION_REGISTRY invalid atom=%s error=%s", raw, exc)
        return result

    @staticmethod
    def _parse_macros(items: object, log: logging.Logger) -> dict[str, ActionMacro]:
        result: dict[str, ActionMacro] = {}
        if not isinstance(items, list):
            log.warning("ACTION_REGISTRY macros must be a list")
            return result
        for raw in items:
            if not isinstance(raw, dict):
                continue
            try:
                macro_id = str(raw["id"]).strip()
                semantic_raw = raw["semantic"]
                if not isinstance(semantic_raw, dict):
                    raise ValueError("semantic must be an object")
                intent = PerformanceIntent(
                    str(semantic_raw["emotion"]).casefold(),
                    str(semantic_raw["intent"]).casefold(),
                    str(semantic_raw["intensity"]).casefold(),
                    (str(semantic_raw["style"]).casefold() if semantic_raw.get("style") else None),
                )
                if PerformanceIntent.parse(intent.key) is None:
                    raise ValueError("invalid semantic intent")
                steps: list[MacroStep] = []
                for step in raw.get("steps", ()):
                    if not isinstance(step, dict) or not str(step.get("atom", "")).strip():
                        raise ValueError("invalid macro step")
                    steps.append(MacroStep(
                        atom_id=str(step["atom"]).strip(),
                        at_seconds=max(0.0, float(step.get("at_seconds", 0.0))),
                        hold_seconds=(max(0.0, float(step["hold_seconds"])) if "hold_seconds" in step else None),
                    ))
                if not macro_id or not steps:
                    raise ValueError("missing id or steps")
                result[macro_id] = ActionMacro(
                    id=macro_id,
                    semantic=intent,
                    steps=tuple(sorted(steps, key=lambda step: step.at_seconds)),
                    priority=int(raw.get("priority", 50)),
                    interruptible=bool(raw.get("interruptible", True)),
                    cooldown_seconds=max(0.0, float(raw.get("cooldown_seconds", 0.0))),
                    fallbacks=tuple(str(value) for value in raw.get("fallbacks", ()) if str(value)),
                    verified=bool(raw.get("verified", False)),
                    enabled=bool(raw.get("enabled", True)),
                )
            except (KeyError, TypeError, ValueError) as exc:
                log.warning("ACTION_REGISTRY invalid macro=%s error=%s", raw, exc)
        return result

    @staticmethod
    def _parse_curves(items: object, log: logging.Logger) -> dict[str, dict[str, Any]]:
        result: dict[str, dict[str, Any]] = {}
        if not isinstance(items, list):
            log.warning("ACTION_REGISTRY curves must be a list")
            return result
        for raw in items:
            if not isinstance(raw, dict):
                continue
            curve_id = str(raw.get("id", "")).strip()
            keyframes = raw.get("keyframes", ())
            if not curve_id or not isinstance(keyframes, list) or len(keyframes) < 2:
                log.warning("ACTION_REGISTRY invalid curve=%s", raw)
                continue
            try:
                normalized = dict(raw)
                normalized["id"] = curve_id
                normalized["channel"] = str(raw.get("channel", "head_motion"))
                normalized["duration_seconds"] = max(0.01, float(raw.get("duration_seconds", 0.01)))
                normalized["priority"] = int(raw.get("priority", 30))
                normalized["scale"] = max(0.0, min(2.0, float(raw.get("scale", 1.0))))
                input_min = max(-1.0, min(1.0, float(raw.get("input_min", -1.0))))
                input_max = max(-1.0, min(1.0, float(raw.get("input_max", 1.0))))
                if input_min >= input_max:
                    raise ValueError("input_min must be smaller than input_max")
                normalized["input_min"] = input_min
                normalized["input_max"] = input_max
                easing = str(raw.get("easing", "linear")).casefold()
                normalized["easing"] = (
                    easing
                    if easing in {"linear", "smoothstep", "ease_in", "ease_out"}
                    else "linear"
                )
                normalized["keyframes"] = [
                    [max(0.0, float(frame[0])), {str(k): float(v) for k, v in dict(frame[1]).items()}]
                    for frame in keyframes
                ]
                result[curve_id] = normalized
            except (IndexError, TypeError, ValueError) as exc:
                log.warning("ACTION_REGISTRY invalid curve=%s error=%s", curve_id, exc)
        return result

    def _rebuild_enabled_sets(self) -> None:
        self._enabled_atoms = {
            atom_id for atom_id, atom in self.atoms.items()
            if atom.enabled and (atom.verified or not self.require_verified)
        }
        self._enabled_macros = {
            macro_id for macro_id, macro in self.macros.items()
            if macro.enabled
            and (macro.verified or not self.require_verified)
            and all(step.atom_id in self._enabled_atoms for step in macro.steps)
        }

    def refresh_availability(self, vts: Any) -> None:
        """Disable assets unavailable for the model currently loaded in VTS."""
        supported_atoms: set[str] = set()
        for atom_id in self._enabled_atoms:
            atom = self.atoms[atom_id]
            if atom.executor == "hotkey":
                if bool(vts.supports_action(atom.action_id)):
                    supported_atoms.add(atom_id)
            elif atom.executor == "curve":
                supports_curve = getattr(vts, "supports_gesture", None)
                if callable(supports_curve) and supports_curve(atom.curve_id):
                    supported_atoms.add(atom_id)
        self._enabled_atoms = supported_atoms
        self._enabled_macros = {
            macro_id for macro_id in self._enabled_macros
            if all(step.atom_id in self._enabled_atoms for step in self.macros[macro_id].steps)
        }
        self.logger.info(
            "ACTION_REGISTRY atoms_total=%d atoms_enabled=%d macros_total=%d macros_enabled=%d require_verified=%s",
            len(self.atoms), len(self._enabled_atoms), len(self.macros), len(self._enabled_macros), self.require_verified,
        )

    def atom(self, atom_id: str) -> ActionAtom | None:
        return self.atoms.get(atom_id) if atom_id in self._enabled_atoms else None

    def macro(self, macro_id: str) -> ActionMacro | None:
        return self.macros.get(macro_id) if macro_id in self._enabled_macros else None

    def resolve(self, intent: PerformanceIntent) -> ResolvedMacro | None:
        """Resolve explicit macros first, then verified compositional layers."""
        exact = next(
            (macro for macro_id, macro in self.macros.items()
             if macro_id in self._enabled_macros and macro.semantic == intent),
            None,
        )
        if exact:
            return ResolvedMacro(exact, "exact")
        if intent.style:
            styleless = PerformanceIntent(intent.emotion, intent.intent, intent.intensity)
            fallback = next(
                (macro for macro_id, macro in self.macros.items()
                 if macro_id in self._enabled_macros and macro.semantic == styleless),
                None,
            )
            if fallback:
                return ResolvedMacro(fallback, "styleless")
        # Fallbacks are read from a macro with the same semantic base only.
        base = next(
            (macro for macro in self.macros.values()
             if macro.semantic.emotion == intent.emotion
             and macro.semantic.intent == intent.intent
             and macro.semantic.intensity == intent.intensity),
            None,
        )
        if base:
            for macro_id in base.fallbacks:
                fallback = self.macro(macro_id)
                if fallback and fallback.verified:
                    return ResolvedMacro(fallback, "declared_fallback")

        composed = self._compose(intent)
        if composed is not None:
            return ResolvedMacro(composed, "composed")
        return None

    def resolve_motion(self, motion: PhysicalMotion) -> ResolvedMacro | None:
        """Resolve an explicit visible motion without inferring it from dialogue."""
        layer = self.composition_layers.get("motion", {}).get(motion.key)
        if layer is None:
            return None
        steps = tuple(
            sorted(layer.steps, key=lambda step: step.at_seconds)
        )
        if not steps or any(step.atom_id not in self._enabled_atoms for step in steps):
            return None
        macro = ActionMacro(
            id=f"motion.{motion.key}",
            semantic=PerformanceIntent("neutral", "react", motion.intensity),
            steps=steps,
            priority=layer.priority,
            cooldown_seconds=layer.cooldown_seconds,
            verified=True,
        )
        return ResolvedMacro(macro, "motion_layer")

    def _compose(self, intent: PerformanceIntent) -> ActionMacro | None:
        """Build a transient macro from registered, enabled atoms.

        An intent layer is required; emotion/style layers are optional
        modifiers.  This guarantees that every generated step is still an
        existing atom while allowing new semantic combinations without a
        Cartesian-product macro file.
        """
        intent_layer = self.composition_layers.get("intent", {}).get(intent.intent)
        if intent_layer is None:
            return None
        layers = [intent_layer]
        intensity_scale = 1.0
        for group, key in (("emotion", intent.emotion), ("style", intent.style), ("intensity", intent.intensity)):
            if key:
                layer = self.composition_layers.get(group, {}).get(key)
                if layer is not None:
                    layers.append(layer)
                    if group == "intensity":
                        intensity_scale = layer.hold_scale
        steps: list[MacroStep] = []
        for layer in layers:
            for step in layer.steps:
                hold = step.hold_seconds
                if hold is not None:
                    hold *= layer.hold_scale * intensity_scale
                steps.append(MacroStep(step.atom_id, step.at_seconds, hold))
        steps = sorted(steps, key=lambda step: step.at_seconds)
        if not steps or any(step.atom_id not in self._enabled_atoms for step in steps):
            return None
        return ActionMacro(
            id=f"composed.{intent.key}",
            semantic=intent,
            steps=tuple(steps),
            priority=max(layer.priority for layer in layers),
            cooldown_seconds=max(layer.cooldown_seconds for layer in layers),
            verified=True,
        )

    @property
    def enabled_macro_count(self) -> int:
        return len(self._enabled_macros)

    @property
    def enabled_motion_count(self) -> int:
        return sum(
            1
            for layer in self.composition_layers.get("motion", {}).values()
            if layer.steps
            and all(step.atom_id in self._enabled_atoms for step in layer.steps)
        )

    def iter_enabled_atoms(self) -> Iterable[ActionAtom]:
        return (self.atoms[atom_id] for atom_id in sorted(self._enabled_atoms))
