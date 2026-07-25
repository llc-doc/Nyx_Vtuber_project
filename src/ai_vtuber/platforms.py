"""Platform-specific chat configuration helpers."""

from dataclasses import dataclass
from pathlib import Path
import json


@dataclass(frozen=True)
class BilibiliPlatformConfig:
    """Non-secret Bilibili ingestion policy.

    Authentication remains in .env; moderation/filter policy lives in a
    platform file so another platform can be added without changing the
    pipeline.
    """

    ignored_users: tuple[str, ...] = ()
    ignored_text_patterns: tuple[str, ...] = ()
    queue_maxsize: int = 128
    deduplicate_seconds: float = 3.0
    min_interval_seconds: float = 0.0

    @classmethod
    def from_file(cls, path: str | Path) -> "BilibiliPlatformConfig":
        file_path = Path(path)
        if not file_path.exists():
            return cls()
        try:
            data = json.loads(file_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return cls()
        if not isinstance(data, dict):
            return cls()
        return cls(
            ignored_users=tuple(str(x).strip().lower() for x in data.get("ignored_users", ()) if str(x).strip()),
            ignored_text_patterns=tuple(str(x) for x in data.get("ignored_text_patterns", ()) if str(x)),
            queue_maxsize=max(8, int(data.get("queue_maxsize", 128))),
            deduplicate_seconds=max(0.0, float(data.get("deduplicate_seconds", 3.0))),
            min_interval_seconds=max(0.0, float(data.get("min_interval_seconds", 0.0))),
        )
