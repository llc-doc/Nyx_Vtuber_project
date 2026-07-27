import asyncio
import struct
import wave

from ai_vtuber.action_markers import ActionMarker
from ai_vtuber.viewer_welcome import RenderedWelcome
from ai_vtuber.welcome_audio_cache import (
    WelcomeAudioCache,
    split_welcome_template,
)


class RecordingTTS:
    def __init__(self):
        self.calls = []
        self.style = ""

    def set_style(self, style):
        self.style = style

    async def synthesize(self, text, output_path):
        self.calls.append(text)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        frames = struct.pack("<h", 1200) * 160
        with wave.open(str(output_path), "wb") as audio:
            audio.setnchannels(1)
            audio.setsampwidth(2)
            audio.setframerate(16000)
            audio.writeframes(frames)
        return output_path


def test_template_is_split_only_at_natural_punctuation():
    assert split_welcome_template("{name}，{greeting}呀～") == (
        "{name}，",
        "{greeting}呀～",
    )
    assert split_welcome_template("欢迎{name}来到直播间。") == (
        "欢迎{name}来到直播间。",
    )


def test_static_clips_prebuild_and_dynamic_name_is_synthesized_once(tmp_path):
    async def exercise():
        tts = RecordingTTS()
        cache = WelcomeAudioCache(tts, tmp_path, "voice")
        template = "{name}，{greeting}呀～"

        summary = await cache.prepare((template,))
        assert summary == {"static_clips": 2, "generated": 2}
        assert set(tts.calls) == {"欢迎来到直播间呀～", "欢迎回来呀～"}

        rendered = RenderedWelcome(
            template=template,
            text="小猫，欢迎来到直播间呀～",
            name="小猫",
            greeting="欢迎来到直播间",
            count=1,
        )
        marker = ActionMarker("act", "warm.greet.medium")
        output = tmp_path / "composed.wav"
        chunks = [
            chunk async for chunk in cache.stream(
                rendered,
                output,
                markers=(marker,),
            )
        ]
        assert len(chunks) == 2
        assert chunks[0].markers == (marker,)
        assert chunks[1].markers == ()
        assert output.is_file()
        assert tts.calls.count("小猫，") == 1

        second_output = tmp_path / "composed_again.wav"
        _ = [
            chunk async for chunk in cache.stream(rendered, second_output)
        ]
        assert tts.calls.count("小猫，") == 1

    asyncio.run(exercise())


def test_unsafe_mid_sentence_placeholder_caches_whole_dynamic_clause(tmp_path):
    async def exercise():
        tts = RecordingTTS()
        cache = WelcomeAudioCache(tts, tmp_path, "voice")
        template = "欢迎{name}来到直播间。"
        summary = await cache.prepare((template,))
        assert summary == {"static_clips": 0, "generated": 0}

        rendered = RenderedWelcome(
            template=template,
            text="欢迎小猫来到直播间。",
            name="小猫",
            greeting="欢迎来到直播间",
            count=1,
        )
        _ = [
            chunk async for chunk in cache.stream(
                rendered,
                tmp_path / "whole_clause.wav",
            )
        ]
        assert tts.calls == ["欢迎小猫来到直播间。"]

    asyncio.run(exercise())
