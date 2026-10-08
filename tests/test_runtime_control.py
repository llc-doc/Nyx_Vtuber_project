import asyncio
import json
import unittest
from array import array

from ai_vtuber.audio_player import WindowsAudioPlayer
from ai_vtuber.runtime_control import RuntimeControlServer


class RecordingAudio:
    def __init__(self):
        self.tts_volume = None
        self.song_volume = None

    async def set_tts_volume(self, volume):
        self.tts_volume = volume

    async def set_song_master_volume(self, volume):
        self.song_volume = volume


class RuntimeAudioGainTests(unittest.TestCase):
    def test_pcm16_gain_is_scaled_without_changing_length(self):
        source = array("h", [-32768, -1000, 0, 1000, 32767]).tobytes()
        scaled = WindowsAudioPlayer._scale_pcm16(source, 0.5)
        self.assertEqual(len(scaled), len(source))
        self.assertEqual(list(array("h", scaled)), [-16384, -500, 0, 500, 16384])

    def test_pcm16_zero_gain_mutes(self):
        source = array("h", [-1200, 800, 300]).tobytes()
        self.assertEqual(WindowsAudioPlayer._scale_pcm16(source, 0), bytes(len(source)))


class RuntimeControlServerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.audio = RecordingAudio()
        self.welcome_payload = None
        self.director_payload = None
        self.stage_payload = None

        def apply_welcome(payload):
            self.welcome_payload = payload
            return {"enabled": payload["enabled"], "templates": payload["templates"]}

        def enqueue_director(mode, text):
            self.director_payload = (mode, text)
            return {"mode": mode, "queued": 1}

        def control_stage(command, payload):
            self.stage_payload = (command, payload)
            return {
                "revision": 7,
                "autonomy_enabled": bool(payload.get("enabled", True)),
                "floor": "idle",
            }

        self.server = RuntimeControlServer(
            self.audio,
            port=0,
            welcome_settings_callback=apply_welcome,
            director_command_callback=enqueue_director,
            stage_command_callback=control_stage,
        )
        self.port = await self.server.start()

    async def asyncTearDown(self):
        await self.server.close()

    async def command(self, payload):
        reader, writer = await asyncio.open_connection("127.0.0.1", self.port)
        writer.write(json.dumps(payload).encode("utf-8") + b"\n")
        await writer.drain()
        response = json.loads((await reader.readline()).decode("utf-8"))
        writer.close()
        await writer.wait_closed()
        return response

    async def test_independent_runtime_volumes(self):
        tts = await self.command({"command": "set_tts_volume", "value": 0.42})
        song = await self.command({"command": "set_song_volume", "value": 0.73})
        self.assertTrue(tts["ok"])
        self.assertTrue(song["ok"])
        self.assertEqual(self.audio.tts_volume, 0.42)
        self.assertEqual(self.audio.song_volume, 0.73)

    async def test_rejects_out_of_range_volume(self):
        response = await self.command({"command": "set_tts_volume", "value": 1.2})
        self.assertFalse(response["ok"])
        self.assertIn("between 0 and 1", response["error"])

    async def test_updates_welcome_settings_while_live(self):
        response = await self.command(
            {
                "command": "set_welcome_settings",
                "enabled": True,
                "batch_seconds": 2,
                "max_per_minute": 6,
                "templates": ["欢迎{name}"],
            }
        )
        self.assertTrue(response["ok"])
        self.assertEqual(self.welcome_payload["batch_seconds"], 2)
        self.assertEqual(response["welcome"]["templates"], ["欢迎{name}"])

    async def test_enqueues_validated_director_command(self):
        response = await self.command(
            {
                "command": "director_command",
                "mode": "instruction",
                "text": "  自然地向观众道晚安  ",
            }
        )
        self.assertTrue(response["ok"])
        self.assertEqual(self.director_payload, ("instruction", "自然地向观众道晚安"))
        self.assertEqual(response["director"]["queued"], 1)

    async def test_rejects_invalid_director_command_before_callback(self):
        response = await self.command(
            {
                "command": "director_command",
                "mode": "unknown",
                "text": "test",
            }
        )
        self.assertFalse(response["ok"])
        self.assertIn("director mode", response["error"])
        self.assertIsNone(self.director_payload)

    async def test_stage_status_and_autonomy_commands_are_forwarded(self):
        status = await self.command({"command": "get_stage_status"})
        self.assertTrue(status["ok"])
        self.assertEqual(status["stage"]["revision"], 7)
        self.assertEqual(self.stage_payload[0], "get_stage_status")

        changed = await self.command(
            {"command": "set_autonomy", "enabled": False}
        )
        self.assertTrue(changed["ok"])
        self.assertFalse(changed["stage"]["autonomy_enabled"])
        self.assertEqual(self.stage_payload[0], "set_autonomy")

    async def test_suggested_topic_is_bounded_and_explicit(self):
        accepted = await self.command(
            {"command": "suggest_topic", "topic": "  重新聊上次没讲完的梦  "}
        )
        self.assertTrue(accepted["ok"])
        self.assertEqual(
            self.stage_payload,
            (
                "suggest_topic",
                {"command": "suggest_topic", "topic": "重新聊上次没讲完的梦"},
            ),
        )

        rejected = await self.command({"command": "suggest_topic", "topic": " "})
        self.assertFalse(rejected["ok"])
        self.assertIn("must not be empty", rejected["error"])

    async def test_set_autonomy_requires_real_boolean(self):
        response = await self.command(
            {"command": "set_autonomy", "enabled": "false"}
        )
        self.assertFalse(response["ok"])
        self.assertIn("boolean", response["error"])
