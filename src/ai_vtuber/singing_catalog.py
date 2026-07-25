"""Config-backed singing voice catalog with one DDSP profile per voice."""

from dataclasses import dataclass
import json
from pathlib import Path


SAMPLER_METHODS = {-1: "auto", 0: "euler", 1: "rk4"}
PITCH_EXTRACTORS = {"parselmouth", "dio", "harvest", "crepe", "fcpe", "rmvpe"}
DDSP_PARAMETER_KEYS = {
    "device",
    "speaker_id",
    "speaker_mix",
    "pitch_semitones",
    "formant_shift_semitones",
    "vocal_register_shift_semitones",
    "pitch_extractor",
    "f0_min_hz",
    "f0_max_hz",
    "response_threshold_db",
    "infer_steps",
    "sampler",
    "t_start",
}


def missing_song_message(query: str) -> str:
    """Return the public live reply without exposing voice/model details."""
    return f"{str(query).strip()}暂时还没有学会，换一首吧"


def _contains_cjk(text: str) -> bool:
    return any("\u4e00" <= character <= "\u9fff" for character in text)


@dataclass(frozen=True)
class DDSPParameters:
    """Every quality-affecting option accepted by ``main_reflow.py``."""

    device: str | None
    speaker_id: int
    speaker_mix: dict[int, float] | None
    pitch_semitones: float
    formant_shift_semitones: float
    vocal_register_shift_semitones: float
    pitch_extractor: str
    f0_min_hz: float
    f0_max_hz: float
    response_threshold_db: float
    infer_steps: int | str
    sampler: int
    t_start: float | str

    @property
    def method(self) -> str:
        return SAMPLER_METHODS[self.sampler]

    @property
    def speaker_mix_cli(self) -> str:
        return "None" if self.speaker_mix is None else repr(self.speaker_mix)

@dataclass(frozen=True)
class VoiceProfile:
    voice_id: str
    display_name: str
    aliases: tuple[str, ...]
    model_path: Path
    allowed_live_use: bool
    ddsp: DDSPParameters
    config_path: Path
    library_directory: str

    @property
    def names(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys((self.display_name, self.voice_id, *self.aliases)))

    # Compatibility accessors for existing callers and third-party extensions.
    @property
    def speaker_id(self) -> int:
        return self.ddsp.speaker_id

    @property
    def infer_steps(self) -> int | str:
        return self.ddsp.infer_steps

    @property
    def t_start(self) -> float | str:
        return self.ddsp.t_start

    @property
    def sampler(self) -> int:
        return self.ddsp.sampler

    @property
    def method(self) -> str:
        return self.ddsp.method

    @property
    def pitch(self) -> float:
        return self.ddsp.pitch_semitones

    @property
    def formant_shift(self) -> float:
        return self.ddsp.formant_shift_semitones

    @property
    def vocal_register_shift(self) -> float:
        return self.ddsp.vocal_register_shift_semitones

    @property
    def pitch_extractor(self) -> str:
        return self.ddsp.pitch_extractor


class SingingCatalog:
    def __init__(self, config_path: Path):
        self.config_path = config_path.resolve()
        self.project_root = self.config_path.parents[2]
        data = json.loads(self.config_path.read_text(encoding="utf-8"))
        self.data = data
        self.default_voice_id = str(data["default_voice_id"])
        config_entries = data.get("voice_configs")
        if not isinstance(config_entries, list) or not config_entries:
            raise ValueError("唱歌配置必须包含非空的 voice_configs 列表")

        profiles: dict[str, VoiceProfile] = {}
        claimed_names: dict[str, str] = {}
        claimed_library_directories: dict[str, str] = {}
        for configured_path in config_entries:
            voice_config_path = self._path(str(configured_path))
            profile = self._load_voice_profile(voice_config_path)
            if profile.voice_id in profiles:
                raise ValueError(f"重复的 voice_id：{profile.voice_id}")
            for name in profile.names:
                folded = name.casefold()
                if folded in claimed_names:
                    raise ValueError(
                        f"音色名称或别名重复：{name}（{claimed_names[folded]} / {profile.voice_id}）"
                    )
                claimed_names[folded] = profile.voice_id
            folded_directory = profile.library_directory.casefold()
            if folded_directory in claimed_library_directories:
                raise ValueError(
                    "音色曲库目录重复："
                    f"{profile.library_directory}（"
                    f"{claimed_library_directories[folded_directory]} / {profile.voice_id}）"
                )
            claimed_library_directories[folded_directory] = profile.voice_id
            profiles[profile.voice_id] = profile

        if self.default_voice_id not in profiles:
            raise ValueError(f"default_voice_id not found: {self.default_voice_id}")
        self.profiles = profiles

    def _load_voice_profile(self, path: Path) -> VoiceProfile:
        if not path.is_file():
            raise FileNotFoundError(f"音色配置文件不存在：{path}")
        item = json.loads(path.read_text(encoding="utf-8"))
        required_top = {
            "voice_id", "display_name", "aliases", "model_path",
            "allowed_live_use", "library_directory", "ddsp", "_参数说明",
        }
        missing_top = sorted(required_top - set(item))
        if missing_top:
            raise ValueError(f"{path} 缺少字段：{', '.join(missing_top)}")
        if not isinstance(item["aliases"], list):
            raise ValueError(f"{path}: aliases 必须是列表")
        if not isinstance(item["allowed_live_use"], bool):
            raise ValueError(f"{path}: allowed_live_use 必须是布尔值")

        raw_ddsp = item["ddsp"]
        if not isinstance(raw_ddsp, dict):
            raise ValueError(f"{path} 的 ddsp 必须是对象")
        missing_ddsp = sorted(DDSP_PARAMETER_KEYS - set(raw_ddsp))
        extra_ddsp = sorted(set(raw_ddsp) - DDSP_PARAMETER_KEYS)
        if missing_ddsp:
            raise ValueError(f"{path} 的 ddsp 缺少参数：{', '.join(missing_ddsp)}")
        if extra_ddsp:
            raise ValueError(f"{path} 的 ddsp 包含未知参数：{', '.join(extra_ddsp)}")

        explanations = item["_参数说明"]
        if not isinstance(explanations, dict):
            raise ValueError(f"{path} 的 _参数说明 必须是对象")
        explanation_keys = {"model_path", *DDSP_PARAMETER_KEYS}
        missing_explanations = sorted(
            key for key in explanation_keys
            if (
                not isinstance(explanations.get(key), str)
                or not explanations[key].strip()
                or not _contains_cjk(explanations[key])
            )
        )
        if missing_explanations:
            raise ValueError(f"{path} 缺少中文参数说明：{', '.join(missing_explanations)}")

        speaker_mix = raw_ddsp["speaker_mix"]
        if speaker_mix is not None:
            if not isinstance(speaker_mix, dict) or not speaker_mix:
                raise ValueError(f"{path}: speaker_mix 必须是 null 或非空对象")
            speaker_mix = {int(key): float(value) for key, value in speaker_mix.items()}
            if any(weight < 0 for weight in speaker_mix.values()):
                raise ValueError(f"{path}: speaker_mix 权重不能为负数")
            if sum(speaker_mix.values()) <= 0:
                raise ValueError(f"{path}: speaker_mix 权重总和必须大于 0")

        device = raw_ddsp["device"]
        if device is not None and (not isinstance(device, str) or not device.strip()):
            raise ValueError(f"{path}: device 必须是 null 或非空字符串")
        pitch_extractor = str(raw_ddsp["pitch_extractor"]).lower()
        if pitch_extractor not in PITCH_EXTRACTORS:
            raise ValueError(
                f"{path}: pitch_extractor 必须是 {', '.join(sorted(PITCH_EXTRACTORS))} 之一"
            )
        f0_min = float(raw_ddsp["f0_min_hz"])
        f0_max = float(raw_ddsp["f0_max_hz"])
        if f0_min <= 0 or f0_max <= f0_min:
            raise ValueError(f"{path}: 必须满足 0 < f0_min_hz < f0_max_hz")

        infer_steps = raw_ddsp["infer_steps"]
        if isinstance(infer_steps, str):
            if infer_steps != "auto":
                raise ValueError(f"{path}: infer_steps 字符串只允许 auto")
        else:
            infer_steps = int(infer_steps)
            if infer_steps <= 0:
                raise ValueError(f"{path}: infer_steps 必须大于 0")

        sampler = int(raw_ddsp["sampler"])
        if sampler not in SAMPLER_METHODS:
            raise ValueError(f"{path}: sampler 只允许 -1(auto)、0(euler)、1(rk4)")
        t_start = raw_ddsp["t_start"]
        if isinstance(t_start, str):
            if t_start != "auto":
                raise ValueError(f"{path}: t_start 字符串只允许 auto")
        else:
            t_start = float(t_start)
            if not 0.0 <= t_start <= 1.0:
                raise ValueError(f"{path}: t_start 必须在 0 到 1 之间")

        ddsp = DDSPParameters(
            device=device.strip() if isinstance(device, str) else None,
            speaker_id=int(raw_ddsp["speaker_id"]),
            speaker_mix=speaker_mix,
            pitch_semitones=float(raw_ddsp["pitch_semitones"]),
            formant_shift_semitones=float(raw_ddsp["formant_shift_semitones"]),
            vocal_register_shift_semitones=float(raw_ddsp["vocal_register_shift_semitones"]),
            pitch_extractor=pitch_extractor,
            f0_min_hz=f0_min,
            f0_max_hz=f0_max,
            response_threshold_db=float(raw_ddsp["response_threshold_db"]),
            infer_steps=infer_steps,
            sampler=sampler,
            t_start=t_start,
        )
        model_path = self._path(str(item["model_path"]))
        library_directory = str(item["library_directory"]).strip()
        if (
            not library_directory
            or Path(library_directory).name != library_directory
            or library_directory in {".", ".."}
        ):
            raise ValueError(f"{path}: library_directory 必须是单层目录名")
        return VoiceProfile(
            voice_id=str(item["voice_id"]),
            display_name=str(item["display_name"]),
            aliases=tuple(str(value) for value in item["aliases"]),
            model_path=model_path,
            allowed_live_use=bool(item["allowed_live_use"]),
            ddsp=ddsp,
            config_path=path,
            library_directory=library_directory,
        )

    def _path(self, value: str) -> Path:
        path = Path(value)
        return path if path.is_absolute() else (self.project_root / path).resolve()

    @property
    def voice_names(self) -> tuple[str, ...]:
        return tuple(name for profile in self.profiles.values() for name in profile.names)

    def resolve_voice(self, query: str | None) -> VoiceProfile:
        if not query:
            return self.profiles[self.default_voice_id]
        folded = query.strip().casefold()
        for profile in self.profiles.values():
            if any(folded == name.casefold() for name in profile.names):
                return profile
        raise LookupError(f"未配置音色：{query}")

    def path_setting(self, section: str, key: str) -> Path:
        return self._path(self.data[section][key])

    @property
    def library_root(self) -> Path:
        return self.path_setting("library", "root")

    @property
    def prepared_extensions(self) -> tuple[str, ...]:
        configured = self.data.get("library", {}).get(
            "extensions", [".wav", ".flac", ".ogg", ".mp3"]
        )
        return tuple(
            extension if str(extension).startswith(".") else f".{extension}"
            for extension in (str(item).lower() for item in configured)
        )

    def voice_library_dir(self, voice: VoiceProfile) -> Path:
        return self.library_root / voice.library_directory

    def ensure_library_layout(self) -> None:
        self.library_root.mkdir(parents=True, exist_ok=True)
        for voice in self.profiles.values():
            self.voice_library_dir(voice).mkdir(parents=True, exist_ok=True)

    def resolve_prepared_song(self, query: str, voice: VoiceProfile) -> Path:
        """Resolve an exact original filename from one voice's prepared library."""
        directory = self.voice_library_dir(voice)
        if not directory.is_dir():
            raise LookupError(missing_song_message(query))
        normalized_query = str(query).strip().casefold()
        query_suffix = Path(normalized_query).suffix
        if query_suffix in self.prepared_extensions:
            normalized_query = Path(normalized_query).stem.casefold()
        matches = [
            path for path in directory.iterdir()
            if (
                path.is_file()
                and path.suffix.lower() in self.prepared_extensions
                and path.stem.casefold() == normalized_query
            )
        ]
        if not matches:
            raise LookupError(missing_song_message(query))
        extension_order = {
            extension: index for index, extension in enumerate(self.prepared_extensions)
        }
        matches.sort(key=lambda path: (extension_order[path.suffix.lower()], path.name.casefold()))
        return matches[0]

    def synthesized_output_path(self, source: Path, voice: VoiceProfile) -> Path:
        """Keep the source basename while standardizing generated audio as WAV."""
        return self.voice_library_dir(voice) / f"{source.stem}.wav"

    def validate_live_library(self) -> None:
        """Validate only resources required for live prepared-song playback."""
        if not self.prepared_extensions:
            raise ValueError("library.extensions 不能为空")
        if any(extension not in {".wav", ".flac", ".ogg", ".mp3"} for extension in self.prepared_extensions):
            raise ValueError("直播曲库仅支持 wav、flac、ogg、mp3")
        self.ensure_library_layout()

    def validate_batch_files(self) -> None:
        """Validate local MSST/DDSP resources used only by the offline batch script."""
        required = [
            self.path_setting("msst", "python"),
            self.path_setting("msst", "ffmpeg"),
            self.path_setting("msst", "config_path"),
            self.path_setting("msst", "checkpoint"),
            self.path_setting("ddsp", "python"),
            *(profile.config_path for profile in self.profiles.values()),
            *(profile.model_path for profile in self.profiles.values()),
        ]
        missing = [str(path) for path in required if not path.is_file()]
        if missing:
            raise FileNotFoundError("离线合成配置引用的文件不存在：\n" + "\n".join(missing))

    def validate_files(self) -> None:
        """Backward-compatible alias for offline synthesis validation."""
        self.validate_batch_files()
