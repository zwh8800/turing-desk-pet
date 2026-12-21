"""集中放置默认参数，不做配置界面；亮度与桌宠素材可由 petd 命令行覆盖。"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

SCREEN_WIDTH = 480
SCREEN_HEIGHT = 320

USB_VENDOR_ID = 0x1A86
USB_PRODUCT_ID = 0x5722
USB_INTERFACE = 1
USB_OUT_ENDPOINT = 0x03
USB_IN_ENDPOINT = 0x82
USB_PIXEL_CHUNK_SIZE = 4096
USB_WRITE_TIMEOUT_MS = 10_000
USB_HELLO_TIMEOUT_MS = 200
BRIGHTNESS_PERCENT = 100

SOCKET_MAX_LINE_BYTES = 16 * 1024
CLIENT_TIMEOUT_SECONDS = 0.1
SCREEN_RETRY_SECONDS = 5.0
SCREEN_STATE_POLL_SECONDS = 1.0
PET_ANIMATION_INTERVAL_MS = 1_000
WEATHER_REFRESH_SECONDS = 600
WEATHER_FETCH_TIMEOUT_SECONDS = 5.0
WEATHER_MAX_AGE_SECONDS = 2 * 60 * 60


@dataclass(frozen=True, slots=True)
class DisplaySettings:
    """展示时长；测试可以缩短，正式运行使用默认值。"""

    done_ttl_ms: int = 20_000
    failed_ttl_ms: int = 30_000
    queued_stale_ms: int = 10 * 60_000


DEFAULT_SETTINGS = DisplaySettings()


def state_dir() -> Path:
    return Path.home() / "Library" / "Application Support" / "turing-desk-pet"


def default_socket_path() -> Path:
    return state_dir() / "petd.sock"


def default_weather_path() -> Path:
    return state_dir() / "weather.json"


def ensure_state_dir() -> Path:
    directory = state_dir()
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(directory, 0o700)
    return directory
