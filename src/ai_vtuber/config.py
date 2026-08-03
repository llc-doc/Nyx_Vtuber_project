"""Small .env loader with no third-party dependency."""

from dataclasses import dataclass
from pathlib import Path
import os
import json

from .viewer_welcome import (
    DEFAULT_WELCOME_TEMPLATES,
    parse_welcome_templates_json,
)


def load_env(path: str | Path = ".env") -> None:
    """Load simple KEY=VALUE pairs without overwriting existing env vars."""
    env_path = Path(path)
    if not env_path.exists():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key, value = key.strip(), value.strip()
        if value[:1] in {"'", '"'} and value[-1:] == value[:1]:
            value = value[1:-1]
        os.environ.setdefault(key, value)


def load_vts_model_settings(directory: str | Path, model_name: str) -> dict:
    """Load optional per-model VTS settings without exposing secrets."""
    root = Path(directory)
    candidates = [root / f"{model_name}.json", root / f"{model_name.lower()}.json"]
    for path in candidates:
        if not path.exists():
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, json.JSONDecodeError):
            return {}
    return {}


@dataclass(frozen=True)
class Settings:
    chat_input_provider: str = "terminal"
    bilibili_room_id: int = 0
    bilibili_sessdata: str = ""
    bilibili_config_path: Path = Path("data/platforms/bilibili.json")
    bilibili_welcome_enabled: bool = True
    bilibili_welcome_batch_seconds: float = 3.0
    bilibili_welcome_max_per_minute: int = 4
    bilibili_welcome_templates: tuple[str, ...] = DEFAULT_WELCOME_TEMPLATES
    llm_provider: str = "simulated"
    ark_api_key: str = ""
    ark_base_url: str = "https://ark.cn-beijing.volces.com/api/v3"
    ark_model: str = "doubao-seed-2-0-lite-260428"
    ark_thinking: str = "disabled"
    ark_prefix_cache_max_seconds: int = 43200
    tts_provider: str = "simulated"
    dashscope_api_key: str = ""
    dashscope_model: str = "cosyvoice-v3-flash"
    dashscope_voice: str = "longfeifei_v3"
    dashscope_websocket_url: str = "wss://dashscope.aliyuncs.com/api-ws/v1/inference"
    audio_output_device: str = ""
    vts_provider: str = "simulated"
    vts_model_dir: Path = Path("data/vts_models/current")
    vts_model_hint: str = "YourModel"
    vts_model_settings_dir: Path = Path("data/vts_models")
    output_dir: Path = Path("output")
    log_level: str = "INFO"
    openai_api_key: str = ""
    elevenlabs_api_key: str = ""
    elevenlabs_voice_id: str = "JBFqnCBsd6RMkjVDRZzb"
    elevenlabs_model_id: str = "eleven_multilingual_v2"
    memory_db: Path = Path("data/memory.sqlite3")
    memory_llm_api_key: str = ""
    memory_llm_base_url: str = "https://ark.cn-beijing.volces.com/api/v3"
    memory_llm_model: str = "doubao-seed-2-0-mini-260428"
    memory_llm_thinking: str = "disabled"
    memory_llm_max_output_tokens: int = 512
    memory_llm_max_messages: int = 100
    memory_llm_max_input_chars: int = 48000
    memory_llm_min_confidence: float = 0.7
    memory_auto_maintain: bool = True
    memory_recent_dialogue_turns: int = 2
    memory_recall_limit: int = 5
    local_tts_model_dir: Path = Path("models/kokoro-v1.1-zh")
    local_tts_model_file: str = "kokoro-v1.1-zh.onnx"
    local_tts_voice: str = "zf_001"
    cosyvoice_model_dir: Path = Path("pretrained_models/Fun-CosyVoice3-0.5B")
    cosyvoice_prompt_wav: Path = Path(".deps/CosyVoice/asset/zero_shot_prompt.wav")
    cosyvoice_prompt_text: str = "You are a helpful assistant.<|endofprompt|>希望你以后能够做的比我还好呦。"
    cosyvoice_instruct: str = "请用自然、亲切、略带活泼语气说话。"
    cosyvoice_fp16: bool = True
    tts_service_host: str = "127.0.0.1"
    tts_service_port: int = 8765
    idle_timeout_seconds: float = 5.0
    idle_interval_seconds: float = 8.0
    idle_actions: tuple[str, ...] = ()
    nyx_autonomy_enabled: bool = False
    nyx_autonomy_idle_after_seconds: float = 20.0
    nyx_autonomy_min_interval_seconds: float = 45.0
    nyx_autonomy_max_turns_per_hour: int = 12
    nyx_autonomy_max_consecutive_turns: int = 2
    singing_enabled: bool = True
    singing_config_path: Path = Path("data/singing/config.json")
    tts_output_volume: float = 1.0
    song_output_volume: float = 1.0
    ui_control_port: int = 0
    motion_deck_enabled: bool = False
    motion_deck_runtime_file: Path | None = None
    motion_deck_base_url: str = ""
    motion_deck_token: str = ""

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            chat_input_provider=os.getenv("CHAT_INPUT_PROVIDER", "terminal").lower(),
            bilibili_room_id=int(os.getenv("BILIBILI_ROOM_ID", "0")),
            bilibili_sessdata=os.getenv("BILIBILI_SESSDATA", ""),
            bilibili_config_path=Path(os.getenv("BILIBILI_CONFIG_PATH", "data/platforms/bilibili.json")),
            bilibili_welcome_enabled=os.getenv(
                "BILIBILI_WELCOME_ENABLED", "1",
            ).strip().lower() not in {"0", "false", "no", "off"},
            bilibili_welcome_batch_seconds=max(
                0.2,
                min(
                    15.0,
                    float(os.getenv("BILIBILI_WELCOME_BATCH_SECONDS", "3")),
                ),
            ),
            bilibili_welcome_max_per_minute=max(
                1,
                min(
                    20,
                    int(os.getenv("BILIBILI_WELCOME_MAX_PER_MINUTE", "4")),
                ),
            ),
            bilibili_welcome_templates=parse_welcome_templates_json(
                os.getenv("BILIBILI_WELCOME_TEMPLATES_JSON", ""),
            ),
            llm_provider=os.getenv("LLM_PROVIDER", "simulated"),
            ark_api_key=os.getenv("ARK_API_KEY", ""),
            ark_base_url=os.getenv("ARK_BASE_URL", "https://ark.cn-beijing.volces.com/api/v3"),
            ark_model=os.getenv("ARK_MODEL", "doubao-seed-2-0-lite-260428"),
            ark_thinking=os.getenv("ARK_THINKING", "disabled"),
            ark_prefix_cache_max_seconds=max(
                3600,
                min(
                    604800,
                    int(os.getenv("ARK_PREFIX_CACHE_MAX_SECONDS", "43200")),
                ),
            ),
            tts_provider=os.getenv("TTS_PROVIDER", "simulated"),
            dashscope_api_key=os.getenv("DASHSCOPE_API_KEY", ""),
            dashscope_model=os.getenv("ALIYUN_COSYVOICE_MODEL", "cosyvoice-v3.5-flash"),
            dashscope_voice=os.getenv("ALIYUN_COSYVOICE_VOICE", "longfeifei_v3"),
            dashscope_websocket_url=os.getenv(
                "ALIYUN_DASHSCOPE_WS_URL",
                "wss://dashscope.aliyuncs.com/api-ws/v1/inference",
            ),
            audio_output_device=os.getenv("AUDIO_OUTPUT_DEVICE", ""),
            vts_provider=os.getenv("VTS_PROVIDER", "simulated"),
            vts_model_dir=Path(
                os.getenv("VTS_MODEL_DIR", "data/vts_models/current")
            ),
            vts_model_hint=os.getenv("VTS_MODEL_HINT", "YourModel"),
            vts_model_settings_dir=Path(os.getenv("VTS_MODEL_SETTINGS_DIR", "data/vts_models")),
            output_dir=Path(os.getenv("OUTPUT_DIR", "output")),
            log_level=os.getenv("LOG_LEVEL", "INFO"),
            openai_api_key=os.getenv("OPENAI_API_KEY", ""),
            elevenlabs_api_key=os.getenv("ELEVENLABS_API_KEY", ""),
            elevenlabs_voice_id=os.getenv("ELEVENLABS_VOICE_ID", "JBFqnCBsd6RMkjVDRZzb"),
            elevenlabs_model_id=os.getenv("ELEVENLABS_MODEL_ID", "eleven_multilingual_v2"),
            memory_db=Path(os.getenv("MEMORY_DB", "data/memory.sqlite3")),
            memory_llm_api_key=os.getenv("MEMORY_LLM_API_KEY", "") or os.getenv("ARK_API_KEY", ""),
            memory_llm_base_url=(
                os.getenv("MEMORY_LLM_BASE_URL", "").strip()
                or os.getenv(
                    "ARK_BASE_URL",
                    "https://ark.cn-beijing.volces.com/api/v3",
                )
            ),
            memory_llm_model=os.getenv(
                "MEMORY_LLM_MODEL", "doubao-seed-2-0-mini-260428"
            ),
            memory_llm_thinking=os.getenv("MEMORY_LLM_THINKING", "disabled"),
            memory_llm_max_output_tokens=int(os.getenv("MEMORY_LLM_MAX_OUTPUT_TOKENS", "512")),
            memory_llm_max_messages=int(os.getenv("MEMORY_LLM_MAX_MESSAGES", "100")),
            memory_llm_max_input_chars=int(os.getenv("MEMORY_LLM_MAX_INPUT_CHARS", "48000")),
            memory_llm_min_confidence=max(
                0.0, min(1.0, float(os.getenv("MEMORY_LLM_MIN_CONFIDENCE", "0.7")))
            ),
            memory_auto_maintain=os.getenv("MEMORY_AUTO_MAINTAIN", "1").lower()
            not in {"0", "false", "no"},
            memory_recent_dialogue_turns=max(
                2,
                min(
                    10,
                    int(os.getenv("MEMORY_RECENT_DIALOGUE_TURNS", "2")),
                ),
            ),
            memory_recall_limit=max(0, int(os.getenv("MEMORY_RECALL_LIMIT", "5"))),
            local_tts_model_dir=Path(os.getenv("LOCAL_TTS_MODEL_DIR", "models/kokoro-v1.1-zh")),
            local_tts_model_file=os.getenv("LOCAL_TTS_MODEL_FILE", "kokoro-v1.1-zh.onnx"),
            local_tts_voice=os.getenv("LOCAL_TTS_VOICE", "zf_001"),
            cosyvoice_model_dir=Path(os.getenv("COSYVOICE_MODEL_DIR", "pretrained_models/Fun-CosyVoice3-0.5B")),
            cosyvoice_prompt_wav=Path(os.getenv("COSYVOICE_PROMPT_WAV", ".deps/CosyVoice/asset/zero_shot_prompt.wav")),
            cosyvoice_prompt_text=os.getenv("COSYVOICE_PROMPT_TEXT", "You are a helpful assistant.<|endofprompt|>希望你以后能够做的比我还好呦。"),
            cosyvoice_instruct=os.getenv("COSYVOICE_INSTRUCT", "请用自然、亲切、略带活泼语气说话。"),
            cosyvoice_fp16=os.getenv("COSYVOICE_FP16", "1").lower() not in {"0", "false", "no"},
            tts_service_host=os.getenv("TTS_SERVICE_HOST", "127.0.0.1"),
            tts_service_port=int(os.getenv("TTS_SERVICE_PORT", "8765")),
            idle_timeout_seconds=float(os.getenv("IDLE_TIMEOUT_SECONDS", "5")),
            idle_interval_seconds=float(os.getenv("IDLE_INTERVAL_SECONDS", "8")),
            idle_actions=tuple(
                item.strip() for item in os.getenv("IDLE_ACTIONS", "").split(",") if item.strip()
            ),
            nyx_autonomy_enabled=os.getenv(
                "NYX_AUTONOMY_ENABLED", "0",
            ).strip().lower() in {"1", "true", "yes", "on"},
            nyx_autonomy_idle_after_seconds=max(
                3.0, float(os.getenv("NYX_AUTONOMY_IDLE_AFTER_SECONDS", "20")),
            ),
            nyx_autonomy_min_interval_seconds=max(
                5.0, float(os.getenv("NYX_AUTONOMY_MIN_INTERVAL_SECONDS", "45")),
            ),
            nyx_autonomy_max_turns_per_hour=max(
                1, int(os.getenv("NYX_AUTONOMY_MAX_TURNS_PER_HOUR", "12")),
            ),
            nyx_autonomy_max_consecutive_turns=max(
                1, int(os.getenv("NYX_AUTONOMY_MAX_CONSECUTIVE_TURNS", "2")),
            ),
            singing_enabled=os.getenv("SINGING_ENABLED", "1").lower() not in {"0", "false", "no"},
            singing_config_path=Path(os.getenv("SINGING_CONFIG_PATH", "data/singing/config.json")),
            tts_output_volume=max(0.0, min(1.0, float(os.getenv("TTS_OUTPUT_VOLUME", "1")))),
            song_output_volume=max(0.0, min(1.0, float(os.getenv("SONG_OUTPUT_VOLUME", "1")))),
            ui_control_port=int(os.getenv("UI_CONTROL_PORT", "0")),
            motion_deck_enabled=os.getenv("MOTION_DECK_ENABLED", "0").strip().lower()
            in {"1", "true", "yes", "on"},
            motion_deck_runtime_file=(
                Path(os.environ["MOTION_DECK_RUNTIME_FILE"])
                if os.getenv("MOTION_DECK_RUNTIME_FILE", "").strip()
                else None
            ),
            motion_deck_base_url=os.getenv("MOTION_DECK_BASE_URL", "").strip(),
            motion_deck_token=os.getenv("MOTION_DECK_TOKEN", "").strip(),
        )
