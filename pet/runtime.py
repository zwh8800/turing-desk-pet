"""原生应用的私有核心入口：生命周期管道与显式离线预览。"""

from __future__ import annotations

import json
import os
import queue
import select
import sys
import threading
from pathlib import Path

from .config import default_socket_path, default_weather_path
from .daemon import DaemonAlreadyRunning, DaemonError, PetDaemon, build_parser
from .display import UsbScreen
from .header import local_now
from .pets import PetSkinError, load_petdex
from .preview import PreviewScreen
from .screen_state import read_screen_state
from .settings import RuntimeSettings, SettingsError
from .weather import fetch_weather

CONTROL_VERSION = 1
CONTROL_MAX_BYTES = 16 * 1024


class StatusWriter:
    def __init__(self, descriptor: int) -> None:
        self._descriptor = descriptor
        self._messages: queue.Queue[bytes] = queue.Queue(maxsize=16)
        self._snapshot: bytes | None = None
        self._snapshot_lock = threading.Lock()
        self._closing = threading.Event()
        self._thread = threading.Thread(target=self._run, name="pet-core-status", daemon=True)
        os.set_blocking(descriptor, False)
        self._thread.start()

    def send(self, **fields) -> None:
        data = (json.dumps({"controlVersion": CONTROL_VERSION, **fields}, separators=(",", ":")) + "\n").encode("utf-8")
        if fields.get("type") == "snapshot":
            with self._snapshot_lock:
                self._snapshot = data
            return
        try:
            self._messages.put_nowait(data)
        except queue.Full:
            try:
                self._messages.get_nowait()
            except queue.Empty:
                pass
            try:
                self._messages.put_nowait(data)
            except queue.Full:
                pass

    def _run(self) -> None:
        pending = b""
        while not self._closing.is_set() or pending or not self._messages.empty() or self._snapshot is not None:
            if not pending:
                try:
                    pending = self._messages.get_nowait()
                except queue.Empty:
                    with self._snapshot_lock:
                        pending = self._snapshot or b""
                        self._snapshot = None
                    if not pending:
                        try:
                            pending = self._messages.get(timeout=0.05)
                        except queue.Empty:
                            continue
            try:
                _, writable, _ = select.select([], [self._descriptor], [], 0.05)
                if writable:
                    pending = pending[os.write(self._descriptor, pending):]
            except (BrokenPipeError, OSError, ValueError):
                return

    def close(self) -> None:
        self._closing.set()
        self._thread.join(timeout=0.3)


def read_control(descriptor: int, daemon: PetDaemon, writer: StatusWriter, stop: threading.Event) -> None:
    pending = b""
    try:
        while not stop.is_set():
            readable, _, _ = select.select([descriptor], [], [], 0.1)
            if not readable:
                continue
            chunk = os.read(descriptor, 4096)
            if not chunk:
                break
            lines = (pending + chunk).split(b"\n")
            pending = lines.pop()
            for line in lines:
                if len(line) + 1 > CONTROL_MAX_BYTES:
                    return
                try:
                    message = json.loads(line)
                except (ValueError, UnicodeError):
                    continue
                if not isinstance(message, dict) or type(message.get("controlVersion")) is not int or message["controlVersion"] != CONTROL_VERSION:
                    continue
                request_id = message.get("requestId")
                if not isinstance(request_id, str) or not 1 <= len(request_id) <= 128:
                    continue
                if message.get("command") == "stop":
                    writer.send(type="ack", requestId=request_id, command="stop")
                    return
                daemon.submit_control(message)
            if len(pending) >= CONTROL_MAX_BYTES:
                break
    except (OSError, ValueError):
        pass
    finally:
        daemon.request_stop()


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    parser.prog = "pet-core"
    parser.add_argument("--socket", type=Path)
    parser.add_argument("--preview-output", type=Path)
    parser.add_argument("--libusb", type=Path)
    parser.add_argument("--config", type=Path)
    parser.add_argument("--preview-cache", type=Path)
    args = parser.parse_args(argv)
    socket_path = args.socket
    if args.preview_output is not None:
        socket_path = socket_path or args.preview_output / "petd.sock"
        if socket_path.resolve() == default_socket_path().resolve():
            parser.error("预览模式必须使用独立 socket")
    libusb_path = args.libusb
    if getattr(sys, "frozen", False):
        libusb_path = Path(sys._MEIPASS) / "libusb-1.0.dylib"
        if not libusb_path.is_file():
            parser.error("应用包内缺少 libusb 动态库")
    writer = StatusWriter(sys.stdout.fileno())
    control_thread = None
    control_stop = threading.Event()

    def status(value: str) -> None:
        nonlocal control_thread
        writer.send(type="status", status=value)
        if value == "ready":
            control_thread = threading.Thread(
                target=read_control, args=(sys.stdin.fileno(), daemon, writer, control_stop),
                name="pet-core-control", daemon=True,
            )
            control_thread.start()

    try:
        settings = RuntimeSettings(brightness=args.brightness, pet_path=str(Path(args.pet).expanduser().resolve()) if args.pet else None)
        if args.config is not None:
            if args.config.stat().st_size > CONTROL_MAX_BYTES:
                raise SettingsError("配置过大")
            settings = RuntimeSettings.from_wire(json.loads(args.config.read_text(encoding="utf-8")))
        pet = load_petdex(settings.pet_path) if settings.pet_path is not None else None
        if args.preview_output is not None:
            backend_factory = lambda: PreviewScreen(args.preview_output)
        else:
            backend_factory = lambda: UsbScreen(daemon.runtime_settings.brightness, libusb_path=libusb_path)
        cache = args.preview_cache or args.preview_output or Path.home() / "Library/Caches/turing-desk-pet/previews"
        daemon = PetDaemon(
            socket_path=socket_path,
            backend_factory=backend_factory,
            pet=pet,
            runtime_settings=settings,
            wall_clock=local_now,
            weather_path=default_weather_path() if args.preview_output is None else None,
            weather_location_fetcher=(lambda city: fetch_weather(location=city)) if args.preview_output is None else None,
            screen_state=read_screen_state if args.preview_output is None else None,
            status=status,
            control_output=lambda message: writer.send(**message),
            preview_directory=cache,
        )
        daemon.serve_forever()
        return 0
    except DaemonAlreadyRunning:
        writer.send(type="error", code="already_running")
        return 73
    except (DaemonError, PetSkinError, SettingsError, OSError, ValueError):
        writer.send(type="error", code="startup_failed")
        return 1
    finally:
        control_stop.set()
        if control_thread is not None:
            control_thread.join(timeout=0.5)
        writer.close()


if __name__ == "__main__":
    raise SystemExit(main())
