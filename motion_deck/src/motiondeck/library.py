"""Filesystem-backed motion asset library."""

from __future__ import annotations

from pathlib import Path
import shutil

from .assets import load_asset
from .models import MotionAsset


class AssetLibrary:
    def __init__(self, directory: str | Path):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self._assets: dict[str, MotionAsset] = {}
        self._paths: dict[str, Path] = {}

    def scan(self) -> dict[str, str]:
        """Reload valid packages and return path-to-error diagnostics."""
        assets: dict[str, MotionAsset] = {}
        paths: dict[str, Path] = {}
        errors: dict[str, str] = {}
        for path in sorted(self.directory.glob("*.vtmotion")):
            try:
                asset = load_asset(path)
                if asset.manifest.asset_id in assets:
                    raise ValueError("duplicate asset_id")
                assets[asset.manifest.asset_id] = asset
                paths[asset.manifest.asset_id] = path
            except Exception as exc:
                errors[str(path)] = str(exc)
        self._assets, self._paths = assets, paths
        return errors

    def get(self, asset_id: str) -> MotionAsset:
        try:
            return self._assets[asset_id]
        except KeyError as exc:
            raise KeyError(f"motion asset is not installed: {asset_id}") from exc

    def list(self) -> tuple[MotionAsset, ...]:
        return tuple(self._assets[key] for key in sorted(self._assets))

    def install(self, source: str | Path) -> Path:
        source_path = Path(source)
        asset = load_asset(source_path)
        target = self.directory / f"{asset.manifest.asset_id}.vtmotion"
        if source_path.resolve() != target.resolve():
            shutil.copy2(source_path, target)
        self.scan()
        return target
