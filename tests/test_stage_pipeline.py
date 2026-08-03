import asyncio
from dataclasses import replace
import logging
import time

from ai_vtuber.chat_input import ChatMessage, SimulatedChatInput
from ai_vtuber.character_cognition import CharacterConstitution
from ai_vtuber.llm_engine_core import ExecutiveOutputError
from ai_vtuber.nyx_executive import AutonomyLoopSettings, NyxExecutive
from ai_vtuber.pipeline import VtuberPipeline
from ai_vtuber.stage_runtime import EventLog, JsonlAuditLog, StageProposal, StageRuntime


class RecordingLLM:
    def __init__(self):
        self.contexts = []

    def set_semantic_actions_enabled(self, enabled):
        return None

    async def stream_reply(self, message, context):
        self.contexts.append(context)
        yield "今晚我想从月亮聊起。"


class StructuredOutputLLM(RecordingLLM):
    async def stream_reply(self, message, context):
        self.contexts.append(context)
        yield '{"reply":"这段结构化元数据绝不能被念出来"}'


class RecordingTTS:
    def set_style(self, style):
        return None

    async def stream_segments(self, segments, path):
        text = ""
        async for segment in segments:
            text += segment.text
            yield object()
        path.write_bytes(text.encode("utf-8"))


class FakeVTS:
    async def prepare(self):
        return None

    def supports_action(self, action):
        return False

    async def trigger_action(self, action):
        return None

    async def play_audio_stream(self, chunks, audio, dispatcher, stop_event=None):
        async for _ in chunks:
            if stop_event is not None and stop_event.is_set():
                break
            pass


class FakeAudio:
    async def set_song_volume(self, *args):
        return None


class DelayedStopChatInput:
    def __init__(self, delay_seconds=1.2):
        self.delay_seconds = delay_seconds

    async def next_message(self):
        await asyncio.sleep(self.delay_seconds)
        return None


class StopAfterActorTurns:
    def __init__(self, actor, target_turns, timeout_seconds=8.0):
        self.actor = actor
        self.target_turns = target_turns
        self.timeout_seconds = timeout_seconds

    async def next_message(self):
        deadline = time.monotonic() + self.timeout_seconds
        while (
            len(self.actor.contexts) < self.target_turns
            and time.monotonic() < deadline
        ):
            await asyncio.sleep(0.02)
        return None


class DelayedAudienceThenStop:
    def __init__(self, message):
        self.message = message
        self.calls = 0

    async def next_message(self):
        self.calls += 1
        if self.calls == 1:
            await asyncio.sleep(0.55)
            return self.message
        await asyncio.sleep(0.45)
        return None


class AudienceDuringPlayback:
    def __init__(self, message, playback_started):
        self.message = message
        self.playback_started = playback_started
        self.calls = 0

    async def next_message(self):
        self.calls += 1
        if self.calls == 1:
            await asyncio.wait_for(self.playback_started.wait(), timeout=8.0)
            return replace(self.message, received_at=time.time())
        await asyncio.sleep(0.2)
        return None


class ImmediateAudienceThenDelayedStop:
    def __init__(self, message):
        self.message = message
        self.calls = 0

    async def next_message(self):
        self.calls += 1
        if self.calls == 1:
            return replace(self.message, received_at=time.time())
        await asyncio.sleep(1.2)
        return None


class WaitPlanningEngine:
    def __init__(self):
        self.contexts = []

    async def plan_stage(self, context):
        self.contexts.append(context)
        return {"decision": "wait"}


class SlowChunkTTS(RecordingTTS):
    def __init__(self):
        self.closed_streams = 0
        self.playback_started = asyncio.Event()

    async def stream_segments(self, segments, path):
        try:
            async for _segment in segments:
                for _ in range(30):
                    await asyncio.sleep(0.04)
                    self.playback_started.set()
                    yield object()
        finally:
            self.closed_streams += 1


class PreemptionVTS(FakeVTS):
    def __init__(self):
        self.played_chunks = []

    async def play_audio_stream(self, chunks, audio, dispatcher, stop_event=None):
        try:
            async for _ in chunks:
                if stop_event is not None and stop_event.is_set():
                    break
                self.played_chunks.append(stop_event is not None)
        finally:
            close = getattr(chunks, "aclose", None)
            if callable(close):
                await close()


class SlowRecordingLLM(RecordingLLM):
    async def stream_reply(self, message, context):
        self.contexts.append(context)
        await asyncio.sleep(0.25)
        yield "我先接住这条弹幕。"


class InFlightMalformedPlanningEngine:
    async def plan_stage(self, context):
        await asyncio.sleep(0.15)
        raise ExecutiveOutputError(
            "synthetic truncated output",
            code="output_truncated",
            status="incomplete",
            incomplete_reason="max_output_tokens",
            output_chars=1599,
        )


class DynamicPlanningEngine:
    def __init__(self):
        self.contexts = []

    async def plan_stage(self, context):
        self.contexts.append(context)
        revision = context["stage"]["revision"]
        return {
            "decision": "propose",
            "expected_revision": revision,
            "intent": "continue_topic",
            "origin": "character_interest",
            "why_nyx_cares": "Nyx 自己想理解为什么夜晚让人更愿意说真话",
            "topic": "夜晚和真实表达",
            "stance": "夜晚可能让表达更坦率，但这只是当前猜想",
            "hook": "从夜晚为什么让人更坦率开始自然聊起",
            "callback_plan": "稍后比较开场和结尾的答案",
            "segment_action": "start",
            "segment_phase": "hook",
            "segment_promise": "检验夜晚是否让表达更坦率",
            "new_information": "Nyx 暂时认为夜晚降低了表达压力",
            "delivery_mode": "lively_concise",
            "factual_anchors": [],
            "content_mode": "opinion",
            "audience_effect": "none",
        }


class SoloShowPlanningEngine:
    def __init__(self):
        self.contexts = []

    async def plan_stage(self, context):
        self.contexts.append(context)
        stage = context["stage"]
        segment = stage.get("show_segment", {})
        if segment.get("status") == "completed":
            return {"decision": "wait"}
        beat = int(segment.get("beat_index", 0))
        action = "start" if beat == 0 else "advance" if beat == 1 else "close"
        phase = "hook" if beat == 0 else "challenge" if beat == 1 else "payoff"
        return {
            "decision": "propose",
            "expected_revision": stage["revision"],
            "intent": "continue_topic" if action != "close" else "transition",
            "origin": "character_interest" if action == "start" else "active_segment",
            "why_nyx_cares": "Nyx wants to test one of her own assumptions.",
            "topic": "Whether a confident answer can remain curious",
            "stance": "Confidence should stay revisable.",
            "hook": f"Perform the {phase} beat without waiting for viewers.",
            "callback_plan": "Remember whether the answer changes later.",
            "segment_action": action,
            "segment_phase": phase,
            "segment_promise": "Test the claim and deliver a qualified answer.",
            "payoff": "Confidence remains useful only while it can be revised."
            if action == "close"
            else "",
            "payoff_kind": "insight" if action == "close" else "",
            "new_information": f"The {phase} adds one new part of the test.",
            "delivery_mode": "lively_concise",
            "factual_anchors": [],
            "content_mode": "opinion",
            "audience_effect": "none",
        }


def test_pipeline_records_stage_facts_and_supplies_compact_state(tmp_path):
    session_id = "stage-pipeline-session"
    stage = StageRuntime(
        session_id=session_id,
        event_log=EventLog(tmp_path / "stage-events.jsonl"),
        decision_log=JsonlAuditLog(tmp_path / "stage-decisions.jsonl"),
    )
    stage.emit("session.started", source="system")
    stage.emit(
        "operator.contract",
        source="operator",
        payload={
            "goal": "由 Nyx 自主找到今晚的话题",
            "autonomy_enabled": False,
        },
    )
    llm = RecordingLLM()
    pipeline = VtuberPipeline(
        SimulatedChatInput(
            [
                ChatMessage(
                    "观众甲",
                    "今晚月亮很好看",
                    platform="simulated",
                    user_id="viewer-1",
                    message_id="message-1",
                    session_id=session_id,
                )
            ],
            delay_seconds=0,
        ),
        llm,
        RecordingTTS(),
        FakeVTS(),
        FakeAudio(),
        tmp_path / "output",
        session_id=session_id,
        room_id="room",
        idle_actions=(),
        stage_runtime=stage,
    )

    asyncio.run(pipeline.run())

    events = [event for event, _ in stage.event_log.events(session_id)]
    assert [event.kind for event in events] == [
        "session.started",
        "operator.contract",
        "audience.message",
        "actor.turn.started",
        "actor.turn.completed",
    ]
    assert stage.state.floor == "idle"
    assert stage.state.audience_message_count == 1
    audience_state = llm.contexts[0]["live_state"]
    assert audience_state["scene"] == "opening"
    assert audience_state["audience_messages_seen"] == 1
    assert "goal" not in audience_state
    assert "inner_drive" not in audience_state
    assert "session_id" not in audience_state
    assert events[-1].payload["response"] == "今晚我想从月亮聊起。"


def test_invalid_actor_stream_fails_silently_without_scripted_meta_speech(tmp_path):
    session_id = "invalid-actor-stream"
    stage = StageRuntime(
        session_id=session_id,
        event_log=EventLog(tmp_path / "invalid-events.jsonl"),
    )
    stage.emit("session.started", source="system")
    stage.emit(
        "operator.contract",
        source="operator",
        payload={"autonomy_enabled": False},
    )
    llm = StructuredOutputLLM()
    pipeline = VtuberPipeline(
        SimulatedChatInput(
            [
                ChatMessage(
                    "观众甲",
                    "测试无效输出",
                    platform="simulated",
                    message_id="invalid-message",
                    session_id=session_id,
                )
            ],
            delay_seconds=0,
        ),
        llm,
        RecordingTTS(),
        FakeVTS(),
        FakeAudio(),
        tmp_path / "invalid-output",
        session_id=session_id,
        idle_actions=(),
        stage_runtime=stage,
    )

    asyncio.run(pipeline.run())

    events = [event for event, _ in stage.event_log.events(session_id)]
    assert [event.kind for event in events] == [
        "session.started",
        "operator.contract",
        "audience.message",
        "actor.turn.started",
        "actor.turn.failed",
    ]
    assert events[-1].payload["error_type"] == "EmptyActorOutput"
    assert "格式" not in str([event.payload for event in events])
    assert "换个更短" not in str([event.payload for event in events])


def test_autonomous_speech_budget_comes_from_the_stage_contract(tmp_path):
    stage = StageRuntime(
        session_id="speech-budget",
        event_log=EventLog(tmp_path / "budget-events.jsonl"),
    )
    stage.emit(
        "operator.contract",
        source="operator",
        payload={
            "autonomy_enabled": True,
            "next_window": {
                "target_sentences": 3,
                "max_output_characters": 140,
            },
        },
    )
    pipeline = VtuberPipeline(
        None, None, None, FakeVTS(), FakeAudio(), tmp_path / "budget-output",
        stage_runtime=stage,
    )

    assert pipeline._actor_speech_budget("nyx_autonomous") == (3, 140)
    assert pipeline._actor_speech_budget("audience") == (2, 72)


def test_audience_context_hides_internal_segment_planning_fields(tmp_path):
    stage = StageRuntime(
        session_id="compact-audience",
        event_log=EventLog(tmp_path / "compact-events.jsonl"),
    )
    stage.emit("session.started", source="system")
    stage.emit(
        "operator.contract",
        source="operator",
        payload={"autonomy_enabled": True, "safety": {"verified_facts_required": True}},
    )
    proposal = StageProposal.create(
        session_id=stage.session_id,
        expected_revision=stage.state.revision,
        intent="continue_topic",
        origin="character_interest",
        why_nyx_cares="private motivation",
        topic="a compact topic",
        stance="a compact stance",
        hook="start the segment",
        exit_condition="reach the payoff",
        segment_action="start",
        segment_phase="hook",
        segment_promise="private long promise",
        entry_summary="public entry summary",
        intervention_cue="private intervention cue",
        payoff="private payoff",
        beat_job="introduce the claim",
        new_information="one new claim",
        tension="private tension",
        delivery_mode="punchy_claim",
        interrupt_policy="when_idle",
    )
    assert stage.submit_proposal(proposal).accepted
    assert stage.emit(
        "show.beat.completed",
        source="system",
        payload={
            "proposal_id": proposal.proposal_id,
            "segment_id": proposal.segment_id,
            "segment_action": proposal.segment_action,
            "topic": proposal.topic,
            "phase": proposal.segment_phase,
            "promise": proposal.segment_promise,
            "entry_summary": proposal.entry_summary,
            "intervention_cue": proposal.intervention_cue,
            "new_information": proposal.new_information,
        },
    ).accepted
    pipeline = VtuberPipeline(
        None, None, None, FakeVTS(), FakeAudio(), tmp_path / "compact-output",
        stage_runtime=stage,
    )

    context = pipeline._audience_actor_context()

    assert context["topic"] == "a compact topic"
    assert context["safety"] == {"verified_facts_required": True}
    assert set(context["show_segment"]) == {"title", "phase"}
    encoded = str(context)
    for private_value in (
        "private motivation", "private long promise", "private intervention cue",
        "private payoff", "private tension",
    ):
        assert private_value not in encoded


def test_inflight_executive_error_is_superseded_by_audience_turn(tmp_path):
    session_id = "executive-audience-race"
    stage = StageRuntime(
        session_id=session_id,
        event_log=EventLog(tmp_path / "race-events.jsonl"),
    )
    stage.emit("session.started", source="system")
    stage.emit(
        "operator.contract",
        source="operator",
        payload={"autonomy_enabled": True},
    )
    message = ChatMessage(
        "观众甲", "先回复我", platform="simulated", message_id="race-message",
        session_id=session_id,
    )
    pipeline = VtuberPipeline(
        DelayedAudienceThenStop(message),
        SlowRecordingLLM(),
        RecordingTTS(),
        FakeVTS(),
        FakeAudio(),
        tmp_path / "race-output",
        session_id=session_id,
        idle_actions=(),
        stage_runtime=stage,
        nyx_executive=NyxExecutive(
            InFlightMalformedPlanningEngine(),
            stage,
            CharacterConstitution.from_mapping({"identity": "Nyx"}, profile_id="nyx"),
        ),
        autonomy_settings=AutonomyLoopSettings(
            enabled=True,
            idle_after_seconds=0.0,
            min_interval_seconds=100.0,
            max_turns_per_hour=2,
        ),
    )

    asyncio.run(pipeline.run())

    kinds = [event.kind for event, _ in stage.event_log.events(session_id)]
    assert "nyx.executive.superseded" in kinds
    assert "nyx.executive.failed" not in kinds
    assert "nyx.executive.rejected" not in kinds


def test_autonomous_proposal_uses_the_existing_one_pass_actor_stream(tmp_path):
    session_id = "autonomous-pipeline-session"
    stage = StageRuntime(
        session_id=session_id,
        event_log=EventLog(tmp_path / "autonomous-events.jsonl"),
        decision_log=JsonlAuditLog(tmp_path / "autonomous-decisions.jsonl"),
    )
    stage.emit("session.started", source="system")
    stage.emit(
        "operator.contract",
        source="operator",
        payload={"goal": "自主主持", "autonomy_enabled": True},
    )
    actor = RecordingLLM()
    planner = DynamicPlanningEngine()
    executive = NyxExecutive(
        planner,
        stage,
        CharacterConstitution.from_mapping(
            {"identity": "Nyx", "interests": ["夜晚"]},
            profile_id="nyx",
        ),
    )
    pipeline = VtuberPipeline(
        DelayedStopChatInput(),
        actor,
        RecordingTTS(),
        FakeVTS(),
        FakeAudio(),
        tmp_path / "autonomous-output",
        session_id=session_id,
        room_id="room",
        idle_actions=(),
        stage_runtime=stage,
        nyx_executive=executive,
        autonomy_settings=AutonomyLoopSettings(
            enabled=True,
            idle_after_seconds=0.0,
            min_interval_seconds=100.0,
            max_turns_per_hour=2,
            max_consecutive_turns=1,
        ),
    )

    asyncio.run(pipeline.run())

    assert len(planner.contexts) == 1
    assert len(actor.contexts) == 1
    actor_context = actor.contexts[0]
    assert actor_context["turn_kind"] == "autonomous_stage_beat"
    assert actor_context["live_state"]["next_beat"]["topic"] == "夜晚和真实表达"
    assert actor_context["live_state"]["next_beat"]["factual_anchors"] == []
    assert actor_context["live_state"]["next_beat"]["content_mode"] == "opinion"
    assert set(actor_context["live_state"]["next_beat"]) == {
        "topic",
        "phase",
        "direction",
        "new_information",
        "delivery_mode",
        "content_mode",
        "audience_effect",
        "factual_anchors",
        "stance",
        "promise",
    }
    events = [event for event, _ in stage.event_log.events(session_id)]
    assert [event.kind for event in events] == [
        "session.started",
        "operator.contract",
        "nyx.proposal.accepted",
        "actor.turn.started",
        "actor.turn.completed",
        "show.beat.completed",
        "clip.candidate",
    ]
    actor_completed = next(event for event in events if event.kind == "actor.turn.completed")
    assert actor_completed.payload["origin"] == "nyx_autonomous"
    assert stage.state.floor == "idle"
    assert stage.state.show_segment.active
    assert stage.state.show_segment.phase == "hook"
    card = (tmp_path / "autonomous-output" / "show_card.txt").read_text(
        encoding="utf-8"
    )
    assert stage.state.show_segment.title in card


def test_stage_audience_mode_observes_messages_without_forcing_direct_replies(tmp_path):
    session_id = "stage-audience-session"
    stage = StageRuntime(
        session_id=session_id,
        event_log=EventLog(tmp_path / "audience-events.jsonl"),
        decision_log=JsonlAuditLog(tmp_path / "audience-decisions.jsonl"),
    )
    stage.emit("session.started", source="system")
    stage.emit(
        "operator.contract",
        source="operator",
        payload={"goal": "让 Nyx 自己选择关注点", "autonomy_enabled": True},
    )
    actor = RecordingLLM()
    executive = NyxExecutive(
        DynamicPlanningEngine(),
        stage,
        CharacterConstitution.from_mapping(
            {"identity": "Nyx", "interests": ["夜晚"]},
            profile_id="nyx",
        ),
    )
    pipeline = VtuberPipeline(
        SimulatedChatInput(
            [
                ChatMessage(
                    "观众甲",
                    "你觉得今晚应该聊什么？",
                    platform="simulated",
                    user_id="viewer-1",
                    message_id="message-1",
                    session_id=session_id,
                )
            ],
            delay_seconds=0,
        ),
        actor,
        RecordingTTS(),
        FakeVTS(),
        FakeAudio(),
        tmp_path / "audience-output",
        session_id=session_id,
        room_id="room",
        idle_actions=(),
        stage_runtime=stage,
        nyx_executive=executive,
        autonomy_settings=AutonomyLoopSettings(
            enabled=True,
            idle_after_seconds=60.0,
            min_interval_seconds=60.0,
            audience_mode="stage",
        ),
    )

    asyncio.run(pipeline.run())

    assert actor.contexts == []
    events = [event for event, _ in stage.event_log.events(session_id)]
    assert [event.kind for event in events] == [
        "session.started",
        "operator.contract",
        "audience.message",
    ]


def test_zero_audience_pipeline_completes_a_three_beat_solo_show(tmp_path, caplog):
    caplog.set_level(logging.INFO, logger="ai_vtuber")
    session_id = "solo-show-pipeline-session"
    stage = StageRuntime(
        session_id=session_id,
        event_log=EventLog(tmp_path / "solo-show-events.jsonl"),
        decision_log=JsonlAuditLog(tmp_path / "solo-show-decisions.jsonl"),
    )
    stage.emit("session.started", source="system")
    stage.emit(
        "operator.contract",
        source="operator",
        payload={"goal": "Host without audience fuel", "autonomy_enabled": True},
    )
    actor = RecordingLLM()
    planner = SoloShowPlanningEngine()
    executive = NyxExecutive(
        planner,
        stage,
        CharacterConstitution.from_mapping(
            {"identity": "Nyx", "interests": ["testing assumptions"]},
            profile_id="nyx",
        ),
    )
    pipeline = VtuberPipeline(
        StopAfterActorTurns(actor, target_turns=3),
        actor,
        RecordingTTS(),
        FakeVTS(),
        FakeAudio(),
        tmp_path / "solo-show-output",
        session_id=session_id,
        room_id="room",
        idle_actions=(),
        stage_runtime=stage,
        nyx_executive=executive,
        autonomy_settings=AutonomyLoopSettings(
            enabled=True,
            idle_after_seconds=0.0,
            min_interval_seconds=0.0,
            max_turns_per_hour=10,
            max_consecutive_turns=6,
        ),
    )

    asyncio.run(pipeline.run())

    assert len(actor.contexts) == 3
    assert [
        context["live_state"]["next_beat"]["phase"]
        for context in actor.contexts
    ] == ["hook", "challenge", "payoff"]
    assert stage.state.show_segment.status == "completed"
    assert stage.state.show_segment.beat_index == 3
    assert stage.state.show_segment.entry_summary == "今晚我想从月亮聊起。"
    assert stage.state.show_segment.payoff == "今晚我想从月亮聊起。"
    events = [event for event, _ in stage.event_log.events(session_id)]
    assert sum(event.kind == "show.beat.completed" for event in events) == 3
    assert sum(event.kind == "show.segment.completed" for event in events) == 1
    assert sum(event.kind == "clip.candidate" for event in events) == 3
    for event in events:
        if event.kind != "show.beat.completed":
            continue
        for retired_field in (
            "possible_branches", "exit_condition", "entry_summary",
            "intervention_cue", "beat_job", "tension", "evidence",
            "interrupt_policy",
        ):
            assert retired_field not in event.payload
    assert "LIVE_RUNTIME_READY stage=True autonomy=True" in caplog.text


def test_direct_audience_mode_preserves_legacy_one_message_one_reply(tmp_path):
    session_id = "direct-audience-session"
    stage = StageRuntime(
        session_id=session_id,
        event_log=EventLog(tmp_path / "direct-events.jsonl"),
    )
    stage.emit("session.started", source="system")
    stage.emit(
        "operator.contract",
        source="operator",
        payload={"autonomy_enabled": True},
    )
    actor = RecordingLLM()
    executive = NyxExecutive(
        DynamicPlanningEngine(),
        stage,
        CharacterConstitution.from_mapping({"identity": "Nyx"}, profile_id="nyx"),
    )
    pipeline = VtuberPipeline(
        SimulatedChatInput(
            [
                ChatMessage(
                    "观众甲",
                    "直接回复兼容测试",
                    platform="simulated",
                    user_id="viewer-1",
                    message_id="message-1",
                    session_id=session_id,
                )
            ],
            delay_seconds=0,
        ),
        actor,
        RecordingTTS(),
        FakeVTS(),
        FakeAudio(),
        tmp_path / "direct-output",
        session_id=session_id,
        room_id="room",
        idle_actions=(),
        stage_runtime=stage,
        nyx_executive=executive,
        autonomy_settings=AutonomyLoopSettings(
            enabled=True,
            idle_after_seconds=60.0,
            min_interval_seconds=60.0,
            audience_mode="direct",
        ),
    )

    asyncio.run(pipeline.run())
    assert len(actor.contexts) == 1


def test_hybrid_audience_mode_replies_without_waiting_for_executive(tmp_path):
    session_id = "hybrid-audience-session"
    stage = StageRuntime(
        session_id=session_id,
        event_log=EventLog(tmp_path / "hybrid-events.jsonl"),
    )
    stage.emit("session.started", source="system")
    stage.emit(
        "operator.contract",
        source="operator",
        payload={"autonomy_enabled": True},
    )
    actor = RecordingLLM()
    planner = DynamicPlanningEngine()
    pipeline = VtuberPipeline(
        SimulatedChatInput(
            [
                ChatMessage(
                    "观众甲",
                    "这条弹幕应该立刻回复",
                    platform="simulated",
                    message_id="hybrid-message-1",
                    session_id=session_id,
                )
            ],
            delay_seconds=0,
        ),
        actor,
        RecordingTTS(),
        FakeVTS(),
        FakeAudio(),
        tmp_path / "hybrid-output",
        session_id=session_id,
        idle_actions=(),
        stage_runtime=stage,
        nyx_executive=NyxExecutive(
            planner,
            stage,
            CharacterConstitution.from_mapping({"identity": "Nyx"}, profile_id="nyx"),
        ),
        autonomy_settings=AutonomyLoopSettings(
            enabled=True,
            idle_after_seconds=60.0,
            min_interval_seconds=60.0,
            audience_mode="hybrid",
        ),
    )

    asyncio.run(pipeline.run())

    assert len(actor.contexts) == 1
    assert actor.contexts[0]["turn_kind"] == "audience_message"
    events = [event for event, _ in stage.event_log.events(session_id)]
    audience_turn_kinds = [
        event.kind for event in events
        if event.kind in {
            "audience.message", "actor.turn.started", "actor.turn.completed",
        }
    ]
    assert audience_turn_kinds == [
        "audience.message",
        "actor.turn.started",
        "actor.turn.completed",
    ]
    assert all(
        context["recent_events"][-1]["kind"] == "actor.turn.completed"
        for context in planner.contexts
    )


def test_hybrid_audience_feedback_triggers_one_coalesced_route_replan(tmp_path):
    session_id = "audience-route-replan-session"
    stage = StageRuntime(
        session_id=session_id,
        event_log=EventLog(tmp_path / "route-replan-events.jsonl"),
    )
    stage.emit("session.started", source="system")
    stage.emit(
        "operator.contract",
        source="operator",
        payload={"autonomy_enabled": True},
    )
    message = ChatMessage(
        "观众甲", "这个方向不对", platform="simulated",
        message_id="route-feedback", session_id=session_id,
    )
    planner = WaitPlanningEngine()
    pipeline = VtuberPipeline(
        ImmediateAudienceThenDelayedStop(message),
        RecordingLLM(),
        RecordingTTS(),
        FakeVTS(),
        FakeAudio(),
        tmp_path / "route-replan-output",
        session_id=session_id,
        idle_actions=(),
        stage_runtime=stage,
        nyx_executive=NyxExecutive(
            planner,
            stage,
            CharacterConstitution.from_mapping({"identity": "Nyx"}, profile_id="nyx"),
        ),
        autonomy_settings=AutonomyLoopSettings(
            enabled=True,
            idle_after_seconds=60.0,
            min_interval_seconds=60.0,
            audience_mode="hybrid",
        ),
    )

    asyncio.run(pipeline.run())

    assert len(planner.contexts) == 1
    recent = planner.contexts[0]["recent_events"]
    assert any(
        item["kind"] == "audience.message"
        and item["payload"]["text"] == "这个方向不对"
        for item in recent
    )


def test_audience_arrival_interrupts_autonomous_playback_and_discards_the_beat(tmp_path):
    session_id = "playback-preemption-session"
    stage = StageRuntime(
        session_id=session_id,
        event_log=EventLog(tmp_path / "preemption-events.jsonl"),
    )
    stage.emit("session.started", source="system")
    stage.emit(
        "operator.contract",
        source="operator",
        payload={"autonomy_enabled": True},
    )
    message = ChatMessage(
        "观众甲", "先听我说", platform="simulated", user_id="viewer-1",
        message_id="preempt-message", session_id=session_id,
    )
    tts = SlowChunkTTS()
    pipeline = VtuberPipeline(
        AudienceDuringPlayback(message, tts.playback_started),
        RecordingLLM(),
        tts,
        PreemptionVTS(),
        FakeAudio(),
        tmp_path / "preemption-output",
        session_id=session_id,
        idle_actions=(),
        stage_runtime=stage,
        nyx_executive=NyxExecutive(
            DynamicPlanningEngine(),
            stage,
            CharacterConstitution.from_mapping({"identity": "Nyx"}, profile_id="nyx"),
        ),
        autonomy_settings=AutonomyLoopSettings(
            enabled=True,
            idle_after_seconds=0.0,
            min_interval_seconds=100.0,
            max_turns_per_hour=2,
            max_consecutive_turns=1,
        ),
    )

    asyncio.run(pipeline.run())

    events = [event for event, _ in stage.event_log.events(session_id)]
    kinds = [event.kind for event in events]
    assert "actor.turn.interrupted" in kinds
    assert "show.beat.interrupted" in kinds
    assert "show.beat.completed" not in kinds
    assert not stage.state.show_segment.active
    audience_completed = next(
        event for event in events
        if event.kind == "actor.turn.completed" and event.payload.get("origin") == "audience"
    )
    # This includes generator cancellation and Windows CI scheduling under
    # coverage; the live contract is sub-second floor handoff, not a synthetic
    # 300 ms scheduler benchmark.
    assert audience_completed.payload["audience_wait_ms"] < 1000
    interrupted = next(event for event in events if event.kind == "actor.turn.interrupted")
    assert interrupted.payload["response"] == ""
    assert interrupted.payload["generated_response"]
    assert tts.closed_streams == 2
