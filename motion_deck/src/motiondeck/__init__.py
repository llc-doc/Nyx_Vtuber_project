"""Portable manual motion authoring and playback for Live2D performers."""

from .assets import load_asset, save_asset
from .models import MotionAsset, MotionEvent, MotionManifest, MotionTake, Sample
from .profile import ModelProfile

__all__ = [
    "ModelProfile",
    "MotionAsset",
    "MotionEvent",
    "MotionManifest",
    "MotionTake",
    "Sample",
    "load_asset",
    "save_asset",
]

__version__ = "0.1.0"
