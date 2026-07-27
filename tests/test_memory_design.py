import json
import io
from datetime import datetime, timedelta, timezone
import urllib.error
from unittest.mock import patch

import pytest

from ai_vtuber.chat_input import ChatMessage
from ai_vtuber.config import Settings
from ai_vtuber.llm_engine_core import DoubaoLLMEngine
from ai_vtuber.memory import MemoryStore
from ai_vtuber.memory_maintenance import (
    DoubaoMemoryLLM,
    MemoryAPIError,
    MemoryMaintainer,
)


def message(
    session_id: str,
    message_id: str,
    user_id: str,
    nickname: str,
    text: str,
) -> ChatMessage:
    return ChatMessage(
        nickname,
        text,
        platform="bilibili",
        room_id="100",
        user_id=user_id,
        message_id=message_id,
        session_id=session_id,
    )


class RecordingMemoryLLM:
    def __init__(self):
        self.calls = []

    def extract(self, owner_id, messages, existing_memories):
        self.calls.append((owner_id, messages, existing_memories))
        first = messages[0]
        return {
            "owner_id": owner_id,
            "changes": [
                {
                    "action": "remember",
                    "kind": "preference",
                    "content": f"{owner_id} 喜欢草莓蛋糕",
                    "importance": 4,
                    "confidence": 0.95,
                    "ttl_days": None,
                    "evidence_message_ids": [first["message_id"]],
                    "related_memory_ids": [],
                }
            ],
        }


def test_session_context_is_scoped_to_current_uid(tmp_path):
    store = MemoryStore(tmp_path / "memory.sqlite3")
    session_id = store.start_session("synthetic-profile", "100")
    first = message(session_id, "m1", "u1", "甲", "我喜欢草莓蛋糕")
    second = message(session_id, "m2", "u2", "乙", "我喜欢巧克力")
    current = message(session_id, "m3", "u1", "甲", "你还记得吗")
    for item, reply in ((first, "记得"), (second, "好的")):
        store.record_message(item)
        store.record_reply(item.message_id, reply)
    store.record_message(current)

    context = store.build_reply_context(current, "synthetic-profile")

    assert context["recent_dialogue"] == [
        {"viewer": "我喜欢草莓蛋糕", "assistant": "记得"}
    ]
    assert context["viewer_memories"] == []
    store.close()


def test_recent_dialogue_crosses_sessions_but_stays_uid_profile_and_24h_scoped(
    tmp_path,
):
    store = MemoryStore(tmp_path / "memory.sqlite3")
    now = datetime.now(timezone.utc)

    history_session = store.start_session("SyntheticProfile", "100")
    history = (
        ("old", "超过一天", "旧回复", "u1", 25),
        ("r1", "二十三小时前", "回复一", "u1", 23),
        ("r2", "两小时前", "回复二", "u1", 2),
        ("r3", "一小时前", "回复三", "u1", 1),
        ("other-user", "其他观众", "其他回复", "u2", 0.5),
    )
    for message_id, viewer_text, reply, user_id, hours_ago in history:
        item = message(
            history_session,
            message_id,
            user_id,
            "测试观众",
            viewer_text,
        )
        store.record_message(item)
        store.record_reply(item.message_id, reply)
        created_at = (now - timedelta(hours=hours_ago)).isoformat(
            timespec="seconds"
        )
        store.connection.execute(
            "UPDATE live_messages SET created_at=? WHERE message_id=?",
            (created_at, message_id),
        )
    store.finish_session(history_session)

    other_profile_session = store.start_session("OtherProfile", "100")
    other_profile = message(
        other_profile_session,
        "other-profile",
        "u1",
        "测试观众",
        "其他角色的对话",
    )
    store.record_message(other_profile)
    store.record_reply(other_profile.message_id, "不应召回")
    store.finish_session(other_profile_session)

    current_session = store.start_session("SyntheticProfile", "100")
    current = message(
        current_session,
        "current",
        "u1",
        "测试观众",
        "今天第一次在新场次发言",
    )
    store.record_message(current)
    context = store.build_reply_context(
        current,
        "SyntheticProfile",
        recent_turns=2,
    )

    assert context["recent_dialogue"] == [
        {"viewer": "两小时前", "assistant": "回复二"},
        {"viewer": "一小时前", "assistant": "回复三"},
    ]
    store.close()


def test_stale_live_session_can_be_recovered_for_manual_maintenance(tmp_path):
    store = MemoryStore(tmp_path / "memory.sqlite3")
    session_id = store.start_session("synthetic-profile", "100")

    assert store.recover_interrupted_sessions("synthetic-profile") == 1
    assert store.session(session_id)["state"] == "interrupted"
    assert store.latest_maintainable_session("synthetic-profile") == session_id
    store.close()


def test_live_session_uses_an_immutable_long_term_memory_snapshot(tmp_path):
    store = MemoryStore(tmp_path / "memory.sqlite3")
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    store.connection.execute(
        """
        INSERT INTO memories_v2(
            profile_id, scope, owner_id, kind, content, importance, confidence,
            status, source_session_id, source_message_ids_json, created_at, updated_at
        ) VALUES (
            'synthetic-profile', 'user', 'bilibili:u1', 'preference', '喜欢草莓',
            4, 0.95, 'confirmed', 'seed', '[]', ?, ?
        )
        """,
        (now, now),
    )
    store.connection.commit()
    first_session = store.start_session("synthetic-profile", "100")
    store.connection.execute(
        "UPDATE memories_v2 SET content='喜欢巧克力', updated_at=?",
        (now,),
    )
    store.connection.commit()
    second_session = store.start_session("synthetic-profile", "100")

    first_snapshot = store.recall(
        "synthetic-profile", "bilibili:u1", "喜欢", first_session
    )
    second_snapshot = store.recall(
        "synthetic-profile", "bilibili:u1", "喜欢", second_session
    )

    assert first_snapshot[0].content == "喜欢草莓"
    assert second_snapshot[0].content == "喜欢巧克力"
    store.close()


def test_end_of_session_maintenance_is_uid_scoped_atomic_and_idempotent(tmp_path):
    store = MemoryStore(tmp_path / "memory.sqlite3")
    session_id = store.start_session("synthetic-profile", "100")
    for item in (
        message(session_id, "m1", "u1", "甲", "我喜欢草莓蛋糕"),
        message(session_id, "m2", "u2", "乙", "我喜欢草莓蛋糕"),
    ):
        store.record_message(item)
        store.record_reply(item.message_id, "知道啦")
    store.finish_session(session_id)
    llm = RecordingMemoryLLM()
    maintainer = MemoryMaintainer(store, llm, "synthetic-profile")

    first_result = maintainer.run(session_id)
    second_result = maintainer.run(session_id)

    assert first_result.change_count == 2
    assert second_result.skipped is True
    assert {call[0] for call in llm.calls} == {"bilibili:u1", "bilibili:u2"}
    assert len(store.existing_memories("synthetic-profile", "bilibili:u1")) == 1
    assert len(store.existing_memories("synthetic-profile", "bilibili:u2")) == 1
    assert store.session(session_id)["state"] == "maintained"
    store.close()


def test_operator_can_create_edit_soft_delete_and_restore_viewer_memory(tmp_path):
    store = MemoryStore(tmp_path / "memory.sqlite3")
    session_id = store.start_session("SyntheticProfile", "100")
    item = message(session_id, "m1", "u1", "测试观众", "我喜欢草莓")
    store.record_message(item)
    store.record_reply(item.message_id, "记住啦")
    store.finish_session(session_id)

    memory_id = store.create_manual_memory(
        "SyntheticProfile",
        "bilibili:u1",
        "preference",
        "喜欢草莓",
        4,
        1.0,
        operator_locked=True,
    )
    viewers = store.viewer_profiles("SyntheticProfile")
    active = store.viewer_memories("SyntheticProfile", "bilibili:u1")

    assert viewers == [
        {
            "owner_id": "bilibili:u1",
            "nickname": "测试观众",
            "message_count": 1,
            "last_seen": viewers[0]["last_seen"],
            "memory_count": 1,
        }
    ]
    assert active[0]["id"] == memory_id
    assert active[0]["operator_locked"] == 1

    store.update_manual_memory(
        "SyntheticProfile",
        memory_id,
        "preference",
        "喜欢草莓蛋糕",
        5,
        0.98,
        operator_locked=False,
    )
    updated = store.viewer_memories("SyntheticProfile", "bilibili:u1")[0]
    assert updated["content"] == "喜欢草莓蛋糕"
    assert updated["importance"] == 5
    assert updated["operator_locked"] == 0

    store.set_manual_memory_status("SyntheticProfile", memory_id, "deleted")
    assert store.viewer_memories("SyntheticProfile", "bilibili:u1") == []
    deleted = store.viewer_memories(
        "SyntheticProfile",
        "bilibili:u1",
        include_inactive=True,
    )[0]
    assert deleted["status"] == "deleted"

    store.set_manual_memory_status("SyntheticProfile", memory_id, "confirmed")
    restored = store.viewer_memories("SyntheticProfile", "bilibili:u1")[0]
    assert restored["status"] == "confirmed"
    assert restored["operator_locked"] == 1
    actions = [
        row["action"]
        for row in store.connection.execute(
            "SELECT action FROM memory_change_log ORDER BY id"
        )
    ]
    assert actions == [
        "operator_create",
        "operator_update",
        "operator_delete",
        "operator_restore",
    ]
    store.close()


def test_operator_locked_memory_cannot_be_changed_by_automatic_maintenance(tmp_path):
    class DeleteLockedMemoryLLM:
        def extract(self, owner_id, messages, existing_memories):
            return {
                "owner_id": owner_id,
                "changes": [
                    {
                        "action": "delete",
                        "kind": "boundary",
                        "content": "删除锁定记忆",
                        "importance": 5,
                        "confidence": 0.99,
                        "ttl_days": None,
                        "evidence_message_ids": [messages[0]["message_id"]],
                        "related_memory_ids": [existing_memories[0]["id"]],
                    }
                ],
            }

    store = MemoryStore(tmp_path / "memory.sqlite3")
    memory_id = store.create_manual_memory(
        "SyntheticProfile",
        "bilibili:u1",
        "boundary",
        "不要讨论真实住址",
        5,
        1.0,
        operator_locked=True,
    )
    session_id = store.start_session("SyntheticProfile", "100")
    item = message(session_id, "m1", "u1", "测试观众", "普通弹幕")
    store.record_message(item)
    store.record_reply(item.message_id, "普通回复")
    store.finish_session(session_id)

    result = MemoryMaintainer(
        store,
        DeleteLockedMemoryLLM(),
        "SyntheticProfile",
    ).run(session_id)

    assert result.change_count == 0
    remaining = store.viewer_memories("SyntheticProfile", "bilibili:u1")
    assert remaining[0]["id"] == memory_id
    assert remaining[0]["status"] == "confirmed"
    assert store.apply_maintenance(
        "synthetic-direct-apply",
        session_id,
        "SyntheticProfile",
        [
            {
                "owner_id": "bilibili:u1",
                "action": "delete",
                "kind": "boundary",
                "content": "绕过维护校验也不能删除",
                "importance": 5,
                "confidence": 1.0,
                "expires_at": None,
                "evidence_message_ids": ["m1"],
                "related_memory_ids": [memory_id],
            }
        ],
    ) == 0
    assert store.viewer_memories(
        "SyntheticProfile",
        "bilibili:u1",
    )[0]["status"] == "confirmed"
    store.close()


def test_invalid_evidence_keeps_all_long_term_memory_unmodified(tmp_path):
    class InvalidEvidenceLLM:
        def extract(self, owner_id, messages, existing_memories):
            evidence_id = (
                messages[0]["message_id"]
                if owner_id == "bilibili:u1"
                else "other-viewer-message"
            )
            return {
                "owner_id": owner_id,
                "changes": [
                    {
                        "action": "remember",
                        "kind": "fact",
                        "content": "无证据事实",
                        "importance": 5,
                        "confidence": 0.99,
                        "ttl_days": None,
                        "evidence_message_ids": [evidence_id],
                        "related_memory_ids": [],
                    }
                ],
            }

    store = MemoryStore(tmp_path / "memory.sqlite3")
    session_id = store.start_session("synthetic-profile", "100")
    item = message(session_id, "m1", "u1", "甲", "普通弹幕")
    store.record_message(item)
    store.record_reply(item.message_id, "普通回复")
    other = message(session_id, "m2", "u2", "乙", "另一条普通弹幕")
    store.record_message(other)
    store.record_reply(other.message_id, "另一条普通回复")
    store.finish_session(session_id)

    with pytest.raises(ValueError, match="evidence"):
        MemoryMaintainer(store, InvalidEvidenceLLM(), "synthetic-profile").run(session_id)

    assert store.existing_memories("synthetic-profile", "bilibili:u1") == []
    assert store.existing_memories("synthetic-profile", "bilibili:u2") == []
    assert store.latest_maintenance_summary("synthetic-profile")["state"] == "pending_retry"
    store.close()


def test_main_llm_request_uses_one_cached_root_and_uid_scoped_dynamic_tail():
    engine = DoubaoLLMEngine(
        "test-key",
        "https://example.invalid/api/v3",
        "doubao-seed-2-0-lite-260428",
        system_prompt="固定人设",
    )
    first = ChatMessage(
        "甲", "你好", "bilibili", "100", "u1", "m1", "session-1"
    )
    second = ChatMessage(
        "乙", "晚上好", "bilibili", "100", "u2", "m2", "session-1"
    )
    context = {
        "recent_dialogue": [{"viewer": "上句话", "assistant": "上次回复"}],
        "viewer_memories": [{"id": 1, "content": "喜欢草莓蛋糕"}],
        "live_state": {},
    }
    engine.set_semantic_actions_enabled(True)

    prefix = engine.prefix_cache_preview(now=1000)
    assert prefix["input"] == [{"role": "system", "content": engine.prefix_content()}]
    assert prefix["caching"] == {"type": "enabled", "prefix": True}
    assert prefix["store"] is True
    assert prefix["expire_at"] == 1000 + 43200

    engine._prefix_response_id = "resp-role-prefix"
    first_request = engine.request_preview(first, context)
    second_request = engine.request_preview(second, {})

    assert first_request["previous_response_id"] == "resp-role-prefix"
    assert second_request["previous_response_id"] == "resp-role-prefix"
    assert len(first_request["input"]) == len(second_request["input"]) == 1
    assert first_request["input"][0]["role"] == "user"
    assert all(item["role"] != "system" for item in first_request["input"])
    dynamic = json.loads(first_request["input"][0]["content"])
    assert dynamic == {
        "n": "甲",
        "h": [["上句话", "上次回复"]],
        "m": [["memory", "喜欢草莓蛋糕"]],
        "q": "你好",
    }
    assert "n=viewer nickname" in engine.prefix_content()
    assert "h=[[viewer text,your reply],...]" in engine.prefix_content()
    assert "m=[[kind,fact],...]" in engine.prefix_content()
    assert "Identity isolation is local" in engine.prefix_content()
    assert "<MOTION:motion.intensity>" in engine.prefix_content()
    assert "ACT and MOTION" in engine.prefix_content()
    assert "mot_nod_normal" not in engine.prefix_content()
    assert "head_nod_normal" not in engine.prefix_content()
    assert all(
        field not in dynamic
        for field in (
            "viewer",
            "live_state",
            "recent_viewer_dialogue",
            "viewer_memories",
            "message",
        )
    )
    assert "u1" not in first_request["input"][0]["content"]
    assert "u2" not in first_request["input"][0]["content"]
    assert "bilibili" not in first_request["input"][0]["content"]
    assert '"id"' not in first_request["input"][0]["content"]
    assert "importance" not in first_request["input"][0]["content"]
    assert "固定人设" not in first_request["input"][0]["content"]
    assert json.loads(second_request["input"][0]["content"]) == {
        "n": "乙",
        "q": "晚上好",
    }
    assert first_request["stream"] is True
    assert "api_key" not in first_request


def test_compact_dynamic_input_preserves_content_and_only_sends_nonempty_state():
    engine = DoubaoLLMEngine(
        "test-key",
        "https://example.invalid/api/v3",
        "doubao-seed-2-0-lite-260428",
    )
    message = ChatMessage(
        "测试观众",
        "不过今天出不了门，只能继续干活",
        "bilibili",
        "synthetic-room",
        "synthetic-user",
        "m1",
        "s1",
    )
    context = {
        "recent_dialogue": [
            {"viewer": "早上好", "assistant": "早上好呀！"},
            {"viewer": "今天天气确实不错", "assistant": "很适合散步呀！"},
        ],
        "viewer_memories": [
            {
                "id": 1,
                "kind": "relationship",
                "content": "测试观众向 AI VTuber 表达了喜欢",
                "importance": 3,
            }
        ],
        "live_state": {"topic": "代码调试"},
    }

    dynamic = json.loads(engine._dynamic_input(message, context))
    assert dynamic == {
        "n": "测试观众",
        "h": [
            ["早上好", "早上好呀！"],
            ["今天天气确实不错", "很适合散步呀！"],
        ],
        "m": [["relationship", "测试观众向 AI VTuber 表达了喜欢"]],
        "s": {"topic": "代码调试"},
        "q": "不过今天出不了门，只能继续干活",
    }


def test_main_llm_refuses_uncached_live_turns():
    engine = DoubaoLLMEngine(
        "test-key",
        "https://example.invalid/api/v3",
        "doubao-seed-2-0-lite-260428",
    )
    item = ChatMessage("甲", "你好", "bilibili", "100", "u1", "m1", "s1")

    with pytest.raises(RuntimeError, match="refusing an uncached live request"):
        engine.request_preview(item, {})


def test_prefix_cache_create_and_delete_use_responses_api():
    engine = DoubaoLLMEngine(
        "test-key",
        "https://example.invalid/api/v3",
        "doubao-seed-2-0-lite-260428",
        system_prompt="固定人设" * 200,
    )
    requests = []

    def fake_urlopen(request, timeout):
        requests.append(request)
        if request.get_method() == "DELETE":
            return io.BytesIO(b'{"id":"resp-prefix","deleted":true}')
        return io.BytesIO(
            b'{"id":"resp-prefix","usage":{"input_tokens":321,'
            b'"input_tokens_details":{"cached_tokens":0},"output_tokens":0}}'
        )

    with patch("urllib.request.urlopen", side_effect=fake_urlopen):
        created = engine.prepare_prefix_cache()
        deleted = engine.delete_prefix_cache()

    create_payload = json.loads(requests[0].data.decode("utf-8"))
    assert create_payload["caching"] == {"type": "enabled", "prefix": True}
    assert create_payload["store"] is True
    assert create_payload["input"][0]["role"] == "system"
    assert "stream" not in create_payload
    assert created["response_id"] == "resp-prefix"
    assert created["usage"]["input_tokens"] == 321
    assert requests[1].get_method() == "DELETE"
    assert requests[1].full_url.endswith("/responses/resp-prefix")
    assert deleted == {"deleted": True, "response_id": "resp-prefix"}
    assert engine.prefix_response_id == ""


def test_memory_model_has_one_configured_route():
    settings = Settings()
    assert settings.memory_llm_model == "doubao-seed-2-0-mini-260428"
    assert settings.memory_llm_thinking == "disabled"


def test_blank_memory_base_url_falls_back_to_ark(monkeypatch):
    monkeypatch.setenv("ARK_BASE_URL", "https://ark.example/api/v3")
    monkeypatch.setenv("MEMORY_LLM_BASE_URL", "")

    assert Settings.from_env().memory_llm_base_url == "https://ark.example/api/v3"


def test_recent_dialogue_turn_setting_is_clamped_to_ui_range(monkeypatch):
    monkeypatch.setenv("MEMORY_RECENT_DIALOGUE_TURNS", "1")
    assert Settings.from_env().memory_recent_dialogue_turns == 2
    monkeypatch.setenv("MEMORY_RECENT_DIALOGUE_TURNS", "99")
    assert Settings.from_env().memory_recent_dialogue_turns == 10


def test_memory_api_permission_error_is_structured():
    response = io.BytesIO(
        json.dumps(
            {
                "error": {
                    "code": "AccessDenied",
                    "message": "No access to the requested resource",
                }
            }
        ).encode("utf-8")
    )
    error = urllib.error.HTTPError(
        "https://ark.example/api/v3/responses",
        403,
        "Forbidden",
        None,
        response,
    )
    llm = DoubaoMemoryLLM(
        "secret",
        "https://ark.example/api/v3",
        model="restricted-model",
    )

    with patch("urllib.request.urlopen", side_effect=error):
        with pytest.raises(MemoryAPIError) as captured:
            llm.extract(
                "bilibili:u1",
                [{"message_id": "m1", "message_text": "你好", "assistant_text": "你好"}],
                [],
            )

    assert captured.value.http_status == 403
    assert captured.value.code == "AccessDenied"
