"""Operator-facing editor and VTube Studio preview bridge for action assets."""

from __future__ import annotations

import asyncio
from copy import deepcopy
from dataclasses import replace
import json
import logging
from pathlib import Path
import shutil
import tempfile
import threading
from typing import Any, Callable

from PySide6.QtCore import QObject, Property, Signal, Slot

from .action_markers import ActionDispatcher, ActionMarker
from .action_registry import (
    ActionRegistry,
    PerformanceIntent,
    PhysicalMotion,
)
from .idle_performance import IdlePerformancePlanner, IdlePerformanceSettings
from .expression_tuning import (
    atomic_write_json,
    discover_expression_files,
    materialize_expression_tuning,
)
from .vts_controller import PyVTSController


EMOTION_LABELS = {
    "neutral": "平静", "warm": "温柔", "happy": "开心", "excited": "兴奋",
    "shy": "害羞", "playful": "调皮", "surprised": "惊讶", "confused": "困惑",
    "curious": "好奇", "embarrassed": "尴尬", "annoyed": "不满",
    "angry": "生气", "sad": "难过", "tired": "疲惫",
}
INTENT_LABELS = {
    "greet": "问候", "farewell": "告别", "thank": "感谢", "accept": "接受",
    "deny": "否认", "agree": "赞同", "disagree": "反对", "refuse": "拒绝",
    "apologize": "道歉", "comfort": "安慰", "encourage": "鼓励", "tease": "调侃",
    "complain": "抱怨", "question": "提问", "explain": "解释",
    "celebrate": "庆祝", "react": "反应",
}
MOTION_LABELS = {
    "nod": "点头", "shake_head": "摇头", "tilt_left": "左歪头",
    "tilt_right": "右歪头", "look_away": "移开视线", "look_down": "低头",
    "lean_forward": "前倾", "recoil": "后缩", "bounce": "弹跳",
    "sigh_drop": "叹气下沉",
}
STYLE_LABELS = {
    "": "无", "gentle": "轻柔", "tsundere": "傲娇", "dramatic": "戏剧化",
    "deadpan": "冷面", "cute": "可爱", "serious": "认真",
}
INTENSITY_LABELS = {"low": "轻", "medium": "中", "high": "强"}
AXIS_LABELS = {
    "head_x": "转头", "head_y": "抬低头", "head_z": "歪头",
    "body_x": "身体横移", "body_y": "身体升降", "body_z": "身体旋转",
    "forward": "前后", "breath": "呼吸",
}


def _json_read(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"{path.name} 顶层必须是对象")
    return value


def _resolved_asset_path(settings_dir: Path, value: object) -> Path:
    path = Path(str(value or ""))
    result = path if path.is_absolute() else settings_dir / path
    result = result.resolve()
    result.relative_to(settings_dir.resolve())
    return result


def _atomic_json_write(path: Path, value: dict[str, Any]) -> None:
    """Replace one JSON asset atomically and keep the immediately previous copy."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        shutil.copy2(path, path.with_suffix(path.suffix + ".bak"))
    with tempfile.NamedTemporaryFile(
        "w", encoding="utf-8", newline="\n", dir=path.parent, delete=False,
    ) as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
        temporary = Path(handle.name)
    temporary.replace(path)


class ActionTunerBackend(QObject):
    """Mutable draft model shared by the standalone QML tuning window."""

    dataChanged = Signal()
    previewChanged = Signal()
    toast = Signal(str, str)
    _previewResult = Signal(bool, str)

    def __init__(
        self,
        settings_dir: Path,
        *,
        preview_allowed: Callable[[], bool] | None = None,
    ) -> None:
        super().__init__()
        self._settings_dir = settings_dir.resolve()
        self._preview_allowed = preview_allowed or (lambda: True)
        self._config_path: Path | None = None
        self._model_dir: Path | None = None
        self._expression_files: dict[str, str] = {}
        self._settings: dict[str, Any] = {}
        self._documents: dict[str, dict[str, Any]] = {}
        self._paths: dict[str, Path] = {}
        self._originals: dict[str, dict[str, Any]] = {}
        self._catalog: list[dict[str, Any]] = []
        self._selected_key = ""
        self._selected: dict[str, Any] = {}
        self._dirty = False
        self._preview_busy = False
        self._preview_status = "VTS 待机"
        self._previewResult.connect(self._finish_preview)

    @Property("QVariantList", notify=dataChanged)
    def catalog(self) -> list[dict[str, Any]]:
        return self._catalog

    @Property("QVariantMap", notify=dataChanged)
    def selected(self) -> dict[str, Any]:
        return self._selected

    @Property(str, notify=dataChanged)
    def selectedKey(self) -> str:
        return self._selected_key

    @Property(bool, notify=dataChanged)
    def dirty(self) -> bool:
        return self._dirty

    @Property(bool, notify=previewChanged)
    def previewBusy(self) -> bool:
        return self._preview_busy

    @Property(str, notify=previewChanged)
    def previewStatus(self) -> str:
        return self._preview_status

    @Property("QVariantList", constant=True)
    def emotionOptions(self) -> list[dict[str, str]]:
        return [{"id": key, "label": value} for key, value in EMOTION_LABELS.items()]

    @Property("QVariantList", constant=True)
    def intentOptions(self) -> list[dict[str, str]]:
        return [{"id": key, "label": value} for key, value in INTENT_LABELS.items()]

    @Property("QVariantList", constant=True)
    def styleOptions(self) -> list[dict[str, str]]:
        return [{"id": key, "label": value} for key, value in STYLE_LABELS.items()]

    @Property("QVariantList", constant=True)
    def intensityOptions(self) -> list[dict[str, str]]:
        return [{"id": key, "label": value} for key, value in INTENSITY_LABELS.items()]

    @Property("QVariantList", constant=True)
    def motionOptions(self) -> list[dict[str, str]]:
        return [{"id": "", "label": "无"}] + [
            {"id": key, "label": value} for key, value in MOTION_LABELS.items()
        ]

    @Slot(str, str)
    def loadProfile(self, config_path: str, model_dir: str = "") -> None:
        try:
            path = Path(config_path).resolve()
            path.relative_to(self._settings_dir)
            settings = _json_read(path)
            registry_config = settings.get("action_registry", {})
            if not isinstance(registry_config, dict):
                raise ValueError("模型没有 action_registry")
            documents: dict[str, dict[str, Any]] = {}
            paths: dict[str, Path] = {}
            for key in (
                "atoms", "macros", "curves", "composition",
                "expression_tuning", "acceptance",
            ):
                file_key = f"{key}_file"
                if registry_config.get(file_key):
                    paths[key] = _resolved_asset_path(
                        self._settings_dir, registry_config[file_key],
                    )
                    documents[key] = _json_read(paths[key])
            self._config_path = path
            candidate_model_dir = Path(model_dir).resolve() if model_dir else None
            self._model_dir = (
                candidate_model_dir
                if candidate_model_dir is not None and candidate_model_dir.is_dir()
                else None
            )
            self._settings = settings
            self._expression_files = (
                discover_expression_files(settings, self._model_dir)
                if self._model_dir is not None
                else {}
            )
            self._documents = documents
            self._paths = paths
            self._originals = deepcopy(documents)
            self._dirty = False
            self._build_catalog()
            if self._catalog:
                self.selectItem(self._catalog[0]["key"])
            else:
                self._selected_key = ""
                self._selected = {}
            self.dataChanged.emit()
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            self.toast.emit(f"动作配置载入失败：{exc}", "error")

    def _build_catalog(self) -> None:
        catalog: list[dict[str, Any]] = []
        curves = {
            str(item.get("id")): item
            for item in self._documents.get("curves", {}).get("curves", ())
            if isinstance(item, dict) and item.get("id")
        }
        linked_curves: set[str] = set()
        for atom in self._documents.get("atoms", {}).get("atoms", ()):
            if not isinstance(atom, dict) or not atom.get("id"):
                continue
            executor = str(atom.get("executor", ""))
            curve_id = str(atom.get("curve_id", ""))
            if executor == "curve":
                group, icon = "身体动作", "〽"
                linked_curves.add(curve_id)
            elif atom.get("explicit_only"):
                group, icon = "道具", "◇"
            else:
                group, icon = "表情", "●"
            catalog.append({
                "key": f"atom:{atom['id']}", "group": group, "icon": icon,
                "title": str(atom.get("display_name") or atom["id"]),
                "subtitle": curve_id or str(atom.get("channel", "")),
                "search": f"{atom.get('id', '')} {atom.get('display_name', '')} {curve_id}".casefold(),
            })
        for curve_id in curves.keys() - linked_curves:
            catalog.append({
                "key": f"curve:{curve_id}", "group": "身体动作", "icon": "〽",
                "title": curve_id, "subtitle": "独立曲线", "search": curve_id.casefold(),
            })
        composition = self._documents.get("composition", {})
        layer_meta = (
            ("emotion", "情绪层", EMOTION_LABELS),
            ("intent", "意图层", INTENT_LABELS),
            ("style", "风格层", STYLE_LABELS),
            ("intensity", "强度层", INTENSITY_LABELS),
            ("motion", "语义动作", MOTION_LABELS),
        )
        for layer, group, labels in layer_meta:
            items = composition.get(f"{layer}_layers", {})
            if not isinstance(items, dict):
                continue
            for item_id in items:
                base_id = item_id.split(".", 1)[0]
                title = labels.get(base_id, base_id)
                if layer == "motion" and "." in item_id:
                    title += f" · {INTENSITY_LABELS.get(item_id.split('.', 1)[1], item_id)}"
                catalog.append({
                    "key": f"layer:{layer}:{item_id}", "group": group, "icon": "◆",
                    "title": title, "subtitle": item_id,
                    "search": f"{item_id} {title}".casefold(),
                })
        for macro in self._documents.get("macros", {}).get("macros", ()):
            if not isinstance(macro, dict) or not macro.get("id"):
                continue
            semantic = macro.get("semantic", {})
            subtitle = ".".join(
                str(semantic.get(key, "")) for key in ("emotion", "intent", "intensity")
            )
            catalog.append({
                "key": f"macro:{macro['id']}", "group": "固定组合", "icon": "✦",
                "title": str(macro.get("display_name") or macro["id"]),
                "subtitle": subtitle, "search": f"{macro['id']} {subtitle}".casefold(),
            })
        catalog.append({
            "key": "idle:performance", "group": "自然摆动", "icon": "♬",
            "title": "无消息自娱自乐", "subtitle": "表情 + 身体动作",
            "search": "无消息 无弹幕 空闲 自娱自乐 随机 表情 动作 idle",
        })
        catalog.append({
            "key": "natural:idle", "group": "自然摆动", "icon": "∿",
            "title": "待机呼吸与摆动", "subtitle": "natural_motion", "search": "自然 摆动 idle",
        })
        self._catalog = catalog

    def _find_atom(self, atom_id: str) -> dict[str, Any] | None:
        return next((
            item for item in self._documents.get("atoms", {}).get("atoms", ())
            if isinstance(item, dict) and str(item.get("id")) == atom_id
        ), None)

    def _find_curve(self, curve_id: str) -> dict[str, Any] | None:
        return next((
            item for item in self._documents.get("curves", {}).get("curves", ())
            if isinstance(item, dict) and str(item.get("id")) == curve_id
        ), None)

    def _find_macro(self, macro_id: str) -> dict[str, Any] | None:
        return next((
            item for item in self._documents.get("macros", {}).get("macros", ())
            if isinstance(item, dict) and str(item.get("id")) == macro_id
        ), None)

    def _expression_profile(
        self, atom: dict[str, Any], *, create: bool,
    ) -> dict[str, Any] | None:
        atom_id = str(atom.get("id", ""))
        action_id = str(atom.get("action_id", ""))
        profiles = self._documents.setdefault(
            "expression_tuning", {"version": 1, "expressions": {}},
        ).setdefault("expressions", {})
        if not isinstance(profiles, dict):
            return None
        existing = profiles.get(atom_id)
        if isinstance(existing, dict):
            return existing
        filename = self._expression_files.get(action_id, "")
        source = self._model_dir / filename if self._model_dir and filename else None
        if not create or source is None or not source.is_file():
            return None
        try:
            template = _json_read(source)
        except (OSError, ValueError, json.JSONDecodeError):
            return None
        profile = {
            "file": filename,
            "strength": 1.0,
            "value_min": -1.0,
            "value_max": 1.0,
            "fade_seconds": 0.25,
            "repeat_count": 1,
            "parameter_values": {
                str(parameter["Id"]): float(parameter.get("Value", 0.0))
                for parameter in template.get("Parameters", ())
                if isinstance(parameter, dict) and parameter.get("Id")
            },
        }
        profiles[atom_id] = profile
        return profile

    @Slot(str)
    def selectItem(self, key: str) -> None:
        selected: dict[str, Any] = {}
        parts = key.split(":", 2)
        if len(parts) >= 2 and parts[0] in {"atom", "curve"}:
            atom = self._find_atom(parts[1]) if parts[0] == "atom" else None
            curve_id = str(atom.get("curve_id")) if atom and atom.get("executor") == "curve" else parts[1]
            curve = self._find_curve(curve_id)
            if curve is not None:
                axes = sorted({
                    str(axis)
                    for frame in curve.get("keyframes", ())
                    if isinstance(frame, list) and len(frame) > 1 and isinstance(frame[1], dict)
                    for axis in frame[1]
                })
                selected = {
                    "kind": "curve", "id": curve_id,
                    "title": str(atom.get("display_name")) if atom else curve_id,
                    "atomId": str(atom.get("id", "")) if atom else "",
                    "duration": float(curve.get("duration_seconds", 1.0)),
                    "priority": int(curve.get("priority", 30)),
                    "scale": float(curve.get("scale", 1.0)),
                    "inputMin": float(curve.get("input_min", -1.0)),
                    "inputMax": float(curve.get("input_max", 1.0)),
                    "easing": str(curve.get("easing", "linear")),
                    "axes": [{"id": axis, "label": AXIS_LABELS.get(axis, axis)} for axis in axes],
                    "keyframes": [
                        {"time": float(frame[0]), "values": dict(frame[1])}
                        for frame in curve.get("keyframes", ())
                    ],
                }
            elif (
                atom is not None
                and atom.get("type") == "expression_hotkey"
                and self._model_dir is not None
                and (
                    self._expression_profile(atom, create=False) is not None
                    or str(atom.get("action_id")) in self._expression_files
                )
            ):
                profile = self._expression_profile(atom, create=False) or {}
                filename = str(
                    profile.get("file")
                    or self._expression_files.get(str(atom.get("action_id")), "")
                )
                source = self._model_dir / filename
                try:
                    template = _json_read(source)
                except (OSError, ValueError, json.JSONDecodeError):
                    template = {}
                values = profile.get("parameter_values", {})
                values = values if isinstance(values, dict) else {}
                selected = {
                    "kind": "expression", "id": str(atom["id"]),
                    "title": str(atom.get("display_name") or atom["id"]),
                    "file": filename,
                    "strength": float(profile.get("strength", 1.0)),
                    "inputMin": float(profile.get("value_min", -1.0)),
                    "inputMax": float(profile.get("value_max", 1.0)),
                    "fade": float(profile.get("fade_seconds", 0.25)),
                    "repeatCount": int(profile.get("repeat_count", 1)),
                    "hold": float(atom.get("default_hold_seconds", 0.0)),
                    "priority": int(atom.get("priority", 0)),
                    "cooldown": float(atom.get("cooldown_seconds", 0.0)),
                    "parameters": [
                        {
                            "id": str(parameter["Id"]),
                            "blend": str(parameter.get("Blend", "Add")),
                            "value": float(
                                values.get(
                                    str(parameter["Id"]),
                                    parameter.get("Value", 0.0),
                                )
                            ),
                        }
                        for parameter in template.get("Parameters", ())
                        if isinstance(parameter, dict) and parameter.get("Id")
                    ],
                }
            elif atom is not None:
                selected = {
                    "kind": "atom", "id": str(atom["id"]),
                    "title": str(atom.get("display_name") or atom["id"]),
                    "channel": str(atom.get("channel", "")),
                    "mode": str(atom.get("mode", "oneshot")),
                    "hold": float(atom.get("default_hold_seconds", 0.0)),
                    "duration": float(atom.get("duration_seconds", 0.0)),
                    "priority": int(atom.get("priority", 0)),
                    "cooldown": float(atom.get("cooldown_seconds", 0.0)),
                }
        elif len(parts) == 3 and parts[0] == "layer":
            layer_type, layer_id = parts[1], parts[2]
            layer = self._documents.get("composition", {}).get(
                f"{layer_type}_layers", {},
            ).get(layer_id)
            if isinstance(layer, dict):
                selected = {
                    "kind": "layer", "id": layer_id, "layerType": layer_type,
                    "title": layer_id,
                    "priority": int(layer.get("priority", 40)),
                    "cooldown": float(layer.get("cooldown_seconds", 1.5)),
                    "holdScale": float(layer.get("hold_scale", 1.0)),
                    "steps": [
                        {
                            "atom": str(step.get("atom", "")),
                            "at": float(step.get("at_seconds", 0.0)),
                            "hold": float(step.get("hold_seconds", -1.0)),
                        }
                        for step in layer.get("steps", ())
                        if isinstance(step, dict)
                    ],
                }
        elif len(parts) >= 2 and parts[0] == "macro":
            macro = self._find_macro(parts[1])
            if macro is not None:
                selected = {
                    "kind": "macro", "id": str(macro["id"]), "title": str(macro["id"]),
                    "priority": int(macro.get("priority", 50)),
                    "cooldown": float(macro.get("cooldown_seconds", 0.0)),
                    "steps": [
                        {
                            "atom": str(step.get("atom", "")),
                            "at": float(step.get("at_seconds", 0.0)),
                            "hold": float(step.get("hold_seconds", -1.0)),
                        }
                        for step in macro.get("steps", ())
                        if isinstance(step, dict)
                    ],
                }
        elif key == "idle:performance":
            raw = self._settings.get("idle_performance", {})
            raw = raw if isinstance(raw, dict) else {}
            configured_expressions = {
                str(item.get("atom")): float(item.get("weight", 1.0))
                for item in raw.get("expressions", ())
                if isinstance(item, dict) and item.get("atom")
            }
            configured_motions = {
                str(item.get("atom")): float(item.get("weight", 1.0))
                for item in raw.get("motions", ())
                if isinstance(item, dict) and item.get("atom")
            }
            expression_pool: list[dict[str, Any]] = []
            motion_pool: list[dict[str, Any]] = []
            for atom in self._documents.get("atoms", {}).get("atoms", ()):
                if (
                    not isinstance(atom, dict)
                    or atom.get("explicit_only")
                    or not atom.get("id")
                ):
                    continue
                entry = {
                    "id": str(atom["id"]),
                    "title": str(atom.get("display_name") or atom["id"]),
                    "enabled": str(atom["id"]) in (
                        configured_motions
                        if atom.get("executor") == "curve"
                        else configured_expressions
                    ),
                    "weight": (
                        configured_motions
                        if atom.get("executor") == "curve"
                        else configured_expressions
                    ).get(str(atom["id"]), 1.0),
                }
                if atom.get("executor") == "curve":
                    motion_pool.append(entry)
                elif atom.get("executor") == "hotkey":
                    expression_pool.append(entry)
            selected = {
                "kind": "idle_performance", "id": "idle_performance",
                "title": "无消息自娱自乐",
                "enabled": bool(raw.get("enabled", True)),
                "idleAfter": float(raw.get("idle_after_seconds", 6.0)),
                "intervalMin": float(raw.get("interval_min_seconds", 8.0)),
                "intervalMax": float(raw.get("interval_max_seconds", 15.0)),
                "expressionChance": float(raw.get("expression_chance", 0.72)),
                "motionChance": float(raw.get("motion_chance", 0.88)),
                "combinationChance": float(raw.get("combination_chance", 0.58)),
                "amplitudeMin": float(raw.get("amplitude_min", 0.85)),
                "amplitudeMax": float(raw.get("amplitude_max", 1.35)),
                "holdMin": float(raw.get("hold_min_seconds", 1.6)),
                "holdMax": float(raw.get("hold_max_seconds", 3.4)),
                "expressionRepeats": int(raw.get("expression_repeats", 1)),
                "motionRepeats": int(raw.get("motion_repeats", 1)),
                "recentWindow": int(raw.get("recent_window", 4)),
                "expressionPool": expression_pool,
                "motionPool": motion_pool,
            }
        elif key == "natural:idle":
            natural = self._settings.get("natural_motion", {})
            selected = {
                "kind": "natural", "id": "idle", "title": "待机呼吸与摆动",
                "enabled": bool(natural.get("enabled", True)),
                "rate": float(natural.get("rate_hz", 15.0)),
                "gestureWeight": float(natural.get("gesture_weight", 1.0)),
                "smile": float(natural.get("smile_value", 0.48)),
                "smileAmplitude": float(natural.get("smile_amplitude", 0.10)),
                "amplitudes": dict(natural.get("amplitudes", {})),
                "weights": dict(natural.get("weights", {})),
            }
        self._selected_key = key
        self._selected = selected
        self.dataChanged.emit()

    def _mark_changed(self) -> None:
        self._dirty = True
        current = self._selected_key
        self.selectItem(current)

    @Slot(float, float, float, float, str, int)
    def updateCurve(
        self, duration: float, scale: float, input_min: float, input_max: float,
        easing: str, priority: int,
    ) -> None:
        if self._selected.get("kind") != "curve":
            return
        curve = self._find_curve(str(self._selected["id"]))
        if curve is None:
            return
        curve["duration_seconds"] = max(0.1, min(15.0, float(duration)))
        curve["scale"] = max(0.0, min(2.0, float(scale)))
        low = max(-1.0, min(1.0, float(input_min)))
        high = max(-1.0, min(1.0, float(input_max)))
        curve["input_min"], curve["input_max"] = min(low, high), max(low, high)
        curve["easing"] = easing if easing in {"linear", "smoothstep", "ease_in", "ease_out"} else "linear"
        curve["priority"] = max(0, min(100, int(priority)))
        for atom in self._documents.get("atoms", {}).get("atoms", ()):
            if (
                isinstance(atom, dict)
                and atom.get("executor") == "curve"
                and str(atom.get("curve_id")) == str(curve.get("id"))
            ):
                atom["duration_seconds"] = curve["duration_seconds"]
                atom["priority"] = curve["priority"]
        self._mark_changed()

    @Slot(int, float, str, float)
    def updateKeyframe(self, index: int, time_value: float, axis: str, value: float) -> None:
        if self._selected.get("kind") != "curve":
            return
        curve = self._find_curve(str(self._selected["id"]))
        frames = curve.get("keyframes", ()) if curve else ()
        if not isinstance(frames, list) or not 0 <= index < len(frames):
            return
        duration = float(curve.get("duration_seconds", 1.0))
        previous = float(frames[index - 1][0]) + 0.01 if index > 0 else 0.0
        following = float(frames[index + 1][0]) - 0.01 if index + 1 < len(frames) else duration
        frames[index][0] = max(previous, min(following, float(time_value)))
        if not isinstance(frames[index][1], dict):
            frames[index][1] = {}
        frames[index][1][str(axis)] = max(-1.0, min(1.0, float(value)))
        self._mark_changed()

    @Slot(float, str, float)
    def addKeyframe(self, time_value: float, axis: str, value: float) -> None:
        if self._selected.get("kind") != "curve":
            return
        curve = self._find_curve(str(self._selected["id"]))
        if curve is None:
            return
        duration = float(curve.get("duration_seconds", 1.0))
        frames = curve.setdefault("keyframes", [])
        frames.append([
            max(0.01, min(duration - 0.01, float(time_value))),
            {str(axis): max(-1.0, min(1.0, float(value)))},
        ])
        frames.sort(key=lambda frame: float(frame[0]))
        self._mark_changed()

    @Slot(int)
    def removeKeyframe(self, index: int) -> None:
        if self._selected.get("kind") != "curve":
            return
        curve = self._find_curve(str(self._selected["id"]))
        frames = curve.get("keyframes", ()) if curve else ()
        if isinstance(frames, list) and len(frames) > 2 and 0 < index < len(frames) - 1:
            frames.pop(index)
            self._mark_changed()

    @Slot(float, float, float)
    def updateTiming(self, hold: float, cooldown: float, priority: float) -> None:
        kind, item_id = self._selected.get("kind"), str(self._selected.get("id", ""))
        target: dict[str, Any] | None = None
        if kind == "atom":
            target = self._find_atom(item_id)
            if target is not None:
                target["default_hold_seconds"] = max(0.0, min(15.0, float(hold)))
        elif kind == "macro":
            target = self._find_macro(item_id)
        elif kind == "layer":
            target = self._documents.get("composition", {}).get(
                f"{self._selected.get('layerType')}_layers", {},
            ).get(item_id)
            if target is not None:
                target["hold_scale"] = max(0.1, min(3.0, float(hold)))
        if target is not None:
            target["cooldown_seconds"] = max(0.0, min(30.0, float(cooldown)))
            target["priority"] = max(0, min(100, int(priority)))
            self._mark_changed()

    @Slot(float, float, float, float, int, float, float, int)
    def updateExpression(
        self,
        strength: float,
        input_min: float,
        input_max: float,
        fade_seconds: float,
        repeat_count: int,
        hold: float,
        cooldown: float,
        priority: int,
    ) -> None:
        if self._selected.get("kind") != "expression":
            return
        atom = self._find_atom(str(self._selected.get("id", "")))
        if atom is None:
            return
        profile = self._expression_profile(atom, create=True)
        if profile is None:
            self.toast.emit("找不到该表情对应的 .exp3.json 文件", "error")
            return
        low = max(-5.0, min(5.0, float(input_min)))
        high = max(-5.0, min(5.0, float(input_max)))
        profile["strength"] = max(0.0, min(2.0, float(strength)))
        profile["value_min"], profile["value_max"] = min(low, high), max(low, high)
        profile["fade_seconds"] = max(0.0, min(2.0, float(fade_seconds)))
        profile["repeat_count"] = max(1, min(6, int(repeat_count)))
        atom["default_hold_seconds"] = max(0.2, min(15.0, float(hold)))
        atom["cooldown_seconds"] = max(0.0, min(30.0, float(cooldown)))
        atom["priority"] = max(0, min(100, int(priority)))
        self._mark_changed()

    @Slot(str, float)
    def updateExpressionParameter(self, parameter_id: str, value: float) -> None:
        if self._selected.get("kind") != "expression":
            return
        atom = self._find_atom(str(self._selected.get("id", "")))
        profile = self._expression_profile(atom, create=True) if atom else None
        if profile is None:
            return
        values = profile.setdefault("parameter_values", {})
        if not isinstance(values, dict):
            values = {}
            profile["parameter_values"] = values
        values[str(parameter_id)] = max(-5.0, min(5.0, float(value)))
        self._mark_changed()

    @Slot(str, float)
    def updateNatural(self, path: str, value: float) -> None:
        natural = self._settings.setdefault("natural_motion", {})
        if path.startswith("amplitudes."):
            natural.setdefault("amplitudes", {})[path.split(".", 1)[1]] = max(0.0, min(1.0, float(value)))
        elif path.startswith("weights."):
            natural.setdefault("weights", {})[path.split(".", 1)[1]] = max(0.0, min(1.0, float(value)))
        elif path == "rate_hz":
            natural[path] = max(1.0, min(60.0, float(value)))
        elif path in {"gesture_weight", "smile_value", "smile_amplitude"}:
            natural[path] = max(0.0, min(1.0, float(value)))
        else:
            return
        self._dirty = True
        self.selectItem("natural:idle")

    @Slot(bool)
    def setNaturalEnabled(self, enabled: bool) -> None:
        self._settings.setdefault("natural_motion", {})["enabled"] = bool(enabled)
        self._dirty = True
        self.selectItem("natural:idle")

    @Slot(
        bool, float, float, float, float, float, float,
        float, float, float, float, int, int, int,
    )
    def updateIdlePerformance(
        self,
        enabled: bool,
        idle_after: float,
        interval_min: float,
        interval_max: float,
        expression_chance: float,
        motion_chance: float,
        combination_chance: float,
        amplitude_min: float,
        amplitude_max: float,
        hold_min: float,
        hold_max: float,
        expression_repeats: int,
        motion_repeats: int,
        recent_window: int,
    ) -> None:
        raw = self._settings.setdefault("idle_performance", {})
        raw["enabled"] = bool(enabled)
        raw["idle_after_seconds"] = max(1.0, min(600.0, float(idle_after)))
        low_interval = max(1.0, min(120.0, float(interval_min)))
        high_interval = max(1.0, min(120.0, float(interval_max)))
        raw["interval_min_seconds"] = min(low_interval, high_interval)
        raw["interval_max_seconds"] = max(low_interval, high_interval)
        raw["expression_chance"] = max(0.0, min(1.0, float(expression_chance)))
        raw["motion_chance"] = max(0.0, min(1.0, float(motion_chance)))
        raw["combination_chance"] = max(0.0, min(1.0, float(combination_chance)))
        low_amplitude = max(0.1, min(2.0, float(amplitude_min)))
        high_amplitude = max(0.1, min(2.0, float(amplitude_max)))
        raw["amplitude_min"] = min(low_amplitude, high_amplitude)
        raw["amplitude_max"] = max(low_amplitude, high_amplitude)
        low_hold = max(0.2, min(15.0, float(hold_min)))
        high_hold = max(0.2, min(15.0, float(hold_max)))
        raw["hold_min_seconds"] = min(low_hold, high_hold)
        raw["hold_max_seconds"] = max(low_hold, high_hold)
        raw["expression_repeats"] = max(1, min(4, int(expression_repeats)))
        raw["motion_repeats"] = max(1, min(6, int(motion_repeats)))
        raw["recent_window"] = max(1, min(20, int(recent_window)))
        self._dirty = True
        self.selectItem("idle:performance")

    @Slot(str, str, bool, float)
    def setIdlePoolEntry(
        self, pool_name: str, atom_id: str, enabled: bool, weight: float,
    ) -> None:
        if pool_name not in {"expressions", "motions"}:
            return
        raw = self._settings.setdefault("idle_performance", {})
        pool = raw.setdefault(pool_name, [])
        if not isinstance(pool, list):
            pool = []
            raw[pool_name] = pool
        pool[:] = [
            item for item in pool
            if not isinstance(item, dict) or str(item.get("atom")) != atom_id
        ]
        if enabled:
            pool.append({
                "atom": atom_id,
                "weight": max(0.1, min(10.0, float(weight))),
            })
        self._dirty = True
        self.selectItem("idle:performance")

    def _validate(self) -> None:
        curves = self._documents.get("curves", {}).get("curves", ())
        curve_ids: set[str] = set()
        for curve in curves:
            curve_id = str(curve.get("id", ""))
            if not curve_id or curve_id in curve_ids:
                raise ValueError(f"曲线 ID 重复或为空：{curve_id}")
            curve_ids.add(curve_id)
            duration = float(curve.get("duration_seconds", 0.0))
            frames = curve.get("keyframes", ())
            if duration <= 0 or not isinstance(frames, list) or len(frames) < 2:
                raise ValueError(f"{curve_id} 至少需要两个关键帧")
            times = [float(frame[0]) for frame in frames]
            if times != sorted(times) or times[0] < 0 or times[-1] > duration:
                raise ValueError(f"{curve_id} 关键帧时间必须递增且位于持续时间内")
            if float(curve.get("input_min", -1.0)) >= float(curve.get("input_max", 1.0)):
                raise ValueError(f"{curve_id} 输入范围无效")
            for frame in frames:
                if not isinstance(frame[1], dict) or any(
                    not -1.0 <= float(value) <= 1.0 for value in frame[1].values()
                ):
                    raise ValueError(f"{curve_id} 关键帧值必须位于 -1 到 1")
        atoms = self._documents.get("atoms", {}).get("atoms", ())
        atom_ids = {str(item.get("id")) for item in atoms if isinstance(item, dict)}
        for atom in atoms:
            if isinstance(atom, dict) and atom.get("executor") == "curve":
                if str(atom.get("curve_id")) not in curve_ids:
                    raise ValueError(f"{atom.get('id')} 引用了不存在的曲线")
        for layer_name in ("emotion", "intent", "style", "motion"):
            layers = self._documents.get("composition", {}).get(f"{layer_name}_layers", {})
            for layer_id, layer in layers.items():
                for step in layer.get("steps", ()):
                    if str(step.get("atom")) not in atom_ids:
                        raise ValueError(f"{layer_name}.{layer_id} 引用了不存在的动作")
        idle = self._settings.get("idle_performance", {})
        if isinstance(idle, dict):
            by_id = {
                str(item.get("id")): str(item.get("executor"))
                for item in atoms if isinstance(item, dict)
            }
            for pool_name, executor in (
                ("expressions", "hotkey"), ("motions", "curve"),
            ):
                for item in idle.get(pool_name, ()):
                    atom_id = str(item.get("atom", "")) if isinstance(item, dict) else ""
                    if by_id.get(atom_id) != executor:
                        raise ValueError(
                            f"空闲 {pool_name} 引用了错误类型的动作：{atom_id}"
                        )
        tuning = self._documents.get("expression_tuning", {})
        profiles = tuning.get("expressions", {}) if isinstance(tuning, dict) else {}
        if isinstance(profiles, dict):
            for atom_id, profile in profiles.items():
                if atom_id not in atom_ids or not isinstance(profile, dict):
                    raise ValueError(f"表情调节引用不存在的 Atom：{atom_id}")
                filename = Path(str(profile.get("file", ""))).name
                if not filename.endswith(".exp3.json"):
                    raise ValueError(f"{atom_id} 缺少有效表情文件")
                if self._model_dir is not None and not (self._model_dir / filename).is_file():
                    raise ValueError(f"{atom_id} 表情文件不存在：{filename}")
                low = float(profile.get("value_min", -1.0))
                high = float(profile.get("value_max", 1.0))
                if low >= high:
                    raise ValueError(f"{atom_id} 表情数值范围无效")
                if not 0.0 <= float(profile.get("strength", 1.0)) <= 2.0:
                    raise ValueError(f"{atom_id} 表情强度必须位于 0–2")

    @Slot(result=bool)
    def save(self) -> bool:
        if not self._config_path:
            return False
        try:
            self._validate()
            for key in (
                "atoms", "macros", "curves", "composition",
                "expression_tuning",
            ):
                if key in self._paths and self._documents.get(key) != self._originals.get(key):
                    _atomic_json_write(self._paths[key], self._documents[key])
            if self._settings != _json_read(self._config_path):
                _atomic_json_write(self._config_path, self._settings)
            self._originals = deepcopy(self._documents)
            self._dirty = False
            self.dataChanged.emit()
            self.toast.emit("动作配置已保存，上一版保留为 .bak", "success")
            return True
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            self.toast.emit(f"保存失败：{exc}", "error")
            return False

    @Slot()
    def revert(self) -> None:
        if not self._config_path:
            return
        self.loadProfile(
            str(self._config_path),
            str(self._model_dir) if self._model_dir is not None else "",
        )
        self.toast.emit("已恢复磁盘版本", "info")

    def _draft_registry(self) -> ActionRegistry:
        log = logging.getLogger("ai_vtuber.action_tuner")
        atoms = ActionRegistry._parse_atoms(
            self._documents.get("atoms", {}).get("atoms", ()), log,
        )
        profiles = self._documents.get(
            "expression_tuning", {},
        ).get("expressions", {})
        if isinstance(profiles, dict):
            atoms = {
                atom_id: replace(
                    atom,
                    expression_file=str(profiles[atom_id].get("file", "")),
                    fade_seconds=max(
                        0.0, min(2.0, float(profiles[atom_id].get("fade_seconds", 0.25))),
                    ),
                    repeat_count=max(
                        1, min(6, int(profiles[atom_id].get("repeat_count", 1))),
                    ),
                )
                if isinstance(profiles.get(atom_id), dict)
                else atom
                for atom_id, atom in atoms.items()
            }
        registry = ActionRegistry(
            atoms=atoms,
            macros=ActionRegistry._parse_macros(
                self._documents.get("macros", {}).get("macros", ()), log,
            ),
            curves=ActionRegistry._parse_curves(
                self._documents.get("curves", {}).get("curves", ()), log,
            ),
            composition_layers=ActionRegistry._parse_composition(
                self._documents.get("composition", {}), log,
            ),
            require_verified=False,
            logger=log,
        )
        registry._rebuild_enabled_sets()
        return registry

    def _controller(self, registry: ActionRegistry) -> PyVTSController:
        settings = self._settings
        return PyVTSController(
            str(settings.get("vts_model_hint", settings.get("model_name", ""))),
            self._settings_dir.parent / "vts_token.txt",
            hotkeys=dict(settings.get("hotkeys", {})),
            required_active_expression_prefixes=tuple(
                settings.get("required_active_expression_prefixes", ()),
            ),
            toggle_actions=tuple(settings.get("toggle_actions", ())),
            natural_motion=dict(settings.get("natural_motion", {})),
            gesture_curves=registry.curves,
            expression_profiles={
                atom.action_id: {
                    "file": atom.expression_file,
                    "fade_seconds": atom.fade_seconds,
                }
                for atom in registry.atoms.values()
                if atom.executor == "hotkey" and atom.expression_file
            },
            logger=logging.getLogger("ai_vtuber.action_tuner"),
        )

    def _start_preview(self, target: dict[str, Any]) -> None:
        if self._preview_busy:
            self.toast.emit("当前演示尚未结束", "warning")
            return
        if not self._preview_allowed():
            self.toast.emit("请先结束直播，再使用动作演示", "warning")
            return
        if not self._config_path:
            self.toast.emit("请先载入角色配置", "warning")
            return
        self._preview_busy = True
        self._preview_status = "正在连接 VTS…"
        self.previewChanged.emit()

        def worker() -> None:
            try:
                asyncio.run(self._preview_async(target))
            except Exception as exc:
                self._previewResult.emit(False, str(exc))
            else:
                self._previewResult.emit(True, "演示完成")

        threading.Thread(target=worker, name="vts-action-preview", daemon=True).start()

    @Slot()
    def previewSelected(self) -> None:
        if self._selected:
            self._start_preview({"type": "selected", "key": self._selected_key})

    @Slot(str, str, str, str, str, str)
    def previewSemantic(
        self, emotion: str, intent: str, intensity: str, style: str,
        motion: str, motion_intensity: str,
    ) -> None:
        self._start_preview({
            "type": "semantic", "emotion": emotion, "intent": intent,
            "intensity": intensity, "style": style, "motion": motion,
            "motion_intensity": motion_intensity,
        })

    async def _preview_atom(
        self, controller: PyVTSController, registry: ActionRegistry, atom_id: str,
    ) -> None:
        atom = registry.atoms.get(atom_id)
        if atom is None:
            raise RuntimeError(f"找不到动作：{atom_id}")
        if atom.executor == "curve":
            await controller.trigger_gesture(atom.curve_id)
            curve = registry.curves.get(atom.curve_id, {})
            await asyncio.sleep(float(curve.get("duration_seconds", 1.0)) + 0.25)
        else:
            repeats = atom.repeat_count if atom.type == "expression_hotkey" else 1
            for repeat_index in range(repeats):
                await controller.trigger_action(atom.action_id)
                if atom.mode == "toggle":
                    await asyncio.sleep(max(0.6, atom.default_hold_seconds))
                    await controller.trigger_action(atom.action_id)
                if repeat_index + 1 < repeats:
                    await asyncio.sleep(0.18)

    async def _preview_steps(
        self, controller: PyVTSController, registry: ActionRegistry,
        steps: list[dict[str, Any]],
    ) -> None:
        started = asyncio.get_running_loop().time()
        toggled: list[str] = []
        for step in sorted(steps, key=lambda item: float(item.get("at_seconds", 0.0))):
            delay = float(step.get("at_seconds", 0.0)) - (
                asyncio.get_running_loop().time() - started
            )
            if delay > 0:
                await asyncio.sleep(delay)
            atom = registry.atoms.get(str(step.get("atom", "")))
            if atom is None:
                continue
            if atom.executor == "curve":
                await controller.trigger_gesture(atom.curve_id)
            else:
                await controller.trigger_action(atom.action_id)
                if atom.mode == "toggle":
                    toggled.append(atom.action_id)
        await asyncio.sleep(2.8)
        for action_id in reversed(toggled):
            await controller.trigger_action(action_id)

    async def _preview_async(self, target: dict[str, Any]) -> None:
        registry = self._draft_registry()
        controller = self._controller(registry)
        dispatcher: ActionDispatcher | None = None
        restore_expressions: dict[Path, dict[str, Any]] = {}
        try:
            if self._model_dir is not None:
                profiles = self._documents.get("expression_tuning", {}).get(
                    "expressions", {},
                )
                if isinstance(profiles, dict):
                    for profile in profiles.values():
                        if not isinstance(profile, dict):
                            continue
                        filename = Path(str(profile.get("file", ""))).name
                        target_path = self._model_dir / filename
                        if filename.endswith(".exp3.json") and target_path.is_file():
                            restore_expressions[target_path] = _json_read(target_path)
                    materialize_expression_tuning(
                        self._documents.get("expression_tuning", {}),
                        self._model_dir,
                        backup=False,
                    )
            await controller.prepare()
            if target["type"] == "semantic":
                style = target.get("style") or None
                intent = PerformanceIntent.parse(".".join(filter(None, (
                    target["emotion"], target["intent"], target["intensity"], style,
                ))))
                motion = PhysicalMotion.parse(
                    f"{target['motion']}.{target['motion_intensity']}"
                ) if target.get("motion") else None
                if intent is None:
                    raise RuntimeError("ACT 组合无效")
                markers = [ActionMarker("act", intent.key, intent=intent)]
                if motion is not None:
                    markers.append(ActionMarker("motion", motion.key, motion=motion))
                dispatcher = ActionDispatcher(
                    controller.trigger_action, registry.logger, controller.supports_action,
                    registry=registry, trigger_gesture=controller.trigger_gesture,
                    reset_gestures=controller.reset_gestures,
                    reset_expressions=controller.reset_model_expressions,
                )
                await dispatcher.start()
                dispatcher.submit_many(tuple(markers))
                await asyncio.sleep(4.2)
                dispatcher.end_turn()
                await asyncio.sleep(0.4)
                return
            key = str(target["key"])
            parts = key.split(":", 2)
            if parts[0] == "atom":
                await self._preview_atom(controller, registry, parts[1])
            elif parts[0] == "curve":
                await controller.trigger_gesture(parts[1])
                await asyncio.sleep(
                    float(registry.curves[parts[1]].get("duration_seconds", 1.0)) + 0.25
                )
            elif parts[0] == "macro":
                macro = registry.macros.get(parts[1])
                if macro is None:
                    raise RuntimeError(f"找不到组合：{parts[1]}")
                await self._preview_steps(controller, registry, [
                    {
                        "atom": step.atom_id, "at_seconds": step.at_seconds,
                        "hold_seconds": step.hold_seconds,
                    }
                    for step in macro.steps
                ])
            elif parts[0] == "layer":
                layer = registry.composition_layers.get(parts[1], {}).get(parts[2])
                if layer is None:
                    raise RuntimeError(f"找不到语义层：{parts[2]}")
                if parts[1] == "intensity":
                    intent = PerformanceIntent("warm", "greet", parts[2])
                    resolved = registry.resolve(intent)
                    if resolved is None:
                        raise RuntimeError(f"强度层无法组成演示：{parts[2]}")
                    await self._preview_steps(controller, registry, [
                        {
                            "atom": step.atom_id,
                            "at_seconds": step.at_seconds,
                            "hold_seconds": step.hold_seconds,
                        }
                        for step in resolved.macro.steps
                    ])
                else:
                    await self._preview_steps(controller, registry, [
                        {"atom": step.atom_id, "at_seconds": step.at_seconds}
                        for step in layer.steps
                    ])
            elif key == "natural:idle":
                await asyncio.sleep(5.0)
            elif key == "idle:performance":
                settings = IdlePerformanceSettings.from_mapping(
                    self._settings.get("idle_performance", {}),
                )
                event = IdlePerformancePlanner(settings).choose(registry)
                if event is None:
                    raise RuntimeError("空闲表情和动作池均为空")
                async def preview_expression() -> None:
                    if event.expression is None:
                        return
                    for repeat_index in range(event.expression_repeats):
                        await controller.trigger_action(event.expression.action_id)
                        await asyncio.sleep(event.expression_hold_seconds)
                        if controller.is_action_active(event.expression.action_id):
                            await controller.trigger_action(event.expression.action_id)
                        if repeat_index + 1 < event.expression_repeats:
                            await asyncio.sleep(0.18)

                async def preview_motion() -> None:
                    if event.motion is None:
                        return
                    curve = registry.curves.get(event.motion.curve_id, {})
                    duration = max(
                        0.1, float(curve.get("duration_seconds", 1.0)),
                    )
                    for repeat_index in range(event.motion_repeats):
                        await controller.trigger_gesture(
                            event.motion.curve_id, event.motion_scale,
                        )
                        await asyncio.sleep(duration)
                        if repeat_index + 1 < event.motion_repeats:
                            await asyncio.sleep(0.12)

                await asyncio.gather(preview_expression(), preview_motion())
        finally:
            if dispatcher is not None:
                await dispatcher.close()
            if restore_expressions:
                for path, value in restore_expressions.items():
                    atomic_write_json(path, value, backup=False)
                if getattr(controller, "_vts", None) is not None:
                    try:
                        await controller._load_model()
                    except Exception:
                        registry.logger.exception(
                            "VTS expression preview restore reload failed",
                        )
            await controller.close()

    @Slot(bool, str)
    def _finish_preview(self, success: bool, message: str) -> None:
        self._preview_busy = False
        self._preview_status = message if success else f"演示失败 · {message}"
        self.previewChanged.emit()
        self.toast.emit(self._preview_status, "success" if success else "error")
