"""Orchestrates the input -> LLM -> TTS -> avatar/audio loop."""

from pathlib import Path
from collections import deque
from dataclasses import replace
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
from .action_registry import ActionRegistry
from .chat_input import ChatInput, ChatMessage
from .external_music import ExternalMusicController
from .idle_performance import (
    IdlePerformanceEvent,
    IdlePerformancePlanner,
    IdlePerformanceSettings,
)
from .llm_engine_core import LLMEngine
from .memory import MemoryStore
from .output_storage import OutputStorage
from .singing_controller import SingingController, SongJobState, singing_intro_message
from .singing_input import is_external_song_command
from .tts_engine import TTSEngine
from .vts_controller import VTSController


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
                 action_registry: ActionRegistry | None = None):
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

    def _with_persistence_identity(self, message: ChatMessage) -> ChatMessage:
        return replace(
            message,
            room_id=message.room_id or self.room_id,
            user_id=message.user_id or message.user,
            message_id=message.message_id or uuid4().hex,
            session_id=message.session_id or self.session_id,
        )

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

    async def _speak_system_message(self, text: str, audio_path: Path,
                                    action_dispatcher: ActionDispatcher,
                                    duck_song: bool = False) -> None:
        """Speak a queue/status message through the normal VTuber voice."""
        self.tts.set_style("自然、亲切地向直播间观众播报。")
        try:
            await self.vts.play_audio_stream(
                self._duck_before_first_audio(self.tts.stream(text, audio_path), duck_song),
                self.audio, action_dispatcher,
            )
            self.outputs.finalize_reply(audio_path)
            action_dispatcher.end_turn()
        except Exception:
            self.outputs.discard_reply(audio_path)
            raise

    async def _segment_llm_stream(
        self, deltas, streamed_parts: list[str],
        recorded_actions: list[str] | None = None,
    ):
        """Convert real LLM deltas into TTS segments without buffering the turn."""
        buffer = ""
        pending_markers: list[ActionMarker] = []
        marker_parser = ActionMarkerParser(self.logger)
        protocol_probe = ""
        protocol_violation = False
        speech_started = False
        async for delta in deltas:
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
            pending_markers.extend(markers)
            streamed_parts.append(clean_delta)
            buffer += clean_delta
            while True:
                match = re.search(r"[，,。！？!?；;\n]", buffer)
                if not match:
                    break
                segment, buffer = buffer[:match.end()], buffer[match.end():]
                segment = segment.strip()
                if not segment:
                    continue
                safe_markers = list(pending_markers)
                pending_markers.clear()
                if recorded_actions is not None:
                    recorded_actions.extend(marker.action for marker in safe_markers)
                self.logger.info("LLM segment chars=%d actions=%s", len(segment), safe_markers)
                yield SpeechSegment(segment, tuple(safe_markers))
        if protocol_violation:
            yield SpeechSegment("抱歉，我刚才的回复格式出了点小问题，请再问我一次。")
            return
        buffer += marker_parser.flush()
        if buffer.strip():
            segment = buffer.strip()
            safe_markers = list(pending_markers)
            if recorded_actions is not None:
                recorded_actions.extend(marker.action for marker in safe_markers)
            self.logger.info("LLM segment chars=%d actions=%s", len(segment), safe_markers)
            yield SpeechSegment(segment, tuple(safe_markers))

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
        idle_task = asyncio.create_task(self._idle_loop())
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
        action_dispatcher = ActionDispatcher(
            self.vts.trigger_action,
            self.logger,
            self.vts.supports_action,
            registry=self.action_registry,
            trigger_gesture=getattr(self.vts, "trigger_gesture", None),
            reset_gestures=getattr(self.vts, "reset_gestures", None),
            reset_expressions=getattr(self.vts, "reset_model_expressions", None),
        )
        await action_dispatcher.start()
        index = 0
        chat_task: asyncio.Task | None = asyncio.create_task(self.chat_input.next_message())
        song_task: asyncio.Task | None = (
            asyncio.create_task(self.singing.next_ready()) if self.singing else None
        )
        playback_task: asyncio.Task | None = None
        playing_job = None
        external_music_paused = False
        ready_jobs = deque()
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
                        playback_task = asyncio.create_task(
                            self.audio.play_song(job.rendered.audio_path)
                        )
                    finally:
                        self._busy = False
                        self._last_activity = time.monotonic()
                    if playback_task is not None:
                        continue

                wait_for = {chat_task}
                if song_task is not None:
                    wait_for.add(song_task)
                if playback_task is not None:
                    wait_for.add(playback_task)
                done, _ = await asyncio.wait(wait_for, return_when=asyncio.FIRST_COMPLETED)

                if playback_task is not None and playback_task in done:
                    try:
                        playback_task.result()
                    except Exception:
                        self.logger.exception("SING playback failed song=%s", playing_job.request.song_query)
                    try:
                        action_dispatcher.end_turn()
                        self.singing.mark_finished(playing_job)
                        self.logger.info(
                            "SING finished song=%s voice=%s",
                            playing_job.request.song_query, playing_job.voice.display_name,
                        )
                    finally:
                        if external_music_paused and self.external_music:
                            await self.external_music.resume_after_singing()
                        external_music_paused = False
                        playback_task = None
                        playing_job = None
                        self._singing_active = False
                        self._last_activity = time.monotonic()
                    continue

                if song_task is not None and song_task in done:
                    job = song_task.result()
                    song_task = asyncio.create_task(self.singing.next_ready())
                    ready_jobs.append(job)
                    continue

                message = chat_task.result()
                if message is None:
                    chat_task = None
                    break
                chat_task = asyncio.create_task(self.chat_input.next_message())
                ducked_song = playback_task is not None and not playback_task.done()

                if is_external_song_command(message.text):
                    self.logger.info(
                        "EXTERNAL_MUSIC command delegated user=%s text=%s",
                        message.user, message.text,
                    )
                    self._last_activity = time.monotonic()
                    continue

                explicit_command = (
                    parse_explicit_action_command(message.text)
                    if message.platform in {"terminal", "local-terminal"} else None
                )
                if explicit_command is not None:
                    action_dispatcher.submit_explicit(explicit_command)
                    self.logger.info(
                        "EXPLICIT_ACTION terminal atom=%s state=%s",
                        explicit_command.atom_id, explicit_command.state,
                    )
                    self._last_activity = time.monotonic()
                    continue

                if self.singing:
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
                try:
                    message = self._with_persistence_identity(message)
                    self.logger.info("CHAT user=%s text=%s", message.user, message.text)
                    reply_context: dict = {}
                    if self.memory:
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
                    request_preview = getattr(self.llm, "request_preview", None)
                    if callable(request_preview):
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
                            ):
                                yield segment
                            reply_text = "".join(streamed_parts).strip()

                        self.logger.info("LLM/TTS streaming started")
                        await self.vts.play_audio_stream(
                            self._duck_before_first_audio(
                                self.tts.stream_segments(live_segments(), audio_path), ducked_song,
                            ),
                            self.audio, action_dispatcher,
                        )
                        action_dispatcher.end_turn()
                        response_text = reply_text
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

                    self.outputs.finalize_reply(audio_path)
                    audio_completed = True
                    self.outputs.dialogue_log.append(
                        platform=message.platform,
                        user=message.user,
                        message=message.text,
                        llm_reply=response_text,
                        latency_ms=round(total_turn_ms, 1),
                        llm_first_delta_ms=round(first_delta_ms, 1),
                        actions=list(dict.fromkeys(turn_actions)),
                    )
                    self.logger.info("TTS/audio stream complete=%s", audio_path)
                    if self.memory:
                        self.memory.record_reply(message.message_id, response_text)
                finally:
                    if audio_path is not None and not audio_completed:
                        self.outputs.discard_reply(audio_path)
                    if ducked_song and playback_task is not None and not playback_task.done():
                        await self.audio.set_song_volume(1.0, self.song_duck_fade_seconds)
                    # The five-second idle countdown starts after the complete
                    # LLM -> TTS -> playback turn, never while the avatar is speaking.
                    self._busy = False
                    self._last_activity = time.monotonic()
                    self._last_idle_trigger = 0.0
                    self._next_idle_interval = 0.0
            self.logger.info("PIPELINE complete messages=%d", index)
        finally:
            for task in (chat_task, song_task, playback_task):
                if task is not None and not task.done():
                    task.cancel()
            await asyncio.gather(
                *(task for task in (chat_task, song_task, playback_task) if task is not None),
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
            try:
                await idle_task
            except asyncio.CancelledError:
                pass
