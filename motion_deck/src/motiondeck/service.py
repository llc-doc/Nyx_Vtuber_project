"""Composition root for the standalone Motion Deck runtime."""

from __future__ import annotations

import asyncio
import json
import shutil
from typing import Any

from .assets import save_asset
from .example import example_asset
from .hotkeys import GlobalHotkeyManager, parse_hotkey
from .library import AssetLibrary
from .mixer import MotionPlayer
from .paths import AppPaths
from .profile import ModelProfile, isolated_profile, migrate_legacy_md_profile, quick_profile
from .server import MotionAPIServer
from .vts import VTubeStudioOutput


class MotionDeckService:
    def __init__(self, paths: AppPaths | None = None, *, port: int = 17321):
        self.paths = paths or AppPaths.discover()
        if not any(self.paths.assets.glob("*.vtmotion")):
            save_asset(example_asset(), self.paths.assets / "example.curious-tilt.vtmotion")
        self.library = AssetLibrary(self.paths.assets)
        self.library_errors = self.library.scan()
        self.config = self._load_config()
        self.profile = self._load_profile()
        self.output = VTubeStudioOutput(self.profile, token_path=self.paths.token)
        self.player = MotionPlayer(self.output, self.library.get, event_sink=self._publish)
        self.server = MotionAPIServer(self.library, self.player, port=port)
        self.hotkeys: GlobalHotkeyManager | None = None
        self.vts_model: dict[str, Any] = {}

    def _load_config(self) -> dict[str, Any]:
        if not self.paths.config.exists():
            return {"profile": "default.json", "hotkeys": {}}
        try:
            value = json.loads(self.paths.config.read_text(encoding="utf-8"))
            return value if isinstance(value, dict) else {"profile": "default.json", "hotkeys": {}}
        except (OSError, json.JSONDecodeError):
            return {"profile": "default.json", "hotkeys": {}}

    def save_config(self) -> None:
        self.paths.config.parent.mkdir(parents=True, exist_ok=True)
        temp = self.paths.config.with_suffix(".tmp")
        temp.write_text(json.dumps(self.config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        temp.replace(self.paths.config)

    def _load_profile(self) -> ModelProfile:
        path = self.paths.profiles / str(self.config.get("profile", "default.json"))
        if path.exists():
            try:
                profile = ModelProfile.load(path)
                migrated = migrate_legacy_md_profile(profile)
                if migrated is not None:
                    backup = path.with_name(f"{path.stem}.pre-nyx-inputs{path.suffix}")
                    if not backup.exists():
                        shutil.copy2(path, backup)
                    migrated.save(path)
                    return migrated
                return profile
            except (OSError, ValueError, json.JSONDecodeError):
                pass
        profile = isolated_profile()
        profile.save(path)
        return profile

    async def _publish(self, event: dict[str, Any]) -> None:
        await self.server.publish(event)

    async def start_api(self) -> None:
        await self.server.start()
        payload = {
            "schema": "motiondeck-runtime-v1",
            "base_url": f"http://127.0.0.1:{self.server.port}",
            "token": self.server.token,
        }
        temp = self.paths.runtime.with_suffix(".tmp")
        temp.write_text(json.dumps(payload, separators=(",", ":")), encoding="utf-8")
        temp.replace(self.paths.runtime)
        try:
            self.paths.runtime.chmod(0o600)
        except OSError:
            pass

    async def connect_vts(self) -> dict[str, Any]:
        self.vts_model = await self.output.connect()
        return self.vts_model

    async def set_profile_mode(self, mode: str) -> ModelProfile:
        model_id = str(self.vts_model.get("modelID", ""))
        model_name = str(self.vts_model.get("modelName", "Current VTS model"))
        profile = isolated_profile(model_id, model_name) if mode == "isolated" else quick_profile(model_id, model_name)
        path = self.paths.profiles / "default.json"
        profile.save(path)
        self.profile = profile
        self.output.profile = profile
        if self.output.connected and mode == "isolated":
            await self.output.ensure_custom_parameters()
        return profile

    def bind_hotkey(self, chord: str, asset_id: str) -> None:
        self.library.get(asset_id)
        normalized = parse_hotkey(chord).display
        hotkeys = self.config.setdefault("hotkeys", {})
        if not isinstance(hotkeys, dict):
            hotkeys = self.config["hotkeys"] = {}
        hotkeys[normalized] = asset_id
        self.save_config()

    def start_hotkeys(self) -> None:
        manager = GlobalHotkeyManager(asyncio.get_running_loop())
        bindings = self.config.get("hotkeys", {})
        if isinstance(bindings, dict):
            for identifier, (chord, asset_id) in enumerate(bindings.items(), start=1):
                manager.add(identifier, str(chord), lambda key=str(asset_id): asyncio.create_task(self.player.play(key)))
        manager.start()
        self.hotkeys = manager

    async def close(self) -> None:
        if self.hotkeys:
            self.hotkeys.close()
        await self.server.close()
        await self.player.close()
        await self.output.close()
        try:
            runtime = json.loads(self.paths.runtime.read_text(encoding="utf-8"))
            if runtime.get("token") == self.server.token:
                self.paths.runtime.unlink(missing_ok=True)
        except (OSError, json.JSONDecodeError):
            pass
