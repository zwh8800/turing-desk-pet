"""petd：本地 Unix socket → 状态模型 → 单线程写屏。"""

from __future__ import annotations

import argparse
import errno
import fcntl
import os
import queue
import selectors
import signal
import socket
import stat
import sys
import threading
import time
import uuid
from collections.abc import Callable, Sequence
from dataclasses import replace
from datetime import datetime
from pathlib import Path

from .config import (
    BRIGHTNESS_PERCENT,
    CLIENT_TIMEOUT_SECONDS,
    DisplaySettings,
    PET_ANIMATION_INTERVAL_MS,
    SCREEN_RETRY_SECONDS,
    SCREEN_STATE_POLL_SECONDS,
    SOCKET_MAX_LINE_BYTES,
    WEATHER_REFRESH_SECONDS,
    default_socket_path,
    default_weather_path,
    ensure_state_dir,
)
from .display import ScreenBackend, UsbScreen
from .header import HeaderInfo, build_header, local_now
from .model import PetModel, Scene, SceneKind
from .pets import BUILTIN_PET_DETAILS, PetAtlas, PetSkinError, load_petdex
from .protocol import ProtocolError, decode_event
from .settings import RuntimeSettings, SettingsError, WeatherCity
from .render import animation_frame_count, pet_region, render
from .screen_state import screen_is_usable
from .weather import Weather, fetch_weather, load_weather, write_weather


def monotonic_ms() -> int:
    return time.monotonic_ns() // 1_000_000


class DaemonError(RuntimeError):
    pass


class DaemonAlreadyRunning(DaemonError):
    pass


class PetDaemon:
    def __init__(
        self,
        socket_path: str | Path | None = None,
        *,
        backend_factory: Callable[[], ScreenBackend] = UsbScreen,
        clock_ms: Callable[[], int] = monotonic_ms,
        model: PetModel | None = None,
        pet: PetAtlas | None = None,
        retry_seconds: float = SCREEN_RETRY_SECONDS,
        animation_interval_ms: int = PET_ANIMATION_INTERVAL_MS,
        screen_usable: Callable[[], bool] | None = None,
        screen_state_poll_seconds: float = SCREEN_STATE_POLL_SECONDS,
        wall_clock: Callable[[], datetime] | None = None,
        weather_path: str | Path | None = None,
        weather_fetcher: Callable[[], Weather] | None = None,
        weather_location_fetcher: Callable[[WeatherCity | None], Weather] | None = None,
        weather_refresh_seconds: float = WEATHER_REFRESH_SECONDS,
        log: Callable[[str], None] | None = None,
        status: Callable[[str], None] | None = None,
        runtime_settings: RuntimeSettings | None = None,
        screen_state: Callable[[], tuple[bool, bool]] | None = None,
        control_output: Callable[[dict], None] | None = None,
        preview_directory: str | Path | None = None,
    ) -> None:
        self.socket_path = Path(socket_path) if socket_path is not None else default_socket_path()
        self._backend_factory = backend_factory
        self._clock_ms = clock_ms
        self._model = model if model is not None else PetModel()
        self._pet = pet
        self._retry_ms = max(0.0, retry_seconds * 1000)
        self._animation_interval_ms = max(1, animation_interval_ms)
        self._screen_usable = screen_usable
        self._screen_state_poll_seconds = max(0.001, screen_state_poll_seconds)
        self._wall_clock = wall_clock
        self._weather_path = Path(weather_path) if weather_path is not None else None
        if (weather_fetcher is not None or weather_location_fetcher is not None) and self._weather_path is None:
            raise ValueError("启用天气刷新需要 weather_path")
        self._weather_fetcher = weather_fetcher
        self._weather_location_fetcher = weather_location_fetcher
        self._weather_lock = threading.Lock()
        self._weather_signal = threading.Event()
        self._weather_generation = 0
        self._weather_invalidated = False
        self._weather_status = "unknown"
        self._weather_refresh_seconds = max(0.01, weather_refresh_seconds)
        self._weather_stop = threading.Event()
        self._weather_thread: threading.Thread | None = None
        self._log_fn = log
        self._status_fn = status
        self._lock_fd: int | None = None
        self._stop_requested = False
        self._socket_created = False
        self._wake_write: socket.socket | None = None
        self._last_screen_error: str | None = None
        self.runtime_settings = runtime_settings or RuntimeSettings()
        if runtime_settings is not None:
            self._model.settings = DisplaySettings(
                done_ttl_ms=runtime_settings.done_seconds * 1000,
                failed_ttl_ms=runtime_settings.failed_seconds * 1000,
            )
        self._screen_state = screen_state
        self._control_output = control_output
        self._preview_directory = Path(preview_directory) if preview_directory is not None else None
        self._controls: queue.Queue[tuple[dict, RuntimeSettings | None, PetAtlas | None]] = queue.Queue(maxsize=32)
        self._paused = False
        self._generation = 0
        self._displayed_revision: int | None = None
        self._screen_status = "starting"
        self._sources: dict[str, dict] = {}
        self._last_snapshot: dict | None = None

    def _emit(self, **message) -> None:
        if self._control_output is not None:
            try:
                self._control_output(message)
            except Exception:
                pass

    def submit_control(self, message: dict) -> None:
        command = message.get("command")
        request_id = message["requestId"]
        if not isinstance(command, str):
            self._emit(type="error", requestId=request_id, code="unknown_command")
            return
        settings = None
        pet = None
        if command in {"validate_config", "apply_config"}:
            try:
                settings = RuntimeSettings.from_wire(message.get("config"))
                pet = load_petdex(settings.pet_path) if settings.pet_path is not None else None
            except (SettingsError, PetSkinError, OSError):
                self._emit(type="result", requestId=request_id, ok=False, code="invalid_config")
                return
            if command == "validate_config":
                self._emit(type="result", requestId=request_id, ok=True, phase="validated")
                return
        elif command == "preview" and "petPath" in message:
            try:
                settings = RuntimeSettings.from_wire({"schemaVersion": 1, "petPath": message["petPath"]})
                pet = load_petdex(settings.pet_path) if settings.pet_path is not None else None
            except (SettingsError, PetSkinError, OSError):
                self._emit(type="result", requestId=request_id, ok=False, code="preview_failed")
                return
        elif command not in {"pause", "resume", "reconnect", "snapshot", "preview", "refresh_weather"}:
            self._emit(type="error", requestId=request_id, code="unknown_command")
            return
        try:
            self._controls.put_nowait((message, settings, pet))
        except queue.Full:
            self._emit(type="result", requestId=request_id, ok=False, code="busy")
            return
        self._wake()

    def _process_controls(self, screen):
        for _ in range(32):
            try:
                message, settings, pet = self._controls.get_nowait()
            except queue.Empty:
                break
            command = message["command"]
            request_id = message["requestId"]
            if command == "apply_config":
                assert settings is not None
                current = self.runtime_settings
                if settings.revision < current.revision or (settings.revision == current.revision and settings != current):
                    self._emit(type="result", requestId=request_id, ok=False, code="stale_revision")
                    continue
                if settings != current:
                    if screen is not None and settings.brightness != current.brightness:
                        try:
                            screen.set_brightness(settings.brightness)
                        except Exception as exc:
                            self._report_unavailable(exc)
                            self._close_screen(screen)
                            screen = None
                    with self._weather_lock:
                        weather_changed = (settings.weather_enabled, settings.weather_city) != (current.weather_enabled, current.weather_city)
                        self.runtime_settings = settings
                        if weather_changed:
                            self._weather_generation += 1
                            self._weather_invalidated = True
                            self._weather_status = "unknown" if settings.weather_enabled else "disabled"
                            self._weather_signal.set()
                    self._pet = pet
                    self._model.settings = replace(
                        self._model.settings, done_ttl_ms=settings.done_seconds * 1000,
                        failed_ttl_ms=settings.failed_seconds * 1000,
                    )
                    self._generation += 1
                self._emit(type="result", requestId=request_id, ok=True, phase="applied", revision=settings.revision)
            elif command in {"pause", "resume"}:
                self._paused = command == "pause"
                self._generation += 1
                self._emit(type="result", requestId=request_id, ok=True)
            elif command == "reconnect":
                if screen is not None:
                    self._turn_off_screen(screen, "正在重新连接副屏")
                    screen = None
                self._generation += 1
                self._emit(type="result", requestId=request_id, ok=True)
            elif command == "refresh_weather":
                with self._weather_lock:
                    if self.runtime_settings.weather_enabled and self._weather_thread is not None and self._weather_status != "loading":
                        self._weather_signal.set()
                self._emit(type="result", requestId=request_id, ok=True)
            elif command == "preview":
                self._generate_preview(message, pet)
            elif command == "snapshot":
                self._last_snapshot = None
                self._emit(type="result", requestId=request_id, ok=True)
        return screen

    def _generate_preview(self, message: dict, pet: PetAtlas | None = None) -> None:
        try:
            kind = SceneKind(message.get("scene"))
            thumbnail = message.get("thumbnail", False)
            scale = message.get("scale", 1)
            if (type(thumbnail) is not bool or type(scale) is not int or scale not in (1, 2)
                    or self._preview_directory is None):
                raise ValueError("预览参数无效")
            selected = pet if "petPath" in message else self._pet
            details = selected.details if selected is not None else BUILTIN_PET_DETAILS
            image = render(Scene(kind=kind), selected, None, scale=scale)
            if thumbnail:
                image = image.crop(tuple(value * scale for value in pet_region(selected)))
            self._preview_directory.mkdir(parents=True, exist_ok=True, mode=0o700)
            name = f"preview-{uuid.uuid4().hex}.png"
            path = self._preview_directory / name
            descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(descriptor, "wb") as handle:
                image.save(handle, format="PNG")
        except (ValueError, OSError):
            self._emit(type="result", requestId=message["requestId"], ok=False, code="preview_failed")
        else:
            self._emit(
                type="result",
                requestId=message["requestId"],
                ok=True,
                filename=name,
                **details.to_wire(),
            )

    def _visible_scene(self, scene: Scene) -> Scene:
        if self.runtime_settings.show_titles:
            return scene
        return replace(scene, title="", working_titles=(), recent_tasks=())

    def _publish_snapshot(self) -> None:
        scene = self._visible_scene(self._model.current_scene)
        snapshot = {
            "activeRevision": self.runtime_settings.revision,
            "displayedRevision": self._displayed_revision,
            "paused": self._paused,
            "screen": self._screen_status,
            "scene": {"kind": scene.kind.value, "source": scene.source},
            "sources": dict(self._sources),
            "weather": self._weather_summary(),
        }
        if snapshot != self._last_snapshot:
            self._last_snapshot = snapshot
            self._emit(type="snapshot", snapshot=snapshot)

    def _log(self, message: str) -> None:
        if self._log_fn is not None:
            self._log_fn(message)
        else:
            print(message, file=sys.stderr, flush=True)

    def _status(self, value: str) -> None:
        if self._screen_status == value:
            return
        self._screen_status = value
        self._publish_snapshot()
        if self._status_fn is not None:
            try:
                self._status_fn(value)
            except Exception:
                pass

    def _acquire_lock(self) -> None:
        self._prepare_directory()
        path = self.socket_path.with_name(f"{self.socket_path.name}.lock")
        descriptor = None
        try:
            descriptor = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
            info = os.fstat(descriptor)
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1:
                raise DaemonError("进程锁不是当前用户的普通文件")
            os.fchmod(descriptor, 0o600)
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            if descriptor is not None:
                os.close(descriptor)
            raise DaemonAlreadyRunning("已有 petd 在运行（进程锁被占用）") from exc
        except (OSError, DaemonError) as exc:
            if descriptor is not None:
                os.close(descriptor)
            raise DaemonError(f"无法取得进程锁：{exc}") from exc
        self._lock_fd = descriptor

    def _release_lock(self) -> None:
        if self._lock_fd is not None:
            os.close(self._lock_fd)
            self._lock_fd = None

    def handle_line(self, raw: bytes | str) -> bool:
        """校验并应用一行事件；失败只影响这一条，调用方无需处理异常。"""

        try:
            event = decode_event(raw)
        except (ProtocolError, ValueError, TypeError):
            return False
        self._model.handle(event, self._clock_ms())
        self._sources[event.source] = {
            "event": event.event,
            "receivedAt": self._wall_clock().timestamp() if self._wall_clock is not None else time.time(),
        }
        return True

    def _wake(self) -> None:
        writer = self._wake_write
        if writer is None:
            return
        try:
            writer.send(b"x")
        except (BlockingIOError, OSError):
            pass

    def request_stop(self) -> None:
        self._stop_requested = True
        self._wake()

    def _on_signal(self, signum, frame) -> None:  # noqa: ANN001
        self.request_stop()

    def _prepare_directory(self) -> None:
        try:
            if self.socket_path == default_socket_path():
                ensure_state_dir()
            else:
                self.socket_path.parent.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise DaemonError(f"无法准备状态目录：{exc}") from exc

    def _remove_stale_socket(self) -> None:
        path = self.socket_path
        if not (path.exists() or path.is_symlink()):
            return
        if not stat.S_ISSOCK(path.lstat().st_mode):
            raise DaemonError(f"路径已存在且不是 socket：{path}")
        probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        probe.settimeout(CLIENT_TIMEOUT_SECONDS)
        try:
            probe.connect(str(path))
        except (ConnectionRefusedError, FileNotFoundError):
            try:
                path.unlink()
            except FileNotFoundError:
                pass
        except OSError as exc:
            if exc.errno in {errno.ECONNREFUSED, errno.ENOENT}:
                try:
                    path.unlink()
                except FileNotFoundError:
                    pass
            elif exc.errno == errno.ETIMEDOUT or isinstance(exc, TimeoutError):
                raise DaemonAlreadyRunning("已有 petd 在运行（连接等待超时）") from exc
            else:
                raise DaemonError(f"无法检查已有 socket：{exc}") from exc
        else:
            raise DaemonAlreadyRunning("已有 petd 在运行")
        finally:
            probe.close()

    def _bind(self) -> socket.socket:
        self._prepare_directory()
        self._remove_stale_socket()
        server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        previous_umask = None
        try:
            previous_umask = os.umask(0o177)
            server.bind(str(self.socket_path))
            os.chmod(self.socket_path, 0o600)
        except OSError as exc:
            server.close()
            raise DaemonError(f"无法监听 {self.socket_path}：{exc}") from exc
        finally:
            if previous_umask is not None:
                os.umask(previous_umask)
        self._socket_created = True
        server.listen(32)
        server.setblocking(False)
        return server

    def _cleanup_socket(self) -> None:
        if not self._socket_created:
            return
        self._socket_created = False
        try:
            if stat.S_ISSOCK(self.socket_path.lstat().st_mode):
                self.socket_path.unlink()
        except FileNotFoundError:
            pass
        except OSError:
            pass

    def _read_line(self, conn: socket.socket) -> bytes | None:
        limit = SOCKET_MAX_LINE_BYTES + 1
        data = bytearray()
        deadline = time.monotonic() + CLIENT_TIMEOUT_SECONDS
        while b"\n" not in data and len(data) < limit:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            conn.settimeout(remaining)
            try:
                chunk = conn.recv(min(4096, limit - len(data)))
            except (socket.timeout, TimeoutError, OSError):
                break
            if not chunk:
                break
            data.extend(chunk)
        line, separator, _ = bytes(data).partition(b"\n")
        if not separator and len(line) > SOCKET_MAX_LINE_BYTES:
            return None
        if not line:
            return None
        return line

    def _accept_pending(self, server: socket.socket) -> None:
        while not self._stop_requested:
            try:
                conn, _ = server.accept()
            except BlockingIOError:
                return
            except OSError:
                return
            try:
                raw = self._read_line(conn)
                if raw is not None:
                    self.handle_line(raw)
            finally:
                conn.close()

    def _drain_wakeup(self, wake_read: socket.socket) -> None:
        while True:
            try:
                if not wake_read.recv(1024):
                    return
            except BlockingIOError:
                return
            except OSError:
                return

    def _wait_seconds(
        self,
        *,
        now_ms: int,
        scene: Scene,
        last_displayed: Scene | None,
        screen_present: bool,
        next_attempt_ms: int,
        next_frame_ms: int | None = None,
        header: HeaderInfo | None = None,
        last_header: HeaderInfo | None = None,
        wall_now: datetime | None = None,
        display_allowed: bool = True,
    ) -> float | None:
        waits: list[float] = []
        if (self._screen_usable is not None or self._screen_state is not None) and (screen_present or not display_allowed):
            # 屏幕亮着或当前不允许亮屏时定期检查；断屏重试仍按原来的间隔。
            waits.append(self._screen_state_poll_seconds)
        if not display_allowed and screen_present:
            return 0.0
        if display_allowed:
            if not screen_present:
                waits.append((next_attempt_ms - now_ms) / 1000)
            elif scene != last_displayed or (header is not None and header != last_header):
                return 0.0
            else:
                if next_frame_ms is not None:
                    waits.append((next_frame_ms - now_ms) / 1000)
                if wall_now is not None:
                    # 日期/时间/天气都在顶栏，每到整分钟醒一次检查是否需要整屏更新。
                    waits.append(
                        max(0.001, 60.0 - wall_now.second - wall_now.microsecond / 1_000_000)
                    )
        deadline = self._model.next_deadline_ms()
        if deadline is not None:
            waits.append((deadline - now_ms) / 1000)
        if not waits:
            return None
        return max(0.0, min(waits))

    def _header_for(self, wall_now: datetime | None) -> HeaderInfo | None:
        if wall_now is None:
            return None
        weather = self._cached_weather(wall_now.timestamp())
        return build_header(wall_now, weather, weather_enabled=self.runtime_settings.weather_enabled)

    def _cached_weather(self, now_epoch: float) -> Weather | None:
        with self._weather_lock:
            if self._weather_path is None or self._weather_invalidated or not self.runtime_settings.weather_enabled:
                return None
            return load_weather(self._weather_path, now_epoch=now_epoch, location=self.runtime_settings.weather_location)

    def _weather_summary(self) -> dict:
        now = self._wall_clock().timestamp() if self._wall_clock is not None else time.time()
        weather = self._cached_weather(now)
        with self._weather_lock:
            status = self._weather_status if self.runtime_settings.weather_enabled else "disabled"
        if status in {"unknown", "fresh"}:
            status = "fresh" if weather is not None else "unknown"
        return {"status": status, "city": weather.city if weather else None,
                "text": weather.display_text if weather else None, "fetchedAt": weather.fetched_at if weather else None}

    def _weather_loop(self) -> None:
        delay: float | None = 0
        last_attempt_ms: int | None = None
        last_generation: int | None = None
        while not self._weather_stop.is_set():
            self._weather_signal.wait(delay)
            self._weather_signal.clear()
            with self._weather_lock:
                if self._weather_stop.is_set():
                    return
                settings = self.runtime_settings
                generation = self._weather_generation
                if not settings.weather_enabled:
                    self._weather_status = "disabled"
                    delay = None
                    continue
                now_ms = self._clock_ms()
                minimum_ms = min(30_000, self._weather_refresh_seconds * 1000)
                if last_generation == generation and last_attempt_ms is not None and now_ms - last_attempt_ms < minimum_ms:
                    delay = (minimum_ms - (now_ms - last_attempt_ms)) / 1000
                    continue
                last_generation, last_attempt_ms = generation, now_ms
                self._weather_status = "loading"
            self._wake()
            try:
                if self._weather_location_fetcher is not None:
                    weather = self._weather_location_fetcher(settings.weather_city)
                else:
                    weather = self._weather_fetcher()
                with self._weather_lock:
                    if generation != self._weather_generation or not self.runtime_settings.weather_enabled or self._weather_stop.is_set():
                        delay = 0
                        continue
                    write_weather(self._weather_path, weather, location=settings.weather_location)
                    self._weather_invalidated = False
                    self._weather_status = "fresh"
            except Exception:
                with self._weather_lock:
                    if generation == self._weather_generation:
                        self._weather_status = "error"
                self._log("天气更新失败；保留同一城市的有效缓存。")
            else:
                self._log("天气缓存已更新。")
            self._wake()
            delay = self._weather_refresh_seconds

    def _start_weather_refresh(self) -> None:
        if self._weather_fetcher is None and self._weather_location_fetcher is None:
            return
        self._weather_stop.clear()
        self._weather_thread = threading.Thread(
            target=self._weather_loop,
            name="petd-weather",
            daemon=True,
        )
        self._weather_thread.start()

    def _stop_weather_refresh(self) -> None:
        self._weather_stop.set()
        self._weather_signal.set()
        thread = self._weather_thread
        if thread is not None:
            thread.join(timeout=0.5)
            self._weather_thread = None

    def _next_frame_deadline(self, base_ms: int, now_ms: int) -> int:
        deadline = base_ms + self._animation_interval_ms
        if deadline <= now_ms:
            deadline = now_ms + self._animation_interval_ms
        return deadline

    def _open_screen(self):
        backend = None
        try:
            backend = self._backend_factory()
            backend.open()
            return backend
        except Exception as exc:
            if backend is not None:
                try:
                    backend.close()
                except Exception:
                    pass
            self._report_unavailable(exc)
            return None

    def _report_unavailable(self, exc: Exception) -> None:
        message = f"屏幕不可用：{exc}"
        if message != self._last_screen_error:
            self._last_screen_error = message
            self._log(message)
            self._status("unavailable")

    def _close_screen(self, backend) -> None:
        try:
            backend.close()
        except Exception:
            pass

    def _screen_is_allowed(self) -> bool:
        if self._paused:
            return False
        if self._screen_state is not None:
            try:
                locked, asleep = self._screen_state()
                return not locked and (not self.runtime_settings.follow_sleep or not asleep)
            except Exception:
                self._report_unavailable(RuntimeError("无法读取锁屏状态"))
                return False
        checker = self._screen_usable
        if checker is None:
            return True
        try:
            return bool(checker())
        except Exception as exc:
            self._report_unavailable(RuntimeError(f"无法读取锁屏状态：{exc}"))
            return False

    def _turn_off_screen(
        self, backend, message: str = "主屏已锁屏或休眠，副屏已关闭",
    ) -> None:
        try:
            backend.off()
        except Exception as exc:
            self._report_unavailable(exc)
        else:
            self._log(message)
            self._status("off")
        finally:
            self._close_screen(backend)

    def _loop(self, server: socket.socket, wake_read: socket.socket, wake_write: socket.socket) -> None:
        self._wake_write = wake_write
        selector = selectors.DefaultSelector()
        selector.register(server, selectors.EVENT_READ, "server")
        selector.register(wake_read, selectors.EVENT_READ, "wake")
        screen = None
        last_displayed: Scene | None = None
        last_header: HeaderInfo | None = None
        next_attempt_ms = 0
        tick = 0
        next_frame_ms: int | None = None
        generation = self._generation
        try:
            while not self._stop_requested:
                self._publish_snapshot()
                now_ms = self._clock_ms()
                scene = self._visible_scene(self._model.advance(now_ms))
                wall_now = self._wall_clock() if self._wall_clock is not None else None
                header = self._header_for(wall_now)
                allowed = self._screen_is_allowed()
                timeout = self._wait_seconds(
                    now_ms=now_ms,
                    scene=scene,
                    last_displayed=last_displayed,
                    screen_present=screen is not None,
                    next_attempt_ms=next_attempt_ms,
                    next_frame_ms=next_frame_ms,
                    header=header,
                    last_header=last_header,
                    wall_now=wall_now,
                    display_allowed=allowed,
                )
                for key, _ in selector.select(timeout):
                    if key.data == "wake":
                        self._drain_wakeup(wake_read)
                    elif key.data == "server":
                        self._accept_pending(server)
                if self._stop_requested:
                    break

                screen = self._process_controls(screen)
                if generation != self._generation:
                    generation = self._generation
                    last_displayed = None
                    last_header = None
                    next_attempt_ms = 0
                    next_frame_ms = None
                now_ms = self._clock_ms()
                scene = self._visible_scene(self._model.advance(now_ms))
                wall_now = self._wall_clock() if self._wall_clock is not None else None
                header = self._header_for(wall_now)
                allowed = self._screen_is_allowed()
                self._publish_snapshot()
                if not allowed:
                    if screen is not None:
                        self._turn_off_screen(screen)
                        screen = None
                    self._status("paused" if self._paused else "off")
                    last_displayed = None
                    last_header = None
                    next_attempt_ms = 0
                    tick = 0
                    next_frame_ms = None
                    continue
                newly_connected = False
                if screen is None:
                    if now_ms < next_attempt_ms:
                        continue
                    screen = self._open_screen()
                    if screen is None:
                        next_attempt_ms = self._clock_ms() + self._retry_ms
                        last_displayed = None
                        last_header = None
                        tick = 0
                        next_frame_ms = None
                        continue
                    newly_connected = True
                    last_displayed = None
                    last_header = None
                    tick = 0
                    next_frame_ms = None

                full = scene != last_displayed or (header is not None and header != last_header)
                if not full and (next_frame_ms is None or now_ms < next_frame_ms):
                    continue
                target_tick = 0 if full else tick + 1

                try:
                    if full:
                        # 状态、文案、素材、底色或顶栏时刻/天气变化：整屏重绘一次。
                        screen.show(render(scene, self._pet, 0 if self.runtime_settings.animation else None, header=header))
                    else:
                        # 同一场景的 1 fps 动画：只传输桌宠可能变化的矩形。
                        image = render(scene, self._pet, target_tick, header=header)
                        left, top, right, bottom = pet_region(self._pet)
                        screen.show_region(image.crop((left, top, right, bottom)), left, top)
                except Exception as exc:
                    self._report_unavailable(exc)
                    self._close_screen(screen)
                    screen = None
                    last_displayed = None
                    last_header = None
                    next_attempt_ms = self._clock_ms() + self._retry_ms
                    tick = 0
                    next_frame_ms = None
                    continue
                if full:
                    last_displayed = scene
                    last_header = header
                    self._displayed_revision = self.runtime_settings.revision
                    self._publish_snapshot()
                    tick = 0
                    if self.runtime_settings.animation and animation_frame_count(scene, self._pet) > 1:
                        # 整屏写入本身可能耗时数秒；写完后重新计时，避免立刻追赶一帧。
                        now_ms = self._clock_ms()
                        next_frame_ms = self._next_frame_deadline(now_ms, now_ms)
                    else:
                        next_frame_ms = None
                    if newly_connected:
                        self._last_screen_error = None
                        self._log("屏幕已连接")
                        self._status("connected")
                else:
                    tick = target_tick
                    assert next_frame_ms is not None
                    next_frame_ms = self._next_frame_deadline(next_frame_ms, self._clock_ms())
        finally:
            self._wake_write = None
            if screen is not None:
                self._turn_off_screen(screen, "桌宠服务正在停止，副屏已关闭")
            selector.close()

    def serve_forever(self) -> None:
        self._stop_requested = False
        server: socket.socket | None = None
        wake_read: socket.socket | None = None
        wake_write: socket.socket | None = None
        previous_handlers = {}
        started = False
        is_main = threading.current_thread() is threading.main_thread()
        try:
            self._acquire_lock()
            server = self._bind()
            wake_read, wake_write = socket.socketpair()
            wake_read.setblocking(False)
            wake_write.setblocking(False)
            if is_main:
                for signum in (signal.SIGINT, signal.SIGTERM):
                    previous_handlers[signum] = signal.getsignal(signum)
                    signal.signal(signum, self._on_signal)
            self._start_weather_refresh()
            self._log(f"petd 已启动：{self.socket_path}")
            started = True
            self._wake_write = wake_write
            self._status("ready")
            self._loop(server, wake_read, wake_write)
        finally:
            self._stop_weather_refresh()
            for signum, handler in previous_handlers.items():
                signal.signal(signum, handler)
            if server is not None:
                server.close()
            for sock in (wake_read, wake_write):
                if sock is not None:
                    sock.close()
            try:
                self._cleanup_socket()
            finally:
                self._release_lock()
            if started:
                self._log("petd 已停止")
                self._status("stopped")


def _brightness_argument(value: str) -> int:
    try:
        brightness = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError("亮度必须是 0 到 100 的整数") from None
    if not 0 <= brightness <= 100:
        raise argparse.ArgumentTypeError("亮度必须在 0 到 100 之间")
    return brightness


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="petd", description="Turing 桌宠本地 daemon")
    parser.add_argument(
        "-b",
        "--brightness",
        type=_brightness_argument,
        default=BRIGHTNESS_PERCENT,
        metavar="0-100",
        help=f"屏幕亮度百分比 0–100（默认 {BRIGHTNESS_PERCENT}）",
    )
    parser.add_argument(
        "--pet",
        metavar="PATH",
        help="本地 Petdex 素材目录、pet.json 或 zip 压缩包；省略时使用内置橘猫",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    pet: PetAtlas | None = None
    if args.pet is not None:
        try:
            pet = load_petdex(args.pet)
        except PetSkinError as exc:
            print(f"petd 启动失败：{exc}", file=sys.stderr)
            return 1
    daemon = PetDaemon(
        backend_factory=lambda: UsbScreen(args.brightness),
        pet=pet,
        wall_clock=local_now,
        weather_path=default_weather_path(),
        weather_fetcher=fetch_weather,
        screen_usable=screen_is_usable,
    )
    try:
        daemon.serve_forever()
    except DaemonError as exc:
        print(f"petd 启动失败：{exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
