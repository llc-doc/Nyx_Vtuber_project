"""Render the current Qt Quick console with a synthetic public profile."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
SOURCE_ROOT = REPOSITORY_ROOT / "src"
VIEW_OUTPUTS = {
    "main": "live_console_preview.png",
    "actions": "action_configuration_preview.png",
    "welcome": "welcome_configuration_preview.png",
    "memory": "memory_manager_preview.png",
    "diagnostics": "diagnostics_preview.png",
    "api": "api_settings_preview.png",
}


def _prepare_public_fixture(root: Path) -> None:
    settings_dir = root / "data" / "vts_models"
    model_dir = root / "Live2DModels" / "ExampleModel"
    settings_dir.mkdir(parents=True)
    model_dir.mkdir(parents=True)

    for source in (REPOSITORY_ROOT / "examples" / "vts").glob("*.json"):
        shutil.copy2(source, settings_dir / source.name)
    (model_dir / "ExampleModel.model3.json").write_text("{}\n", encoding="utf-8")
    (root / ".env").write_text(
        "\n".join(
            (
                "CHAT_INPUT_PROVIDER=terminal",
                "LLM_PROVIDER=simulated",
                "ARK_MODEL=simulated",
                "TTS_PROVIDER=simulated",
                "VTS_PROVIDER=simulated",
                f"VTS_MODEL_DIR={model_dir.as_posix()}",
                "VTS_MODEL_SETTINGS_DIR=data/vts_models",
                "MEMORY_DB=data/memory_example.sqlite3",
                "MEMORY_AUTO_MAINTAIN=0",
                "SINGING_ENABLED=0",
                "BILIBILI_WELCOME_ENABLED=1",
                "UI_THEME=ocean",
                "",
            )
        ),
        encoding="utf-8",
    )

    profile_path = settings_dir / "model-profile.example.json"
    profile = json.loads(profile_path.read_text(encoding="utf-8"))
    profile["description"] = "Synthetic public profile · no private model assets"
    profile_path.write_text(
        json.dumps(profile, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def render(view: str, output: Path) -> None:
    output = output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="nyx-console-preview-") as folder:
        fixture_root = Path(folder)
        _prepare_public_fixture(fixture_root)
        os.environ["NYX_LIVE_ROOT"] = str(fixture_root)
        os.environ.setdefault("QT_QUICK_CONTROLS_STYLE", "Basic")
        sys.path.insert(0, str(SOURCE_ROOT))

        from PySide6.QtCore import QObject, QMetaObject, QTimer, QUrl
        from PySide6.QtGui import QGuiApplication
        from PySide6.QtQuick import QQuickWindow
        from PySide6.QtQml import QQmlApplicationEngine
        from shiboken6 import getCppPointer, wrapInstance

        from ai_vtuber.action_tuner import ActionTunerBackend
        from ai_vtuber.chat_input import ChatMessage
        from ai_vtuber.live_console import LiveConsoleBackend
        from ai_vtuber.memory import MemoryStore

        memory = MemoryStore(fixture_root / "data" / "memory_example.sqlite3")
        session_id = memory.start_session("ExampleModel", "demo-room")
        message = ChatMessage(
            user="示例观众",
            text="今天想聊点轻松的话题",
            platform="bilibili",
            room_id="demo-room",
            user_id="viewer-001",
            message_id="message-001",
            session_id=session_id,
        )
        memory.record_message(message)
        memory.record_reply(message.message_id, "当然，我们轻松聊聊。")
        memory.finish_session(session_id)
        memory.create_manual_memory(
            "ExampleModel",
            message.owner_id,
            "preference",
            "喜欢轻松的闲聊和草莓甜点",
            4,
            0.95,
        )
        memory.close()

        app = QGuiApplication([])
        engine = QQmlApplicationEngine()
        backend = LiveConsoleBackend()
        action_tuner = ActionTunerBackend(
            fixture_root / "data" / "vts_models",
            preview_allowed=lambda: True,
        )
        engine.rootContext().setContextProperty("liveBackend", backend)
        engine.rootContext().setContextProperty("actionTunerBackend", action_tuner)
        qml_path = SOURCE_ROOT / "ai_vtuber" / "ui" / "LiveConsole.qml"
        engine.load(QUrl.fromLocalFile(str(qml_path)))
        if not engine.rootObjects():
            raise RuntimeError("the Qt Quick console did not load")

        window = engine.rootObjects()[0]

        def require_child(name: str):
            child = window.findChild(QObject, name)
            if child is None:
                raise RuntimeError(f"QML object not found: {name}")
            return child

        target_window = window
        if view == "actions":
            profile = backend.selectedProfile
            action_tuner.loadProfile(profile["configPath"], profile["modelDir"])
            target_window = require_child("actionTunerWindow")
            target_window.setProperty("visible", True)
        elif view == "welcome":
            target_window = require_child("welcomeSettingsWindow")
            QMetaObject.invokeMethod(target_window, "openSettings")
        elif view == "memory":
            target_window = require_child("memoryManagerWindow")
            QMetaObject.invokeMethod(target_window, "openManager")
        elif view == "diagnostics":
            backend.prepareContext()
            QMetaObject.invokeMethod(require_child("diagnosticsPopup"), "open")
        elif view == "api":
            QMetaObject.invokeMethod(require_child("apiSettingsPopup"), "open")

        def capture() -> None:
            try:
                pointer = getCppPointer(target_window)[0]
                quick_window = wrapInstance(pointer, QQuickWindow)
                image = quick_window.grabWindow()
                app.exit(0 if not image.isNull() and image.save(str(output)) else 1)
            except Exception:
                app.exit(1)

        QTimer.singleShot(900, capture)
        if app.exec():
            raise RuntimeError("failed to capture the Qt Quick console")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--view",
        choices=(*VIEW_OUTPUTS, "all"),
        default="all",
    )
    parser.add_argument(
        "--output",
        type=Path,
    )
    args = parser.parse_args()
    if args.view == "all":
        if args.output:
            parser.error("--output can only be used with one --view")
        for view, filename in VIEW_OUTPUTS.items():
            completed = subprocess.run(
                [
                    sys.executable,
                    str(Path(__file__).resolve()),
                    "--view",
                    view,
                    "--output",
                    str(REPOSITORY_ROOT / "docs" / filename),
                ],
                check=False,
            )
            if completed.returncode:
                return completed.returncode
        print(f"Rendered {len(VIEW_OUTPUTS)} current synthetic console views")
        return 0

    output = args.output or REPOSITORY_ROOT / "docs" / VIEW_OUTPUTS[args.view]
    render(args.view, output)
    print(f"Rendered {args.view} view: {output.resolve()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
