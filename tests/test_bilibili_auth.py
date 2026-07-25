import logging
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import aiohttp
from yarl import URL

from ai_vtuber.bilibili_auth import (
    QR_GENERATE_URL,
    QR_POLL_URL,
    NAV_URL,
    cookies_from_login_url,
    make_bilibili_cookie_jar,
    persist_env_value,
    require_authenticated_session,
)


class _Response:
    def __init__(self, payload, status=200):
        self.payload = payload
        self.status = status

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return False

    async def json(self):
        return self.payload

    def raise_for_status(self):
        if self.status >= 400:
            raise RuntimeError(f"HTTP {self.status}")


class _LoginSession:
    def __init__(self, nav_confirms=True):
        self.cookie_jar = aiohttp.CookieJar()
        self.nav_requests = 0
        self.nav_confirms = nav_confirms

    def get(self, url, **_kwargs):
        if url == NAV_URL:
            self.nav_requests += 1
            if self.nav_requests == 1 or not self.nav_confirms:
                return _Response({"code": 0, "data": {"isLogin": False}})
            return _Response({
                "code": 0,
                "data": {"isLogin": True, "mid": 123456, "uname": "测试用户"},
            })
        if url == QR_GENERATE_URL:
            return _Response({
                "code": 0,
                "data": {"url": "https://example.invalid/scan", "qrcode_key": "a" * 32},
            })
        if url == QR_POLL_URL:
            return _Response({
                "code": 0,
                "data": {
                    "code": 0,
                    "message": "扫码登录成功",
                    "url": (
                        "https://www.bilibili.com/?"
                        "SESSDATA=session%2Cvalue&bili_jct=csrf&DedeUserID=123456"
                    ),
                },
            })
        raise AssertionError(f"unexpected URL: {url}")


class BilibiliAuthTests(unittest.IsolatedAsyncioTestCase):
    def test_login_callback_cookie_parsing(self):
        cookies = cookies_from_login_url(
            "https://www.bilibili.com/?"
            "SESSDATA=session%2Cvalue&bili_jct=csrf&DedeUserID=123&ignored=no"
        )
        self.assertEqual(cookies["SESSDATA"], "session%2Cvalue")
        self.assertEqual(cookies["bili_jct"], "csrf")
        self.assertNotIn("ignored", cookies)

    def test_dotenv_update_preserves_other_values(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / ".env"
            path.write_text("ARK_API_KEY=secret\nBILIBILI_SESSDATA=old\n", encoding="utf-8")
            persist_env_value(path, "BILIBILI_SESSDATA", "new")
            self.assertEqual(
                path.read_text(encoding="utf-8"),
                "ARK_API_KEY=secret\nBILIBILI_SESSDATA=new\n",
            )

    async def test_cookie_jar_does_not_quote_literal_comma_in_sessdata(self):
        cookie_jar = make_bilibili_cookie_jar("session,value")
        cookie_header = cookie_jar.filter_cookies(URL(NAV_URL)).output(header="Cookie:")
        self.assertIn("SESSDATA=session,value", cookie_header)
        self.assertNotIn("\\054", cookie_header)
        self.assertNotIn('"', cookie_header)

    async def test_missing_session_requires_qr_and_persists_sessdata(self):
        session = _LoginSession()
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)

            def render(_url, path):
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b"png")

            with patch("ai_vtuber.bilibili_auth._render_qr", side_effect=render):
                identity = await require_authenticated_session(
                    session,
                    qr_directory=root / "qr",
                    env_path=root / ".env",
                    logger=logging.getLogger("test_bilibili_auth"),
                    poll_interval_seconds=0.0,
                )

            self.assertEqual(identity.uid, 123456)
            self.assertIn(
                "BILIBILI_SESSDATA=session%2Cvalue",
                (root / ".env").read_text(encoding="utf-8"),
            )
            cookie_header = session.cookie_jar.filter_cookies(URL(NAV_URL)).output(
                header="Cookie:"
            )
            self.assertIn("SESSDATA=session%2Cvalue", cookie_header)
            self.assertNotIn("session,value", cookie_header)
            self.assertEqual(list((root / "qr").glob("*.png")), [])

    async def test_successful_qr_is_not_rejected_when_nav_confirmation_lags(self):
        session = _LoginSession(nav_confirms=False)
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)

            def render(_url, path):
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b"png")

            async def no_wait(_seconds):
                return None

            with (
                patch("ai_vtuber.bilibili_auth._render_qr", side_effect=render),
                patch("ai_vtuber.bilibili_auth.asyncio.sleep", side_effect=no_wait),
            ):
                identity = await require_authenticated_session(
                    session,
                    qr_directory=root / "qr",
                    env_path=root / ".env",
                    logger=logging.getLogger("test_bilibili_auth"),
                    poll_interval_seconds=0.0,
                )

            self.assertEqual(identity.uid, 123456)
            self.assertEqual(identity.name, "Bilibili 用户")
            self.assertIn(
                "BILIBILI_SESSDATA=session%2Cvalue",
                (root / ".env").read_text(encoding="utf-8"),
            )


if __name__ == "__main__":
    unittest.main()
