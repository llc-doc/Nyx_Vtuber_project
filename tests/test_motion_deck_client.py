from __future__ import annotations

import asyncio
import json

import pytest

from ai_vtuber.config import Settings
from ai_vtuber.motion_deck_client import MotionDeckClient, MotionDeckUnavailable
from ai_vtuber.stage_runtime import StageEvent, StageReducer, StageState
from ai_vtuber.vts_controller import PyVTSController


def test_motion_deck_runtime_discovery_accepts_loopback_only(tmp_path):
    path = tmp_path / "runtime.json"
    path.write_text(json.dumps({
        "schema": "motiondeck-runtime-v1",
        "base_url": "http://127.0.0.1:17321",
        "token": "session-secret",
    }), encoding="utf-8")
    client = MotionDeckClient.discover(runtime_file=path)
    assert client.base_url == "http://127.0.0.1:17321"
    path.write_text(json.dumps({
        "schema": "motiondeck-runtime-v1",
        "base_url": "http://192.168.1.4:17321",
        "token": "unsafe",
    }), encoding="utf-8")
    with pytest.raises(MotionDeckUnavailable, match="unsafe"):
        MotionDeckClient.discover(runtime_file=path)


def test_motion_deck_settings_are_opt_in(monkeypatch, tmp_path):
    monkeypatch.setenv("MOTION_DECK_ENABLED", "1")
    monkeypatch.setenv("MOTION_DECK_RUNTIME_FILE", str(tmp_path / "runtime.json"))
    settings = Settings.from_env()
    assert settings.motion_deck_enabled is True
    assert settings.motion_deck_runtime_file == tmp_path / "runtime.json"


def test_rejected_or_cancelled_performance_returns_stage_floor_to_idle():
    reducer = StageReducer()
    state = StageState(session_id="session", floor="performing")
    for kind in ("performance.rejected", "performance.cancelled"):
        event = StageEvent.create(session_id="session", kind=kind, source="motion_deck")
        state = reducer.reduce(state, event)
        assert state.floor == "idle"


def test_nyx_yields_shared_motion_inputs_without_releasing_lipsync():
    class FakeVTS:
        def __init__(self):
            self.requests = []

        async def request(self, payload):
            self.requests.append(payload)
            return {"data": {}}

    async def exercise():
        controller = PyVTSController("test-model")
        fake = FakeVTS()
        controller._vts = fake
        controller._active_gestures["nod"] = {"started_at": 0.0}
        await controller.suspend_natural_motion()
        return controller, fake.requests

    controller, requests = asyncio.run(exercise())
    assert controller._natural_motion_task is None
    assert controller._active_gestures == {}
    assert len(requests) == 1
    payload = requests[0]
    assert payload["messageType"] == "InjectParameterDataRequest"
    values = payload["data"]["parameterValues"]
    identifiers = {item["id"] for item in values}
    assert {"AIHeadX", "AIHeadY", "AIBodyX", "AIBreath"} <= identifiers
    assert {"EyeOpenLeft", "EyeOpenRight", "MouthSmile"} <= identifiers
    assert "AIMouthOpen" not in identifiers
    assert all(item["weight"] == 0.0 for item in values)
