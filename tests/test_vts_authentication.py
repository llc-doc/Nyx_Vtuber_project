import asyncio
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from ai_vtuber.vts_controller import PyVTSController


class _FakeVTSClient:
    def __init__(self, authentication_results):
        self.authentication_results = list(authentication_results)
        self.token_requests = []

    async def connect(self):
        return None

    async def request_authenticate_token(self, force=False):
        self.token_requests.append(force)

    async def request_authenticate(self):
        return self.authentication_results.pop(0)


class VTSAuthenticationTests(unittest.TestCase):
    @staticmethod
    def _controller_with_post_auth_setup_stubbed():
        controller = PyVTSController("NO.2", natural_motion={"enabled": False})
        controller._ensure_mouth_tracking_parameter = AsyncMock()
        controller._ensure_natural_tracking_parameters = AsyncMock()
        controller._load_model = AsyncMock()
        controller._load_hotkeys = AsyncMock()
        controller.reset_model_expressions = AsyncMock()
        return controller

    def test_rejected_saved_token_requests_fresh_authorization_once(self):
        async def exercise():
            client = _FakeVTSClient([False, True])
            fake_pyvts = SimpleNamespace(vts=lambda **_kwargs: client)
            controller = self._controller_with_post_auth_setup_stubbed()

            with patch.dict(sys.modules, {"pyvts": fake_pyvts}):
                await controller.prepare()

            self.assertEqual(client.token_requests, [False, True])
            controller.reset_model_expressions.assert_awaited_once()

        asyncio.run(exercise())

    def test_rejected_fresh_token_stops_after_one_retry_with_actionable_error(self):
        async def exercise():
            client = _FakeVTSClient([False, False])
            fake_pyvts = SimpleNamespace(vts=lambda **_kwargs: client)
            controller = self._controller_with_post_auth_setup_stubbed()

            with patch.dict(sys.modules, {"pyvts": fake_pyvts}):
                with self.assertRaisesRegex(RuntimeError, "授权弹窗"):
                    await controller.prepare()

            self.assertEqual(client.token_requests, [False, True])
            controller.reset_model_expressions.assert_not_awaited()

        asyncio.run(exercise())


if __name__ == "__main__":
    unittest.main()
