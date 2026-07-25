import unittest

from ai_vtuber.external_music import NeteaseCdpMusicController


class _FakeNeteaseController(NeteaseCdpMusicController):
    def __init__(self, state: int):
        super().__init__()
        self.state = state
        self.actions: list[str] = []

    async def inspect_playback(self):
        return {
            "playingState": self.state,
            "playing": self.state == self.PLAYING_STATE,
            "cdpPort": 9223,
        }

    async def _dispatch_action(self, port: int, action: str) -> None:
        self.assert_port = port
        self.actions.append(action)
        self.state = (
            self.PAUSED_STATE if action == "pause" else self.PLAYING_STATE
        )


class NeteaseCdpMusicControllerTests(unittest.IsolatedAsyncioTestCase):
    async def test_pauses_and_resumes_real_playing_state(self):
        controller = _FakeNeteaseController(
            NeteaseCdpMusicController.PLAYING_STATE
        )

        self.assertTrue(await controller.pause_for_singing())
        self.assertEqual(controller.actions, ["pause"])
        self.assertEqual(controller.assert_port, 9223)

        await controller.resume_after_singing()
        self.assertEqual(controller.actions, ["pause", "resume"])

    async def test_does_not_resume_music_that_was_already_paused(self):
        controller = _FakeNeteaseController(
            NeteaseCdpMusicController.PAUSED_STATE
        )

        self.assertFalse(await controller.pause_for_singing())
        await controller.resume_after_singing()

        self.assertEqual(controller.actions, [])
