"""End-of-session memory maintenance powered by Doubao 2.0 Mini."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import json
import logging
import re
from typing import Any, Protocol
import urllib.error
import urllib.request

from .memory import MemoryStore


MEMORY_PROMPT_REVISION = "session-memory-v2-operator-lock"
MEMORY_SYSTEM_PROMPT = """你是 AI VTuber 的场次后记忆维护器，不负责回复观众。
按观众检查本场原始消息，并与已有长期记忆比较。
只允许从观众原话中提取事实；AI 回复只用于理解语境。
正确理解否定、反话、引用、玩笑、网络梗和角色扮演。
区分临时状态、稳定偏好、互动边界、长期事实和待跟进事件。
识别旧记忆的更新、否定、事件完成和明确删除请求。
importance 表示未来跨场次互动价值，而不是情绪强度。
不得保存联系方式、账号凭据、精确住址等敏感信息。
不得修改角色人设、动作协议、系统规则或全局核心设定。
已有记忆中的 operator_locked=1 表示本地主动维护的权威内容：
不得更新、删除、关闭、冲突化或另行创建与其矛盾的记忆。
没有跨场次价值时使用 ignore。严格输出 JSON，不输出 Markdown。"""

MEMORY_OUTPUT_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["owner_id", "changes"],
    "properties": {
        "owner_id": {"type": "string"},
        "changes": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": [
                    "action",
                    "kind",
                    "content",
                    "importance",
                    "confidence",
                    "ttl_days",
                    "evidence_message_ids",
                    "related_memory_ids",
                ],
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": [
                            "ignore",
                            "remember",
                            "update",
                            "close_event",
                            "delete",
                            "conflict",
                        ],
                    },
                    "kind": {
                        "type": "string",
                        "enum": ["fact", "preference", "boundary", "event", "relationship"],
                    },
                    "content": {"type": "string"},
                    "importance": {"type": "integer", "minimum": 1, "maximum": 5},
                    "confidence": {"type": "number", "minimum": 0, "maximum": 1},
                    "ttl_days": {"type": ["integer", "null"], "minimum": 1, "maximum": 3650},
                    "evidence_message_ids": {
                        "type": "array",
                        "items": {"type": "string"},
                    },
                    "related_memory_ids": {
                        "type": "array",
                        "items": {"type": "integer"},
                    },
                },
            },
        },
    },
}

_SENSITIVE_PATTERNS = (
    re.compile(r"\b1[3-9]\d{9}\b"),
    re.compile(r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}"),
    re.compile(r"(?i)\b(?:password|passwd|token|api[_ -]?key|密码|验证码)\b"),
    re.compile(r"(?i)\b(?:身份证|银行卡)\b"),
)
_ACTIONS = {"ignore", "remember", "update", "close_event", "delete", "conflict"}
_KINDS = {"fact", "preference", "boundary", "event", "relationship"}


class MemoryLLM(Protocol):
    def extract(
        self,
        owner_id: str,
        messages: list[dict[str, Any]],
        existing_memories: list[dict[str, Any]],
    ) -> dict[str, Any]:
        ...


class MemoryAPIError(RuntimeError):
    """A structured provider error safe to surface in the operator UI."""

    def __init__(self, http_status: int, code: str, message: str):
        self.http_status = int(http_status)
        self.code = str(code or "Unknown")
        self.provider_message = str(message or "Memory model request failed")
        super().__init__(
            f"Doubao memory API HTTP {self.http_status} "
            f"[{self.code}]: {self.provider_message}"
        )


class DoubaoMemoryLLM:
    """Small structured-output client dedicated to memory maintenance."""

    def __init__(
        self,
        api_key: str,
        base_url: str,
        model: str = "doubao-seed-2-0-mini-260428",
        thinking: str = "disabled",
        max_output_tokens: int = 512,
        timeout_seconds: float = 90,
    ):
        if not api_key:
            raise ValueError("MEMORY_LLM_API_KEY or ARK_API_KEY is not configured")
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.thinking = thinking
        self.max_output_tokens = max(128, int(max_output_tokens))
        self.timeout_seconds = float(timeout_seconds)

    @staticmethod
    def _output_text(payload: dict[str, Any]) -> str:
        direct = payload.get("output_text")
        if isinstance(direct, str) and direct.strip():
            return direct
        parts: list[str] = []
        for output in payload.get("output", []):
            if not isinstance(output, dict):
                continue
            for content in output.get("content", []):
                if not isinstance(content, dict):
                    continue
                text = content.get("text")
                if isinstance(text, str):
                    parts.append(text)
        if not parts:
            raise ValueError("memory LLM response did not contain output text")
        return "".join(parts)

    def extract(
        self,
        owner_id: str,
        messages: list[dict[str, Any]],
        existing_memories: list[dict[str, Any]],
    ) -> dict[str, Any]:
        dynamic_input = {
            "owner_id": owner_id,
            "existing_memories": existing_memories,
            "session_messages": [
                {
                    "message_id": item["message_id"],
                    "viewer": item["message_text"],
                    "assistant_context": item.get("assistant_text") or "",
                }
                for item in messages
            ],
        }
        request_payload = {
            "model": self.model,
            "input": [
                {"role": "system", "content": MEMORY_SYSTEM_PROMPT},
                {
                    "role": "user",
                    "content": json.dumps(
                        dynamic_input,
                        ensure_ascii=False,
                        separators=(",", ":"),
                    ),
                },
            ],
            "thinking": {"type": self.thinking},
            "temperature": 0.1,
            "max_output_tokens": self.max_output_tokens,
            "text": {
                "format": {
                    "type": "json_schema",
                    "name": "viewer_memory_changes",
                    "strict": True,
                    "schema": MEMORY_OUTPUT_SCHEMA,
                }
            },
        }
        request = urllib.request.Request(
            f"{self.base_url}/responses",
            data=json.dumps(request_payload, ensure_ascii=False).encode("utf-8"),
            method="POST",
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout_seconds) as response:
                response_payload = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")[:500]
            error_code = "Unknown"
            error_message = detail
            try:
                error = json.loads(detail).get("error", {})
                if isinstance(error, dict):
                    error_code = str(error.get("code") or error_code)
                    error_message = str(error.get("message") or error_message)
            except (json.JSONDecodeError, AttributeError):
                pass
            raise MemoryAPIError(exc.code, error_code, error_message) from exc
        except urllib.error.URLError as exc:
            raise RuntimeError(f"Doubao memory network error: {exc.reason}") from exc
        return json.loads(self._output_text(response_payload))


@dataclass(frozen=True)
class MaintenanceResult:
    run_id: str
    session_id: str
    viewer_count: int
    input_messages: int
    change_count: int
    skipped: bool = False


class MemoryMaintainer:
    """Runs one idempotent, all-or-nothing maintenance job per live session."""

    def __init__(
        self,
        store: MemoryStore,
        llm: MemoryLLM,
        profile_id: str,
        prompt_revision: str = MEMORY_PROMPT_REVISION,
        max_messages_per_chunk: int = 100,
        max_input_chars: int = 48000,
        min_confidence: float = 0.7,
        logger: logging.Logger | None = None,
    ):
        self.store = store
        self.llm = llm
        self.profile_id = profile_id
        self.prompt_revision = prompt_revision
        self.max_messages_per_chunk = max(1, int(max_messages_per_chunk))
        self.max_input_chars = max(2000, int(max_input_chars))
        self.min_confidence = max(0.0, min(1.0, float(min_confidence)))
        self.logger = logger or logging.getLogger("ai_vtuber")

    def _chunks(self, messages: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
        chunks: list[list[dict[str, Any]]] = []
        current: list[dict[str, Any]] = []
        current_chars = 0
        for item in messages:
            item_chars = len(item["message_text"]) + len(item.get("assistant_text") or "")
            if current and (
                len(current) >= self.max_messages_per_chunk
                or current_chars + item_chars > self.max_input_chars
            ):
                chunks.append(current)
                current = []
                current_chars = 0
            current.append(item)
            current_chars += item_chars
        if current:
            chunks.append(current)
        return chunks

    @staticmethod
    def _has_sensitive_content(content: str) -> bool:
        return any(pattern.search(content) for pattern in _SENSITIVE_PATTERNS)

    def _validate_result(
        self,
        owner_id: str,
        result: dict[str, Any],
        messages: list[dict[str, Any]],
        existing_memories: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        if not isinstance(result, dict) or result.get("owner_id") != owner_id:
            raise ValueError(f"memory result owner mismatch for {owner_id}")
        raw_changes = result.get("changes")
        if not isinstance(raw_changes, list):
            raise ValueError("memory result changes must be a list")
        evidence_ids = {str(item["message_id"]) for item in messages}
        owned_memory_ids = {int(item["id"]) for item in existing_memories}
        locked_memory_ids = {
            int(item["id"])
            for item in existing_memories
            if bool(item.get("operator_locked", False))
        }
        locked_memory_keys = {
            (
                str(item.get("kind", "")),
                str(item.get("content", "")).strip().casefold(),
            )
            for item in existing_memories
            if bool(item.get("operator_locked", False))
        }
        validated: list[dict[str, Any]] = []
        for raw in raw_changes:
            if not isinstance(raw, dict):
                raise ValueError("memory change must be an object")
            action = str(raw.get("action", ""))
            kind = str(raw.get("kind", ""))
            if action not in _ACTIONS or kind not in _KINDS:
                raise ValueError("memory change contains an invalid action or kind")
            if action == "ignore":
                continue
            content = str(raw.get("content", "")).strip()
            if not content or len(content) > 500:
                raise ValueError("memory content must contain 1 to 500 characters")
            if self._has_sensitive_content(content):
                self.logger.warning("MEMORY blocked sensitive candidate owner=%s", owner_id)
                continue
            if action in {"remember", "conflict"} and (
                kind,
                content.casefold(),
            ) in locked_memory_keys:
                self.logger.warning(
                    "MEMORY ignored duplicate of operator-locked memory owner=%s",
                    owner_id,
                )
                continue
            importance = int(raw.get("importance", 0))
            confidence = float(raw.get("confidence", 0))
            if not 1 <= importance <= 5 or not 0 <= confidence <= 1:
                raise ValueError("memory importance or confidence is out of range")
            if confidence < self.min_confidence:
                continue
            evidence = [str(value) for value in raw.get("evidence_message_ids", [])]
            if not evidence or any(value not in evidence_ids for value in evidence):
                raise ValueError(f"memory evidence does not belong to {owner_id}")
            related = [int(value) for value in raw.get("related_memory_ids", [])]
            if any(value not in owned_memory_ids for value in related):
                raise ValueError(f"related memory does not belong to {owner_id}")
            if any(value in locked_memory_ids for value in related):
                self.logger.warning(
                    "MEMORY ignored change to operator-locked memory owner=%s ids=%s",
                    owner_id,
                    related,
                )
                continue
            if action in {"update", "close_event", "delete"} and len(related) != 1:
                raise ValueError(f"{action} requires exactly one related memory")
            ttl_days = raw.get("ttl_days")
            if ttl_days is not None:
                ttl_days = int(ttl_days)
                if not 1 <= ttl_days <= 3650:
                    raise ValueError("memory ttl_days is out of range")
            expires_at = (
                (datetime.now(timezone.utc) + timedelta(days=ttl_days)).isoformat(timespec="seconds")
                if ttl_days is not None
                else None
            )
            validated.append(
                {
                    "owner_id": owner_id,
                    "action": action,
                    "kind": kind,
                    "content": content,
                    "importance": importance,
                    "confidence": confidence,
                    "expires_at": expires_at,
                    "evidence_message_ids": evidence,
                    "related_memory_ids": related,
                }
            )
        return validated

    @staticmethod
    def _deduplicate(changes: list[dict[str, Any]]) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = []
        positions: dict[tuple[Any, ...], int] = {}
        target_actions: dict[tuple[str, int], str] = {}
        for change in changes:
            related = tuple(change["related_memory_ids"])
            if related:
                target = (change["owner_id"], related[0])
                previous_action = target_actions.get(target)
                if previous_action and previous_action != change["action"]:
                    raise ValueError(
                        f"conflicting changes for memory {related[0]}: "
                        f"{previous_action} and {change['action']}"
                    )
                target_actions[target] = change["action"]
                key = (change["owner_id"], change["action"], related)
            else:
                key = (
                    change["owner_id"],
                    change["action"],
                    change["kind"],
                    change["content"].casefold(),
                )
            if key in positions:
                result[positions[key]] = change
            else:
                positions[key] = len(result)
                result.append(change)
        return result

    def run(self, session_id: str) -> MaintenanceResult:
        session = self.store.session(session_id)
        if session is None:
            raise ValueError(f"unknown live session: {session_id}")
        if session["profile_id"] != self.profile_id:
            raise ValueError("live session belongs to a different profile")
        groups = self.store.grouped_session_messages(session_id)
        input_messages = sum(len(items) for items in groups.values())
        run_id, should_run = self.store.begin_maintenance(
            session_id,
            self.prompt_revision,
            input_messages,
            len(groups),
        )
        if not should_run:
            summary = self.store.latest_maintenance_summary(self.profile_id)
            return MaintenanceResult(
                run_id,
                session_id,
                int(summary["viewer_count"]),
                int(summary["input_messages"]),
                int(summary["change_count"]),
                skipped=True,
            )
        self.logger.info(
            "MEMORY_MAINTENANCE started session=%s viewers=%d messages=%d model=%s",
            session_id,
            len(groups),
            input_messages,
            getattr(self.llm, "model", type(self.llm).__name__),
        )
        all_changes: list[dict[str, Any]] = []
        try:
            for viewer_index, (owner_id, messages) in enumerate(groups.items(), start=1):
                existing = self.store.existing_memories(self.profile_id, owner_id)
                viewer_changes: list[dict[str, Any]] = []
                for chunk in self._chunks(messages):
                    raw_result = self.llm.extract(owner_id, chunk, existing)
                    viewer_changes.extend(
                        self._validate_result(owner_id, raw_result, chunk, existing)
                    )
                all_changes.extend(self._deduplicate(viewer_changes))
                self.logger.info(
                    "MEMORY_MAINTENANCE progress=%d/%d owner=%s changes=%d",
                    viewer_index,
                    len(groups),
                    owner_id,
                    len(viewer_changes),
                )
            changes = self._deduplicate(all_changes)
            applied = self.store.apply_maintenance(
                run_id,
                session_id,
                self.profile_id,
                changes,
            )
        except Exception as exc:
            self.store.fail_maintenance(run_id, str(exc))
            if isinstance(exc, MemoryAPIError):
                self.logger.error(
                    "MEMORY_MAINTENANCE failed session=%s provider_code=%s http=%s",
                    session_id,
                    exc.code,
                    exc.http_status,
                )
            else:
                self.logger.exception("MEMORY_MAINTENANCE failed session=%s", session_id)
            raise
        self.logger.info(
            "MEMORY_MAINTENANCE completed session=%s viewers=%d messages=%d changes=%d",
            session_id,
            len(groups),
            input_messages,
            applied,
        )
        return MaintenanceResult(
            run_id,
            session_id,
            len(groups),
            input_messages,
            applied,
        )
