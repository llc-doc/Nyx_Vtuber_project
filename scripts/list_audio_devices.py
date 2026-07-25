"""List audio devices visible to the local TTS audio router."""

from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
for dep_dir in (ROOT / ".tts_deps", ROOT / ".deps"):
    if dep_dir.exists():
        sys.path.insert(0, str(dep_dir))

try:
    import sounddevice as sd
except ImportError as exc:
    raise SystemExit(
        "未找到 sounddevice。请运行：python -m pip install --target .tts_deps sounddevice soundfile"
    ) from exc

print("可用音频设备（把需要的设备 Index 或 Name 填入 .env 的 AUDIO_OUTPUT_DEVICE）：")
for index, device in enumerate(sd.query_devices()):
    direction = f"输入={device['max_input_channels']} 输出={device['max_output_channels']}"
    print(f"[{index}] {device['name']} ({direction})")
