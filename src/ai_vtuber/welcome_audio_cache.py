"""Reusable local PCM clips for low-cost viewer welcome playback."""

from __future__ import annotations

from array import array
import asyncio
from collections.abc import AsyncIterator, Iterable
import hashlib
import json
import logging
from pathlib import Path
import re
import sys
import wave

from .action_markers import ActionMarker
from .tts_engine import TTSEngine, TTSStreamChunk
from .viewer_welcome import RenderedWelcome


_CLAUSE_BOUNDARY = re.compile(r"(?<=[，。！？、；：～,.!?;:])")
_DYNAMIC_FIELDS = ("{name}", "{count}")
_GREETING_VARIANTS = ("欢迎来到直播间", "欢迎回来")
_WELCOME_STYLE = "自然、亲切地欢迎刚进入直播间的观众。"


def split_welcome_template(template: str) -> tuple[str, ...]:
    """Split only at spoken punctuation so each cached clip remains natural."""
    return tuple(part for part in _CLAUSE_BOUNDARY.split(template) if part)


def welcome_voice_namespace(identity: dict[str, object]) -> str:
    payload = json.dumps(
        {
            "schema": "welcome-cache-v1",
            "style": _WELCOME_STYLE,
            "voice": identity,
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


class WelcomeAudioCache:
    """Prebuild static clauses and synthesize each dynamic clause only once."""

    def __init__(
        self,
        tts: TTSEngine,
        root: Path,
        namespace: str,
        logger: logging.Logger | None = None,
        max_files: int = 500,
    ):
        self.tts = tts
        self.root = Path(root) / namespace
        self.root.mkdir(parents=True, exist_ok=True)
        self.logger = logger or logging.getLogger("ai_vtuber")
        self.max_files = max(20, int(max_files))
        self._lock = asyncio.Lock()

    @staticmethod
    def _clip_key(text: str) -> str:
        return hashlib.sha256(text.encode("utf-8")).hexdigest()

    def _clip_path(self, text: str) -> Path:
        return self.root / f"{self._clip_key(text)}.wav"

    @staticmethod
    def _is_dynamic(clause: str) -> bool:
        return any(field in clause for field in _DYNAMIC_FIELDS)

    @staticmethod
    def _static_clause_variants(clause: str) -> tuple[str, ...]:
        if WelcomeAudioCache._is_dynamic(clause):
            return ()
        if "{greeting}" in clause:
            return tuple(
                clause.format(name="", greeting=greeting, count=1)
                for greeting in _GREETING_VARIANTS
            )
        return (clause.format(name="", greeting="", count=1),)

    async def prepare(self, templates: Iterable[str]) -> dict[str, int]:
        """Generate reusable fixed clauses immediately after configuration."""
        requested: list[str] = []
        for template in templates:
            for clause in split_welcome_template(template):
                requested.extend(self._static_clause_variants(clause))
        generated = 0
        for text in dict.fromkeys(item for item in requested if item.strip()):
            _path, created = await self._ensure_clip(text)
            generated += int(created)
        self.logger.info(
            "WELCOME_CACHE ready static_clips=%d generated=%d directory=%s",
            len(set(requested)),
            generated,
            self.root,
        )
        return {"static_clips": len(set(requested)), "generated": generated}

    async def _ensure_clip(self, text: str) -> tuple[Path, bool]:
        path = self._clip_path(text)
        if path.is_file():
            path.touch()
            return path, False
        async with self._lock:
            if path.is_file():
                path.touch()
                return path, False
            temporary = path.with_suffix(".tmp.wav")
            self.tts.set_style(_WELCOME_STYLE)
            try:
                await self.tts.synthesize(text, temporary)
                self._validate_wav(temporary)
                temporary.replace(path)
            except BaseException:
                temporary.unlink(missing_ok=True)
                raise
            self._prune()
            self.logger.info(
                "WELCOME_CACHE synthesized chars=%d key=%s",
                len(text),
                path.stem[:10],
            )
            return path, True

    @staticmethod
    def _validate_wav(path: Path) -> None:
        with wave.open(str(path), "rb") as audio:
            if audio.getnchannels() != 1 or audio.getsampwidth() != 2:
                raise ValueError("welcome cache requires mono PCM16 WAV")
            if audio.getframerate() <= 0 or audio.getnframes() <= 0:
                raise ValueError("welcome cache WAV is empty")

    def _prune(self) -> None:
        clips = sorted(
            self.root.glob("*.wav"),
            key=lambda item: (item.stat().st_mtime_ns, item.name),
        )
        for expired in clips[:-self.max_files]:
            expired.unlink(missing_ok=True)

    @staticmethod
    def _read_clip(path: Path) -> tuple[bytes, int]:
        with wave.open(str(path), "rb") as audio:
            if audio.getnchannels() != 1 or audio.getsampwidth() != 2:
                raise ValueError(f"unsupported cached welcome WAV: {path}")
            return audio.readframes(audio.getnframes()), audio.getframerate()

    @staticmethod
    def _fade_edges(pcm: bytes, sample_rate: int, milliseconds: int = 4) -> bytes:
        samples = array("h")
        samples.frombytes(pcm)
        if sys.byteorder != "little":
            samples.byteswap()
        width = min(len(samples) // 2, max(0, sample_rate * milliseconds // 1000))
        for index in range(width):
            ratio = (index + 1) / max(1, width)
            samples[index] = round(samples[index] * ratio)
            samples[-index - 1] = round(samples[-index - 1] * ratio)
        if sys.byteorder != "little":
            samples.byteswap()
        return samples.tobytes()

    async def stream(
        self,
        rendered: RenderedWelcome,
        output_path: Path,
        markers: tuple[ActionMarker, ...] = (),
    ) -> AsyncIterator[TTSStreamChunk]:
        """Resolve every clause first, then play cached PCM without network gaps."""
        clauses = [
            clause.format(**rendered.values)
            for clause in split_welcome_template(rendered.template)
        ]
        paths = [await self._ensure_clip(text) for text in clauses if text.strip()]
        clips = [self._read_clip(path) for path, _created in paths]
        if not clips:
            raise ValueError("welcome template produced no spoken audio")
        sample_rate = clips[0][1]
        if any(rate != sample_rate for _pcm, rate in clips):
            raise ValueError("welcome cache sample rates do not match")

        output_path.parent.mkdir(parents=True, exist_ok=True)
        first = True
        with wave.open(str(output_path), "wb") as output:
            output.setnchannels(1)
            output.setsampwidth(2)
            output.setframerate(sample_rate)
            for pcm, _rate in clips:
                faded = self._fade_edges(pcm, sample_rate)
                output.writeframes(faded)
                yield TTSStreamChunk(
                    faded,
                    sample_rate,
                    markers if first else (),
                )
                first = False
