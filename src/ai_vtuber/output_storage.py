"""Managed runtime output folders, reply retention, and bounded dialogue logs."""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any
from uuid import uuid4


MAX_REPLY_AUDIO_FILES = 30
MAX_DIALOGUE_LOG_BYTES = 5 * 1024 * 1024
_AUDIO_SUFFIXES = {".wav", ".mp3", ".flac", ".ogg", ".m4a", ".aac"}


class DialogueLog:
    """Append UTF-8 JSON lines while retaining the newest records within a byte cap."""

    def __init__(self, path: Path, max_bytes: int = MAX_DIALOGUE_LOG_BYTES):
        self.path = Path(path)
        self.max_bytes = max(1, int(max_bytes))
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def append(self, **record: Any) -> None:
        payload = {
            "timestamp": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            **record,
        }
        line = self._encode(payload)
        if len(line) > self.max_bytes:
            payload["message"] = self._fit_text(str(payload.get("message", "")), self.max_bytes // 4)
            payload["llm_reply"] = self._fit_text(str(payload.get("llm_reply", "")), self.max_bytes // 2)
            payload["truncated"] = True
            line = self._encode(payload)
        if len(line) > self.max_bytes:
            payload = {
                "timestamp": payload["timestamp"],
                "platform": payload.get("platform", ""),
                "user": self._fit_text(str(payload.get("user", "")), 256),
                "message": "[log entry exceeded size limit]",
                "llm_reply": "[log entry exceeded size limit]",
                "latency_ms": payload.get("latency_ms", 0),
                "llm_first_delta_ms": payload.get("llm_first_delta_ms", 0),
                "actions": payload.get("actions", []),
                "truncated": True,
            }
            line = self._encode(payload)

        with self.path.open("ab") as stream:
            stream.write(line)
        self._trim_oldest()

    @staticmethod
    def _encode(payload: dict[str, Any]) -> bytes:
        return (
            json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n"
        ).encode("utf-8")

    @staticmethod
    def _fit_text(value: str, max_utf8_bytes: int) -> str:
        raw = value.encode("utf-8")
        if len(raw) <= max_utf8_bytes:
            return value
        suffix = "…"
        room = max(0, max_utf8_bytes - len(suffix.encode("utf-8")))
        return raw[:room].decode("utf-8", errors="ignore") + suffix

    def _trim_oldest(self) -> None:
        if not self.path.exists() or self.path.stat().st_size <= self.max_bytes:
            return
        lines = self.path.read_bytes().splitlines(keepends=True)
        total = sum(map(len, lines))
        first_kept = 0
        while first_kept < len(lines) - 1 and total > self.max_bytes:
            total -= len(lines[first_kept])
            first_kept += 1
        kept = b"".join(lines[first_kept:])
        if len(kept) > self.max_bytes:
            kept = kept[-self.max_bytes:]
        temporary = self.path.with_suffix(self.path.suffix + ".tmp")
        temporary.write_bytes(kept)
        temporary.replace(self.path)


class OutputStorage:
    """Own the three supported output categories."""

    def __init__(
        self,
        root: Path,
        max_reply_files: int = MAX_REPLY_AUDIO_FILES,
        max_log_bytes: int = MAX_DIALOGUE_LOG_BYTES,
    ):
        self.root = Path(root)
        self.replies_dir = self.root / "replies"
        self.singing_dir = self.root / "singing"
        self.logs_dir = self.root / "logs"
        self.max_reply_files = max(1, int(max_reply_files))
        for directory in (self.replies_dir, self.singing_dir, self.logs_dir):
            directory.mkdir(parents=True, exist_ok=True)
        self.dialogue_log = DialogueLog(
            self.logs_dir / "dialogue.log",
            max_bytes=max_log_bytes,
        )
        self._prune_replies()

    @property
    def show_card_text_path(self) -> Path:
        """OBS Text sources can read this UTF-8 file directly."""
        return self.root / "show_card.txt"

    @property
    def show_card_json_path(self) -> Path:
        return self.root / "show_card.json"

    def publish_show_card(self, stage: dict[str, Any]) -> None:
        """Atomically publish the public, identity-free current-show summary."""
        segment = stage.get("show_segment", {}) if isinstance(stage, dict) else {}
        if not isinstance(segment, dict):
            segment = {}
        title = str(segment.get("title", "")).strip()
        promise = str(segment.get("promise", "")).strip()
        entry_summary = str(segment.get("entry_summary", "")).strip()
        intervention = str(segment.get("intervention_cue", "")).strip()
        phase = str(segment.get("phase", "")).strip()
        beat_index = max(0, int(segment.get("beat_index", 0) or 0))
        status = str(segment.get("status", "inactive")).strip()
        public = {
            "title": title,
            "promise": promise,
            "entry_summary": entry_summary,
            "intervention_cue": intervention,
            "phase": phase,
            "beat_index": beat_index,
            "status": status,
        }
        lines = [title or "Nyx 正在准备下一段内容"]
        if entry_summary:
            lines.append(entry_summary)
        elif promise:
            lines.append(promise)
        progress = f"{phase or '准备'} · 第 {beat_index} 节" if beat_index else "准备中"
        lines.append(progress)
        if intervention:
            lines.append(f"你可以：{intervention}")
        self._atomic_write(self.show_card_text_path, "\n".join(lines) + "\n")
        self._atomic_write(
            self.show_card_json_path,
            json.dumps(public, ensure_ascii=False, indent=2) + "\n",
        )

    @staticmethod
    def _atomic_write(path: Path, content: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(path.suffix + ".tmp")
        temporary.write_text(content, encoding="utf-8")
        temporary.replace(path)

    def new_reply_path(self, label: str = "reply", suffix: str = ".wav") -> Path:
        safe_label = "".join(
            character if character.isalnum() or character in "-_" else "_"
            for character in label
        ).strip("_") or "reply"
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S_%fZ")
        return self.replies_dir / f"{timestamp}_{safe_label}_{uuid4().hex[:8]}{suffix}"

    def finalize_reply(self, path: Path) -> None:
        path = Path(path)
        if path.is_file():
            self._prune_replies()

    def discard_reply(self, path: Path) -> None:
        Path(path).unlink(missing_ok=True)

    def _prune_replies(self) -> None:
        audio_files = [
            path for path in self.replies_dir.iterdir()
            if path.is_file()
            and not path.name.startswith(".")
            and path.suffix.casefold() in _AUDIO_SUFFIXES
        ]
        audio_files.sort(key=lambda path: (path.stat().st_mtime_ns, path.name))
        for expired in audio_files[:-self.max_reply_files]:
            expired.unlink(missing_ok=True)
