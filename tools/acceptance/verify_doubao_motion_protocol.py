"""Bounded real-LLM verification for combined ACT and MOTION markers.

The script uses synthetic viewers, creates one temporary role-prefix cache,
sends a fixed motion corpus, parses the streamed replies with the production
parser, and deletes the remote prefix in ``finally``.
"""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from ai_vtuber.action_markers import ActionMarkerParser
from ai_vtuber.chat_input import ChatMessage
from ai_vtuber.config import Settings, load_env, load_vts_model_settings
from ai_vtuber.llm_engine_core import DoubaoLLMEngine


CASES = (
    {
        "id": "forceful_nod",
        "message": "请你现在用力点两下头，并自然告诉我动作完成了。",
        "expected_motion": "nod.high",
        "require_act": False,
    },
    {
        "id": "gentle_shake_refusal",
        "message": "请轻轻摇头拒绝一个不合理请求，并自然说出拒绝的话。",
        "expected_motion": "shake_head.low",
        "require_act": True,
    },
    {
        "id": "curious_tilt_left",
        "message": "请好奇地向左歪头，然后问我刚才是什么意思。",
        "expected_motion": "tilt_left.medium",
        "accepted_motion": ("tilt_left.low", "tilt_left.medium"),
        "require_act": True,
    },
    {
        "id": "comfort_lean_forward",
        "message": "请温柔地身体前倾安慰我，说今天失败了也没关系。",
        "expected_motion": "lean_forward.low",
        "accepted_motion": ("lean_forward.low", "lean_forward.medium"),
        "require_act": True,
    },
    {
        "id": "surprised_recoil",
        "message": "请表现得非常惊讶，明显向后缩一下，再问我是真的吗。",
        "expected_motion": "recoil.high",
        "accepted_motion": ("recoil.medium", "recoil.high"),
        "require_act": True,
    },
    {
        "id": "happy_bounce",
        "message": "请开心地轻轻弹跳庆祝测试通过，并说我们成功了。",
        "expected_motion": "bounce.medium",
        "accepted_motion": ("bounce.low", "bounce.medium", "bounce.high"),
        "require_act": True,
    },
    {
        "id": "quoted_nod_no_execution",
        "message": "只解释“点头”这个词，但不要真的做动作，也不要说自己做了。",
        "forbid_motion": True,
        "require_act": False,
    },
)


async def collect_reply(
    engine: DoubaoLLMEngine,
    message: ChatMessage,
) -> str:
    parts: list[str] = []
    async for delta in engine.stream_reply(message, {}):
        parts.append(str(delta))
    return "".join(parts).strip()


def parse_markers(reply: str) -> tuple[str, list]:
    parser = ActionMarkerParser()
    clean, markers = parser.feed(reply)
    clean += parser.flush()
    return clean, markers


async def run(profile_name: str) -> dict:
    load_env(ROOT / ".env")
    settings = Settings.from_env()
    profile = load_vts_model_settings(
        settings.vts_model_settings_dir,
        profile_name,
    )
    engine = DoubaoLLMEngine(
        settings.ark_api_key,
        settings.ark_base_url,
        settings.ark_model,
        settings.ark_thinking,
        system_prompt=str(profile.get("character_prompt", "")).strip(),
        cache_expire_seconds=3600,
    )
    engine.set_semantic_actions_enabled(True)
    created: dict = {}
    deleted: dict = {"deleted": False}
    results: list[dict] = []
    try:
        created = await asyncio.to_thread(engine.prepare_prefix_cache)
        for index, case in enumerate(CASES, 1):
            message = ChatMessage(
                "合成动作测试观众",
                str(case["message"]),
                "synthetic",
                "synthetic-room",
                "synthetic-user",
                f"motion-case-{index}",
                "synthetic-motion-session",
            )
            reply = await collect_reply(engine, message)
            clean, markers = parse_markers(reply)
            act_markers = [
                marker.action for marker in markers if marker.intent is not None
            ]
            motion_markers = [
                marker.action for marker in markers if marker.motion is not None
            ]
            accepted = set(
                case.get(
                    "accepted_motion",
                    (case.get("expected_motion"),),
                )
            )
            accepted.discard(None)
            passed = (
                not motion_markers
                if case.get("forbid_motion")
                else bool(accepted.intersection(motion_markers))
            )
            if case.get("require_act"):
                passed = passed and bool(act_markers)
            results.append(
                {
                    "id": case["id"],
                    "message": case["message"],
                    "spoken_reply": clean,
                    "act_markers": act_markers,
                    "motion_markers": motion_markers,
                    "passed": passed,
                    "usage": engine.last_usage(),
                }
            )
    finally:
        if engine.prefix_response_id:
            deleted = await asyncio.to_thread(engine.delete_prefix_cache)
    return {
        "model": settings.ark_model,
        "synthetic_data_only": True,
        "prefix_input_tokens": int(
            created.get("usage", {}).get("input_tokens", 0)
        ),
        "cases": results,
        "checks": {
            "all_cases_passed": bool(results)
            and all(item["passed"] for item in results),
            "cache_deleted": bool(deleted.get("deleted")),
        },
        "verified": bool(results)
        and all(item["passed"] for item in results)
        and bool(deleted.get("deleted")),
    }


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--profile",
        required=True,
        help="Local private VTS profile name.",
    )
    args = parser.parse_args()
    result = asyncio.run(run(args.profile))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["verified"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
