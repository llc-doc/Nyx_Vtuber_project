"""Deterministic live-stage state, policy decisions, and append-only replay.

The stage runtime is deliberately independent from the LLM and avatar adapters.
Semantic decisions arrive as proposals; only accepted events enter the fact log,
and :class:`StageReducer` is the sole constructor of derived ``StageState``.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import threading
import time
from typing import Any, Iterable
from uuid import uuid4


MAX_EVENT_BYTES = 64 * 1024
ALLOWED_PROPOSAL_INTENTS = {
    "react_cluster",
    "continue_topic",
    "ask_audience",
    "callback",
    "poll_result",
    "transition",
}
ALLOWED_INTERRUPT_POLICIES = {"never", "when_idle", "replace_lower_priority"}
ALLOWED_SEGMENT_ACTIONS = {"start", "advance", "close", "replace"}
ALLOWED_SEGMENT_PHASES = {
    "hook",
    "develop",
    "challenge",
    "rehook",
    "audience_window",
    "payoff",
}
MAX_SEGMENT_BEATS = 6
ALLOWED_CONTENT_MODES = {"grounded", "opinion", "hypothetical"}
ALLOWED_AUDIENCE_EFFECTS = {"none", "engage", "redirect", "correct"}
ALLOWED_PAYOFF_KINDS = {"insight", "decision", "reveal", "result", "callback"}
GROUNDING_EVENT_KINDS = {
    "audience.message",
    "audience.entered",
    "performance.started",
    "performance.completed",
    "song.started",
    "song.completed",
}


def _utc_iso(timestamp: float | None = None) -> str:
    value = time.time() if timestamp is None else float(timestamp)
    return datetime.fromtimestamp(value, timezone.utc).isoformat(timespec="milliseconds")


def _json_copy(value: Any) -> Any:
    """Return a JSON-safe detached copy or raise a useful validation error."""
    try:
        return json.loads(json.dumps(value, ensure_ascii=False, separators=(",", ":")))
    except (TypeError, ValueError) as exc:
        raise ValueError("stage payload must be JSON serializable") from exc


@dataclass(frozen=True)
class StageEvent:
    """One immutable accepted-or-rejected input to the stage policy."""

    event_id: str
    session_id: str
    kind: str
    source: str
    created_at: float
    payload: dict[str, Any] = field(default_factory=dict)
    expected_revision: int | None = None
    expires_at: float | None = None
    priority: int = 0
    correlation_id: str = ""

    @classmethod
    def create(
        cls,
        *,
        session_id: str,
        kind: str,
        source: str,
        payload: dict[str, Any] | None = None,
        expected_revision: int | None = None,
        expires_at: float | None = None,
        priority: int = 0,
        correlation_id: str = "",
        event_id: str | None = None,
        created_at: float | None = None,
    ) -> "StageEvent":
        return cls(
            event_id=str(event_id or uuid4().hex),
            session_id=str(session_id).strip(),
            kind=str(kind).strip(),
            source=str(source).strip(),
            created_at=time.time() if created_at is None else float(created_at),
            payload=_json_copy(payload or {}),
            expected_revision=(
                None if expected_revision is None else int(expected_revision)
            ),
            expires_at=None if expires_at is None else float(expires_at),
            priority=int(priority),
            correlation_id=str(correlation_id).strip(),
        )

    def to_dict(self) -> dict[str, Any]:
        return _json_copy(asdict(self))

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> "StageEvent":
        if not isinstance(value, dict):
            raise ValueError("stage event must be an object")
        return cls.create(
            event_id=str(value.get("event_id", "")),
            session_id=str(value.get("session_id", "")),
            kind=str(value.get("kind", "")),
            source=str(value.get("source", "")),
            created_at=float(value.get("created_at", 0.0)),
            payload=value.get("payload") if isinstance(value.get("payload"), dict) else {},
            expected_revision=value.get("expected_revision"),
            expires_at=value.get("expires_at"),
            priority=int(value.get("priority", 0)),
            correlation_id=str(value.get("correlation_id", "")),
        )


@dataclass(frozen=True)
class StageProposal:
    """A self-authored semantic proposal from Nyx Executive."""

    proposal_id: str
    session_id: str
    expected_revision: int
    intent: str
    origin: str
    why_nyx_cares: str
    stance: str = ""
    topic: str = ""
    hook: str = ""
    possible_branches: tuple[str, ...] = ()
    exit_condition: str = ""
    callback_plan: str = ""
    segment_id: str = ""
    segment_action: str = ""
    segment_phase: str = ""
    segment_promise: str = ""
    entry_summary: str = ""
    intervention_cue: str = ""
    payoff: str = ""
    beat_job: str = ""
    new_information: str = ""
    tension: str = ""
    delivery_mode: str = "lively_concise"
    evidence: tuple[str, ...] = ()
    factual_anchors: tuple[str, ...] = ()
    content_mode: str = "opinion"
    audience_effect: str = "none"
    payoff_kind: str = ""
    replaced_segment_id: str = ""
    expires_at: float = 0.0
    priority: int = 0
    interrupt_policy: str = "when_idle"

    @classmethod
    def create(
        cls,
        *,
        session_id: str,
        expected_revision: int,
        intent: str,
        origin: str,
        why_nyx_cares: str,
        stance: str = "",
        topic: str = "",
        hook: str = "",
        possible_branches: Iterable[str] = (),
        exit_condition: str = "",
        callback_plan: str = "",
        segment_id: str = "",
        segment_action: str = "",
        segment_phase: str = "",
        segment_promise: str = "",
        entry_summary: str = "",
        intervention_cue: str = "",
        payoff: str = "",
        beat_job: str = "",
        new_information: str = "",
        tension: str = "",
        delivery_mode: str = "lively_concise",
        evidence: Iterable[str] = (),
        factual_anchors: Iterable[str] = (),
        content_mode: str = "opinion",
        audience_effect: str = "none",
        payoff_kind: str = "",
        replaced_segment_id: str = "",
        expires_at: float | None = None,
        ttl_seconds: float = 30.0,
        priority: int = 0,
        interrupt_policy: str = "when_idle",
        proposal_id: str | None = None,
    ) -> "StageProposal":
        expiry = time.time() + max(0.1, float(ttl_seconds)) if expires_at is None else expires_at
        resolved_proposal_id = str(proposal_id or uuid4().hex)
        normalized_segment_action = str(segment_action).strip()
        resolved_segment_id = str(segment_id).strip()
        if normalized_segment_action in {"start", "replace"} and not resolved_segment_id:
            resolved_segment_id = resolved_proposal_id
        return cls(
            proposal_id=resolved_proposal_id,
            session_id=str(session_id).strip(),
            expected_revision=int(expected_revision),
            intent=str(intent).strip(),
            origin=str(origin).strip(),
            why_nyx_cares=str(why_nyx_cares).strip(),
            stance=str(stance).strip(),
            topic=str(topic).strip(),
            hook=str(hook).strip(),
            possible_branches=tuple(str(item).strip() for item in possible_branches if str(item).strip()),
            exit_condition=str(exit_condition).strip(),
            callback_plan=str(callback_plan).strip(),
            segment_id=resolved_segment_id,
            segment_action=normalized_segment_action,
            segment_phase=str(segment_phase).strip(),
            segment_promise=str(segment_promise).strip(),
            entry_summary=str(entry_summary).strip(),
            intervention_cue=str(intervention_cue).strip(),
            payoff=str(payoff).strip(),
            beat_job=str(beat_job).strip() or str(hook).strip(),
            new_information=str(new_information).strip(),
            tension=str(tension).strip(),
            delivery_mode=str(delivery_mode).strip() or "lively_concise",
            evidence=tuple(str(item).strip() for item in evidence if str(item).strip()),
            factual_anchors=tuple(str(item).strip() for item in factual_anchors if str(item).strip()),
            content_mode=str(content_mode).strip().casefold(),
            audience_effect=str(audience_effect).strip().casefold(),
            payoff_kind=str(payoff_kind).strip().casefold(),
            replaced_segment_id=str(replaced_segment_id).strip(),
            expires_at=float(expiry),
            priority=int(priority),
            interrupt_policy=str(interrupt_policy).strip(),
        )

    def to_event(self) -> StageEvent:
        return StageEvent.create(
            event_id=self.proposal_id,
            session_id=self.session_id,
            kind="nyx.proposal.accepted",
            source="nyx_executive",
            expected_revision=self.expected_revision,
            expires_at=self.expires_at,
            priority=self.priority,
            correlation_id=self.proposal_id,
            payload={
                "intent": self.intent,
                "origin": self.origin,
                "why_nyx_cares": self.why_nyx_cares,
                "stance": self.stance,
                "topic": self.topic,
                "hook": self.hook,
                "possible_branches": list(self.possible_branches),
                "exit_condition": self.exit_condition,
                "callback_plan": self.callback_plan,
                "segment_id": self.segment_id,
                "segment_action": self.segment_action,
                "segment_phase": self.segment_phase,
                "segment_promise": self.segment_promise,
                "entry_summary": self.entry_summary,
                "intervention_cue": self.intervention_cue,
                "payoff": self.payoff,
                "beat_job": self.beat_job,
                "new_information": self.new_information,
                "tension": self.tension,
                "delivery_mode": self.delivery_mode,
                "evidence": list(self.evidence),
                "factual_anchors": list(self.factual_anchors),
                "content_mode": self.content_mode,
                "audience_effect": self.audience_effect,
                "payoff_kind": self.payoff_kind,
                "replaced_segment_id": self.replaced_segment_id,
                "interrupt_policy": self.interrupt_policy,
            },
        )


@dataclass(frozen=True)
class ShowSegmentState:
    """The currently visible solo-show promise and its progress."""

    segment_id: str = ""
    title: str = ""
    promise: str = ""
    phase: str = ""
    beat_index: int = 0
    entry_summary: str = ""
    intervention_cue: str = ""
    payoff: str = ""
    payoff_kind: str = ""
    last_new_information: str = ""
    status: str = "inactive"
    started_at: float = 0.0
    updated_at: float = 0.0

    @property
    def active(self) -> bool:
        return self.status in {"active", "closing"} and bool(self.segment_id)

    def to_dict(self) -> dict[str, Any]:
        return _json_copy(asdict(self))


@dataclass(frozen=True)
class StageState:
    """Derived, rebuildable live-stage view. It is never edited directly."""

    session_id: str
    revision: int = 0
    scene: str = "opening"
    goal: str = ""
    energy: str = "calm"
    inner_drive: str = ""
    current_stance: str = ""
    active_topic: str = ""
    open_threads: tuple[str, ...] = ()
    suggested_topics: tuple[str, ...] = ()
    floor: str = "idle"
    autonomy_enabled: bool = False
    audience_message_count: int = 0
    recently_completed_topics: tuple[str, ...] = ()
    grounding_anchor_ids: tuple[str, ...] = ()
    audience_anchor_ids: tuple[str, ...] = ()
    pending_proposal_id: str = ""
    show_segment: ShowSegmentState = field(default_factory=ShowSegmentState)
    next_window: dict[str, Any] = field(default_factory=dict)
    safety: dict[str, Any] = field(default_factory=dict)
    last_event_id: str = ""
    last_event_at: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return _json_copy(asdict(self))

    def actor_context(self) -> dict[str, Any]:
        """Return the compact, identity-free stage brief safe for the Actor LLM."""
        context: dict[str, Any] = {
            "revision": self.revision,
            "scene": self.scene,
            "energy": self.energy,
            "floor": self.floor,
            "autonomy": self.autonomy_enabled,
            "audience_messages_seen": self.audience_message_count,
        }
        optional = {
            "goal": self.goal,
            "inner_drive": self.inner_drive,
            "stance": self.current_stance,
            "topic": self.active_topic,
        }
        context.update({key: value for key, value in optional.items() if value})
        if self.open_threads:
            context["open_threads"] = list(self.open_threads)
        if self.suggested_topics:
            context["operator_suggestions"] = list(self.suggested_topics)
        if self.next_window:
            context["next_window"] = _json_copy(self.next_window)
        if self.safety:
            context["safety"] = _json_copy(self.safety)
        if self.show_segment.segment_id:
            context["show_segment"] = self.show_segment.to_dict()
        if self.recently_completed_topics:
            context["recently_completed_topics"] = list(self.recently_completed_topics)
        return context


@dataclass(frozen=True)
class PolicyDecision:
    accepted: bool
    code: str
    reason: str
    event_id: str
    revision_before: int
    revision_after: int

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class PolicyGate:
    """Structural authority boundary; it never chooses semantic content."""

    _EMERGENCY_KINDS = {"emergency.stop", "operator.resume", "session.ended"}

    def __init__(self, *, max_event_bytes: int = MAX_EVENT_BYTES):
        self.max_event_bytes = max(1024, int(max_event_bytes))

    def evaluate(
        self,
        state: StageState,
        event: StageEvent,
        *,
        now: float | None = None,
    ) -> PolicyDecision:
        timestamp = time.time() if now is None else float(now)
        revision = state.revision

        def reject(code: str, reason: str) -> PolicyDecision:
            return PolicyDecision(False, code, reason, event.event_id, revision, revision)

        def topic_key(value: Any) -> str:
            return "".join(str(value or "").casefold().split())

        if not event.event_id or not event.session_id or not event.kind or not event.source:
            return reject("invalid_identity", "event id, session, kind, and source are required")
        if event.session_id != state.session_id:
            return reject("session_mismatch", "event belongs to a different live session")
        if event.expires_at is not None and timestamp >= event.expires_at:
            return reject("expired", "event or proposal has expired")
        if event.expected_revision is not None and event.expected_revision != revision:
            return reject(
                "stale_revision",
                f"expected revision {event.expected_revision}, current revision is {revision}",
            )
        try:
            encoded = json.dumps(event.to_dict(), ensure_ascii=False).encode("utf-8")
        except (TypeError, ValueError) as exc:
            return reject("invalid_payload", str(exc))
        if len(encoded) > self.max_event_bytes:
            return reject("payload_too_large", "event exceeds the local size limit")
        if state.floor == "emergency" and event.kind not in self._EMERGENCY_KINDS:
            return reject("emergency_active", "only resume or shutdown is allowed after emergency stop")
        if event.kind.startswith("operator.") and event.source != "operator":
            return reject("invalid_source", "operator events require the operator source")
        if event.kind == "nyx.proposal.accepted" and event.source != "nyx_executive":
            return reject("invalid_source", "stage proposals require the Nyx Executive source")
        if event.kind.startswith("show.") and event.source != "system":
            return reject("invalid_source", "show lifecycle events require the system source")
        if event.kind in {"show.beat.completed", "show.beat.interrupted"}:
            proposal_id = str(event.payload.get("proposal_id", "")).strip()
            if not state.pending_proposal_id or proposal_id != state.pending_proposal_id:
                return reject(
                    "proposal_mismatch",
                    "show beat does not match the accepted pending proposal",
                )
        if event.kind == "show.segment.completed":
            segment_id = str(event.payload.get("segment_id", "")).strip()
            if state.show_segment.status != "closing" or segment_id != state.show_segment.segment_id:
                return reject(
                    "segment_not_closing",
                    "only the active closing segment can be completed",
                )
        if event.kind.startswith("nyx.self.") and event.source not in {
            "nyx_executive",
            "memory_curator",
        }:
            return reject("invalid_source", "self-model updates require an authorized cognition source")
        if event.kind == "nyx.proposal.accepted":
            if not state.autonomy_enabled:
                return reject("autonomy_disabled", "Nyx autonomy is disabled by the live contract")
            if state.floor not in {"idle", "observing", "planning"}:
                return reject("floor_busy", f"stage floor is owned by {state.floor}")
        if event.kind == "nyx.proposal.accepted":
            intent = str(event.payload.get("intent", "")).strip()
            if intent not in ALLOWED_PROPOSAL_INTENTS:
                return reject("invalid_intent", f"unsupported proposal intent: {intent or '<empty>'}")
            if not str(event.payload.get("origin", "")).strip():
                return reject("missing_origin", "proposal origin is required")
            if not str(event.payload.get("why_nyx_cares", "")).strip():
                return reject("missing_motivation", "proposal must explain why Nyx cares")
            interrupt_policy = str(event.payload.get("interrupt_policy", "")).strip()
            if interrupt_policy not in ALLOWED_INTERRUPT_POLICIES:
                return reject("invalid_interrupt_policy", "proposal interrupt policy is unsupported")
            segment_action = str(event.payload.get("segment_action", "")).strip()
            segment_phase = str(event.payload.get("segment_phase", "")).strip()
            if not segment_action:
                return reject(
                    "missing_segment_action",
                    "every Executive proposal must own one show-segment action",
                )
            if segment_action not in ALLOWED_SEGMENT_ACTIONS:
                return reject("invalid_segment_action", "proposal segment action is unsupported")
            if segment_phase and segment_phase not in ALLOWED_SEGMENT_PHASES:
                return reject("invalid_segment_phase", "proposal segment phase is unsupported")
            if segment_action:
                topic = str(event.payload.get("topic", "")).strip()
                if not topic:
                    return reject("missing_topic", "every spoken beat requires a stable topic")
                missing_beat_fields = [
                    field_name
                    for field_name in ("beat_job", "new_information", "delivery_mode")
                    if not str(event.payload.get(field_name, "")).strip()
                ]
                if missing_beat_fields:
                    return reject(
                        "missing_beat_structure",
                        "spoken beat is missing: " + ", ".join(missing_beat_fields),
                    )
                content_mode = str(event.payload.get("content_mode", "")).strip()
                if content_mode not in ALLOWED_CONTENT_MODES:
                    return reject("invalid_content_mode", "spoken beat content mode is unsupported")
                audience_effect = str(event.payload.get("audience_effect", "")).strip()
                if audience_effect not in ALLOWED_AUDIENCE_EFFECTS:
                    return reject("invalid_audience_effect", "audience effect is unsupported")
                anchors = {
                    str(item).strip()
                    for item in event.payload.get("factual_anchors", [])
                    if str(item).strip()
                } if isinstance(event.payload.get("factual_anchors"), list) else set()
                if content_mode == "grounded" and not anchors:
                    return reject(
                        "missing_factual_anchor",
                        "grounded content requires an accepted live-event anchor",
                    )
                unknown_anchors = anchors - set(state.grounding_anchor_ids)
                if unknown_anchors:
                    return reject(
                        "unknown_factual_anchor",
                        "proposal cited an unavailable live-event anchor",
                    )
                if audience_effect != "none" and not anchors.intersection(
                    state.audience_anchor_ids
                ):
                    return reject(
                        "missing_audience_anchor",
                        "audience-influenced content requires an audience event anchor",
                    )
                if audience_effect == "correct" and content_mode != "grounded":
                    return reject(
                        "correction_must_be_grounded",
                        "a factual correction must use grounded content",
                    )
            if segment_action == "start" and state.show_segment.active:
                return reject("segment_already_active", "close the active show segment before starting another")
            if segment_action in {"start", "replace"} and segment_phase and segment_phase != "hook":
                return reject("segment_must_start_with_hook", "a new segment must start with a hook")
            if segment_action == "replace":
                if not state.show_segment.active:
                    return reject("segment_not_active", "there is no active show segment to replace")
                replaced_segment_id = str(event.payload.get("replaced_segment_id", "")).strip()
                if replaced_segment_id != state.show_segment.segment_id:
                    return reject("segment_mismatch", "replacement does not target the active segment")
                if topic_key(event.payload.get("topic", "")) == topic_key(
                    state.show_segment.title
                ):
                    return reject(
                        "replacement_topic_unchanged",
                        "replacing a route requires a genuinely different topic",
                    )
            if segment_action == "close" and segment_phase != "payoff":
                return reject("segment_close_requires_payoff", "closing a segment must deliver its payoff")
            if segment_action == "close":
                if not str(event.payload.get("payoff", "")).strip():
                    return reject("missing_payoff", "closing a segment requires a concrete payoff")
                if str(event.payload.get("payoff_kind", "")).strip() not in ALLOWED_PAYOFF_KINDS:
                    return reject("invalid_payoff_kind", "closing payoff kind is unsupported")
            if segment_phase == "payoff" and segment_action != "close":
                return reject("payoff_requires_close", "a payoff beat must close its segment")
            if segment_action in {"start", "replace"}:
                proposed_topic = topic_key(event.payload.get("topic", ""))
                recent_topics = {topic_key(item) for item in state.recently_completed_topics}
                if proposed_topic and proposed_topic in recent_topics:
                    return reject(
                        "topic_cooldown",
                        "a just-completed topic cannot immediately start again",
                    )
            if segment_action in {"advance", "close"}:
                if not state.show_segment.active:
                    return reject("segment_not_active", "there is no active show segment to advance")
                segment_id = str(event.payload.get("segment_id", "")).strip()
                if segment_id != state.show_segment.segment_id:
                    return reject("segment_mismatch", "proposal does not target the active show segment")
                if topic_key(event.payload.get("topic", "")) != topic_key(
                    state.show_segment.title
                ):
                    return reject(
                        "topic_changed_without_replace",
                        "advancing or closing must keep the active topic stable",
                    )
                if (
                    str(event.payload.get("audience_effect", "")).strip()
                    in {"redirect", "correct"}
                    and segment_action not in {"replace", "close"}
                ):
                    return reject(
                        "audience_route_change_required",
                        "correction or redirection must close or replace the stale route",
                    )
                if segment_phase and segment_phase == state.show_segment.phase:
                    return reject(
                        "repeated_segment_phase",
                        "each spoken beat must perform a distinct segment phase",
                    )
                if topic_key(event.payload.get("new_information", "")) == topic_key(
                    state.show_segment.last_new_information
                ):
                    return reject(
                        "repeated_new_information",
                        "the next beat must add information not already delivered",
                    )
                if (
                    segment_action == "advance"
                    and state.show_segment.beat_index >= MAX_SEGMENT_BEATS - 1
                ):
                    return reject(
                        "segment_close_required",
                        f"show segments must close by spoken beat {MAX_SEGMENT_BEATS}",
                    )
        if event.kind == "nyx.self.updated":
            belief_kind = str(event.payload.get("kind", "")).strip()
            statement = str(event.payload.get("statement", "")).strip()
            try:
                confidence = float(event.payload.get("confidence", 0.0))
            except (TypeError, ValueError):
                return reject("invalid_confidence", "self-model confidence must be numeric")
            evidence = {
                str(item).strip()
                for item in event.payload.get("evidence", [])
                if str(item).strip()
            } if isinstance(event.payload.get("evidence"), list) else set()
            if belief_kind not in {"interest", "attitude", "question"}:
                return reject("invalid_self_kind", "self-model belief kind is unsupported")
            if not statement:
                return reject("missing_statement", "self-model update requires a statement")
            if confidence < 0.7:
                return reject("low_confidence", "self-model update confidence is below 0.7")
            if len(evidence) < 2:
                return reject("insufficient_evidence", "self-model updates require two evidence items")
        return PolicyDecision(True, "accepted", "accepted", event.event_id, revision, revision + 1)


class StageReducer:
    """Pure reducer from an accepted event and old state to a new state."""

    @staticmethod
    def _bounded(values: Iterable[str], limit: int = 8) -> tuple[str, ...]:
        unique: list[str] = []
        for value in values:
            text = str(value).strip()
            if text and text not in unique:
                unique.append(text)
        return tuple(unique[-limit:])

    def reduce(self, state: StageState, event: StageEvent) -> StageState:
        changes: dict[str, Any] = {
            "revision": state.revision + 1,
            "last_event_id": event.event_id,
            "last_event_at": event.created_at,
        }
        payload = event.payload
        kind = event.kind
        if kind in GROUNDING_EVENT_KINDS:
            changes["grounding_anchor_ids"] = self._bounded(
                (*state.grounding_anchor_ids, event.event_id),
                24,
            )
        if kind == "audience.message":
            changes["audience_anchor_ids"] = self._bounded(
                (*state.audience_anchor_ids, event.event_id),
                24,
            )

        if kind == "session.started":
            changes.update(scene="opening", floor="idle")
        elif kind == "audience.message":
            changes["audience_message_count"] = state.audience_message_count + 1
        elif kind == "operator.contract":
            for key in ("scene", "goal", "energy"):
                value = str(payload.get(key, "")).strip()
                if value:
                    changes[key] = value
            if isinstance(payload.get("next_window"), dict):
                changes["next_window"] = _json_copy(payload["next_window"])
            if isinstance(payload.get("safety"), dict):
                changes["safety"] = _json_copy(payload["safety"])
            if "autonomy_enabled" in payload:
                changes["autonomy_enabled"] = bool(payload["autonomy_enabled"])
        elif kind == "operator.autonomy_changed":
            changes["autonomy_enabled"] = bool(payload.get("enabled", False))
        elif kind == "operator.suggest_topic":
            topic = str(payload.get("topic", "")).strip()
            if topic:
                changes["suggested_topics"] = self._bounded(
                    (*state.suggested_topics, topic),
                )
        elif kind == "operator.hold":
            changes["floor"] = "manual"
        elif kind == "operator.resume":
            changes["floor"] = "idle"
        elif kind == "emergency.stop":
            changes.update(
                floor="emergency", autonomy_enabled=False, pending_proposal_id="",
            )
        elif kind == "nyx.proposal.accepted":
            changes["floor"] = "planning"
            changes["pending_proposal_id"] = event.event_id
        elif kind == "show.beat.completed":
            changes["pending_proposal_id"] = ""
            segment_action = str(payload.get("segment_action", "")).strip()
            segment_id = str(payload.get("segment_id", "")).strip()
            topic = str(payload.get("topic", "")).strip()
            phase = str(payload.get("phase", "")).strip()
            if segment_action in {"start", "replace"}:
                if segment_action == "replace" and state.show_segment.title:
                    changes["recently_completed_topics"] = self._bounded(
                        (*state.recently_completed_topics, state.show_segment.title),
                        4,
                    )
                changes["show_segment"] = ShowSegmentState(
                    segment_id=segment_id,
                    title=topic,
                    promise=str(payload.get("promise", "")).strip(),
                    phase=phase or "hook",
                    beat_index=1,
                    entry_summary=(
                        str(payload.get("entry_summary", "")).strip()
                        or str(payload.get("response_excerpt", "")).strip()[:160]
                    ),
                    intervention_cue=str(payload.get("intervention_cue", "")).strip(),
                    payoff=str(payload.get("payoff", "")).strip(),
                    payoff_kind=str(payload.get("payoff_kind", "")).strip(),
                    last_new_information=str(payload.get("new_information", "")).strip(),
                    status="active",
                    started_at=event.created_at,
                    updated_at=event.created_at,
                )
            elif segment_action in {"advance", "close"} and state.show_segment.active:
                changes["show_segment"] = replace(
                    state.show_segment,
                    title=topic,
                    promise=str(payload.get("promise", "")).strip() or state.show_segment.promise,
                    phase=phase or state.show_segment.phase,
                    beat_index=state.show_segment.beat_index + 1,
                    entry_summary=(
                        str(payload.get("entry_summary", "")).strip()
                        or str(payload.get("response_excerpt", "")).strip()[:160]
                        or state.show_segment.entry_summary
                    ),
                    intervention_cue=str(payload.get("intervention_cue", "")).strip() or state.show_segment.intervention_cue,
                    payoff=str(payload.get("payoff", "")).strip() or state.show_segment.payoff,
                    payoff_kind=str(payload.get("payoff_kind", "")).strip() or state.show_segment.payoff_kind,
                    last_new_information=(
                        str(payload.get("new_information", "")).strip()
                        or state.show_segment.last_new_information
                    ),
                    status="closing" if segment_action == "close" else "active",
                    updated_at=event.created_at,
                )
            if topic:
                changes["active_topic"] = topic
                changes["open_threads"] = self._bounded((*state.open_threads, topic), 3)
            changes["inner_drive"] = str(payload.get("why_nyx_cares", "")).strip()
            changes["current_stance"] = str(payload.get("stance", "")).strip()
        elif kind == "actor.turn.started":
            changes["floor"] = "speaking"
        elif kind in {
            "actor.turn.completed",
            "actor.turn.interrupted",
        }:
            changes["floor"] = "idle"
        elif kind in {
            "actor.turn.failed",
            "nyx.observation.completed",
            "nyx.proposal.cancelled",
            "show.beat.interrupted",
        }:
            changes.update(floor="idle", pending_proposal_id="")
        elif kind == "performance.started":
            changes["floor"] = "performing"
        elif kind in {
            "performance.completed",
            "performance.cancelled",
            "performance.rejected",
        }:
            changes["floor"] = "idle"
        elif kind == "song.started":
            changes["floor"] = "singing"
        elif kind == "song.completed":
            changes["floor"] = "idle"
        elif kind == "topic.resolved":
            topic = str(payload.get("topic", state.active_topic)).strip()
            changes["open_threads"] = tuple(
                item for item in state.open_threads if item != topic
            )
            if topic == state.active_topic:
                changes.update(active_topic="", current_stance="", inner_drive="")
        elif kind == "show.segment.completed":
            segment_id = str(payload.get("segment_id", "")).strip()
            if segment_id and segment_id == state.show_segment.segment_id:
                completed_topic = str(payload.get("topic", state.active_topic)).strip()
                changes["show_segment"] = replace(
                    state.show_segment,
                    payoff=str(payload.get("payoff", "")).strip() or state.show_segment.payoff,
                    payoff_kind=str(payload.get("payoff_kind", "")).strip() or state.show_segment.payoff_kind,
                    status="completed",
                    updated_at=event.created_at,
                )
                if completed_topic:
                    changes["open_threads"] = tuple(
                        item for item in state.open_threads if item != completed_topic
                    )
                    changes["recently_completed_topics"] = self._bounded(
                        (*state.recently_completed_topics, completed_topic),
                        4,
                    )
                changes.update(active_topic="", current_stance="", inner_drive="")
                if state.scene == "opening":
                    changes["scene"] = "main"
        elif kind == "session.ended":
            changes.update(
                floor="ended", autonomy_enabled=False, pending_proposal_id="",
            )

        return replace(state, **changes)


class JsonlAuditLog:
    """Append UTF-8 JSON records without truncating prior stage evidence."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def append(self, record: dict[str, Any]) -> None:
        line = (
            json.dumps(_json_copy(record), ensure_ascii=False, separators=(",", ":"))
            + "\n"
        ).encode("utf-8")
        with self.path.open("ab") as stream:
            stream.write(line)
            stream.flush()
            os.fsync(stream.fileno())

    def read(self) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        records: list[dict[str, Any]] = []
        with self.path.open("r", encoding="utf-8") as stream:
            for line_number, raw_line in enumerate(stream, start=1):
                line = raw_line.strip()
                if not line:
                    continue
                try:
                    record = json.loads(line)
                except json.JSONDecodeError as exc:
                    raise RuntimeError(
                        f"invalid JSONL record at {self.path}:{line_number}"
                    ) from exc
                if not isinstance(record, dict):
                    raise RuntimeError(
                        f"non-object JSONL record at {self.path}:{line_number}"
                    )
                records.append(record)
        return records


class EventLog(JsonlAuditLog):
    """Append-only accepted stage events with deterministic replay checks."""

    def append_event(self, event: StageEvent, revision_after: int) -> None:
        self.append(
            {
                "recorded_at": _utc_iso(),
                "revision_after": int(revision_after),
                "event": event.to_dict(),
            }
        )

    def events(self, session_id: str) -> list[tuple[StageEvent, int]]:
        result: list[tuple[StageEvent, int]] = []
        for record in self.read():
            event_value = record.get("event")
            if not isinstance(event_value, dict):
                raise RuntimeError("stage event log record is missing event object")
            event = StageEvent.from_dict(event_value)
            if event.session_id != session_id:
                continue
            result.append((event, int(record.get("revision_after", -1))))
        return result

    def profile_events(self, profile_id: str) -> list[tuple[StageEvent, int]]:
        """Return cognition-safe history for one character across sessions.

        Session ownership is established only by an accepted ``session.started``
        event. Records from legacy or malformed sessions without that binding are
        excluded, so one avatar can never inherit another avatar's topic graph.
        """
        target = str(profile_id).strip()
        if not target:
            return []
        records: list[tuple[StageEvent, int]] = []
        session_profiles: dict[str, str] = {}
        for record in self.read():
            event_value = record.get("event")
            if not isinstance(event_value, dict):
                raise RuntimeError("stage event log record is missing event object")
            event = StageEvent.from_dict(event_value)
            revision = int(record.get("revision_after", -1))
            if event.kind == "session.started":
                bound_profile = str(event.payload.get("profile_id", "")).strip()
                if bound_profile:
                    session_profiles[event.session_id] = bound_profile
            records.append((event, revision))
        return [
            item
            for item in records
            if session_profiles.get(item[0].session_id) == target
        ]

    def replay(self, session_id: str, reducer: StageReducer | None = None) -> StageState:
        reducer = reducer or StageReducer()
        state = StageState(session_id=session_id)
        for event, recorded_revision in self.events(session_id):
            state = reducer.reduce(state, event)
            if state.revision != recorded_revision:
                raise RuntimeError(
                    "stage event log revision mismatch: "
                    f"event={event.event_id} replay={state.revision} "
                    f"recorded={recorded_revision}"
                )
        return state


class StageRuntime:
    """Own policy, accepted facts, decisions, and the current derived state."""

    def __init__(
        self,
        *,
        session_id: str,
        event_log: EventLog,
        decision_log: JsonlAuditLog | None = None,
        policy: PolicyGate | None = None,
        reducer: StageReducer | None = None,
        replay_existing: bool = True,
    ):
        if not str(session_id).strip():
            raise ValueError("stage session_id is required")
        self.session_id = str(session_id).strip()
        self.event_log = event_log
        self.decision_log = decision_log
        self.policy = policy or PolicyGate()
        self.reducer = reducer or StageReducer()
        self._lock = threading.RLock()
        self._seen_event_ids: set[str] = set()
        if replay_existing:
            self.state = self.event_log.replay(self.session_id, self.reducer)
            self._seen_event_ids = {
                event.event_id for event, _ in self.event_log.events(self.session_id)
            }
        else:
            self.state = StageState(session_id=self.session_id)

    @classmethod
    def in_output_dir(
        cls,
        *,
        session_id: str,
        output_dir: str | Path,
        replay_existing: bool = True,
    ) -> "StageRuntime":
        logs_dir = Path(output_dir) / "logs"
        return cls(
            session_id=session_id,
            event_log=EventLog(logs_dir / "stage_events.jsonl"),
            decision_log=JsonlAuditLog(logs_dir / "stage_decisions.jsonl"),
            replay_existing=replay_existing,
        )

    def snapshot(self) -> StageState:
        with self._lock:
            return replace(
                self.state,
                next_window=_json_copy(self.state.next_window),
                safety=_json_copy(self.state.safety),
            )

    def accept(self, event: StageEvent, *, now: float | None = None) -> PolicyDecision:
        with self._lock:
            if event.event_id in self._seen_event_ids:
                decision = PolicyDecision(
                    False,
                    "duplicate_event",
                    "event id has already been accepted",
                    event.event_id,
                    self.state.revision,
                    self.state.revision,
                )
            else:
                decision = self.policy.evaluate(self.state, event, now=now)
                if decision.accepted:
                    next_state = self.reducer.reduce(self.state, event)
                    if next_state.revision != decision.revision_after:
                        raise RuntimeError("policy and reducer revision contract diverged")
                    self.event_log.append_event(event, next_state.revision)
                    self.state = next_state
                    self._seen_event_ids.add(event.event_id)
            if self.decision_log is not None:
                self.decision_log.append(
                    {
                        "recorded_at": _utc_iso(),
                        "session_id": self.session_id,
                        "event_kind": event.kind,
                        "event_source": event.source,
                        **decision.to_dict(),
                    }
                )
            return decision

    def emit(
        self,
        kind: str,
        *,
        source: str,
        payload: dict[str, Any] | None = None,
        expected_revision: int | None = None,
        expires_at: float | None = None,
        priority: int = 0,
        correlation_id: str = "",
        event_id: str | None = None,
        created_at: float | None = None,
        now: float | None = None,
    ) -> PolicyDecision:
        event = StageEvent.create(
            session_id=self.session_id,
            kind=kind,
            source=source,
            payload=payload,
            expected_revision=expected_revision,
            expires_at=expires_at,
            priority=priority,
            correlation_id=correlation_id,
            event_id=event_id,
            created_at=created_at,
        )
        return self.accept(event, now=now)

    def submit_proposal(
        self,
        proposal: StageProposal,
        *,
        now: float | None = None,
    ) -> PolicyDecision:
        return self.accept(proposal.to_event(), now=now)

    def grounding_facts(self, anchor_ids: Iterable[str]) -> list[dict[str, Any]]:
        """Resolve accepted anchor IDs to a minimal, speaker-safe fact view."""
        wanted = {str(item).strip() for item in anchor_ids if str(item).strip()}
        if not wanted:
            return []
        facts: list[dict[str, Any]] = []
        allowed_payload_keys = {
            "user", "text", "viewer_count", "asset_id", "title", "query", "voice",
        }
        for event, _revision in self.event_log.events(self.session_id):
            if event.event_id not in wanted or event.kind not in GROUNDING_EVENT_KINDS:
                continue
            facts.append(
                {
                    "anchor_id": event.event_id,
                    "kind": event.kind,
                    "source": event.source,
                    "payload": {
                        key: value
                        for key, value in event.payload.items()
                        if key in allowed_payload_keys
                    },
                }
            )
        return facts

    def rebuild(self) -> StageState:
        with self._lock:
            return self.event_log.replay(self.session_id, self.reducer)
