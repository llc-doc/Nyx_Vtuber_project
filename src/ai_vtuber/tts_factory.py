"""Construct the configured TTS engine and its cache identity."""

from __future__ import annotations

import logging
from pathlib import Path

from .config import Settings
from .tts_engine import (
    AliyunDashScopeTTSEngine,
    ElevenLabsTTSEngine,
    LocalCosyVoiceTTSEngine,
    LocalKokoroTTSEngine,
    RemoteTTSEngine,
    SimulatedTTSEngine,
    TTSEngine,
)


def create_tts_engine(
    settings: Settings,
    logger: logging.Logger,
    root: Path | None = None,
) -> tuple[TTSEngine, dict[str, object]]:
    root = Path(root or ".")
    provider = settings.tts_provider.lower()
    if provider == "simulated":
        engine = SimulatedTTSEngine()
        identity = {"provider": provider}
    elif provider == "aliyun_dashscope":
        engine = AliyunDashScopeTTSEngine(
            api_key=settings.dashscope_api_key,
            model=settings.dashscope_model,
            voice=settings.dashscope_voice,
            websocket_url=settings.dashscope_websocket_url,
            logger=logger,
        )
        identity = {
            "provider": provider,
            "model": settings.dashscope_model,
            "voice": settings.dashscope_voice,
            "endpoint": settings.dashscope_websocket_url,
        }
    elif provider == "cosyvoice_service":
        engine = RemoteTTSEngine(
            settings.tts_service_host,
            settings.tts_service_port,
        )
        identity = {
            "provider": provider,
            "host": settings.tts_service_host,
            "port": settings.tts_service_port,
            "model": str(settings.cosyvoice_model_dir),
            "prompt_wav": str(settings.cosyvoice_prompt_wav),
            "prompt_text": settings.cosyvoice_prompt_text,
            "instruct": settings.cosyvoice_instruct,
        }
    elif provider == "cosyvoice":
        engine = LocalCosyVoiceTTSEngine(
            settings.cosyvoice_model_dir,
            settings.cosyvoice_prompt_wav,
            settings.cosyvoice_prompt_text,
            settings.cosyvoice_instruct,
            settings.cosyvoice_fp16,
            repo_dir=root / ".deps" / "CosyVoice",
        )
        identity = {
            "provider": provider,
            "model": str(settings.cosyvoice_model_dir),
            "prompt_wav": str(settings.cosyvoice_prompt_wav),
            "prompt_text": settings.cosyvoice_prompt_text,
            "instruct": settings.cosyvoice_instruct,
        }
    elif provider == "elevenlabs":
        engine = ElevenLabsTTSEngine(
            settings.elevenlabs_api_key,
            settings.elevenlabs_voice_id,
            settings.elevenlabs_model_id,
        )
        identity = {
            "provider": provider,
            "model": settings.elevenlabs_model_id,
            "voice": settings.elevenlabs_voice_id,
        }
    elif provider == "kokoro":
        engine = LocalKokoroTTSEngine(
            settings.local_tts_model_dir,
            settings.local_tts_voice,
            model_file=settings.local_tts_model_file,
        )
        identity = {
            "provider": "kokoro",
            "model_dir": str(settings.local_tts_model_dir),
            "model_file": settings.local_tts_model_file,
            "voice": settings.local_tts_voice,
        }
    else:
        supported = (
            "simulated",
            "aliyun_dashscope",
            "cosyvoice_service",
            "cosyvoice",
            "elevenlabs",
            "kokoro",
        )
        raise ValueError(
            f"Unsupported TTS_PROVIDER={settings.tts_provider!r}; "
            f"expected one of {', '.join(supported)}"
        )
    logger.info("TTS provider=%s cache_identity=%s", provider, identity["provider"])
    return engine, identity
