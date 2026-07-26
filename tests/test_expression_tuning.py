import asyncio
import json
from pathlib import Path

import pytest

from ai_vtuber.expression_tuning import (
    discover_expression_files,
    materialize_expression_tuning,
    render_expression,
)
from ai_vtuber.vts_controller import PyVTSController


def _write_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")


def test_discovers_expression_files_from_vts_hotkeys(tmp_path):
    _write_json(tmp_path / "test.vtube.json", {
        "Hotkeys": [
            {"HotkeyID": "hotkey-smile", "Name": "Smile", "File": "smile.exp3.json"},
        ],
    })
    _write_json(tmp_path / "smile.exp3.json", {
        "Type": "Live2D Expression",
        "Parameters": [],
    })
    settings = {"hotkeys": {"smile": "hotkey-smile"}}

    assert discover_expression_files(settings, tmp_path) == {
        "smile": "smile.exp3.json",
    }


def test_render_expression_scales_and_clamps_parameter_values():
    template = {
        "Type": "Live2D Expression",
        "Parameters": [
            {"Id": "ParamA", "Value": 0.2, "Blend": "Add"},
            {"Id": "ParamB", "Value": -0.3, "Blend": "Multiply"},
        ],
    }
    rendered = render_expression(template, {
        "strength": 2.0,
        "value_min": -0.5,
        "value_max": 0.5,
        "parameter_values": {"ParamA": 0.4, "ParamB": -0.4},
    })

    assert rendered["Parameters"] == [
        {"Id": "ParamA", "Value": 0.5, "Blend": "Add"},
        {"Id": "ParamB", "Value": -0.5, "Blend": "Multiply"},
    ]
    assert template["Parameters"][0]["Value"] == 0.2


def test_materialize_expression_creates_one_time_original_backup(tmp_path):
    expression = tmp_path / "smile.exp3.json"
    original = {
        "Type": "Live2D Expression",
        "Parameters": [{"Id": "ParamSmile", "Value": 0.5, "Blend": "Add"}],
    }
    _write_json(expression, original)
    tuning = {
        "expressions": {
            "smile": {
                "file": "smile.exp3.json",
                "strength": 1.5,
                "value_min": -1.0,
                "value_max": 1.0,
                "parameter_values": {"ParamSmile": 0.6},
            },
        },
    }

    assert materialize_expression_tuning(tuning, tmp_path) == [expression]
    assert json.loads(
        expression.read_text(encoding="utf-8"),
    )["Parameters"][0]["Value"] == pytest.approx(0.9)
    backup = Path(str(expression) + ".ai-vtuner.bak")
    assert json.loads(backup.read_text(encoding="utf-8")) == original

    tuning["expressions"]["smile"]["strength"] = 1.0
    materialize_expression_tuning(tuning, tmp_path)
    assert json.loads(backup.read_text(encoding="utf-8")) == original


def test_controller_uses_direct_expression_request_and_configured_fade():
    class FakeVTS:
        def __init__(self):
            self.requests = []

        async def request(self, payload):
            self.requests.append(payload)
            return {"data": {}}

    async def exercise():
        controller = PyVTSController(
            "test",
            expression_profiles={
                "smile": {
                    "file": "smile.exp3.json",
                    "fade_seconds": 0.65,
                },
            },
        )
        fake = FakeVTS()
        controller._vts = fake
        await controller.trigger_action("smile")
        await controller.trigger_action("smile")

        assert controller.supports_action("smile")
        assert "smile" in controller.available_actions()
        assert [request["data"] for request in fake.requests] == [
            {
                "expressionFile": "smile.exp3.json",
                "fadeTime": 0.65,
                "active": True,
            },
            {
                "expressionFile": "smile.exp3.json",
                "fadeTime": 0.65,
                "active": False,
            },
        ]

    asyncio.run(exercise())
