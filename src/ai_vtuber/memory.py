"""UID-scoped live-session storage and durable viewer memory."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import re
import sqlite3
from typing import Any
from uuid import uuid4

from .chat_input import ChatMessage


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


RECENT_DIALOGUE_WINDOW_HOURS = 24
MEMORY_KINDS = {"fact", "preference", "boundary", "event", "relationship"}


def _query_terms(text: str) -> tuple[str, ...]:
    words = re.findall(r"[A-Za-z0-9_]{2,}|[\u4e00-\u9fff]{2,}", text.casefold())
    return tuple(dict.fromkeys(words))


@dataclass(frozen=True)
class Memory:
    id: int
    profile_id: str
    owner_id: str
    kind: str
    content: str
    importance: int
    confidence: float
    status: str
    created_at: str
    updated_at: str
    expires_at: str | None = None


class MemoryStore:
    """The single persistence path for live sessions and long-term memory."""

    def __init__(self, db_path: str | Path = "data/memory.sqlite3"):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(self.db_path, check_same_thread=False)
        self.connection.row_factory = sqlite3.Row
        self.connection.execute("PRAGMA foreign_keys = ON")
        self._init_schema()

    def _init_schema(self) -> None:
        self.connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS live_sessions (
                id TEXT PRIMARY KEY,
                profile_id TEXT NOT NULL,
                room_id TEXT NOT NULL,
                state TEXT NOT NULL CHECK(
                    state IN ('live', 'ended', 'interrupted', 'maintaining', 'maintained')
                ),
                memory_snapshot_at TEXT NOT NULL,
                started_at TEXT NOT NULL,
                ended_at TEXT
            );

            CREATE TABLE IF NOT EXISTS live_messages (
                message_id TEXT PRIMARY KEY,
                session_id TEXT NOT NULL,
                platform TEXT NOT NULL,
                room_id TEXT NOT NULL,
                user_id TEXT NOT NULL,
                nickname TEXT NOT NULL,
                message_text TEXT NOT NULL,
                assistant_text TEXT,
                created_at TEXT NOT NULL,
                replied_at TEXT,
                FOREIGN KEY(session_id) REFERENCES live_sessions(id)
            );
            CREATE INDEX IF NOT EXISTS idx_live_messages_owner
                ON live_messages(session_id, platform, user_id, created_at);
            CREATE INDEX IF NOT EXISTS idx_live_messages_viewer_time
                ON live_messages(platform, user_id, created_at DESC);
            CREATE INDEX IF NOT EXISTS idx_live_sessions_profile
                ON live_sessions(profile_id, started_at DESC);

            CREATE TABLE IF NOT EXISTS memories_v2 (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                profile_id TEXT NOT NULL,
                scope TEXT NOT NULL CHECK(scope IN ('global', 'room', 'user')),
                owner_id TEXT NOT NULL,
                kind TEXT NOT NULL CHECK(
                    kind IN ('fact', 'preference', 'boundary', 'event', 'relationship')
                ),
                content TEXT NOT NULL,
                importance INTEGER NOT NULL CHECK(importance BETWEEN 1 AND 5),
                confidence REAL NOT NULL CHECK(confidence BETWEEN 0 AND 1),
                status TEXT NOT NULL CHECK(
                    status IN ('confirmed', 'conflicted', 'archived', 'deleted')
                ),
                source_session_id TEXT NOT NULL,
                source_message_ids_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                expires_at TEXT,
                supersedes_id INTEGER,
                recall_count INTEGER NOT NULL DEFAULT 0,
                operator_locked INTEGER NOT NULL DEFAULT 0
            );
            CREATE INDEX IF NOT EXISTS idx_memories_owner
                ON memories_v2(profile_id, owner_id, status, importance DESC);

            CREATE TABLE IF NOT EXISTS live_memory_snapshots (
                session_id TEXT NOT NULL,
                memory_id INTEGER NOT NULL,
                profile_id TEXT NOT NULL,
                owner_id TEXT NOT NULL,
                kind TEXT NOT NULL,
                content TEXT NOT NULL,
                importance INTEGER NOT NULL,
                confidence REAL NOT NULL,
                status TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                expires_at TEXT,
                PRIMARY KEY(session_id, memory_id),
                FOREIGN KEY(session_id) REFERENCES live_sessions(id)
            );
            CREATE INDEX IF NOT EXISTS idx_live_memory_snapshot_owner
                ON live_memory_snapshots(session_id, owner_id, importance DESC);

            CREATE TABLE IF NOT EXISTS memory_maintenance_runs (
                id TEXT PRIMARY KEY,
                session_id TEXT NOT NULL,
                prompt_revision TEXT NOT NULL,
                state TEXT NOT NULL CHECK(
                    state IN ('pending', 'running', 'pending_retry', 'completed', 'failed')
                ),
                checkpoint_json TEXT NOT NULL DEFAULT '{}',
                attempts INTEGER NOT NULL DEFAULT 0,
                started_at TEXT,
                completed_at TEXT,
                error_text TEXT,
                input_messages INTEGER NOT NULL DEFAULT 0,
                viewer_count INTEGER NOT NULL DEFAULT 0,
                change_count INTEGER NOT NULL DEFAULT 0,
                UNIQUE(session_id, prompt_revision)
            );

            CREATE TABLE IF NOT EXISTS memory_change_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                maintenance_run_id TEXT NOT NULL,
                owner_id TEXT NOT NULL,
                action TEXT NOT NULL,
                before_json TEXT,
                after_json TEXT,
                evidence_message_ids_json TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            """
        )
        columns = {
            str(row["name"])
            for row in self.connection.execute("PRAGMA table_info(memories_v2)")
        }
        if "operator_locked" not in columns:
            self.connection.execute(
                """
                ALTER TABLE memories_v2
                ADD COLUMN operator_locked INTEGER NOT NULL DEFAULT 0
                """
            )
        self.connection.commit()

    def start_session(self, profile_id: str, room_id: str) -> str:
        now = _now()
        self.connection.execute(
            """
            UPDATE live_sessions
               SET state='interrupted', ended_at=?
             WHERE profile_id=? AND room_id=? AND state='live'
            """,
            (now, profile_id, room_id),
        )
        session_id = f"live-{datetime.now(timezone.utc):%Y%m%dT%H%M%S}-{uuid4().hex[:8]}"
        self.connection.execute(
            """
            INSERT INTO live_sessions(
                id, profile_id, room_id, state, memory_snapshot_at, started_at
            ) VALUES (?, ?, ?, 'live', ?, ?)
            """,
            (session_id, profile_id, room_id, now, now),
        )
        self.connection.execute(
            """
            INSERT INTO live_memory_snapshots(
                session_id, memory_id, profile_id, owner_id, kind, content,
                importance, confidence, status, created_at, updated_at, expires_at
            )
            SELECT ?, id, profile_id, owner_id, kind, content, importance,
                   confidence, status, created_at, updated_at, expires_at
              FROM memories_v2
             WHERE profile_id=? AND status='confirmed'
               AND (expires_at IS NULL OR expires_at > ?)
            """,
            (session_id, profile_id, now),
        )
        self.connection.commit()
        return session_id

    def finish_session(self, session_id: str, interrupted: bool = False) -> None:
        self.connection.execute(
            """
            UPDATE live_sessions
               SET state=?, ended_at=?
             WHERE id=? AND state='live'
            """,
            ("interrupted" if interrupted else "ended", _now(), session_id),
        )
        self.connection.commit()

    def recover_interrupted_sessions(self, profile_id: str) -> int:
        cursor = self.connection.execute(
            """
            UPDATE live_sessions
               SET state='interrupted', ended_at=?
             WHERE profile_id=? AND state='live'
            """,
            (_now(), profile_id),
        )
        self.connection.commit()
        return int(cursor.rowcount)

    def record_message(self, message: ChatMessage) -> None:
        if not all((message.message_id, message.session_id, message.user_id)):
            raise ValueError("persisted chat messages require message_id, session_id, and user_id")
        self.connection.execute(
            """
            INSERT OR IGNORE INTO live_messages(
                message_id, session_id, platform, room_id, user_id, nickname,
                message_text, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                message.message_id,
                message.session_id,
                message.platform,
                message.room_id,
                message.user_id,
                message.user,
                message.text,
                _now(),
            ),
        )
        self.connection.commit()

    def record_reply(self, message_id: str, assistant_text: str) -> None:
        self.connection.execute(
            """
            UPDATE live_messages
               SET assistant_text=?, replied_at=?
             WHERE message_id=?
            """,
            (assistant_text.strip(), _now(), message_id),
        )
        self.connection.commit()

    def has_viewer_history(
        self, profile_id: str, platform: str, user_id: str,
    ) -> bool:
        """Check for prior dialogue without creating a memory or recall side effect."""
        row = self.connection.execute(
            """
            SELECT 1
              FROM live_messages AS m
              JOIN live_sessions AS s ON s.id=m.session_id
             WHERE s.profile_id=? AND m.platform=? AND m.user_id=?
             LIMIT 1
            """,
            (profile_id, platform, user_id),
        ).fetchone()
        return row is not None

    def recent_dialogue(
        self,
        message: ChatMessage,
        profile_id: str,
        limit: int = 2,
        window_hours: int = RECENT_DIALOGUE_WINDOW_HOURS,
    ) -> list[dict[str, str]]:
        now = datetime.now(timezone.utc)
        cutoff = (now - timedelta(hours=max(24, int(window_hours)))).isoformat(
            timespec="seconds"
        )
        current_time = now.isoformat(timespec="seconds")
        rows = self.connection.execute(
            """
            SELECT m.message_text, m.assistant_text
              FROM live_messages AS m
              JOIN live_sessions AS s ON s.id=m.session_id
             WHERE s.profile_id=? AND m.platform=? AND m.user_id=?
               AND m.assistant_text IS NOT NULL AND m.assistant_text != ''
               AND m.message_id != ?
               AND m.created_at >= ? AND m.created_at <= ?
             ORDER BY m.created_at DESC, m.rowid DESC
             LIMIT ?
            """,
            (
                profile_id,
                message.platform,
                message.user_id,
                message.message_id,
                cutoff,
                current_time,
                max(0, min(10, int(limit))),
            ),
        ).fetchall()
        return [
            {"viewer": row["message_text"], "assistant": row["assistant_text"]}
            for row in reversed(rows)
        ]

    def recall(
        self,
        profile_id: str,
        owner_id: str,
        query: str,
        session_id: str,
        limit: int = 5,
    ) -> list[Memory]:
        rows = self.connection.execute(
            """
            SELECT memory_id AS id, profile_id, owner_id, kind, content, importance, confidence,
                   status, created_at, updated_at, expires_at
              FROM live_memory_snapshots
             WHERE session_id=? AND profile_id=? AND owner_id=? AND status='confirmed'
               AND (expires_at IS NULL OR expires_at > ?)
             ORDER BY importance DESC, updated_at DESC
             LIMIT 50
            """,
            (session_id, profile_id, owner_id, _now()),
        ).fetchall()
        terms = _query_terms(query)

        def score(row: sqlite3.Row) -> tuple[int, int, str]:
            content = row["content"].casefold()
            matches = sum(term in content for term in terms)
            return matches, int(row["importance"]), row["updated_at"]

        selected = sorted(rows, key=score, reverse=True)[: max(0, int(limit))]
        ids = [int(row["id"]) for row in selected]
        if ids:
            self.connection.executemany(
                "UPDATE memories_v2 SET recall_count=recall_count+1 WHERE id=?",
                ((memory_id,) for memory_id in ids),
            )
            self.connection.commit()
        return [Memory(**dict(row)) for row in selected]

    def build_reply_context(
        self,
        message: ChatMessage,
        profile_id: str,
        recent_turns: int = 2,
        memory_limit: int = 5,
    ) -> dict[str, Any]:
        session = self.connection.execute(
            "SELECT id, profile_id FROM live_sessions WHERE id=?",
            (message.session_id,),
        ).fetchone()
        if session is None:
            raise ValueError(f"unknown live session: {message.session_id}")
        if session["profile_id"] != profile_id:
            raise ValueError(
                f"session profile mismatch: {session['profile_id']} != {profile_id}"
            )
        memories = self.recall(
            profile_id,
            message.owner_id,
            message.text,
            message.session_id,
            limit=memory_limit,
        )
        return {
            "recent_dialogue": self.recent_dialogue(
                message,
                profile_id,
                recent_turns,
                window_hours=RECENT_DIALOGUE_WINDOW_HOURS,
            ),
            "viewer_memories": [
                {
                    "id": item.id,
                    "kind": item.kind,
                    "content": item.content,
                    "importance": item.importance,
                }
                for item in memories
            ],
            "live_state": {},
        }

    def session(self, session_id: str) -> dict[str, Any] | None:
        row = self.connection.execute(
            "SELECT * FROM live_sessions WHERE id=?",
            (session_id,),
        ).fetchone()
        return dict(row) if row else None

    def latest_maintainable_session(self, profile_id: str) -> str | None:
        row = self.connection.execute(
            """
            SELECT s.id
              FROM live_sessions s
             WHERE s.profile_id=? AND s.state IN ('ended', 'interrupted')
             ORDER BY COALESCE(s.ended_at, s.started_at) DESC
             LIMIT 1
            """,
            (profile_id,),
        ).fetchone()
        return str(row["id"]) if row else None

    def grouped_session_messages(self, session_id: str) -> dict[str, list[dict[str, Any]]]:
        rows = self.connection.execute(
            """
            SELECT message_id, platform, room_id, user_id, nickname,
                   message_text, assistant_text, created_at
              FROM live_messages
             WHERE session_id=?
             ORDER BY rowid
            """,
            (session_id,),
        ).fetchall()
        groups: dict[str, list[dict[str, Any]]] = {}
        for row in rows:
            item = dict(row)
            owner_id = f"{item['platform']}:{item['user_id']}"
            if str(item["user_id"]).startswith("anonymous:"):
                continue
            groups.setdefault(owner_id, []).append(item)
        return groups

    def existing_memories(self, profile_id: str, owner_id: str) -> list[dict[str, Any]]:
        rows = self.connection.execute(
            """
            SELECT id, kind, content, importance, confidence, status, expires_at,
                   operator_locked
              FROM memories_v2
             WHERE profile_id=? AND owner_id=?
               AND status IN ('confirmed', 'conflicted')
             ORDER BY importance DESC, updated_at DESC
            """,
            (profile_id, owner_id),
        ).fetchall()
        return [dict(row) for row in rows]

    def viewer_profiles(
        self,
        profile_id: str,
        search: str = "",
    ) -> list[dict[str, Any]]:
        """Aggregate the real viewer identity and memory records for one character."""
        rows = self.connection.execute(
            """
            WITH owners(owner_id) AS (
                SELECT DISTINCT m.platform || ':' || m.user_id
                  FROM live_messages AS m
                  JOIN live_sessions AS s ON s.id=m.session_id
                 WHERE s.profile_id=?
                UNION
                SELECT DISTINCT owner_id
                  FROM memories_v2
                 WHERE profile_id=?
            )
            SELECT
                owners.owner_id,
                COALESCE(
                    (
                        SELECT m.nickname
                          FROM live_messages AS m
                          JOIN live_sessions AS s ON s.id=m.session_id
                         WHERE s.profile_id=?
                           AND m.platform || ':' || m.user_id=owners.owner_id
                         ORDER BY m.created_at DESC, m.rowid DESC
                         LIMIT 1
                    ),
                    owners.owner_id
                ) AS nickname,
                (
                    SELECT COUNT(*)
                      FROM live_messages AS m
                      JOIN live_sessions AS s ON s.id=m.session_id
                     WHERE s.profile_id=?
                       AND m.platform || ':' || m.user_id=owners.owner_id
                ) AS message_count,
                (
                    SELECT MAX(m.created_at)
                      FROM live_messages AS m
                      JOIN live_sessions AS s ON s.id=m.session_id
                     WHERE s.profile_id=?
                       AND m.platform || ':' || m.user_id=owners.owner_id
                ) AS last_seen,
                (
                    SELECT COUNT(*)
                      FROM memories_v2 AS memory
                     WHERE memory.profile_id=?
                       AND memory.owner_id=owners.owner_id
                       AND memory.status IN ('confirmed', 'conflicted')
                ) AS memory_count
              FROM owners
             ORDER BY COALESCE(last_seen, '') DESC, nickname COLLATE NOCASE
            """,
            (profile_id, profile_id, profile_id, profile_id, profile_id, profile_id),
        ).fetchall()
        needle = str(search or "").strip().casefold()
        result = [dict(row) for row in rows]
        if needle:
            result = [
                item
                for item in result
                if needle in str(item["nickname"]).casefold()
                or needle in str(item["owner_id"]).casefold()
            ]
        return result

    def viewer_memories(
        self,
        profile_id: str,
        owner_id: str,
        include_inactive: bool = False,
    ) -> list[dict[str, Any]]:
        statuses = (
            ("confirmed", "conflicted", "archived", "deleted")
            if include_inactive
            else ("confirmed", "conflicted")
        )
        placeholders = ",".join("?" for _ in statuses)
        rows = self.connection.execute(
            f"""
            SELECT id, kind, content, importance, confidence, status,
                   source_session_id, created_at, updated_at, expires_at,
                   recall_count, operator_locked
              FROM memories_v2
             WHERE profile_id=? AND owner_id=?
               AND status IN ({placeholders})
             ORDER BY
                   CASE status
                       WHEN 'confirmed' THEN 0
                       WHEN 'conflicted' THEN 1
                       WHEN 'archived' THEN 2
                       ELSE 3
                   END,
                   importance DESC,
                   updated_at DESC
            """,
            (profile_id, owner_id, *statuses),
        ).fetchall()
        return [dict(row) for row in rows]

    @staticmethod
    def _validate_manual_memory(
        owner_id: str,
        kind: str,
        content: str,
        importance: int,
        confidence: float,
    ) -> tuple[str, str, int, float]:
        owner_id = str(owner_id or "").strip()
        kind = str(kind or "").strip()
        content = str(content or "").strip()
        importance = int(importance)
        confidence = float(confidence)
        if ":" not in owner_id:
            raise ValueError("viewer owner_id must include platform and UID")
        if kind not in MEMORY_KINDS:
            raise ValueError("invalid memory kind")
        if not 1 <= len(content) <= 500:
            raise ValueError("memory content must contain 1 to 500 characters")
        if not 1 <= importance <= 5:
            raise ValueError("memory importance must be between 1 and 5")
        if not 0 <= confidence <= 1:
            raise ValueError("memory confidence must be between 0 and 1")
        return kind, content, importance, confidence

    def _log_manual_change(
        self,
        owner_id: str,
        action: str,
        before: dict[str, Any] | None,
        after: dict[str, Any] | None,
        now: str,
    ) -> None:
        self.connection.execute(
            """
            INSERT INTO memory_change_log(
                maintenance_run_id, owner_id, action, before_json, after_json,
                evidence_message_ids_json, created_at
            ) VALUES (?, ?, ?, ?, ?, '[]', ?)
            """,
            (
                f"operator-{uuid4().hex}",
                owner_id,
                action,
                json.dumps(before, ensure_ascii=False) if before else None,
                json.dumps(after, ensure_ascii=False) if after else None,
                now,
            ),
        )

    def create_manual_memory(
        self,
        profile_id: str,
        owner_id: str,
        kind: str,
        content: str,
        importance: int,
        confidence: float,
        operator_locked: bool = True,
    ) -> int:
        kind, content, importance, confidence = self._validate_manual_memory(
            owner_id,
            kind,
            content,
            importance,
            confidence,
        )
        now = _now()
        with self.connection:
            existing = self.connection.execute(
                """
                SELECT * FROM memories_v2
                 WHERE profile_id=? AND owner_id=? AND kind=? AND content=?
                   AND status IN ('confirmed', 'conflicted')
                 LIMIT 1
                """,
                (profile_id, owner_id, kind, content),
            ).fetchone()
            if existing is not None:
                memory_id = int(existing["id"])
                before = dict(existing)
                self.connection.execute(
                    """
                    UPDATE memories_v2
                       SET importance=?, confidence=?, status='confirmed',
                           updated_at=?, operator_locked=?
                     WHERE id=?
                    """,
                    (
                        importance,
                        confidence,
                        now,
                        int(bool(operator_locked)),
                        memory_id,
                    ),
                )
                action = "operator_update"
            else:
                before = None
                cursor = self.connection.execute(
                    """
                    INSERT INTO memories_v2(
                        profile_id, scope, owner_id, kind, content, importance,
                        confidence, status, source_session_id,
                        source_message_ids_json, created_at, updated_at,
                        operator_locked
                    ) VALUES (?, 'user', ?, ?, ?, ?, ?, 'confirmed',
                              'operator-ui', '[]', ?, ?, ?)
                    """,
                    (
                        profile_id,
                        owner_id,
                        kind,
                        content,
                        importance,
                        confidence,
                        now,
                        now,
                        int(bool(operator_locked)),
                    ),
                )
                memory_id = int(cursor.lastrowid)
                action = "operator_create"
            after_row = self.connection.execute(
                "SELECT * FROM memories_v2 WHERE id=?",
                (memory_id,),
            ).fetchone()
            self._log_manual_change(
                owner_id,
                action,
                before,
                dict(after_row),
                now,
            )
        return memory_id

    def update_manual_memory(
        self,
        profile_id: str,
        memory_id: int,
        kind: str,
        content: str,
        importance: int,
        confidence: float,
        operator_locked: bool = True,
    ) -> None:
        row = self.connection.execute(
            "SELECT * FROM memories_v2 WHERE id=? AND profile_id=?",
            (int(memory_id), profile_id),
        ).fetchone()
        if row is None:
            raise ValueError("memory does not belong to the selected character")
        kind, content, importance, confidence = self._validate_manual_memory(
            str(row["owner_id"]),
            kind,
            content,
            importance,
            confidence,
        )
        duplicate = self.connection.execute(
            """
            SELECT id FROM memories_v2
             WHERE profile_id=? AND owner_id=? AND kind=? AND content=?
               AND status IN ('confirmed', 'conflicted') AND id!=?
             LIMIT 1
            """,
            (
                profile_id,
                str(row["owner_id"]),
                kind,
                content,
                int(memory_id),
            ),
        ).fetchone()
        if duplicate is not None:
            raise ValueError("an identical active memory already exists")
        now = _now()
        before = dict(row)
        with self.connection:
            self.connection.execute(
                """
                UPDATE memories_v2
                   SET kind=?, content=?, importance=?, confidence=?,
                       status='confirmed', updated_at=?, operator_locked=?
                 WHERE id=?
                """,
                (
                    kind,
                    content,
                    importance,
                    confidence,
                    now,
                    int(bool(operator_locked)),
                    int(memory_id),
                ),
            )
            after_row = self.connection.execute(
                "SELECT * FROM memories_v2 WHERE id=?",
                (int(memory_id),),
            ).fetchone()
            self._log_manual_change(
                str(row["owner_id"]),
                "operator_update",
                before,
                dict(after_row),
                now,
            )

    def set_manual_memory_status(
        self,
        profile_id: str,
        memory_id: int,
        status: str,
    ) -> None:
        status = str(status or "").strip()
        if status not in {"confirmed", "deleted"}:
            raise ValueError("manual memory status must be confirmed or deleted")
        row = self.connection.execute(
            "SELECT * FROM memories_v2 WHERE id=? AND profile_id=?",
            (int(memory_id), profile_id),
        ).fetchone()
        if row is None:
            raise ValueError("memory does not belong to the selected character")
        now = _now()
        before = dict(row)
        with self.connection:
            self.connection.execute(
                """
                UPDATE memories_v2
                   SET status=?, updated_at=?, operator_locked=?
                 WHERE id=?
                """,
                (
                    status,
                    now,
                    1 if status == "confirmed" else int(row["operator_locked"]),
                    int(memory_id),
                ),
            )
            after_row = self.connection.execute(
                "SELECT * FROM memories_v2 WHERE id=?",
                (int(memory_id),),
            ).fetchone()
            self._log_manual_change(
                str(row["owner_id"]),
                "operator_restore" if status == "confirmed" else "operator_delete",
                before,
                dict(after_row),
                now,
            )

    def begin_maintenance(
        self,
        session_id: str,
        prompt_revision: str,
        input_messages: int,
        viewer_count: int,
    ) -> tuple[str, bool]:
        existing = self.connection.execute(
            """
            SELECT id, state FROM memory_maintenance_runs
             WHERE session_id=? AND prompt_revision=?
            """,
            (session_id, prompt_revision),
        ).fetchone()
        if existing and existing["state"] == "completed":
            return str(existing["id"]), False
        run_id = str(existing["id"]) if existing else f"memory-{uuid4().hex}"
        now = _now()
        if existing:
            self.connection.execute(
                """
                UPDATE memory_maintenance_runs
                   SET state='running', attempts=attempts+1, started_at=?,
                       completed_at=NULL, error_text=NULL, input_messages=?,
                       viewer_count=?, change_count=0
                 WHERE id=?
                """,
                (now, input_messages, viewer_count, run_id),
            )
        else:
            self.connection.execute(
                """
                INSERT INTO memory_maintenance_runs(
                    id, session_id, prompt_revision, state, attempts, started_at,
                    input_messages, viewer_count
                ) VALUES (?, ?, ?, 'running', 1, ?, ?, ?)
                """,
                (run_id, session_id, prompt_revision, now, input_messages, viewer_count),
            )
        self.connection.execute(
            "UPDATE live_sessions SET state='maintaining' WHERE id=?",
            (session_id,),
        )
        self.connection.commit()
        return run_id, True

    def fail_maintenance(self, run_id: str, error_text: str) -> None:
        self.connection.execute(
            """
            UPDATE memory_maintenance_runs
               SET state='pending_retry', error_text=?
             WHERE id=?
            """,
            (error_text[:1000], run_id),
        )
        self.connection.execute(
            """
            UPDATE live_sessions
               SET state='ended'
             WHERE id=(SELECT session_id FROM memory_maintenance_runs WHERE id=?)
            """,
            (run_id,),
        )
        self.connection.commit()

    def apply_maintenance(
        self,
        run_id: str,
        session_id: str,
        profile_id: str,
        changes: list[dict[str, Any]],
    ) -> int:
        now = _now()
        applied = 0
        with self.connection:
            for change in changes:
                action = change["action"]
                if action == "ignore":
                    continue
                owner_id = change["owner_id"]
                evidence = change["evidence_message_ids"]
                before: dict[str, Any] | None = None
                after: dict[str, Any] | None = None
                related_ids = [int(value) for value in change.get("related_memory_ids", [])]

                if action in {"update", "close_event", "delete"}:
                    target_id = related_ids[0]
                    target = self.connection.execute(
                        "SELECT * FROM memories_v2 WHERE id=? AND profile_id=? AND owner_id=?",
                        (target_id, profile_id, owner_id),
                    ).fetchone()
                    if target is None:
                        raise ValueError(f"memory {target_id} does not belong to {owner_id}")
                    before = dict(target)
                    if bool(target["operator_locked"]):
                        continue

                if action in {"remember", "update", "conflict"}:
                    status = "conflicted" if action == "conflict" else "confirmed"
                    if action == "update" and related_ids:
                        self.connection.execute(
                            "UPDATE memories_v2 SET status='archived', updated_at=? WHERE id=?",
                            (now, related_ids[0]),
                        )
                    duplicate = self.connection.execute(
                        """
                        SELECT id, operator_locked FROM memories_v2
                         WHERE profile_id=? AND owner_id=? AND kind=? AND content=?
                           AND status='confirmed'
                        """,
                        (profile_id, owner_id, change["kind"], change["content"]),
                    ).fetchone()
                    if duplicate:
                        memory_id = int(duplicate["id"])
                        if bool(duplicate["operator_locked"]):
                            continue
                        self.connection.execute(
                            """
                            UPDATE memories_v2
                               SET importance=max(importance, ?), confidence=max(confidence, ?),
                                   updated_at=?, expires_at=?
                             WHERE id=?
                            """,
                            (
                                change["importance"],
                                change["confidence"],
                                now,
                                change.get("expires_at"),
                                memory_id,
                            ),
                        )
                    else:
                        cursor = self.connection.execute(
                            """
                            INSERT INTO memories_v2(
                                profile_id, scope, owner_id, kind, content, importance,
                                confidence, status, source_session_id,
                                source_message_ids_json, created_at, updated_at,
                                expires_at, supersedes_id
                            ) VALUES (?, 'user', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                profile_id,
                                owner_id,
                                change["kind"],
                                change["content"],
                                change["importance"],
                                change["confidence"],
                                status,
                                session_id,
                                json.dumps(evidence, ensure_ascii=False),
                                now,
                                now,
                                change.get("expires_at"),
                                related_ids[0] if action == "update" and related_ids else None,
                            ),
                        )
                        memory_id = int(cursor.lastrowid)
                    after_row = self.connection.execute(
                        "SELECT * FROM memories_v2 WHERE id=?",
                        (memory_id,),
                    ).fetchone()
                    after = dict(after_row)
                elif action == "close_event":
                    self.connection.execute(
                        "UPDATE memories_v2 SET status='archived', updated_at=? WHERE id=?",
                        (now, related_ids[0]),
                    )
                    after = {"id": related_ids[0], "status": "archived"}
                elif action == "delete":
                    self.connection.execute(
                        "UPDATE memories_v2 SET status='deleted', updated_at=? WHERE id=?",
                        (now, related_ids[0]),
                    )
                    after = {"id": related_ids[0], "status": "deleted"}

                self.connection.execute(
                    """
                    INSERT INTO memory_change_log(
                        maintenance_run_id, owner_id, action, before_json, after_json,
                        evidence_message_ids_json, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        run_id,
                        owner_id,
                        action,
                        json.dumps(before, ensure_ascii=False) if before else None,
                        json.dumps(after, ensure_ascii=False) if after else None,
                        json.dumps(evidence, ensure_ascii=False),
                        now,
                    ),
                )
                applied += 1

            self.connection.execute(
                """
                UPDATE memory_maintenance_runs
                   SET state='completed', completed_at=?, error_text=NULL, change_count=?
                 WHERE id=?
                """,
                (now, applied, run_id),
            )
            self.connection.execute(
                "UPDATE live_sessions SET state='maintained' WHERE id=?",
                (session_id,),
            )
        return applied

    def latest_maintenance_summary(self, profile_id: str) -> dict[str, Any]:
        row = self.connection.execute(
            """
            SELECT r.state, r.input_messages, r.viewer_count, r.change_count,
                   r.completed_at, r.error_text, s.id AS session_id
              FROM memory_maintenance_runs r
              JOIN live_sessions s ON s.id=r.session_id
             WHERE s.profile_id=?
             ORDER BY COALESCE(r.completed_at, r.started_at) DESC
             LIMIT 1
            """,
            (profile_id,),
        ).fetchone()
        return dict(row) if row else {
            "state": "never",
            "input_messages": 0,
            "viewer_count": 0,
            "change_count": 0,
            "completed_at": None,
            "error_text": None,
            "session_id": None,
        }

    def close(self) -> None:
        self.connection.close()
