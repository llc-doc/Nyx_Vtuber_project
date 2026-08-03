import json
import time

import pytest

from ai_vtuber.stage_runtime import (
    EventLog,
    JsonlAuditLog,
    StageEvent,
    StageProposal,
    StageRuntime,
)


def make_runtime(tmp_path, session_id="session-a"):
    return StageRuntime(
        session_id=session_id,
        event_log=EventLog(tmp_path / "stage_events.jsonl"),
        decision_log=JsonlAuditLog(tmp_path / "stage_decisions.jsonl"),
    )


def enable_autonomy(runtime):
    decision = runtime.emit(
        "operator.contract",
        source="operator",
        payload={
            "scene": "opening",
            "goal": "和观众共同发现今晚值得聊的内容",
            "autonomy_enabled": True,
            "safety": {"external_tools": False},
        },
    )
    assert decision.accepted


def test_event_log_replays_the_same_state(tmp_path):
    runtime = make_runtime(tmp_path)
    assert runtime.emit("session.started", source="system").accepted
    enable_autonomy(runtime)
    assert runtime.emit(
        "audience.message",
        source="bilibili",
        payload={"message_id": "m1", "text": "月亮好亮"},
    ).accepted

    proposal = StageProposal.create(
        session_id=runtime.session_id,
        expected_revision=runtime.state.revision,
        intent="continue_topic",
        origin="audience_cluster",
        why_nyx_cares="月光符合 Nyx 一直以来对夜晚的兴趣",
        topic="今晚的月亮让人想起什么",
        stance="好奇，并且愿意先听观众的联想",
        hook="你们看到今晚的月亮，会先想到哪里？",
    )
    assert runtime.submit_proposal(proposal).accepted

    rebuilt = runtime.rebuild()
    assert rebuilt == runtime.snapshot()
    assert rebuilt.active_topic == "今晚的月亮让人想起什么"
    assert rebuilt.audience_message_count == 1
    assert rebuilt.revision == 4


def test_stale_and_expired_proposals_are_rejected_and_audited(tmp_path):
    runtime = make_runtime(tmp_path)
    enable_autonomy(runtime)
    stale = StageProposal.create(
        session_id=runtime.session_id,
        expected_revision=0,
        intent="ask_audience",
        origin="curiosity",
        why_nyx_cares="想知道观众如何选择",
        topic="夜晚适合散步还是读书",
    )
    decision = runtime.submit_proposal(stale)
    assert not decision.accepted
    assert decision.code == "stale_revision"

    expired = StageProposal.create(
        session_id=runtime.session_id,
        expected_revision=runtime.state.revision,
        intent="observe",
        origin="stage_silence",
        why_nyx_cares="想先看看现场反应",
        expires_at=time.time() - 1,
    )
    decision = runtime.submit_proposal(expired)
    assert not decision.accepted
    assert decision.code == "expired"

    assert runtime.state.revision == 1
    records = runtime.decision_log.read()
    assert [record["code"] for record in records] == [
        "accepted",
        "stale_revision",
        "expired",
    ]


def test_operator_suggestion_never_becomes_active_topic_by_itself(tmp_path):
    runtime = make_runtime(tmp_path)
    runtime.emit(
        "operator.suggest_topic",
        source="operator",
        payload={"topic": "聊最新的模型发布"},
    )

    state = runtime.snapshot()
    assert state.suggested_topics == ("聊最新的模型发布",)
    assert state.active_topic == ""
    assert state.inner_drive == ""


def test_actor_context_omits_private_runtime_identity(tmp_path):
    runtime = make_runtime(tmp_path, session_id="private-session-id")
    enable_autonomy(runtime)

    context = runtime.snapshot().actor_context()
    serialized = json.dumps(context, ensure_ascii=False)
    assert "private-session-id" not in serialized
    assert "last_event_id" not in serialized
    assert context["goal"] == "和观众共同发现今晚值得聊的内容"


def test_completed_topic_has_a_local_restart_cooldown(tmp_path):
    runtime = make_runtime(tmp_path)
    enable_autonomy(runtime)
    start = StageProposal.create(
        session_id=runtime.session_id,
        expected_revision=runtime.state.revision,
        intent="continue_topic",
        origin="character_interest",
        why_nyx_cares="Finish one distinct segment.",
        topic="A topic that just finished",
        hook="Open the topic.",
        segment_action="start",
        segment_phase="hook",
    )
    assert runtime.submit_proposal(start).accepted
    runtime.emit("actor.turn.completed", source="system")
    close = StageProposal.create(
        session_id=runtime.session_id,
        expected_revision=runtime.state.revision,
        intent="transition",
        origin="active_segment",
        why_nyx_cares="Deliver the promised result.",
        topic=start.topic,
        hook="Deliver the payoff.",
        segment_id=start.segment_id,
        segment_action="close",
        segment_phase="payoff",
    )
    assert runtime.submit_proposal(close).accepted
    runtime.emit("actor.turn.completed", source="system")
    runtime.emit(
        "show.segment.completed",
        source="system",
        payload={"segment_id": start.segment_id, "topic": start.topic},
    )
    restart = StageProposal.create(
        session_id=runtime.session_id,
        expected_revision=runtime.state.revision,
        intent="continue_topic",
        origin="character_interest",
        why_nyx_cares="Try to restart it immediately.",
        topic=start.topic,
        hook="Repeat the same topic.",
        segment_action="start",
        segment_phase="hook",
    )

    decision = runtime.submit_proposal(restart)

    assert not decision.accepted
    assert decision.code == "topic_cooldown"
    assert runtime.state.recently_completed_topics == (start.topic,)


def test_emergency_stop_disables_autonomy_and_blocks_late_events(tmp_path):
    runtime = make_runtime(tmp_path)
    enable_autonomy(runtime)
    assert runtime.emit("emergency.stop", source="operator", priority=100).accepted

    late = runtime.emit(
        "audience.message",
        source="bilibili",
        payload={"message_id": "late"},
    )
    assert not late.accepted
    assert late.code == "emergency_active"
    assert runtime.state.floor == "emergency"
    assert runtime.state.autonomy_enabled is False

    resumed = runtime.emit("operator.resume", source="operator", priority=100)
    assert resumed.accepted
    assert runtime.state.floor == "idle"
    assert runtime.state.autonomy_enabled is False


def test_duplicate_event_id_is_rejected_without_mutating_replay(tmp_path):
    runtime = make_runtime(tmp_path)
    event = StageEvent.create(
        event_id="fixed-id",
        session_id=runtime.session_id,
        kind="audience.message",
        source="test",
    )
    assert runtime.accept(event).accepted
    duplicate = runtime.accept(event)

    assert not duplicate.accepted
    assert duplicate.code == "duplicate_event"
    assert runtime.state.revision == 1
    assert runtime.rebuild() == runtime.state


def test_replay_detects_revision_tampering(tmp_path):
    event_log = EventLog(tmp_path / "stage_events.jsonl")
    event = StageEvent.create(
        session_id="session-a",
        kind="session.started",
        source="system",
    )
    event_log.append_event(event, 9)

    with pytest.raises(RuntimeError, match="revision mismatch"):
        event_log.replay("session-a")


def test_event_and_decision_logs_are_distinct(tmp_path):
    runtime = make_runtime(tmp_path)
    enable_autonomy(runtime)
    bad = StageProposal.create(
        session_id=runtime.session_id,
        expected_revision=runtime.state.revision,
        intent="invented_intent",
        origin="test",
        why_nyx_cares="test",
    )
    assert not runtime.submit_proposal(bad).accepted

    event_lines = (tmp_path / "stage_events.jsonl").read_text(encoding="utf-8").splitlines()
    decision_lines = (tmp_path / "stage_decisions.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(event_lines) == 1
    assert len(decision_lines) == 2
    assert json.loads(decision_lines[-1])["code"] == "invalid_intent"


def test_self_model_updates_require_slow_evidence_bound_changes(tmp_path):
    runtime = make_runtime(tmp_path)
    weak = runtime.emit(
        "nyx.self.updated",
        source="memory_curator",
        payload={
            "belief_id": "instant-preference",
            "kind": "interest",
            "statement": "突然永久喜欢某件事",
            "confidence": 0.99,
            "evidence": ["only-one-turn"],
        },
    )
    assert not weak.accepted
    assert weak.code == "insufficient_evidence"

    supported = runtime.emit(
        "nyx.self.updated",
        source="memory_curator",
        payload={
            "belief_id": "repeated-preference",
            "kind": "interest",
            "statement": "持续关注观众如何描述夜晚",
            "confidence": 0.82,
            "evidence": ["session-a:topic-1", "session-b:topic-4"],
        },
    )
    assert supported.accepted


def test_solo_show_segment_progresses_closes_and_replays(tmp_path):
    runtime = make_runtime(tmp_path)
    enable_autonomy(runtime)
    start = StageProposal.create(
        session_id=runtime.session_id,
        expected_revision=runtime.state.revision,
        intent="continue_topic",
        origin="character_interest",
        why_nyx_cares="Nyx wants to examine a contradiction.",
        topic="Whether certainty makes a story less interesting",
        hook="Open with the uncomfortable claim.",
        segment_action="start",
        segment_phase="hook",
        segment_promise="Reach a provisional answer after testing a counterexample.",
        entry_summary="Nyx is testing whether certainty weakens curiosity.",
        intervention_cue="Offer a counterexample",
    )
    assert runtime.submit_proposal(start).accepted
    assert runtime.state.show_segment.active
    assert runtime.state.show_segment.segment_id == start.proposal_id
    assert runtime.state.show_segment.beat_index == 1
    assert runtime.state.actor_context()["show_segment"]["promise"] == start.segment_promise

    advance = StageProposal.create(
        session_id=runtime.session_id,
        expected_revision=runtime.state.revision,
        intent="continue_topic",
        origin="active_segment",
        why_nyx_cares="The first claim still needs resistance.",
        topic=start.topic,
        hook="Introduce the strongest counterexample.",
        segment_id=start.proposal_id,
        segment_action="advance",
        segment_phase="challenge",
        segment_promise=start.segment_promise,
        entry_summary="Nyx has made a claim and is now trying to disprove it.",
    )
    assert runtime.submit_proposal(advance).accepted
    assert runtime.state.show_segment.beat_index == 2
    assert runtime.state.show_segment.phase == "challenge"

    close = StageProposal.create(
        session_id=runtime.session_id,
        expected_revision=runtime.state.revision,
        intent="transition",
        origin="active_segment",
        why_nyx_cares="The promised test now has an answer.",
        topic=start.topic,
        hook="Deliver the conclusion and its remaining uncertainty.",
        segment_id=start.proposal_id,
        segment_action="close",
        segment_phase="payoff",
        segment_promise=start.segment_promise,
        payoff="Certainty is useful only when it leaves room for revision.",
    )
    assert runtime.submit_proposal(close).accepted
    assert runtime.state.show_segment.status == "closing"
    assert runtime.emit(
        "show.segment.completed",
        source="system",
        payload={
            "segment_id": start.proposal_id,
            "topic": start.topic,
            "payoff": close.payoff,
        },
    ).accepted
    assert runtime.state.show_segment.status == "completed"
    assert runtime.state.show_segment.payoff == close.payoff
    assert runtime.state.active_topic == ""
    assert runtime.state.open_threads == ()
    assert runtime.rebuild() == runtime.snapshot()


def test_solo_show_rejects_a_beat_for_another_segment(tmp_path):
    runtime = make_runtime(tmp_path)
    enable_autonomy(runtime)
    start = StageProposal.create(
        session_id=runtime.session_id,
        expected_revision=runtime.state.revision,
        intent="continue_topic",
        origin="character_interest",
        why_nyx_cares="A bounded test topic.",
        topic="A test topic",
        hook="Start it.",
        segment_action="start",
        segment_phase="hook",
        segment_promise="Finish it.",
    )
    assert runtime.submit_proposal(start).accepted
    wrong = StageProposal.create(
        session_id=runtime.session_id,
        expected_revision=runtime.state.revision,
        intent="continue_topic",
        origin="active_segment",
        why_nyx_cares="Continue it.",
        topic=start.topic,
        hook="Continue it.",
        segment_id="another-segment",
        segment_action="advance",
        segment_phase="develop",
    )
    decision = runtime.submit_proposal(wrong)
    assert not decision.accepted
    assert decision.code == "segment_mismatch"


def test_solo_show_policy_requires_close_by_the_fourth_spoken_beat(tmp_path):
    runtime = make_runtime(tmp_path)
    enable_autonomy(runtime)

    def submit(action, phase):
        proposal = StageProposal.create(
            session_id=runtime.session_id,
            expected_revision=runtime.state.revision,
            intent="continue_topic",
            origin="active_segment" if runtime.state.show_segment.active else "character_interest",
            why_nyx_cares="Keep the segment bounded.",
            topic="Bounded topic",
            hook="Continue.",
            segment_id=runtime.state.show_segment.segment_id,
            segment_action=action,
            segment_phase=phase,
            segment_promise="Close by beat four.",
        )
        decision = runtime.submit_proposal(proposal)
        if decision.accepted:
            runtime.emit("actor.turn.completed", source="system")
        return decision

    assert submit("start", "hook").accepted
    assert submit("advance", "develop").accepted
    assert submit("advance", "challenge").accepted
    assert runtime.state.show_segment.beat_index == 3

    decision = submit("advance", "audience_window")
    assert not decision.accepted
    assert decision.code == "segment_close_required"
