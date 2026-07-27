"""Build or preview the configured viewer-welcome audio cache."""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
for dep_dir in (ROOT / ".deps", ROOT / ".tts_deps"):
    if dep_dir.exists():
        sys.path.append(str(dep_dir))

from ai_vtuber.action_markers import ActionDispatcher, ActionMarker
from ai_vtuber.action_registry import ActionRegistry, PerformanceIntent
from ai_vtuber.audio_player import WindowsAudioPlayer
from ai_vtuber.config import Settings, load_env, load_vts_model_settings
from ai_vtuber.logging import setup_logging
from ai_vtuber.tts_factory import create_tts_engine
from ai_vtuber.viewer_welcome import ViewerWelcomeSettings
from ai_vtuber.vts_controller import PyVTSController
from ai_vtuber.welcome_audio_cache import (
    WelcomeAudioCache,
    welcome_voice_namespace,
)


def _result(event: str, **payload) -> None:
    print(
        f"{event} "
        + json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
        flush=True,
    )


def _controller(settings: Settings, logger, registry: ActionRegistry):
    model_dir = settings.vts_model_dir
    model_settings = load_vts_model_settings(
        settings.vts_model_settings_dir,
        model_dir.name,
    )
    hotkeys = dict(model_settings.get("hotkeys", {}))
    return PyVTSController(
        settings.vts_model_hint or model_dir.name,
        ROOT / "data" / "vts_token.txt",
        hotkeys=hotkeys,
        required_active_expression_prefixes=tuple(
            model_settings.get("required_active_expression_prefixes", ()),
        ),
        toggle_actions=tuple(model_settings.get("toggle_actions", ())),
        natural_motion=model_settings.get("natural_motion", {}),
        gesture_curves=registry.curves,
        expression_profiles={
            atom.action_id: {
                "file": atom.expression_file,
                "fade_seconds": atom.fade_seconds,
            }
            for atom in registry.atoms.values()
            if atom.executor == "hotkey" and atom.expression_file
        },
        logger=logger,
    )


async def main_async(args) -> int:
    load_env(ROOT / ".env")
    settings = Settings.from_env()
    logger = setup_logging(settings.log_level)
    tts, identity = create_tts_engine(settings, logger, ROOT)
    welcome_settings = ViewerWelcomeSettings(
        enabled=settings.bilibili_welcome_enabled,
        batch_seconds=settings.bilibili_welcome_batch_seconds,
        max_per_minute=settings.bilibili_welcome_max_per_minute,
        templates=settings.bilibili_welcome_templates,
    )
    cache = WelcomeAudioCache(
        tts,
        settings.output_dir / "welcome_cache",
        welcome_voice_namespace(identity),
        logger,
    )
    summary = await cache.prepare(welcome_settings.templates)
    if args.build_only:
        _result("WELCOME_CACHE_RESULT", ok=True, **summary)
        return 0

    model_settings = load_vts_model_settings(
        settings.vts_model_settings_dir,
        settings.vts_model_dir.name,
    )
    registry = ActionRegistry.load(
        model_settings,
        settings.vts_model_settings_dir,
        logger,
    )
    controller = _controller(settings, logger, registry)
    audio = WindowsAudioPlayer(logger, settings.audio_output_device or None)
    await audio.set_tts_volume(settings.tts_output_volume)
    dispatcher = ActionDispatcher(
        controller.trigger_action,
        logger,
        controller.supports_action,
        registry=registry,
        trigger_gesture=controller.trigger_gesture,
        reset_gestures=controller.reset_gestures,
        reset_expressions=controller.reset_model_expressions,
    )
    rendered = welcome_settings.build_render(
        name=args.name.strip() or "测试观众",
        returning=args.returning,
        count=1,
    )
    marker = ActionMarker(
        "act",
        "warm.greet.medium",
        intent=PerformanceIntent("warm", "greet", "medium"),
    )
    preview_path = (
        Path(tempfile.gettempdir())
        / "ai_vtuber_welcome_preview.wav"
    )
    try:
        await controller.prepare()
        await dispatcher.start()
        await dispatcher.reset_now()
        await controller.play_audio_stream(
            cache.stream(rendered, preview_path, markers=(marker,)),
            audio,
            dispatcher,
        )
        dispatcher.end_turn()
        await asyncio.sleep(0.3)
        _result(
            "WELCOME_PREVIEW_RESULT",
            ok=True,
            text=rendered.text,
            cache=str(cache.root),
        )
        return 0
    finally:
        await dispatcher.close()
        await controller.close()
        preview_path.unlink(missing_ok=True)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--build-only", action="store_true")
    parser.add_argument("--name", default="测试观众")
    parser.add_argument("--returning", action="store_true")
    args = parser.parse_args()
    try:
        return asyncio.run(main_async(args))
    except Exception as exc:
        event = (
            "WELCOME_CACHE_RESULT"
            if args.build_only
            else "WELCOME_PREVIEW_RESULT"
        )
        _result(event, ok=False, error=str(exc))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
