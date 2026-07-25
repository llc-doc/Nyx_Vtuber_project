"""Persistent local CosyVoice service.

Start this once and keep it running. Other scripts use RemoteTTSEngine and
only send text/style requests over localhost.
"""

import asyncio
import json
import os
from pathlib import Path
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("HF_HOME", str(ROOT / ".cache" / "huggingface"))
sys.path.insert(0, str(ROOT / "src"))
for dep_dir in (ROOT / ".deps", ROOT / ".tts_deps"):
    if dep_dir.exists():
        sys.path.append(str(dep_dir))

from ai_vtuber.config import Settings, load_env
from ai_vtuber.logging import setup_logging
from ai_vtuber.tts_engine import LocalCosyVoiceTTSEngine


async def main() -> None:
    load_env(ROOT / ".env")
    settings = Settings.from_env()
    logger = setup_logging(settings.log_level)
    engine = LocalCosyVoiceTTSEngine(
        settings.cosyvoice_model_dir, settings.cosyvoice_prompt_wav,
        settings.cosyvoice_prompt_text, settings.cosyvoice_instruct,
        settings.cosyvoice_fp16, repo_dir=ROOT / ".deps" / "CosyVoice",
    )
    logger.info("TTS service loading model=%s", settings.cosyvoice_model_dir)
    warmup_start = time.perf_counter()
    await engine.warmup()
    logger.info("TTS service ready warmup_ms=%.1f endpoint=%s:%s",
                (time.perf_counter() - warmup_start) * 1000,
                settings.tts_service_host, settings.tts_service_port)
    synth_lock = asyncio.Lock()

    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            raw = await reader.readline()
            request = json.loads(raw.decode("utf-8"))
            if request.get("op") == "health":
                response = {"ok": True, "ready": True}
            elif request.get("op") == "synthesize":
                text = str(request.get("text", "")).strip()
                output_path = Path(str(request.get("output_path", ""))).resolve()
                if not text or not str(output_path):
                    raise ValueError("text and output_path are required")
                async with synth_lock:
                    engine.set_style(str(request.get("style", "")))
                    start = time.perf_counter()
                    await engine.synthesize(text, output_path)
                    elapsed_ms = (time.perf_counter() - start) * 1000
                logger.info("TTS service generated ms=%.1f path=%s", elapsed_ms, output_path)
                response = {"ok": True, "path": str(output_path), "elapsed_ms": elapsed_ms}
            elif request.get("op") == "stream":
                text = str(request.get("text", "")).strip()
                if not text:
                    raise ValueError("text is required")
                async with synth_lock:
                    engine.set_style(str(request.get("style", "")))
                    writer.write(json.dumps({
                        "ok": True, "sample_rate": 24_000,
                    }).encode("utf-8") + b"\n")
                    await writer.drain()
                    start = time.perf_counter()
                    first_chunk_ms = None
                    stream_path = Path(tempfile.gettempdir()) / "ai_vtuber_tts_service_stream.wav"
                    try:
                        async for chunk in engine.stream(text, stream_path):
                            if first_chunk_ms is None:
                                first_chunk_ms = (time.perf_counter() - start) * 1000
                                logger.info("TTS service first_chunk_ms=%.1f", first_chunk_ms)
                            writer.write(len(chunk.pcm16).to_bytes(4, "big") + chunk.pcm16)
                            await writer.drain()
                    finally:
                        stream_path.unlink(missing_ok=True)
                    writer.write((0).to_bytes(4, "big"))
                    await writer.drain()
                    logger.info("TTS service stream complete ms=%.1f", (time.perf_counter() - start) * 1000)
                return
            else:
                raise ValueError("unknown operation")
        except Exception as exc:
            logger.exception("TTS service request failed")
            response = {"ok": False, "error": str(exc)}
        writer.write(json.dumps(response, ensure_ascii=False).encode("utf-8") + b"\n")
        await writer.drain()
        writer.close()
        await writer.wait_closed()

    server = await asyncio.start_server(handle, settings.tts_service_host, settings.tts_service_port)
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
