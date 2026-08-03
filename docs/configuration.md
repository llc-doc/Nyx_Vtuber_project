# Configuration

Nyx Live has one canonical dependency declaration in `pyproject.toml`.
The small `requirements-*.txt` files are compatibility install profiles; the
heavy pinned CosyVoice stack remains separate because it has a narrower Python
and PyTorch compatibility range.

## Install profiles

| Extra | Purpose |
|---|---|
| `ui` | PySide6 and Qt Quick operator console |
| `vts` | VTube Studio control through `pyvts` |
| `aliyun` | Aliyun DashScope CosyVoice |
| `bilibili` | Bilibili live events, QR login, and Brotli compatibility |
| `audio` | PortAudio device selection and local audio files |
| `local-tts` | Kokoro ONNX and GPU runtime |
| `dev` | pytest, coverage, Ruff, build, and headless Qt tests |

Example:

```powershell
python -m pip install -e ".[ui,vts,bilibili,aliyun,audio]"
```

Local CosyVoice additionally uses `environment-cosyvoice.yml`,
`requirements-cosyvoice.txt`, and a separately downloaded CosyVoice
source/model directory. Keep it separate from the Kokoro environment: the
current Kokoro stack requires NumPy 2.x while the pinned CosyVoice runtime
requires NumPy 1.26.4.

```powershell
# Primary cloud/UI/VTS environment
conda env create -f environment.yml

# Separate local CosyVoice environment
conda env create -f environment-cosyvoice.yml
```

## `.env` and `.env.example`

`.env.example` is a public schema with non-secret defaults. Copy it once to
`.env`; the latter is the local configuration and credential store and is
ignored by Git. The control panel can safely update the same `.env` file,
masking stored keys and preserving an existing secret when the input is blank.

The public defaults select `terminal`, `simulated` LLM/TTS/VTS,
`MEMORY_AUTO_MAINTAIN=0`, and `SINGING_ENABLED=0`. This keeps a fresh checkout
free of cloud requests and private asset requirements.

## Provider matrix

| Setting | Supported values | Required data |
|---|---|---|
| `CHAT_INPUT_PROVIDER` | `terminal`, `bilibili` | room ID and session only for Bilibili |
| `LLM_PROVIDER` | `simulated`, `doubao` | Ark key/model for Doubao |
| `TTS_PROVIDER` | `simulated`, `aliyun_dashscope`, `cosyvoice_service`, `cosyvoice`, `kokoro`, `elevenlabs` | provider-specific key or local model |
| `VTS_PROVIDER` | `simulated`, `pyvts` | VTube Studio executable, model, and private profile for `pyvts` |

Unknown provider names are configuration errors. They never silently fall back
to another paid or local backend.

## Important environment groups

| Group | Keys |
|---|---|
| Ark reply | `ARK_API_KEY`, `ARK_BASE_URL`, `ARK_MODEL`, `ARK_THINKING`, `ARK_PREFIX_CACHE_MAX_SECONDS` |
| Aliyun TTS | `DASHSCOPE_API_KEY`, `ALIYUN_COSYVOICE_MODEL`, `ALIYUN_COSYVOICE_VOICE`, `ALIYUN_DASHSCOPE_WS_URL` |
| Bilibili | `BILIBILI_ROOM_ID`, `BILIBILI_SESSDATA`, `BILIBILI_CONFIG_PATH`, `BILIBILI_WELCOME_*` |
| VTS | `VTS_EXECUTABLE`, `VTS_MODEL_DIR`, `VTS_MODEL_HINT`, `VTS_MODEL_SETTINGS_DIR` |
| Motion Deck | `MOTION_DECK_ENABLED`, `MOTION_DECK_RUNTIME_FILE`, `MOTION_DECK_BASE_URL`, `MOTION_DECK_TOKEN` |
| Memory | `MEMORY_DB`, `MEMORY_LLM_*`, `MEMORY_AUTO_MAINTAIN`, `MEMORY_RECENT_DIALOGUE_TURNS`, `MEMORY_RECALL_LIMIT` |
| Audio | `AUDIO_OUTPUT_DEVICE`, `TTS_OUTPUT_VOLUME`, `SONG_OUTPUT_VOLUME`, `ONNX_PROVIDER` |
| Local TTS | `LOCAL_TTS_*`, `COSYVOICE_*`, `TTS_SERVICE_HOST`, `TTS_SERVICE_PORT` |

Every supported key and safe default is listed in
[`.env.example`](../.env.example). `UI_CONTROL_PORT` is runtime-internal and
should not be set manually.

Motion Deck 默认关闭。启用时先启动独立 Motion Deck，再设置
`MOTION_DECK_ENABLED=1` 启动 Nyx；同一 Windows 用户会通过
`%LOCALAPPDATA%\MotionDeck\runtime.json` 自动发现本次启动的回环地址和随机令牌。
高级 URL/token 覆盖只用于受控调试，不能提交到 Git、日志或共享配置。

## Private asset layout

```text
data/
├── memory_<profile>.sqlite3
├── vts_token.txt
├── vts_models/
│   ├── <model>.json
│   └── actions/<model>/*.json
└── singing/
    ├── config.json
    └── voices/*.json
```

These paths are ignored or rejected by the Git safety audit. Start from the
synthetic files under [`examples/`](../examples/) and replace every placeholder
locally. Do not copy real model names, hotkeys, prompts, viewer IDs, or local
absolute paths into a public issue or pull request.
