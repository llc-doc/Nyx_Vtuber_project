import pytest

from motiondeck.hotkeys import MODIFIERS, parse_hotkey
from motiondeck.profile import (
    ChannelBinding,
    ModelProfile,
    isolated_profile,
    migrate_legacy_md_profile,
    quick_profile,
)


def test_profile_mapping_inverts_scales_and_clamps():
    binding = ChannelBinding("X", scale=2, invert=True, offset=0.1, minimum=-1, maximum=1)
    assert binding.map_value("head.yaw", 0.75) == -1
    mapped = quick_profile().map_values({"head.yaw": 0.5})
    assert mapped["FaceAngleX"][0] == 15
    shared = isolated_profile()
    assert shared.channels["head.yaw"].input == "AIHeadX"
    assert shared.channels["body.pitch"].input == "AIBodyY"
    assert shared.channels["breath"].input == "AIBreath"
    assert shared.channels["gaze.x"].input == "EyeRightX"


def test_legacy_md_profile_migration_preserves_calibration_and_events():
    legacy = isolated_profile()
    value = legacy.to_dict()
    value["channels"]["head.yaw"].update({"input": "MDHeadYaw", "scale": 0.72, "invert": True})
    value["channels"]["eye.left"]["input"] = "MDEyeLeft"
    value["events"] = {"curious": {"kind": "vts_hotkey", "target": "hotkey-id"}}
    migrated = migrate_legacy_md_profile(ModelProfile.from_dict(value))
    assert migrated is not None
    assert migrated.channels["head.yaw"].input == "AIHeadX"
    assert migrated.channels["head.yaw"].scale == 0.72
    assert migrated.channels["head.yaw"].invert is True
    assert migrated.channels["eye.left"].input == "EyeOpenLeft"
    assert migrated.events["curious"].target == "hotkey-id"


def test_hotkey_parser_requires_modifier_and_rejects_unknown():
    chord = parse_hotkey("control+alt+F9")
    assert chord.modifiers == MODIFIERS["CTRL"] | MODIFIERS["ALT"]
    assert chord.display == "CTRL+ALT+F9"
    with pytest.raises(ValueError):
        parse_hotkey("A")
    with pytest.raises(ValueError):
        parse_hotkey("Ctrl+VolumeUp")
