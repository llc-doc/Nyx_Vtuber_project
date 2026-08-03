"""Audio playback interface and a safe local playback logger."""

from abc import ABC, abstractmethod
from pathlib import Path
from array import array
import asyncio
import logging
import subprocess
import sys
from typing import AsyncIterator


class AudioPlayer(ABC):
    @abstractmethod
    async def play(self, audio_path: Path) -> None:
        """Play or route an audio file."""

    @abstractmethod
    async def play_stream(
        self,
        chunks: AsyncIterator,
        stop_event: asyncio.Event | None = None,
    ) -> None:
        """Play PCM16 chunks as they arrive."""

    async def play_song(self, audio_path: Path) -> None:
        """Play a song while allowing implementations to change its gain."""
        await self.play(audio_path)

    async def set_song_volume(self, volume: float, fade_seconds: float = 1.0) -> None:
        """Set the automatic ducking gain; unsupported players may ignore it."""
        return None

    async def set_tts_volume(self, volume: float) -> None:
        """Set the live TTS output master gain."""
        return None

    async def set_song_master_volume(self, volume: float) -> None:
        """Set the song output master gain independently of automatic ducking."""
        return None


class SimulatedAudioPlayer(AudioPlayer):
    async def play(self, audio_path: Path) -> None:
        # The WAV is intentionally left on disk for inspection or later playback.
        return None

    async def play_stream(
        self,
        chunks: AsyncIterator,
        stop_event: asyncio.Event | None = None,
    ) -> None:
        try:
            async for _ in chunks:
                if stop_event is not None and stop_event.is_set():
                    break
        finally:
            close = getattr(chunks, "aclose", None)
            if callable(close):
                await close()


class WindowsAudioPlayer(AudioPlayer):
    """Play WAV files through Windows or a selected PortAudio device.

    Set ``device`` to a sounddevice device name/index to route TTS into a
    virtual cable (for example VB-CABLE). With no device, the Windows default
    device is used as a backwards-compatible fallback.
    """

    def __init__(
        self,
        logger: logging.Logger | None = None,
        device: str | int | None = None,
        ffmpeg_path: str | Path | None = None,
    ):
        self.logger = logger or logging.getLogger("ai_vtuber")
        self.device = device
        self.ffmpeg_path = str(ffmpeg_path) if ffmpeg_path else "ffmpeg"
        self._song_gain = 1.0
        self._song_target_gain = 1.0
        self._song_fade_seconds = 0.0
        self._song_control_revision = 0
        self._tts_gain = 1.0
        self._song_master_gain = 1.0

    @staticmethod
    def _clamp_gain(volume: float) -> float:
        return max(0.0, min(1.0, float(volume)))

    async def set_tts_volume(self, volume: float) -> None:
        self._tts_gain = self._clamp_gain(volume)
        self.logger.info("AUDIO TTS master gain=%.3f", self._tts_gain)

    async def set_song_master_volume(self, volume: float) -> None:
        self._song_master_gain = self._clamp_gain(volume)
        self.logger.info("AUDIO song master gain=%.3f", self._song_master_gain)

    async def set_song_volume(self, volume: float, fade_seconds: float = 1.0) -> None:
        self._song_target_gain = max(0.0, min(1.0, float(volume)))
        self._song_fade_seconds = max(0.0, float(fade_seconds))
        self._song_control_revision += 1
        self.logger.info(
            "AUDIO song gain target=%.3f fade_seconds=%.2f",
            self._song_target_gain, self._song_fade_seconds,
        )

    async def play_song(self, audio_path: Path) -> None:
        """Stream a stereo song with sample-level gain ramps for chat ducking."""
        try:
            import numpy as np
            import sounddevice as sd
            import soundfile as sf
        except ImportError as exc:
            raise RuntimeError("歌曲压低播放需要安装 sounddevice、soundfile 和 numpy") from exc

        device = self.device
        if isinstance(device, str) and device.strip().isdigit():
            device = int(device.strip())
        device_info = sd.query_devices(device, kind="output")
        target_rate = int(round(device_info["default_samplerate"]))
        try:
            data, samplerate = await asyncio.to_thread(
                sf.read, str(audio_path), dtype="float32", always_2d=True
            )
        except Exception as exc:
            self.logger.warning(
                "AUDIO native decode failed path=%s error=%s; trying ffmpeg",
                audio_path, exc,
            )
            data = await asyncio.to_thread(
                self._decode_song_with_ffmpeg, audio_path, target_rate, np
            )
            samplerate = target_rate
        if samplerate != target_rate:
            source_frames = len(data)
            target_frames = max(1, round(source_frames * target_rate / samplerate))
            source_x = np.linspace(0.0, 1.0, source_frames, endpoint=False)
            target_x = np.linspace(0.0, 1.0, target_frames, endpoint=False)
            data = np.column_stack([
                np.interp(target_x, source_x, data[:, channel])
                for channel in range(data.shape[1])
            ]).astype("float32")
            samplerate = target_rate

        self._song_gain = 1.0
        self._song_target_gain = 1.0
        self._song_fade_seconds = 0.0
        revision = self._song_control_revision
        remaining_fade_frames = 0
        block_frames = 2048
        stream = sd.OutputStream(
            samplerate=samplerate, channels=data.shape[1], dtype="float32",
            device=device_info["index"], blocksize=block_frames,
        )
        self.logger.info(
            "AUDIO song playing path=%s device=%s samplerate=%s",
            audio_path, device_info["name"], samplerate,
        )
        with stream:
            for offset in range(0, len(data), block_frames):
                block = data[offset:offset + block_frames].copy()
                if revision != self._song_control_revision:
                    revision = self._song_control_revision
                    remaining_fade_frames = round(self._song_fade_seconds * samplerate)
                    if remaining_fade_frames <= 0:
                        self._song_gain = self._song_target_gain
                if remaining_fade_frames > 0:
                    ramp_frames = min(len(block), remaining_fade_frames)
                    step = (self._song_target_gain - self._song_gain) / remaining_fade_frames
                    gains = self._song_gain + step * np.arange(1, ramp_frames + 1)
                    block[:ramp_frames] *= gains[:, None]
                    self._song_gain = float(gains[-1])
                    remaining_fade_frames -= ramp_frames
                    if ramp_frames < len(block):
                        block[ramp_frames:] *= self._song_target_gain
                        self._song_gain = self._song_target_gain
                    elif remaining_fade_frames == 0:
                        self._song_gain = self._song_target_gain
                else:
                    block *= self._song_gain
                block *= self._song_master_gain
                await asyncio.to_thread(stream.write, block)

    def _decode_song_with_ffmpeg(self, audio_path: Path, sample_rate: int, np):
        """Decode mislabeled or unsupported media to stereo float32 PCM."""
        if not audio_path.is_file():
            raise FileNotFoundError(f"歌曲文件不存在：{audio_path}")
        command = [
            self.ffmpeg_path,
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(audio_path),
            "-vn",
            "-f",
            "f32le",
            "-acodec",
            "pcm_f32le",
            "-ac",
            "2",
            "-ar",
            str(sample_rate),
            "pipe:1",
        ]
        creation_flags = (
            subprocess.CREATE_NO_WINDOW
            if hasattr(subprocess, "CREATE_NO_WINDOW")
            else 0
        )
        result = subprocess.run(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
            creationflags=creation_flags,
        )
        if result.returncode != 0:
            detail = result.stderr.decode("utf-8", errors="replace").strip()
            raise RuntimeError(f"FFmpeg无法解码歌曲：{detail or result.returncode}")
        samples = np.frombuffer(result.stdout, dtype="<f4")
        if not samples.size or samples.size % 2:
            raise RuntimeError("FFmpeg返回了无效的歌曲音频数据")
        self.logger.info(
            "AUDIO ffmpeg decoded path=%s samplerate=%s frames=%s",
            audio_path, sample_rate, samples.size // 2,
        )
        return samples.reshape(-1, 2).copy()

    async def play(self, audio_path: Path) -> None:
        self.logger.info("AUDIO playing live path=%s", audio_path)
        if self.device in (None, ""):
            import winsound
            await asyncio.to_thread(winsound.PlaySound, str(audio_path), winsound.SND_FILENAME)
            return

        await asyncio.to_thread(self._play_to_device, audio_path)

    async def play_stream(
        self,
        chunks: AsyncIterator,
        stop_event: asyncio.Event | None = None,
    ) -> None:
        try:
            import sounddevice as sd
        except ImportError as exc:
            raise RuntimeError("流式播放需要安装 sounddevice") from exc
        try:
            try:
                first = await anext(chunks)
            except StopAsyncIteration:
                return
            if stop_event is not None and stop_event.is_set():
                return
            device = self.device
            if isinstance(device, str) and device.strip().isdigit():
                device = int(device.strip())
            stream = sd.RawOutputStream(
                samplerate=first.sample_rate, channels=1, dtype="int16", device=device,
            )
            self.logger.info("AUDIO streaming device=%s samplerate=%s", device, first.sample_rate)
            with stream:
                await asyncio.to_thread(stream.write, self._scale_pcm16(first.pcm16, self._tts_gain))
                async for chunk in chunks:
                    if stop_event is not None and stop_event.is_set():
                        self.logger.info("AUDIO streaming stopped by live preemption")
                        break
                    await asyncio.to_thread(stream.write, self._scale_pcm16(chunk.pcm16, self._tts_gain))
        finally:
            close = getattr(chunks, "aclose", None)
            if callable(close):
                await close()

    @staticmethod
    def _scale_pcm16(pcm16: bytes, gain: float) -> bytes:
        """Apply a clipped gain to little-endian signed PCM16 without numpy."""
        gain = max(0.0, min(1.0, float(gain)))
        if gain >= 0.9999:
            return pcm16
        if gain <= 0.0001:
            return bytes(len(pcm16))
        samples = array("h")
        samples.frombytes(pcm16)
        if sys.byteorder != "little":
            samples.byteswap()
        for index, value in enumerate(samples):
            samples[index] = round(value * gain)
        if sys.byteorder != "little":
            samples.byteswap()
        return samples.tobytes()

    def _play_to_device(self, audio_path: Path) -> None:
        try:
            import numpy as np
            import sounddevice as sd
            import soundfile as sf
        except ImportError as exc:
            raise RuntimeError(
                "指定 AUDIO_OUTPUT_DEVICE 时需要安装 sounddevice 和 soundfile；"
                "请运行 requirements-local-tts.txt 的安装命令。"
            ) from exc

        data, samplerate = sf.read(str(audio_path), dtype="float32", always_2d=False)
        device = self.device
        if isinstance(device, str) and device.strip().isdigit():
            device = int(device.strip())
        device_info = sd.query_devices(device)
        target_rate = int(round(device_info["default_samplerate"]))
        if samplerate != target_rate:
            source_frames = len(data)
            target_frames = max(1, round(source_frames * target_rate / samplerate))
            source_x = np.linspace(0.0, 1.0, source_frames, endpoint=False)
            target_x = np.linspace(0.0, 1.0, target_frames, endpoint=False)
            if getattr(data, "ndim", 1) == 1:
                data = np.interp(target_x, source_x, data).astype("float32")
            else:
                data = np.column_stack([
                    np.interp(target_x, source_x, data[:, channel])
                    for channel in range(data.shape[1])
                ]).astype("float32")
            samplerate = target_rate
        self.logger.info("AUDIO routed device=%s samplerate=%s", device_info["name"], samplerate)
        sd.play(data, samplerate=samplerate, device=device_info["index"], blocking=True)
