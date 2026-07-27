import logging

import pytest

from ai_vtuber.config import Settings
from ai_vtuber.tts_engine import (
    AliyunDashScopeTTSEngine,
    ElevenLabsTTSEngine,
    LocalCosyVoiceTTSEngine,
    LocalKokoroTTSEngine,
    RemoteTTSEngine,
    SimulatedTTSEngine,
)
from ai_vtuber.tts_factory import create_tts_engine


@pytest.mark.parametrize(
    ("provider", "engine_type"),
    [
        ("simulated", SimulatedTTSEngine),
        ("aliyun_dashscope", AliyunDashScopeTTSEngine),
        ("cosyvoice_service", RemoteTTSEngine),
        ("cosyvoice", LocalCosyVoiceTTSEngine),
        ("elevenlabs", ElevenLabsTTSEngine),
        ("kokoro", LocalKokoroTTSEngine),
    ],
)
def test_tts_factory_has_an_explicit_branch_for_every_supported_provider(
    provider,
    engine_type,
    tmp_path,
):
    engine, identity = create_tts_engine(
        Settings(tts_provider=provider, dashscope_api_key="test-key"),
        logging.getLogger("test"),
        tmp_path,
    )

    assert isinstance(engine, engine_type)
    assert identity["provider"] == provider


def test_tts_factory_rejects_unknown_provider(tmp_path):
    with pytest.raises(ValueError, match="Unsupported TTS_PROVIDER"):
        create_tts_engine(
            Settings(tts_provider="typo"),
            logging.getLogger("test"),
            tmp_path,
        )
