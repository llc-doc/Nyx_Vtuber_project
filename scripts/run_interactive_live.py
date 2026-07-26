"""Interactive terminal chat -> local Kokoro TTS -> VTube Studio actions."""

import asyncio
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
for dep_dir in (ROOT / ".deps", ROOT / ".tts_deps"):
    if dep_dir.exists():
        # Let the unified ai_vtuber environment win over legacy target installs.
        sys.path.append(str(dep_dir))

from ai_vtuber.audio_player import WindowsAudioPlayer
from ai_vtuber.action_registry import ActionRegistry
from ai_vtuber.chat_input import BilibiliChatInput, ChatInput, ChatMessage
from ai_vtuber.config import Settings, load_env, load_vts_model_settings
from ai_vtuber.external_music import NeteaseCdpMusicController
from ai_vtuber.expression_tuning import (
    load_expression_tuning,
    materialize_expression_tuning,
)
from ai_vtuber.llm_engine_core import DoubaoLLMEngine, SimulatedLLMEngine
from ai_vtuber.logging import setup_logging
from ai_vtuber.memory import MemoryStore
from ai_vtuber.memory_maintenance import (
    DoubaoMemoryLLM,
    MemoryAPIError,
    MemoryMaintainer,
)
from ai_vtuber.pipeline import VtuberPipeline
from ai_vtuber.runtime_control import RuntimeControlServer
from ai_vtuber.singing_catalog import SingingCatalog
from ai_vtuber.singing_controller import SingingController
from ai_vtuber.platforms import BilibiliPlatformConfig
from ai_vtuber.tts_engine import (
    AliyunDashScopeTTSEngine, LocalCosyVoiceTTSEngine, LocalKokoroTTSEngine, RemoteTTSEngine,
)
from ai_vtuber.vts_controller import PyVTSController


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
    else:
        llm = SimulatedLLMEngine()
        logger.info("LLM provider=simulated")
    if not vts_exe.exists() or not model_dir.exists():
        raise FileNotFoundError(f"VTube Studio 或 Live2D 模型目录不存在：{vts_exe} / {model_dir}")
    model_settings = load_vts_model_settings(settings.vts_model_settings_dir, model_dir.name)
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

    action_registry = ActionRegistry.load(model_settings, settings.vts_model_settings_dir, logger)
    model_idle_actions = tuple(model_settings.get("idle_actions", settings.idle_actions))
    model_idle_interval = float(model_settings.get("idle_interval_seconds", settings.idle_interval_seconds))
    model_idle_recent_window = int(model_settings.get("idle_recent_window", 3))
    model_idle_performance = model_settings.get("idle_performance", {})
    character_prompt = str(model_settings.get("character_prompt", "")).strip()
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
    logger.info("VTS model settings model=%s hint=%s file=%s", model_dir.name, model_hint, settings.vts_model_settings_dir / f"{model_dir.name}.json")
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
    memory = MemoryStore(model_memory_db)
    logger.info("MEMORY database=%s", model_memory_db)
    profile_id = model_dir.name
    room_id = str(settings.bilibili_room_id) if settings.chat_input_provider == "bilibili" else "local"
    if settings.tts_provider.lower() == "aliyun_dashscope":
        tts = AliyunDashScopeTTSEngine(
            api_key=settings.dashscope_api_key,
            model=settings.dashscope_model,
            voice=settings.dashscope_voice,
            websocket_url=settings.dashscope_websocket_url,
            logger=logger,
        )
        logger.info("TTS provider=aliyun_dashscope model=%s voice=%s", settings.dashscope_model, settings.dashscope_voice)
    elif settings.tts_provider.lower() == "cosyvoice_service":
        tts = RemoteTTSEngine(settings.tts_service_host, settings.tts_service_port)
        logger.info("TTS provider=cosyvoice_service endpoint=%s:%s", settings.tts_service_host, settings.tts_service_port)
    elif settings.tts_provider.lower() == "cosyvoice":
        tts = LocalCosyVoiceTTSEngine(
            settings.cosyvoice_model_dir, settings.cosyvoice_prompt_wav,
            settings.cosyvoice_prompt_text, settings.cosyvoice_instruct,
            settings.cosyvoice_fp16, repo_dir=ROOT / ".deps" / "CosyVoice",
        )
        logger.info("TTS provider=cosyvoice3 model=%s", settings.cosyvoice_model_dir)
    else:
        tts = LocalKokoroTTSEngine(
            settings.local_tts_model_dir, settings.local_tts_voice, model_file=settings.local_tts_model_file
        )
        logger.info("TTS provider=kokoro model=%s", settings.local_tts_model_file)
    singing_ffmpeg = None
    audio = WindowsAudioPlayer(
        logger, settings.audio_output_device or None, ffmpeg_path=singing_ffmpeg
    )
    await audio.set_tts_volume(settings.tts_output_volume)
    await audio.set_song_master_volume(settings.song_output_volume)
    main_task = asyncio.current_task()
    control = None
    if settings.ui_control_port:
        control = RuntimeControlServer(
            audio,
            port=settings.ui_control_port,
            logger=logger,
            shutdown_callback=main_task.cancel if main_task else None,
        )
        await control.start()

    logger.info("TTS readiness check starting")
    await tts.warmup()
    logger.info("TTS ready")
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
    session_id = memory.start_session(profile_id, room_id)
    logger.info(
        "MEMORY_SESSION started id=%s profile=%s room=%s",
        session_id,
        profile_id,
        room_id,
    )
    if settings.chat_input_provider == "bilibili":
        chat_input = BilibiliChatInput(
            settings.bilibili_room_id,
            settings.bilibili_sessdata,
            logger,
            session_id=session_id,
            config=bilibili_config,
        )
        logger.info(
            "CHAT input=bilibili room=%s read_only=true configured_session=%s "
            "login_check=before_connect filter_config=%s",
            settings.bilibili_room_id,
            bool(settings.bilibili_sessdata),
            settings.bilibili_config_path,
        )
    else:
        chat_input = TerminalChatInput(session_id, room_id)
        logger.info("CHAT input=terminal")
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


if __name__ == "__main__":
    asyncio.run(main())
