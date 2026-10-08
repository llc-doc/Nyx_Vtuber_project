"""Motion Deck command line and desktop entry points."""

from __future__ import annotations

import argparse
import asyncio
from pathlib import Path
import signal

from .assets import load_asset, save_asset
from .example import example_asset
from .service import MotionDeckService


async def _serve(port: int, connect: bool, hotkeys: bool) -> None:
    service = MotionDeckService(port=port)
    await service.start_api()
    print(f"Motion Deck API: http://127.0.0.1:{port}")
    print(f"Session handshake: {service.paths.runtime}")
    if connect:
        model = await service.connect_vts()
        print(f"Connected VTS model: {model.get('modelName', 'unknown')}")
    if hotkeys and service.config.get("hotkeys"):
        service.start_hotkeys()
    stopped = asyncio.Event()
    try:
        asyncio.get_running_loop().add_signal_handler(signal.SIGINT, stopped.set)
    except (NotImplementedError, RuntimeError):
        pass
    try:
        await stopped.wait()
    finally:
        await service.close()


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="motion-deck")
    sub = parser.add_subparsers(dest="command")
    studio = sub.add_parser("studio", help="open the visual motion editor")
    studio.add_argument("--port", type=int, default=17321)
    serve = sub.add_parser("serve", help="run the localhost playback service")
    serve.add_argument("--port", type=int, default=17321)
    serve.add_argument("--no-vts", action="store_true")
    serve.add_argument("--hotkeys", action="store_true")
    inspect = sub.add_parser("inspect", help="validate and summarize a .vtmotion package")
    inspect.add_argument("path")
    example = sub.add_parser("create-example", help="write a synthetic CC0 motion package")
    example.add_argument("path", nargs="?", default="example.curious-tilt.vtmotion")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.command in {None, "studio"}:
        from .studio import run_studio
        return run_studio(port=getattr(args, "port", 17321))
    if args.command == "serve":
        asyncio.run(_serve(args.port, not args.no_vts, args.hotkeys))
        return 0
    if args.command == "inspect":
        asset = load_asset(args.path)
        print(f"{asset.manifest.asset_id}: {asset.manifest.name}")
        print(f"duration={asset.duration:.3f}s channels={','.join(asset.published_take.channels)}")
        return 0
    if args.command == "create-example":
        print(save_asset(example_asset(), Path(args.path)))
        return 0
    return 2
