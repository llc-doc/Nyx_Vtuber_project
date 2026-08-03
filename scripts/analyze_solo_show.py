"""Summarize solo-show structure from an accepted stage event log."""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
import re
from typing import Any


RESERVED_MARKER_RE = re.compile(
    r"<\s*/?\s*(?:ACT|MOTION|EXP|POSE|PROP|MODE)\b[^>]*>",
    re.IGNORECASE,
)
COMPLETE_SPOKEN_END_RE = re.compile(r"[。！？!?…\.][\"”’）】》]*\s*$")
DANGLING_CLAUSE_END_RE = re.compile(r"[，,；;：:\-—][\"”’）】》]*\s*$")


def percentile(values: list[float], fraction: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = max(0, min(len(ordered) - 1, int((len(ordered) - 1) * fraction + 0.999999)))
    return round(ordered[index], 1)


def text_tokens(value: str) -> set[str]:
    compact = re.sub(r"\s+", "", str(value or "").casefold())
    if len(compact) < 3:
        return {compact} if compact else set()
    return {compact[index:index + 3] for index in range(len(compact) - 2)}


def read_events(path: Path) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as stream:
        for line_number, raw in enumerate(stream, start=1):
            if not raw.strip():
                continue
            record = json.loads(raw)
            event = record.get("event")
            if not isinstance(event, dict):
                raise ValueError(f"missing event object at line {line_number}")
            events.append(event)
    return events


def select_session(events: list[dict[str, Any]], session_id: str = "") -> tuple[str, list[dict[str, Any]]]:
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for event in events:
        grouped[str(event.get("session_id", ""))].append(event)
    if session_id:
        if session_id not in grouped:
            raise ValueError(f"session not found: {session_id}")
        return session_id, grouped[session_id]
    if not grouped:
        raise ValueError("stage event log contains no events")
    selected = max(
        grouped,
        key=lambda key: max(float(item.get("created_at", 0.0)) for item in grouped[key]),
    )
    return selected, grouped[selected]


def analyze(events: list[dict[str, Any]], session_id: str = "") -> dict[str, Any]:
    selected, session_events = select_session(events, session_id)
    starts: dict[str, dict[str, Any]] = {}
    completed: set[str] = set()
    beats: dict[str, list[dict[str, Any]]] = defaultdict(list)
    clip_candidates = 0
    audience_turns = 0
    autonomous_turns = 0
    operator_interventions = 0
    executive_failures = 0
    executive_proposals_accepted = 0
    failure_reasons: Counter[str] = Counter()
    phase_counts: Counter[str] = Counter()
    autonomous_latencies: list[float] = []
    audience_waits: list[float] = []
    audience_first_audio: list[float] = []
    audience_messages = 0
    executive_rejections = 0
    executive_superseded = 0
    executive_rejection_codes: Counter[str] = Counter()
    audience_preemptions = 0
    incomplete_streams = 0
    locally_incomplete_responses = 0
    discarded_stream_characters = 0
    protocol_leaks = 0
    repeated_completed_topics = 0
    phase_contract_violations = 0
    completed_topic_keys: set[str] = set()
    autonomous_responses: list[str] = []

    for event in session_events:
        kind = str(event.get("kind", ""))
        payload = event.get("payload", {})
        if not isinstance(payload, dict):
            payload = {}
        if kind == "nyx.proposal.accepted":
            executive_proposals_accepted += 1
            if payload.get("segment_action") == "start":
                segment_id = str(payload.get("segment_id", "") or event.get("event_id", ""))
                starts[segment_id] = payload
                topic_key = "".join(str(payload.get("topic", "")).casefold().split())
                if topic_key and topic_key in completed_topic_keys:
                    repeated_completed_topics += 1
                if str(payload.get("segment_phase", "")) != "hook":
                    phase_contract_violations += 1
            action = str(payload.get("segment_action", ""))
            phase = str(payload.get("segment_phase", ""))
            if (action == "close") != (phase == "payoff"):
                phase_contract_violations += 1
        elif kind == "show.beat.completed":
            beats[str(payload.get("segment_id", ""))].append(payload)
            phase_counts[str(payload.get("phase", "")) or "unknown"] += 1
        elif kind == "show.segment.completed":
            completed.add(str(payload.get("segment_id", "")))
            topic_key = "".join(str(payload.get("topic", "")).casefold().split())
            if topic_key:
                completed_topic_keys.add(topic_key)
        elif kind == "clip.candidate":
            clip_candidates += 1
        elif kind == "actor.turn.completed":
            origin = str(payload.get("origin", ""))
            audience_turns += int(origin == "audience")
            autonomous_turns += int(origin == "nyx_autonomous")
            if origin == "nyx_autonomous":
                try:
                    autonomous_latencies.append(float(payload.get("latency_ms", 0.0)))
                except (TypeError, ValueError):
                    pass
                autonomous_responses.append(str(payload.get("response", "")))
            if origin == "audience":
                try:
                    wait_ms = float(payload.get("audience_wait_ms", 0.0))
                    first_audio_ms = float(payload.get("first_audio_ms", 0.0))
                    audience_waits.append(wait_ms)
                    audience_first_audio.append(wait_ms + first_audio_ms)
                except (TypeError, ValueError):
                    pass
            finish_reason = str(payload.get("stream_finish_reason", "")).casefold()
            stop_reason = str(payload.get("stream_stop_reason", "")).casefold()
            if finish_reason in {"length", "max_output_tokens", "incomplete", "content_filter"}:
                incomplete_streams += 1
            response = str(payload.get("response", "")).strip()
            if response and (
                DANGLING_CLAUSE_END_RE.search(response)
                or (
                    stop_reason in {
                        "sentence_budget", "character_budget", "audience_preempted",
                    }
                    and not COMPLETE_SPOKEN_END_RE.search(response)
                )
            ):
                locally_incomplete_responses += 1
            try:
                discarded_stream_characters += int(payload.get("discarded_chars", 0))
            except (TypeError, ValueError):
                pass
            if RESERVED_MARKER_RE.search(str(payload.get("response", ""))):
                protocol_leaks += 1
        elif kind == "audience.message":
            audience_messages += 1
        elif kind == "nyx.executive.failed":
            executive_failures += 1
            reason = str(payload.get("error", "")).strip() or "unknown"
            failure_reasons[reason] += 1
        elif kind == "nyx.executive.rejected":
            executive_rejections += 1
            executive_rejection_codes[str(payload.get("code", "unknown"))] += 1
        elif kind == "nyx.executive.superseded":
            executive_superseded += 1
        elif kind == "nyx.proposal.cancelled":
            audience_preemptions += int(payload.get("reason") == "audience_preempted")
        elif kind.startswith("operator.") and kind != "operator.contract":
            operator_interventions += 1

    all_beats = [beat for segment_beats in beats.values() for beat in segment_beats]
    entry_ready = sum(bool(str(beat.get("entry_summary", "")).strip()) for beat in all_beats)
    completed_beats = [len(beats.get(segment_id, ())) for segment_id in completed]
    spoken_turns = audience_turns + autonomous_turns
    timestamps = [float(event.get("created_at", 0.0)) for event in session_events]
    high_similarity_pairs = 0
    for previous, current in zip(autonomous_responses, autonomous_responses[1:]):
        left, right = text_tokens(previous), text_tokens(current)
        union = left | right
        similarity = len(left & right) / len(union) if union else 0.0
        high_similarity_pairs += int(similarity >= 0.55)
    return {
        "session_id": selected,
        "segments_started": len(starts),
        "segments_completed": len(completed & starts.keys()),
        "segment_completion_rate": (
            round(len(completed & starts.keys()) / len(starts), 3) if starts else 0.0
        ),
        "unfinished_segment_ids": sorted(starts.keys() - completed),
        "beats_completed": len(all_beats),
        "average_beats_per_completed_segment": (
            round(sum(completed_beats) / len(completed_beats), 2) if completed_beats else 0.0
        ),
        "entry_summary_coverage": (
            round(entry_ready / len(all_beats), 3) if all_beats else 0.0
        ),
        "clip_candidates": clip_candidates,
        "phase_counts": dict(sorted(phase_counts.items())),
        "autonomous_turns": autonomous_turns,
        "average_autonomous_turn_latency_ms": (
            round(sum(autonomous_latencies) / len(autonomous_latencies), 1)
            if autonomous_latencies else 0.0
        ),
        "direct_audience_turn_ratio": (
            round(audience_turns / spoken_turns, 3) if spoken_turns else 0.0
        ),
        "audience_messages": audience_messages,
        "audience_response_coverage": (
            round(audience_turns / audience_messages, 3) if audience_messages else 0.0
        ),
        "average_audience_to_actor_start_ms": (
            round(sum(audience_waits) / len(audience_waits), 1) if audience_waits else 0.0
        ),
        "p95_audience_to_actor_start_ms": percentile(audience_waits, 0.95),
        "average_audience_to_first_audio_ms": (
            round(sum(audience_first_audio) / len(audience_first_audio), 1)
            if audience_first_audio else 0.0
        ),
        "p95_audience_to_first_audio_ms": percentile(audience_first_audio, 0.95),
        "audience_preemptions": audience_preemptions,
        "operator_interventions": operator_interventions,
        "executive_proposals_accepted": executive_proposals_accepted,
        "executive_failures": executive_failures,
        "executive_contract_rejections": executive_rejections,
        "executive_rejection_codes": dict(executive_rejection_codes.most_common()),
        "executive_superseded": executive_superseded,
        "executive_failure_rate": (
            round(
                executive_failures
                / (executive_proposals_accepted + executive_failures),
                3,
            )
            if executive_proposals_accepted + executive_failures
            else 0.0
        ),
        "executive_failure_reasons": dict(failure_reasons.most_common()),
        "incomplete_streams": incomplete_streams,
        "locally_incomplete_responses": locally_incomplete_responses,
        "discarded_stream_characters": discarded_stream_characters,
        "protocol_leaks": protocol_leaks,
        "repeated_completed_topics": repeated_completed_topics,
        "phase_contract_violations": phase_contract_violations,
        "high_similarity_autonomous_turn_pairs": high_similarity_pairs,
        "session_duration_seconds": (
            round(max(timestamps) - min(timestamps), 1) if timestamps else 0.0
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "events",
        nargs="?",
        type=Path,
        default=Path("output/logs/stage_events.jsonl"),
    )
    parser.add_argument("--session-id", default="")
    parser.add_argument("--json", action="store_true", dest="as_json")
    args = parser.parse_args()
    report = analyze(read_events(args.events), args.session_id)
    if args.as_json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        for key, value in report.items():
            print(f"{key}: {value}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
