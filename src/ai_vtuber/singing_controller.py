"""Prepared-local-song queue for the live pipeline."""

from dataclasses import dataclass, field
from enum import Enum
import asyncio
import logging
from pathlib import Path
import random
import time

from .singing_catalog import SingingCatalog, VoiceProfile, missing_song_message
from .singing_input import SongRequest, parse_song_request


SINGING_INTRO_TEMPLATES = (
    "接下来，让我为大家演唱《{title}》。",
    "那么，就由我来为大家演唱《{title}》吧。",
    "好啦，接下来请听我演唱《{title}》。",
    "既然已经准备好了，那我就来演唱《{title}》吧。",
    "稍作准备之后，下面就由我来演唱《{title}》。",
)


def singing_intro_message(title: str) -> str:
    """Choose one natural transition into the singing performance."""
    return random.choice(SINGING_INTRO_TEMPLATES).format(title=title)


@dataclass(frozen=True)
class RenderedSong:
    audio_path: Path
    title: str
    voice_name: str


class SongJobState(str, Enum):
    QUEUED = "QUEUED"
    READY = "READY"
    PLAYING = "PLAYING"
    FINISHED = "FINISHED"


@dataclass
class SongJob:
    request: SongRequest
    voice: VoiceProfile
    state: SongJobState = SongJobState.QUEUED
    queued_at: float = field(default_factory=time.monotonic)
    rendered: RenderedSong | None = None


class SingingController:
    """Resolve only already-prepared files; never synthesize during live use."""

    def __init__(
        self,
        catalog: SingingCatalog,
        logger: logging.Logger | None = None,
    ):
        self.catalog = catalog
        self.logger = logger or logging.getLogger("ai_vtuber")
        self._ready: asyncio.Queue[SongJob] = asyncio.Queue()
        self._dedupe: set[tuple[str, str]] = set()

    def parse(self, text: str, source_user: str) -> SongRequest | None:
        return parse_song_request(text, source_user, self.catalog.voice_names)

    async def start(self) -> None:
        self.catalog.validate_live_library()

    async def submit(self, request: SongRequest) -> str:
        try:
            voice = self.catalog.resolve_voice(request.requested_voice)
        except LookupError:
            return missing_song_message(request.song_query)
        if not voice.allowed_live_use:
            return "这首歌暂时不能播放，换一首吧。"
        try:
            audio_path = self.catalog.resolve_prepared_song(request.song_query, voice)
        except LookupError:
            return missing_song_message(request.song_query)

        key = (audio_path.stem.casefold(), voice.voice_id)
        if key in self._dedupe:
            return f"《{audio_path.stem}》已经在队列里啦。"
        self._dedupe.add(key)
        rendered = RenderedSong(
            audio_path=audio_path,
            title=audio_path.stem,
            voice_name=voice.display_name,
        )
        await self._ready.put(
            SongJob(request=request, voice=voice, state=SongJobState.READY, rendered=rendered)
        )
        self.logger.info(
            "SING local queued user=%s song=%s voice=%s path=%s",
            request.source_user, audio_path.stem, voice.display_name, audio_path,
        )
        return ""

    async def next_ready(self) -> SongJob:
        return await self._ready.get()

    def mark_finished(self, job: SongJob) -> None:
        job.state = SongJobState.FINISHED
        if job.rendered is not None:
            self._dedupe.discard(
                (job.rendered.audio_path.stem.casefold(), job.voice.voice_id)
            )

    async def close(self) -> None:
        return None
