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


def complete_beat(runtime, proposal):
    return runtime.emit(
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
        segment_action="start",
        segment_phase="hook",
        segment_promise="比较不同联想后形成一个暂时判断",
        new_information="月光可以触发地点之外的情绪联想",
    )
    assert runtime.submit_proposal(proposal).accepted
    assert complete_beat(runtime, proposal).accepted

    rebuilt = runtime.rebuild()
    assert rebuilt == runtime.snapshot()
    assert rebuilt.active_topic == "今晚的月亮让人想起什么"
    assert rebuilt.audience_message_count == 1
    assert rebuilt.revision == 5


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
        segment_promise="Reach one distinct result.",
        new_information="The topic has a specific claim worth testing.",
    )
    assert runtime.submit_proposal(start).accepted
    assert complete_beat(runtime, start).accepted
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
        payoff="A concrete result.",
        payoff_kind="result",
        new_information="The test now has a concrete result.",
    )
    assert runtime.submit_proposal(close).accepted
    assert complete_beat(runtime, close).accepted
    runtime.emit(
        "show.segment.completed",
        source="system",
        payload={
            "segment_id": start.segment_id,
            "topic": start.topic,
            "payoff": close.payoff,
            "payoff_kind": close.payoff_kind,
        },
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
        segment_promise="Repeat the old result.",
        new_information="This repeats the just-completed topic.",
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
        new_information="Certainty may reduce curiosity before it improves clarity.",
    )
    assert runtime.submit_proposal(start).accepted
    assert complete_beat(runtime, start).accepted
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
        new_information="A strong counterexample can make certainty useful rather than dull.",
    )
    assert runtime.submit_proposal(advance).accepted
    assert complete_beat(runtime, advance).accepted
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
        payoff_kind="insight",
        new_information="The conclusion is that revisability matters more than certainty itself.",
    )
    assert runtime.submit_proposal(close).accepted
    assert complete_beat(runtime, close).accepted
    assert runtime.state.show_segment.status == "closing"
    assert runtime.emit(
        "show.segment.completed",
        source="system",
        payload={
            "segment_id": start.proposal_id,
            "topic": start.topic,
            "payoff": close.payoff,
            "payoff_kind": close.payoff_kind,
        },
    ).accepted
    assert runtime.state.show_segment.status == "completed"
    assert runtime.state.show_segment.payoff == close.payoff
    assert runtime.state.active_topic == ""
    assert runtime.state.open_threads == ()
    assert runtime.state.scene == "main"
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
        new_information="The test topic now has one explicit premise.",
    )
    assert runtime.submit_proposal(start).accepted
    assert complete_beat(runtime, start).accepted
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
        new_information="This beat targets the wrong segment.",
    )
    decision = runtime.submit_proposal(wrong)
    assert not decision.accepted
    assert decision.code == "segment_mismatch"


def test_solo_show_policy_requires_close_by_the_sixth_spoken_beat(tmp_path):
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
            segment_promise="Close before the hard limit.",
            new_information=f"Distinct {phase} information at revision {runtime.state.revision}.",
        )
        decision = runtime.submit_proposal(proposal)
        if decision.accepted:
            complete_beat(runtime, proposal)
        return decision

    assert submit("start", "hook").accepted
    assert submit("advance", "develop").accepted
    assert submit("advance", "challenge").accepted
    assert submit("advance", "rehook").accepted
    assert submit("advance", "audience_window").accepted
    assert runtime.state.show_segment.beat_index == 5

    decision = submit("advance", "develop")
    assert not decision.accepted
    assert decision.code == "segment_close_required"


def test_grounded_beats_require_real_accepted_anchor_ids(tmp_path):
    runtime = make_runtime(tmp_path)
    enable_autonomy(runtime)
    missing = StageProposal.create(
        session_id=runtime.session_id,
        expected_revision=runtime.state.revision,
        intent="continue_topic",
        origin="live_observation",
        why_nyx_cares="A viewer correction matters.",
        topic="Correcting the live claim",
        hook="Acknowledge only what was actually said.",
        segment_action="start",
        segment_phase="hook",
        content_mode="grounded",
        segment_promise="Correct the record.",
        new_information="The correction must be tied to a real live fact.",
    )
    decision = runtime.submit_proposal(missing)
    assert not decision.accepted
    assert decision.code == "missing_factual_anchor"

    unknown = StageProposal.create(
        session_id=runtime.session_id,
        expected_revision=runtime.state.revision,
        intent="continue_topic",
        origin="live_observation",
        why_nyx_cares="A viewer correction matters.",
        topic="Correcting the live claim",
        hook="Acknowledge only what was actually said.",
        segment_action="start",
        segment_phase="hook",
        content_mode="grounded",
        factual_anchors=["not-an-event"],
        segment_promise="Correct the record.",
        new_information="The cited fact is not present in the live record.",
    )
    decision = runtime.submit_proposal(unknown)
    assert not decision.accepted
    assert decision.code == "unknown_factual_anchor"

    assert runtime.emit(
        "audience.message",
        source="bilibili",
        event_id="viewer-correction",
        payload={"user": "viewer", "text": "那件事并不存在"},
    ).accepted
    grounded = StageProposal.create(
        session_id=runtime.session_id,
        expected_revision=runtime.state.revision,
        intent="continue_topic",
        origin="audience_message",
        why_nyx_cares="Nyx should correct the live record.",
        topic="Correcting the live claim",
        hook="Acknowledge the correction and change direction.",
        segment_action="start",
        segment_phase="hook",
        content_mode="grounded",
        audience_effect="correct",
        factual_anchors=["viewer-correction"],
        segment_promise="Replace the false claim with the viewer's correction.",
        new_information="The viewer explicitly says the claimed event did not exist.",
    )
    assert runtime.submit_proposal(grounded).accepted
    assert runtime.grounding_facts(grounded.factual_anchors) == [
        {
            "anchor_id": "viewer-correction",
            "kind": "audience.message",
            "source": "bilibili",
            "payload": {"user": "viewer", "text": "那件事并不存在"},
        }
    ]


def test_unmatched_show_beat_cannot_write_stage_facts(tmp_path):
    runtime = make_runtime(tmp_path)
    enable_autonomy(runtime)

    decision = runtime.emit(
        "show.beat.completed",
        source="system",
        payload={
            "proposal_id": "never-accepted",
            "segment_id": "rogue-segment",
            "segment_action": "start",
            "topic": "Injected topic",
            "phase": "hook",
        },
    )

    assert not decision.accepted
    assert decision.code == "proposal_mismatch"
    assert runtime.state.active_topic == ""
    assert not runtime.state.show_segment.active


def test_replacement_commits_only_after_its_spoken_beat(tmp_path):
    runtime = make_runtime(tmp_path)
    enable_autonomy(runtime)
    start = StageProposal.create(
        session_id=runtime.session_id,
        expected_revision=runtime.state.revision,
        intent="continue_topic",
        origin="character_interest",
        why_nyx_cares="Nyx wants to test a route.",
        topic="Old route",
        hook="Start the old route.",
        segment_action="start",
        segment_phase="hook",
        segment_promise="Test whether the old route remains useful.",
        new_information="The old route begins from one testable premise.",
    )
    assert runtime.submit_proposal(start).accepted
    assert complete_beat(runtime, start).accepted
    assert runtime.emit(
        "audience.message",
        source="bilibili",
        event_id="route-feedback",
        payload={"user": "viewer", "text": "换个方向吧"},
    ).accepted

    replacement = StageProposal.create(
        session_id=runtime.session_id,
        expected_revision=runtime.state.revision,
        intent="continue_topic",
        origin="audience_message",
        why_nyx_cares="Live feedback made the first route stale.",
        topic="Better route",
        hook="Open the corrected route.",
        segment_action="replace",
        segment_phase="hook",
        replaced_segment_id=start.segment_id,
        audience_effect="redirect",
        factual_anchors=["route-feedback"],
        segment_promise="Follow the better route to a new result.",
        new_information="The viewer explicitly asked for a different direction.",
    )
    assert runtime.submit_proposal(replacement).accepted
    assert runtime.state.show_segment.segment_id == start.segment_id
    assert runtime.state.active_topic == "Old route"

    assert complete_beat(runtime, replacement).accepted
    assert runtime.state.show_segment.segment_id == replacement.segment_id
    assert runtime.state.active_topic == "Better route"
    assert "Old route" in runtime.state.recently_completed_topics


def test_active_topic_cannot_drift_without_explicit_replacement(tmp_path):
    runtime = make_runtime(tmp_path)
    enable_autonomy(runtime)
    start = StageProposal.create(
        session_id=runtime.session_id,
        expected_revision=runtime.state.revision,
        intent="continue_topic",
        origin="character_interest",
        why_nyx_cares="Start one stable route.",
        topic="Stable topic",
        hook="Open it.",
        segment_action="start",
        segment_phase="hook",
        segment_promise="Keep one route stable until it closes or is replaced.",
        new_information="The stable route begins with one explicit question.",
    )
    assert runtime.submit_proposal(start).accepted
    assert complete_beat(runtime, start).accepted

    drift = StageProposal.create(
        session_id=runtime.session_id,
        expected_revision=runtime.state.revision,
        intent="continue_topic",
        origin="active_segment",
        why_nyx_cares="Continue it.",
        topic="Secretly different topic",
        hook="Drift without declaring it.",
        segment_id=start.segment_id,
        segment_action="advance",
        segment_phase="develop",
        new_information="The proposal attempts an undeclared topic change.",
    )
    decision = runtime.submit_proposal(drift)

    assert not decision.accepted
    assert decision.code == "topic_changed_without_replace"
    assert runtime.state.active_topic == "Stable topic"


def test_audience_correction_requires_anchor_grounding_and_route_change(tmp_path):
    runtime = make_runtime(tmp_path)
    enable_autonomy(runtime)
    start = StageProposal.create(
        session_id=runtime.session_id,
        expected_revision=runtime.state.revision,
        intent="continue_topic",
        origin="character_interest",
        why_nyx_cares="Start one claim.",
        topic="Claim under review",
        hook="Open the claim.",
        segment_action="start",
        segment_phase="hook",
        segment_promise="Test the claim against live feedback.",
        new_information="The claim is now explicit and open to correction.",
    )
    assert runtime.submit_proposal(start).accepted
    assert complete_beat(runtime, start).accepted
    assert runtime.emit(
        "audience.message",
        source="bilibili",
        event_id="fact-correction",
        payload={"user": "viewer", "text": "这个事实不对"},
    ).accepted
    assert runtime.emit(
        "performance.completed",
        source="system",
        event_id="non-audience-fact",
        payload={"name": "intro"},
    ).accepted

    falsely_attributed = StageProposal.create(
        session_id=runtime.session_id,
        expected_revision=runtime.state.revision,
        intent="continue_topic",
        origin="audience_message",
        why_nyx_cares="Claim that the audience changed the route.",
        topic=start.topic,
        hook="Attribute a backstage event to the viewer.",
        segment_id=start.segment_id,
        segment_action="advance",
        segment_phase="develop",
        content_mode="grounded",
        audience_effect="redirect",
        factual_anchors=["non-audience-fact"],
        new_information="A backstage event is falsely attributed to the audience.",
    )
    decision = runtime.submit_proposal(falsely_attributed)
    assert not decision.accepted
    assert decision.code == "missing_audience_anchor"

    ungrounded = StageProposal.create(
        session_id=runtime.session_id,
        expected_revision=runtime.state.revision,
        intent="continue_topic",
        origin="audience_message",
        why_nyx_cares="Correct the record.",
        topic=start.topic,
        hook="Correct it.",
        segment_id=start.segment_id,
        segment_action="advance",
        segment_phase="develop",
        content_mode="opinion",
        audience_effect="correct",
        factual_anchors=["fact-correction"],
        new_information="The viewer says the current fact is wrong.",
    )
    decision = runtime.submit_proposal(ungrounded)
    assert not decision.accepted
    assert decision.code == "correction_must_be_grounded"

    stale_advance = StageProposal.create(
        session_id=runtime.session_id,
        expected_revision=runtime.state.revision,
        intent="continue_topic",
        origin="audience_message",
        why_nyx_cares="Correct the record.",
        topic=start.topic,
        hook="Correct it but keep advancing.",
        segment_id=start.segment_id,
        segment_action="advance",
        segment_phase="develop",
        content_mode="grounded",
        audience_effect="correct",
        factual_anchors=["fact-correction"],
        new_information="The viewer correction invalidates the current premise.",
    )
    decision = runtime.submit_proposal(stale_advance)
    assert not decision.accepted
    assert decision.code == "audience_route_change_required"
