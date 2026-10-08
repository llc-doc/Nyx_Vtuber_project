"""Compose and run the interactive Nyx Live worker process."""

import asyncio
import os
from dataclasses import replace
from pathlib import Path
import subprocess

from .audio_player import WindowsAudioPlayer
from .action_registry import ActionRegistry
from .character_cognition import CharacterConstitution
from .chat_input import BilibiliChatInput, ChatInput, ChatMessage
from .config import Settings, load_env, load_vts_model_settings
from .external_music import NeteaseCdpMusicController
from .expression_tuning import (
    load_expression_tuning,
    materialize_expression_tuning,
)
from .llm_engine_core import DoubaoLLMEngine, SimulatedLLMEngine
from .logging import setup_logging
from .memory import MemoryStore
from .motion_deck_client import MotionDeckClient, MotionDeckUnavailable
from .memory_maintenance import (
    DoubaoMemoryLLM,
    MemoryAPIError,
    MemoryMaintainer,
)
from .nyx_executive import AutonomyLoopSettings, ExecutiveSettings, NyxExecutive
from .paths import get_project_root
from .pipeline import DirectorCommand, VtuberPipeline
from .runtime_control import RuntimeControlServer
from .singing_catalog import SingingCatalog
from .singing_controller import SingingController
from .platforms import BilibiliPlatformConfig
from .stage_runtime import StageRuntime
from .tts_factory import create_tts_engine
from .vts_controller import PyVTSController, SimulatedVTSController
from .viewer_welcome import ViewerWelcomeSettings
from .welcome_audio_cache import (
    WelcomeAudioCache,
    welcome_voice_namespace,
)

ROOT = get_project_root()


def _resolve_vts_executable(model_dir: Path) -> Path:
    """Resolve the local VTS executable without requiring a new env setting."""
    configured = os.getenv("VTS_EXECUTABLE", "").strip()
    if configured:
        return Path(configured)
    for candidate_root in (model_dir, *model_dir.parents):
        if candidate_root.name.casefold() != "vtube studio_data":
            continue
        candidate = candidate_root.parent / "VTube Studio.exe"
        if candidate.is_file():
            return candidate
    return Path("VTube Studio.exe")


class TerminalChatInput(ChatInput):
    def __init__(self, session_id: str, room_id: str):
        self.user = "本地观众"
        self.session_id = session_id
        self.room_id = room_id
        self._message_index = 0

    async def next_message(self) -> ChatMessage | None:
        text = await asyncio.to_thread(input, "弹幕> ")
        text = text.strip()
        if text.lower() in {"/quit", "/exit", "退出"}:
            return None
        if not text:
            return await self.next_message()
        self._message_index += 1
        return ChatMessage(
            self.user,
            text,
            platform="local-terminal",
            room_id=self.room_id,
            user_id="local-operator",
            message_id=f"{self.session_id}-local-{self._message_index}",
            session_id=self.session_id,
        )


async def main() -> None:
    load_env(ROOT / ".env")
    settings = Settings.from_env()
    model_dir = settings.vts_model_dir
    vts_exe = _resolve_vts_executable(model_dir)
    model_hint = settings.vts_model_hint or model_dir.name
    logger = setup_logging(settings.log_level)
    if settings.llm_provider == "doubao":
        llm = DoubaoLLMEngine(
            settings.ark_api_key,
            settings.ark_base_url,
            settings.ark_model,
            settings.ark_thinking,
            cache_expire_seconds=settings.ark_prefix_cache_max_seconds,
        )
        logger.info("LLM provider=doubao model=%s thinking=%s", settings.ark_model, settings.ark_thinking)
    elif settings.llm_provider == "simulated":
        llm = SimulatedLLMEngine()
        logger.info("LLM provider=simulated")
    else:
        raise ValueError(
            f"Unsupported LLM_PROVIDER={settings.llm_provider!r}; "
            "expected 'doubao' or 'simulated'"
        )

    if settings.vts_provider == "pyvts":
        if not vts_exe.exists() or not model_dir.exists():
            raise FileNotFoundError(
                f"VTube Studio 或 Live2D 模型目录不存在：{vts_exe} / {model_dir}"
            )
        model_settings = load_vts_model_settings(
            settings.vts_model_settings_dir, model_dir.name,
        )
        expression_tuning = load_expression_tuning(
            model_settings, settings.vts_model_settings_dir,
        )
        tuned_files = materialize_expression_tuning(
            expression_tuning, model_dir, backup=True,
        )
        if tuned_files:
            logger.info(
                "VTS expression tuning materialized files=%d", len(tuned_files),
            )
        try:
            reader, writer = await asyncio.open_connection("localhost", 8001)
            writer.close()
            await writer.wait_closed()
        except OSError:
            subprocess.Popen([str(vts_exe)], cwd=str(vts_exe.parent))
            logger.info("已启动 VTube Studio，请等待窗口和 API 就绪")
            await asyncio.sleep(8)
    elif settings.vts_provider == "simulated":
        model_settings = {}
        model_dir = Path("simulated")
        model_hint = "simulated"
        logger.info("VTS provider=simulated; Live2D connection is disabled")
    else:
        raise ValueError(
            f"Unsupported VTS_PROVIDER={settings.vts_provider!r}; "
            "expected 'pyvts' or 'simulated'"
        )

    action_registry = (
        ActionRegistry.load(model_settings, settings.vts_model_settings_dir, logger)
        if settings.vts_provider == "pyvts"
        else ActionRegistry.empty(logger)
    )
    model_idle_actions = tuple(model_settings.get("idle_actions", settings.idle_actions))
    model_idle_interval = float(model_settings.get("idle_interval_seconds", settings.idle_interval_seconds))
    model_idle_recent_window = int(model_settings.get("idle_recent_window", 3))
    model_idle_performance = model_settings.get("idle_performance", {})
    character_prompt = str(model_settings.get("character_prompt", "")).strip()
    character_constitution = CharacterConstitution.from_mapping(
        model_settings.get("character_constitution"),
        profile_id=model_dir.name,
        fallback_prompt=character_prompt,
    )
    autonomy_profile = model_settings.get("autonomy", {})
    if not isinstance(autonomy_profile, dict):
        autonomy_profile = {}
    autonomy_settings = AutonomyLoopSettings.from_mapping(
        {
            "idle_after_seconds": settings.nyx_autonomy_idle_after_seconds,
            "min_interval_seconds": settings.nyx_autonomy_min_interval_seconds,
            "max_turns_per_hour": settings.nyx_autonomy_max_turns_per_hour,
            "max_consecutive_turns": settings.nyx_autonomy_max_consecutive_turns,
            **autonomy_profile,
        },
        enabled=settings.nyx_autonomy_enabled,
    )
    model_memory_db = Path(str(model_settings.get("memory_db", settings.memory_db)))
    if not model_memory_db.is_absolute():
        model_memory_db = ROOT / model_memory_db
    if character_prompt and hasattr(llm, "set_system_prompt"):
        llm.set_system_prompt(character_prompt)
        logger.info("LLM character profile loaded model=%s", model_dir.name)
    # All live hotkeys are model-scoped.  Do not merge a generic .env list:
    # doing so can silently reintroduce actions from a different avatar.
    hotkeys = dict(model_settings.get("hotkeys", {}))
    required_active_expression_prefixes = tuple(model_settings.get("required_active_expression_prefixes", ()))
    toggle_actions = tuple(model_settings.get("toggle_actions", ()))
    natural_motion = model_settings.get("natural_motion", {})
    if settings.vts_provider == "pyvts":
        logger.info(
            "VTS model settings model=%s hint=%s file=%s",
            model_dir.name,
            model_hint,
            settings.vts_model_settings_dir / f"{model_dir.name}.json",
        )
        controller = PyVTSController(
            model_hint, ROOT / "data" / "vts_token.txt", hotkeys=hotkeys,
            required_active_expression_prefixes=required_active_expression_prefixes,
            toggle_actions=toggle_actions,
            natural_motion=natural_motion, gesture_curves=action_registry.curves,
            expression_profiles={
                atom.action_id: {
                    "file": atom.expression_file,
                    "fade_seconds": atom.fade_seconds,
                }
                for atom in action_registry.atoms.values()
                if atom.executor == "hotkey" and atom.expression_file
            },
            logger=logger,
        )
    else:
        controller = SimulatedVTSController()
    memory = MemoryStore(model_memory_db)
    logger.info("MEMORY database=%s", model_memory_db)
    profile_id = model_dir.name
    room_id = str(settings.bilibili_room_id) if settings.chat_input_provider == "bilibili" else "local"
    tts, tts_identity = create_tts_engine(settings, logger, ROOT)
    singing_ffmpeg = None
    audio = WindowsAudioPlayer(
        logger, settings.audio_output_device or None, ffmpeg_path=singing_ffmpeg
    )
    await audio.set_tts_volume(settings.tts_output_volume)
    await audio.set_song_master_volume(settings.song_output_volume)
    welcome_settings = ViewerWelcomeSettings(
        enabled=settings.bilibili_welcome_enabled,
        batch_seconds=settings.bilibili_welcome_batch_seconds,
        max_per_minute=settings.bilibili_welcome_max_per_minute,
        templates=settings.bilibili_welcome_templates,
    )
    welcome_cache = WelcomeAudioCache(
        tts,
        settings.output_dir / "welcome_cache",
        welcome_voice_namespace(tts_identity),
        logger,
    )
    welcome_cache_ready = asyncio.Event()
    director_commands: asyncio.Queue[DirectorCommand] = asyncio.Queue(maxsize=20)
    stage_runtime_holder: dict[str, StageRuntime] = {}

    async def apply_welcome_settings(payload):
        snapshot = welcome_settings.apply_payload(payload)
        await welcome_cache_ready.wait()
        if welcome_settings.enabled:
            await welcome_cache.prepare(welcome_settings.templates)
        return snapshot

    def enqueue_director_command(mode: str, text: str):
        try:
            director_commands.put_nowait(DirectorCommand(mode=mode, text=text))
        except asyncio.QueueFull as exc:
            raise ValueError("director command queue is full") from exc
        logger.info(
            "DIRECTOR command queued mode=%s chars=%d pending=%d",
            mode,
            len(text),
            director_commands.qsize(),
        )
        return {"mode": mode, "queued": director_commands.qsize()}

    def handle_stage_command(command: str, payload: dict):
        stage = stage_runtime_holder.get("stage")
        if stage is None:
            raise ValueError("stage runtime is still starting")
        if command == "get_stage_status":
            return stage.snapshot().to_dict()
        event_kind = {
            "set_autonomy": "operator.autonomy_changed",
            "hold_autonomy": "operator.hold",
            "resume_autonomy": "operator.resume",
            "suggest_topic": "operator.suggest_topic",
            "emergency_stop": "emergency.stop",
        }[command]
        event_payload = {}
        if command == "set_autonomy":
            event_payload["enabled"] = payload["enabled"]
        elif command == "suggest_topic":
            event_payload["topic"] = payload["topic"]
        decision = stage.emit(
            event_kind,
            source="operator",
            payload=event_payload,
            priority=100 if command == "emergency_stop" else 20,
        )
        if not decision.accepted:
            raise ValueError(f"stage command rejected: {decision.code}")
        logger.info(
            "STAGE operator command=%s revision=%d autonomy=%s floor=%s",
            command,
            stage.state.revision,
            stage.state.autonomy_enabled,
            stage.state.floor,
        )
        if command == "emergency_stop" and main_task is not None:
            asyncio.get_running_loop().call_soon(main_task.cancel)
        return stage.snapshot().to_dict()

    main_task = asyncio.current_task()
    control = None
    if settings.ui_control_port:
        control = RuntimeControlServer(
            audio,
            port=settings.ui_control_port,
            logger=logger,
            shutdown_callback=main_task.cancel if main_task else None,
            welcome_settings_callback=apply_welcome_settings,
            director_command_callback=enqueue_director_command,
            stage_command_callback=handle_stage_command,
        )
        await control.start()

    logger.info("TTS readiness check starting")
    await tts.warmup()
    logger.info("TTS ready")
    try:
        if welcome_settings.enabled:
            await welcome_cache.prepare(welcome_settings.templates)
    except Exception:
        logger.exception(
            "WELCOME_CACHE prebuild failed; live greetings will use safe fallback",
        )
    finally:
        welcome_cache_ready.set()
    singing = None
    external_music = None
    song_duck_volume = 0.05
    song_duck_fade_seconds = 1.0
    if settings.singing_enabled:
        singing_config = settings.singing_config_path
        if not singing_config.is_absolute():
            singing_config = ROOT / singing_config
        catalog = SingingCatalog(singing_config)
        catalog.validate_live_library()
        singing = SingingController(catalog, logger)
        singing_runtime = catalog.data.get("runtime", {})
        singing_ffmpeg = Path(str(catalog.data.get("msst", {}).get("ffmpeg", "ffmpeg")))
        if not singing_ffmpeg.is_absolute() and str(singing_ffmpeg) != "ffmpeg":
            singing_ffmpeg = ROOT / singing_ffmpeg
        song_duck_volume = float(singing_runtime.get("duck_volume", 0.05))
        song_duck_fade_seconds = float(singing_runtime.get("duck_fade_seconds", 1.0))
        external_music_config = singing_runtime.get("external_music", {})
        if bool(external_music_config.get("enabled", True)):
            external_music = NeteaseCdpMusicController(
                bili_ncm_url=str(
                    external_music_config.get(
                        "bili_ncm_url", "http://127.0.0.1:5555"
                    )
                ),
                timeout_seconds=float(external_music_config.get("timeout_seconds", 5.0)),
                logger=logger,
            )
        logger.info(
            "SING local-only enabled config=%s library=%s default_voice=%s",
            singing_config, catalog.library_root, catalog.default_voice_id,
        )
    audio.ffmpeg_path = str(singing_ffmpeg) if singing_ffmpeg else "ffmpeg"
    bilibili_config = (
        BilibiliPlatformConfig.from_file(ROOT / settings.bilibili_config_path)
        if settings.chat_input_provider == "bilibili"
        else None
    )
    if bilibili_config is not None:
        bilibili_config = replace(
            bilibili_config,
            welcome_enabled=settings.bilibili_welcome_enabled,
            welcome_batch_seconds=settings.bilibili_welcome_batch_seconds,
            welcome_max_per_minute=settings.bilibili_welcome_max_per_minute,
        )
    session_id = memory.start_session(profile_id, room_id)
    logger.info(
        "MEMORY_SESSION started id=%s profile=%s room=%s",
        session_id,
        profile_id,
        room_id,
    )
    stage_runtime = StageRuntime.in_output_dir(
        session_id=session_id,
        output_dir=settings.output_dir,
    )
    stage_runtime_holder["stage"] = stage_runtime
    stage_start = stage_runtime.emit(
        "session.started",
        source="system",
        payload={"profile_id": profile_id, "platform": settings.chat_input_provider},
    )
    if not stage_start.accepted:
        raise RuntimeError(f"stage session start rejected: {stage_start.code}")
    stage_contract = model_settings.get("stage_contract", {})
    if not isinstance(stage_contract, dict):
        stage_contract = {}
    contract_decision = stage_runtime.emit(
        "operator.contract",
        source="operator",
        payload={
            "scene": str(stage_contract.get("scene", "opening")),
            "goal": str(
                stage_contract.get(
                    "goal",
                    "由 Nyx 依据人格、现场和开放线程自主形成值得继续的直播内容",
                )
            ),
            "energy": str(stage_contract.get("energy", "calm")),
            "autonomy_enabled": autonomy_settings.enabled,
            "next_window": stage_contract.get("next_window", {}),
            "safety": stage_contract.get("safety", {}),
        },
    )
    if not contract_decision.accepted:
        raise RuntimeError(f"initial stage contract rejected: {contract_decision.code}")
    logger.info(
        "STAGE session=%s revision=%d autonomy=%s events=%s constitution=%s@%d",
        session_id,
        stage_runtime.state.revision,
        autonomy_settings.enabled,
        stage_runtime.event_log.path,
        character_constitution.profile_id,
        character_constitution.version,
    )
    nyx_executive = NyxExecutive(
        llm,
        stage_runtime,
        character_constitution,
        settings=ExecutiveSettings(
            proposal_ttl_seconds=max(
                5.0,
                float(autonomy_profile.get("proposal_ttl_seconds", 30.0)),
            ),
        ),
    )
    if settings.chat_input_provider == "bilibili":
        chat_input = BilibiliChatInput(
            settings.bilibili_room_id,
            settings.bilibili_sessdata,
            logger,
            session_id=session_id,
            config=bilibili_config,
            welcome_settings=welcome_settings,
        )
        logger.info(
            "CHAT input=bilibili room=%s read_only=true configured_session=%s "
            "login_check=before_connect filter_config=%s",
            settings.bilibili_room_id,
            bool(settings.bilibili_sessdata),
            settings.bilibili_config_path,
        )
    elif settings.chat_input_provider == "terminal":
        chat_input = TerminalChatInput(session_id, room_id)
        logger.info("CHAT input=terminal")
    else:
        raise ValueError(
            f"Unsupported CHAT_INPUT_PROVIDER={settings.chat_input_provider!r}; "
            "expected 'bilibili' or 'terminal'"
        )
    motion_deck_client = None
    if settings.motion_deck_enabled:
        try:
            motion_deck_client = MotionDeckClient.discover(
                runtime_file=settings.motion_deck_runtime_file,
                base_url=settings.motion_deck_base_url,
                token=settings.motion_deck_token,
            )
            logger.info("MOTION_DECK discovered endpoint=%s", motion_deck_client.base_url)
        except MotionDeckUnavailable as exc:
            logger.warning("MOTION_DECK unavailable; authored motion degrades safely: %s", exc)
    pipeline = VtuberPipeline(
        chat_input, llm,
        tts,
        controller, audio,
        settings.output_dir, logger, memory=memory,
        profile_id=profile_id,
        session_id=session_id,
        room_id=room_id,
        recent_dialogue_turns=settings.memory_recent_dialogue_turns,
        memory_recall_limit=settings.memory_recall_limit,
        idle_timeout_seconds=settings.idle_timeout_seconds,
        idle_interval_seconds=model_idle_interval,
        idle_actions=model_idle_actions,
        idle_recent_window=model_idle_recent_window,
        idle_performance=model_idle_performance,
        singing=singing,
        song_duck_volume=song_duck_volume,
        song_duck_fade_seconds=song_duck_fade_seconds,
        external_music=external_music,
        action_registry=action_registry,
        welcome_settings=welcome_settings,
        welcome_audio_cache=welcome_cache,
        director_commands=director_commands,
        stage_runtime=stage_runtime,
        nyx_executive=nyx_executive,
        autonomy_settings=autonomy_settings,
        motion_deck_client=motion_deck_client,
    )
    interrupted = True
    try:
        logger.info("输入 /quit 退出；输入内容会作为本地模拟弹幕发送给 VTuber")
        await pipeline.run()
        interrupted = False
    except asyncio.CancelledError:
        logger.info("PIPELINE stop requested by operator UI")
        interrupted = False
    finally:
        try:
            stage_runtime.emit(
                "session.ended",
                source="system",
                payload={"interrupted": interrupted},
                priority=100,
            )
        except Exception:
            logger.exception("STAGE failed to record session end")
        if control is not None:
            await control.close()
        await chat_input.close()
        await controller.close()
        memory.finish_session(session_id, interrupted=interrupted)
        logger.info(
            "MEMORY_SESSION ended id=%s state=%s",
            session_id,
            "interrupted" if interrupted else "ended",
        )
        if settings.memory_auto_maintain and settings.memory_llm_api_key:
            try:
                memory_llm = DoubaoMemoryLLM(
                    settings.memory_llm_api_key,
                    settings.memory_llm_base_url,
                    model=settings.memory_llm_model,
                    thinking=settings.memory_llm_thinking,
                    max_output_tokens=settings.memory_llm_max_output_tokens,
                )
                maintainer = MemoryMaintainer(
                    memory,
                    memory_llm,
                    profile_id,
                    max_messages_per_chunk=settings.memory_llm_max_messages,
                    max_input_chars=settings.memory_llm_max_input_chars,
                    min_confidence=settings.memory_llm_min_confidence,
                    logger=logger,
                )
                await asyncio.to_thread(maintainer.run, session_id)
            except MemoryAPIError as exc:
                logger.error(
                    "MEMORY_API_CONFIGURATION_ERROR code=%s http=%s model=%s",
                    exc.code,
                    exc.http_status,
                    settings.memory_llm_model,
                )
            except Exception:
                logger.exception(
                    "MEMORY_MAINTENANCE automatic run failed; use manual retry in console"
                )
        elif settings.memory_auto_maintain:
            logger.error(
                "MEMORY_MAINTENANCE skipped: MEMORY_LLM_API_KEY or ARK_API_KEY is missing"
            )
        memory.close()


def run() -> None:
    """Synchronous console-script entry point."""
    asyncio.run(main())


if __name__ == "__main__":
    run()
