import queue
import asyncio
import logging
from pathlib import Path
import tempfile
import threading
import unittest

from ai_vtuber.action_markers import (
    ActionDispatcher,
    ActionMarker,
    ActionMarkerParser,
    SpeechSegment,
)
from ai_vtuber.action_registry import (
    ActionAtom,
    ActionMacro,
    ActionRegistry,
    CompositionLayer,
    MacroStep,
    PerformanceIntent,
)
from ai_vtuber.chat_input import ChatMessage
from ai_vtuber.llm_engine_core import DoubaoLLMEngine
from ai_vtuber.pipeline import VtuberPipeline, build_llm_request_inspection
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

    def test_motion_marker_stays_with_matching_audio_segment(self):
        pipeline = VtuberPipeline(
            None, None, None, self.FakeVTS(), None, Path("output"),
            logger=logging.getLogger("test_stream"),
        )

        async def llm_stream():
            yield "<ACT:happy.accept.medium><MOTION:nod."
            yield "high>嗯嗯！我正在用力点头。"

        async def collect_segments():
            return [
                segment async for segment in pipeline._segment_llm_stream(
                    llm_stream(), [],
                )
            ]

        segments = asyncio.run(collect_segments())
        self.assertEqual([segment.text for segment in segments], ["嗯嗯！", "我正在用力点头。"])
        self.assertEqual(
            [marker.action for marker in segments[0].markers],
            ["happy.accept.medium", "nod.high"],
        )
        self.assertEqual(segments[1].markers, ())

    def test_act_and_motion_bundle_keeps_expression_and_literal_curve(self):
        async def exercise():
            smile = ActionAtom(
                id="smile",
                type="expression_hotkey",
                executor="hotkey",
                channel="face",
                mode="toggle",
                action_id="smile",
            )
            generic_motion = ActionAtom(
                id="generic_nod",
                type="parameter_curve",
                executor="curve",
                channel="head_motion",
                mode="oneshot",
                curve_id="nod_small",
            )
            literal_motion = ActionAtom(
                id="literal_nod",
                type="parameter_curve",
                executor="curve",
                channel="head_motion",
                mode="oneshot",
                curve_id="nod",
            )
            intent = PerformanceIntent("happy", "react", "medium")
            act_macro = ActionMacro(
                id=intent.key,
                semantic=intent,
                steps=(
                    MacroStep(smile.id),
                    MacroStep(generic_motion.id),
                ),
            )
            registry = ActionRegistry(
                atoms={
                    smile.id: smile,
                    generic_motion.id: generic_motion,
                    literal_motion.id: literal_motion,
                },
                macros={act_macro.id: act_macro},
                composition_layers={
                    "motion": {
                        "nod.high": CompositionLayer(
                            steps=(MacroStep(literal_motion.id),)
                        )
                    }
                },
            )
            registry._rebuild_enabled_sets()
            hotkeys: list[str] = []
            curves: list[str] = []

            async def trigger_hotkey(action: str):
                hotkeys.append(action)

            async def trigger_curve(curve: str):
                curves.append(curve)

            dispatcher = ActionDispatcher(
                trigger_hotkey,
                registry=registry,
                trigger_gesture=trigger_curve,
            )
            await dispatcher.start()
            _, markers = ActionMarkerParser().feed(
                "<ACT:happy.react.medium><MOTION:nod.high>"
                "开心地点头。"
            )
            dispatcher.submit_many(tuple(markers))
            await asyncio.sleep(0.04)
            self.assertEqual(hotkeys, ["smile"])
            self.assertEqual(curves, ["nod"])
            await dispatcher.close()

        asyncio.run(exercise())

    def test_llm_request_inspection_contains_context_only_once(self):
        message = ChatMessage(
            "测试观众",
            "请用力点头",
            "bilibili",
            "synthetic-room",
            "synthetic-user",
            "synthetic-message",
            "synthetic-session",
        )
        content = (
            '{"n":"测试观众","h":[["上一句","上次回复"]],'
            '"m":[["preference","喜欢安静直播"]],"q":"请用力点头"}'
        )
        event = build_llm_request_inspection(
            "synthetic-session",
            message,
            {
                "model": "synthetic-model",
                "input": [{"role": "user", "content": content}],
            },
        )
        serialized = __import__("json").dumps(event, ensure_ascii=False)

        self.assertNotIn("reply_context", event)
        self.assertNotIn("raw_danmaku", event)
        self.assertEqual(serialized.count("上一句"), 1)
        self.assertEqual(serialized.count("喜欢安静直播"), 1)
        self.assertEqual(serialized.count("请用力点头"), 1)

    def test_director_instruction_request_contains_no_director_identity(self):
        message = ChatMessage(
            "观众",
            "自然地向观众道晚安",
            platform="local-control",
            user_id="ephemeral",
        )
        payload = DoubaoLLMEngine._dynamic_input(
            message,
            {
                "turn_kind": "performance_instruction",
                "recent_dialogue": [],
                "viewer_memories": [],
            },
        )

        self.assertEqual(
            __import__("json").loads(payload),
            {
                "k": "performance_instruction",
                "q": "自然地向观众道晚安",
            },
        )
        self.assertNotIn("导演", payload)
        self.assertNotIn("director", payload.casefold())

    def test_autonomous_request_does_not_duplicate_the_next_beat_as_q(self):
        message = ChatMessage("Nyx", "重复的内部方向", platform="nyx-executive")
        payload = __import__("json").loads(
            DoubaoLLMEngine._dynamic_input(
                message,
                {
                    "turn_kind": "autonomous_stage_beat",
                    "recent_dialogue": [],
                    "viewer_memories": [],
                    "live_state": {
                        "next_beat": {
                            "direction": "只保留这里的内部方向",
                        }
                    },
                },
            )
        )

        self.assertEqual(payload["k"], "autonomous_stage_beat")
        self.assertNotIn("q", payload)
        self.assertEqual(
            payload["s"]["next_beat"]["direction"],
            "只保留这里的内部方向",
        )

    def test_expression_atom_repeat_count_runs_complete_toggle_cycles(self):
        async def exercise():
            events: list[str] = []

            async def trigger(action: str):
                events.append(action)

            atom = ActionAtom(
                "smile",
                "expression_hotkey",
                "hotkey",
                "face",
                "toggle",
                action_id="smile",
                repeat_count=2,
                default_hold_seconds=0.2,
            )
            dispatcher = ActionDispatcher(trigger)
            await dispatcher._execute_atom(atom, None)
            self.assertEqual(events, ["smile", "smile", "smile", "smile"])
            self.assertEqual(dispatcher._active_by_channel, {})

        asyncio.run(exercise())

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

    def test_dashscope_cancel_discards_unsent_segments(self):
        class FakeSynthesizer:
            def __init__(self):
                self.request = type("Request", (), {})()
                self.texts = []
                self.cancelled = False
                self.completed = False

            def streaming_call(self, text):
                self.texts.append(text)

            def streaming_complete(self):
                self.completed = True

            def streaming_cancel(self, complete_timeout_millis):
                self.cancelled = complete_timeout_millis == 1500

        engine = AliyunDashScopeTTSEngine.__new__(AliyunDashScopeTTSEngine)
        engine.model = "cosyvoice-v3-flash"
        engine._style = ""
        engine._synthesizer = FakeSynthesizer()
        engine._events = queue.Queue()
        engine._prepare_task = lambda: None
        segment_queue = queue.Queue()
        segment_queue.put(SpeechSegment("这句不应继续发送。", ()))
        segment_queue.put(None)
        stop_requested = threading.Event()
        stop_requested.set()

        engine._send_segments(segment_queue, stop_requested)

        self.assertEqual(engine._synthesizer.texts, [])
        self.assertTrue(engine._synthesizer.cancelled)
        self.assertFalse(engine._synthesizer.completed)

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

        def fake_send(segment_queue, stop_requested):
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
        self.assertEqual(segments, [])

    def test_reserved_closing_tag_split_across_deltas_is_never_spoken(self):
        parser = ActionMarkerParser()
        pieces = []
        for delta in ("一句完整的话。</A", "CT>下一句。"):
            clean, _ = parser.feed(delta)
            pieces.append(clean)
        pieces.append(parser.flush())
        spoken = "".join(pieces)
        self.assertEqual(spoken, "一句完整的话。下一句。")
        self.assertNotIn("ACT", spoken)

    def test_incomplete_provider_finish_discards_unterminated_tail(self):
        pipeline = VtuberPipeline(
            None, None, None, self.FakeVTS(), None, Path("output"),
            logger=logging.getLogger("test_stream"),
        )
        parts = []
        result = {}

        async def llm_stream():
            yield "第一句完整。第二句被供应商截断"

        async def collect_segments():
            return [
                segment async for segment in pipeline._segment_llm_stream(
                    llm_stream(),
                    parts,
                    finish_reason_reader=lambda: "max_output_tokens",
                    stream_result=result,
                )
            ]

        segments = asyncio.run(collect_segments())
        self.assertEqual([item.text for item in segments], ["第一句完整。"])
        self.assertEqual("".join(parts), "第一句完整。")
        self.assertEqual(result["discarded_chars"], len("第二句被供应商截断"))

    def test_incomplete_provider_without_a_sentence_has_no_scripted_fallback(self):
        pipeline = VtuberPipeline(
            None, None, None, self.FakeVTS(), None, Path("output"),
            logger=logging.getLogger("test_stream"),
        )
        parts = []
        result = {}

        async def llm_stream():
            yield "这句话在结束前就被供应商截断"

        async def collect_segments():
            return [
                segment async for segment in pipeline._segment_llm_stream(
                    llm_stream(),
                    parts,
                    finish_reason_reader=lambda: "max_output_tokens",
                    stream_result=result,
                )
            ]

        segments = asyncio.run(collect_segments())
        self.assertEqual(segments, [])
        self.assertEqual(parts, [])
        self.assertEqual(result["stop_reason"], "provider_incomplete")

    def test_audience_interrupt_stops_autonomous_text_on_sentence_boundary(self):
        pipeline = VtuberPipeline(
            None, None, None, self.FakeVTS(), None, Path("output"),
            logger=logging.getLogger("test_stream"),
        )
        interrupt = asyncio.Event()

        async def llm_stream():
            yield "先把这一句说完整。"
            interrupt.set()
            yield "这一句不该进入语音。"

        async def collect_segments():
            return [
                segment async for segment in pipeline._segment_llm_stream(
                    llm_stream(), [], interrupt_event=interrupt,
                )
            ]

        segments = asyncio.run(collect_segments())
        self.assertEqual([item.text for item in segments], ["先把这一句说完整。"])

    def test_sentence_budget_never_treats_a_comma_as_a_complete_sentence(self):
        pipeline = VtuberPipeline(
            None, None, None, self.FakeVTS(), None, Path("output"),
            logger=logging.getLogger("test_stream"),
        )
        parts = []
        result = {}

        async def llm_stream():
            yield "对呀！我不用起身摸开关，反而很轻松。第三句不该播出。"

        async def collect_segments():
            return [
                segment async for segment in pipeline._segment_llm_stream(
                    llm_stream(), parts, max_sentences=2, stream_result=result,
                )
            ]

        segments = asyncio.run(collect_segments())
        self.assertEqual(
            [item.text for item in segments],
            ["对呀！", "我不用起身摸开关，", "反而很轻松。"],
        )
        self.assertEqual("".join(parts), "对呀！我不用起身摸开关，反而很轻松。")
        self.assertEqual(result["sentence_count"], 2)
        self.assertEqual(result["stop_reason"], "sentence_budget")

    def test_mid_clause_interrupt_waits_for_the_real_sentence_boundary(self):
        pipeline = VtuberPipeline(
            None, None, None, self.FakeVTS(), None, Path("output"),
            logger=logging.getLogger("test_stream"),
        )
        interrupt = asyncio.Event()
        result = {}

        async def llm_stream():
            yield "先说到逗号，"
            interrupt.set()
            yield "把这句话说完整。下一句不该播出。"

        async def collect_segments():
            return [
                segment async for segment in pipeline._segment_llm_stream(
                    llm_stream(), [], interrupt_event=interrupt, stream_result=result,
                )
            ]

        segments = asyncio.run(collect_segments())
        self.assertEqual(
            [item.text for item in segments],
            ["先说到逗号，", "把这句话说完整。"],
        )
        self.assertEqual(result["stop_reason"], "audience_preempted")


if __name__ == "__main__":
    unittest.main()
