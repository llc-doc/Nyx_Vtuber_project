"""Create and verify a DashScope CosyVoice cloned voice.

Set AUDIO_URL to a public HTTPS URL of the reference audio before running.
The script never prints the API key.
"""

from pathlib import Path
import os
import sys
import time

import dashscope
from dashscope.audio.tts_v2 import SpeechSynthesizer, VoiceEnrollmentService

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from ai_vtuber.config import load_env

load_env(ROOT / ".env")

dashscope.base_websocket_api_url = "wss://dashscope.aliyuncs.com/api-ws/v1/inference"
dashscope.base_http_api_url = "https://dashscope.aliyuncs.com/api/v1"
dashscope.api_key = os.getenv("DASHSCOPE_API_KEY")
if not dashscope.api_key:
    raise ValueError("DASHSCOPE_API_KEY is not configured in .env")

TARGET_MODEL = os.getenv("ALIYUN_COSYVOICE_MODEL", "cosyvoice-v3.5-flash")
VOICE_PREFIX = os.getenv("ALIYUN_VOICE_PREFIX", "nyx")
AUDIO_URL = os.getenv("ALIYUN_VOICE_AUDIO_URL", "").strip()
if not AUDIO_URL:
    raise ValueError("Set ALIYUN_VOICE_AUDIO_URL to a public HTTPS reference audio URL")

print("--- Step 1: Creating voice enrollment ---")
service = VoiceEnrollmentService()
voice_id = service.create_voice(
    target_model=TARGET_MODEL,
    prefix=VOICE_PREFIX,
    url=AUDIO_URL,
)
print("Voice enrollment submitted.")
print("Generated Voice ID:", voice_id)

print("--- Step 2: Polling voice status ---")
for attempt in range(30):
    voice_info = service.query_voice(voice_id=voice_id)
    status = str(voice_info.get("status", "UNKNOWN"))
    print(f"Attempt {attempt + 1}/30: {status}")
    if status == "OK":
        break
    if status in {"UNDEPLOYED", "FAILED"}:
        raise RuntimeError(f"Voice enrollment failed: {voice_info}")
    time.sleep(10)
else:
    raise TimeoutError("Voice enrollment timed out")

print("--- Step 3: Testing cloned voice ---")
synthesizer = SpeechSynthesizer(model=TARGET_MODEL, voice=voice_id)
audio_data = synthesizer.call("你好，我是夜汐 Nyx，很高兴认识你。")
output_file = ROOT / "output" / "replies" / "aliyun_cloned_voice_test.mp3"
output_file.parent.mkdir(parents=True, exist_ok=True)
output_file.write_bytes(audio_data)
print("Audio saved to:", output_file)
print("Voice ID to put in .env:", voice_id)
