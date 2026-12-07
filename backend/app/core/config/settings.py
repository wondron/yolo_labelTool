"""进程级设置：常量（app.core.config.constant）加上 config/param/config.yaml。

load_settings() 在启动时读一次。写错的值在这里报错并指出是哪一项，不会带着坏配置启动。
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from app.core.config.constant import (
    BACKEND_DIR,
    CONFIDENCE_MAX,
    CONFIDENCE_MIN,
    CORS_ORIGINS,
    DEFAULT_HOST,
    DEFAULT_PORT,
    DEFAULT_YAML_PATH,
    INTERVAL_MAX_SECONDS,
    INTERVAL_MIN_SECONDS,
    OUTPUT_DIR,
    SERVICE_NAME,
    VERSION,
)


@dataclass(frozen=True, slots=True)
class ApplicationSettings:
    service_name: str = SERVICE_NAME
    version: str = VERSION
    host: str = DEFAULT_HOST
    port: int = DEFAULT_PORT


@dataclass(frozen=True, slots=True)
class CorsSettings:
    origins: tuple[str, ...] = CORS_ORIGINS


@dataclass(frozen=True, slots=True)
class StorageSettings:
    default_save_dir: Path = BACKEND_DIR / "data"
    # 页面上选过的保存位置记在这个文件里，重启后继续用
    choice_file: Path = OUTPUT_DIR / "save_dir.txt"


@dataclass(frozen=True, slots=True)
class VideoSettings:
    extensions: tuple[str, ...] = ("mp4", "mov", "m4v", "avi", "mkv", "webm")
    max_video_bytes: int = 10 * 2**30
    default_interval_seconds: float = 1.0
    max_frames_per_video: int = 5000
    jpeg_quality: int = 95


@dataclass(frozen=True, slots=True)
class AutoLabelSettings:
    # 默认用的 YOLO26 模型；页面上可以换别的
    model_path: Path = BACKEND_DIR / "config" / "model" / "yolo26.onnx"
    confidence: float = 0.25
    use_gpu: bool = True
    device_id: int = 0


@dataclass(frozen=True, slots=True)
class WhackSettings:
    """打地鼠：scrcpy 的启动参数和数据目录。阈值、间隔、类别作用在页面上改（存在 data_dir/config.json）。"""

    # scrcpy-server 文件；None 时自动找（PATH 里 scrcpy 同目录的 → scrcpy-core 包自带的）
    scrcpy_server: Path | None = None
    # adb 可执行文件；None 时自动找（PATH → Android SDK → ANDROID_HOME）
    adb: Path | None = None
    # 画面长边上限（像素），0 为不缩放。检测模型输入 640，1280 足够，解码也快
    max_size: int = 1280
    video_bit_rate: int = 8_000_000
    # 0 为不限
    max_fps: int = 60
    # 数据库 whack.db、关键帧截图、页面上改过的参数
    data_dir: Path = OUTPUT_DIR / "whack"


@dataclass(frozen=True, slots=True)
class LoggingSettings:
    log_dir: Path = OUTPUT_DIR / "logs"
    save_to_file: bool = True


@dataclass(frozen=True, slots=True)
class Settings:
    application: ApplicationSettings = field(default_factory=ApplicationSettings)
    cors: CorsSettings = field(default_factory=CorsSettings)
    storage: StorageSettings = field(default_factory=StorageSettings)
    video: VideoSettings = field(default_factory=VideoSettings)
    auto_label: AutoLabelSettings = field(default_factory=AutoLabelSettings)
    whack: WhackSettings = field(default_factory=WhackSettings)
    logging: LoggingSettings = field(default_factory=LoggingSettings)


# -- config.yaml --------------------------------------------------------------------------


def _section(config: Mapping[str, Any], name: str) -> Mapping[str, Any]:
    section = config.get(name)
    if section is None:
        return {}
    if not isinstance(section, Mapping):
        raise ValueError(f"{name} must be a mapping, got {type(section).__name__}")
    return section


def _number(section: Mapping[str, Any], name: str, key: str, default: float, low: float, high: float) -> float:
    value = section.get(key, default)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"{name}.{key} must be a number, got {value!r}")
    if not low <= value <= high:
        raise ValueError(f"{name}.{key} must be between {low:g} and {high:g}, got {value!r}")
    return float(value)


def _integer(section: Mapping[str, Any], name: str, key: str, default: int, low: int, high: int) -> int:
    value = _number(section, name, key, default, low, high)
    if not value.is_integer():
        raise ValueError(f"{name}.{key} must be a whole number, got {value!r}")
    return int(value)


def _path(section: Mapping[str, Any], name: str, key: str, default: Path) -> Path:
    """Relative paths start at backend/."""
    raw = section.get(key, str(default))
    text = "" if raw is None else str(raw).strip()
    if not text:
        raise ValueError(f"{name}.{key} must not be empty")
    return (BACKEND_DIR / Path(text).expanduser()).resolve()


def _optional_path(section: Mapping[str, Any], key: str) -> Path | None:
    """Empty or missing: None. Relative paths start at backend/."""
    raw = section.get(key)
    text = "" if raw is None else str(raw).strip()
    return (BACKEND_DIR / Path(text).expanduser()).resolve() if text else None


def _boolean(section: Mapping[str, Any], name: str, key: str, default: bool) -> bool:
    value = section.get(key, default)
    if not isinstance(value, bool):
        raise ValueError(f"{name}.{key} must be true or false, got {value!r}")
    return value


def _storage(config: Mapping[str, Any]) -> StorageSettings:
    name = "STORAGE_CONFIG"
    return StorageSettings(
        default_save_dir=_path(_section(config, name), name, "save_dir", StorageSettings().default_save_dir)
    )


def _video(config: Mapping[str, Any]) -> VideoSettings:
    name = "VIDEO_CONFIG"
    section = _section(config, name)
    defaults = VideoSettings()
    raw = section.get("extensions", list(defaults.extensions))
    if not isinstance(raw, list) or not raw:
        raise ValueError(f"{name}.extensions must be a non-empty list, got {raw!r}")
    extensions = tuple(dict.fromkeys(str(item).strip().lower().lstrip(".") for item in raw))
    if not all(item.isascii() and item.isalnum() for item in extensions):
        raise ValueError(f"{name}.extensions must be plain extensions such as mp4, got {raw!r}")
    max_video_gb = _number(section, name, "max_video_gb", defaults.max_video_bytes / 2**30, 0.001, 10_000)
    return VideoSettings(
        extensions=extensions,
        max_video_bytes=int(max_video_gb * 2**30),
        default_interval_seconds=_number(
            section, name, "default_interval_seconds", defaults.default_interval_seconds,
            INTERVAL_MIN_SECONDS, INTERVAL_MAX_SECONDS,
        ),
        max_frames_per_video=_integer(
            section, name, "max_frames_per_video", defaults.max_frames_per_video, 1, 200_000
        ),
        jpeg_quality=_integer(section, name, "jpeg_quality", defaults.jpeg_quality, 50, 100),
    )


def _auto_label(config: Mapping[str, Any]) -> AutoLabelSettings:
    name = "AUTO_LABEL_CONFIG"
    section = _section(config, name)
    defaults = AutoLabelSettings()
    return AutoLabelSettings(
        model_path=_path(section, name, "model_path", defaults.model_path),
        confidence=_number(
            section, name, "confidence", defaults.confidence, CONFIDENCE_MIN, CONFIDENCE_MAX
        ),
        use_gpu=_boolean(section, name, "use_gpu", defaults.use_gpu),
        device_id=_integer(section, name, "device_id", defaults.device_id, 0, 63),
    )


def _whack(config: Mapping[str, Any]) -> WhackSettings:
    name = "WHACK_CONFIG"
    section = _section(config, name)
    defaults = WhackSettings()
    return WhackSettings(
        scrcpy_server=_optional_path(section, "scrcpy_server"),
        adb=_optional_path(section, "adb"),
        max_size=_integer(section, name, "max_size", defaults.max_size, 0, 8192),
        video_bit_rate=_integer(section, name, "video_bit_rate", defaults.video_bit_rate, 500_000, 100_000_000),
        max_fps=_integer(section, name, "max_fps", defaults.max_fps, 0, 240),
        data_dir=_path(section, name, "data_dir", defaults.data_dir),
    )


def load_settings(path: Path = DEFAULT_YAML_PATH) -> Settings:
    config = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(config, Mapping):
        raise ValueError(f"{path} must contain a YAML mapping at the document root")
    return Settings(storage=_storage(config), video=_video(config), auto_label=_auto_label(config), whack=_whack(config))
