"""Orchestrates the input -> LLM -> TTS -> avatar/audio loop."""

from pathlib import Path
from collections import deque
from dataclasses import dataclass, replace
import json
import logging
import asyncio
import time
import re
from uuid import uuid4

from .audio_player import AudioPlayer
from .action_markers import (
    ActionDispatcher, ActionMarker, ActionMarkerParser, SpeechSegment,
    parse_explicit_action_command,
)
from .action_registry import ActionRegistry, PerformanceIntent
from .chat_input import (
    ChatInput,
    ChatMessage,
    ViewerEnterEvent,
    ViewerIdentity,
)
from .external_music import ExternalMusicController
from .idle_performance import (
    IdlePerformanceEvent,
    IdlePerformancePlanner,
    IdlePerformanceSettings,
)
from .llm_engine_core import ExecutiveOutputError, LLMEngine
from .memory import MemoryStore
from .motion_deck_client import MotionDeckClient, MotionDeckUnavailable
from .nyx_executive import (
    AutonomyLoopSettings,
    ExecutiveContractError,
    NyxExecutive,
)
from .output_storage import OutputStorage
from .singing_controller import SingingController, SongJobState, singing_intro_message
from .singing_input import is_external_song_command
from .stage_runtime import PolicyDecision, StageProposal, StageRuntime
from .tts_engine import TTSEngine
from .viewer_welcome import RenderedWelcome, ViewerWelcomeSettings
from .welcome_audio_cache import WelcomeAudioCache
from .vts_controller import VTSController


@dataclass(frozen=True)
class DirectorCommand:
    """One ephemeral command submitted by the localhost operator console."""

    mode: str
    text: str


@dataclass(frozen=True)
class AutonomousTurn:
    """One accepted Nyx-authored beat waiting for the normal Actor path."""

    proposal: StageProposal
    accepted_revision: int


TTS_SEGMENT_BOUNDARY_RE = re.compile(r"[，,。！？!?；;\n]")
SENTENCE_TERMINATOR_RE = re.compile(r"[。！？!?]\s*$")


def build_llm_request_inspection(
    session_id: str,
    message: ChatMessage,
    request: dict,
) -> dict:
    """Build one non-duplicated diagnostic event for the exact request body.

    The compact request content is the authoritative LLM input.  The source
    ``reply_context`` and raw message must not be copied alongside it because
    they contain the same dialogue, memories, and current message in expanded
    form and make a single API request look like duplicate transmission.
    """
    return {
        "event": "llm_request",
        "session_id": session_id,
        "message_id": message.message_id,
        "owner_id": message.owner_id,
        "request": request,
    }


class VtuberPipeline:
    def __init__(self, chat_input: ChatInput, llm: LLMEngine, tts: TTSEngine,
                 vts: VTSController, audio: AudioPlayer, output_dir: Path,
                 logger: logging.Logger | None = None, memory: MemoryStore | None = None,
                 profile_id: str = "default", session_id: str = "", room_id: str = "",
                 recent_dialogue_turns: int = 2, memory_recall_limit: int = 5,
                 idle_timeout_seconds: float = 5.0, idle_interval_seconds: float = 8.0,
                 idle_actions: tuple[str, ...] = ("smile", "nod", "wave"),
                 idle_recent_window: int = 3,
                 idle_performance: dict | None = None,
                 singing: SingingController | None = None,
                 song_duck_volume: float = 0.05,
                 song_duck_fade_seconds: float = 1.0,
                 external_music: ExternalMusicController | None = None,
                 action_registry: ActionRegistry | None = None,
                 welcome_settings: ViewerWelcomeSettings | None = None,
                 welcome_audio_cache: WelcomeAudioCache | None = None,
                 director_commands: asyncio.Queue[DirectorCommand] | None = None,
                 stage_runtime: StageRuntime | None = None,
                 nyx_executive: NyxExecutive | None = None,
                 autonomy_settings: AutonomyLoopSettings | None = None,
                 motion_deck_client: MotionDeckClient | None = None):
        self.chat_input, self.llm, self.tts = chat_input, llm, tts
        self.vts, self.audio, self.output_dir = vts, audio, output_dir
        self.outputs = OutputStorage(output_dir)
        self.logger = logger or logging.getLogger("ai_vtuber")
        self.memory = memory
        self.profile_id = profile_id
        self.session_id = session_id
        self.room_id = room_id
        self.recent_dialogue_turns = max(
            2, min(10, int(recent_dialogue_turns))
        )
        self.memory_recall_limit = max(0, int(memory_recall_limit))
        self.idle_timeout_seconds = idle_timeout_seconds
        self.idle_interval_seconds = idle_interval_seconds
        self.idle_actions = idle_actions
        self.idle_recent_window = max(1, int(idle_recent_window))
        self.idle_performance = IdlePerformanceSettings.from_mapping(
            idle_performance,
            legacy_actions=idle_actions,
            legacy_idle_after=idle_timeout_seconds,
            legacy_interval=idle_interval_seconds,
            legacy_recent_window=idle_recent_window,
        )
        self._idle_planner = IdlePerformancePlanner(self.idle_performance)
        self._last_activity = 0.0
        self._last_idle_trigger = 0.0
        self._next_idle_interval = 0.0
        self._busy = False
        self._idle_sequence_generation = 0
        self.singing = singing
        self.song_duck_volume = max(0.0, min(1.0, float(song_duck_volume)))
        self.song_duck_fade_seconds = max(0.0, float(song_duck_fade_seconds))
        self._singing_active = False
        self.external_music = external_music
        self.action_registry = action_registry or ActionRegistry.empty(self.logger)
        self.welcome_settings = (
            welcome_settings
            or getattr(chat_input, "welcome_settings", None)
            or ViewerWelcomeSettings()
        )
        self.welcome_audio_cache = welcome_audio_cache
        self.director_commands = director_commands
        self.stage_runtime = stage_runtime
        self.nyx_executive = nyx_executive
        self.autonomy_settings = autonomy_settings or AutonomyLoopSettings()
        self.motion_deck_client = motion_deck_client
        self._motion_deck_assets: frozenset[str] = frozenset()
        self._autonomous_turns: asyncio.Queue[AutonomousTurn] = asyncio.Queue(maxsize=1)
        self._autonomy_turn_times: deque[float] = deque()
        self._autonomy_consecutive_turns = 0
        self._autonomy_last_audience_count = 0
        self._audience_replan_pending = False
        self._last_autonomy_attempt = 0.0
        self._last_autonomy_queued = 0.0
        self._executive_consecutive_rejections = 0
        self._executive_backoff_until = 0.0
        self._audience_interrupt = asyncio.Event()
        self._active_actor_origin = ""
        self._rejected_audience_event_ids: set[str] = set()
        self._director_dialogue: deque[dict[str, str]] = deque(
            maxlen=self.recent_dialogue_turns,
        )

    def _with_persistence_identity(self, message: ChatMessage) -> ChatMessage:
        return replace(
            message,
            room_id=message.room_id or self.room_id,
            user_id=message.user_id or message.user,
            message_id=message.message_id or uuid4().hex,
            session_id=message.session_id or self.session_id,
        )

    async def _next_chat_event(self):
        """Ingest audience facts when they arrive, independent of the speaking floor."""
        incoming = await self.chat_input.next_message()
        if not isinstance(incoming, ChatMessage):
            return incoming
        message = self._with_persistence_identity(incoming)
        decision = self._stage_emit(
            "audience.message",
            source=message.platform,
            payload={
                "message_id": message.message_id,
                "user": message.user,
                "text": message.text,
                "received_at": message.received_at,
            },
            event_id=message.message_id,
        )
        if decision is not None and not decision.accepted:
            self._rejected_audience_event_ids.add(message.message_id)
        if self._active_actor_origin == "nyx_autonomous":
            self._audience_interrupt.set()
            self.logger.info(
                "AUDIENCE playback preemption requested message_id=%s",
                message.message_id,
            )
        return message

    def _new_chat_task(self) -> asyncio.Task:
        return asyncio.create_task(self._next_chat_event())

    def _director_reply_context(self, mode: str) -> dict:
        """Build private, in-memory context without touching viewer persistence."""
        context: dict[str, object] = {
            "viewer_memories": [],
            "live_state": {},
            "turn_kind": (
                "audience_message"
                if mode == "dialogue"
                else "performance_instruction"
            ),
        }
        if mode == "dialogue" and self._director_dialogue:
            context["recent_dialogue"] = list(self._director_dialogue)
        else:
            context["recent_dialogue"] = []
        return context

    def _stage_emit(
        self,
        kind: str,
        *,
        source: str,
        payload: dict | None = None,
        event_id: str | None = None,
        correlation_id: str = "",
        priority: int = 0,
    ) -> PolicyDecision | None:
        """Record one stage fact and make policy rejection visible."""
        if self.stage_runtime is None:
            return None
        decision = self.stage_runtime.emit(
            kind,
            source=source,
            payload=payload,
            event_id=event_id,
            correlation_id=correlation_id,
            priority=priority,
        )
        log = self.logger.info if decision.accepted else self.logger.warning
        log(
            "STAGE decision=%s code=%s kind=%s source=%s revision=%d->%d event=%s",
            "accepted" if decision.accepted else "rejected",
            decision.code,
            kind,
            source,
            decision.revision_before,
            decision.revision_after,
            decision.event_id,
        )
        if decision.accepted:
            try:
                self.outputs.publish_show_card(self.stage_runtime.snapshot().to_dict())
            except Exception:
                self.logger.exception("SHOW_CARD publish failed; live pipeline continues")
        return decision

    def _stage_actor_context(self) -> dict:
        if self.stage_runtime is None:
            return {}
        return self.stage_runtime.snapshot().actor_context()

    def _audience_actor_context(self) -> dict:
        """Expose only the live facts needed to answer a viewer promptly."""
        if self.stage_runtime is None:
            return {}
        state = self.stage_runtime.snapshot()
        context: dict[str, object] = {
            "scene": state.scene,
            "energy": state.energy,
            "autonomy": state.autonomy_enabled,
            "audience_messages_seen": state.audience_message_count,
            "audience_turn_rule": (
                "Answer the viewer first; connect to the current topic only when natural."
            ),
        }
        if state.active_topic:
            context["topic"] = state.active_topic[:80]
        if state.current_stance:
            context["stance"] = state.current_stance[:100]
        if state.safety:
            safety = {
                key: state.safety[key]
                for key in ("verified_facts_required",)
                if key in state.safety
            }
            if safety:
                context["safety"] = safety
        segment = state.show_segment
        if segment.segment_id:
            context["show_segment"] = {
                "title": segment.title[:80],
                "phase": segment.phase,
            }
        recent_stage_dialogue = self._recent_stage_dialogue()
        if recent_stage_dialogue:
            context["recent_stage_dialogue"] = recent_stage_dialogue
        return context

    def _recent_stage_dialogue(self, limit: int = 4) -> list[dict[str, object]]:
        if self.stage_runtime is None:
            return []
        turns: list[dict[str, object]] = []
        for event, _revision in self.stage_runtime.event_log.events(self.session_id):
            if event.kind != "actor.turn.completed":
                continue
            payload = event.payload
            response = str(payload.get("response", "")).strip()
            if not response:
                continue
            turns.append(
                {
                    "origin": str(payload.get("origin", "")),
                    "text": response[:240],
                    "content_mode": str(payload.get("content_mode", "unknown")),
                    "factual_anchors": list(payload.get("factual_anchors", []))
                    if isinstance(payload.get("factual_anchors"), list)
                    else [],
                }
            )
        return turns[-max(1, int(limit)):]

    def _executive_request_superseded(self, expected_revision: int) -> bool:
        return (
            self.stage_runtime is not None
            and self.stage_runtime.snapshot().revision != expected_revision
        )

    def _record_executive_rejection(self) -> None:
        self._executive_consecutive_rejections += 1
        if self._executive_consecutive_rejections < 2:
            return
        delay = max(60.0, self.autonomy_settings.min_interval_seconds * 3.0)
        self._executive_backoff_until = time.monotonic() + delay
        self.logger.warning(
            "NYX_EXECUTIVE backoff seconds=%.1f consecutive_rejections=%d",
            delay,
            self._executive_consecutive_rejections,
        )

    def _log_executive_usage(self) -> None:
        if self.nyx_executive is None:
            return
        usage_reader = getattr(self.nyx_executive.engine, "last_executive_usage", None)
        if not callable(usage_reader):
            return
        usage = usage_reader()
        if usage:
            self.logger.info(
                "LIVE_INSPECT %s",
                json.dumps(
                    {
                        "event": "nyx_executive_usage",
                        "session_id": self.session_id,
                        "usage": usage,
                    },
                    ensure_ascii=False,
                    separators=(",", ":"),
                ),
            )

    async def _motion_deck_trigger(self, asset_id: str, intensity: float = 1.0) -> None:
        """Request one installed semantic asset without exposing parameter writes."""
        if self.motion_deck_client is None:
            return
        if asset_id not in self._motion_deck_assets:
            self.logger.warning("MOTION_DECK asset rejected as uninstalled id=%s", asset_id)
            self._stage_emit(
                "performance.rejected", source="motion_deck",
                payload={"asset_id": asset_id, "reason": "not_installed"},
            )
            return
        try:
            result = await self.motion_deck_client.play(asset_id, intensity)
            self.logger.info("MOTION_DECK play asset=%s result=%s", asset_id, result.get("state"))
        except MotionDeckUnavailable as exc:
            self.logger.warning("MOTION_DECK play degraded asset=%s error=%s", asset_id, exc)
            self._stage_emit(
                "performance.rejected", source="motion_deck",
                payload={"asset_id": asset_id, "reason": "unavailable"},
            )

    def _motion_deck_reset(self) -> None:
        if self.motion_deck_client is not None:
            asyncio.create_task(self.motion_deck_client.stop_all())

    async def _motion_deck_events(self) -> None:
        """Mirror factual playback lifecycle events into Nyx's append-only stage log."""
        if self.motion_deck_client is None:
            return
        while True:
            try:
                async for event in self.motion_deck_client.events():
                    event_type = str(event.get("type", ""))
                    if event_type not in {"started", "completed", "cancelled", "rejected"}:
                        continue
                    request_id = str(event.get("request_id", ""))
                    self._stage_emit(
                        f"performance.{event_type}",
                        source="motion_deck",
                        payload={
                            "asset_id": str(event.get("asset_id", "")),
                            "reason": str(event.get("reason", "")),
                        },
                        event_id=f"motiondeck:{event_type}:{request_id}",
                        correlation_id=request_id,
                    )
            except asyncio.CancelledError:
                raise
            except MotionDeckUnavailable as exc:
                self.logger.warning("MOTION_DECK event stream reconnecting: %s", exc)
                await asyncio.sleep(1.0)

    def _autonomous_reply_context(self, proposal: StageProposal) -> dict:
        live_state = self._stage_actor_context()
        next_beat: dict[str, object] = {
            "topic": proposal.topic,
            "phase": proposal.segment_phase,
            "direction": proposal.hook,
            "new_information": proposal.new_information,
            "delivery_mode": proposal.delivery_mode,
            "content_mode": proposal.content_mode,
            "audience_effect": proposal.audience_effect,
            "factual_anchors": (
                self.stage_runtime.grounding_facts(proposal.factual_anchors)
                if self.stage_runtime is not None
                else []
            ),
        }
        if proposal.stance:
            next_beat["stance"] = proposal.stance
        if proposal.segment_action in {"start", "replace"}:
            next_beat["promise"] = proposal.segment_promise
        if proposal.segment_action == "close":
            next_beat["payoff"] = proposal.payoff
            next_beat["payoff_kind"] = proposal.payoff_kind
        live_state["next_beat"] = next_beat
        recent_stage_dialogue = self._recent_stage_dialogue()
        if recent_stage_dialogue:
            live_state["recent_stage_dialogue"] = recent_stage_dialogue
        return {
            "viewer_memories": [],
            "recent_dialogue": [],
            "live_state": live_state,
            "turn_kind": "autonomous_stage_beat",
        }

    def _actor_speech_budget(self, actor_origin: str) -> tuple[int, int]:
        if actor_origin == "nyx_autonomous" and self.stage_runtime is not None:
            window = self.stage_runtime.snapshot().next_window
            try:
                sentences = int(window.get("target_sentences", 2))
            except (TypeError, ValueError):
                sentences = 2
            try:
                characters = int(window.get("max_output_characters", 90))
            except (TypeError, ValueError):
                characters = 90
            return max(1, min(3, sentences)), max(40, min(160, characters))
        if actor_origin == "operator":
            return 2, 96
        return 2, 72

    async def _duck_before_first_audio(self, chunks, enabled: bool):
        """Prepare TTS first, then fade the song immediately before speech."""
        iterator = chunks.__aiter__()
        try:
            first = await anext(iterator)
        except StopAsyncIteration:
            return
        if enabled and self._singing_active:
            await self.audio.set_song_volume(self.song_duck_volume, self.song_duck_fade_seconds)
            if self.song_duck_fade_seconds:
                await asyncio.sleep(self.song_duck_fade_seconds)
        yield first
        async for chunk in iterator:
            yield chunk

    async def _speak_system_message(
        self,
        text: str,
        audio_path: Path,
        action_dispatcher: ActionDispatcher,
        duck_song: bool = False,
        markers: tuple[ActionMarker, ...] = (),
        style: str = "自然、亲切地向直播间观众播报。",
    ) -> None:
        """Speak a queue/status message through the normal VTuber voice."""
        self.tts.set_style(style)
        try:
            if markers and callable(getattr(self.tts, "stream_segments", None)):
                async def system_segments():
                    yield SpeechSegment(text, markers)

                chunks = self.tts.stream_segments(system_segments(), audio_path)
            else:
                chunks = self.tts.stream(text, audio_path)
            await self.vts.play_audio_stream(
                self._duck_before_first_audio(chunks, duck_song),
                self.audio, action_dispatcher,
            )
            self.outputs.finalize_reply(audio_path)
            action_dispatcher.end_turn()
        except Exception:
            self.outputs.discard_reply(audio_path)
            raise

    @staticmethod
    def _safe_viewer_name(value: str) -> str:
        """Keep greetings short and avoid reading markup/URLs as a nickname."""
        name = re.sub(r"[\r\n\t<>{}\[\]]+", "", str(value or "")).strip()
        if (
            not name
            or len(name) > 16
            or re.search(r"(?:https?://|www\.|@everyone|@全体)", name, re.IGNORECASE)
        ):
            return "这位朋友"
        return name

    def _welcome_render(self, event: ViewerEnterEvent) -> RenderedWelcome:
        viewers = event.viewers
        if len(viewers) == 1:
            viewer = viewers[0]
            name = self._safe_viewer_name(viewer.user)
            returning = bool(
                self.memory
                and self.memory.has_viewer_history(
                    self.profile_id,
                    event.platform,
                    viewer.user_id,
                )
            )
            return self.welcome_settings.build_render(
                name=name,
                returning=returning,
                count=1,
            )
        visible = [self._safe_viewer_name(item.user) for item in viewers[:3]]
        names = "、".join(visible)
        remaining = len(viewers) - len(visible)
        if remaining > 0:
            names = f"{names}和另外{remaining}位朋友"
        return self.welcome_settings.build_render(
            name=names,
            returning=False,
            count=len(viewers),
        )

    def _welcome_text(self, event: ViewerEnterEvent) -> str:
        return self._welcome_render(event).text

    async def _welcome_viewers(
        self,
        event: ViewerEnterEvent,
        action_dispatcher: ActionDispatcher,
    ) -> None:
        """Speak a local, non-LLM greeting without persisting a fake dialogue."""
        await self._cancel_idle_cleanups()
        await action_dispatcher.reset_now()
        self._busy = True
        try:
            rendered = self._welcome_render(event)
            text = rendered.text
            marker = ActionMarker(
                "act",
                "warm.greet.medium",
                intent=PerformanceIntent("warm", "greet", "medium"),
            )
            audio_path = self.outputs.new_reply_path("viewer_welcome")
            if self.welcome_audio_cache is not None:
                try:
                    await self.vts.play_audio_stream(
                        self.welcome_audio_cache.stream(
                            rendered,
                            audio_path,
                            markers=(marker,),
                        ),
                        self.audio,
                        action_dispatcher,
                    )
                    self.outputs.finalize_reply(audio_path)
                except Exception:
                    self.outputs.discard_reply(audio_path)
                    self.logger.exception(
                        "WELCOME_CACHE playback failed; falling back to full TTS",
                    )
                    await self._speak_system_message(
                        text,
                        self.outputs.new_reply_path("viewer_welcome_fallback"),
                        action_dispatcher,
                        markers=(marker,),
                    )
            else:
                await self._speak_system_message(
                    text,
                    audio_path,
                    action_dispatcher,
                    markers=(marker,),
                )
            self.logger.info(
                "WELCOME spoken viewers=%d text=%s llm=false memory_write=false",
                len(event.viewers),
                text,
            )
        finally:
            self._busy = False
            self._last_activity = time.monotonic()
            self._last_idle_trigger = 0.0
            self._next_idle_interval = 0.0

    async def _segment_llm_stream(
        self, deltas, streamed_parts: list[str],
        recorded_actions: list[str] | None = None,
        *,
        interrupt_event: asyncio.Event | None = None,
        max_sentences: int = 0,
        max_spoken_chars: int = 0,
        finish_reason_reader=None,
        stream_result: dict | None = None,
    ):
        """Convert deltas to safe sentence units with sentence-boundary stops."""
        buffer = ""
        pending_markers: list[ActionMarker] = []
        marker_parser = ActionMarkerParser(self.logger)
        protocol_probe = ""
        protocol_violation = False
        speech_started = False
        spoken_chars = 0
        sentence_count = 0
        segment_count = 0
        stop_reason = ""
        at_sentence_boundary = True
        async for delta in deltas:
            if (
                interrupt_event is not None
                and interrupt_event.is_set()
                and at_sentence_boundary
            ):
                stop_reason = "audience_preempted"
                break
            raw_delta = str(delta)
            if not protocol_violation and not speech_started:
                protocol_probe += raw_delta
                if protocol_probe.lstrip().startswith(("{", "[", "```")):
                    protocol_violation = True
                    self.logger.error("LLM stream protocol violation: structured metadata suppressed")
                    continue
            if protocol_violation:
                continue
            clean_delta, markers = marker_parser.feed(raw_delta)
            if clean_delta.strip() or markers:
                speech_started = True
                at_sentence_boundary = False
            pending_markers.extend(markers)
            buffer += clean_delta
            while True:
                if (
                    interrupt_event is not None
                    and interrupt_event.is_set()
                    and at_sentence_boundary
                ):
                    stop_reason = "audience_preempted"
                    break
                match = TTS_SEGMENT_BOUNDARY_RE.search(buffer)
                if not match:
                    break
                raw_segment, buffer = buffer[:match.end()], buffer[match.end():]
                is_sentence_end = bool(
                    SENTENCE_TERMINATOR_RE.search(raw_segment)
                    or raw_segment.endswith("\n")
                )
                segment = raw_segment.strip()
                if not segment:
                    at_sentence_boundary = is_sentence_end
                    continue
                safe_markers = list(pending_markers)
                pending_markers.clear()
                if recorded_actions is not None:
                    recorded_actions.extend(marker.action for marker in safe_markers)
                self.logger.info("LLM segment chars=%d actions=%s", len(segment), safe_markers)
                streamed_parts.append(segment)
                spoken_chars += len(segment)
                segment_count += 1
                if is_sentence_end:
                    sentence_count += 1
                yield SpeechSegment(segment, tuple(safe_markers))
                at_sentence_boundary = is_sentence_end
                if is_sentence_end:
                    if interrupt_event is not None and interrupt_event.is_set():
                        stop_reason = "audience_preempted"
                        break
                    if max_sentences and sentence_count >= max_sentences:
                        stop_reason = "sentence_budget"
                        break
                    if max_spoken_chars and spoken_chars >= max_spoken_chars:
                        stop_reason = "character_budget"
                        break
            if stop_reason:
                break
        if protocol_violation:
            if stream_result is not None:
                stream_result.update(
                    stop_reason="protocol_violation",
                    finish_reason="protocol_violation",
                    discarded_chars=len(buffer),
                )
            return
        buffer += marker_parser.flush()
        finish_reason = (
            str(finish_reason_reader() or "unknown").strip().casefold()
            if callable(finish_reason_reader)
            else "unknown"
        )
        incomplete_finish = finish_reason in {
            "length", "max_output_tokens", "incomplete", "content_filter",
        }
        discarded_chars = len(buffer.strip())
        if incomplete_finish and not streamed_parts:
            stop_reason = "provider_incomplete"
        if buffer.strip() and not stop_reason and not incomplete_finish:
            segment = buffer.strip()
            safe_markers = list(pending_markers)
            if recorded_actions is not None:
                recorded_actions.extend(marker.action for marker in safe_markers)
            self.logger.info("LLM segment chars=%d actions=%s", len(segment), safe_markers)
            streamed_parts.append(segment)
            spoken_chars += len(segment)
            discarded_chars = 0
            yield SpeechSegment(segment, tuple(safe_markers))
        if stream_result is not None:
            stream_result.update(
                stop_reason=stop_reason or "completed",
                finish_reason=finish_reason,
                discarded_chars=discarded_chars,
                spoken_chars=spoken_chars,
                sentence_count=sentence_count,
                segment_count=segment_count,
            )
        self.logger.info(
            "LLM_STREAM_FINISH reason=%s stop=%s discarded_chars=%d spoken_chars=%d",
            finish_reason,
            stop_reason or "completed",
            discarded_chars,
            spoken_chars,
        )

    async def _idle_loop(self) -> None:
        self._last_activity = time.monotonic()
        while True:
            await asyncio.sleep(0.5)
            if not self.idle_performance.enabled:
                continue
            if self._busy or self._singing_active:
                continue
            elapsed = time.monotonic() - self._last_activity
            if elapsed < self.idle_performance.idle_after_seconds:
                continue
            since_last_idle = time.monotonic() - self._last_idle_trigger
            if (
                self._last_idle_trigger
                and since_last_idle < self._next_idle_interval
            ):
                continue
            event = self._idle_planner.choose(self.action_registry)
            if event is None:
                continue
            self._next_idle_interval = event.next_interval_seconds
            try:
                await self._run_idle_event(event, elapsed)
            except Exception:
                # A transient VTS/API error must not permanently kill the
                # background idle scheduler.
                self.logger.exception("IDLE performance failed; scheduler continues")
            finally:
                # The random interval separates complete sequences, not the
                # first repetitions inside one sequence.
                self._last_idle_trigger = time.monotonic()

    async def _autonomy_loop(self) -> None:
        """Ask Nyx Executive for low-frequency beats without blocking Actor turns."""
        settings = self.autonomy_settings
        if (
            self.nyx_executive is None
            or self.stage_runtime is None
        ):
            return
        self._autonomy_last_audience_count = (
            self.stage_runtime.snapshot().audience_message_count
        )
        while True:
            await asyncio.sleep(0.5)
            if self._busy or self._singing_active or not self._autonomous_turns.empty():
                continue
            state = self.stage_runtime.snapshot()
            if not state.autonomy_enabled or state.floor not in {
                "idle", "observing", "planning",
            }:
                continue
            if state.audience_message_count != self._autonomy_last_audience_count:
                self._autonomy_last_audience_count = state.audience_message_count
                self._autonomy_consecutive_turns = 0
                if settings.audience_mode != "direct":
                    self._audience_replan_pending = True
            now = time.monotonic()
            if now < self._executive_backoff_until:
                continue
            if not self._audience_replan_pending:
                if now - self._last_activity < settings.idle_after_seconds:
                    continue
                if now - self._last_autonomy_attempt < settings.min_interval_seconds:
                    continue
            if self._autonomy_consecutive_turns >= settings.max_consecutive_turns:
                extended_pause = settings.min_interval_seconds * 3
                if now - self._last_autonomy_queued < extended_pause:
                    continue
                self._autonomy_consecutive_turns = 0
            cutoff = now - 3600.0
            while self._autonomy_turn_times and self._autonomy_turn_times[0] < cutoff:
                self._autonomy_turn_times.popleft()
            if len(self._autonomy_turn_times) >= settings.max_turns_per_hour:
                continue
            self._last_autonomy_attempt = now
            self._audience_replan_pending = False
            attempt_revision = state.revision
            try:
                proposal = await self.nyx_executive.propose()
            except asyncio.CancelledError:
                raise
            except ExecutiveOutputError as exc:
                self._log_executive_usage()
                if self._executive_request_superseded(attempt_revision):
                    current_revision = self.stage_runtime.snapshot().revision
                    self.logger.info(
                        "NYX_EXECUTIVE superseded code=%s revision=%d->%d",
                        exc.code,
                        attempt_revision,
                        current_revision,
                    )
                    self._stage_emit(
                        "nyx.executive.superseded",
                        source="system",
                        payload={
                            "code": exc.code,
                            "request_revision": attempt_revision,
                            "current_revision": current_revision,
                        },
                    )
                    continue
                self.logger.warning(
                    "NYX_EXECUTIVE output rejected code=%s chars=%d position=%d",
                    exc.code,
                    exc.output_chars,
                    exc.json_position,
                )
                self._stage_emit(
                    "nyx.executive.rejected",
                    source="system",
                    payload={
                        "error_type": type(exc).__name__,
                        "reason": str(exc)[:240],
                        **exc.audit_payload(),
                    },
                )
                self._record_executive_rejection()
                continue
            except ExecutiveContractError as exc:
                if self._executive_request_superseded(attempt_revision):
                    current_revision = self.stage_runtime.snapshot().revision
                    self.logger.info(
                        "NYX_EXECUTIVE superseded contract revision=%d->%d",
                        attempt_revision,
                        current_revision,
                    )
                    self._stage_emit(
                        "nyx.executive.superseded",
                        source="system",
                        payload={
                            "code": "contract_after_stage_change",
                            "request_revision": attempt_revision,
                            "current_revision": current_revision,
                        },
                    )
                    continue
                self.logger.warning("NYX_EXECUTIVE proposal rejected: %s", exc)
                self._stage_emit(
                    "nyx.executive.rejected",
                    source="system",
                    payload={
                        "error_type": type(exc).__name__,
                        "reason": str(exc)[:240],
                    },
                )
                self._record_executive_rejection()
                continue
            except Exception as exc:
                if self._executive_request_superseded(attempt_revision):
                    current_revision = self.stage_runtime.snapshot().revision
                    self.logger.info(
                        "NYX_EXECUTIVE superseded error=%s revision=%d->%d",
                        type(exc).__name__,
                        attempt_revision,
                        current_revision,
                    )
                    self._stage_emit(
                        "nyx.executive.superseded",
                        source="system",
                        payload={
                            "code": "request_error_after_stage_change",
                            "error_type": type(exc).__name__,
                            "request_revision": attempt_revision,
                            "current_revision": current_revision,
                        },
                    )
                    continue
                self.logger.exception("NYX_EXECUTIVE planning failed")
                self._stage_emit(
                    "nyx.executive.failed",
                    source="system",
                    payload={
                        "error_type": type(exc).__name__,
                        "error": str(exc)[:240],
                    },
                )
                continue
            self._log_executive_usage()
            if self._executive_request_superseded(attempt_revision):
                current_revision = self.stage_runtime.snapshot().revision
                self.logger.info(
                    "NYX_EXECUTIVE superseded result revision=%d->%d",
                    attempt_revision,
                    current_revision,
                )
                self._stage_emit(
                    "nyx.executive.superseded",
                    source="system",
                    payload={
                        "code": "stage_changed_during_request",
                        "request_revision": attempt_revision,
                        "current_revision": current_revision,
                    },
                )
                continue
            self._executive_consecutive_rejections = 0
            self._executive_backoff_until = 0.0
            if proposal is None:
                self.logger.info("NYX_EXECUTIVE decision=wait revision=%d", state.revision)
                continue
            decision = self.stage_runtime.submit_proposal(proposal)
            log = self.logger.info if decision.accepted else self.logger.warning
            log(
                "NYX_EXECUTIVE decision=%s code=%s intent=%s origin=%s revision=%d->%d",
                "accepted" if decision.accepted else "rejected",
                decision.code,
                proposal.intent,
                proposal.origin,
                decision.revision_before,
                decision.revision_after,
            )
            if not decision.accepted:
                continue
            turn = AutonomousTurn(proposal, decision.revision_after)
            try:
                self._autonomous_turns.put_nowait(turn)
            except asyncio.QueueFull:
                self._stage_emit(
                    "nyx.proposal.cancelled",
                    source="system",
                    payload={
                        "proposal_id": proposal.proposal_id,
                        "reason": "autonomous_turn_queue_full",
                    },
                    correlation_id=proposal.proposal_id,
                )
                continue
            self._autonomy_turn_times.append(now)
            self._autonomy_consecutive_turns += 1
            self._last_autonomy_queued = now

    async def _run_idle_event(
        self, event: IdlePerformanceEvent, elapsed: float,
    ) -> None:
        expression_id = event.expression.id if event.expression else "-"
        motion_id = event.motion.id if event.motion else "-"
        self.logger.info(
            "IDLE_PERFORMANCE expression=%s motion=%s scale=%.2f hold=%.2f "
            "expression_repeats=%d motion_repeats=%d next=%.1fs elapsed=%.1fs",
            expression_id,
            motion_id,
            event.motion_scale,
            event.expression_hold_seconds,
            event.expression_repeats,
            event.motion_repeats,
            event.next_interval_seconds,
            elapsed,
        )
        generation = self._idle_sequence_generation
        activity_marker = self._last_activity

        def may_continue() -> bool:
            return (
                generation == self._idle_sequence_generation
                and activity_marker == self._last_activity
                and not self._busy
                and not self._singing_active
            )

        async def repeat_expression() -> None:
            if event.expression is None:
                return
            reset_expressions = getattr(self.vts, "reset_model_expressions", None)
            is_active = getattr(self.vts, "is_action_active", None)
            for repeat_index in range(event.expression_repeats):
                if not may_continue():
                    return
                if callable(reset_expressions):
                    await reset_expressions()
                await self.vts.trigger_action(event.expression.action_id)
                self.logger.info(
                    "IDLE_PERFORMANCE expression_cycle=%d/%d action=%s",
                    repeat_index + 1,
                    event.expression_repeats,
                    event.expression.action_id,
                )
                await asyncio.sleep(max(0.2, event.expression_hold_seconds))
                if (
                    may_continue()
                    and event.expression.mode == "toggle"
                    and callable(is_active)
                    and bool(is_active(event.expression.action_id))
                ):
                    await self.vts.trigger_action(event.expression.action_id)
                if repeat_index + 1 < event.expression_repeats:
                    await asyncio.sleep(0.18)

        async def repeat_motion() -> None:
            if event.motion is None:
                return
            trigger_gesture = getattr(self.vts, "trigger_gesture", None)
            if not callable(trigger_gesture):
                return
            curve = self.action_registry.curves.get(event.motion.curve_id, {})
            duration = max(
                0.1, float(curve.get("duration_seconds", event.motion.duration_seconds or 1.0)),
            )
            for repeat_index in range(event.motion_repeats):
                if not may_continue():
                    return
                await trigger_gesture(
                    event.motion.curve_id,
                    event.motion_scale,
                )
                self.logger.info(
                    "IDLE_PERFORMANCE motion_cycle=%d/%d curve=%s scale=%.2f",
                    repeat_index + 1,
                    event.motion_repeats,
                    event.motion.curve_id,
                    event.motion_scale,
                )
                await asyncio.sleep(duration)
                if repeat_index + 1 < event.motion_repeats:
                    await asyncio.sleep(0.12)

        await asyncio.gather(repeat_expression(), repeat_motion())

    async def _cancel_idle_cleanups(self) -> None:
        # Repetition coroutines observe this generation before every cycle.
        # The existing ActionDispatcher reset immediately clears the currently
        # visible expression and curve.
        self._idle_sequence_generation += 1

    async def run(self) -> None:
        await self.vts.prepare()
        if self.singing:
            await self.singing.start()
        self.action_registry.refresh_availability(self.vts)
        self._last_activity = time.monotonic()
        idle_task = asyncio.create_task(self._idle_loop())
        autonomy_loop_task = asyncio.create_task(self._autonomy_loop())
        action_protocol_enabled = (
            self.action_registry.enabled_macro_count > 0
            or self.action_registry.enabled_motion_count > 0
        )
        if hasattr(self.llm, "set_semantic_actions_enabled"):
            self.llm.set_semantic_actions_enabled(action_protocol_enabled)
        self.logger.info(
            "LLM semantic action protocol enabled=%s macros=%d motions=%d",
            action_protocol_enabled,
            self.action_registry.enabled_macro_count,
            self.action_registry.enabled_motion_count,
        )
        motion_event_task: asyncio.Task | None = None
        trigger_gesture = getattr(self.vts, "trigger_gesture", None)
        reset_gestures = getattr(self.vts, "reset_gestures", None)
        if self.motion_deck_client is not None:
            try:
                self._motion_deck_assets = await self.motion_deck_client.assets()
                await self.vts.suspend_natural_motion()
                trigger_gesture = self._motion_deck_trigger
                reset_gestures = self._motion_deck_reset
                motion_event_task = asyncio.create_task(self._motion_deck_events())
                self.logger.info("MOTION_DECK enabled assets=%d", len(self._motion_deck_assets))
            except MotionDeckUnavailable as exc:
                self.logger.warning("MOTION_DECK handshake failed; using built-in curves: %s", exc)
                self.motion_deck_client = None
        action_dispatcher = ActionDispatcher(
            self.vts.trigger_action,
            self.logger,
            self.vts.supports_action,
            registry=self.action_registry,
            trigger_gesture=trigger_gesture,
            reset_gestures=reset_gestures,
            reset_expressions=getattr(self.vts, "reset_model_expressions", None),
        )
        await action_dispatcher.start()
        self.logger.info(
            "LIVE_RUNTIME_READY stage=%s autonomy=%s",
            self.stage_runtime is not None,
            bool(self.stage_runtime and self.stage_runtime.snapshot().autonomy_enabled),
        )
        index = 0
        chat_task: asyncio.Task | None = self._new_chat_task()
        director_task: asyncio.Task | None = (
            asyncio.create_task(self.director_commands.get())
            if self.director_commands is not None
            else None
        )
        autonomy_task: asyncio.Task | None = (
            asyncio.create_task(self._autonomous_turns.get())
            if self.nyx_executive is not None and self.stage_runtime is not None
            else None
        )
        song_task: asyncio.Task | None = (
            asyncio.create_task(self.singing.next_ready()) if self.singing else None
        )
        playback_task: asyncio.Task | None = None
        playing_job = None
        external_music_paused = False
        ready_jobs = deque()
        deferred_welcome_viewers: dict[str, ViewerIdentity] = {}
        try:
            prefix_prepare = getattr(self.llm, "prepare_prefix_cache", None)
            if callable(prefix_prepare):
                preview_reader = getattr(self.llm, "prefix_cache_preview", None)
                if callable(preview_reader):
                    self.logger.info(
                        "LIVE_INSPECT %s",
                        json.dumps(
                            {
                                "event": "prefix_cache_create_request",
                                "session_id": self.session_id,
                                "profile_id": self.profile_id,
                                "request": preview_reader(),
                            },
                            ensure_ascii=False,
                            separators=(",", ":"),
                        ),
                    )
                cache_result = await asyncio.to_thread(prefix_prepare)
                self.logger.info(
                    "LIVE_INSPECT %s",
                    json.dumps(
                        {
                            "event": "prefix_cache_created",
                            "session_id": self.session_id,
                            "profile_id": self.profile_id,
                            **cache_result,
                        },
                        ensure_ascii=False,
                        separators=(",", ":"),
                    ),
                )
            while chat_task is not None:
                if playback_task is None and ready_jobs:
                    job = ready_jobs.popleft()
                    self._busy = True
                    index += 1
                    try:
                        await self._cancel_idle_cleanups()
                        await action_dispatcher.reset_now()
                        if self.external_music:
                            external_music_paused = (
                                await self.external_music.pause_for_singing()
                            )
                        await self._speak_system_message(
                            singing_intro_message(job.rendered.title),
                            self.outputs.new_reply_path("song_ready"), action_dispatcher,
                        )
                        job.state = SongJobState.PLAYING
                        playing_job = job
                        self._singing_active = True
                        self._stage_emit(
                            "song.started",
                            source="singing",
                            payload={
                                "query": job.request.song_query,
                                "title": job.rendered.title,
                                "voice": job.voice.display_name,
                            },
                            correlation_id=str(getattr(job, "job_id", "")),
                        )
                        playback_task = asyncio.create_task(
                            self.audio.play_song(job.rendered.audio_path)
                        )
                    finally:
                        self._busy = False
                        self._last_activity = time.monotonic()
                    if playback_task is not None:
                        continue

                wait_for = {
                    task
                    for task in (chat_task, director_task, autonomy_task)
                    if task is not None
                }
                if song_task is not None:
                    wait_for.add(song_task)
                if playback_task is not None:
                    wait_for.add(playback_task)
                done, _ = await asyncio.wait(wait_for, return_when=asyncio.FIRST_COMPLETED)

                if playback_task is not None and playback_task in done:
                    playback_failed = False
                    try:
                        playback_task.result()
                    except Exception as exc:
                        playback_failed = True
                        self.logger.exception("SING playback failed song=%s", playing_job.request.song_query)
                        self._stage_emit(
                            "song.failed",
                            source="singing",
                            payload={
                                "query": playing_job.request.song_query,
                                "error_type": type(exc).__name__,
                            },
                            correlation_id=str(getattr(playing_job, "job_id", "")),
                        )
                    try:
                        action_dispatcher.end_turn()
                        self.singing.mark_finished(playing_job)
                        self.logger.info(
                            "SING finished song=%s voice=%s",
                            playing_job.request.song_query, playing_job.voice.display_name,
                        )
                        if not playback_failed:
                            self._stage_emit(
                                "song.completed",
                                source="singing",
                                payload={
                                    "query": playing_job.request.song_query,
                                    "title": playing_job.rendered.title,
                                },
                                correlation_id=str(getattr(playing_job, "job_id", "")),
                            )
                    finally:
                        if external_music_paused and self.external_music:
                            await self.external_music.resume_after_singing()
                        external_music_paused = False
                        playback_task = None
                        playing_job = None
                        self._singing_active = False
                        self._last_activity = time.monotonic()
                    if deferred_welcome_viewers:
                        welcome_event = ViewerEnterEvent(
                            viewers=tuple(deferred_welcome_viewers.values()),
                            room_id=self.room_id,
                            event_id=uuid4().hex,
                            session_id=self.session_id,
                        )
                        deferred_welcome_viewers.clear()
                        await self._welcome_viewers(
                            welcome_event,
                            action_dispatcher,
                        )
                    continue

                if song_task is not None and song_task in done:
                    job = song_task.result()
                    song_task = asyncio.create_task(self.singing.next_ready())
                    ready_jobs.append(job)
                    continue

                director_mode = ""
                autonomous_turn: AutonomousTurn | None = None
                if director_task is not None and director_task in done:
                    director_command = director_task.result()
                    director_task = asyncio.create_task(self.director_commands.get())
                    director_mode = director_command.mode
                    message = ChatMessage(
                        user="观众",
                        text=director_command.text,
                        platform="local-control",
                        room_id=self.room_id,
                        user_id="ephemeral",
                        message_id=f"{self.session_id}-control-{uuid4().hex}",
                        session_id=self.session_id,
                    )
                    self.logger.info(
                        "DIRECTOR command accepted mode=%s chars=%d",
                        director_mode,
                        len(message.text),
                    )
                    stage_decision = self._stage_emit(
                        "operator.command",
                        source="operator",
                        payload={"mode": director_mode, "text": message.text},
                        event_id=message.message_id,
                    )
                    if stage_decision is not None and not stage_decision.accepted:
                        continue
                elif chat_task is not None and chat_task in done:
                    incoming = chat_task.result()
                    if incoming is None:
                        chat_task = None
                        break
                    chat_task = self._new_chat_task()
                    if isinstance(incoming, ViewerEnterEvent):
                        stage_decision = self._stage_emit(
                            "audience.entered",
                            source=incoming.platform,
                            payload={"viewer_count": len(incoming.viewers)},
                            event_id=incoming.event_id or None,
                        )
                        if stage_decision is not None and not stage_decision.accepted:
                            continue
                        ducked_song = playback_task is not None and not playback_task.done()
                        if ducked_song:
                            for viewer in incoming.viewers:
                                deferred_welcome_viewers[viewer.user_id] = viewer
                            self.logger.info(
                                "WELCOME deferred reason=singing viewers=%d",
                                len(incoming.viewers),
                            )
                        else:
                            await self._welcome_viewers(
                                incoming,
                                action_dispatcher,
                            )
                        continue
                    message = incoming
                    if message.message_id in self._rejected_audience_event_ids:
                        self._rejected_audience_event_ids.discard(message.message_id)
                        continue
                    if (
                        self.stage_runtime is not None
                        and self.nyx_executive is not None
                        and self.stage_runtime.snapshot().autonomy_enabled
                        and self.autonomy_settings.audience_mode == "stage"
                    ):
                        self.logger.info(
                            "AUDIENCE observed for Nyx Executive message_id=%s "
                            "mode=stage direct_actor=false",
                            message.message_id,
                        )
                        continue
                    if self.autonomy_settings.audience_mode == "hybrid":
                        cancelled_turn: AutonomousTurn | None = None
                        if autonomy_task is not None and autonomy_task.done():
                            try:
                                cancelled_turn = autonomy_task.result()
                            except asyncio.CancelledError:
                                cancelled_turn = None
                            autonomy_task = asyncio.create_task(self._autonomous_turns.get())
                        else:
                            try:
                                cancelled_turn = self._autonomous_turns.get_nowait()
                            except asyncio.QueueEmpty:
                                cancelled_turn = None
                        if cancelled_turn is not None:
                            self._stage_emit(
                                "nyx.proposal.cancelled",
                                source="system",
                                payload={
                                    "proposal_id": cancelled_turn.proposal.proposal_id,
                                    "reason": "audience_preempted",
                                },
                                correlation_id=cancelled_turn.proposal.proposal_id,
                            )
                        self.logger.info(
                            "AUDIENCE fast lane message_id=%s mode=hybrid direct_actor=true",
                            message.message_id,
                        )
                elif autonomy_task is not None and autonomy_task in done:
                    autonomous_turn = autonomy_task.result()
                    autonomy_task = asyncio.create_task(self._autonomous_turns.get())
                    if self.stage_runtime is None:
                        continue
                    current_revision = self.stage_runtime.snapshot().revision
                    if current_revision != autonomous_turn.accepted_revision:
                        self._stage_emit(
                            "nyx.proposal.cancelled",
                            source="system",
                            payload={
                                "proposal_id": autonomous_turn.proposal.proposal_id,
                                "reason": "stage_changed_before_actor",
                                "accepted_revision": autonomous_turn.accepted_revision,
                                "current_revision": current_revision,
                            },
                            correlation_id=autonomous_turn.proposal.proposal_id,
                        )
                        continue
                    message = ChatMessage(
                        user="Nyx",
                        text=autonomous_turn.proposal.hook,
                        platform="nyx-executive",
                        room_id=self.room_id,
                        user_id="nyx-self",
                        message_id=(
                            f"{self.session_id}-autonomous-"
                            f"{autonomous_turn.proposal.proposal_id}"
                        ),
                        session_id=self.session_id,
                    )
                    self.logger.info(
                        "NYX_AUTONOMOUS turn intent=%s origin=%s topic=%s",
                        autonomous_turn.proposal.intent,
                        autonomous_turn.proposal.origin,
                        autonomous_turn.proposal.topic,
                    )
                else:
                    continue
                ducked_song = playback_task is not None and not playback_task.done()

                if director_mode == "repeat":
                    await self._cancel_idle_cleanups()
                    await action_dispatcher.reset_now()
                    self._busy = True
                    index += 1
                    repeat_turn_id = uuid4().hex
                    repeat_completed = False
                    try:
                        stage_decision = self._stage_emit(
                            "actor.turn.started",
                            source="operator",
                            payload={
                                "turn_id": repeat_turn_id,
                                "message_id": message.message_id,
                                "origin": "operator_repeat",
                            },
                            correlation_id=repeat_turn_id,
                        )
                        if stage_decision is not None and not stage_decision.accepted:
                            raise RuntimeError(
                                f"stage rejected operator repeat: {stage_decision.code}"
                            )
                        await self._speak_system_message(
                            message.text,
                            self.outputs.new_reply_path("director_repeat"),
                            action_dispatcher,
                            duck_song=ducked_song,
                            style="自然、清楚地复述给直播间观众。",
                        )
                        action_dispatcher.end_turn()
                        self.logger.info(
                            "DIRECTOR repeat complete chars=%d llm=false memory_write=false",
                            len(message.text),
                        )
                        stage_decision = self._stage_emit(
                            "actor.turn.completed",
                            source="operator",
                            payload={
                                "turn_id": repeat_turn_id,
                                "message_id": message.message_id,
                                "origin": "operator_repeat",
                                "response": message.text,
                                "actions": [],
                            },
                            correlation_id=repeat_turn_id,
                        )
                        if stage_decision is not None and not stage_decision.accepted:
                            raise RuntimeError(
                                "stage rejected operator repeat completion: "
                                f"{stage_decision.code}"
                            )
                        repeat_completed = True
                    except Exception as exc:
                        if not repeat_completed:
                            self._stage_emit(
                                "actor.turn.failed",
                                source="system",
                                payload={
                                    "turn_id": repeat_turn_id,
                                    "message_id": message.message_id,
                                    "error_type": type(exc).__name__,
                                    "error": str(exc)[:240],
                                },
                                correlation_id=repeat_turn_id,
                                priority=50,
                            )
                        raise
                    finally:
                        if (
                            ducked_song
                            and playback_task is not None
                            and not playback_task.done()
                        ):
                            await self.audio.set_song_volume(
                                1.0,
                                self.song_duck_fade_seconds,
                            )
                        self._busy = False
                        self._last_activity = time.monotonic()
                        self._last_idle_trigger = 0.0
                        self._next_idle_interval = 0.0
                    continue

                if (
                    not director_mode
                    and autonomous_turn is None
                    and is_external_song_command(message.text)
                ):
                    self.logger.info(
                        "EXTERNAL_MUSIC command delegated user=%s text=%s",
                        message.user, message.text,
                    )
                    self._last_activity = time.monotonic()
                    continue

                explicit_command = (
                    parse_explicit_action_command(message.text)
                    if not director_mode
                    and message.platform in {"terminal", "local-terminal"}
                    else None
                )
                if explicit_command is not None:
                    action_dispatcher.submit_explicit(explicit_command)
                    self.logger.info(
                        "EXPLICIT_ACTION terminal atom=%s state=%s",
                        explicit_command.atom_id, explicit_command.state,
                    )
                    self._last_activity = time.monotonic()
                    continue

                if self.singing and not director_mode and autonomous_turn is None:
                    song_request = self.singing.parse(message.text, message.user)
                    if song_request is not None:
                        self._busy = True
                        index += 1
                        try:
                            await self._cancel_idle_cleanups()
                            await action_dispatcher.reset_now()
                            confirmation = await self.singing.submit(song_request)
                            self.logger.info(
                                "SING queued user=%s song=%s voice=%s",
                                message.user, song_request.song_query, song_request.requested_voice or "default",
                            )
                            if confirmation:
                                await self._speak_system_message(
                                    confirmation, self.outputs.new_reply_path("song_queued"),
                                    action_dispatcher, duck_song=ducked_song,
                                )
                        finally:
                            if ducked_song and playback_task is not None and not playback_task.done():
                                await self.audio.set_song_volume(1.0, self.song_duck_fade_seconds)
                            self._busy = False
                            self._last_activity = time.monotonic()
                        continue

                # A new dialogue never inherits expressions, toggles, or
                # curves from the previous reply.
                await self._cancel_idle_cleanups()
                await action_dispatcher.reset_now()
                self._busy = True
                self._idle_planner.reset_recent()
                index += 1
                audio_path: Path | None = None
                audio_completed = False
                actor_turn_id = uuid4().hex
                actor_turn_started = False
                actor_turn_completed = False
                try:
                    persist_turn = not director_mode and autonomous_turn is None
                    if persist_turn:
                        message = self._with_persistence_identity(message)
                        self.logger.info("CHAT user=%s text=%s", message.user, message.text)
                    if autonomous_turn is not None:
                        reply_context: dict = self._autonomous_reply_context(
                            autonomous_turn.proposal,
                        )
                    elif director_mode:
                        reply_context = self._director_reply_context(director_mode)
                    else:
                        reply_context = {}
                    if self.memory and persist_turn:
                        self.memory.record_message(message)
                        reply_context = self.memory.build_reply_context(
                            message,
                            self.profile_id,
                            recent_turns=self.recent_dialogue_turns,
                            memory_limit=self.memory_recall_limit,
                        )
                        self.logger.info(
                            "MEMORY_CONTEXT owner=%s recent_turns=%d memories=%d",
                            message.owner_id,
                            len(reply_context["recent_dialogue"]),
                            len(reply_context["viewer_memories"]),
                        )
                    if not director_mode and autonomous_turn is None:
                        reply_context.setdefault("turn_kind", "audience_message")
                    stage_context = (
                        self._audience_actor_context()
                        if not director_mode and autonomous_turn is None
                        else self._stage_actor_context()
                    )
                    if stage_context:
                        existing_stage_context = reply_context.get("live_state")
                        if isinstance(existing_stage_context, dict):
                            stage_context.update(existing_stage_context)
                        reply_context["live_state"] = stage_context
                    actor_source = (
                        "nyx_executive"
                        if autonomous_turn is not None
                        else "operator" if director_mode else message.platform
                    )
                    actor_origin = (
                        "nyx_autonomous"
                        if autonomous_turn is not None
                        else "operator" if director_mode else "audience"
                    )
                    self._active_actor_origin = actor_origin
                    self._audience_interrupt.clear()
                    audience_wait_ms = (
                        max(0.0, (time.time() - message.received_at) * 1000)
                        if actor_origin == "audience" and message.received_at
                        else 0.0
                    )
                    stage_decision = self._stage_emit(
                        "actor.turn.started",
                        source=actor_source,
                        payload={
                            "turn_id": actor_turn_id,
                            "message_id": message.message_id,
                            "origin": actor_origin,
                            "received_at": message.received_at,
                            "audience_wait_ms": round(audience_wait_ms, 1),
                            "proposal_id": (
                                autonomous_turn.proposal.proposal_id
                                if autonomous_turn is not None
                                else ""
                            ),
                        },
                        correlation_id=actor_turn_id,
                    )
                    if stage_decision is not None and not stage_decision.accepted:
                        raise RuntimeError(
                            f"stage rejected actor turn start: {stage_decision.code}"
                        )
                    actor_turn_started = True
                    request_preview = getattr(self.llm, "request_preview", None)
                    if callable(request_preview) and persist_turn:
                        inspection = build_llm_request_inspection(
                            self.session_id,
                            message,
                            request_preview(message, reply_context),
                        )
                        self.logger.info(
                            "LIVE_INSPECT %s",
                            json.dumps(inspection, ensure_ascii=False, separators=(",", ":")),
                        )
                    audio_path = self.outputs.new_reply_path()
                    use_streaming_llm = (
                        callable(getattr(self.llm, "stream_reply", None))
                        and callable(getattr(self.tts, "stream_segments", None))
                    )
                    if not use_streaming_llm:
                        raise RuntimeError("The live pipeline requires streaming LLM and streaming TTS engines")
                    if use_streaming_llm:
                        turn_started = time.perf_counter()
                        streamed_parts: list[str] = []
                        turn_actions: list[str] = []
                        first_delta_logged = False
                        first_delta_ms = 0.0
                        first_audio_ms = 0.0
                        stream_result: dict = {}
                        max_sentences, max_spoken_chars = self._actor_speech_budget(
                            actor_origin,
                        )

                        reply_text = ""

                        async def llm_deltas():
                            nonlocal first_delta_logged, first_delta_ms
                            async for delta in self.llm.stream_reply(message, reply_context):
                                if not first_delta_logged:
                                    first_delta_logged = True
                                    first_delta_ms = (time.perf_counter() - turn_started) * 1000
                                    self.logger.info("LLM first_delta_ms=%.1f", first_delta_ms)
                                yield delta

                        async def live_segments():
                            nonlocal reply_text
                            async for segment in self._segment_llm_stream(
                                llm_deltas(), streamed_parts, turn_actions,
                                interrupt_event=(
                                    self._audience_interrupt
                                    if actor_origin == "nyx_autonomous"
                                    else None
                                ),
                                max_sentences=max_sentences,
                                max_spoken_chars=max_spoken_chars,
                                finish_reason_reader=getattr(
                                    self.llm, "last_finish_reason", None,
                                ),
                                stream_result=stream_result,
                            ):
                                yield segment
                            reply_text = "".join(streamed_parts).strip()

                        async def timed_tts_chunks():
                            nonlocal first_audio_ms
                            async for chunk in self.tts.stream_segments(
                                live_segments(), audio_path,
                            ):
                                if not first_audio_ms:
                                    first_audio_ms = (
                                        time.perf_counter() - turn_started
                                    ) * 1000
                                yield chunk

                        self.logger.info("LLM/TTS streaming started")
                        await self.vts.play_audio_stream(
                            self._duck_before_first_audio(
                                timed_tts_chunks(), ducked_song,
                            ),
                            self.audio,
                            action_dispatcher,
                            stop_event=(
                                self._audience_interrupt
                                if actor_origin == "nyx_autonomous"
                                else None
                            ),
                        )
                        action_dispatcher.end_turn()
                        response_text = reply_text or "".join(streamed_parts).strip()
                        audio_preempted = (
                            actor_origin == "nyx_autonomous"
                            and self._audience_interrupt.is_set()
                        )
                        if audio_preempted:
                            stream_result["stop_reason"] = "audience_preempted"
                        if not response_text and not audio_preempted:
                            stop_reason = str(
                                stream_result.get("stop_reason", "empty_response")
                            )
                            self.logger.warning(
                                "ACTOR empty output origin=%s stop=%s finish=%s",
                                actor_origin,
                                stop_reason,
                                stream_result.get("finish_reason", "unknown"),
                            )
                            self.outputs.discard_reply(audio_path)
                            audio_completed = True
                            stage_decision = self._stage_emit(
                                "actor.turn.failed",
                                source="system",
                                payload={
                                    "turn_id": actor_turn_id,
                                    "message_id": message.message_id,
                                    "origin": actor_origin,
                                    "proposal_id": (
                                        autonomous_turn.proposal.proposal_id
                                        if autonomous_turn is not None
                                        else ""
                                    ),
                                    "error_type": "EmptyActorOutput",
                                    "error": stop_reason[:120],
                                    "stream_finish_reason": stream_result.get(
                                        "finish_reason", "unknown"
                                    ),
                                },
                                correlation_id=actor_turn_id,
                                priority=50,
                            )
                            if stage_decision is not None and not stage_decision.accepted:
                                raise RuntimeError(
                                    "stage rejected empty actor output: "
                                    f"{stage_decision.code}"
                                )
                            actor_turn_completed = True
                            continue
                        total_turn_ms = (time.perf_counter() - turn_started) * 1000
                        self.logger.info("LLM reply=%s", response_text)
                        self.logger.info(
                            "LLM/TTS streaming complete llm_first_delta_ms=%.1f total_turn_ms=%.1f",
                            first_delta_ms,
                            total_turn_ms,
                        )
                        usage_reader = getattr(self.llm, "last_usage", None)
                        if callable(usage_reader):
                            self.logger.info(
                                "LIVE_INSPECT %s",
                                json.dumps(
                                    {
                                        "event": "llm_usage",
                                        "session_id": self.session_id,
                                        "message_id": message.message_id,
                                        "usage": usage_reader(),
                                    },
                                    ensure_ascii=False,
                                    separators=(",", ":"),
                                ),
                            )

                    if audio_preempted:
                        self.outputs.discard_reply(audio_path)
                    else:
                        self.outputs.finalize_reply(audio_path)
                    audio_completed = True
                    stage_decision = self._stage_emit(
                        "actor.turn.interrupted" if audio_preempted else "actor.turn.completed",
                        source=actor_source,
                        payload={
                            "turn_id": actor_turn_id,
                            "message_id": message.message_id,
                            "origin": actor_origin,
                            "proposal_id": (
                                autonomous_turn.proposal.proposal_id
                                if autonomous_turn is not None
                                else ""
                            ),
                            "response": "" if audio_preempted else response_text,
                            "generated_response": response_text if audio_preempted else "",
                            "latency_ms": round(total_turn_ms, 1),
                            "llm_first_delta_ms": round(first_delta_ms, 1),
                            "first_audio_ms": round(first_audio_ms, 1),
                            "audience_wait_ms": round(audience_wait_ms, 1),
                            "stream_finish_reason": stream_result.get("finish_reason", "unknown"),
                            "stream_stop_reason": stream_result.get("stop_reason", "unknown"),
                            "discarded_chars": int(stream_result.get("discarded_chars", 0)),
                            "content_mode": (
                                autonomous_turn.proposal.content_mode
                                if autonomous_turn is not None
                                else "grounded" if actor_origin == "audience" else "opinion"
                            ),
                            "factual_anchors": (
                                list(autonomous_turn.proposal.factual_anchors)
                                if autonomous_turn is not None
                                else [message.message_id] if actor_origin == "audience" else []
                            ),
                            "topic": (
                                autonomous_turn.proposal.topic
                                if autonomous_turn is not None
                                else ""
                            ),
                            "actions": list(dict.fromkeys(turn_actions)),
                        },
                        correlation_id=actor_turn_id,
                    )
                    if stage_decision is not None and not stage_decision.accepted:
                        raise RuntimeError(
                            f"stage rejected actor turn completion: {stage_decision.code}"
                        )
                    actor_turn_completed = True
                    if (
                        autonomous_turn is not None
                        and autonomous_turn.proposal.segment_action
                        and not audio_preempted
                    ):
                        proposal = autonomous_turn.proposal
                        beat_payload = {
                            "segment_id": proposal.segment_id,
                            "proposal_id": proposal.proposal_id,
                            "turn_id": actor_turn_id,
                            "topic": proposal.topic,
                            "phase": proposal.segment_phase,
                            "segment_action": proposal.segment_action,
                            "replaced_segment_id": proposal.replaced_segment_id,
                            "origin": proposal.origin,
                            "why_nyx_cares": proposal.why_nyx_cares,
                            "stance": proposal.stance,
                            "possible_branches": list(proposal.possible_branches),
                            "callback_plan": proposal.callback_plan,
                            "promise": proposal.segment_promise,
                            "entry_summary": proposal.entry_summary,
                            "intervention_cue": proposal.intervention_cue,
                            "beat_job": proposal.beat_job,
                            "new_information": proposal.new_information,
                            "tension": proposal.tension,
                            "delivery_mode": proposal.delivery_mode,
                            "content_mode": proposal.content_mode,
                            "audience_effect": proposal.audience_effect,
                            "payoff_kind": proposal.payoff_kind,
                            "planned_payoff": proposal.payoff,
                            "factual_anchors": list(proposal.factual_anchors),
                            "response_excerpt": response_text[:600],
                        }
                        self._stage_emit(
                            "show.beat.completed",
                            source="system",
                            payload=beat_payload,
                            event_id=f"show-beat:{proposal.proposal_id}",
                            correlation_id=proposal.segment_id,
                        )
                        if proposal.segment_phase in {
                            "hook", "challenge", "rehook", "payoff",
                        }:
                            self._stage_emit(
                                "clip.candidate",
                                source="system",
                                payload={
                                    **beat_payload,
                                    "clip_role": proposal.segment_phase,
                                },
                                event_id=f"clip:{proposal.proposal_id}",
                                correlation_id=proposal.segment_id,
                            )
                        if proposal.segment_action == "close":
                            self._stage_emit(
                                "show.segment.completed",
                                source="system",
                                payload={
                                    "segment_id": proposal.segment_id,
                                    "topic": proposal.topic,
                                    "payoff": response_text[:600],
                                    "planned_payoff": proposal.payoff,
                                    "callback_plan": proposal.callback_plan,
                                    "payoff_kind": proposal.payoff_kind,
                                },
                                event_id=f"show-complete:{proposal.segment_id}",
                                correlation_id=proposal.segment_id,
                            )
                    elif autonomous_turn is not None and audio_preempted:
                        self._stage_emit(
                            "show.beat.interrupted",
                            source="system",
                            payload={
                                "segment_id": autonomous_turn.proposal.segment_id,
                                "proposal_id": autonomous_turn.proposal.proposal_id,
                                "reason": "audience_preempted",
                            },
                            correlation_id=autonomous_turn.proposal.segment_id,
                        )
                        self._stage_emit(
                            "nyx.proposal.cancelled",
                            source="system",
                            payload={
                                "proposal_id": autonomous_turn.proposal.proposal_id,
                                "reason": "audience_preempted_during_playback",
                            },
                            correlation_id=autonomous_turn.proposal.proposal_id,
                        )
                    if persist_turn:
                        self.outputs.dialogue_log.append(
                            platform=message.platform,
                            user=message.user,
                            message=message.text,
                            llm_reply=response_text,
                            latency_ms=round(total_turn_ms, 1),
                            llm_first_delta_ms=round(first_delta_ms, 1),
                            actions=list(dict.fromkeys(turn_actions)),
                        )
                    elif autonomous_turn is not None and not audio_preempted:
                        self.outputs.dialogue_log.append(
                            platform="nyx-executive",
                            user="Nyx",
                            message=(
                                f"[autonomous:{autonomous_turn.proposal.intent}] "
                                f"{autonomous_turn.proposal.topic}"
                            ),
                            llm_reply=response_text,
                            latency_ms=round(total_turn_ms, 1),
                            llm_first_delta_ms=round(first_delta_ms, 1),
                            actions=list(dict.fromkeys(turn_actions)),
                            proposal_id=autonomous_turn.proposal.proposal_id,
                        )
                    elif director_mode == "dialogue":
                        self._director_dialogue.append(
                            {
                                "viewer": message.text,
                                "assistant": response_text,
                            }
                        )
                    self.logger.info("TTS/audio stream complete=%s", audio_path)
                    if self.memory and persist_turn:
                        self.memory.record_reply(message.message_id, response_text)
                except Exception as exc:
                    if actor_turn_started and not actor_turn_completed:
                        self._stage_emit(
                            "actor.turn.failed",
                            source="system",
                            payload={
                                "turn_id": actor_turn_id,
                                "message_id": message.message_id,
                                "error_type": type(exc).__name__,
                                "error": str(exc)[:240],
                            },
                            correlation_id=actor_turn_id,
                            priority=50,
                        )
                    raise
                finally:
                    if audio_path is not None and not audio_completed:
                        self.outputs.discard_reply(audio_path)
                    if ducked_song and playback_task is not None and not playback_task.done():
                        await self.audio.set_song_volume(1.0, self.song_duck_fade_seconds)
                    # The five-second idle countdown starts after the complete
                    # LLM -> TTS -> playback turn, never while the avatar is speaking.
                    self._busy = False
                    self._active_actor_origin = ""
                    self._audience_interrupt.clear()
                    self._last_activity = time.monotonic()
                    self._last_idle_trigger = 0.0
                    self._next_idle_interval = 0.0
            self.logger.info("PIPELINE complete messages=%d", index)
        finally:
            for task in (
                chat_task,
                director_task,
                autonomy_task,
                song_task,
                playback_task,
                autonomy_loop_task,
                motion_event_task,
            ):
                if task is not None and not task.done():
                    task.cancel()
            await asyncio.gather(
                *(
                    task
                    for task in (
                        chat_task,
                        director_task,
                        autonomy_task,
                        song_task,
                        playback_task,
                        autonomy_loop_task,
                        motion_event_task,
                    )
                    if task is not None
                ),
                return_exceptions=True,
            )
            prefix_delete = getattr(self.llm, "delete_prefix_cache", None)
            if callable(prefix_delete):
                try:
                    cache_result = await asyncio.to_thread(prefix_delete)
                    self.logger.info(
                        "LIVE_INSPECT %s",
                        json.dumps(
                            {
                                "event": "prefix_cache_deleted",
                                "session_id": self.session_id,
                                "profile_id": self.profile_id,
                                **cache_result,
                            },
                            ensure_ascii=False,
                            separators=(",", ":"),
                        ),
                    )
                except Exception as exc:
                    self.logger.error(
                        "LIVE_INSPECT %s",
                        json.dumps(
                            {
                                "event": "prefix_cache_delete_failed",
                                "session_id": self.session_id,
                                "profile_id": self.profile_id,
                                "error": str(exc),
                            },
                            ensure_ascii=False,
                            separators=(",", ":"),
                        ),
                    )
            if external_music_paused and self.external_music:
                await self.external_music.resume_after_singing()
            if self.singing:
                await self.singing.close()
            if self.external_music:
                await self.external_music.close()
            await action_dispatcher.close()
            await self._cancel_idle_cleanups()
            idle_task.cancel()
            autonomy_loop_task.cancel()
            await asyncio.gather(idle_task, autonomy_loop_task, return_exceptions=True)
