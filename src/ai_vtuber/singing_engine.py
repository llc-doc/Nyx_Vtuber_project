"""Offline-only local MSST -> DDSP -> mix engine.

This module is intentionally not imported by the live pipeline.  Live song
requests only select finished files from ``output/singing``.
"""

import asyncio
import logging
from pathlib import Path
import shutil
import tempfile

from .singing_catalog import SingingCatalog, VoiceProfile
from .song_mixer import mix_song


class LocalBatchSingingEngine:
    """Generate prepared songs from local source files for one voice profile."""

    def __init__(self, catalog: SingingCatalog, logger: logging.Logger | None = None):
        self.catalog = catalog
        self.config = catalog.data
        self.logger = logger or logging.getLogger("ai_vtuber")

    async def synthesize(
        self,
        source: Path,
        voice: VoiceProfile,
        *,
        overwrite: bool = False,
    ) -> Path:
        source = source.resolve()
        if not source.is_file():
            raise FileNotFoundError(f"本地歌曲不存在：{source}")
        if not voice.allowed_live_use:
            raise PermissionError(f"音色“{voice.display_name}”未获准用于直播")

        self.catalog.validate_batch_files()
        self.catalog.ensure_library_layout()
        destination = self.catalog.synthesized_output_path(source, voice)
        if destination.exists() and not overwrite:
            raise FileExistsError(f"成品已存在；如需覆盖请使用 --overwrite：{destination}")

        # Keep the workspace on the output volume so the final os.replace is
        # atomic. TemporaryDirectory removes stems and converted vocals even
        # when an external tool fails or the task is cancelled.
        work_parent = self.catalog.library_root.parent
        work_parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".singing-build-", dir=work_parent) as folder:
            job_dir = Path(folder)
            vocal, instrumental = await self._separate(source, job_dir)
            converted = await self._convert(vocal, voice, job_dir)
            temporary_output = job_dir / "final.wav"
            mixing = self.config.get("mixing", {})
            await mix_song(
                self.catalog.path_setting("msst", "ffmpeg"),
                converted,
                instrumental,
                temporary_output,
                float(mixing.get("vocal_volume", 1.0)),
                float(mixing.get("instrumental_volume", 0.72)),
                int(mixing.get("sample_rate", 48000)),
            )
            destination.parent.mkdir(parents=True, exist_ok=True)
            temporary_output.replace(destination)
        self.logger.info(
            "OFFLINE SING complete source=%s voice=%s output=%s",
            source, voice.display_name, destination,
        )
        return destination

    async def _run(self, command: list[str], cwd: Path, label: str) -> None:
        self.logger.info("OFFLINE SING %s command=%s", label, command)
        process = await asyncio.create_subprocess_exec(
            *command,
            cwd=str(cwd),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        try:
            stdout, _ = await process.communicate()
        except asyncio.CancelledError:
            process.kill()
            await process.wait()
            raise
        text = stdout.decode(errors="replace")
        if process.returncode:
            raise RuntimeError(f"{label} 失败（exit={process.returncode}）：{text[-3000:]}")
        self.logger.info(
            "OFFLINE SING %s complete output=%s",
            label, text[-1000:].replace("\n", " | "),
        )

    async def _separate(self, source: Path, job_dir: Path) -> tuple[Path, Path]:
        cfg = self.config["msst"]
        root = self.catalog._path(cfg["root"])
        input_dir, output_dir = job_dir / "msst_input", job_dir / "stems"
        input_dir.mkdir()
        output_dir.mkdir()
        local_source = input_dir / source.name
        shutil.copy2(source, local_source)
        command = [
            str(self.catalog._path(cfg["python"])),
            str(root / "inference.py"),
            "--model_type",
            str(cfg.get("model_type", "bs_roformer")),
            "--config_path",
            str(self.catalog._path(cfg["config_path"])),
            "--start_check_point",
            str(self.catalog._path(cfg["checkpoint"])),
            "--input_folder",
            str(input_dir),
            "--store_dir",
            str(output_dir),
            "--extract_instrumental",
            "--disable_detailed_pbar",
        ]
        await self._run(command, root, "MSST separation")
        stem_dir = output_dir / local_source.stem
        vocal, instrumental = stem_dir / "vocals.wav", stem_dir / "instrumental.wav"
        if not vocal.is_file() or not instrumental.is_file():
            raise FileNotFoundError(f"MSST 未输出预期 stems：{stem_dir}")
        return vocal, instrumental

    async def _convert(self, vocal: Path, voice: VoiceProfile, job_dir: Path) -> Path:
        cfg = self.config["ddsp"]
        root = self.catalog._path(cfg["root"])
        output = job_dir / "converted_vocals.wav"
        command = [
            str(self.catalog._path(cfg["python"])),
            str(root / "main_reflow.py"),
            "-i",
            str(vocal),
            "-m",
            str(voice.model_path),
            "-o",
            str(output),
            "-id",
            str(voice.ddsp.speaker_id),
            "-mix",
            voice.ddsp.speaker_mix_cli,
            "-step",
            str(voice.ddsp.infer_steps),
            "-ts",
            str(voice.ddsp.t_start),
            "-method",
            voice.ddsp.method,
            "-k",
            str(voice.ddsp.pitch_semitones),
            "-f",
            str(voice.ddsp.formant_shift_semitones),
            "-v",
            str(voice.ddsp.vocal_register_shift_semitones),
            "-pe",
            voice.ddsp.pitch_extractor,
            "-fmin",
            str(voice.ddsp.f0_min_hz),
            "-fmax",
            str(voice.ddsp.f0_max_hz),
            "-th",
            str(voice.ddsp.response_threshold_db),
        ]
        if voice.ddsp.device is not None:
            command.extend(["-d", voice.ddsp.device])

        cache_dir = root / "cache"
        existing_cache = set(cache_dir.glob("*.npy")) if cache_dir.is_dir() else set()
        try:
            await self._run(command, root, "DDSP conversion")
        finally:
            # main_reflow.py creates F0 analysis caches globally. Remove only
            # files created by this invocation; preserve pre-existing user data.
            if cache_dir.is_dir():
                for cache_file in set(cache_dir.glob("*.npy")) - existing_cache:
                    try:
                        cache_file.unlink()
                    except OSError:
                        self.logger.warning(
                            "OFFLINE SING could not remove DDSP cache=%s", cache_file
                        )
        if not output.is_file():
            raise FileNotFoundError("DDSP 未生成转换后人声")
        return output
