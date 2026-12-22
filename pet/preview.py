"""开发预览假屏幕：保存完整画面和关屏记录，不访问 USB。"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

from PIL import Image

from .config import SCREEN_HEIGHT, SCREEN_WIDTH
from .display import DisplayError


class PreviewScreen:
    def __init__(self, directory: str | Path) -> None:
        self.directory = Path(directory)
        self._image: Image.Image | None = None
        self._connected = False
        self._powered = False
        self._full_frames = 0
        self._region_frames = 0

    def _save(self) -> None:
        descriptor, name = tempfile.mkstemp(prefix=".screen-", dir=self.directory)
        try:
            with os.fdopen(descriptor, "wb") as handle:
                if self._image is not None and self._powered:
                    self._image.save(handle, format="PNG")
                else:
                    handle.write(json.dumps({
                        "connected": self._connected,
                        "powered": self._powered,
                        "fullFrames": self._full_frames,
                        "regionFrames": self._region_frames,
                    }).encode("utf-8"))
            os.replace(name, self.directory / ("screen.png" if self._powered else "screen.json"))
        finally:
            Path(name).unlink(missing_ok=True)

    def open(self) -> None:
        self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        self._connected = True

    def show(self, image: Image.Image) -> None:
        if not self._connected or image.size != (SCREEN_WIDTH, SCREEN_HEIGHT):
            raise DisplayError("预览屏幕未连接或画面尺寸错误")
        self._image = image.copy()
        self._powered = True
        self._full_frames += 1
        self._save()

    def show_region(self, image: Image.Image, x: int, y: int) -> None:
        if self._image is None or not self._connected or not self._powered:
            raise DisplayError("预览屏幕尚无完整画面")
        if x < 0 or y < 0 or x + image.width > SCREEN_WIDTH or y + image.height > SCREEN_HEIGHT:
            raise DisplayError("预览局部画面越界")
        self._image.paste(image, (x, y))
        self._region_frames += 1
        self._save()

    def set_brightness(self, percent: int) -> None:
        if not self._connected or not 0 <= percent <= 100:
            raise DisplayError("预览屏幕未连接或亮度无效")

    def off(self) -> None:
        self._powered = False
        self._save()

    def close(self) -> None:
        self._connected = False
        self._powered = False
        self._save()
