"""Low-frequency, character-owned topic and conversation planning."""

from __future__ import annotations

from dataclasses import dataclass
import logging
import time
from typing import Any, Protocol

from .character_cognition import CharacterConstitution, CognitionProjection
from .stage_runtime import (
    ALLOWED_INTERRUPT_POLICIES,
    ALLOWED_PROPOSAL_INTENTS,
    ALLOWED_SEGMENT_ACTIONS,
    ALLOWED_SEGMENT_PHASES,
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
    recent_event_limit: int = 16
    max_branches: int = 2
    max_evidence: int = 2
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
        for event, revision in records[-self.settings.recent_event_limit:]:
            if event.kind == "operator.command":
                payload = {
                    "mode": event.payload.get("mode", ""),
                    "note": "operator input; suggestion or override, not Nyx-authored",
                }
            else:
                payload = event.payload
            result.append(
                {
                    "revision": revision,
                    "kind": event.kind,
                    "source": event.source,
                    "payload": payload,
                }
            )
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
        return {
            "protocol": "nyx-stage-proposal-v2",
            "character_constitution": self.constitution.to_dict(),
            "evolving_self_model": cognition.self_model.to_dict(),
            "topic_graph": cognition.topic_graph.to_dict(),
            "stage": state.actor_context(),
            "recent_events": self._recent_events(),
            "output_contract": {
                "decision": "propose or wait",
                "format": "one compact JSON object; omit empty optional fields",
                "required_when_propose": [
                    "intent",
                    "origin",
                    "why_nyx_cares",
                    "hook",
                    "exit_condition",
                    "interrupt_policy",
                ],
                "allowed_intents": sorted(ALLOWED_PROPOSAL_INTENTS),
                "allowed_interrupt_policies": sorted(ALLOWED_INTERRUPT_POLICIES),
                "solo_show": {
                    "required_for_spoken_beats": [
                        "segment_action",
                        "segment_phase",
                        "beat_job",
                        "new_information",
                        "tension",
                        "delivery_mode",
                    ],
                    "conditional_fields": {
                        "start": ["segment_promise"],
                        "advance": ["segment_id"],
                        "close": ["segment_id", "payoff"],
                    },
                    "allowed_actions": sorted(ALLOWED_SEGMENT_ACTIONS),
                    "allowed_phases": sorted(ALLOWED_SEGMENT_PHASES),
                    "max_spoken_beats": MAX_SEGMENT_BEATS,
                    "current_beat_index": state.show_segment.beat_index,
                    "required_next_action": (
                        "close"
                        if state.show_segment.active
                        and state.show_segment.beat_index >= MAX_SEGMENT_BEATS - 1
                        else "start" if not state.show_segment.active else "advance_or_close"
                    ),
                    "rule": (
                        "start a self-contained segment when none is active; otherwise "
                        "advance or close the exact active segment_id"
                    ),
                },
                "length_limits": {
                    "total_json_characters": 1600,
                    "topic": 80,
                    "why_nyx_cares": 120,
                    "hook": 120,
                    "beat_job": 100,
                    "new_information": 140,
                    "tension": 120,
                    "segment_promise": 140,
                    "payoff": 120,
                    "list_items_each": 120,
                },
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

    @staticmethod
    def _bounded_priority(value: Any) -> int:
        """Normalize unreliable model vocabulary without losing a proposal."""
        if isinstance(value, str):
            text = value.strip().casefold()
            named = {"low": 1, "medium": 5, "high": 10, "urgent": 20}
            if text in named:
                return named[text]
            value = text
        try:
            priority = int(value)
        except (TypeError, ValueError):
            return 0
        return max(0, min(100, priority))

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
        intent = str(raw.get("intent", "")).strip().casefold()
        lifecycle_intent = intent if intent in ALLOWED_SEGMENT_ACTIONS else ""
        if lifecycle_intent:
            # Models occasionally place the lifecycle action in ``intent``.
            # Repair the unambiguous schema slip locally; semantic authorship
            # remains in the model's other fields.
            raw = dict(raw)
            raw["segment_action"] = lifecycle_intent
            if lifecycle_intent == "close":
                intent = "transition"
                raw["segment_phase"] = "payoff"
            else:
                intent = "continue_topic"
            self.logger.warning(
                "NYX_EXECUTIVE normalized lifecycle intent=%s semantic_intent=%s",
                lifecycle_intent,
                intent,
            )
        if intent not in ALLOWED_PROPOSAL_INTENTS:
            raise ExecutiveContractError(
                f"Nyx Executive returned unsupported intent: {intent}"
            )
        interrupt_policy = str(raw.get("interrupt_policy", "")).strip()
        if interrupt_policy not in ALLOWED_INTERRUPT_POLICIES:
            raise ExecutiveContractError("Nyx Executive returned unsupported interrupt policy")
        origin = self._bounded_text(raw.get("origin"), 40)
        motivation = self._bounded_text(raw.get("why_nyx_cares"), 120)
        hook = self._bounded_text(raw.get("hook"), 120)
        exit_condition = self._bounded_text(raw.get("exit_condition"), 120)
        if not all((origin, motivation, hook, exit_condition)):
            raise ExecutiveContractError("Nyx Executive proposal is missing required semantic fields")
        segment_action = str(raw.get("segment_action", "")).strip()
        segment_phase = str(raw.get("segment_phase", "")).strip()
        segment_id = str(raw.get("segment_id", "")).strip()
        if intent != "observe":
            if not segment_action:
                segment_action = "advance" if state.show_segment.active else "start"
            if not segment_phase:
                segment_phase = "develop" if state.show_segment.active else "hook"
            if segment_action not in ALLOWED_SEGMENT_ACTIONS:
                raise ExecutiveContractError("Nyx Executive returned unsupported segment action")
            if segment_phase not in ALLOWED_SEGMENT_PHASES:
                raise ExecutiveContractError("Nyx Executive returned unsupported segment phase")
            if segment_action in {"advance", "close"}:
                if not state.show_segment.active:
                    raise ExecutiveContractError("Nyx Executive tried to advance a missing show segment")
                if segment_id and segment_id != state.show_segment.segment_id:
                    raise ExecutiveContractError("Nyx Executive returned the wrong active segment id")
                segment_id = state.show_segment.segment_id
            if (
                segment_action == "advance"
                and state.show_segment.active
                and state.show_segment.beat_index >= MAX_SEGMENT_BEATS - 1
            ):
                # Content remains Nyx-authored; the local stage contract only
                # enforces that a promised segment cannot loop forever.
                segment_action = "close"
                segment_phase = "payoff"
        return StageProposal.create(
            session_id=self.stage.session_id,
            expected_revision=expected_revision,
            intent=intent,
            origin=origin,
            why_nyx_cares=motivation,
            stance=self._bounded_text(raw.get("stance"), 100),
            topic=self._bounded_text(raw.get("topic"), 80),
            hook=hook,
            possible_branches=self._bounded_strings(
                raw.get("possible_branches"), self.settings.max_branches,
            ),
            exit_condition=exit_condition,
            callback_plan=self._bounded_text(raw.get("callback_plan"), 100),
            segment_id=segment_id,
            segment_action=segment_action,
            segment_phase=segment_phase,
            segment_promise=(
                self._bounded_text(raw.get("segment_promise"), 140)
                or (state.show_segment.promise if state.show_segment.active else exit_condition)
            ),
            entry_summary=self._bounded_text(raw.get("entry_summary"), 100) or hook,
            intervention_cue=self._bounded_text(raw.get("intervention_cue"), 100),
            payoff=self._bounded_text(raw.get("payoff"), 120),
            beat_job=self._bounded_text(raw.get("beat_job"), 100) or hook,
            new_information=(
                self._bounded_text(raw.get("new_information"), 140)
                or self._bounded_text(raw.get("stance"), 100)
                or hook
            ),
            tension=self._bounded_text(raw.get("tension"), 120) or motivation,
            delivery_mode=(
                self._bounded_text(raw.get("delivery_mode"), 40) or "lively_concise"
            ),
            evidence=self._bounded_strings(raw.get("evidence"), self.settings.max_evidence),
            factual_anchors=self._bounded_strings(
                raw.get("factual_anchors"), self.settings.max_factual_anchors,
            ),
            expires_at=time.time() + max(1.0, self.settings.proposal_ttl_seconds),
            priority=self._bounded_priority(raw.get("priority", 0)),
            interrupt_policy=interrupt_policy,
        )

    async def propose_and_submit(self):
        proposal = await self.propose()
        if proposal is None:
            return None, None
        return proposal, self.stage.submit_proposal(proposal)
