"""Batch-generate prepared singing audio from local files only."""

import argparse
import asyncio
import logging
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
for stream in (sys.stdout, sys.stderr):
    if hasattr(stream, "reconfigure"):
        stream.reconfigure(encoding="utf-8", errors="replace")

from ai_vtuber.singing_catalog import SingingCatalog
from ai_vtuber.singing_engine import LocalBatchSingingEngine


INPUT_EXTENSIONS = {".wav", ".flac", ".ogg", ".mp3", ".m4a", ".aac"}


def collect_sources(
    explicit: list[Path],
    directories: list[Path],
    recursive: bool,
) -> list[Path]:
    candidates = list(explicit)
    pattern = "**/*" if recursive else "*"
    for directory in directories:
        if not directory.is_dir():
            raise FileNotFoundError(f"输入目录不存在：{directory}")
        candidates.extend(sorted(
            path for path in directory.glob(pattern)
            if path.is_file() and path.suffix.lower() in INPUT_EXTENSIONS
        ))
    result: list[Path] = []
    seen: set[Path] = set()
    for candidate in candidates:
        resolved = candidate.resolve()
        if not resolved.is_file():
            raise FileNotFoundError(f"输入歌曲不存在：{candidate}")
        if resolved.suffix.lower() not in INPUT_EXTENSIONS:
            raise ValueError(f"不支持的输入格式：{resolved}")
        if resolved not in seen:
            seen.add(resolved)
            result.append(resolved)
    return result


async def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "使用本地 MSST 和 DDSP 批量生成直播成品；"
            "不会联网，输出到 output/singing/<音色目录>/<原歌曲名>.wav"
        )
    )
    parser.add_argument("sources", nargs="*", type=Path, help="一个或多个本地歌曲文件")
    parser.add_argument(
        "--input-dir", action="append", default=[], type=Path,
        help="批量读取目录，可重复指定",
    )
    parser.add_argument("--recursive", action="store_true", help="递归扫描输入目录")
    parser.add_argument(
        "--voice", action="append", default=[],
        help="目标音色名/别名，可重复指定；不填则使用默认音色",
    )
    parser.add_argument("--overwrite", action="store_true", help="覆盖同名已有成品")
    parser.add_argument(
        "--continue-on-error", action="store_true",
        help="单个任务失败后继续处理其余歌曲",
    )
    parser.add_argument(
        "--config", type=Path,
        default=ROOT / "data" / "singing" / "config.json",
        help="唱歌配置路径",
    )
    args = parser.parse_args()

    try:
        sources = collect_sources(args.sources, args.input_dir, args.recursive)
    except (FileNotFoundError, ValueError) as exc:
        parser.error(str(exc))
    if not sources:
        parser.error("请提供歌曲文件或 --input-dir")

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(message)s",
    )
    catalog = SingingCatalog(args.config)
    catalog.validate_batch_files()
    catalog.ensure_library_layout()
    voice_queries = args.voice or [None]
    voices = [catalog.resolve_voice(query) for query in voice_queries]
    engine = LocalBatchSingingEngine(catalog)

    failures: list[tuple[Path, str, str]] = []
    for voice in voices:
        for source in sources:
            destination = catalog.synthesized_output_path(source, voice)
            print(f"[{voice.display_name}] {source.name} -> {destination}")
            try:
                result = await engine.synthesize(
                    source, voice, overwrite=args.overwrite
                )
                print(f"完成：{result}")
            except Exception as exc:
                failures.append((source, voice.display_name, str(exc)))
                logging.exception(
                    "合成失败 source=%s voice=%s", source, voice.display_name
                )
                if not args.continue_on_error:
                    break
        if failures and not args.continue_on_error:
            break

    if failures:
        print("\n失败任务：")
        for source, voice_name, error in failures:
            print(f"- [{voice_name}] {source}: {error}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
