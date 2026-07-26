"""Safe materialization helpers for model-scoped Live2D expression tuning."""

from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path
import shutil
import tempfile
from typing import Any


def discover_expression_files(
    model_settings: dict[str, Any],
    model_dir: Path,
) -> dict[str, str]:
    """Map configured action IDs to expression filenames from VTS hotkeys."""
    vtube_path = next(model_dir.glob("*.vtube.json"), None)
    hotkey_entries: list[dict[str, Any]] = []
    if vtube_path is not None:
        try:
            vtube = json.loads(vtube_path.read_text(encoding="utf-8"))
            hotkey_entries = [
                item for item in vtube.get("Hotkeys", ())
                if isinstance(item, dict) and item.get("File")
            ]
        except (OSError, json.JSONDecodeError):
            hotkey_entries = []
    by_selector: dict[str, str] = {}
    for item in hotkey_entries:
        filename = str(item.get("File", "")).strip()
        for selector in (item.get("HotkeyID"), item.get("Name")):
            if selector and filename:
                by_selector[str(selector).casefold()] = filename

    result: dict[str, str] = {}
    for action_id, selector in model_settings.get("hotkeys", {}).items():
        filename = by_selector.get(str(selector).casefold(), "")
        if not filename and str(selector):
            candidate = model_dir / f"{selector}.exp3.json"
            if candidate.is_file():
                filename = candidate.name
        if filename and (model_dir / filename).is_file():
            result[str(action_id)] = filename
    return result


def render_expression(
    template: dict[str, Any],
    profile: dict[str, Any],
) -> dict[str, Any]:
    """Apply author values, strength and clamps without cumulative scaling."""
    rendered = deepcopy(template)
    strength = max(0.0, min(2.0, float(profile.get("strength", 1.0))))
    value_min = max(-5.0, min(5.0, float(profile.get("value_min", -1.0))))
    value_max = max(-5.0, min(5.0, float(profile.get("value_max", 1.0))))
    if value_min > value_max:
        value_min, value_max = value_max, value_min
    author_values = profile.get("parameter_values", {})
    author_values = author_values if isinstance(author_values, dict) else {}
    for parameter in rendered.get("Parameters", ()):
        if not isinstance(parameter, dict) or not parameter.get("Id"):
            continue
        parameter_id = str(parameter["Id"])
        raw_value = float(author_values.get(parameter_id, parameter.get("Value", 0.0)))
        parameter["Value"] = max(value_min, min(value_max, raw_value * strength))
    return rendered


def atomic_write_json(path: Path, value: dict[str, Any], *, backup: bool) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if backup and path.exists():
        backup_path = path.with_suffix(path.suffix + ".ai-vtuner.bak")
        if not backup_path.exists():
            shutil.copy2(path, backup_path)
    with tempfile.NamedTemporaryFile(
        "w", encoding="utf-8", newline="\n", dir=path.parent, delete=False,
    ) as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
        temporary = Path(handle.name)
    temporary.replace(path)


def materialize_expression_tuning(
    tuning: dict[str, Any],
    model_dir: Path,
    *,
    backup: bool = True,
) -> list[Path]:
    """Write tuned expression values immediately before a controlled reload."""
    changed: list[Path] = []
    profiles = tuning.get("expressions", {})
    if not isinstance(profiles, dict):
        return changed
    for profile in profiles.values():
        if not isinstance(profile, dict):
            continue
        filename = Path(str(profile.get("file", ""))).name
        if not filename.endswith(".exp3.json"):
            continue
        target = (model_dir / filename).resolve()
        target.relative_to(model_dir.resolve())
        if not target.is_file():
            continue
        template = json.loads(target.read_text(encoding="utf-8"))
        rendered = render_expression(template, profile)
        if rendered != template:
            atomic_write_json(target, rendered, backup=backup)
            changed.append(target)
    return changed


def load_expression_tuning(
    model_settings: dict[str, Any],
    settings_dir: Path,
) -> dict[str, Any]:
    registry = model_settings.get("action_registry", {})
    relative = registry.get("expression_tuning_file") if isinstance(registry, dict) else None
    if not relative:
        return {}
    path = Path(str(relative))
    path = path if path.is_absolute() else settings_dir / path
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return value if isinstance(value, dict) else {}
