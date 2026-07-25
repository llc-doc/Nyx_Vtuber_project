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
        self.server = RuntimeControlServer(self.audio, port=0)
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
