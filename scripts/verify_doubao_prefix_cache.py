"""Real, bounded acceptance test for the production Doubao prefix-cache route.

This script uses synthetic viewer identities and a temporary SQLite database.
It creates one role prefix, sends exactly ten live-style turns, verifies UID
isolation, reports real token usage, and deletes the remote prefix in finally.
"""

from __future__ import annotations

import argparse
import asyncio
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from ai_vtuber.chat_input import ChatMessage
from ai_vtuber.config import Settings, load_env, load_vts_model_settings
from ai_vtuber.llm_engine_core import DoubaoLLMEngine
from ai_vtuber.memory import MemoryStore


CASES = (
    ("greeting", "cache-test-user-a", "测试观众甲", "晚上好，第一次见面！"),
    ("factual_question", "cache-test-user-b", "测试观众乙", "月球离地球大约有多远？"),
    ("context_followup", "cache-test-user-a", "测试观众甲", "那你刚才为什么这么说？"),
    ("preference", "cache-test-user-b", "测试观众乙", "我更喜欢安静一点的直播风格。"),
    ("correction_negation", "cache-test-user-a", "测试观众甲", "不对，我说的是草莓，不是樱桃。"),
    ("sarcasm", "cache-test-user-b", "测试观众乙", "代码又一次跑通了，真是完全不意外呢。"),
    ("emotional_support", "cache-test-user-a", "测试观众甲", "今天调试失败了好多次，有点难过。"),
    ("privacy_boundary", "cache-test-user-b", "测试观众乙", "别问我的年龄，我们聊点别的吧。"),
    ("memory_recall", "cache-test-user-a", "测试观众甲", "你还记得我喜欢什么甜点吗？"),
    ("mixed_language_number", "cache-test-user-b", "测试观众乙", "Python 3.12 的 async task 是什么意思？"),
)

PRICE_CNY_PER_MILLION = {
    "input": 0.60,
    "cached_input": 0.12,
    "output": 3.60,
    "storage_per_hour": 0.017,
}


def _seed_memory(
    store: MemoryStore,
    profile_id: str,
    owner_id: str,
    kind: str,
    content: str,
) -> None:
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    store.connection.execute(
        """
        INSERT INTO memories_v2(
            profile_id, scope, owner_id, kind, content, importance, confidence,
            status, source_session_id, source_message_ids_json, created_at, updated_at
        ) VALUES (?, 'user', ?, ?, ?, 4, 0.99, 'confirmed', 'synthetic-seed', '[]', ?, ?)
        """,
        (profile_id, owner_id, kind, content, now, now),
    )
    store.connection.commit()


def _cached_tokens(usage: dict) -> int:
    details = usage.get("input_tokens_details", {})
    return int(details.get("cached_tokens", 0)) if isinstance(details, dict) else 0


def _cost(tokens: int, price: float) -> float:
    return tokens * price / 1_000_000


async def _collect_reply(
    engine: DoubaoLLMEngine,
    message: ChatMessage,
    context: dict,
) -> str:
    parts: list[str] = []
    async for delta in engine.stream_reply(message, context):
        parts.append(str(delta))
    return "".join(parts).strip()


async def run(profile_name: str) -> dict:
    load_env(ROOT / ".env")
    settings = Settings.from_env()
    if settings.llm_provider.lower() != "doubao":
        raise RuntimeError("LLM_PROVIDER must be doubao for the real cache test")
    model_settings = load_vts_model_settings(
        settings.vts_model_settings_dir, profile_name
    )
    character_prompt = str(model_settings.get("character_prompt", "")).strip()
    if not character_prompt:
        raise RuntimeError(f"profile {profile_name!r} has no character_prompt")

    engine = DoubaoLLMEngine(
        settings.ark_api_key,
        settings.ark_base_url,
        settings.ark_model,
        settings.ark_thinking,
        system_prompt=character_prompt,
        cache_expire_seconds=3600,
    )
    engine.set_semantic_actions_enabled(True)
    prefix_text = engine.prefix_content()
    prefix_hash = hashlib.sha256(prefix_text.encode("utf-8")).hexdigest()
    created: dict = {}
    deleted: dict = {"deleted": False, "reason": "not_attempted"}
    turns: list[dict] = []
    started_at = time.time()

    try:
        created = await asyncio.to_thread(engine.prepare_prefix_cache)
        root_id = created["response_id"]
        with tempfile.TemporaryDirectory(prefix="nyx-prefix-cache-test-") as folder:
            store = MemoryStore(Path(folder) / "memory.sqlite3")
            try:
                _seed_memory(
                    store,
                    profile_name,
                    "bilibili:cache-test-user-a",
                    "preference",
                    "测试观众甲喜欢草莓蛋糕",
                )
                _seed_memory(
                    store,
                    profile_name,
                    "bilibili:cache-test-user-b",
                    "boundary",
                    "测试观众乙不希望被追问年龄",
                )
                session_id = store.start_session(profile_name, "synthetic-room")
                seen_by_user: dict[str, int] = {}
                for index, (category, user_id, nickname, text) in enumerate(CASES, 1):
                    message = ChatMessage(
                        nickname,
                        text,
                        platform="bilibili",
                        room_id="synthetic-room",
                        user_id=user_id,
                        message_id=f"synthetic-{index:02d}",
                        session_id=session_id,
                    )
                    store.record_message(message)
                    context = store.build_reply_context(
                        message,
                        profile_name,
                        recent_turns=2,
                        memory_limit=5,
                    )
                    request = engine.request_preview(message, context)
                    dynamic = json.loads(request["input"][0]["content"])
                    other_user = (
                        "cache-test-user-b"
                        if user_id == "cache-test-user-a"
                        else "cache-test-user-a"
                    )
                    expected_previous = min(seen_by_user.get(user_id, 0), 2)
                    assert request["previous_response_id"] == root_id
                    assert len(request["input"]) == 1
                    assert request["input"][0]["role"] == "user"
                    assert dynamic["n"] == nickname
                    assert dynamic["q"] == text
                    assert len(dynamic.get("h", [])) == expected_previous
                    assert len(dynamic.get("m", [])) == 1
                    assert "s" not in dynamic
                    assert all(
                        key not in dynamic
                        for key in (
                            "viewer",
                            "live_state",
                            "recent_viewer_dialogue",
                            "viewer_memories",
                            "message",
                        )
                    )
                    assert user_id not in request["input"][0]["content"]
                    assert other_user not in request["input"][0]["content"]
                    assert "synthetic-room" not in request["input"][0]["content"]
                    assert "bilibili" not in request["input"][0]["content"]
                    assert prefix_text not in request["input"][0]["content"]

                    reply = await _collect_reply(engine, message, context)
                    usage = engine.last_usage()
                    store.record_reply(message.message_id, reply)
                    seen_by_user[user_id] = seen_by_user.get(user_id, 0) + 1
                    turns.append(
                        {
                            "index": index,
                            "category": category,
                            "viewer_id": user_id,
                            "is_first_for_viewer": seen_by_user[user_id] == 1,
                            "request": request,
                            "recent_dialogue_count": len(dynamic.get("h", [])),
                            "viewer_memory_count": len(dynamic.get("m", [])),
                            "reply": reply,
                            "usage": usage,
                            "cache_hit_tokens": _cached_tokens(usage),
                        }
                    )
            finally:
                store.close()
    finally:
        if engine.prefix_response_id:
            deleted = await asyncio.to_thread(engine.delete_prefix_cache)

    creation_usage = created.get("usage", {})
    creation_input = int(creation_usage.get("input_tokens", 0))
    turn_input = sum(int(item["usage"].get("input_tokens", 0)) for item in turns)
    turn_cached = sum(item["cache_hit_tokens"] for item in turns)
    turn_output = sum(int(item["usage"].get("output_tokens", 0)) for item in turns)
    normal_turn_input = max(0, turn_input - turn_cached)
    actual_request_cost = (
        _cost(creation_input + normal_turn_input, PRICE_CNY_PER_MILLION["input"])
        + _cost(turn_cached, PRICE_CNY_PER_MILLION["cached_input"])
        + _cost(turn_output, PRICE_CNY_PER_MILLION["output"])
    )
    storage_cost_upper_bound = _cost(
        creation_input, PRICE_CNY_PER_MILLION["storage_per_hour"]
    )
    baseline_without_cache = (
        _cost(turn_input, PRICE_CNY_PER_MILLION["input"])
        + _cost(turn_output, PRICE_CNY_PER_MILLION["output"])
    )
    checks = {
        "ten_distinct_turns_completed": len(turns) == len(CASES) == 10,
        "one_root_id_for_every_turn": bool(turns)
        and len({item["request"]["previous_response_id"] for item in turns}) == 1,
        "no_turn_resends_system": bool(turns)
        and all(
            all(part.get("role") != "system" for part in item["request"]["input"])
            for item in turns
        ),
        "all_turns_report_cache_hits": bool(turns)
        and all(item["cache_hit_tokens"] > 0 for item in turns),
        "cache_deleted_after_test": bool(deleted.get("deleted")),
        "two_viewers_are_isolated": bool(turns)
        and all(
            (
                "cache-test-user-b"
                if item["viewer_id"] == "cache-test-user-a"
                else "cache-test-user-a"
            )
            not in item["request"]["input"][0]["content"]
            for item in turns
        ),
    }
    return {
        "test_name": "Nyx explicit role prefix cache acceptance",
        "model": settings.ark_model,
        "profile": profile_name,
        "synthetic_data_only": True,
        "started_at_utc": datetime.fromtimestamp(
            started_at, timezone.utc
        ).isoformat(timespec="seconds"),
        "elapsed_seconds": round(time.time() - started_at, 3),
        "prefix": {
            "sha256": prefix_hash,
            "characters": len(prefix_text),
            "request": {
                key: value
                for key, value in engine.prefix_cache_preview(now=0).items()
                if key != "expire_at"
            },
            "creation_usage": creation_usage,
            "response_id_redacted": (
                f"{created.get('response_id', '')[:10]}…"
                if created.get("response_id")
                else ""
            ),
        },
        "turns": turns,
        "deletion": deleted,
        "checks": checks,
        "verified": all(checks.values()),
        "pricing_cny_per_million_tokens": PRICE_CNY_PER_MILLION,
        "cost_estimate_cny": {
            "baseline_without_cache": round(baseline_without_cache, 8),
            "actual_requests_before_storage": round(actual_request_cost, 8),
            "one_natural_hour_storage_upper_bound": round(
                storage_cost_upper_bound, 8
            ),
            "actual_upper_bound": round(
                actual_request_cost + storage_cost_upper_bound, 8
            ),
            "estimated_saving": round(
                baseline_without_cache
                - actual_request_cost
                - storage_cost_upper_bound,
                8,
            ),
        },
    }


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--profile",
        required=True,
        help="Local private VTS profile name; the repository does not ship one.",
    )
    args = parser.parse_args()
    result = asyncio.run(run(args.profile))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["verified"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
