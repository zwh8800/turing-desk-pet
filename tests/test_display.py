"""USB 驱动：用假设备验证 T5 的命令顺序、像素分块与错误隔离。"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
import usb.core
from PIL import Image

from pet import display


class FakeUsbDevice:
    def __init__(self) -> None:
        self.writes: list[tuple[int, bytes, int]] = []
        self.reads: list[tuple[int, int, int]] = []
        self.configuration_calls = 0
        self.fail_writes = False
        self.fail_reads = False
        self.short_write = False

    def set_configuration(self) -> None:
        self.configuration_calls += 1

    def write(self, endpoint: int, payload, timeout: int) -> int:
        data = bytes(payload)
        self.writes.append((endpoint, data, timeout))
        if self.fail_writes:
            raise usb.core.USBError("模拟写入失败")
        if self.short_write and len(data) == 4096:
            return len(data) - 1
        return len(data)

    def read(self, endpoint: int, size: int, timeout: int):
        self.reads.append((endpoint, size, timeout))
        if self.fail_reads:
            raise usb.core.USBError("模拟读取超时")
        return bytes([69]) * size


@pytest.fixture
def usb_env(monkeypatch):
    device = FakeUsbDevice()
    calls: list[tuple] = []
    sleeps: list[float] = []

    def find(**kwargs):
        calls.append(("find", kwargs))
        return device

    def claim(dev, interface):
        calls.append(("claim", dev, interface))

    def release(dev, interface):
        calls.append(("release", dev, interface))

    def dispose(dev):
        calls.append(("dispose", dev))

    monkeypatch.setattr(display.usb.core, "find", find)
    monkeypatch.setattr(display.usb.util, "claim_interface", claim)
    monkeypatch.setattr(display.usb.util, "release_interface", release)
    monkeypatch.setattr(display.usb.util, "dispose_resources", dispose)
    monkeypatch.setattr(display, "time", SimpleNamespace(sleep=sleeps.append))
    return device, calls, sleeps


def test_explicit_libusb_path_uses_only_requested_backend(usb_env, tmp_path, monkeypatch) -> None:
    library = tmp_path / "libusb-1.0.dylib"
    library.write_bytes(b"stub")
    backend = object()
    selected = []

    def get_backend(*, find_library):
        selected.append(find_library("usb-1.0"))
        return backend

    monkeypatch.setattr(display.usb.backend.libusb1, "get_backend", get_backend)
    screen = display.UsbScreen(libusb_path=library)
    screen.open()
    assert selected == [str(library)]
    assert usb_env[1][0][1]["backend"] is backend
    screen.close()


def test_missing_explicit_libusb_never_falls_back(usb_env, tmp_path) -> None:
    with pytest.raises(display.DisplayError, match="包内 libusb"):
        display.UsbScreen(libusb_path=tmp_path / "missing.dylib").open()
    assert not usb_env[1]


def test_bitmap_header_reference_and_coordinates() -> None:
    assert display.bitmap_header(0, 0, 479, 319).hex() == "0000077d3fc5"
    assert display.bitmap_header(10, 20, 300, 239) == bytes([2, 129, 68, 176, 239, 197])
    assert display.command_packet(0, 0, 0, 0, 109) == bytes([0, 0, 0, 0, 0, 109])
    assert display.command_packet(255, 0, 0, 0, 110) == bytes([63, 192, 0, 0, 0, 110])
    # 最后一个字节固定是 0xC5（197）。
    for coords in [(0, 0, 0, 0), (1, 7, 63, 15), (8, 16, 64, 256), (479, 319, 479, 319)]:
        assert display.bitmap_header(*coords)[-1] == 197


def test_rgb565_bytes_little_endian_values() -> None:
    colors = [
        (0, 0, 0),
        (255, 0, 0),
        (0, 255, 0),
        (0, 0, 255),
        (255, 255, 255),
        (8, 4, 8),
    ]
    image = Image.new("RGB", (len(colors), 1))
    image.putdata(colors)
    assert display.rgb565_bytes(image) == bytes(
        [
            0x00, 0x00,
            0x00, 0xF8,
            0xE0, 0x07,
            0x1F, 0x00,
            0xFF, 0xFF,
            0x21, 0x08,
        ]
    )
    # 转换为 RGB 后再编码，非 RGB 输入也不会出错。
    assert len(display.rgb565_bytes(Image.new("RGBA", (480, 320)))) == 480 * 320 * 2


def test_open_sequence_matches_reference_quirks(usb_env) -> None:
    device, calls, sleeps = usb_env
    screen = display.UsbScreen()
    screen.open()

    assert calls[0] == ("find", {"idVendor": 0x1A86, "idProduct": 0x5722})
    assert ("claim", device, 1) in calls
    assert device.configuration_calls == 1
    assert device.reads == [(0x82, 6, 200)]

    payloads = [payload for _, payload, _ in device.writes]
    assert payloads[0] == bytes([69]) * 6  # HELLO
    assert payloads[1] == bytes([0, 0, 0, 0, 0, 109])  # ScreenOn：6 字节命令包
    assert payloads[2] == bytes([0, 0, 0, 0, 0, 110])  # 默认亮度 100%，亮度值 0 放在 x 坐标
    orientation = payloads[3]
    assert len(orientation) == 11
    assert orientation == bytes([121, 0, 0, 0, 0, 121, 103, 1, 224, 1, 64])
    assert all(endpoint == 0x03 and timeout == 10_000 for endpoint, _, timeout in device.writes)
    assert sleeps == [0.1, 0.1, 0.1]

    screen.close()
    assert ("release", device, 1) in calls
    assert ("dispose", device) in calls
    # 不发送 Clear/Reset/ScreenOff 之类额外命令。
    assert len(device.writes) == 4


@pytest.mark.parametrize("percent", [0, 25, 50, 75, 100])
def test_brightness_update_sends_only_one_command(usb_env, percent) -> None:
    device, _, _ = usb_env
    screen = display.UsbScreen()
    screen.open()
    device.writes.clear()
    screen.set_brightness(percent)
    assert [payload for _, payload, _ in device.writes] == [
        display.command_packet(int(255 - percent * 2.55), 0, 0, 0, 110)
    ]
    assert screen._brightness == percent
    screen.close()


def test_brightness_update_requires_connection_and_valid_range(usb_env) -> None:
    screen = display.UsbScreen()
    with pytest.raises(display.DisplayError):
        screen.set_brightness(50)
    screen.open()
    with pytest.raises(ValueError):
        screen.set_brightness(101)
    screen.close()


def test_show_sends_header_then_75_pixel_chunks(usb_env) -> None:
    device, _, sleeps = usb_env
    screen = display.UsbScreen()
    screen.open()
    device.writes.clear()
    sleeps.clear()

    image = Image.new("RGB", (480, 320), (255, 0, 0))
    screen.show(image)

    assert len(device.writes) == 1 + 75
    endpoint, header, timeout = device.writes[0]
    assert endpoint == 0x03 and timeout == 10_000
    assert header == display.bitmap_header(0, 0, 479, 319)
    assert sleeps == [0.01]

    chunks = [payload for _, payload, _ in device.writes[1:]]
    assert len(chunks) == 75
    assert all(len(chunk) == 4096 for chunk in chunks)
    assert sum(len(chunk) for chunk in chunks) == 480 * 320 * 2
    assert chunks[0] == b"\x00\xf8" * 2048
    assert all(ep == 0x03 and timeout == 10_000 for ep, _, timeout in device.writes)

    screen.close()
    # close 幂等，不重复释放。
    device.writes.clear()
    screen.close()
    assert device.writes == []


def test_show_region_sends_only_the_rectangles_pixels(usb_env) -> None:
    device, _, sleeps = usb_env
    screen = display.UsbScreen()
    screen.open()
    device.writes.clear()
    sleeps.clear()

    image = Image.new("RGB", (100, 50), (255, 0, 0))
    image.putpixel((99, 49), (0, 255, 0))
    screen.show_region(image, 37, 21)

    # 480 宽的整屏要 75 块；100×50 的桌宠矩形只需 10,000 字节、3 块。
    assert len(device.writes) == 4
    endpoint, header, timeout = device.writes[0]
    assert endpoint == 0x03 and timeout == 10_000
    assert header == display.bitmap_header(37, 21, 136, 70)
    assert header[-1] == 197
    assert sleeps == [0.01]

    chunks = [payload for _, payload, _ in device.writes[1:]]
    assert [len(chunk) for chunk in chunks] == [4096, 4096, 10000 - 8192]
    assert b"".join(chunks) == display.rgb565_bytes(image)
    assert all(ep == 0x03 and t == 10_000 for ep, _, t in device.writes)
    screen.close()


def test_screen_off_sends_command_108_without_closing_handle(usb_env) -> None:
    device, _, sleeps = usb_env
    screen = display.UsbScreen()
    with pytest.raises(display.DisplayError, match="屏幕尚未打开"):
        screen.off()

    screen.open()
    device.writes.clear()
    sleeps.clear()
    screen.off()

    assert device.writes == [(0x03, bytes([0, 0, 0, 0, 0, 108]), 10_000)]
    assert sleeps == []
    assert screen._device is device
    screen.close()


def test_show_region_accepts_bottom_right_corner_and_rejects_bad_bounds(usb_env) -> None:
    device, _, _ = usb_env
    screen = display.UsbScreen()
    with pytest.raises(display.DisplayError, match="屏幕尚未打开"):
        screen.show_region(Image.new("RGB", (10, 10)), 0, 0)

    screen.open()
    device.writes.clear()
    corner = Image.new("RGB", (1, 1), (0, 255, 0))
    screen.show_region(corner, 479, 319)
    assert device.writes[0][1] == display.bitmap_header(479, 319, 479, 319)
    assert device.writes[1][1] == b"\xe0\x07"

    device.writes.clear()
    invalid = [
        (Image.new("RGB", (0, 0)), 0, 0, "局部画面尺寸必须为正"),
        (Image.new("RGB", (10, 10)), -1, 0, "局部画面超出屏幕"),
        (Image.new("RGB", (10, 10)), 0, -1, "局部画面超出屏幕"),
        (Image.new("RGB", (10, 10)), 471, 0, "局部画面超出屏幕"),
        (Image.new("RGB", (10, 10)), 0, 311, "局部画面超出屏幕"),
    ]
    for image, x, y, message in invalid:
        with pytest.raises(display.DisplayError, match=message):
            screen.show_region(image, x, y)
    assert device.writes == []

    # 局部刷新没有发 Clear/Reset，也没碰整屏。
    image = Image.new("RGB", (20, 20))
    screen.show_region(image, 10, 20)
    assert len(device.writes) == 2
    assert device.writes[0][1] == display.bitmap_header(10, 20, 29, 39)
    assert len(device.writes[1][1]) == 20 * 20 * 2
    screen.close()


def test_read_hello_failure_is_tolerated(usb_env) -> None:
    device, _, _ = usb_env
    device.fail_reads = True
    screen = display.UsbScreen()
    screen.open()
    assert len(device.writes) == 4
    screen.close()


def test_missing_device_raises_display_error_without_claim(monkeypatch) -> None:
    calls: list[tuple] = []
    monkeypatch.setattr(display.usb.core, "find", lambda **kwargs: calls.append(("find", kwargs)))
    monkeypatch.setattr(display.usb.util, "claim_interface", lambda *a: calls.append(("claim", a)))
    screen = display.UsbScreen()
    with pytest.raises(display.DisplayError, match="没有找到 Turing 3.5 寸屏幕"):
        screen.open()
    assert screen._device is None
    assert all(call[0] == "find" for call in calls)


def test_open_failure_releases_claimed_interface(usb_env) -> None:
    device, calls, _ = usb_env
    device.fail_writes = True
    screen = display.UsbScreen()
    with pytest.raises(display.DisplayError, match="USB 写失败"):
        screen.open()
    assert screen._device is None
    assert any(call[0] == "claim" for call in calls)
    assert ("release", device, 1) in calls
    assert ("dispose", device) in calls
    # 下一次尝试仍可正常打开。
    device.fail_writes = False
    screen.open()
    assert screen._device is device
    screen.close()


def test_show_short_write_and_wrong_state_raise_display_error(usb_env) -> None:
    device, _, _ = usb_env
    screen = display.UsbScreen()
    with pytest.raises(display.DisplayError, match="屏幕尚未打开"):
        screen.show(Image.new("RGB", (480, 320)))

    screen.open()
    device.writes.clear()
    with pytest.raises(display.DisplayError, match="屏幕画面尺寸不对"):
        screen.show(Image.new("RGB", (1, 1)))
    assert device.writes == []

    device.short_write = True
    with pytest.raises(display.DisplayError, match="USB 写不完整"):
        screen.show(Image.new("RGB", (480, 320)))
    assert len(device.writes) >= 2  # header + 第一块短写

    device.short_write = False
    device.fail_writes = True
    with pytest.raises(display.DisplayError, match="USB 写失败"):
        screen.show(Image.new("RGB", (480, 320)))
    device.fail_writes = False
    screen.show(Image.new("RGB", (480, 320)))  # 写错误之后仍可重试
    screen.close()


def test_open_retry_after_failed_open(usb_env) -> None:
    device, _, _ = usb_env
    screen = display.UsbScreen(brightness_percent=80)
    screen.open()
    assert device.writes[2][1] == display.command_packet(int(255 - 80 * 2.55), 0, 0, 0, 110)
    screen.close()

    device.writes.clear()
    screen.open()
    assert len(device.writes) == 4
    assert screen._device is device
    screen.close()


@pytest.mark.parametrize(
    ("percent", "encoded"),
    [(0, 255), (10, 229), (50, 127), (80, 51), (100, 0), (-5, 255), (150, 0)],
)
def test_brightness_maps_percent_to_register_and_clamps(usb_env, percent, encoded) -> None:
    device, _, _ = usb_env
    screen = display.UsbScreen(brightness_percent=percent)
    screen.open()
    # 协议是 6 字节命令包，亮度值在 x 坐标：亮度 0 = 硬件值 255，亮度 100 = 硬件值 0。
    assert device.writes[2][1] == display.command_packet(encoded, 0, 0, 0, 110)
    screen.close()
