"""Bilibili web-login validation and QR-code authentication.

The danmaku connection must be authenticated before ``blivedm`` starts.
Without a valid account session Bilibili masks viewer names and can emit
``LOG_IN_NOTICE``.  This module keeps the login step separate from the chat
protocol and never logs cookie values.
"""

from __future__ import annotations

from dataclasses import dataclass
import asyncio
from http.cookies import SimpleCookie
import logging
from pathlib import Path
import tempfile
from urllib.parse import unquote, urlparse

NAV_URL = "https://api.bilibili.com/x/web-interface/nav"
QR_GENERATE_URL = "https://passport.bilibili.com/x/passport-login/web/qrcode/generate"
QR_POLL_URL = "https://passport.bilibili.com/x/passport-login/web/qrcode/poll"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"
)


@dataclass(frozen=True)
class BilibiliIdentity:
    uid: int
    name: str


def cookies_from_login_url(url: str) -> dict[str, str]:
    """Extract callback cookies without decoding their percent-escaped values.

    In particular, ``SESSDATA`` commonly contains ``%2C``.  Decoding it to a
    literal comma changes the Cookie header and makes Bilibili treat the
    otherwise successful QR login as unauthenticated.
    """
    allowed = {"SESSDATA", "bili_jct", "DedeUserID", "DedeUserID__ckMd5", "sid"}
    result: dict[str, str] = {}
    for field in urlparse(str(url or "")).query.split("&"):
        key, separator, value = field.partition("=")
        decoded_key = unquote(key)
        if separator and decoded_key in allowed and value:
            result[decoded_key] = value
    return result


def update_bilibili_cookies(cookie_jar, cookies: dict[str, str]) -> None:
    """Install callback cookies without changing their wire representation."""
    scoped = SimpleCookie()
    for key, value in cookies.items():
        scoped[key] = value
        # SimpleCookie otherwise rewrites a literal comma to ``\054`` before
        # aiohttp sees it.  Bilibili treats that transformed SESSDATA as a
        # different (logged-out) credential.
        scoped[key].set(key, value, value)
        scoped[key]["domain"] = ".bilibili.com"
        scoped[key]["path"] = "/"
    cookie_jar.update_cookies(scoped)


def make_bilibili_cookie_jar(sessdata: str = ""):
    """Create a jar that preserves Bilibili cookie bytes exactly.

    ``aiohttp.CookieJar`` normally quotes commas as ``\\054``. Bilibili's
    SESSDATA can contain a literal comma, and that quoted form is treated as
    logged out by both the nav endpoint and the live WebSocket handshake.
    """
    import aiohttp

    cookie_jar = aiohttp.CookieJar(quote_cookie=False)
    if sessdata:
        update_bilibili_cookies(cookie_jar, {"SESSDATA": str(sessdata)})
    return cookie_jar


def persist_env_value(path: Path, key: str, value: str) -> None:
    """Atomically update one dotenv value while preserving all other lines."""
    path = Path(path)
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    replacement = f"{key}={value}"
    output: list[str] = []
    replaced = False
    for line in lines:
        if line.startswith(f"{key}="):
            if not replaced:
                output.append(replacement)
                replaced = True
            continue
        output.append(line)
    if not replaced:
        output.append(replacement)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        "w", encoding="utf-8", newline="\n", dir=path.parent, delete=False,
    ) as handle:
        handle.write("\n".join(output).rstrip() + "\n")
        temporary = Path(handle.name)
    temporary.replace(path)


async def authenticated_identity(session) -> BilibiliIdentity | None:
    """Return the current Bilibili identity, or ``None`` for a guest session."""
    try:
        async with session.get(NAV_URL, headers={"User-Agent": USER_AGENT}) as response:
            if response.status != 200:
                return None
            payload = await response.json()
    except (asyncio.TimeoutError, OSError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None
    data = payload.get("data")
    if (
        payload.get("code") != 0
        or not isinstance(data, dict)
        or not data.get("isLogin")
        or not data.get("mid")
    ):
        return None
    return BilibiliIdentity(int(data["mid"]), str(data.get("uname", "")).strip())


def _render_qr(url: str, path: Path) -> None:
    try:
        import qrcode
    except ImportError as exc:
        raise RuntimeError(
            "Bilibili QR login requires qrcode; reinstall the bilibili extra"
        ) from exc
    path.parent.mkdir(parents=True, exist_ok=True)
    image = qrcode.make(url, border=3)
    image.save(path)


async def require_authenticated_session(
    session,
    *,
    qr_directory: Path,
    env_path: Path,
    logger: logging.Logger | None = None,
    poll_interval_seconds: float = 2.0,
    max_qr_attempts: int = 3,
) -> BilibiliIdentity:
    """Validate the session and block for QR login when it is missing/expired."""
    from yarl import URL

    log = logger or logging.getLogger("ai_vtuber")
    identity = await authenticated_identity(session)
    if identity is not None:
        log.info("BILIBILI_LOGIN authenticated uid=%s name=%s", identity.uid, identity.name)
        return identity

    log.warning("BILIBILI_LOGIN required reason=missing_or_expired_session")
    previous_qr: Path | None = None
    try:
        for _attempt in range(max(1, max_qr_attempts)):
            async with session.get(
                QR_GENERATE_URL, headers={"User-Agent": USER_AGENT},
            ) as response:
                response.raise_for_status()
                payload = await response.json()
            data = payload.get("data") if isinstance(payload, dict) else None
            if not isinstance(payload, dict) or payload.get("code") != 0 or not isinstance(data, dict):
                message = payload.get("message", "unknown") if isinstance(payload, dict) else "invalid response"
                raise RuntimeError(f"Bilibili QR generation failed: {message}")
            qr_url = str(data.get("url", ""))
            qr_key = str(data.get("qrcode_key", ""))
            if not qr_url or not qr_key:
                raise RuntimeError("Bilibili QR generation returned incomplete data")

            qr_path = Path(qr_directory) / f"bilibili_login_{qr_key[:8]}.png"
            await asyncio.to_thread(_render_qr, qr_url, qr_path)
            if previous_qr and previous_qr != qr_path:
                previous_qr.unlink(missing_ok=True)
            previous_qr = qr_path
            log.warning("BILIBILI_LOGIN_QR path=%s", qr_path.resolve())

            while True:
                await asyncio.sleep(max(0.2, poll_interval_seconds))
                async with session.get(
                    QR_POLL_URL,
                    params={"qrcode_key": qr_key},
                    headers={"User-Agent": USER_AGENT},
                ) as response:
                    response.raise_for_status()
                    poll_payload = await response.json()
                poll_data = poll_payload.get("data") if isinstance(poll_payload, dict) else None
                if (
                    not isinstance(poll_payload, dict)
                    or poll_payload.get("code") != 0
                    or not isinstance(poll_data, dict)
                ):
                    message = (
                        poll_payload.get("message", "unknown")
                        if isinstance(poll_payload, dict) else "invalid response"
                    )
                    raise RuntimeError(
                        f"Bilibili QR polling failed: {message}"
                    )
                state = int(poll_data.get("code", -1))
                if state == 86101:
                    continue
                if state == 86090:
                    log.info("BILIBILI_LOGIN scanned waiting_for_confirmation=true")
                    continue
                if state == 86038:
                    log.warning("BILIBILI_LOGIN QR expired; generating a new code")
                    break
                if state != 0:
                    raise RuntimeError(
                        f"Bilibili QR login failed: {poll_data.get('message', state)}"
                    )

                callback_cookies = cookies_from_login_url(str(poll_data.get("url", "")))
                if callback_cookies:
                    update_bilibili_cookies(session.cookie_jar, callback_cookies)
                cookies = session.cookie_jar.filter_cookies(URL(NAV_URL))
                sessdata = cookies.get("SESSDATA")
                if sessdata is None or not sessdata.value:
                    raise RuntimeError("Bilibili login succeeded without a SESSDATA cookie")
                persist_env_value(Path(env_path), "BILIBILI_SESSDATA", sessdata.value)

                # A successful QR event already carries authoritative web
                # credentials.  The nav endpoint can lag behind or reject an
                # immediate non-browser follow-up, so retry it as enrichment
                # but never invalidate the completed QR login.
                identity = None
                for retry in range(3):
                    identity = await authenticated_identity(session)
                    if identity is not None:
                        break
                    if retry < 2:
                        await asyncio.sleep(1.0)
                if identity is None:
                    uid_text = callback_cookies.get("DedeUserID", "")
                    try:
                        uid = int(uid_text)
                    except (TypeError, ValueError) as exc:
                        raise RuntimeError(
                            "Bilibili QR login succeeded without a valid DedeUserID"
                        ) from exc
                    identity = BilibiliIdentity(uid, "Bilibili 用户")
                    log.warning(
                        "BILIBILI_LOGIN nav_validation_deferred=true "
                        "sessdata_present=true callback_uid_present=true"
                    )
                log.info("BILIBILI_LOGIN_SUCCESS uid=%s name=%s", identity.uid, identity.name)
                return identity
        raise RuntimeError("Bilibili QR login expired too many times; restart and scan again")
    finally:
        if previous_qr:
            previous_qr.unlink(missing_ok=True)
