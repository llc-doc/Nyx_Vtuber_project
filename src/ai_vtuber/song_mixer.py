"""Final vocal/instrumental mix using MSST's bundled FFmpeg."""

import asyncio
from pathlib import Path


async def mix_song(ffmpeg: Path, vocal: Path, instrumental: Path, output: Path,
                   vocal_volume: float = 1.0, instrumental_volume: float = 0.72,
                   sample_rate: int = 48000) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    filter_graph = (
        f"[0:a]volume={vocal_volume}[v];"
        f"[1:a]volume={instrumental_volume}[i];"
        "[v][i]amix=inputs=2:duration=longest:dropout_transition=0:normalize=0,"
        "alimiter=limit=0.95[out]"
    )
    process = await asyncio.create_subprocess_exec(
        str(ffmpeg), "-y", "-i", str(vocal), "-i", str(instrumental),
        "-filter_complex", filter_graph, "-map", "[out]", "-ar", str(sample_rate),
        "-ac", "2", "-c:a", "pcm_s16le", str(output),
        stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE,
    )
    _, stderr = await process.communicate()
    if process.returncode:
        raise RuntimeError(f"FFmpeg 混音失败：{stderr.decode(errors='replace')[-2000:]}")
