"""Turing 3.5 寸 USB 屏驱动；支持整帧写入与桌宠局部矩形刷新。"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Protocol

import numpy as np
import usb.backend.libusb1
import usb.core
import usb.util
from PIL import Image

from .config import (
    BRIGHTNESS_PERCENT,
    SCREEN_HEIGHT,
    SCREEN_WIDTH,
    USB_HELLO_TIMEOUT_MS,
    USB_IN_ENDPOINT,
    USB_INTERFACE,
    USB_OUT_ENDPOINT,
    USB_PIXEL_CHUNK_SIZE,
    USB_PRODUCT_ID,
    USB_VENDOR_ID,
    USB_WRITE_TIMEOUT_MS,
)

_CMD_HELLO = 69
_CMD_SCREEN_OFF = 108
_CMD_SCREEN_ON = 109
_CMD_SET_BRIGHTNESS = 110
_CMD_SET_ORIENTATION = 121
_CMD_DISPLAY_BITMAP = 197


def command_packet(x: int, y: int, ex: int, ey: int, cmd: int) -> bytes:
    """6 字节命令包：坐标打包在前，命令 ID 固定在最后。"""

    return bytes(
        [
            x >> 2,
            ((x & 3) << 6) + (y >> 4),
            ((y & 15) << 4) + (ex >> 6),
            ((ex & 63) << 2) + (ey >> 8),
            ey & 255,
            cmd,
        ]
    )


def bitmap_header(x: int, y: int, ex: int, ey: int) -> bytes:
    """6 字节位图命令：起止坐标都用含端点坐标。"""

    return command_packet(x, y, ex, ey, _CMD_DISPLAY_BITMAP)


def rgb565_bytes(image: Image.Image) -> bytes:
    """RGB888 → RGB565，小端；480×320 正好 307,200 字节。"""

    rgb = np.asarray(image.convert("RGB"), dtype=np.uint16)
    pixels = (
        ((rgb[..., 0] >> 3) << 11) | ((rgb[..., 1] >> 2) << 5) | (rgb[..., 2] >> 3)
    ).astype("<u2")
    return pixels.tobytes()


class DisplayError(RuntimeError):
    """屏幕不可用；只影响显示，不影响 daemon 的状态模型。"""


class ScreenBackend(Protocol):
    def open(self) -> None: ...

    def off(self) -> None: ...

    def set_brightness(self, percent: int) -> None: ...

    def show(self, image: Image.Image) -> None: ...

    def show_region(self, image: Image.Image, x: int, y: int) -> None: ...

    def close(self) -> None: ...


class UsbScreen:
    """按 simple-turing-3.5 实机验证过的命令顺序驱动这块屏。"""

    def __init__(
        self, brightness_percent: int = BRIGHTNESS_PERCENT, *, libusb_path: str | Path | None = None,
    ) -> None:
        self._brightness = max(0, min(100, brightness_percent))
        self._libusb_path = Path(libusb_path) if libusb_path is not None else None
        self._device = None
        self._claimed = False

    def _write(self, payload: bytes | bytearray) -> None:
        try:
            sent = self._device.write(USB_OUT_ENDPOINT, payload, timeout=USB_WRITE_TIMEOUT_MS)
        except usb.core.USBError as exc:
            raise DisplayError(f"USB 写失败：{exc}") from exc
        if sent is not None and sent != len(payload):
            raise DisplayError(f"USB 写不完整：{sent}/{len(payload)} 字节")

    def _command(self, command: int, payload: bytes | None = None) -> None:
        self._write(payload if payload is not None else bytes([command]))

    def open(self) -> None:
        if self._device is not None:
            return
        try:
            options = {}
            if self._libusb_path is not None:
                if not self._libusb_path.is_file():
                    raise DisplayError("包内 libusb 动态库不存在")
                backend = usb.backend.libusb1.get_backend(find_library=lambda _: str(self._libusb_path))
                if backend is None:
                    raise DisplayError("无法加载包内 libusb 动态库")
                options["backend"] = backend
            device = usb.core.find(idVendor=USB_VENDOR_ID, idProduct=USB_PRODUCT_ID, **options)
            if device is None:
                raise DisplayError("没有找到 Turing 3.5 寸屏幕")
            self._device = device
            try:
                device.set_configuration()
            except usb.core.USBError:
                # macOS 上设备枚举时通常已经配置好。
                pass
            usb.util.claim_interface(device, USB_INTERFACE)
            self._claimed = True
            self._init_screen()
        except Exception as exc:
            self.close()
            if isinstance(exc, DisplayError):
                raise
            raise DisplayError(f"打开屏幕失败：{exc}") from exc

    def _init_screen(self) -> None:
        self._command(_CMD_HELLO, bytes([_CMD_HELLO] * 6))
        time.sleep(0.1)
        try:
            self._device.read(USB_IN_ENDPOINT, 6, timeout=USB_HELLO_TIMEOUT_MS)
        except usb.core.USBError:
            # 官方屏通常不回应 HELLO。
            pass
        self._command(_CMD_SCREEN_ON, command_packet(0, 0, 0, 0, _CMD_SCREEN_ON))
        brightness = int(255 - self._brightness * 2.55)
        self._command(
            _CMD_SET_BRIGHTNESS,
            command_packet(brightness, 0, 0, 0, _CMD_SET_BRIGHTNESS),
        )
        time.sleep(0.1)
        orientation = bytearray(11)
        orientation[0] = _CMD_SET_ORIENTATION
        orientation[5] = _CMD_SET_ORIENTATION
        orientation[6] = 103
        orientation[7:9] = SCREEN_WIDTH.to_bytes(2, "big")
        orientation[9:11] = SCREEN_HEIGHT.to_bytes(2, "big")
        self._command(_CMD_SET_ORIENTATION, bytes(orientation))
        time.sleep(0.1)

    def _show_area(self, image: Image.Image, x: int, y: int) -> None:
        width, height = image.size
        # 与参考项目 DisplayPILImage 一致：下发子区域的含端点坐标，像素只发该矩形。
        header = bitmap_header(x, y, x + width - 1, y + height - 1)
        self._command(_CMD_DISPLAY_BITMAP, header)
        time.sleep(0.01)
        data = rgb565_bytes(image)
        for offset in range(0, len(data), USB_PIXEL_CHUNK_SIZE):
            self._write(data[offset : offset + USB_PIXEL_CHUNK_SIZE])

    def set_brightness(self, percent: int) -> None:
        if not 0 <= percent <= 100:
            raise ValueError("亮度必须在 0 到 100 之间")
        if self._device is None:
            raise DisplayError("屏幕尚未打开")
        self._command(_CMD_SET_BRIGHTNESS, command_packet(int(255 - percent * 2.55), 0, 0, 0, _CMD_SET_BRIGHTNESS))
        self._brightness = percent

    def off(self) -> None:
        if self._device is None:
            raise DisplayError("屏幕尚未打开")
        self._command(_CMD_SCREEN_OFF, command_packet(0, 0, 0, 0, _CMD_SCREEN_OFF))

    def show(self, image: Image.Image) -> None:
        if self._device is None:
            raise DisplayError("屏幕尚未打开")
        if image.size != (SCREEN_WIDTH, SCREEN_HEIGHT):
            raise DisplayError(f"屏幕画面尺寸不对：{image.size}")
        self._show_area(image, 0, 0)

    def show_region(self, image: Image.Image, x: int, y: int) -> None:
        """只把 image 写入屏幕上的 (x, y)；不改变矩形以外的像素。"""

        if self._device is None:
            raise DisplayError("屏幕尚未打开")
        width, height = image.size
        if width <= 0 or height <= 0:
            raise DisplayError("局部画面尺寸必须为正")
        if x < 0 or y < 0 or x + width > SCREEN_WIDTH or y + height > SCREEN_HEIGHT:
            raise DisplayError(f"局部画面超出屏幕：({x}, {y}) {width}×{height}")
        self._show_area(image, x, y)

    def close(self) -> None:
        device, self._device = self._device, None
        claimed, self._claimed = self._claimed, False
        if device is None:
            return
        if claimed:
            try:
                usb.util.release_interface(device, USB_INTERFACE)
            except usb.core.USBError:
                pass
        try:
            usb.util.dispose_resources(device)
        except usb.core.USBError:
            pass
