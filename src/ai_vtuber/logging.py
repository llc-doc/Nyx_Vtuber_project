"""Logging setup kept behind a project-owned module."""

import logging as std_logging


def setup_logging(level: str = "INFO") -> std_logging.Logger:
    std_logging.basicConfig(
        level=getattr(std_logging, level.upper(), std_logging.INFO),
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
        datefmt="%H:%M:%S",
    )
    return std_logging.getLogger("ai_vtuber")
