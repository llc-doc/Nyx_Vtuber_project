"""Qt Quick operator console for the AI VTuber live pipeline."""

from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path
import socket
import sys
import tempfile
import threading
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from PySide6.QtCore import (
    Property,
    QProcess,
    QProcessEnvironment,
    QObject,
    QTimer,
    QUrl,
    Signal,
    Slot,
)
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine

from .memory import MemoryStore
from .action_tuner import ActionTunerBackend

ROOT = Path(__file__).resolve().parents[2]
MODEL_SETTINGS_DIR = ROOT / "data" / "vts_models"
ENV_PATH = ROOT / ".env"
API_SETTING_KEYS = {
    "ARK_API_KEY",
    "ARK_BASE_URL",
    "DASHSCOPE_API_KEY",
    "MEMORY_LLM_API_KEY",
    "MEMORY_LLM_BASE_URL",
    "MEMORY_LLM_MODEL",
}


def _read_env_values(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.exists():
        return values
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip().strip("'\"")
    return values


def _write_env_values(path: Path, updates: dict[str, str]) -> None:
    """Atomically update selected dotenv keys while preserving other content."""
    for key, value in updates.items():
        if "\n" in key or "\r" in key or "=" in key:
            raise ValueError("invalid environment key")
        if "\n" in value or "\r" in value:
            raise ValueError(f"{key} cannot contain a newline")
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    result: list[str] = []
    written: set[str] = set()
    for line in lines:
        stripped = line.strip()
        if "=" not in stripped or stripped.startswith("#"):
            result.append(line)
            continue
        key = stripped.split("=", 1)[0].strip()
        if key not in updates:
            result.append(line)
        elif key not in written:
            result.append(f"{key}={updates[key]}")
            written.add(key)
    if result and result[-1]:
        result.append("")
    for key, value in updates.items():
        if key not in written:
            result.append(f"{key}={value}")
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        "w", encoding="utf-8", newline="\n", dir=path.parent, delete=False,
    ) as handle:
        handle.write("\n".join(result).rstrip() + "\n")
        temporary = Path(handle.name)
    temporary.replace(path)


def _missing_api_credentials(env: dict[str, str]) -> list[str]:
    """Return credentials required by the currently selected live routes."""
    missing: list[str] = []
    ark_missing = not env.get("ARK_API_KEY", "").strip()
    ark_required = (
        env.get("LLM_PROVIDER", "simulated").strip().lower() == "doubao"
    )
    if ark_required and ark_missing:
        missing.append("火山方舟 API Key")
    if env.get("TTS_PROVIDER", "simulated").strip().lower() == "aliyun_dashscope":
        if not env.get("DASHSCOPE_API_KEY", "").strip():
            missing.append("阿里云 DashScope API Key")
    memory_enabled = env.get("MEMORY_AUTO_MAINTAIN", "1").strip().lower() not in {
        "0", "false", "no",
    }
    if memory_enabled and not (ark_required and ark_missing) and not (
        env.get("MEMORY_LLM_API_KEY", "").strip()
        or env.get("ARK_API_KEY", "").strip()
    ):
        missing.append("记忆模型 API Key")
    return missing


def _find_models_root(current_model_dir: Path | None) -> Path | None:
    if current_model_dir:
        for candidate in (current_model_dir, *current_model_dir.parents):
            if candidate.name.casefold() == "live2dmodels":
                return candidate
    return None


def _contains_model_file(path: Path) -> bool:
    try:
        return any(path.glob("*.model3.json"))
    except OSError:
        return False


def _resolve_model_dir(models_root: Path | None, model_name: str, current: Path | None) -> Path | None:
    if current and current.name.casefold() == model_name.casefold() and current.is_dir():
        return current
    if not models_root:
        return None
    direct = models_root / model_name
    if direct.is_dir() and _contains_model_file(direct):
        return direct
    try:
        for first in models_root.iterdir():
            if not first.is_dir():
                continue
            if first.name.casefold() == model_name.casefold() and _contains_model_file(first):
                return first
            for second in first.iterdir():
                if (
                    second.is_dir()
                    and second.name.casefold() == model_name.casefold()
                    and _contains_model_file(second)
                ):
                    return second
    except OSError:
        return None
    return None


def discover_model_profiles(env: dict[str, str]) -> list[dict[str, Any]]:
    current_text = env.get("VTS_MODEL_DIR", "")
    current = Path(current_text) if current_text else None
    models_root = _find_models_root(current)
    profiles: list[dict[str, Any]] = []
    for path in sorted(MODEL_SETTINGS_DIR.glob("*.json"), key=lambda item: item.name.casefold()):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(data, dict):
            continue
        model_name = str(data.get("model_name") or path.stem)
        model_dir = _resolve_model_dir(models_root, model_name, current)
        registry = data.get("action_registry", {})
        hotkeys = data.get("hotkeys", {}) if isinstance(data.get("hotkeys"), dict) else {}
        registry_files = [
            MODEL_SETTINGS_DIR / str(value)
            for key, value in registry.items()
            if key.endswith("_file") and isinstance(value, str)
        ] if isinstance(registry, dict) else []
        memory_text = str(data.get("memory_db", env.get("MEMORY_DB", "data/memory.sqlite3")))
        memory_path = Path(memory_text)
        if not memory_path.is_absolute():
            memory_path = ROOT / memory_path
        profiles.append(
            {
                "id": path.stem,
                "name": model_name,
                "description": str(data.get("description", "Live2D 模型配置")),
                "modelDir": str(model_dir or ""),
                "hint": str(data.get("vts_model_hint", model_name)),
                "memory": str(memory_path),
                "memoryReady": memory_path.exists(),
                "personaReady": bool(str(data.get("character_prompt", "")).strip()),
                "actionCount": len(hotkeys),
                "registryReady": bool(hotkeys) and (
                    not registry_files or all(item.is_file() for item in registry_files)
                ),
                "expressionCount": len(data.get("toggle_actions", ())) or len(hotkeys),
                "modelReady": model_dir is not None,
                "configPath": str(path),
            }
        )
    return profiles


class LiveConsoleBackend(QObject):
    statusChanged = Signal()
    selectedProfileChanged = Signal()
    configurationChanged = Signal()
    memoryChanged = Signal()
    diagnosticsChanged = Signal()
    bilibiliLoginChanged = Signal()
    apiSettingsRequested = Signal()
    logLine = Signal(str)
    toast = Signal(str, str)

    def __init__(self) -> None:
        super().__init__()
        self._env = _read_env_values(ENV_PATH)
        self._profiles = discover_model_profiles(self._env)
        current_name = Path(self._env.get("VTS_MODEL_DIR", "")).name
        self._selected_profile = next(
            (item["id"] for item in self._profiles if item["name"] == current_name),
            self._profiles[0]["id"] if self._profiles else "",
        )
        self._status = "idle"
        self._status_detail = "配置就绪，等待开播"
        self._process = QProcess(self)
        self._process.setProcessChannelMode(QProcess.MergedChannels)
        self._process.readyReadStandardOutput.connect(self._read_process_output)
        self._process.finished.connect(self._process_finished)
        self._process.errorOccurred.connect(self._process_error)
        self._process.stateChanged.connect(lambda _state: self.statusChanged.emit())
        self._maintenance_process = QProcess(self)
        self._maintenance_process.setProcessChannelMode(QProcess.MergedChannels)
        self._maintenance_process.readyReadStandardOutput.connect(
            self._read_maintenance_output
        )
        self._maintenance_process.finished.connect(self._maintenance_finished)
        self._maintenance_process.stateChanged.connect(
            lambda _state: self.statusChanged.emit()
        )
        self._control_port = 0
        self._active_prefix_cache_id = ""
        self._process_output_buffer = ""
        self._maintenance_output_buffer = ""
        self._bilibili_login_qr = ""
        self._memory_configuration_error = ""
        self._memory_summary: dict[str, Any] = {}
        self._diagnostics: dict[str, Any] = {}
        self._tts_volume = float(self._env.get("TTS_OUTPUT_VOLUME", "1"))
        self._song_volume = float(self._env.get("SONG_OUTPUT_VOLUME", "1"))
        self._pending_tts_volume = self._tts_volume
        self._pending_song_volume = self._song_volume
        self._volume_timer = QTimer(self)
        self._volume_timer.setSingleShot(True)
        self._volume_timer.setInterval(80)
        self._volume_timer.timeout.connect(self._flush_runtime_volumes)
        self._refresh_memory_summary()
        self._refresh_diagnostics("console_opened")

    @Property("QVariantList", constant=True)
    def modelProfiles(self) -> list[dict[str, Any]]:
        return self._profiles

    @Property("QVariantMap", notify=selectedProfileChanged)
    def selectedProfile(self) -> dict[str, Any]:
        return next(
            (profile for profile in self._profiles if profile["id"] == self._selected_profile),
            {},
        )

    @Property(str, notify=statusChanged)
    def status(self) -> str:
        return self._status

    @Property(str, notify=statusChanged)
    def statusDetail(self) -> str:
        return self._status_detail

    @Property(bool, notify=statusChanged)
    def isLive(self) -> bool:
        return (
            self._process.state() != QProcess.NotRunning
            and self._status != "maintaining"
        )

    @Property(bool, notify=statusChanged)
    def isMaintaining(self) -> bool:
        return (
            self._status == "maintaining"
            or self._maintenance_process.state() != QProcess.NotRunning
        )

    @Property(bool, notify=statusChanged)
    def canStartLive(self) -> bool:
        return (
            self._process.state() == QProcess.NotRunning
            and self._maintenance_process.state() == QProcess.NotRunning
        )

    @Property(bool, notify=bilibiliLoginChanged)
    def bilibiliLoginPending(self) -> bool:
        return bool(self._bilibili_login_qr)

    @Property(QUrl, notify=bilibiliLoginChanged)
    def bilibiliLoginQrUrl(self) -> QUrl:
        return (
            QUrl.fromLocalFile(self._bilibili_login_qr)
            if self._bilibili_login_qr else QUrl()
        )

    @Property(str, notify=configurationChanged)
    def llmProvider(self) -> str:
        return self._env.get("LLM_PROVIDER", "simulated")

    @Property(str, notify=configurationChanged)
    def llmModel(self) -> str:
        return self._env.get("ARK_MODEL", "doubao-seed-2-0-lite-260428")

    @Property(str, notify=configurationChanged)
    def ttsProvider(self) -> str:
        return self._env.get("TTS_PROVIDER", "aliyun_dashscope")

    @Property(str, notify=configurationChanged)
    def ttsModel(self) -> str:
        provider = self.ttsProvider
        if provider == "aliyun_dashscope":
            return self._env.get("ALIYUN_COSYVOICE_MODEL", "cosyvoice-v3-flash")
        if provider == "kokoro":
            return self._env.get("LOCAL_TTS_MODEL_FILE", "kokoro-v1.1-zh.onnx")
        if provider == "cosyvoice":
            return self._env.get("COSYVOICE_MODEL_DIR", "pretrained_models/Fun-CosyVoice3-0.5B")
        return f"{self._env.get('TTS_SERVICE_HOST', '127.0.0.1')}:{self._env.get('TTS_SERVICE_PORT', '8765')}"

    @Property(str, notify=configurationChanged)
    def ttsVoice(self) -> str:
        return (
            self._env.get("ALIYUN_COSYVOICE_VOICE", "longfeifei_v3")
            if self.ttsProvider == "aliyun_dashscope"
            else self._env.get("LOCAL_TTS_VOICE", "zf_001")
        )

    @Property(str, notify=configurationChanged)
    def chatProvider(self) -> str:
        return self._env.get("CHAT_INPUT_PROVIDER", "terminal")

    @Property(str, notify=configurationChanged)
    def roomId(self) -> str:
        return self._env.get("BILIBILI_ROOM_ID", "")

    @Property(int, notify=configurationChanged)
    def recentDialogueTurns(self) -> int:
        return max(
            2,
            min(
                10,
                self._token_count(
                    self._env.get("MEMORY_RECENT_DIALOGUE_TURNS", "2")
                ),
            ),
        )

    @Property(str, notify=configurationChanged)
    def uiTheme(self) -> str:
        value = self._env.get("UI_THEME", "default").strip().lower()
        return value if value in {"default", "day", "night"} else "default"

    @Property(str, notify=configurationChanged)
    def memoryModel(self) -> str:
        return self._env.get(
            "MEMORY_LLM_MODEL", "doubao-seed-2-0-mini-260428"
        )

    @Property(str, notify=configurationChanged)
    def arkBaseUrl(self) -> str:
        return self._env.get(
            "ARK_BASE_URL", "https://ark.cn-beijing.volces.com/api/v3"
        )

    @Property(str, notify=configurationChanged)
    def memoryBaseUrl(self) -> str:
        return self._env.get("MEMORY_LLM_BASE_URL", self.arkBaseUrl)

    @Property(bool, notify=configurationChanged)
    def arkApiConfigured(self) -> bool:
        return bool(self._env.get("ARK_API_KEY", "").strip())

    @Property(bool, notify=configurationChanged)
    def dashscopeApiConfigured(self) -> bool:
        return bool(self._env.get("DASHSCOPE_API_KEY", "").strip())

    @Property(bool, notify=configurationChanged)
    def memoryApiConfigured(self) -> bool:
        return bool(
            self._env.get("MEMORY_LLM_API_KEY", "").strip()
            or self._env.get("ARK_API_KEY", "").strip()
        )

    @Property(bool, notify=configurationChanged)
    def apiSetupComplete(self) -> bool:
        return not _missing_api_credentials(self._env)

    @Property(str, notify=memoryChanged)
    def memoryState(self) -> str:
        return str(self._memory_summary.get("state", "never"))

    @Property(str, notify=memoryChanged)
    def memoryDetail(self) -> str:
        state = self.memoryState
        if state == "completed":
            return (
                f"上次整理：{self._memory_summary.get('viewer_count', 0)} 位观众，"
                f"{self._memory_summary.get('change_count', 0)} 条变更"
            )
        if state in {"running", "pending"}:
            return "场次记忆正在整理"
        if state in {"failed", "pending_retry"}:
            return "上次整理未完成，可手动重试"
        return "尚无场次后整理记录"

    @Property(float, notify=configurationChanged)
    def ttsVolume(self) -> float:
        return self._tts_volume

    @Property(float, notify=configurationChanged)
    def songVolume(self) -> float:
        return self._song_volume

    @Property(str, notify=diagnosticsChanged)
    def diagnosticsText(self) -> str:
        return json.dumps(self._diagnostics, ensure_ascii=False, indent=2)

    @staticmethod
    def _short_response_id(value: Any) -> str:
        response_id = str(value or "").strip()
        if len(response_id) <= 28:
            return response_id or "无"
        return f"{response_id[:16]}…{response_id[-8:]}"

    @staticmethod
    def _token_count(value: Any) -> int:
        try:
            return max(0, int(value or 0))
        except (TypeError, ValueError):
            return 0

    def _diagnostics_summary(self) -> str:
        diagnostics = self._diagnostics
        cache = diagnostics.get("temporary_cache", {})
        turn = diagnostics.get("latest_live_turn") or {}
        request = turn.get("request") if isinstance(turn, dict) else {}
        request = request if isinstance(request, dict) else {}
        usage = cache.get("last_usage", {})
        usage = usage if isinstance(usage, dict) else {}

        input_tokens = self._token_count(usage.get("input_tokens"))
        cached_tokens = self._token_count(cache.get("last_cached_tokens"))
        if not cached_tokens:
            cached_tokens = self._find_cached_tokens(usage)
        uncached_tokens = max(0, input_tokens - cached_tokens)
        output_tokens = self._token_count(usage.get("output_tokens"))
        hit_rate = (
            f"{cached_tokens / input_tokens * 100:.1f}%"
            if input_tokens
            else "等待首条用量"
        )

        cache_root = str(cache.get("response_id") or "")
        request_root = str(request.get("previous_response_id") or "")
        same_root = bool(cache_root and request_root and cache_root == request_root)
        explicit = bool(cache.get("explicit_enabled"))
        deleted = bool(cache.get("delete_confirmed"))
        if cached_tokens and same_root:
            cache_state = "✅ 已命中角色前缀缓存"
        elif cached_tokens:
            cache_state = "⚠ 服务端报告缓存命中，但当前根 ID 需要核对"
        elif explicit:
            cache_state = "⏳ 角色前缀已创建，等待首条弹幕返回用量"
        elif deleted:
            cache_state = "✓ 本场角色前缀已在下播时删除"
        else:
            cache_state = "— 当前没有运行中的显式角色前缀"

        lines = [
            "【缓存命中】",
            f"状态：{cache_state}",
            "命中对象：角色 system 前缀（作为一个整体缓存）",
            "  • character_prompt：角色人设",
            "  • 固定中文口语回复规则",
            "  • n/h/m/s/q 紧凑动态字段协议与隔离规则",
            "  • <ACT:emotion.intent.intensity[.style]> 动作协议",
            "  • <MOTION:motion.intensity> 可见身体动作协议",
            "说明：方舟只返回整段前缀的 cached_tokens，不提供上述各部分的 token 拆分。",
            f"缓存根：{self._short_response_id(cache_root)}",
            f"本次请求引用：{self._short_response_id(request_root)}"
            + ("（与缓存根一致）" if same_root else ""),
        ]
        if input_tokens or output_tokens:
            lines.extend(
                [
                    "",
                    "【本次 Token 分解】",
                    f"主模型输入：{input_tokens} tokens",
                    f"  • 已缓存输入：{cached_tokens} tokens（{hit_rate}）",
                    f"  • 未缓存输入：{uncached_tokens} tokens"
                    "（n/h/m/s/q 动态 JSON、消息包装等）",
                    f"主模型输出：{output_tokens} tokens",
                ]
            )

        expire_at = self._token_count(cache.get("expire_at"))
        if expire_at:
            try:
                expire_text = datetime.fromtimestamp(expire_at).astimezone().strftime(
                    "%Y-%m-%d %H:%M:%S %Z"
                )
            except (OSError, OverflowError, ValueError):
                expire_text = str(expire_at)
            lines.extend(
                [
                    f"安全到期：{expire_text}",
                    "正常下播会立即删除；该时间只用于崩溃或断网后的费用上限。",
                ]
            )

        payload: dict[str, Any] = {}
        request_input = request.get("input", [])
        if isinstance(request_input, list) and request_input:
            first_input = request_input[0]
            if isinstance(first_input, dict):
                content = first_input.get("content", "")
                if isinstance(content, str):
                    try:
                        parsed = json.loads(content)
                    except json.JSONDecodeError:
                        parsed = {}
                    if isinstance(parsed, dict):
                        payload = parsed

        if turn:
            viewer = payload.get("viewer", {})
            viewer = viewer if isinstance(viewer, dict) else {}
            compact_schema = any(
                key in payload for key in ("n", "h", "m", "s", "q")
            )
            reply_context = turn.get("reply_context", {})
            reply_context = (
                reply_context if isinstance(reply_context, dict) else {}
            )
            nickname = str(
                payload.get("n")
                or viewer.get("nickname")
                or "未知"
            )
            message = str(
                payload.get("q")
                or payload.get("message")
                or turn.get("raw_danmaku")
                or ""
            )
            recent = (
                payload.get("h", [])
                if compact_schema
                else payload.get(
                    "recent_viewer_dialogue",
                    reply_context.get("recent_dialogue", []),
                )
            )
            memories = (
                payload.get("m", [])
                if compact_schema
                else payload.get(
                    "viewer_memories",
                    reply_context.get("viewer_memories", []),
                )
            )
            live_state = (
                payload.get("s", {})
                if compact_schema
                else payload.get(
                    "live_state",
                    reply_context.get("live_state", {}),
                )
            )
            owner_id = str(turn.get("owner_id") or "未知")
            lines.extend(
                [
                    "",
                    "【本次弹幕】",
                    f"观众昵称（已发送为 n）：{nickname}",
                    f"本地路由（未发送给 LLM）：{owner_id}；房间 {self.roomId}",
                    f"弹幕：{message or '无'}",
                    f"场次：{turn.get('session_id', '未知')}",
                    "",
                    "【本次新增发送、不会进入角色前缀缓存】",
                    "紧凑协议：n=昵称、h=最近对话、m=长期记忆、"
                    "s=非空公开直播状态、q=当前弹幕。",
                    "平台、UID、房间号只用于本地隔离与路由，不发送给 LLM。",
                    "",
                    "最近对话（仅当前 UID，跨场次回看 24 小时，"
                    f"最多 {self.recentDialogueTurns} 组；"
                    f"本次召回 {len(recent) if isinstance(recent, list) else 0} 组）：",
                ]
            )
            if isinstance(recent, list) and recent:
                for index, item in enumerate(recent, 1):
                    if isinstance(item, (list, tuple)) and len(item) >= 2:
                        viewer_text, assistant_text = item[0], item[1]
                    elif isinstance(item, dict):
                        viewer_text = item.get("viewer", "")
                        assistant_text = item.get("assistant", "")
                    else:
                        viewer_text, assistant_text = "", ""
                    lines.append(f"  {index}. 观众：{viewer_text}")
                    lines.append(f"     Nyx：{assistant_text}")
            else:
                lines.append("  无（该 UID 过去 24 小时内没有已完成对话）")

            lines.append(
                f"长期记忆（仅当前 UID，共 {len(memories) if isinstance(memories, list) else 0} 条）："
            )
            if isinstance(memories, list) and memories:
                for index, item in enumerate(memories, 1):
                    if isinstance(item, (list, tuple)) and len(item) >= 2:
                        memory_kind, memory_content = item[0], item[1]
                    elif isinstance(item, dict):
                        memory_kind = item.get("kind", "memory")
                        memory_content = item.get("content", "")
                    else:
                        memory_kind, memory_content = "memory", ""
                    lines.append(f"  {index}. [{memory_kind}] {memory_content}")
            else:
                lines.append("  无")

            if live_state:
                lines.append(
                    "公开直播状态："
                    + json.dumps(live_state, ensure_ascii=False, separators=(",", ":"))
                )
            else:
                lines.append("公开直播状态：无")
        else:
            lines.extend(
                [
                    "",
                    "【本次弹幕】",
                    "尚未收到进入主 LLM 的真实普通弹幕。",
                    "重置上下文不会发送 LLM 请求；开播并收到弹幕后这里会自动更新。",
                ]
            )
        return "\n".join(lines)

    @Property(str, notify=diagnosticsChanged)
    def diagnosticsSummaryText(self) -> str:
        return self._diagnostics_summary()

    @Property(str, notify=diagnosticsChanged)
    def temporaryCacheStatus(self) -> str:
        cache = self._diagnostics.get("temporary_cache", {})
        cached_tokens = self._token_count(cache.get("last_cached_tokens"))
        usage = cache.get("last_usage", {})
        usage = usage if isinstance(usage, dict) else {}
        input_tokens = self._token_count(usage.get("input_tokens"))
        if cache.get("explicit_enabled") and cached_tokens and input_tokens:
            rate = cached_tokens / input_tokens * 100
            return f"已命中 {cached_tokens}/{input_tokens} tokens（{rate:.1f}%）"
        if cache.get("explicit_enabled"):
            return "角色前缀已创建，等待首条用量"
        if cache.get("delete_confirmed"):
            return "已在下播时删除"
        if cached_tokens:
            return f"服务端报告命中 {cached_tokens} tokens"
        return "未显式启用（无临时缓存内容）"

    def _set_status(self, status: str, detail: str) -> None:
        self._status = status
        self._status_detail = detail
        self.statusChanged.emit()

    def _refresh_memory_summary(self) -> None:
        profile = self.selectedProfile
        if not profile:
            self._memory_summary = {}
            self.memoryChanged.emit()
            return
        store = MemoryStore(profile["memory"])
        try:
            self._memory_summary = store.latest_maintenance_summary(profile["name"])
        finally:
            store.close()
        self.memoryChanged.emit()

    def _refresh_diagnostics(self, phase: str = "manual_refresh") -> None:
        profile = self.selectedProfile
        memories: list[dict[str, Any]] = []
        sessions: list[dict[str, Any]] = []
        if profile:
            store = MemoryStore(profile["memory"])
            try:
                memories = [
                    dict(row)
                    for row in store.connection.execute(
                        """
                        SELECT id, scope, owner_id, kind, content, importance,
                               confidence, status, created_at, updated_at
                          FROM memories_v2
                         WHERE profile_id=? AND status='confirmed'
                         ORDER BY importance DESC, updated_at DESC
                         LIMIT 200
                        """,
                        (profile["name"],),
                    ).fetchall()
                ]
                sessions = [
                    dict(row)
                    for row in store.connection.execute(
                        """
                        SELECT id, room_id, state, started_at, ended_at
                          FROM live_sessions
                         WHERE profile_id=?
                         ORDER BY started_at DESC
                         LIMIT 5
                        """,
                        (profile["name"],),
                    ).fetchall()
                ]
            finally:
                store.close()
        previous_cache = self._diagnostics.get("temporary_cache", {})
        self._diagnostics = {
            "phase": phase,
            "truth_source": (
                "开播进程的 LIVE_INSPECT 事件；下方 request 仅在真实弹幕进入主 LLM 前更新"
            ),
            "reset_behavior": {
                "sends_to_llm": False,
                "description": (
                    "“首次开播 / 重置上下文”只保存角色、模型、动作和记忆库绑定，"
                    "不会调用 LLM，也不会清空 SQLite 长期记忆。"
                ),
            },
            "profile": profile.get("name", "") if profile else "",
            "memory_database": profile.get("memory", "") if profile else "",
            "confirmed_long_term_memories": memories,
            "recent_sessions": sessions,
            "latest_live_turn": self._diagnostics.get("latest_live_turn"),
            "temporary_cache": {
                "explicit_enabled": previous_cache.get("explicit_enabled", False),
                "configured_content": previous_cache.get("configured_content"),
                "response_id": previous_cache.get("response_id"),
                "expire_at": previous_cache.get("expire_at"),
                "delete_confirmed": previous_cache.get("delete_confirmed", False),
                "last_usage": previous_cache.get("last_usage", {}),
                "last_cached_tokens": previous_cache.get("last_cached_tokens", 0),
                "last_usage_message_id": previous_cache.get("last_usage_message_id"),
                "note": (
                    "重置上下文不会调用 LLM；一键开播创建角色 system 前缀缓存，"
                    "每条弹幕只携带 previous_response_id，以及当前 UID 在本地筛选出的"
                    " n/h/m/s/q 紧凑动态输入（不含平台、UID、房间标识）；"
                    "下播立即删除，expire_at 仅用于进程崩溃后的费用上限。"
                ),
            },
        }
        self.diagnosticsChanged.emit()

    @Slot()
    def refreshDiagnostics(self) -> None:
        self._refresh_diagnostics()

    @Slot(str)
    def setUiTheme(self, theme: str) -> None:
        normalized = theme.strip().lower()
        if normalized not in {"default", "day", "night"}:
            return
        self._env["UI_THEME"] = normalized
        _write_env_values(ENV_PATH, {"UI_THEME": normalized})
        self.configurationChanged.emit()

    @Slot(str)
    def selectProfile(self, profile_id: str) -> None:
        if not self.canStartLive:
            self.toast.emit("直播或记忆整理期间无法切换角色", "warning")
            return
        if any(item["id"] == profile_id for item in self._profiles):
            self._selected_profile = profile_id
            self.selectedProfileChanged.emit()
            self._refresh_memory_summary()
            self._refresh_diagnostics("profile_selected")

    @Slot(str, str)
    def setLlm(self, provider: str, model: str) -> None:
        self._env["LLM_PROVIDER"] = provider.strip()
        self._env["ARK_MODEL"] = model.strip()
        self.configurationChanged.emit()

    @Slot(str, str, str)
    def setTts(self, provider: str, model: str, voice: str) -> None:
        provider = provider.strip()
        self._env["TTS_PROVIDER"] = provider
        if provider == "aliyun_dashscope":
            self._env["ALIYUN_COSYVOICE_MODEL"] = model.strip()
            self._env["ALIYUN_COSYVOICE_VOICE"] = voice.strip()
        elif provider == "kokoro":
            self._env["LOCAL_TTS_MODEL_FILE"] = model.strip()
            self._env["LOCAL_TTS_VOICE"] = voice.strip()
        elif provider == "cosyvoice":
            self._env["COSYVOICE_MODEL_DIR"] = model.strip()
        self.configurationChanged.emit()

    @Slot(str, str)
    def setChat(self, provider: str, room_id: str) -> None:
        self._env["CHAT_INPUT_PROVIDER"] = provider.strip()
        self._env["BILIBILI_ROOM_ID"] = room_id.strip()
        self.configurationChanged.emit()

    @Slot(int)
    def setRecentDialogueTurns(self, turns: int) -> None:
        if not self.canStartLive:
            self.toast.emit("最近对话组数只能在开播前修改", "warning")
            return
        normalized = max(2, min(10, int(turns)))
        self._env["MEMORY_RECENT_DIALOGUE_TURNS"] = str(normalized)
        self.configurationChanged.emit()

    @Slot(float)
    def setTtsVolume(self, value: float) -> None:
        self._tts_volume = max(0.0, min(1.0, float(value)))
        self._pending_tts_volume = self._tts_volume
        self._env["TTS_OUTPUT_VOLUME"] = f"{self._tts_volume:.3f}"
        self.configurationChanged.emit()
        self._volume_timer.start()

    @Slot(float)
    def setSongVolume(self, value: float) -> None:
        self._song_volume = max(0.0, min(1.0, float(value)))
        self._pending_song_volume = self._song_volume
        self._env["SONG_OUTPUT_VOLUME"] = f"{self._song_volume:.3f}"
        self.configurationChanged.emit()
        self._volume_timer.start()

    @Slot()
    def prepareContext(self) -> None:
        profile = self.selectedProfile
        if not profile:
            self.toast.emit("没有可用的模型配置", "error")
            return
        if not profile["modelReady"]:
            self.toast.emit("未找到对应的 Live2D 模型目录", "error")
            return
        self._apply_profile(profile)
        self._save_operator_settings()
        summary = (
            f"已绑定人设、{profile['actionCount']} 个动作、"
            f"{profile['expressionCount']} 个表情与独立记忆库"
        )
        if self.isLive:
            summary += "；将在下次开播时重新载入"
        self._set_status(self._status, summary)
        self._refresh_diagnostics("context_reset")
        self.toast.emit("开播上下文已准备", "success")

    def _apply_profile(self, profile: dict[str, Any]) -> None:
        self._env["VTS_MODEL_DIR"] = str(profile["modelDir"])
        self._env["VTS_MODEL_HINT"] = str(profile["hint"])
        self._env["VTS_MODEL_SETTINGS_DIR"] = "data/vts_models"

    def _save_operator_settings(self) -> None:
        keys = {
            "VTS_MODEL_DIR",
            "VTS_MODEL_HINT",
            "VTS_MODEL_SETTINGS_DIR",
            "LLM_PROVIDER",
            "ARK_MODEL",
            "ARK_PREFIX_CACHE_MAX_SECONDS",
            "TTS_PROVIDER",
            "ALIYUN_COSYVOICE_MODEL",
            "ALIYUN_COSYVOICE_VOICE",
            "LOCAL_TTS_MODEL_FILE",
            "LOCAL_TTS_VOICE",
            "COSYVOICE_MODEL_DIR",
            "CHAT_INPUT_PROVIDER",
            "BILIBILI_ROOM_ID",
            "TTS_OUTPUT_VOLUME",
            "SONG_OUTPUT_VOLUME",
            "MEMORY_LLM_MODEL",
            "MEMORY_LLM_THINKING",
            "MEMORY_LLM_MAX_OUTPUT_TOKENS",
            "MEMORY_LLM_MAX_MESSAGES",
            "MEMORY_LLM_MAX_INPUT_CHARS",
            "MEMORY_LLM_MIN_CONFIDENCE",
            "MEMORY_AUTO_MAINTAIN",
            "MEMORY_RECENT_DIALOGUE_TURNS",
            "MEMORY_RECALL_LIMIT",
            "UI_THEME",
        }
        _write_env_values(ENV_PATH, {key: self._env[key] for key in keys if key in self._env})

    @Slot(str, str, str, str, str, result=bool)
    def saveApiSettings(
        self,
        ark_api_key: str,
        dashscope_api_key: str,
        memory_api_key: str,
        ark_base_url: str,
        memory_model: str,
    ) -> bool:
        """Persist credentials; blank key fields retain already saved values."""
        replacements = {
            "ARK_API_KEY": ark_api_key.strip(),
            "DASHSCOPE_API_KEY": dashscope_api_key.strip(),
            "MEMORY_LLM_API_KEY": memory_api_key.strip(),
        }
        for key, value in replacements.items():
            if value:
                self._env[key] = value
        base_url = ark_base_url.strip()
        model = memory_model.strip()
        if base_url:
            self._env["ARK_BASE_URL"] = base_url.rstrip("/")
            self._env["MEMORY_LLM_BASE_URL"] = base_url.rstrip("/")
        if model:
            self._env["MEMORY_LLM_MODEL"] = model
        try:
            _write_env_values(
                ENV_PATH,
                {key: self._env[key] for key in API_SETTING_KEYS if key in self._env},
            )
        except (OSError, ValueError) as exc:
            self.toast.emit(f"API 设置保存失败：{exc}", "error")
            return False
        self.configurationChanged.emit()
        missing = _missing_api_credentials(self._env)
        if missing:
            self.toast.emit(f"仍需填写：{'、'.join(missing)}", "warning")
            return False
        self.toast.emit("API 设置已安全保存到本机 .env", "success")
        return True

    @Slot()
    def openApiSettings(self) -> None:
        self.apiSettingsRequested.emit()

    @Slot()
    def saveSettings(self) -> None:
        self._save_operator_settings()
        self.toast.emit("配置已保存", "success")

    @staticmethod
    def _free_port() -> int:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.bind(("127.0.0.1", 0))
            return int(sock.getsockname()[1])

    @Slot()
    def startLive(self) -> None:
        if not self.canStartLive:
            return
        profile = self.selectedProfile
        if not profile or not profile.get("modelReady"):
            self.toast.emit("请先选择一个已安装的 Live2D 模型", "error")
            return
        missing_credentials = _missing_api_credentials(self._env)
        if missing_credentials:
            self.toast.emit(
                f"开播前请填写：{'、'.join(missing_credentials)}", "warning"
            )
            self.apiSettingsRequested.emit()
            return
        self._apply_profile(profile)
        self._save_operator_settings()
        self._set_bilibili_login_qr("")
        self._control_port = self._free_port()
        process_env = QProcessEnvironment.systemEnvironment()
        for key, value in self._env.items():
            process_env.insert(key, value)
        process_env.insert("UI_CONTROL_PORT", str(self._control_port))
        process_env.insert("PYTHONIOENCODING", "utf-8")
        self._process.setProcessEnvironment(process_env)
        self._process.setWorkingDirectory(str(ROOT))
        self._set_status("starting", "正在连接模型与服务…")
        self._refresh_diagnostics("live_starting")
        self.logLine.emit("— 新直播会话 —")
        self._process.start(
            sys.executable,
            ["-u", str(ROOT / "scripts" / "run_interactive_live.py")],
        )

    @Slot()
    def stopLive(self) -> None:
        if not self.isLive:
            return
        self._set_status("stopping", "正在安全结束直播链路…")
        self._send_control({"command": "shutdown"})
        QTimer.singleShot(15000, self._force_stop_if_needed)

    def _force_stop_if_needed(self) -> None:
        if self._status == "stopping" and self._process.state() != QProcess.NotRunning:
            self._process.terminate()
            QTimer.singleShot(
                1500,
                lambda: self._process.kill()
                if self._status == "stopping"
                and self._process.state() != QProcess.NotRunning
                else None,
            )

    @Slot()
    def maintainMemory(self) -> None:
        if not self.canStartLive:
            self.toast.emit("请先结束直播或等待当前整理完成", "warning")
            return
        profile = self.selectedProfile
        if not profile:
            self.toast.emit("没有可用的角色记忆库", "error")
            return
        if not (
            self._env.get("MEMORY_LLM_API_KEY", "")
            or self._env.get("ARK_API_KEY", "")
        ):
            self.toast.emit("未配置记忆模型 API Key", "error")
            return
        process_env = QProcessEnvironment.systemEnvironment()
        for key, value in self._env.items():
            process_env.insert(key, value)
        process_env.insert("PYTHONIOENCODING", "utf-8")
        self._maintenance_process.setProcessEnvironment(process_env)
        self._maintenance_process.setWorkingDirectory(str(ROOT))
        self._set_status("maintaining", "正在整理最近一场未完成记忆…")
        self.logLine.emit("— 手动场次记忆整理 —")
        self._maintenance_process.start(
            sys.executable,
            [
                "-u",
                str(ROOT / "scripts" / "run_memory_maintenance.py"),
                "--database",
                str(profile["memory"]),
                "--profile",
                str(profile["name"]),
            ],
        )

    def _send_control(self, payload: dict[str, Any]) -> None:
        port = self._control_port
        if not port:
            return

        def send() -> None:
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=0.4) as conn:
                    conn.sendall(json.dumps(payload).encode("utf-8") + b"\n")
                    conn.recv(1024)
            except OSError:
                pass

        threading.Thread(target=send, name="ui-runtime-control", daemon=True).start()

    def _flush_runtime_volumes(self) -> None:
        if not self.isLive:
            return
        self._send_control({"command": "set_tts_volume", "value": self._pending_tts_volume})
        self._send_control({"command": "set_song_volume", "value": self._pending_song_volume})

    def _set_bilibili_login_qr(self, path: str) -> None:
        normalized = str(Path(path).resolve()) if path else ""
        if normalized == self._bilibili_login_qr:
            return
        self._bilibili_login_qr = normalized
        self.bilibiliLoginChanged.emit()

    def _handle_memory_api_configuration_error(self, line: str) -> None:
        code = "Unknown"
        for field in line.split():
            if field.startswith("code="):
                code = field.split("=", 1)[1]
                break
        self._memory_configuration_error = code
        if code in {"AccessDenied", "ModelNotOpen"}:
            detail = (
                "当前账号无权使用所选记忆模型；请开通该模型，"
                "或在 API 设置中改用主回复模型"
            )
        else:
            detail = "记忆模型配置不可用，请检查 API Key、端点和模型 ID"
        self._set_status("error", detail)
        self.toast.emit(detail, "error")

    def _read_process_output(self) -> None:
        chunk = bytes(self._process.readAllStandardOutput()).decode(
            "utf-8", errors="replace"
        )
        text = self._process_output_buffer + chunk
        lines = text.split("\n")
        self._process_output_buffer = lines.pop()
        for raw in lines:
            line = raw.strip()
            if not line:
                continue
            self.logLine.emit(line)
            if "LIVE_INSPECT " in line:
                payload_text = line.split("LIVE_INSPECT ", 1)[1].strip()
                try:
                    event = json.loads(payload_text)
                except json.JSONDecodeError:
                    event = {}
                if event.get("event") == "llm_request":
                    self._diagnostics["phase"] = "real_live_turn"
                    self._diagnostics["latest_live_turn"] = event
                    cache = self._diagnostics.setdefault("temporary_cache", {})
                    cache["last_usage"] = {}
                    cache["last_cached_tokens"] = 0
                    cache["last_usage_message_id"] = None
                    self.diagnosticsChanged.emit()
                elif event.get("event") == "llm_usage":
                    usage = event.get("usage", {})
                    cache = self._diagnostics.setdefault("temporary_cache", {})
                    cache["last_usage"] = usage
                    cache["last_cached_tokens"] = self._find_cached_tokens(usage)
                    cache["last_usage_message_id"] = event.get("message_id")
                    self.diagnosticsChanged.emit()
                elif event.get("event") == "prefix_cache_create_request":
                    self._diagnostics["phase"] = "prefix_cache_creating"
                    self._diagnostics["prefix_cache_creation"] = event
                    self.diagnosticsChanged.emit()
                elif event.get("event") == "prefix_cache_created":
                    self._active_prefix_cache_id = str(event.get("response_id", ""))
                    cache = self._diagnostics.setdefault("temporary_cache", {})
                    cache.update(
                        {
                            "explicit_enabled": True,
                            "configured_content": (
                                "角色 system：人设、固定回复规则、"
                                "紧凑动态字段协议、情绪动作协议、"
                                "可见身体动作协议"
                            ),
                            "response_id": self._active_prefix_cache_id,
                            "expire_at": event.get("expire_at"),
                            "delete_confirmed": False,
                            "creation_usage": event.get("usage", {}),
                            "last_usage": {},
                            "last_cached_tokens": 0,
                            "last_usage_message_id": None,
                        }
                    )
                    self._diagnostics["phase"] = "prefix_cache_ready"
                    self.diagnosticsChanged.emit()
                elif event.get("event") == "prefix_cache_deleted":
                    self._active_prefix_cache_id = ""
                    cache = self._diagnostics.setdefault("temporary_cache", {})
                    cache.update(
                        {
                            "explicit_enabled": False,
                            "response_id": None,
                            "delete_confirmed": bool(event.get("deleted", False)),
                        }
                    )
                    self._diagnostics["phase"] = "prefix_cache_deleted"
                    self.diagnosticsChanged.emit()
                elif event.get("event") == "prefix_cache_delete_failed":
                    self._diagnostics["phase"] = "prefix_cache_delete_failed"
                    self._diagnostics["prefix_cache_delete_error"] = event.get("error", "")
                    self.diagnosticsChanged.emit()
            elif "BILIBILI_LOGIN_QR path=" in line:
                qr_path = line.split("BILIBILI_LOGIN_QR path=", 1)[1].strip()
                self._set_bilibili_login_qr(qr_path)
                self._set_status("connecting", "Bilibili 未登录，请使用手机客户端扫码")
                self.toast.emit("请扫码登录 Bilibili 后继续开播", "warning")
            elif "BILIBILI_LOGIN scanned" in line:
                self._set_status("connecting", "二维码已扫描，请在手机上确认登录")
            elif "BILIBILI_LOGIN_SUCCESS" in line:
                self._set_bilibili_login_qr("")
                self._set_status("connecting", "Bilibili 登录成功，正在连接弹幕…")
                self.toast.emit("Bilibili 登录成功", "success")
            elif "UI control ready" in line:
                self._set_status("warming", "控制通道已连接，正在预热 TTS…")
            elif "TTS ready" in line:
                self._set_status("connecting", "语音已就绪，正在连接 VTube Studio…")
            elif "VTS connected and authenticated" in line:
                self._set_status("live", "直播链路运行中")
            elif "MEMORY_MAINTENANCE started" in line:
                self._set_status("maintaining", "直播已结束，正在整理本场长期记忆…")
            elif "MEMORY_MAINTENANCE progress=" in line:
                progress = line.split("progress=", 1)[1].split(" ", 1)[0]
                self._set_status("maintaining", f"正在整理观众记忆 {progress}")
            elif "MEMORY_MAINTENANCE completed" in line:
                self._set_status("maintaining", "记忆整理完成，正在提交并关闭场次…")
            elif (
                "MEMORY_MAINTENANCE failed" in line
                or "MEMORY_MAINTENANCE automatic run failed" in line
            ):
                self.toast.emit("本场记忆整理失败，原始记录已保留，可手动重试", "error")
            elif "MEMORY_API_CONFIGURATION_ERROR" in line:
                self._handle_memory_api_configuration_error(line)

    @staticmethod
    def _find_cached_tokens(value: Any) -> int:
        if isinstance(value, dict):
            for key, item in value.items():
                if key in {"cached_tokens", "cache_read_input_tokens"}:
                    try:
                        return int(item)
                    except (TypeError, ValueError):
                        return 0
                found = LiveConsoleBackend._find_cached_tokens(item)
                if found:
                    return found
        elif isinstance(value, list):
            for item in value:
                found = LiveConsoleBackend._find_cached_tokens(item)
                if found:
                    return found
        return 0

    def _read_maintenance_output(self) -> None:
        chunk = bytes(
            self._maintenance_process.readAllStandardOutput()
        ).decode("utf-8", errors="replace")
        text = self._maintenance_output_buffer + chunk
        lines = text.split("\n")
        self._maintenance_output_buffer = lines.pop()
        for raw in lines:
            line = raw.strip()
            if line:
                self.logLine.emit(line)
            if "MEMORY_MAINTENANCE progress=" in line:
                progress = line.split("progress=", 1)[1].split(" ", 1)[0]
                self._set_status("maintaining", f"正在整理观众记忆 {progress}")
            elif "MEMORY_API_CONFIGURATION_ERROR" in line:
                self._handle_memory_api_configuration_error(line)

    def _process_finished(self, exit_code: int, _status: QProcess.ExitStatus) -> None:
        if self._process_output_buffer.strip():
            self.logLine.emit(self._process_output_buffer.strip())
        self._process_output_buffer = ""
        self._control_port = 0
        self._delete_orphaned_prefix_cache()
        self._set_bilibili_login_qr("")
        self._refresh_memory_summary()
        if self._memory_configuration_error:
            self.apiSettingsRequested.emit()
            self._memory_configuration_error = ""
        elif exit_code == 0:
            self._set_status("idle", self.memoryDetail)
        else:
            self._set_status("error", f"直播进程异常退出（代码 {exit_code}）")
            self.toast.emit("直播进程异常退出，请查看运行日志", "error")

    def _delete_orphaned_prefix_cache(self) -> None:
        """UI-side cleanup for a child process killed before its finally block."""
        response_id = self._active_prefix_cache_id
        api_key = self._env.get("ARK_API_KEY", "").strip()
        base_url = self._env.get(
            "ARK_BASE_URL", "https://ark.cn-beijing.volces.com/api/v3"
        ).rstrip("/")
        if not response_id or not api_key:
            return

        def delete() -> None:
            encoded_id = urllib.parse.quote(response_id, safe="")
            request = urllib.request.Request(
                f"{base_url}/responses/{encoded_id}",
                method="DELETE",
                headers={"Authorization": f"Bearer {api_key}"},
            )
            deleted = False
            try:
                with urllib.request.urlopen(request, timeout=10):
                    deleted = True
            except urllib.error.HTTPError as exc:
                deleted = exc.code == 404
            except OSError:
                deleted = False
            if deleted and self._active_prefix_cache_id == response_id:
                self._active_prefix_cache_id = ""
                cache = self._diagnostics.setdefault("temporary_cache", {})
                cache.update(
                    {
                        "explicit_enabled": False,
                        "response_id": None,
                        "delete_confirmed": True,
                    }
                )
                self.logLine.emit("方舟角色前缀缓存已由控制台补偿删除")
                self.diagnosticsChanged.emit()
            elif not deleted:
                self.logLine.emit(
                    "方舟角色前缀缓存补偿删除失败；将由 expire_at 自动到期"
                )

        threading.Thread(
            target=delete, name="ui-prefix-cache-cleanup", daemon=True
        ).start()

    def _maintenance_finished(
        self, exit_code: int, _status: QProcess.ExitStatus,
    ) -> None:
        if self._maintenance_output_buffer.strip():
            self.logLine.emit(self._maintenance_output_buffer.strip())
        self._maintenance_output_buffer = ""
        self._refresh_memory_summary()
        if self._memory_configuration_error:
            self.apiSettingsRequested.emit()
            self._memory_configuration_error = ""
        elif exit_code == 0:
            self._set_status("idle", self.memoryDetail)
            self.toast.emit("场次记忆整理完成", "success")
        else:
            self._set_status("error", "记忆整理失败，可查看日志后重试")
            self.toast.emit("记忆整理失败，原始场次记录仍保留", "error")

    def _process_error(self, _error: QProcess.ProcessError) -> None:
        if self._process.state() == QProcess.NotRunning:
            self._set_status("error", self._process.errorString())


def main() -> int:
    os.environ.setdefault("QT_QUICK_CONTROLS_STYLE", "Basic")
    app = QGuiApplication(sys.argv)
    app.setApplicationName("Nyx Live 0.5")
    app.setOrganizationName("AI VTuber Project")
    engine = QQmlApplicationEngine()
    backend = LiveConsoleBackend()
    action_tuner = ActionTunerBackend(
        MODEL_SETTINGS_DIR,
        preview_allowed=lambda: not backend.isLive,
    )
    engine.rootContext().setContextProperty("liveBackend", backend)
    engine.rootContext().setContextProperty("actionTunerBackend", action_tuner)
    qml_path = Path(__file__).resolve().parent / "ui" / "LiveConsole.qml"
    engine.load(QUrl.fromLocalFile(str(qml_path)))
    if not engine.rootObjects():
        return 1
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
