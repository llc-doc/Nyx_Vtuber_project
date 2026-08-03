"""Fail when Git-selected files contain private paths, secrets, or oversized data."""

from __future__ import annotations

import re
from pathlib import Path
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]
MAX_GITHUB_BYTES = 100 * 1024 * 1024
FORBIDDEN_PREFIXES = (
    ".deps/",
    ".tts_deps/",
    "DDSP-barbara-6.2/",
    "MSST-GUI-1.4.0/",
    "models/",
    "pretrained_models/",
    "output/",
    "docs/internal/",
    "data/vts_models/actions/",
    "data/singing/voices/",
)
FORBIDDEN_PATHS = {
    ".env",
    "data/vts_token.txt",
    "data/singing/config.json",
}
PRIVATE_NAME_PATTERNS = (
    re.compile(r"^data/.*\.(?:sqlite3?|db)(?:-.+)?$", re.IGNORECASE),
    re.compile(r"^data/vts_models/.*\.json$", re.IGNORECASE),
    re.compile(r"^docs/character_.*\.md$", re.IGNORECASE),
    re.compile(r".*\.(?:key|p12|pfx|pem)$", re.IGNORECASE),
)
TEXT_SUFFIXES = {
    ".cfg", ".cmd", ".ini", ".json", ".md", ".ps1", ".py", ".qml", ".toml",
    ".txt", ".yaml", ".yml",
}
SECRET_PATTERNS = (
    (
        "Ark/API key",
        re.compile(
            r"\b(?:ARK|OPENAI|DASHSCOPE|ELEVENLABS)_API_KEY\s*=\s*"
            r"(?!your|example|placeholder)[A-Za-z0-9_./+-]{20,}",
            re.IGNORECASE,
        ),
    ),
    (
        "provider secret token",
        re.compile(r"\bsk-[A-Za-z0-9_-]{20,}\b"),
    ),
    (
        "GitHub token",
        re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}\b"),
    ),
    (
        "Bilibili cookie",
        re.compile(
            r"\b(?:BILIBILI_)?(?:SESSDATA|bili_jct)\s*[=:]\s*"
            r"(?!old\b|new\b|session(?:%2C|,)value\b)[A-Za-z0-9_%+./-]{24,}",
            re.IGNORECASE,
        ),
    ),
    ("Windows user path", re.compile(r"(?i)[A-Z]:[\\/]+Users[\\/]+(?!<|your|username)[^\\/\s]+")),
    ("private key", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----")),
)


def git_files() -> list[str]:
    completed = subprocess.run(
        ["git", "-C", str(ROOT), "ls-files", "--cached", "--others", "--exclude-standard", "-z"],
        capture_output=True,
        check=False,
    )
    if completed.returncode:
        raise RuntimeError("Git repository is not initialized")
    return [
        value.decode("utf-8", errors="surrogateescape").replace("\\", "/")
        for value in completed.stdout.split(b"\0")
        if value
    ]


def main() -> int:
    findings: list[str] = []
    for relative in git_files():
        normalized = relative.casefold()
        if relative in FORBIDDEN_PATHS or any(
            normalized.startswith(prefix.casefold()) for prefix in FORBIDDEN_PREFIXES
        ):
            findings.append(f"private path selected by Git: {relative}")
            continue
        if any(pattern.search(relative) for pattern in PRIVATE_NAME_PATTERNS):
            findings.append(f"private filename selected by Git: {relative}")
            continue
        path = ROOT / relative
        # ``git ls-files --cached`` includes tracked files intentionally
        # deleted in the current update. They cannot enter the next commit and
        # therefore are not publication findings.
        if not path.exists():
            continue
        try:
            size = path.stat().st_size
        except OSError as exc:
            findings.append(f"cannot inspect {relative}: {exc}")
            continue
        if size >= MAX_GITHUB_BYTES:
            findings.append(f"GitHub 100 MiB limit exceeded: {relative} ({size} bytes)")
        if path.suffix.casefold() not in TEXT_SUFFIXES or size > 2 * 1024 * 1024:
            continue
        try:
            content = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        for label, pattern in SECRET_PATTERNS:
            if pattern.search(content):
                findings.append(f"{label} pattern in {relative}")

    if findings:
        print("Git safety audit FAILED:")
        for finding in findings:
            print(f"- {finding}")
        return 1
    print(f"Git safety audit passed: {len(git_files())} selected files, no findings")
    return 0


if __name__ == "__main__":
    sys.exit(main())
