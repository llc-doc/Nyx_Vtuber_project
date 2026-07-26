import json
from pathlib import Path

import pytest

from ai_vtuber.action_registry import ActionRegistry
from ai_vtuber.action_tuner import ActionTunerBackend
from ai_vtuber.vts_controller import PyVTSController


def _write_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")


def _fixture_profile(root: Path) -> Path:
    actions = root / "actions" / "test"
    _write_json(actions / "atoms.json", {
        "atoms": [
            {
                "id": "motion",
                "display_name": "测试动作",
                "executor": "curve",
                "curve_id": "test_curve",
                "channel": "head_motion",
            },
            {
                "id": "smile",
                "display_name": "微笑",
                "type": "expression_hotkey",
                "executor": "hotkey",
                "action_id": "smile",
                "channel": "face",
                "mode": "toggle",
                "default_hold_seconds": 1.2,
            },
        ],
    })
    _write_json(actions / "curves.json", {
        "curves": [{
            "id": "test_curve",
            "duration_seconds": 2.0,
            "keyframes": [[0.0, {"head_x": 0.0}], [2.0, {"head_x": 1.0}]],
        }],
    })
    _write_json(actions / "macros.json", {"macros": []})
    _write_json(actions / "expression_tuning.json", {
        "version": 1,
        "expressions": {},
    })
    _write_json(actions / "composition.json", {
        "emotion_layers": {
            "happy": {"steps": [{"atom": "smile"}]},
        },
        "intent_layers": {},
        "intensity_layers": {"medium": {"hold_scale": 1.0}},
        "motion_layers": {},
    })
    profile = root / "test.json"
    _write_json(profile, {
        "model_name": "test",
        "action_registry": {
            "atoms_file": "actions/test/atoms.json",
            "curves_file": "actions/test/curves.json",
            "macros_file": "actions/test/macros.json",
            "composition_file": "actions/test/composition.json",
            "expression_tuning_file": "actions/test/expression_tuning.json",
        },
        "hotkeys": {"smile": "hotkey-smile"},
        "natural_motion": {
            "enabled": True,
            "amplitudes": {"head_x": 0.2},
            "weights": {"head": 0.3},
        },
    })
    return profile


def _fixture_model(root: Path) -> Path:
    model_dir = root / "model"
    _write_json(model_dir / "test.vtube.json", {
        "Hotkeys": [{
            "HotkeyID": "hotkey-smile",
            "Name": "Smile",
            "File": "smile.exp3.json",
        }],
    })
    _write_json(model_dir / "smile.exp3.json", {
        "Type": "Live2D Expression",
        "Parameters": [
            {"Id": "ParamMouthForm", "Value": 0.7, "Blend": "Add"},
        ],
    })
    return model_dir


def test_tuner_loads_every_action_family_and_saves_curve_draft(tmp_path):
    profile = _fixture_profile(tmp_path)
    backend = ActionTunerBackend(tmp_path)
    backend.loadProfile(str(profile))

    assert {"身体动作", "表情", "情绪层", "强度层", "自然摆动"} <= {
        item["group"] for item in backend.catalog
    }
    backend.selectItem("atom:motion")
    assert backend.selected["kind"] == "curve"
    backend.updateCurve(3.0, 1.4, -0.6, 0.8, "smoothstep", 72)
    backend.updateKeyframe(1, 3.0, "head_x", 0.7)
    backend.selectItem("idle:performance")
    backend.updateIdlePerformance(
        True, 5.0, 7.0, 14.0, 0.7, 0.9, 0.6,
        0.9, 1.4, 1.5, 3.2, 2, 3, 4,
    )
    backend.setIdlePoolEntry("expressions", "smile", True, 2.5)
    backend.setIdlePoolEntry("motions", "motion", True, 3.0)
    assert backend.dirty
    assert backend.save()

    saved = json.loads(
        (tmp_path / "actions" / "test" / "curves.json").read_text(encoding="utf-8")
    )["curves"][0]
    assert saved["duration_seconds"] == 3.0
    assert saved["scale"] == 1.4
    assert saved["input_min"] == -0.6
    assert saved["input_max"] == 0.8
    assert saved["easing"] == "smoothstep"
    assert saved["priority"] == 72
    assert (tmp_path / "actions" / "test" / "curves.json.bak").is_file()
    atom = json.loads(
        (tmp_path / "actions" / "test" / "atoms.json").read_text(encoding="utf-8")
    )["atoms"][0]
    assert atom["duration_seconds"] == 3.0
    assert atom["priority"] == 72
    profile_data = json.loads(profile.read_text(encoding="utf-8"))
    assert profile_data["idle_performance"]["interval_max_seconds"] == 14.0
    assert profile_data["idle_performance"]["expression_repeats"] == 2
    assert profile_data["idle_performance"]["motion_repeats"] == 3
    assert profile_data["idle_performance"]["expressions"] == [
        {"atom": "smile", "weight": 2.5},
    ]
    assert profile_data["idle_performance"]["motions"] == [
        {"atom": "motion", "weight": 3.0},
    ]


def test_registry_and_runtime_apply_curve_scale_range_and_easing():
    parsed = ActionRegistry._parse_curves([{
        "id": "curve",
        "duration_seconds": 2.0,
        "scale": 2.0,
        "input_min": -0.4,
        "input_max": 0.4,
        "easing": "ease_in",
        "keyframes": [[0.0, {"head_x": 0.0}], [2.0, {"head_x": 1.0}]],
    }], __import__("logging").getLogger("test"))
    curve = parsed["curve"]
    controller = PyVTSController(
        "test", natural_motion={"enabled": True}, gesture_curves=parsed,
    )
    controller._active_gestures = {
        "head_motion": {"curve": curve, "started": 10.0},
    }

    # At t=1, ease-in changes the interpolation ratio from .5 to .25;
    # scale 2 yields .5 and the configured input range clamps it to .4.
    assert controller._gesture_offsets(11.0)["head_x"] == pytest.approx(0.4)


def test_tuner_rejects_profile_outside_its_settings_root(tmp_path):
    outside = tmp_path.parent / "outside-action-tuner.json"
    _write_json(outside, {})
    backend = ActionTunerBackend(tmp_path)
    backend.loadProfile(str(outside))
    assert backend.catalog == []


def test_tuner_exposes_and_saves_real_expression_parameters(tmp_path):
    profile = _fixture_profile(tmp_path)
    model_dir = _fixture_model(tmp_path)
    backend = ActionTunerBackend(tmp_path)
    backend.loadProfile(str(profile), str(model_dir))

    backend.selectItem("atom:smile")
    assert backend.selected["kind"] == "expression"
    assert backend.selected["file"] == "smile.exp3.json"
    assert backend.selected["parameters"] == [{
        "id": "ParamMouthForm",
        "blend": "Add",
        "value": 0.7,
    }]

    backend.updateExpression(1.4, -0.8, 0.9, 0.5, 3, 1.8, 2.0, 65)
    backend.updateExpressionParameter("ParamMouthForm", 0.6)
    assert backend.save()

    saved = json.loads(
        (tmp_path / "actions" / "test" / "expression_tuning.json").read_text(
            encoding="utf-8",
        )
    )["expressions"]["smile"]
    assert saved == {
        "file": "smile.exp3.json",
        "strength": 1.4,
        "value_min": -0.8,
        "value_max": 0.9,
        "fade_seconds": 0.5,
        "repeat_count": 3,
        "parameter_values": {"ParamMouthForm": 0.6},
    }
    atom = json.loads(
        (tmp_path / "actions" / "test" / "atoms.json").read_text(encoding="utf-8")
    )["atoms"][1]
    assert atom["default_hold_seconds"] == 1.8
    assert atom["cooldown_seconds"] == 2.0
    assert atom["priority"] == 65
