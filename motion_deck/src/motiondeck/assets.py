"""Safe import/export for auditable `.vtmotion` packages."""

from __future__ import annotations

from dataclasses import replace
import hashlib
import json
from pathlib import Path, PurePosixPath
import zipfile

from .models import MotionAsset

MAX_PACKAGE_BYTES = 16 * 1024 * 1024
MAX_PACKAGE_FILES = 32
ALLOWED_FILES = {"manifest.json", "motion.json", "thumbnail.png", "preview.webm", "LICENSE.txt"}


def _json_bytes(value: dict) -> bytes:
    return (json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")


def save_asset(asset: MotionAsset, path: str | Path) -> Path:
    """Write an atomic `.vtmotion` file with a verified motion hash."""
    target = Path(path)
    if target.suffix.casefold() != ".vtmotion":
        target = target.with_suffix(".vtmotion")
    target.parent.mkdir(parents=True, exist_ok=True)
    motion_bytes = _json_bytes(asset.motion_dict())
    digest = hashlib.sha256(motion_bytes).hexdigest()
    manifest = replace(asset.manifest, motion_sha256=digest)
    temp = target.with_name(f".{target.name}.tmp")
    try:
        with zipfile.ZipFile(temp, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
            archive.writestr("manifest.json", _json_bytes(manifest.to_dict()))
            archive.writestr("motion.json", motion_bytes)
        temp.replace(target)
    finally:
        if temp.exists():
            temp.unlink()
    return target


def _validate_archive(archive: zipfile.ZipFile) -> None:
    infos = archive.infolist()
    if not 1 <= len(infos) <= MAX_PACKAGE_FILES:
        raise ValueError("Motion Deck package has an invalid file count")
    total = 0
    names: set[str] = set()
    for info in infos:
        name = str(PurePosixPath(info.filename))
        path = PurePosixPath(name)
        if path.is_absolute() or ".." in path.parts or name != info.filename:
            raise ValueError("Motion Deck package contains an unsafe path")
        if name not in ALLOWED_FILES:
            raise ValueError(f"Motion Deck package contains an unsupported file: {name}")
        if name in names:
            raise ValueError("Motion Deck package contains duplicate files")
        names.add(name)
        total += info.file_size
        if total > MAX_PACKAGE_BYTES:
            raise ValueError("Motion Deck package exceeds the uncompressed size limit")
    if not {"manifest.json", "motion.json"}.issubset(names):
        raise ValueError("Motion Deck package is missing manifest.json or motion.json")


def load_asset(path: str | Path) -> MotionAsset:
    source = Path(path)
    if not source.is_file():
        raise FileNotFoundError(source)
    if source.stat().st_size > MAX_PACKAGE_BYTES:
        raise ValueError("Motion Deck package exceeds the compressed size limit")
    with zipfile.ZipFile(source, "r") as archive:
        _validate_archive(archive)
        manifest_bytes = archive.read("manifest.json")
        motion_bytes = archive.read("motion.json")
    try:
        manifest = json.loads(manifest_bytes.decode("utf-8"))
        motion = json.loads(motion_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("Motion Deck package contains invalid JSON") from exc
    expected = str(manifest.get("motion_sha256", "")).strip()
    actual = hashlib.sha256(motion_bytes).hexdigest()
    if not expected or expected != actual:
        raise ValueError("Motion Deck package motion hash does not match the manifest")
    return MotionAsset.from_dicts(manifest, motion)
