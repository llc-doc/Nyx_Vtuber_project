import json
import os
from pathlib import Path
import tempfile
import unittest

from ai_vtuber.chat_input import ChatMessage, SimulatedChatInput
from ai_vtuber.memory import MemoryStore
from ai_vtuber.output_storage import OutputStorage
from ai_vtuber.pipeline import VtuberPipeline


class OutputStorageTests(unittest.TestCase):
    def test_output_layout_and_reply_retention(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            storage = OutputStorage(root, max_reply_files=30)

            self.assertTrue(storage.replies_dir.is_dir())
            self.assertTrue(storage.singing_dir.is_dir())
            self.assertTrue(storage.logs_dir.is_dir())

            for index in range(35):
                path = storage.replies_dir / f"reply_{index:02d}.wav"
                path.write_bytes(b"audio")
                os.utime(path, (index + 1, index + 1))
                storage.finalize_reply(path)

            remaining = sorted(path.name for path in storage.replies_dir.glob("*.wav"))
            self.assertEqual(len(remaining), 30)
            self.assertNotIn("reply_00.wav", remaining)
            self.assertNotIn("reply_04.wav", remaining)
            self.assertIn("reply_34.wav", remaining)

    def test_dialogue_log_forgets_oldest_records_at_byte_limit(self):
        with tempfile.TemporaryDirectory() as folder:
            storage = OutputStorage(Path(folder), max_log_bytes=700)
            for index in range(20):
                storage.dialogue_log.append(
                    platform="bilibili",
                    user=f"viewer-{index}",
                    message=f"message-{index}-" + "x" * 40,
                    llm_reply=f"reply-{index}-" + "y" * 40,
                    latency_ms=100 + index,
                    llm_first_delta_ms=10 + index,
                    actions=["wave"],
                )

            log_path = storage.logs_dir / "dialogue.log"
            self.assertLessEqual(log_path.stat().st_size, 700)
            records = [
                json.loads(line)
                for line in log_path.read_text(encoding="utf-8").splitlines()
            ]
            self.assertGreater(len(records), 0)
            self.assertEqual(records[-1]["user"], "viewer-19")
            self.assertNotEqual(records[0]["user"], "viewer-0")

    def test_show_card_is_obs_readable_and_has_a_json_twin(self):
        with tempfile.TemporaryDirectory() as folder:
            storage = OutputStorage(Path(folder))
            storage.publish_show_card(
                {
                    "show_segment": {
                        "segment_id": "segment-1",
                        "title": "Nyx 的夜间异常档案",
                        "promise": "验证一个反例",
                        "entry_summary": "Nyx 正在挑战自己刚才的判断",
                        "intervention_cue": "给出反例",
                        "phase": "challenge",
                        "beat_index": 3,
                        "status": "active",
                    }
                }
            )

            card = storage.show_card_text_path.read_text(encoding="utf-8")
            payload = json.loads(storage.show_card_json_path.read_text(encoding="utf-8"))
            self.assertIn("Nyx 的夜间异常档案", card)
            self.assertIn("你可以：给出反例", card)
            self.assertEqual(payload["phase"], "challenge")
            self.assertEqual(payload["beat_index"], 3)


class PipelineOutputIntegrationTests(unittest.IsolatedAsyncioTestCase):
    class LLM:
        async def stream_reply(self, *args):
            yield "<ACT:neutral.explain.low>Hello from the model."

    class CachedLLM(LLM):
        def __init__(self):
            self.events = []

        def prefix_cache_preview(self):
            return {"input": [{"role": "system", "content": "fixed"}]}

        def prepare_prefix_cache(self):
            self.events.append("created")
            return {
                "response_id": "resp-prefix",
                "expire_at": 123,
                "usage": {"input_tokens": 10},
            }

        def delete_prefix_cache(self):
            self.events.append("deleted")
            return {"deleted": True, "response_id": "resp-prefix"}

        async def stream_reply(self, *args):
            self.events.append("replied")
            yield "<ACT:neutral.explain.low>Hello from the model."

    class FailingCachedLLM(CachedLLM):
        async def stream_reply(self, *args):
            self.events.append("replied")
            raise RuntimeError("synthetic LLM failure")
            yield

    class TTS:
        def set_style(self, style):
            pass

        async def stream_segments(self, segments, path):
            text = []
            async for segment in segments:
                text.append(segment.text)
                yield object()
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes("".join(text).encode("utf-8"))

    class VTS:
        async def prepare(self):
            pass

        def supports_action(self, action):
            return False

        async def trigger_action(self, action):
            pass

        async def play_audio_stream(self, chunks, audio, dispatcher, stop_event=None):
            async for _ in chunks:
                pass

    class Audio:
        async def set_song_volume(self, *args):
            pass

    async def test_live_turn_writes_managed_audio_and_complete_dialogue_record(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            memory = MemoryStore(root / "memory.sqlite3")
            session_id = memory.start_session("test-profile", "test-room")
            pipeline = VtuberPipeline(
                SimulatedChatInput(
                    [ChatMessage("viewer", "hello", platform="bilibili")],
                    delay_seconds=0,
                ),
                self.LLM(),
                self.TTS(),
                self.VTS(),
                self.Audio(),
                root,
                memory=memory,
                profile_id="test-profile",
                session_id=session_id,
                room_id="test-room",
                idle_actions=(),
            )
            await pipeline.run()

            replies = list((root / "replies").glob("*.wav"))
            self.assertEqual(len(replies), 1)
            record = json.loads(
                (root / "logs" / "dialogue.log").read_text(encoding="utf-8").strip()
            )
            self.assertEqual(record["platform"], "bilibili")
            self.assertEqual(record["user"], "viewer")
            self.assertEqual(record["message"], "hello")
            self.assertEqual(record["llm_reply"], "Hello from the model.")
            self.assertEqual(record["actions"], ["neutral.explain.low"])
            self.assertGreaterEqual(record["latency_ms"], 0)
            self.assertGreaterEqual(record["llm_first_delta_ms"], 0)
            stored = memory.connection.execute(
                "SELECT user_id, message_text, assistant_text FROM live_messages"
            ).fetchone()
            self.assertEqual(stored["user_id"], "viewer")
            self.assertEqual(stored["message_text"], "hello")
            self.assertEqual(stored["assistant_text"], "Hello from the model.")
            memory.close()

    async def test_live_pipeline_creates_one_prefix_before_turn_and_deletes_on_exit(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            llm = self.CachedLLM()
            pipeline = VtuberPipeline(
                SimulatedChatInput(
                    [ChatMessage("viewer", "hello", platform="bilibili")],
                    delay_seconds=0,
                ),
                llm,
                self.TTS(),
                self.VTS(),
                self.Audio(),
                root,
                idle_actions=(),
            )

            await pipeline.run()

            self.assertEqual(llm.events, ["created", "replied", "deleted"])

    async def test_live_pipeline_deletes_prefix_after_turn_failure(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            llm = self.FailingCachedLLM()
            pipeline = VtuberPipeline(
                SimulatedChatInput(
                    [ChatMessage("viewer", "hello", platform="bilibili")],
                    delay_seconds=0,
                ),
                llm,
                self.TTS(),
                self.VTS(),
                self.Audio(),
                root,
                idle_actions=(),
            )

            with self.assertRaisesRegex(RuntimeError, "synthetic LLM failure"):
                await pipeline.run()

            self.assertEqual(llm.events, ["created", "replied", "deleted"])


if __name__ == "__main__":
    unittest.main()
