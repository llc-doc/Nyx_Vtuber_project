"""TTS interface and a dependency-free WAV synthesizer."""

from abc import ABC, abstractmethod
from pathlib import Path
import math
import struct
import asyncio
import json
import urllib.request
import wave
import os
import re
import logging
import queue
import threading
import time
from dataclasses import dataclass
from typing import AsyncIterator
from .action_markers import ActionMarker, SpeechSegment


@dataclass(frozen=True)
class TTSStreamChunk:
    pcm16: bytes
    sample_rate: int
    markers: tuple[ActionMarker, ...] = ()


class TTSEngine(ABC):
    async def warmup(self) -> None:
        """Prepare optional provider resources before the first live turn."""
        return None

    def set_style(self, style: str = "") -> None:
        """Set optional per-turn delivery guidance before synthesis."""
        return None

    @abstractmethod
    async def synthesize(self, text: str, output_path: Path) -> Path:
        """Synthesize text and return the generated audio path."""

    async def stream(self, text: str, output_path: Path) -> AsyncIterator[TTSStreamChunk]:
        """Stream audio chunks; default fallback emits a completed WAV once."""
        await self.synthesize(text, output_path)
        with wave.open(str(output_path), "rb") as audio:
            sample_rate = audio.getframerate()
            pcm = audio.readframes(audio.getnframes())
        yield TTSStreamChunk(pcm, sample_rate)

    async def stream_segments(
        self, segments: AsyncIterator[SpeechSegment], output_path: Path,
    ) -> AsyncIterator[TTSStreamChunk]:
        """Stream several text segments through one logical TTS turn.

        Engines with a bidirectional API override this to append segments
        without opening a new synthesis request. The fallback keeps the same
        public contract for simpler engines.
        """
        text_parts: list[str] = []
        markers: list[ActionMarker] = []
        async for segment in segments:
            text_parts.append(segment.text)
            markers.extend(segment.markers)
        async for chunk in self.stream("".join(text_parts), output_path):
            if markers:
                chunk = TTSStreamChunk(chunk.pcm16, chunk.sample_rate, tuple(markers))
                markers.clear()
            yield chunk


class RemoteTTSEngine(TTSEngine):
    """Client for the persistent local TTS service."""

    def __init__(self, host: str = "127.0.0.1", port: int = 8765):
        self.host = host
        self.port = port
        self._style = ""

    def set_style(self, style: str = "") -> None:
        self._style = str(style or "").strip()[:100]

    async def warmup(self, text: str = "") -> None:
        reader, writer = await asyncio.open_connection(self.host, self.port)
        try:
            writer.write(b'{"op":"health"}\n')
            await writer.drain()
            response = json.loads((await reader.readline()).decode("utf-8"))
            if not response.get("ok"):
                raise RuntimeError(response.get("error", "TTS service is not ready"))
        finally:
            writer.close()
            await writer.wait_closed()

    async def synthesize(self, text: str, output_path: Path) -> Path:
        reader, writer = await asyncio.open_connection(self.host, self.port)
        try:
            request = json.dumps({
                "op": "synthesize",
                "text": text,
                "style": self._style,
                "output_path": str(output_path.resolve()),
            }, ensure_ascii=False).encode("utf-8") + b"\n"
            writer.write(request)
            await writer.drain()
            response = json.loads((await reader.readline()).decode("utf-8"))
            if not response.get("ok"):
                raise RuntimeError(response.get("error", "TTS service synthesis failed"))
            return Path(response["path"])
        finally:
            writer.close()
            await writer.wait_closed()

    async def stream(self, text: str, output_path: Path) -> AsyncIterator[TTSStreamChunk]:
        reader, writer = await asyncio.open_connection(self.host, self.port)
        chunks: list[bytes] = []
        sample_rate = 24_000
        try:
            request = json.dumps({
                "op": "stream",
                "text": text,
                "style": self._style,
            }, ensure_ascii=False).encode("utf-8") + b"\n"
            writer.write(request)
            await writer.drain()
            header = json.loads((await reader.readline()).decode("utf-8"))
            if not header.get("ok"):
                raise RuntimeError(header.get("error", "TTS stream failed"))
            sample_rate = int(header.get("sample_rate", sample_rate))
            while True:
                size_raw = await reader.readexactly(4)
                size = struct.unpack(">I", size_raw)[0]
                if size == 0:
                    break
                pcm = await reader.readexactly(size)
                chunks.append(pcm)
                yield TTSStreamChunk(pcm, sample_rate)
        finally:
            writer.close()
            await writer.wait_closed()
        output_path.parent.mkdir(parents=True, exist_ok=True)
        with wave.open(str(output_path), "wb") as audio:
            audio.setnchannels(1)
            audio.setsampwidth(2)
            audio.setframerate(sample_rate)
            audio.writeframes(b"".join(chunks))

class AliyunDashScopeTTSEngine(TTSEngine):
    """Persistent DashScope CosyVoice bidirectional streaming client."""

    def __init__(
        self, api_key: str, model: str, voice: str,
        websocket_url: str = "wss://dashscope.aliyuncs.com/api-ws/v1/inference",
        logger: logging.Logger | None = None,
    ):
        if not api_key:
            raise ValueError("DASHSCOPE_API_KEY is not configured")
        self.api_key = api_key
        self.model = model
        self.voice = voice
        self.websocket_url = websocket_url
        self.logger = logger or logging.getLogger("ai_vtuber")
        self._style = ""
        self._synthesizer = None
        self._events: queue.Queue[tuple[str, object]] = queue.Queue()
        self._session_lock = asyncio.Lock()

    def set_style(self, style: str = "") -> None:
        self._style = str(style or "").strip()[:100]

    def _instruction_for_model(self) -> str | None:
        """Return only an instruction format accepted by the selected model."""
        model = self.model.casefold()
        if model.startswith("cosyvoice-v3-flash") and not model.startswith("cosyvoice-v3.5"):
            return None
        return self._style or None

    async def warmup(self, text: str = "") -> None:
        async with self._session_lock:
            self._ensure_synthesizer()
            # Force the first websocket handshake during startup. Audio is
            # consumed and discarded so the first real turn is not cold.
            await asyncio.to_thread(self._send_complete, "你好。")
            events = self._drain_events()
            errors = [value for kind, value in events if kind == "error"]
            if errors:
                raise errors[0]
            self.logger.info("DashScope TTS persistent connection warmed up")

    async def synthesize(self, text: str, output_path: Path) -> Path:
        chunks = []
        async for chunk in self.stream(text, output_path):
            chunks.append(chunk.pcm16)
        return output_path

    async def stream(self, text: str, output_path: Path) -> AsyncIterator[TTSStreamChunk]:
        chunks: list[bytes] = []
        sample_rate = 22_050
        started_at = time.perf_counter()
        first_chunk_logged = False
        async with self._session_lock:
            self._ensure_synthesizer()
            self._prepare_connection_for_turn()
            self._drain_events()
            keepalive = asyncio.create_task(self._keepalive_loop())
            worker = asyncio.create_task(asyncio.to_thread(self._send_complete, text))
            try:
                while True:
                    kind, value = await asyncio.to_thread(self._events.get)
                    if kind == "data":
                        pcm, markers = value
                        chunks.append(pcm)
                        if not first_chunk_logged:
                            first_chunk_logged = True
                            self.logger.info(
                                "DashScope TTS first_chunk_ms=%.1f",
                                (time.perf_counter() - started_at) * 1000,
                            )
                        yield TTSStreamChunk(pcm, sample_rate, markers)
                    elif kind == "error":
                        raise value
                    elif kind == "complete":
                        break
                await worker
            finally:
                if not worker.done():
                    worker.cancel()
                keepalive.cancel()
                try:
                    await keepalive
                except asyncio.CancelledError:
                    pass
        output_path.parent.mkdir(parents=True, exist_ok=True)
        with wave.open(str(output_path), "wb") as audio:
            audio.setnchannels(1)
            audio.setsampwidth(2)
            audio.setframerate(sample_rate)
            audio.writeframes(b"".join(chunks))

    async def stream_segments(
        self, segments: AsyncIterator[SpeechSegment], output_path: Path,
    ) -> AsyncIterator[TTSStreamChunk]:
        """Append LLM segments to one persistent bidirectional TTS task."""
        chunks: list[bytes] = []
        sample_rate = 22_050
        started_at = time.perf_counter()
        first_chunk_logged = False
        segment_queue: queue.Queue[SpeechSegment | None] = queue.Queue()
        stop_requested = threading.Event()
        provider_complete_received = False

        async def feed_segments() -> None:
            try:
                async for segment in segments:
                    if segment.text.strip():
                        segment_queue.put(segment)
            except asyncio.CancelledError:
                raise
            except BaseException as exc:
                self._events.put(("error", exc))
            finally:
                segment_queue.put(None)

        async with self._session_lock:
            self._ensure_synthesizer()
            self._prepare_connection_for_turn()
            self._drain_events()
            keepalive = asyncio.create_task(self._keepalive_loop())
            feeder = asyncio.create_task(feed_segments())
            worker = asyncio.create_task(
                asyncio.to_thread(self._send_segments, segment_queue, stop_requested)
            )
            pending_markers: list[ActionMarker] = []
            try:
                while True:
                    kind, value = await asyncio.to_thread(self._events.get)
                    if kind == "markers":
                        pending_markers.extend(value)
                    elif kind == "data":
                        pcm, _ = value
                        chunks.append(pcm)
                        if not first_chunk_logged:
                            first_chunk_logged = True
                            self.logger.info(
                                "DashScope TTS first_chunk_ms=%.1f",
                                (time.perf_counter() - started_at) * 1000,
                            )
                        markers = tuple(pending_markers)
                        pending_markers.clear()
                        yield TTSStreamChunk(pcm, sample_rate, markers)
                    elif kind == "error":
                        raise value
                    elif kind == "complete":
                        provider_complete_received = True
                        break
                await worker
                await feeder
            finally:
                stop_requested.set()
                # Release a worker waiting for the next sentence. The worker
                # owns the SDK task and cancels it before this turn releases
                # the shared connection, preventing late PCM from leaking into
                # the following audience reply.
                segment_queue.put(None)
                if not feeder.done():
                    feeder.cancel()
                keepalive.cancel()
                if not provider_complete_received and not worker.done():
                    await asyncio.to_thread(self._cancel_current_stream)
                for task in (feeder, keepalive):
                    try:
                        await task
                    except asyncio.CancelledError:
                        pass
                if not worker.done():
                    await asyncio.shield(worker)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        with wave.open(str(output_path), "wb") as audio:
            audio.setnchannels(1)
            audio.setsampwidth(2)
            audio.setframerate(sample_rate)
            audio.writeframes(b"".join(chunks))

    def _ensure_synthesizer(self) -> None:
        if self._synthesizer is not None:
            return
        import dashscope
        from dashscope.audio.tts_v2 import AudioFormat, ResultCallback, SpeechSynthesizer

        dashscope.api_key = self.api_key
        dashscope.base_websocket_api_url = self.websocket_url
        owner = self

        class Callback(ResultCallback):
            def on_data(self, data: bytes) -> None:
                owner._events.put(("data", (data, ())))

            def on_event(self, message: str) -> None:
                return None

            def on_complete(self) -> None:
                owner._events.put(("complete", None))

            def on_error(self, message: str) -> None:
                owner._events.put(("error", RuntimeError(str(message))))

            def on_close(self) -> None:
                return None

        self._synthesizer = SpeechSynthesizer(
            model=self.model,
            voice=self.voice,
            format=AudioFormat.PCM_22050HZ_MONO_16BIT,
            callback=Callback(),
        )
        # DashScope SDK 1.26.x defaults to closing the WebSocket after every
        # streaming_complete(). Keep it open so later turns reuse the same
        # connection. The SDK currently exposes no public setter for this.
        self._synthesizer._close_ws_after_use = False

    def _send_complete(self, text: str) -> None:
        try:
            self._prepare_task()
            # CosyVoice uses the instruction field to control emotion and
            # speaking style. Apply it before the first text of each turn.
            if self._synthesizer is not None and hasattr(self._synthesizer, "request"):
                self._synthesizer.request.instruction = self._instruction_for_model()
            self._synthesizer.streaming_call(text)
            self._synthesizer.streaming_complete()
        except BaseException as exc:
            self._events.put(("error", exc))

    def _cancel_current_stream(self) -> None:
        """Stop server synthesis before releasing the shared turn connection."""
        synthesizer = self._synthesizer
        if synthesizer is None or not getattr(synthesizer, "_is_started", True):
            return
        try:
            synthesizer.streaming_cancel(complete_timeout_millis=1500)
        except Exception as exc:
            self.logger.warning("DashScope TTS cancellation did not finish cleanly: %s", exc)

    def _send_segments(
        self,
        segment_queue: queue.Queue[SpeechSegment | None],
        stop_requested: threading.Event | None = None,
    ) -> None:
        stop_requested = stop_requested or threading.Event()
        try:
            self._prepare_task()
            if self._synthesizer is not None and hasattr(self._synthesizer, "request"):
                self._synthesizer.request.instruction = self._instruction_for_model()
            while True:
                segment = segment_queue.get()
                if segment is None or stop_requested.is_set():
                    break
                self._events.put(("markers", segment.markers))
                self._synthesizer.streaming_call(segment.text)
            if stop_requested.is_set():
                self._synthesizer.streaming_cancel(complete_timeout_millis=1500)
            else:
                self._synthesizer.streaming_complete()
        except BaseException as exc:
            if not stop_requested.is_set():
                self._events.put(("error", exc))

    def _prepare_connection_for_turn(self) -> None:
        """Reuse a live socket; allow the SDK to reconnect only between turns."""
        if self._synthesizer is None:
            return
        ws = getattr(self._synthesizer, "ws", None)
        sock = getattr(ws, "sock", None) if ws is not None else None
        if ws is not None and not (sock and getattr(sock, "connected", False)):
            self.logger.warning("DashScope TTS socket closed between turns; opening a fresh session")
            # The SDK reconnects when ws is None. This happens before a new
            # answer starts, never by replaying the current answer.
            self._synthesizer.ws = None
            self._synthesizer._is_first = True

    def _ping_connection_sync(self) -> None:
        if self._synthesizer is None:
            return
        ws = getattr(self._synthesizer, "ws", None)
        sock = getattr(ws, "sock", None) if ws is not None else None
        if sock and getattr(sock, "connected", False):
            sock.ping()

    async def _keepalive_loop(self) -> None:
        """Keep the SDK's underlying websocket active while LLM text arrives."""
        try:
            while True:
                await asyncio.sleep(10.0)
                try:
                    await asyncio.to_thread(self._ping_connection_sync)
                except Exception:
                    self.logger.warning("DashScope TTS keepalive ping failed", exc_info=True)
        except asyncio.CancelledError:
            raise

    def _prepare_task(self) -> None:
        # After streaming_complete(), this SDK leaves _is_first=False and
        # complete_event set. Reset the per-task flags before starting the
        # next bidirectional streaming turn while retaining the socket.
        self._synthesizer._is_first = True
        self._synthesizer.start_event.clear()
        self._synthesizer.complete_event.clear()

    def _drain_events(self) -> list[tuple[str, object]]:
        events: list[tuple[str, object]] = []
        while True:
            try:
                events.append(self._events.get_nowait())
            except queue.Empty:
                return events


class SimulatedTTSEngine(TTSEngine):
    def __init__(self, sample_rate: int = 16_000):
        self.sample_rate = sample_rate

    async def synthesize(self, text: str, output_path: Path) -> Path:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        duration = max(0.35, min(2.4, 0.045 * len(text)))
        frequency = 440 + (len(text) % 7) * 35
        frames = bytearray()
        for i in range(int(self.sample_rate * duration)):
            sample = int(9000 * math.sin(2 * math.pi * frequency * i / self.sample_rate))
            frames.extend(struct.pack("<h", sample))
        with wave.open(str(output_path), "wb") as audio:
            audio.setnchannels(1)
            audio.setsampwidth(2)
            audio.setframerate(self.sample_rate)
            audio.writeframes(frames)
        return output_path


class ElevenLabsTTSEngine(TTSEngine):
    """ElevenLabs streaming HTTP adapter; keeps audio output file-based."""

    def __init__(
        self,
        api_key: str,
        voice_id: str,
        model_id: str = "eleven_multilingual_v2",
        stability: float = 0.45,
        similarity_boost: float = 0.85,
        style: float = 0.15,
        speed: float = 1.0,
    ):
        self.api_key = api_key
        self.voice_id = voice_id
        self.model_id = model_id
        self.voice_settings = {
            "stability": stability,
            "similarity_boost": similarity_boost,
            "style": style,
            "use_speaker_boost": True,
            "speed": speed,
        }

    async def synthesize(self, text: str, output_path: Path) -> Path:
        return await asyncio.to_thread(self._synthesize_sync, text, output_path)

    def _synthesize_sync(self, text: str, output_path: Path) -> Path:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        url = (
            f"https://api.elevenlabs.io/v1/text-to-speech/{self.voice_id}/stream"
            "?output_format=mp3_44100_128"
        )
        payload = json.dumps(
            {
                "text": text,
                "model_id": self.model_id,
                "voice_settings": self.voice_settings,
            }
        ).encode("utf-8")
        request = urllib.request.Request(
            url,
            data=payload,
            method="POST",
            headers={
                "xi-api-key": self.api_key,
                "Content-Type": "application/json",
                "Accept": "audio/mpeg",
            },
        )
        with (
            urllib.request.urlopen(request, timeout=60) as response,
            output_path.open("wb") as audio,
        ):
            while chunk := response.read(64 * 1024):
                audio.write(chunk)
        return output_path


class LocalKokoroTTSEngine(TTSEngine):
    """Local Chinese Kokoro v1.1-zh ONNX TTS with a reusable loaded model."""

    def __init__(self, model_dir: str | Path, voice: str = "zf_001", speed: float = 1.0,
                 model_file: str = "kokoro-v1.1-zh.onnx"):
        self.model_dir = Path(model_dir)
        self.voice = voice
        self.speed = speed
        self.model_file = model_file
        self._kokoro = None
        self._g2p = None

    def _load(self) -> None:
        if self._kokoro is not None:
            return
        import onnxruntime as ort
        available = ort.get_available_providers()
        if "CUDAExecutionProvider" in available:
            os.environ["ONNX_PROVIDER"] = "CUDAExecutionProvider"
            self.execution_provider = "CUDAExecutionProvider"
        elif "DmlExecutionProvider" in available:
            os.environ["ONNX_PROVIDER"] = "DmlExecutionProvider"
            self.execution_provider = "DmlExecutionProvider"
        else:
            os.environ["ONNX_PROVIDER"] = "CPUExecutionProvider"
            self.execution_provider = "CPUExecutionProvider"
        import onnxruntime as ort
        if os.getenv("ONNX_PROVIDER", "").strip() == "CUDAExecutionProvider":
            try:
                ort.preload_dlls(directory="")
            except Exception:
                # The system PATH may already contain CUDA/cuDNN DLLs.
                pass
        from kokoro_onnx import Kokoro
        from misaki import zh
        root = self.model_dir / "onnx"
        model_path = root / self.model_file
        if not model_path.exists():
            fallback = root / "kokoro-v1.1-zh-int8.onnx"
            if not fallback.exists():
                raise FileNotFoundError(f"Kokoro model not found: {model_path}")
            model_path = fallback
        self._kokoro = Kokoro(
            str(model_path),
            str(root / "voices-v1.1-zh.bin"),
            vocab_config=str(root / "config.json"),
        )
        self._g2p = zh.ZHG2P()

    async def warmup(self, text: str = "你好。") -> None:
        """Load the model and run one short synthesis before live chat."""
        await asyncio.to_thread(self._warmup_sync, text)

    def _warmup_sync(self, text: str) -> None:
        self._load()
        phonemes = self._phonemes(text)
        self._kokoro.create(phonemes, voice=self.voice, speed=self.speed, is_phonemes=True)

    @staticmethod
    def _normalize_for_zh_tts(text: str) -> str:
        """Convert common chat text into input that the Chinese G2P accepts."""
        text = text.translate(str.maketrans("0123456789", "零一二三四五六七八九"))
        return text.strip() or "嗯"

    def _phonemes(self, text: str):
        normalized = self._normalize_for_zh_tts(text)
        try:
            return self._g2p(normalized)
        except ValueError:
            safe = re.sub(r"[^\u4e00-\u9fffA-Za-z，。！？、；：‘’“”《》…,.!?;:'\"()（）\- ]", "", normalized)
            return self._g2p(safe or "嗯")

    async def synthesize(self, text: str, output_path: Path) -> Path:
        return await asyncio.to_thread(self._synthesize_sync, text, output_path)

    def _synthesize_sync(self, text: str, output_path: Path) -> Path:
        import soundfile as sf
        self._load()
        output_path.parent.mkdir(parents=True, exist_ok=True)
        phonemes = self._phonemes(text)
        samples, sample_rate = self._kokoro.create(
            phonemes, voice=self.voice, speed=self.speed, is_phonemes=True
        )
        sf.write(str(output_path), samples, sample_rate, subtype="PCM_16")
        return output_path


class LocalCosyVoiceTTSEngine(TTSEngine):
    """CosyVoice3 zero-shot local TTS adapter.

    The model is loaded once and reused. A short reference WAV supplies the
    speaker identity, while the instruction controls delivery and emotion.
    """

    def __init__(self, model_dir: str | Path, prompt_wav: str | Path,
                 prompt_text: str, instruct: str = "", fp16: bool = True,
                 speed: float = 1.0, repo_dir: str | Path = ".deps/CosyVoice"):
        self.model_dir = Path(model_dir)
        self.prompt_wav = Path(prompt_wav)
        self.prompt_text = prompt_text
        self.instruct = instruct
        self.fp16 = fp16
        self.speed = speed
        self.repo_dir = Path(repo_dir)
        self._model = None
        self._turn_style = ""

    def set_style(self, style: str = "") -> None:
        self._turn_style = str(style or "").strip()[:100]

    def _load(self) -> None:
        if self._model is not None:
            return
        import sys
        repo = self.repo_dir.resolve()
        matcha = repo / "third_party" / "Matcha-TTS"
        for path in (repo, matcha):
            if str(path) not in sys.path:
                sys.path.insert(0, str(path))
        from cosyvoice.cli.cosyvoice import AutoModel
        if not self.model_dir.exists():
            raise FileNotFoundError(f"CosyVoice model not found: {self.model_dir}")
        if not (self.model_dir / "cosyvoice3.yaml").exists():
            raise FileNotFoundError(
                f"CosyVoice model is incomplete: {self.model_dir}; run scripts/download_cosyvoice_models.py"
            )
        if not self.prompt_wav.exists():
            raise FileNotFoundError(f"CosyVoice prompt WAV not found: {self.prompt_wav}")
        self._model = AutoModel(model_dir=str(self.model_dir), fp16=self.fp16)

    async def warmup(self, text: str = "你好，我是夜汐，很高兴和大家聊天。") -> None:
        await asyncio.to_thread(self._warmup_sync, text)

    def _warmup_sync(self, text: str) -> None:
        self._synthesize_sync(text, None)

    async def synthesize(self, text: str, output_path: Path) -> Path:
        return await asyncio.to_thread(self._synthesize_sync, text, output_path)

    async def stream(self, text: str, output_path: Path) -> AsyncIterator[TTSStreamChunk]:
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[TTSStreamChunk | None] = asyncio.Queue()

        def producer() -> None:
            try:
                for chunk in self._stream_sync(text):
                    loop.call_soon_threadsafe(queue.put_nowait, chunk)
            except Exception as exc:
                loop.call_soon_threadsafe(queue.put_nowait, exc)  # type: ignore[arg-type]
            finally:
                loop.call_soon_threadsafe(queue.put_nowait, None)

        task = asyncio.create_task(asyncio.to_thread(producer))
        collected: list[bytes] = []
        sample_rate = 24_000
        try:
            while True:
                item = await queue.get()
                if item is None:
                    break
                if isinstance(item, Exception):
                    raise item
                sample_rate = item.sample_rate
                collected.append(item.pcm16)
                yield item
        finally:
            await task
        output_path.parent.mkdir(parents=True, exist_ok=True)
        with wave.open(str(output_path), "wb") as audio:
            audio.setnchannels(1)
            audio.setsampwidth(2)
            audio.setframerate(sample_rate)
            audio.writeframes(b"".join(collected))

    def _stream_sync(self, text: str):
        import numpy as np
        import torch
        self._load()
        style = self._turn_style or self.instruct
        instruct_prompt = f"You are a helpful assistant.\n{style}<|endofprompt|>"
        for item in self._model.inference_instruct2(
            text, instruct_prompt, str(self.prompt_wav), stream=True, speed=self.speed
        ):
            samples = item["tts_speech"].detach().to(torch.float32).cpu().numpy().squeeze()
            pcm16 = (np.clip(samples, -1.0, 1.0) * 32767.0).astype(np.int16).tobytes()
            yield TTSStreamChunk(pcm16, int(self._model.sample_rate))

    def _synthesize_sync(self, text: str, output_path: Path | None) -> Path | None:
        import soundfile as sf
        import torch
        self._load()
        style = self._turn_style or self.instruct
        # CosyVoice3 expects an instruction prompt followed by the end marker.
        # The English prefix helps it distinguish control text from speech text.
        instruct_prompt = f"You are a helpful assistant.\n{style}<|endofprompt|>"
        chunks = self._model.inference_instruct2(
            text, instruct_prompt, str(self.prompt_wav),
            stream=False, speed=self.speed,
        )
        audio = [item["tts_speech"] for item in chunks]
        if not audio:
            raise RuntimeError("CosyVoice returned no audio")
        samples = torch.cat(audio, dim=1).detach().cpu().numpy().squeeze()
        if output_path is None:
            return None
        output_path.parent.mkdir(parents=True, exist_ok=True)
        sf.write(str(output_path), samples, self._model.sample_rate, subtype="PCM_16")
        return output_path
