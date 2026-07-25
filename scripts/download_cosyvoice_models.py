"""Download the CosyVoice3 model and text frontend resource."""

from pathlib import Path
from huggingface_hub import snapshot_download

ROOT = Path(__file__).resolve().parents[1]
snapshot_download(
    "FunAudioLLM/Fun-CosyVoice3-0.5B-2512",
    local_dir=str(ROOT / "pretrained_models" / "Fun-CosyVoice3-0.5B"),
)
snapshot_download(
    "FunAudioLLM/CosyVoice-ttsfrd",
    local_dir=str(ROOT / "pretrained_models" / "CosyVoice-ttsfrd"),
)
print("CosyVoice model download complete")
