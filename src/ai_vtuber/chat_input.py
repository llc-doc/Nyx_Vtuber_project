"""Chat ingestion interfaces and a local simulated source."""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
import asyncio
from collections import deque
from collections.abc import Sequence
import inspect
import re
import time
from uuid import uuid4

from .bilibili_auth import make_bilibili_cookie_jar, require_authenticated_session
from .platforms import BilibiliPlatformConfig
from .paths import get_project_root
from .viewer_welcome import ViewerWelcomeSettings


@dataclass(frozen=True)
class ChatMessage:
    user: str
    text: str
    platform: str = "simulated"
    room_id: str = ""
    user_id: str = ""
    message_id: str = ""
    session_id: str = ""
    received_at: float = field(default_factory=time.time)

    @property
    def owner_id(self) -> str:
        stable_user_id = self.user_id or self.user
        return f"{self.platform}:{stable_user_id}"


@dataclass(frozen=True)
class ViewerIdentity:
    user: str
    user_id: str


@dataclass(frozen=True)
class ViewerEnterEvent:
    viewers: tuple[ViewerIdentity, ...]
    platform: str = "bilibili"
    room_id: str = ""
    event_id: str = ""
    session_id: str = ""


ChatEvent = ChatMessage | ViewerEnterEvent


class ChatInput(ABC):
    @abstractmethod
    async def next_message(self) -> ChatEvent | None:
        """Return the next chat/room event, or None when the source is finished."""

    async def close(self) -> None:
        """Release network resources when the pipeline exits."""
        return None


class SimulatedChatInput(ChatInput):
    def __init__(self, messages: Sequence[ChatEvent], delay_seconds: float = 0.2):
        self._messages = list(messages)
        self._delay = delay_seconds

    async def next_message(self) -> ChatEvent | None:
        if not self._messages:
            return None
        await asyncio.sleep(self._delay)
        return self._messages.pop(0)


class BilibiliChatInput(ChatInput):
    """Read-only Bilibili live danmaku source backed by blivedm."""

    def __init__(self, room_id: int, sessdata: str = "", logger=None,
                 session_id: str = "",
                 config: BilibiliPlatformConfig | None = None,
                 welcome_settings: ViewerWelcomeSettings | None = None):
        self.room_id = int(room_id)
        self.sessdata = sessdata.strip()
        self.session_id = session_id
        self.logger = logger
        self.config = config or BilibiliPlatformConfig()
        self.welcome_settings = welcome_settings or ViewerWelcomeSettings(
            enabled=self.config.welcome_enabled,
            batch_seconds=self.config.welcome_batch_seconds,
            max_per_minute=self.config.welcome_max_per_minute,
        )
        self._queue: asyncio.Queue[ChatEvent | None] = asyncio.Queue(
            maxsize=self.config.queue_maxsize,
        )
        self._client = None
        self._session = None
        self._started = False
        self._authenticated_uid = ""
        self._last_message_at = 0.0
        self._recent_messages: dict[tuple[str, str], float] = {}
        self._entry_seen_at: dict[str, float] = {}
        self._pending_entries: dict[str, ViewerIdentity] = {}
        self._welcome_flush_handle: asyncio.TimerHandle | None = None
        self._welcome_emitted_at: deque[float] = deque()
        self._filtered_count = 0

    def _accept_message(self, user: str, text: str, message) -> bool:
        """Filter protocol/system noise before it reaches the LLM."""
        user_key, text_key = user.casefold(), text.casefold()
        if user_key in self.config.ignored_users:
            reason = "ignored_user"
        elif any(re.search(pattern, text, re.IGNORECASE) for pattern in self.config.ignored_text_patterns):
            reason = "ignored_pattern"
        elif getattr(message, "uid", None) in {0, "0", None} and user_key in {"系统", "系统消息", "system"}:
            reason = "system_user"
        else:
            now = time.monotonic()
            if self.config.min_interval_seconds and now - self._last_message_at < self.config.min_interval_seconds:
                reason = "rate_limit"
            else:
                key = (user_key, text_key)
                previous = self._recent_messages.get(key, 0.0)
                if previous and now - previous < self.config.deduplicate_seconds:
                    reason = "duplicate"
                else:
                    self._last_message_at = now
                    self._recent_messages[key] = now
                    if len(self._recent_messages) > 512:
                        cutoff = now - max(self.config.deduplicate_seconds, 1.0)
                        self._recent_messages = {k: v for k, v in self._recent_messages.items() if v >= cutoff}
                    return True
        self._filtered_count += 1
        if self.logger and self._filtered_count <= 10:
            self.logger.info("Bilibili message filtered reason=%s user=%s", reason, user)
        elif self.logger and self._filtered_count == 11:
            self.logger.info("Bilibili message filter continues silently count>10")
        return False

    def _enqueue(self, message: ChatEvent) -> bool:
        try:
            self._queue.put_nowait(message)
            return True
        except asyncio.QueueFull:
            if isinstance(message, ViewerEnterEvent):
                if self.logger:
                    self.logger.info(
                        "Bilibili welcome suppressed reason=chat_queue_full viewers=%d",
                        len(message.viewers),
                    )
                return False
            # Prefer the newest live message when the LLM is busy.
            try:
                self._queue.get_nowait()
                self._queue.put_nowait(message)
                if self.logger:
                    self.logger.warning("Bilibili input queue full; dropped oldest message")
                return True
            except asyncio.QueueEmpty:
                return False

    def _queue_viewer_enter(self, user: str, uid: str) -> None:
        """Deduplicate entry events and aggregate a short burst into one greeting."""
        if not self.welcome_settings.enabled:
            return
        user = str(user or "").strip()
        uid = str(uid or "").strip()
        if not user or not uid or uid == "0" or uid == self._authenticated_uid:
            return
        now = time.monotonic()
        previous = self._entry_seen_at.get(uid, 0.0)
        if previous and now - previous < self.config.welcome_uid_cooldown_seconds:
            return
        self._entry_seen_at[uid] = now
        self._pending_entries[uid] = ViewerIdentity(user=user, user_id=uid)
        if len(self._entry_seen_at) > 2048:
            cutoff = now - self.config.welcome_uid_cooldown_seconds
            self._entry_seen_at = {
                key: seen_at
                for key, seen_at in self._entry_seen_at.items()
                if seen_at >= cutoff
            }
        if self._welcome_flush_handle is None:
            self._welcome_flush_handle = asyncio.get_running_loop().call_later(
                self.welcome_settings.batch_seconds,
                self._flush_viewer_enters,
            )

    def _flush_viewer_enters(self) -> None:
        self._welcome_flush_handle = None
        viewers = tuple(self._pending_entries.values())
        self._pending_entries.clear()
        if not viewers or not self.welcome_settings.enabled:
            return
        now = time.monotonic()
        while self._welcome_emitted_at and now - self._welcome_emitted_at[0] >= 60.0:
            self._welcome_emitted_at.popleft()
        if len(self._welcome_emitted_at) >= self.welcome_settings.max_per_minute:
            if self.logger:
                self.logger.info(
                    "Bilibili welcome suppressed reason=rate_limit viewers=%d",
                    len(viewers),
                )
            return
        self._welcome_emitted_at.append(now)
        queued = self._enqueue(
            ViewerEnterEvent(
                viewers=viewers,
                room_id=str(self.room_id),
                event_id=uuid4().hex,
                session_id=self.session_id,
            )
        )
        if queued and self.logger:
            self.logger.info(
                "Bilibili viewer entry batch queued viewers=%d",
                len(viewers),
            )

    async def _start(self) -> None:
        try:
            # blivedm 0.1.1 pins the legacy Brotli package, while newer
            # aiohttp expects the brotlicffi decompressor signature. Prefer
            # brotlicffi for aiohttp without uninstalling blivedm's dependency.
            import sys
            import brotlicffi
            sys.modules["brotli"] = brotlicffi
        except ImportError:
            pass
        try:
            import blivedm
        except ImportError as exc:
            raise RuntimeError(
                "Bilibili input requires blivedm; install it with: "
                "python -m pip install blivedm"
            ) from exc

        owner = self

        class Handler(blivedm.BaseHandler):
            def _on_danmaku(self, _client, message):
                text = str(getattr(message, "msg", "")).strip()
                user = str(getattr(message, "uname", "B站观众")).strip() or "B站观众"
                if text and owner._accept_message(user, text, message):
                    uid = str(getattr(message, "uid", "")).strip()
                    raw_message_id = (
                        getattr(message, "msg_id", None)
                        or getattr(message, "id_str", None)
                        or getattr(message, "id", None)
                    )
                    owner._enqueue(
                        ChatMessage(
                            user=user,
                            text=text,
                            platform="bilibili",
                            room_id=str(owner.room_id),
                            user_id=uid or f"anonymous:{user}",
                            message_id=str(raw_message_id or uuid4().hex),
                            session_id=owner.session_id,
                        )
                    )

            def _on_interact_word_v2(self, _client, message):
                if int(getattr(message, "msg_type", 0)) != 1:
                    return
                owner._queue_viewer_enter(
                    str(getattr(message, "username", "")).strip(),
                    str(getattr(message, "uid", "")).strip(),
                )

        import aiohttp
        self._session = aiohttp.ClientSession(
            cookie_jar=make_bilibili_cookie_jar(self.sessdata),
            headers={"User-Agent": "Mozilla/5.0"},
        )
        project_root = get_project_root()
        try:
            identity = await require_authenticated_session(
                self._session,
                qr_directory=project_root / "output" / "runtime",
                env_path=project_root / ".env",
                logger=self.logger,
            )
        except BaseException:
            await self._session.close()
            self._session = None
            raise
        self._authenticated_uid = str(identity.uid)
        self._client = blivedm.BLiveClient(
            self.room_id, uid=identity.uid, session=self._session,
        )
        handler = Handler()
        if hasattr(self._client, "set_handler"):
            self._client.set_handler(handler)
        else:
            self._client.add_handler(handler)
        start_result = self._client.start()
        if inspect.isawaitable(start_result):
            await start_result
        self._started = True
        if self.logger:
            self.logger.info(
                "Bilibili danmaku listening room=%s authenticated_uid=%s",
                self.room_id, identity.uid,
            )

    async def next_message(self) -> ChatEvent | None:
        if not self._started:
            await self._start()
        return await self._queue.get()

    async def close(self) -> None:
        if self._welcome_flush_handle is not None:
            self._welcome_flush_handle.cancel()
            self._welcome_flush_handle = None
        self._pending_entries.clear()
        if self._client is not None:
            if hasattr(self._client, "stop_and_close"):
                stop_result = self._client.stop_and_close()
            else:
                stop_result = self._client.stop()
            if inspect.isawaitable(stop_result):
                await stop_result
            if self._session is not None:
                await self._session.close()
                self._session = None
            self._client = None
        self._started = False
        self._authenticated_uid = ""
