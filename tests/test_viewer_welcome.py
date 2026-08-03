import asyncio
from pathlib import Path

from ai_vtuber.chat_input import (
    BilibiliChatInput,
    ChatMessage,
    SimulatedChatInput,
    ViewerEnterEvent,
    ViewerIdentity,
)
from ai_vtuber.memory import MemoryStore
from ai_vtuber.pipeline import VtuberPipeline
from ai_vtuber.platforms import BilibiliPlatformConfig
from ai_vtuber.viewer_welcome import (
    ViewerWelcomeSettings,
    normalize_welcome_templates,
)


def test_bilibili_entry_events_are_batched_and_uid_deduplicated():
    async def exercise():
        source = BilibiliChatInput(
            123,
            session_id="live-test",
            config=BilibiliPlatformConfig(
                welcome_batch_seconds=0.2,
                welcome_uid_cooldown_seconds=60,
            ),
        )
        source._queue_viewer_enter("甲", "u1")
        source._queue_viewer_enter("甲的新昵称", "u1")
        source._queue_viewer_enter("乙", "u2")
        await asyncio.sleep(0.23)

        event = source._queue.get_nowait()
        assert isinstance(event, ViewerEnterEvent)
        assert event.room_id == "123"
        assert [(item.user, item.user_id) for item in event.viewers] == [
            ("甲", "u1"),
            ("乙", "u2"),
        ]
        source._queue_viewer_enter("甲", "u1")
        await asyncio.sleep(0.23)
        assert source._queue.empty()
        await source.close()

    asyncio.run(exercise())


def test_welcome_rate_limit_caps_spoken_batches_per_minute():
    async def exercise():
        source = BilibiliChatInput(
            123,
            config=BilibiliPlatformConfig(
                welcome_batch_seconds=0.2,
                welcome_max_per_minute=1,
            ),
        )
        source._queue_viewer_enter("甲", "u1")
        await asyncio.sleep(0.23)
        source._queue_viewer_enter("乙", "u2")
        await asyncio.sleep(0.23)

        assert source._queue.qsize() == 1
        await source.close()

    asyncio.run(exercise())


def test_welcome_never_displaces_a_queued_danmaku():
    source = BilibiliChatInput(
        123,
        config=BilibiliPlatformConfig(queue_maxsize=1),
    )
    message = ChatMessage("观众", "你好", user_id="u1")
    source._enqueue(message)

    queued = source._enqueue(
        ViewerEnterEvent((ViewerIdentity("新观众", "u2"),)),
    )

    assert queued is False
    assert source._queue.get_nowait() is message


class _NoLLM:
    def __init__(self):
        self.calls = 0

    async def stream_reply(self, message, context):
        self.calls += 1
        raise AssertionError("viewer entry welcome must not call the LLM")
        yield


class _CaptureTTS:
    def __init__(self):
        self.texts = []
        self.markers = []

    def set_style(self, style):
        return None

    async def stream_segments(self, segments, path):
        async for segment in segments:
            self.texts.append(segment.text)
            self.markers.extend(segment.markers)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(segment.text.encode("utf-8"))
            yield object()


class _VTS:
    async def prepare(self):
        return None

    def supports_action(self, action):
        return False

    async def trigger_action(self, action):
        return None

    async def play_audio_stream(self, chunks, audio, dispatcher, stop_event=None):
        async for _ in chunks:
            pass


class _Audio:
    async def set_song_volume(self, *args):
        return None


def test_pipeline_speaks_welcome_without_llm_or_memory_write(tmp_path):
    async def exercise():
        memory = MemoryStore(tmp_path / "memory.sqlite3")
        session_id = memory.start_session("test-profile", "123")
        llm = _NoLLM()
        tts = _CaptureTTS()
        event = ViewerEnterEvent(
            viewers=(ViewerIdentity("测试观众", "u1"),),
            room_id="123",
            session_id=session_id,
        )
        pipeline = VtuberPipeline(
            SimulatedChatInput([event], delay_seconds=0),
            llm,
            tts,
            _VTS(),
            _Audio(),
            tmp_path,
            memory=memory,
            profile_id="test-profile",
            session_id=session_id,
            room_id="123",
            idle_actions=(),
        )

        await pipeline.run()

        assert llm.calls == 0
        assert tts.texts == ["测试观众，欢迎来到直播间呀～"]
        assert [marker.action for marker in tts.markers] == ["warm.greet.medium"]
        assert memory.connection.execute(
            "SELECT COUNT(*) FROM live_messages",
        ).fetchone()[0] == 0
        memory.close()

    asyncio.run(exercise())


def test_returning_viewer_gets_welcome_back_without_new_memory(tmp_path):
    memory = MemoryStore(tmp_path / "memory.sqlite3")
    old_session = memory.start_session("test-profile", "123")
    message = ChatMessage(
        "老朋友",
        "你好",
        "bilibili",
        "123",
        "u1",
        "m1",
        old_session,
    )
    memory.record_message(message)
    memory.record_reply("m1", "你好呀")
    pipeline = VtuberPipeline(
        SimulatedChatInput([]),
        _NoLLM(),
        _CaptureTTS(),
        _VTS(),
        _Audio(),
        Path(tmp_path),
        memory=memory,
        profile_id="test-profile",
    )
    event = ViewerEnterEvent(
        viewers=(ViewerIdentity("老朋友", "u1"),),
        platform="bilibili",
    )

    assert pipeline._welcome_text(event) == "老朋友，欢迎回来呀～"
    assert memory.connection.execute(
        "SELECT COUNT(*) FROM live_messages",
    ).fetchone()[0] == 1
    memory.close()


def test_up_to_five_templates_are_validated_and_do_not_repeat_immediately():
    settings = ViewerWelcomeSettings(
        templates=(
            "版本一：{name}",
            "版本二：{greeting}",
            "版本三：共{count}人",
        ),
    )

    first = settings.render(name="小猫", returning=False, count=1)
    second = settings.render(name="小猫", returning=False, count=1)

    assert first != second
    assert normalize_welcome_templates(["一", "二", "三", "四", "五"]) == (
        "一", "二", "三", "四", "五",
    )


def test_welcome_template_rejects_unknown_fields_and_more_than_five_versions():
    try:
        normalize_welcome_templates(["欢迎{unknown}"])
    except ValueError as exc:
        assert "{name}" in str(exc)
    else:
        raise AssertionError("unknown placeholder must be rejected")

    try:
        normalize_welcome_templates(["一", "二", "三", "四", "五", "六"])
    except ValueError as exc:
        assert "最多 5 条" in str(exc)
    else:
        raise AssertionError("more than five templates must be rejected")
