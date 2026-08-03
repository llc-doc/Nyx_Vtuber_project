"""Low-frequency, character-owned topic and conversation planning."""

from __future__ import annotations

from dataclasses import dataclass
import logging
import time
from typing import Any, Protocol

from .character_cognition import CharacterConstitution, CognitionProjection
from .stage_runtime import (
    ALLOWED_AUDIENCE_EFFECTS,
    ALLOWED_CONTENT_MODES,
    ALLOWED_PAYOFF_KINDS,
    ALLOWED_SEGMENT_ACTIONS,
    ALLOWED_SEGMENT_PHASES,
    GROUNDING_EVENT_KINDS,
    MAX_SEGMENT_BEATS,
    StageProposal,
    StageRuntime,
    StageState,
)


class ExecutivePlanningEngine(Protocol):
    async def plan_stage(self, context: dict[str, Any]) -> dict[str, Any] | None:
        """Return a strict proposal object or ``None`` when no action is warranted."""


class ExecutiveContractError(ValueError):
    """The planner returned a recoverable schema/contract mismatch."""


@dataclass(frozen=True)
class ExecutiveSettings:
    proposal_ttl_seconds: float = 30.0
    recent_event_limit: int = 10
    max_factual_anchors: int = 2


@dataclass(frozen=True)
class AutonomyLoopSettings:
    enabled: bool = False
    idle_after_seconds: float = 20.0
    min_interval_seconds: float = 45.0
    max_turns_per_hour: int = 12
    max_consecutive_turns: int = 2
    audience_mode: str = "hybrid"

    @classmethod
    def from_mapping(
        cls,
        mapping: dict[str, Any] | None,
        *,
        enabled: bool | None = None,
    ) -> "AutonomyLoopSettings":
        data = mapping if isinstance(mapping, dict) else {}
        configured_enabled = bool(data.get("enabled", False)) if enabled is None else bool(enabled)
        audience_mode = str(data.get("audience_mode", "hybrid")).strip().casefold()
        if audience_mode not in {"hybrid", "stage", "direct"}:
            raise ValueError("autonomy audience_mode must be hybrid, stage, or direct")
        return cls(
            enabled=configured_enabled,
            idle_after_seconds=max(3.0, float(data.get("idle_after_seconds", 20.0))),
            min_interval_seconds=max(5.0, float(data.get("min_interval_seconds", 45.0))),
            max_turns_per_hour=max(1, int(data.get("max_turns_per_hour", 12))),
            max_consecutive_turns=max(1, int(data.get("max_consecutive_turns", 2))),
            audience_mode=audience_mode,
        )


class NyxExecutive:
    """Use the LLM for semantic authorship while local code enforces structure."""

    def __init__(
        self,
        engine: ExecutivePlanningEngine,
        stage: StageRuntime,
        constitution: CharacterConstitution,
        *,
        settings: ExecutiveSettings | None = None,
        logger: logging.Logger | None = None,
    ):
        self.engine = engine
        self.stage = stage
        self.constitution = constitution
        self.settings = settings or ExecutiveSettings()
        self.logger = logger or logging.getLogger("ai_vtuber")

    def _recent_events(self) -> list[dict[str, Any]]:
        records = self.stage.event_log.events(self.stage.session_id)
        result: list[dict[str, Any]] = []
        useful_kinds = {
            "audience.message",
            "audience.entered",
            "actor.turn.completed",
            "show.beat.completed",
            "show.beat.interrupted",
            "operator.command",
            "operator.suggest_topic",
            "performance.started",
            "performance.completed",
            "song.started",
            "song.completed",
        }
        for event, revision in reversed(records):
            if event.kind not in useful_kinds:
                continue
            if (
                event.kind == "actor.turn.completed"
                and str(event.payload.get("origin", "")).strip() == "nyx_autonomous"
            ):
                # The matching show.beat.completed record already carries the
                # autonomous speech plus its semantic lifecycle. Sending both
                # made every autonomous turn appear twice in the next request.
                continue
            if event.kind == "operator.command":
                payload = {
                    "mode": event.payload.get("mode", ""),
                    "note": "operator input; suggestion or override, not Nyx-authored",
                }
            elif event.kind == "audience.message":
                payload = {
                    "text": str(event.payload.get("text", ""))[:240],
                }
            elif event.kind == "actor.turn.completed":
                payload = {
                    key: event.payload.get(key, "")
                    for key in (
                        "origin", "topic", "content_mode", "proposal_id",
                    )
                    if event.payload.get(key, "") not in ("", None, [])
                }
                response = str(event.payload.get("response", "")).strip()
                if response:
                    payload["response"] = response[:240]
            elif event.kind == "show.beat.completed":
                payload = {
                    key: event.payload.get(key, "")
                    for key in (
                        "segment_id", "segment_action", "topic", "phase",
                        "audience_effect", "content_mode", "response_excerpt",
                    )
                    if event.payload.get(key, "") not in ("", None, [])
                }
                excerpt = str(event.payload.get("response_excerpt", "")).strip()
                if excerpt:
                    payload["response_excerpt"] = excerpt[:240]
            else:
                payload = {
                    key: value
                    for key, value in event.payload.items()
                    if key in {
                        "topic", "text", "viewer_count", "asset_id", "title",
                        "query", "reason", "segment_id",
                    }
                }
            result.append(
                {
                    "revision": revision,
                    "event_id": event.event_id,
                    "anchor_id": event.event_id if event.kind in GROUNDING_EVENT_KINDS else "",
                    "kind": event.kind,
                    "source": event.source,
                    "payload": payload,
                }
            )
            if len(result) >= self.settings.recent_event_limit:
                break
        result.reverse()
        return result

    def context_snapshot(self, state: StageState | None = None) -> dict[str, Any]:
        # The context and the proposal transaction must refer to one immutable
        # snapshot. Taking a second snapshot here creates a race window where
        # the model sees a different revision from the one bound below.
        state = state or self.stage.snapshot()
        profile_events = self.stage.event_log.profile_events(
            self.constitution.profile_id,
        )
        if not profile_events:
            profile_events = self.stage.event_log.events(self.stage.session_id)
        cognition = CognitionProjection.from_events(
            profile_events,
        )
        active_topics = [
            {
                "topic_id": node.topic_id,
                "topic": node.topic,
                "stance": node.stance,
                "status": node.status,
            }
            for node in cognition.topic_graph.active[-4:]
        ]
        recent_topics = [
            {"topic": node.topic, "status": node.status}
            for node in cognition.topic_graph.nodes
            if node.status not in {"active", "paused"}
        ][-4:]
        return {
            "protocol": "nyx-stage-proposal-v3",
            "character_constitution": self.constitution.to_dict(),
            "evolving_self_model": {
                "interests": list(cognition.self_model.interests[-6:]),
                "attitudes": list(cognition.self_model.attitudes[-6:]),
                "open_questions": list(cognition.self_model.open_questions[-6:]),
            },
            "topic_graph": {
                "active": active_topics,
                "recent": recent_topics,
            },
            "stage": state.actor_context(),
            "recent_events": self._recent_events(),
            "contract": {
                "actions": sorted(ALLOWED_SEGMENT_ACTIONS),
                "phases": sorted(ALLOWED_SEGMENT_PHASES),
                "content_modes": sorted(ALLOWED_CONTENT_MODES),
                "audience_effects": sorted(ALLOWED_AUDIENCE_EFFECTS),
                "payoff_kinds": sorted(ALLOWED_PAYOFF_KINDS),
                "required_action": (
                    "close"
                    if state.show_segment.active
                    and state.show_segment.beat_index >= MAX_SEGMENT_BEATS - 1
                    else "start" if not state.show_segment.active else "advance_close_or_replace"
                ),
                "max_beats": MAX_SEGMENT_BEATS,
            },
        }

    @staticmethod
    def _bounded_text(value: Any, limit: int) -> str:
        text = str(value or "").strip()
        return text[:max(0, int(limit))]

    @classmethod
    def _bounded_strings(
        cls,
        value: Any,
        limit: int,
        *,
        item_char_limit: int = 120,
    ) -> tuple[str, ...]:
        if not isinstance(value, list):
            return ()
        result: list[str] = []
        for item in value:
            text = cls._bounded_text(item, item_char_limit)
            if text and text not in result:
                result.append(text)
            if len(result) >= limit:
                break
        return tuple(result)

    async def propose(self) -> StageProposal | None:
        state = self.stage.snapshot()
        if not state.autonomy_enabled or state.floor not in {"idle", "observing", "planning"}:
            return None
        raw = await self.engine.plan_stage(self.context_snapshot(state))
        if raw is None:
            return None
        if not isinstance(raw, dict):
            raise ExecutiveContractError("Nyx Executive output must be an object")
        decision = str(raw.get("decision", "")).strip().casefold()
        if decision == "wait":
            return None
        if decision != "propose":
            raise ExecutiveContractError("Nyx Executive decision must be propose or wait")
        # Revision is transaction metadata, not semantic authorship. Bind it
        # locally to the exact snapshot sent to the LLM. If the stage changes
        # while the request is in flight, PolicyGate will reject this proposal
        # as stale instead of trusting or blaming a copied model number.
        expected_revision = state.revision
        origin = self._bounded_text(raw.get("origin"), 40)
        motivation = self._bounded_text(raw.get("why_nyx_cares"), 120)
        topic = self._bounded_text(raw.get("topic"), 80)
        hook = self._bounded_text(raw.get("hook"), 120)
        segment_action = str(raw.get("segment_action", "")).strip()
        segment_phase = str(raw.get("segment_phase", "")).strip()
        new_information = self._bounded_text(raw.get("new_information"), 140)
        if not all(
            (origin, motivation, topic, hook, segment_action, segment_phase, new_information)
        ):
            raise ExecutiveContractError(
                "Nyx Executive proposal is missing required compact fields"
            )
        if segment_action not in ALLOWED_SEGMENT_ACTIONS:
            raise ExecutiveContractError("Nyx Executive returned unsupported segment action")
        if segment_phase not in ALLOWED_SEGMENT_PHASES:
            raise ExecutiveContractError("Nyx Executive returned unsupported segment phase")

        segment_id = ""
        replaced_segment_id = ""
        if segment_action in {"advance", "close"}:
            if not state.show_segment.active:
                raise ExecutiveContractError("Nyx Executive tried to advance a missing show segment")
            segment_id = state.show_segment.segment_id
        elif segment_action == "replace":
            if not state.show_segment.active:
                raise ExecutiveContractError("Nyx Executive tried to replace a missing show segment")
            replaced_segment_id = state.show_segment.segment_id
        if (
            segment_action == "advance"
            and state.show_segment.active
            and state.show_segment.beat_index >= MAX_SEGMENT_BEATS - 1
        ):
            raise ExecutiveContractError(
                "Nyx Executive must close the active segment by its final beat"
            )

        content_mode = str(raw.get("content_mode", "")).strip().casefold()
        audience_effect = str(raw.get("audience_effect", "")).strip().casefold()
        payoff_kind = str(raw.get("payoff_kind", "")).strip().casefold()
        if content_mode not in ALLOWED_CONTENT_MODES:
            raise ExecutiveContractError("Nyx Executive returned unsupported content mode")
        if audience_effect not in ALLOWED_AUDIENCE_EFFECTS:
            raise ExecutiveContractError("Nyx Executive returned unsupported audience effect")
        if segment_action == "close" and payoff_kind not in ALLOWED_PAYOFF_KINDS:
            raise ExecutiveContractError("Nyx Executive returned unsupported payoff kind")
        segment_promise = self._bounded_text(raw.get("segment_promise"), 140)
        if segment_action in {"start", "replace"} and not segment_promise:
            raise ExecutiveContractError(
                "Nyx Executive proposal is missing the new segment promise"
            )
        payoff = self._bounded_text(raw.get("payoff"), 120)
        if segment_action == "close" and not payoff:
            raise ExecutiveContractError(
                "Nyx Executive proposal is missing the closing payoff"
            )
        intent = "transition" if segment_action == "close" else "continue_topic"
        delivery_mode = {
            "hook": "lively_concise",
            "develop": "conversational_concise",
            "challenge": "pointed_concise",
            "rehook": "lively_concise",
            "audience_window": "open_concise",
            "payoff": "decisive_concise",
        }[segment_phase]
        return StageProposal.create(
            session_id=self.stage.session_id,
            expected_revision=expected_revision,
            intent=intent,
            origin=origin,
            why_nyx_cares=motivation,
            stance=self._bounded_text(raw.get("stance"), 100),
            topic=topic,
            hook=hook,
            possible_branches=(),
            exit_condition=segment_promise or payoff,
            callback_plan=self._bounded_text(raw.get("callback_plan"), 100),
            segment_id=segment_id,
            segment_action=segment_action,
            segment_phase=segment_phase,
            segment_promise=segment_promise or state.show_segment.promise,
            entry_summary="",
            intervention_cue="",
            payoff=payoff,
            beat_job=hook,
            new_information=new_information,
            tension="",
            delivery_mode=delivery_mode,
            evidence=(),
            factual_anchors=self._bounded_strings(
                raw.get("factual_anchors"), self.settings.max_factual_anchors,
            ),
            content_mode=content_mode,
            audience_effect=audience_effect,
            payoff_kind=payoff_kind,
            replaced_segment_id=replaced_segment_id,
            expires_at=time.time() + max(1.0, self.settings.proposal_ttl_seconds),
            priority=0,
            interrupt_policy="when_idle",
        )

    async def propose_and_submit(self):
        proposal = await self.propose()
        if proposal is None:
            return None, None
        return proposal, self.stage.submit_proposal(proposal)
