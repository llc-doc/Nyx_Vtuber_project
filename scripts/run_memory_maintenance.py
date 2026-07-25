"""Run or retry one end-of-session memory maintenance job."""

from __future__ import annotations

import argparse
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from ai_vtuber.config import Settings, load_env
from ai_vtuber.logging import setup_logging
from ai_vtuber.memory import MemoryStore
from ai_vtuber.memory_maintenance import (
    DoubaoMemoryLLM,
    MemoryAPIError,
    MemoryMaintainer,
)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--database", required=True)
    parser.add_argument("--profile", required=True)
    parser.add_argument("--session-id", default="")
    args = parser.parse_args()

    load_env(ROOT / ".env")
    settings = Settings.from_env()
    logger = setup_logging(settings.log_level)
    store = MemoryStore(Path(args.database))
    try:
        recovered = store.recover_interrupted_sessions(args.profile)
        if recovered:
            logger.info(
                "MEMORY_MAINTENANCE recovered interrupted sessions=%d",
                recovered,
            )
        session_id = args.session_id or store.latest_maintainable_session(args.profile)
        if not session_id:
            logger.info("MEMORY_MAINTENANCE no pending session profile=%s", args.profile)
            return 0
        llm = DoubaoMemoryLLM(
            settings.memory_llm_api_key,
            settings.memory_llm_base_url,
            model=settings.memory_llm_model,
            thinking=settings.memory_llm_thinking,
            max_output_tokens=settings.memory_llm_max_output_tokens,
        )
        maintainer = MemoryMaintainer(
            store,
            llm,
            args.profile,
            max_messages_per_chunk=settings.memory_llm_max_messages,
            max_input_chars=settings.memory_llm_max_input_chars,
            min_confidence=settings.memory_llm_min_confidence,
            logger=logger,
        )
        try:
            result = maintainer.run(session_id)
        except MemoryAPIError as exc:
            logger.error(
                "MEMORY_API_CONFIGURATION_ERROR code=%s http=%s model=%s",
                exc.code,
                exc.http_status,
                settings.memory_llm_model,
            )
            return 2
        logger.info(
            "MEMORY_MAINTENANCE result session=%s skipped=%s changes=%d",
            result.session_id,
            result.skipped,
            result.change_count,
        )
        return 0
    finally:
        store.close()


if __name__ == "__main__":
    raise SystemExit(main())
