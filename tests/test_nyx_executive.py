import asyncio
import json

import pytest

from ai_vtuber.character_cognition import CharacterConstitution, CognitionProjection
from ai_vtuber.nyx_executive import NyxExecutive
from ai_vtuber.llm_engine_core import (
    DoubaoLLMEngine,
    ExecutiveOutputError,
    SimulatedLLMEngine,
)
from ai_vtuber.stage_runtime import EventLog, JsonlAuditLog, StageProposal, StageRuntime


class RecordingPlanningEngine:
    def __init__(self, result):
        self.result = result
        self.contexts = []

    async def plan_stage(self, context):
        self.contexts.append(context)
        return self.result


def make_stage(tmp_path):
    stage = StageRuntime(
        session_id="executive-session",
        event_log=EventLog(tmp_path / "events.jsonl"),
        decision_log=JsonlAuditLog(tmp_path / "decisions.jsonl"),
    )
    stage.emit("session.started", source="system")
    stage.emit(
        "operator.contract",
        source="operator",
        payload={
            "goal": "自主找到值得展开的话题",
            "autonomy_enabled": True,
        },
    )
    return stage


def constitution():
    return CharacterConstitution.from_mapping(
        {
            "identity": "Nyx 是正在成长的 AI VTuber。",
            "values": ["诚实区分已知与未知", "保留自己的判断"],
            "interests": ["夜晚", "观众如何理解世界"],
            "contradictions": ["好奇但不愿假装懂得一切"],
        },
        profile_id="nyx",
    )


def valid_result(revision):
    return {
        "decision": "propose",
        "expected_revision": revision,
        "origin": "character_interest",
        "why_nyx_cares": "Nyx 对不同的人如何理解夜晚一直好奇",
        "topic": "每个人心里的夜晚是什么颜色",
        "stance": "我觉得夜晚并不只意味着安静",
        "hook": "如果让你给今晚选一种颜色，你会选什么？",
        "callback_plan": "结尾回看最意外的选择",
        "segment_action": "start",
        "segment_phase": "hook",
        "segment_promise": "比较不同回答后形成一个暂时判断",
        "new_information": "Nyx 认为夜晚不只有安静这一种解释",
        "factual_anchors": [],
        "content_mode": "opinion",
        "audience_effect": "none",
    }


def complete_beat(stage, proposal):
    return stage.emit(
        "show.beat.completed",
        source="system",
        payload={
            "proposal_id": proposal.proposal_id,
            "segment_id": proposal.segment_id,
            "segment_action": proposal.segment_action,
            "replaced_segment_id": proposal.replaced_segment_id,
            "topic": proposal.topic,
            "phase": proposal.segment_phase,
            "promise": proposal.segment_promise,
            "entry_summary": proposal.entry_summary,
            "intervention_cue": proposal.intervention_cue,
            "payoff": proposal.payoff,
            "payoff_kind": proposal.payoff_kind,
            "new_information": proposal.new_information,
            "origin": proposal.origin,
            "why_nyx_cares": proposal.why_nyx_cares,
            "stance": proposal.stance,
            "possible_branches": list(proposal.possible_branches),
            "factual_anchors": list(proposal.factual_anchors),
            "callback_plan": proposal.callback_plan,
        },
        correlation_id=proposal.segment_id,
    )


def test_executive_authors_and_submits_personality_grounded_topic(tmp_path):
    stage = make_stage(tmp_path)
    engine = RecordingPlanningEngine(valid_result(stage.state.revision))
    executive = NyxExecutive(engine, stage, constitution())

    proposal, decision = asyncio.run(executive.propose_and_submit())

    assert decision.accepted
    assert proposal.topic == "每个人心里的夜晚是什么颜色"
    assert stage.state.active_topic == ""
    assert stage.state.current_stance == ""
    assert complete_beat(stage, proposal).accepted
    assert stage.state.active_topic == proposal.topic
    assert stage.state.current_stance == proposal.stance
    accepted_payload = stage.event_log.events(stage.session_id)[-2][0].payload
    for retired_field in (
        "possible_branches",
        "exit_condition",
        "entry_summary",
        "intervention_cue",
        "beat_job",
        "tension",
        "evidence",
        "interrupt_policy",
    ):
        assert retired_field not in accepted_payload
    context = engine.contexts[0]
    assert context["character_constitution"]["interests"] == [
        "夜晚",
        "观众如何理解世界",
    ]
    assert context["stage"]["goal"] == "自主找到值得展开的话题"


def test_operator_suggestion_is_labeled_and_not_silently_claimed_by_nyx(tmp_path):
    stage = make_stage(tmp_path)
    stage.emit(
        "operator.suggest_topic",
        source="operator",
        payload={"topic": "聊某个新模型"},
    )
    engine = RecordingPlanningEngine({"decision": "wait"})
    executive = NyxExecutive(engine, stage, constitution())

    assert asyncio.run(executive.propose()) is None
    context = engine.contexts[0]
    assert context["stage"]["operator_suggestions"] == ["聊某个新模型"]


def test_executive_does_not_run_when_autonomy_is_disabled(tmp_path):
    stage = make_stage(tmp_path)
    stage.emit(
        "operator.autonomy_changed",
        source="operator",
        payload={"enabled": False},
    )
    engine = RecordingPlanningEngine(valid_result(stage.state.revision))
    executive = NyxExecutive(engine, stage, constitution())

    assert asyncio.run(executive.propose()) is None
    assert engine.contexts == []


def test_executive_binds_revision_locally_and_rejects_incomplete_model_output(tmp_path):
    stage = make_stage(tmp_path)
    stale = valid_result(stage.state.revision - 1)
    executive = NyxExecutive(RecordingPlanningEngine(stale), stage, constitution())
    proposal = asyncio.run(executive.propose())
    assert proposal.expected_revision == stage.state.revision

    incomplete = valid_result(stage.state.revision)
    incomplete["why_nyx_cares"] = ""
    executive = NyxExecutive(RecordingPlanningEngine(incomplete), stage, constitution())
    with pytest.raises(ValueError, match="missing required"):
        asyncio.run(executive.propose())

    missing_action = valid_result(stage.state.revision)
    missing_action.pop("segment_action")
    executive = NyxExecutive(RecordingPlanningEngine(missing_action), stage, constitution())
    with pytest.raises(ValueError, match="required compact"):
        asyncio.run(executive.propose())

    missing_beat = valid_result(stage.state.revision)
    missing_beat.pop("new_information")
    executive = NyxExecutive(RecordingPlanningEngine(missing_beat), stage, constitution())
    with pytest.raises(ValueError, match="required compact"):
        asyncio.run(executive.propose())


def test_executive_owns_priority_and_interrupt_policy_locally(tmp_path):
    stage = make_stage(tmp_path)
    result = valid_result(stage.state.revision)
    result["priority"] = "urgent"
    result["interrupt_policy"] = "never"

    proposal = asyncio.run(
        NyxExecutive(RecordingPlanningEngine(result), stage, constitution()).propose()
    )

    assert proposal.priority == 0
    assert proposal.interrupt_policy == "when_idle"


def test_executive_forces_the_sixth_spoken_beat_to_close(tmp_path):
    stage = make_stage(tmp_path)

    def submit(action, phase):
        proposal = StageProposal.create(
            session_id=stage.session_id,
            expected_revision=stage.state.revision,
            intent="continue_topic",
            origin="active_segment" if stage.state.show_segment.active else "character_interest",
            why_nyx_cares="Finish a bounded live segment.",
            topic="A bounded topic",
            hook="Move the segment forward.",
            segment_id=stage.state.show_segment.segment_id,
            segment_action=action,
            segment_phase=phase,
                segment_promise="Deliver a conclusion before the hard limit.",
                new_information=f"New {phase} value at revision {stage.state.revision}.",
        )
        assert stage.submit_proposal(proposal).accepted
        assert complete_beat(stage, proposal).accepted

    submit("start", "hook")
    submit("advance", "develop")
    submit("advance", "challenge")
    submit("advance", "rehook")
    submit("advance", "audience_window")
    assert stage.state.show_segment.beat_index == 5

    result = valid_result(stage.state.revision)
    result.update(
        {
            "segment_id": stage.state.show_segment.segment_id,
            "segment_action": "advance",
            "segment_phase": "audience_window",
            "priority": "low",
        }
    )
    with pytest.raises(ValueError, match="must close"):
        asyncio.run(
            NyxExecutive(RecordingPlanningEngine(result), stage, constitution()).propose()
        )


def test_executive_does_not_repair_obsolete_intent_into_lifecycle(tmp_path):
    stage = make_stage(tmp_path)
    start = StageProposal.create(
        session_id=stage.session_id,
        expected_revision=stage.state.revision,
        intent="continue_topic",
        origin="character_interest",
        why_nyx_cares="Test a bounded idea.",
        topic="One bounded idea",
        hook="Open it clearly.",
        segment_action="start",
        segment_phase="hook",
        segment_promise="Reach a conclusion.",
        new_information="The first claim is now explicit.",
    )
    assert stage.submit_proposal(start).accepted
    assert complete_beat(stage, start).accepted
    result = valid_result(stage.state.revision)
    result["intent"] = "close"
    result.pop("segment_action")
    result["payoff"] = "A real conclusion."
    result["payoff_kind"] = "insight"

    with pytest.raises(ValueError, match="required compact"):
        asyncio.run(
            NyxExecutive(RecordingPlanningEngine(result), stage, constitution()).propose()
        )


def test_policy_gate_rejects_stage_change_during_executive_request(tmp_path):
    stage = make_stage(tmp_path)

    class ConcurrentEventEngine:
        async def plan_stage(self, context):
            original_revision = context["stage"]["revision"]
            stage.emit(
                "audience.message",
                source="bilibili",
                payload={"message_id": "during-plan", "user": "viewer", "text": "hi"},
            )
            result = valid_result(-999)
            result.pop("expected_revision")
            assert original_revision < stage.state.revision
            return result

    executive = NyxExecutive(ConcurrentEventEngine(), stage, constitution())
    proposal = asyncio.run(executive.propose())
    decision = stage.submit_proposal(proposal)

    assert proposal.expected_revision == stage.state.revision - 1
    assert not decision.accepted
    assert decision.code == "stale_revision"


def test_topic_and_self_model_are_rebuilt_from_accepted_events(tmp_path):
    stage = make_stage(tmp_path)
    engine = RecordingPlanningEngine(valid_result(stage.state.revision))
    executive = NyxExecutive(engine, stage, constitution())
    proposal, decision = asyncio.run(executive.propose_and_submit())
    assert decision.accepted
    assert complete_beat(stage, proposal).accepted
    stage.emit(
        "nyx.self.updated",
        source="memory_curator",
        payload={
            "belief_id": "interest-colors",
            "kind": "interest",
            "statement": "不同人如何描述颜色",
            "confidence": 0.82,
            "evidence": ["session:executive-session:topic-1", "session:older:topic-3"],
        },
    )

    projection = CognitionProjection.from_events(stage.event_log.events(stage.session_id))
    assert projection.topic_graph.active[0].topic == "每个人心里的夜晚是什么颜色"
    assert projection.self_model.interests == ("不同人如何描述颜色",)


def test_cognition_history_crosses_sessions_but_never_character_profiles(tmp_path):
    event_log = EventLog(tmp_path / "shared-events.jsonl")

    old_nyx = StageRuntime(session_id="nyx-old", event_log=event_log)
    old_nyx.emit(
        "session.started",
        source="system",
        payload={"profile_id": "nyx"},
    )
    old_nyx.emit(
        "operator.contract",
        source="operator",
        payload={"autonomy_enabled": True},
    )
    old_proposal = StageProposal.create(
            session_id="nyx-old",
            expected_revision=old_nyx.state.revision,
            intent="continue_topic",
            origin="character_interest",
            why_nyx_cares="Nyx 想继续理解梦境",
            topic="梦境是否会改变记忆",
            hook="先留下这个问题",
            segment_action="start",
            segment_phase="hook",
            segment_promise="形成一个暂时判断",
            new_information="梦境可能改变人对旧记忆的解释方式",
    )
    assert old_nyx.submit_proposal(old_proposal).accepted
    assert complete_beat(old_nyx, old_proposal).accepted

    other = StageRuntime(session_id="other-old", event_log=event_log)
    other.emit(
        "session.started",
        source="system",
        payload={"profile_id": "other-character"},
    )
    other.emit(
        "operator.contract",
        source="operator",
        payload={"autonomy_enabled": True},
    )
    other_proposal = StageProposal.create(
            session_id="other-old",
            expected_revision=other.state.revision,
            intent="continue_topic",
            origin="character_interest",
            why_nyx_cares="另一个角色的私有兴趣",
            topic="不应串入 Nyx 的话题",
            hook="隔离测试",
            segment_action="start",
            segment_phase="hook",
            segment_promise="证明角色历史隔离",
            new_information="这个话题只属于另一个角色",
    )
    assert other.submit_proposal(other_proposal).accepted
    assert complete_beat(other, other_proposal).accepted

    current = StageRuntime(session_id="nyx-current", event_log=event_log)
    current.emit(
        "session.started",
        source="system",
        payload={"profile_id": "nyx"},
    )
    current.emit(
        "operator.contract",
        source="operator",
        payload={"autonomy_enabled": True},
    )
    engine = RecordingPlanningEngine({"decision": "wait"})
    executive = NyxExecutive(engine, current, constitution())

    assert asyncio.run(executive.propose()) is None
    graph = engine.contexts[0]["topic_graph"]
    topics = [node["topic"] for node in (*graph["active"], *graph["recent"])]
    assert "梦境是否会改变记忆" in topics
    assert "不应串入 Nyx 的话题" not in topics


def test_simulated_engine_supports_offline_autonomy_fixture(tmp_path):
    stage = make_stage(tmp_path)
    executive = NyxExecutive(SimulatedLLMEngine(), stage, constitution())

    proposal = asyncio.run(executive.propose())

    assert proposal is not None
    assert proposal.origin == "character_interest"
    assert proposal.expected_revision == stage.state.revision
    assert proposal.segment_action == "start"
    assert proposal.segment_phase == "hook"
    assert proposal.intent == "continue_topic"


def test_executive_targets_and_closes_the_active_solo_show_segment(tmp_path):
    stage = make_stage(tmp_path)
    first = NyxExecutive(
        RecordingPlanningEngine(valid_result(stage.state.revision)),
        stage,
        constitution(),
    )
    start, decision = asyncio.run(first.propose_and_submit())
    assert decision.accepted
    assert complete_beat(stage, start).accepted

    result = valid_result(stage.state.revision)
    result.update(
        {
            "segment_action": "close",
            "segment_phase": "payoff",
            "payoff": "The answer remains provisional but the contradiction is resolved.",
            "payoff_kind": "insight",
        }
    )
    close = asyncio.run(
        NyxExecutive(RecordingPlanningEngine(result), stage, constitution()).propose()
    )

    assert close.segment_id == start.segment_id
    assert close.segment_action == "close"
    assert close.segment_phase == "payoff"
    assert close.payoff


def test_executive_turns_a_viewer_correction_into_a_grounded_replacement(tmp_path):
    stage = make_stage(tmp_path)
    start = StageProposal.create(
        session_id=stage.session_id,
        expected_revision=stage.state.revision,
        intent="continue_topic",
        origin="character_interest",
        why_nyx_cares="Nyx wants to test one claim.",
        topic="The original claim",
        hook="Open it.",
        segment_action="start",
        segment_phase="hook",
        segment_promise="Test the claim.",
        new_information="The original claim is stated explicitly.",
    )
    assert stage.submit_proposal(start).accepted
    assert complete_beat(stage, start).accepted
    assert stage.emit(
        "audience.message",
        source="bilibili",
        event_id="viewer-corrects-claim",
        payload={"user": "viewer", "text": "这个前提并不存在"},
    ).accepted
    result = valid_result(stage.state.revision)
    result.update(
        {
            "origin": "audience_message",
            "topic": "Why the original premise failed",
            "segment_action": "replace",
            "segment_phase": "hook",
            "segment_promise": "Correct the record and rebuild the question.",
            "content_mode": "grounded",
            "audience_effect": "correct",
            "factual_anchors": ["viewer-corrects-claim"],
        }
    )
    executive = NyxExecutive(RecordingPlanningEngine(result), stage, constitution())

    replacement, decision = asyncio.run(executive.propose_and_submit())

    assert decision.accepted
    assert replacement.replaced_segment_id == start.segment_id
    assert replacement.segment_id != start.segment_id
    assert stage.state.active_topic == start.topic
    assert complete_beat(stage, replacement).accepted
    assert stage.state.active_topic == replacement.topic


class FakeHTTPResponse:
    def __init__(self, payload):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return json.dumps(self.payload, ensure_ascii=False).encode("utf-8")


def test_doubao_executive_uses_separate_non_streaming_json_request(monkeypatch):
    engine = DoubaoLLMEngine(
        "secret",
        "https://example.invalid/api/v3",
        "model-id",
        system_prompt="你是 Nyx。",
    )
    context = {
        "stage": {"revision": 4, "autonomy": True},
        "character_constitution": {"identity": "Nyx"},
    }
    result = valid_result(4)
    captured = {}

    def fake_urlopen(request, timeout):
        captured["body"] = json.loads(request.data.decode("utf-8"))
        return FakeHTTPResponse(
            {
                "output": [
                    {
                        "type": "message",
                        "content": [
                            {"type": "output_text", "text": json.dumps(result, ensure_ascii=False)}
                        ],
                    }
                ],
                "usage": {"input_tokens": 100, "output_tokens": 80},
            }
        )

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    planned = asyncio.run(engine.plan_stage(context))

    assert planned == result
    assert captured["body"]["stream"] is False
    assert captured["body"]["max_output_tokens"] == 900
    assert captured["body"]["input"][1]["content"] == json.dumps(
        context,
        ensure_ascii=False,
        separators=(",", ":"),
    )
    assert "ACT:" not in captured["body"]["input"][0]["content"]
    assert engine.last_executive_usage()["output_tokens"] == 80


@pytest.mark.parametrize(
    ("response", "expected_code"),
    [
        (
            {
                "status": "incomplete",
                "incomplete_details": {"reason": "max_output_tokens"},
                "output_text": '{"decision":"propose","hook":"cut',
            },
            "output_truncated",
        ),
        ({"status": "completed", "output_text": '{"decision":}'}, "invalid_json"),
    ],
)
def test_doubao_executive_classifies_recoverable_output_errors(
    monkeypatch, response, expected_code,
):
    engine = DoubaoLLMEngine(
        "secret", "https://example.invalid/api/v3", "model-id",
    )
    monkeypatch.setattr(
        "urllib.request.urlopen",
        lambda request, timeout: FakeHTTPResponse(response),
    )

    with pytest.raises(ExecutiveOutputError) as captured:
        asyncio.run(engine.plan_stage({"stage": {"revision": 1}}))

    assert captured.value.code == expected_code
    assert captured.value.output_chars > 0
    if expected_code == "invalid_json":
        assert captured.value.json_position >= 0


def test_executive_context_requests_compact_conditional_output(tmp_path):
    stage = make_stage(tmp_path)
    executive = NyxExecutive(RecordingPlanningEngine({"decision": "wait"}), stage, constitution())

    context = executive.context_snapshot()
    contract = context["contract"]

    assert context["protocol"] == "nyx-stage-proposal-v3"
    assert contract["required_action"] == "start"
    assert contract["actions"] == ["advance", "close", "replace", "start"]
    assert len(json.dumps(context, ensure_ascii=False, separators=(",", ":"))) < 4000


def test_executive_recent_events_keep_live_meaning_without_internal_noise(tmp_path):
    stage = make_stage(tmp_path)
    stage.emit(
        "audience.message",
        source="bilibili",
        event_id="correction-1",
        payload={"user": "viewer", "text": "你说的杯子不存在", "received_at": 1.0},
    )
    stage.emit(
        "actor.turn.completed",
        source="actor",
        payload={
            "origin": "nyx_autonomous",
            "response": "这里有一只杯子。",
            "topic": "桌面",
            "content_mode": "opinion",
            "actions": ["irrelevant-internal-action"],
            "latency_ms": 12345,
        },
    )
    stage.emit(
        "actor.turn.completed",
        source="bilibili",
        payload={
            "origin": "audience",
            "response": "你说得对，那只杯子只是我编出来的。",
            "content_mode": "grounded",
            "proposal_id": "",
        },
    )
    stage.emit("clip.candidate", source="system", payload={"large": "noise" * 100})

    recent = NyxExecutive(
        RecordingPlanningEngine({"decision": "wait"}), stage, constitution(),
    ).context_snapshot()["recent_events"]

    assert [item["kind"] for item in recent] == [
        "audience.message", "actor.turn.completed",
    ]
    assert recent[0]["anchor_id"] == "correction-1"
    assert recent[1]["payload"] == {
        "origin": "audience",
        "response": "你说得对，那只杯子只是我编出来的。",
        "content_mode": "grounded",
    }
