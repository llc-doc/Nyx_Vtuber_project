import json

from ai_vtuber.live_console import (
    LiveConsoleBackend,
    _missing_api_credentials,
    _write_env_values,
    discover_model_profiles,
)
from pathlib import Path
from unittest.mock import patch


def test_env_update_preserves_secrets_and_removes_updated_duplicates(tmp_path):
    target = tmp_path / ".env"
    target.write_text(
        "API_SECRET=keep-me\nTTS_OUTPUT_VOLUME=1\nTTS_OUTPUT_VOLUME=0.5\n# note\n",
        encoding="utf-8",
    )
    _write_env_values(target, {"TTS_OUTPUT_VOLUME": "0.7", "SONG_OUTPUT_VOLUME": "0.8"})
    text = target.read_text(encoding="utf-8")
    assert "API_SECRET=keep-me" in text
    assert text.count("TTS_OUTPUT_VOLUME=") == 1
    assert "TTS_OUTPUT_VOLUME=0.7" in text
    assert "SONG_OUTPUT_VOLUME=0.8" in text


def test_model_profiles_expose_bound_context(tmp_path):
    action_file = tmp_path / "actions" / "test" / "atoms.json"
    action_file.parent.mkdir(parents=True)
    action_file.write_text('{"atoms":[]}', encoding="utf-8")
    (tmp_path / "test.json").write_text(json.dumps({
        "model_name": "test",
        "character_prompt": "synthetic persona",
        "memory_db": "data/memory_test.sqlite3",
        "hotkeys": {"smile": "Smile"},
        "toggle_actions": ["smile"],
        "action_registry": {
            "atoms_file": "actions/test/atoms.json",
        },
    }), encoding="utf-8")
    with patch("ai_vtuber.live_console.MODEL_SETTINGS_DIR", tmp_path):
        profiles = discover_model_profiles({})
    by_id = {profile["id"]: profile for profile in profiles}
    nyx = by_id["test"]
    assert nyx["personaReady"]
    assert nyx["actionCount"] > 0
    assert nyx["expressionCount"] > 0
    assert nyx["memory"].endswith("memory_test.sqlite3")


def test_api_credentials_follow_selected_cloud_routes():
    env = {
        "LLM_PROVIDER": "doubao",
        "TTS_PROVIDER": "aliyun_dashscope",
        "MEMORY_AUTO_MAINTAIN": "1",
    }
    assert _missing_api_credentials(env) == [
        "火山方舟 API Key",
        "阿里云 DashScope API Key",
    ]

    env["ARK_API_KEY"] = "ark-secret"
    env["DASHSCOPE_API_KEY"] = "dashscope-secret"
    assert _missing_api_credentials(env) == []


def test_local_routes_do_not_require_cloud_credentials():
    assert _missing_api_credentials(
        {
            "LLM_PROVIDER": "simulated",
            "TTS_PROVIDER": "kokoro",
            "MEMORY_AUTO_MAINTAIN": "0",
        }
    ) == []


def test_qml_exposes_single_memory_maintenance_route():
    qml = (
        Path(__file__).parents[1]
        / "src"
        / "ai_vtuber"
        / "ui"
        / "LiveConsole.qml"
    ).read_text(encoding="utf-8")
    assert "Doubao 2.0 Mini" in qml
    assert "手动整理未完成场次" in qml
    assert "liveBackend.maintainMemory()" in qml
    assert "实时记忆提取" not in qml


def test_qml_exposes_masked_api_setup_and_model_activation_help():
    qml = (
        Path(__file__).parents[1]
        / "src"
        / "ai_vtuber"
        / "ui"
        / "LiveConsole.qml"
    ).read_text(encoding="utf-8")
    assert "API 与云服务" in qml
    assert "TextInput.Password" in qml
    assert "liveBackend.saveApiSettings(" in qml
    assert "ModelNotOpen" in qml
    assert "AccessDenied" in qml
    assert "使用主回复模型" in qml


def test_qml_exposes_nyx_brand_themes_and_real_diagnostics():
    qml = (
        Path(__file__).parents[1]
        / "src"
        / "ai_vtuber"
        / "ui"
        / "LiveConsole.qml"
    ).read_text(encoding="utf-8")
    assert 'title: "Nyx Live 0.5"' in qml
    assert "NYX LIVE 0.5" in qml
    assert 'model: ["默认", "白天", "夜晚"]' in qml
    assert "liveBackend.setUiTheme" in qml
    assert "缓存、记忆与 LLM 请求透视" in qml
    assert "liveBackend.diagnosticsSummaryText" in qml
    assert 'text: "可读摘要"' in qml
    assert 'text: "原始 JSON"' in qml
    assert "liveBackend.diagnosticsText" in qml
    assert "liveBackend.temporaryCacheStatus" in qml
    assert "24 小时跨场次对话" in qml
    assert "liveBackend.recentDialogueTurns" in qml
    assert "liveBackend.setRecentDialogueTurns" in qml


def test_qml_exposes_separate_visual_action_tuner():
    root = Path(__file__).parents[1] / "src" / "ai_vtuber" / "ui"
    console = (root / "LiveConsole.qml").read_text(encoding="utf-8")
    tuner = (root / "ActionTunerWindow.qml").read_text(encoding="utf-8")
    assert 'text: "动作配置"' in console
    assert "actionTunerWindow.openForProfile" in console
    assert "flags: Qt.Window" in tuner
    assert "Canvas {" in tuner
    assert "actionTunerBackend.updateKeyframe" in tuner
    assert "actionTunerBackend.previewSelected()" in tuner
    assert "actionTunerBackend.previewSemantic(" in tuner
    assert 'actionTunerBackend.selected.kind === "idle_performance"' in tuner
    assert "actionTunerBackend.updateIdlePerformance(" in tuner
    assert 'actionTunerBackend.setIdlePoolEntry(' in tuner
    assert "function easeRatio(ratio)" in tuner
    assert "var samples = 28" in tuner
    assert "onClosing: function(closeEvent)" in tuner
    assert 'objectName: "unsavedClosePopup"' in tuner
    assert 'objectName: "saveCloseButton"' in tuner
    assert 'objectName: "discardCloseButton"' in tuner
    assert 'objectName: "cancelCloseButton"' in tuner
    assert "id: idleExpressionRepeats" in tuner
    assert "id: idleMotionRepeats" in tuner
    assert 'actionTunerBackend.selected.kind === "expression"' in tuner
    assert "actionTunerBackend.updateExpression(" in tuner
    assert "actionTunerBackend.updateExpressionParameter(" in tuner
    assert 'objectName: "expressionEnvelope"' in tuner
    assert 'objectName: "expressionParameterList"' in tuner
    assert "currentProfile.modelDir" in console


def test_cache_token_finder_handles_nested_provider_usage():
    assert LiveConsoleBackend._find_cached_tokens(
        {"input_tokens_details": {"cached_tokens": 321}}
    ) == 321
    assert LiveConsoleBackend._find_cached_tokens({}) == 0


def test_diagnostics_summary_explains_cache_hit_and_dynamic_uid_context():
    backend = LiveConsoleBackend()
    backend._env["BILIBILI_ROOM_ID"] = "synthetic-room"
    root_id = "resp_021784943064839274564af00b8ed8c9fdfc012f24960793a02c9"
    dynamic_payload = {
        "n": "测试观众",
        "h": [
            ["早上好", "早上好呀！"],
            ["今天天气不错", "很适合散步。"],
        ],
        "m": [["preference", "测试观众喜欢草莓"]],
        "q": "不过今天出不了门，只能继续干活",
    }
    backend._diagnostics = {
        "latest_live_turn": {
            "session_id": "synthetic-session",
            "owner_id": "bilibili:synthetic-user",
            "request": {
                "previous_response_id": root_id,
                "input": [
                    {
                        "role": "user",
                        "content": json.dumps(dynamic_payload, ensure_ascii=False),
                    }
                ],
            },
        },
        "temporary_cache": {
            "explicit_enabled": True,
            "response_id": root_id,
            "last_usage": {
                "input_tokens": 762,
                "output_tokens": 59,
                "input_tokens_details": {"cached_tokens": 592},
            },
            "last_cached_tokens": 592,
        },
    }

    summary = backend.diagnosticsSummaryText
    assert "已命中角色前缀缓存" in summary
    assert "命中对象：角色 system 前缀" in summary
    assert "<MOTION:motion.intensity> 可见身体动作协议" in summary
    assert "已缓存输入：592 tokens（77.7%）" in summary
    assert "未缓存输入：170 tokens" in summary
    assert "与缓存根一致" in summary
    assert "观众昵称（已发送为 n）：测试观众" in summary
    assert (
        "本地路由（未发送给 LLM）：bilibili:synthetic-user；"
        "房间 synthetic-room"
    ) in summary
    assert "紧凑协议：n=昵称、h=最近对话、m=长期记忆" in summary
    assert "平台、UID、房间号只用于本地隔离与路由，不发送给 LLM" in summary
    assert "不过今天出不了门，只能继续干活" in summary
    assert (
        "最近对话（仅当前 UID，跨场次回看 24 小时，"
        "最多 2 组；本次召回 2 组）"
    ) in summary
    assert "[preference] 测试观众喜欢草莓" in summary
    assert backend.temporaryCacheStatus == "已命中 592/762 tokens（77.7%）"


def test_recent_dialogue_turn_ui_setting_is_clamped_before_live():
    backend = LiveConsoleBackend()
    backend.setRecentDialogueTurns(1)
    assert backend.recentDialogueTurns == 2
    assert backend._env["MEMORY_RECENT_DIALOGUE_TURNS"] == "2"
    backend.setRecentDialogueTurns(99)
    assert backend.recentDialogueTurns == 10
    assert backend._env["MEMORY_RECENT_DIALOGUE_TURNS"] == "10"


def test_reset_context_sends_nothing_to_llm_and_creates_no_cache(tmp_path):
    backend = LiveConsoleBackend()
    profile = {
        "id": "synthetic-profile",
        "name": "synthetic-profile",
        "modelReady": True,
        "modelDir": str(tmp_path / "model"),
        "hint": "synthetic",
        "actionCount": 3,
        "expressionCount": 2,
        "memory": str(tmp_path / "memory.sqlite3"),
    }
    backend._profiles = [profile]
    backend._selected_profile = profile["id"]

    with (
        patch.object(backend, "_save_operator_settings"),
        patch(
            "urllib.request.urlopen",
            side_effect=AssertionError("reset must not call a remote API"),
        ),
    ):
        backend.prepareContext()

    diagnostics = json.loads(backend.diagnosticsText)
    assert diagnostics["phase"] == "context_reset"
    assert diagnostics["reset_behavior"]["sends_to_llm"] is False
    assert diagnostics["temporary_cache"]["explicit_enabled"] is False
