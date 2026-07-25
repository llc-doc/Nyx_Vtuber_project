import queue
import asyncio
import logging
from pathlib import Path
import tempfile
import unittest

from ai_vtuber.action_markers import ActionMarker, ActionMarkerParser, SpeechSegment
from ai_vtuber.pipeline import VtuberPipeline
from ai_vtuber.tts_engine import TTSStreamChunk
from ai_vtuber.tts_engine import AliyunDashScopeTTSEngine


class StreamProtocolTests(unittest.TestCase):
    class FakeVTS:
        def supports_action(self, action):
            return action in {"star_eyes", "blush", "angry"}

        def available_actions(self):
            return {"star_eyes", "blush", "angry"}

    def test_marker_split_across_deltas(self):
        parser = ActionMarkerParser()
        text = []
        markers = []
        for delta in ("<ACT:happy.thank.", "medium>真的谢谢你，", "<ACT:shy.accept.low>有点害羞。"):
            clean, events = parser.feed(delta)
            text.append(clean)
            markers.extend(events)
        text.append(parser.flush())
        self.assertEqual("".join(text), "真的谢谢你，有点害羞。")
        self.assertEqual([item.action for item in markers], ["happy.thank.medium", "shy.accept.low"])

    def test_dashscope_appends_segments_in_one_task(self):
        class FakeSynthesizer:
            def __init__(self):
                self.request = type("Request", (), {})()
                self.texts = []
                self.completed = False

            def streaming_call(self, text):
                self.texts.append(text)

            def streaming_complete(self):
                self.completed = True

        engine = AliyunDashScopeTTSEngine.__new__(AliyunDashScopeTTSEngine)
        engine.model = "cosyvoice-v3-flash"
        engine._style = ""
        engine._synthesizer = FakeSynthesizer()
        engine._events = queue.Queue()
        engine._prepare_task = lambda: None
        segment_queue = queue.Queue()
        segment_queue.put(SpeechSegment("真的谢谢你，", (ActionMarker("act", "star_eyes"),)))
        segment_queue.put(SpeechSegment("我会记住的。", (ActionMarker("act", "blush"),)))
        segment_queue.put(None)
        engine._send_segments(segment_queue)
        self.assertEqual(engine._synthesizer.texts, ["真的谢谢你，", "我会记住的。"])
        self.assertTrue(engine._synthesizer.completed)
        self.assertEqual(engine._events.get()[0], "markers")
        self.assertEqual(engine._events.get()[0], "markers")

    def test_real_llm_format_keeps_action_with_matching_audio_segment(self):
        pipeline = VtuberPipeline(
            None, None, None, self.FakeVTS(), None, Path("output"),
            logger=logging.getLogger("test_stream"),
        )
        deltas = (
            "<ACT:happy.thank.", "medium>真的十分谢谢你，",
            "<ACT:shy.accept.low>但是如果做不到的话，",
            "<ACT:angry.refuse.high>我也是会生气的。",
        )

        async def llm_stream():
            for delta in deltas:
                yield delta

        async def collect_segments():
            segments = []
            async for segment in pipeline._segment_llm_stream(llm_stream(), []):
                segments.append(segment)
            return segments

        segments = asyncio.run(collect_segments())
        self.assertEqual(
            [segment.text for segment in segments],
            ["真的十分谢谢你，", "但是如果做不到的话，", "我也是会生气的。"],
        )
        self.assertEqual(
            [[marker.action for marker in segment.markers] for segment in segments],
            [["happy.thank.medium"], ["shy.accept.low"], ["angry.refuse.high"]],
        )

        engine = AliyunDashScopeTTSEngine.__new__(AliyunDashScopeTTSEngine)
        engine.logger = logging.getLogger("test_stream")
        engine.model = "cosyvoice-v3-flash"
        engine._style = ""
        engine._events = queue.Queue()
        engine._session_lock = asyncio.Lock()
        engine._synthesizer = object()
        engine._ensure_synthesizer = lambda: None
        engine._prepare_connection_for_turn = lambda: None
        engine._drain_events = lambda: []

        def fake_send(segment_queue):
            while True:
                segment = segment_queue.get()
                if segment is None:
                    engine._events.put(("complete", None))
                    return
                engine._events.put(("markers", segment.markers))
                engine._events.put(("data", (segment.text.encode("utf-8"), ())))

        engine._send_segments = fake_send

        with tempfile.TemporaryDirectory() as folder:
            async def collect_audio():
                return [
                    chunk async for chunk in engine.stream_segments(
                        pipeline._segment_llm_stream(llm_stream(), []),
                        Path(folder) / "test_stream_protocol.wav",
                    )
                ]

            audio_chunks = asyncio.run(collect_audio())
        self.assertEqual(
            [[marker.action for marker in chunk.markers] for chunk in audio_chunks],
            [["happy.thank.medium"], ["shy.accept.low"], ["angry.refuse.high"]],
        )

    def test_structured_output_is_fail_closed_and_never_spoken(self):
        pipeline = VtuberPipeline(
            None, None, None, self.FakeVTS(), None, Path("output"),
            logger=logging.getLogger("test_stream"),
        )

        async def bad_llm_stream():
            yield '{"reply":"我是夜汐","actions":["star_eyes"]}'

        async def collect_segments():
            return [
                segment async for segment in pipeline._segment_llm_stream(
                    bad_llm_stream(), [],
                )
            ]

        segments = asyncio.run(collect_segments())
        self.assertEqual(len(segments), 1)
        self.assertNotIn("actions", segments[0].text)
        self.assertNotIn("star_eyes", segments[0].text)


if __name__ == "__main__":
    unittest.main()
