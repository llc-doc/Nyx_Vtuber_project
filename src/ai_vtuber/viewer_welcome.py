"""Mutable viewer-welcome settings shared by chat input, pipeline and UI control."""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import random
import re
from string import Formatter
from typing import Any, Iterable


DEFAULT_WELCOME_TEMPLATES = ("{name}，{greeting}呀～",)
WELCOME_TEMPLATE_LIMIT = 5
WELCOME_TEMPLATE_MAX_CHARS = 120
_ALLOWED_FIELDS = {"name", "greeting", "count"}


def normalize_welcome_templates(
    values: Iterable[object],
) -> tuple[str, ...]:
    """Validate, compact and cap operator-authored spoken templates."""
    templates: list[str] = []
    formatter = Formatter()
    for raw in values:
        text = re.sub(r"\s+", " ", str(raw or "")).strip()
        if not text:
            continue
        if len(text) > WELCOME_TEMPLATE_MAX_CHARS:
            raise ValueError(
                f"每条欢迎语最多 {WELCOME_TEMPLATE_MAX_CHARS} 个字符",
            )
        try:
            parts = tuple(formatter.parse(text))
        except ValueError as exc:
            raise ValueError("欢迎语中的大括号不完整") from exc
        for _literal, field_name, format_spec, conversion in parts:
            if field_name is None:
                continue
            if field_name not in _ALLOWED_FIELDS:
                raise ValueError(
                    "只支持 {name}、{greeting}、{count} 占位符",
                )
            if format_spec or conversion:
                raise ValueError("欢迎语占位符不支持格式或转换参数")
        templates.append(text)
    if not templates:
        raise ValueError("至少保留一条欢迎语")
    if len(templates) > WELCOME_TEMPLATE_LIMIT:
        raise ValueError(f"欢迎语最多 {WELCOME_TEMPLATE_LIMIT} 条")
    return tuple(templates)


def parse_welcome_templates_json(value: str) -> tuple[str, ...]:
    """Read the private dotenv JSON value, falling back safely."""
    if not str(value or "").strip():
        return DEFAULT_WELCOME_TEMPLATES
    try:
        decoded = json.loads(value)
        if not isinstance(decoded, list):
            raise ValueError("welcome templates must be a list")
        return normalize_welcome_templates(decoded)
    except (json.JSONDecodeError, TypeError, ValueError):
        return DEFAULT_WELCOME_TEMPLATES


def serialize_welcome_templates(values: Iterable[object]) -> str:
    return json.dumps(
        normalize_welcome_templates(values),
        ensure_ascii=False,
        separators=(",", ":"),
    )


@dataclass
class RenderedWelcome:
    template: str
    text: str
    name: str
    greeting: str
    count: int

    @property
    def values(self) -> dict[str, object]:
        return {
            "name": self.name,
            "greeting": self.greeting,
            "count": self.count,
        }


@dataclass
class ViewerWelcomeSettings:
    enabled: bool = True
    batch_seconds: float = 3.0
    max_per_minute: int = 4
    templates: tuple[str, ...] = DEFAULT_WELCOME_TEMPLATES
    _last_template: str = field(default="", init=False, repr=False)

    def __post_init__(self) -> None:
        self.apply(
            enabled=self.enabled,
            batch_seconds=self.batch_seconds,
            max_per_minute=self.max_per_minute,
            templates=self.templates,
        )

    def apply(
        self,
        *,
        enabled: object,
        batch_seconds: object,
        max_per_minute: object,
        templates: Iterable[object],
    ) -> dict[str, Any]:
        if not isinstance(enabled, bool):
            raise ValueError("enabled must be a boolean")
        batch = float(batch_seconds)
        maximum = int(max_per_minute)
        if not 0.2 <= batch <= 15.0:
            raise ValueError("batch_seconds must be between 0.2 and 15")
        if not 1 <= maximum <= 20:
            raise ValueError("max_per_minute must be between 1 and 20")
        normalized = normalize_welcome_templates(templates)
        self.enabled = enabled
        self.batch_seconds = batch
        self.max_per_minute = maximum
        self.templates = normalized
        if self._last_template not in normalized:
            self._last_template = ""
        return self.snapshot()

    def apply_payload(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self.apply(
            enabled=payload.get("enabled"),
            batch_seconds=payload.get("batch_seconds"),
            max_per_minute=payload.get("max_per_minute"),
            templates=payload.get("templates", ()),
        )

    def snapshot(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "batch_seconds": self.batch_seconds,
            "max_per_minute": self.max_per_minute,
            "templates": list(self.templates),
        }

    def build_render(
        self,
        *,
        name: str,
        returning: bool,
        count: int,
    ) -> RenderedWelcome:
        candidates = [
            item for item in self.templates
            if len(self.templates) == 1 or item != self._last_template
        ]
        template = random.choice(candidates or list(self.templates))
        self._last_template = template
        greeting = "欢迎回来" if returning and count == 1 else "欢迎来到直播间"
        return RenderedWelcome(
            template=template,
            text=template.format(name=name, greeting=greeting, count=count),
            name=name,
            greeting=greeting,
            count=count,
        )

    def render(
        self,
        *,
        name: str,
        returning: bool,
        count: int,
    ) -> str:
        return self.build_render(
            name=name,
            returning=returning,
            count=count,
        ).text
