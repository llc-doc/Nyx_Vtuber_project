import asyncio
from pathlib import Path

from ai_vtuber.chat_input import SimulatedChatInput
from ai_vtuber.memory import MemoryStore
from ai_vtuber.pipeline import DirectorCommand, VtuberPipeline


class RecordingLLM:
    def __init__(self):
        self.calls = []

    def set_semantic_actions_enabled(self, enabled):
        return None

    async def stream_reply(self, message, context):
        self.calls.append((message, context))
        yield "今晚也要开心呀。"


class RecordingTTS:
    def __init__(self):
        self.texts = []
        self.styles = []

    def set_style(self, style):
        self.styles.append(style)

    async def stream(self, text, path):
        self.texts.append(text)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("utf-8"))
        yield object()

    async def stream_segments(self, segments, path):
        parts = []
        async for segment in segments:
            parts.append(segment.text)
            yield object()
        text = "".join(parts)
        self.texts.append(text)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("utf-8"))


class FakeVTS:
    async def prepare(self):
        return None

    def supports_action(self, action):
        return False

    async def trigger_action(self, action):
        return None

    async def play_audio_stream(self, chunks, audio, dispatcher, stop_event=None):
        async for _ in chunks:
            pass


class FakeAudio:
    async def set_song_volume(self, *args):
        return None


async def run_director_turn(tmp_path: Path, mode: str, text: str):
    memory = MemoryStore(tmp_path / f"{mode}.sqlite3")
    session_id = memory.start_session("test-profile", "test-room")
    commands = asyncio.Queue()
    commands.put_nowait(DirectorCommand(mode, text))
    llm = RecordingLLM()
    tts = RecordingTTS()
    pipeline = VtuberPipeline(
        SimulatedChatInput([], delay_seconds=0),
        llm,
        tts,
        FakeVTS(),
        FakeAudio(),
        tmp_path / mode,
        memory=memory,
        profile_id="test-profile",
        session_id=session_id,
        room_id="test-room",
        idle_actions=(),
        director_commands=commands,
    )
    await pipeline.run()
    stored_messages = memory.connection.execute(
        "SELECT COUNT(*) FROM live_messages"
    ).fetchone()[0]
    memory.close()
    return llm, tts, stored_messages


def test_repeat_bypasses_llm_and_viewer_memory(tmp_path):
    llm, tts, stored_messages = asyncio.run(
        run_director_turn(tmp_path, "repeat", "请大家早点休息。")
    )

    assert llm.calls == []
    assert tts.texts == ["请大家早点休息。"]
    assert tts.styles == ["自然、清楚地复述给直播间观众。"]
    assert stored_messages == 0
    assert not (tmp_path / "repeat" / "logs" / "dialogue.log").exists()


def test_instruction_uses_private_turn_kind_without_viewer_persistence(tmp_path):
    llm, tts, stored_messages = asyncio.run(
        run_director_turn(tmp_path, "instruction", "自然地向观众道晚安")
    )

    assert len(llm.calls) == 1
    message, context = llm.calls[0]
    assert message.user == "观众"
    assert message.platform == "local-control"
    assert context["turn_kind"] == "performance_instruction"
    assert context["viewer_memories"] == []
    assert tts.texts == ["今晚也要开心呀。"]
    assert stored_messages == 0
    assert not (tmp_path / "instruction" / "logs" / "dialogue.log").exists()
