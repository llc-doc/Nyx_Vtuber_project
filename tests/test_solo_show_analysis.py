from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path


SCRIPT = Path(__file__).parents[1] / "scripts" / "analyze_solo_show.py"
SPEC = spec_from_file_location("analyze_solo_show", SCRIPT)
MODULE = module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(MODULE)


def event(kind, payload=None, *, session_id="session-1", created_at=1.0):
    return {
        "event_id": f"{kind}-{created_at}",
        "session_id": session_id,
        "kind": kind,
        "created_at": created_at,
        "payload": payload or {},
    }


def test_solo_show_report_tracks_completion_entry_readiness_and_clips():
    events = [
        event(
            "nyx.proposal.accepted",
            {
                "segment_action": "start", "segment_id": "segment-1",
                "topic": "A topic", "content_mode": "opinion",
            },
        ),
        event(
            "show.beat.completed",
            {
                "segment_id": "segment-1", "proposal_id": "nyx.proposal.accepted-1.0",
                "segment_action": "start", "phase": "hook",
                "response_excerpt": "What is happening now", "content_mode": "opinion",
            },
            created_at=2.0,
        ),
        event(
            "show.beat.completed",
            {"segment_id": "segment-1", "entry_summary": "The promised payoff is close"},
            created_at=3.0,
        ),
        event("clip.candidate", {"segment_id": "segment-1"}, created_at=4.0),
        event(
            "show.segment.completed",
            {"segment_id": "segment-1", "payoff": "An answer", "payoff_kind": "insight"},
            created_at=5.0,
        ),
        event(
            "actor.turn.completed",
            {"origin": "nyx_autonomous", "latency_ms": 1250.0},
            created_at=6.0,
        ),
        event(
            "nyx.executive.failed",
            {"error": "invalid priority fixture"},
            created_at=7.0,
        ),
    ]

    report = MODULE.analyze(events)

    assert report["segments_started"] == 1
    assert report["segments_completed"] == 1
    assert report["segment_completion_rate"] == 1.0
    assert report["unfinished_segment_ids"] == []
    assert report["average_beats_per_completed_segment"] == 2.0
    assert report["entry_summary_coverage"] == 1.0
    assert report["clip_candidates"] == 1
    assert report["phase_counts"] == {"hook": 1, "unknown": 1}
    assert report["average_autonomous_turn_latency_ms"] == 1250.0
    assert report["direct_audience_turn_ratio"] == 0.0
    assert report["executive_proposals_accepted"] == 1
    assert report["executive_failures"] == 1
    assert report["executive_failure_rate"] == 0.5
    assert report["executive_failure_reasons"] == {"invalid priority fixture": 1}
    assert report["session_duration_seconds"] == 6.0
    assert report["empty_topic_proposals"] == 0
    assert report["payoff_kind_counts"] == {"insight": 1}


def test_report_exposes_grounding_route_change_and_replacement_quality():
    events = [
        event(
            "nyx.proposal.accepted",
            {
                "segment_action": "start", "segment_id": "segment-1",
                "topic": "Stale route", "content_mode": "opinion",
            },
            created_at=0.1,
        ),
        event(
            "show.beat.completed",
            {
                "segment_id": "segment-1", "proposal_id": "nyx.proposal.accepted-0.1",
                "segment_action": "start", "phase": "hook",
                "topic": "Stale route", "content_mode": "opinion",
            },
            created_at=0.2,
        ),
        event("audience.message", {"text": "那不是真的"}, created_at=1.0),
        event(
            "nyx.proposal.accepted",
            {
                "segment_action": "replace", "segment_id": "segment-2",
                "topic": "Corrected route", "audience_effect": "correct",
                "content_mode": "grounded",
                "factual_anchors": ["audience.message-1.0"],
            },
            created_at=1.2,
        ),
        event(
            "show.beat.completed",
            {
                "segment_id": "segment-2", "proposal_id": "nyx.proposal.accepted-1.2",
                "segment_action": "replace", "phase": "hook",
                "replaced_segment_id": "segment-1",
                "topic": "Corrected route", "content_mode": "grounded",
                "factual_anchors": ["audience.message-1.0"],
            },
            created_at=2.0,
        ),
        event("show.beat.interrupted", {"segment_id": "segment-2"}, created_at=2.2),
    ]

    report = MODULE.analyze(events)

    assert report["segments_replaced"] == 1
    assert report["segments_abandoned"] == 1
    assert report["unfinished_segment_ids"] == ["segment-2"]
    assert report["audience_corrections"] == 1
    assert report["average_audience_to_route_change_ms"] == 200.0
    assert report["grounded_beats"] == 1
    assert report["grounding_violations"] == 0
    assert report["beats_interrupted"] == 1


def test_report_exposes_audience_latency_stream_safety_and_preemption():
    events = [
        event(
            "audience.message",
            {"message_id": "m1", "received_at": 1.0},
            created_at=1.0,
        ),
        event(
            "actor.turn.completed",
            {
                "origin": "audience",
                "response": "对呀！我不用起身摸开关，",
                "audience_wait_ms": 120.0,
                "first_audio_ms": 880.0,
                "stream_finish_reason": "stop",
                "stream_stop_reason": "sentence_budget",
                "discarded_chars": 0,
            },
            created_at=2.0,
        ),
        event(
            "nyx.proposal.cancelled",
            {"reason": "audience_preempted_during_playback"},
            created_at=2.1,
        ),
        event(
            "nyx.executive.rejected",
            {"reason": "synthetic contract mismatch", "code": "invalid_json"},
            created_at=2.2,
        ),
        event(
            "nyx.executive.superseded",
            {"code": "stage_changed_during_request"},
            created_at=2.3,
        ),
    ]

    report = MODULE.analyze(events)

    assert report["audience_response_coverage"] == 1.0
    assert report["average_audience_to_actor_start_ms"] == 120.0
    assert report["p95_audience_to_first_audio_ms"] == 1000.0
    assert report["audience_preemptions"] == 1
    assert report["executive_contract_rejections"] == 1
    assert report["executive_rejection_codes"] == {"invalid_json": 1}
    assert report["executive_superseded"] == 1
    assert report["protocol_leaks"] == 0
    assert report["incomplete_streams"] == 0
    assert report["locally_incomplete_responses"] == 1
