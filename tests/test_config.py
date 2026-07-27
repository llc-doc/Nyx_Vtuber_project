from ai_vtuber.config import Settings


def test_unconfigured_local_defaults_keep_existing_runtime_features(monkeypatch):
    monkeypatch.delenv("MEMORY_AUTO_MAINTAIN", raising=False)
    monkeypatch.delenv("SINGING_ENABLED", raising=False)

    settings = Settings.from_env()

    assert settings.memory_auto_maintain is True
    assert settings.singing_enabled is True
