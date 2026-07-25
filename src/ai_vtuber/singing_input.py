"""Deterministic parsing for live-stream song requests."""

from dataclasses import dataclass
import re
import uuid


_COMMAND_RE = re.compile(r"^\s*点唱\s+(.+?)\s*$", re.IGNORECASE)
_EXTERNAL_SONG_COMMAND_RE = re.compile(
    r"^\s*(?:(?:置顶|插队|立即)?点歌(?:\s+.+)?|撤回|切歌|跳过)\s*$",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class SongRequest:
    song_query: str
    requested_voice: str | None
    source_user: str
    request_id: str


def is_external_song_command(text: str) -> bool:
    """Return whether a comment belongs exclusively to the standalone jukebox."""
    return bool(_EXTERNAL_SONG_COMMAND_RE.match(str(text or "")))


def parse_song_request(text: str, source_user: str, voice_names: tuple[str, ...]) -> SongRequest | None:
    """Parse ``点唱 歌曲 [音色]`` without sending the comment to the LLM.

    Voice names are matched as configured suffixes.  This lets song titles keep
    spaces while also supporting a configured short alias.
    """
    match = _COMMAND_RE.match(str(text or ""))
    if not match:
        return None
    payload = re.sub(r"\s+", " ", match.group(1)).strip()
    if not payload:
        return None

    requested_voice: str | None = None
    song_query = payload
    for name in sorted((item.strip() for item in voice_names if item.strip()), key=len, reverse=True):
        if payload == name:
            continue
        if payload.endswith(" " + name):
            song_query = payload[: -(len(name) + 1)].strip()
            requested_voice = name
            break
    song_query = song_query.strip("《》<>\"' ")
    if not song_query:
        return None
    return SongRequest(song_query, requested_voice, source_user, uuid.uuid4().hex)
