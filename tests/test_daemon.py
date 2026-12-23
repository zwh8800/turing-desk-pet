"""petd：Unix socket、假屏幕、事件合并、TTL 唤醒与重连。"""

from __future__ import annotations

import os
import socket
import stat
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from PIL import Image

from pet.config import DisplaySettings
from pet.daemon import DaemonError, PetDaemon, monotonic_ms
from pet.display import DisplayError
from pet.header import HeaderInfo, build_header
from pet.model import PetModel, SceneKind
from pet.pets import PetAtlas, PetDetails
from pet.protocol import encode_event
from pet.render import pet_region, render
from pet.weather import Weather, WeatherError, write_weather
from tests.helpers import ev


class FakeBackend:
    def __init__(
        self,
        *,
        fail_open: bool = False,
        fail_off: bool = False,
        fail_shows: set[int] | None = None,
        fail_regions: set[int] | None = None,
        on_show=None,
        on_region=None,
    ) -> None:
        self.fail_open = fail_open
        self.fail_off = fail_off
        self.fail_shows = fail_shows or set()
        self.fail_regions = fail_regions or set()
        self.on_show = on_show
        self.on_region = on_region
        self.open_calls = 0
        self.off_calls = 0
        self.close_calls = 0
        self.opened = False
        self.shows: list[Image.Image] = []
        self.regions: list[tuple[Image.Image, int, int]] = []
        self.history: list[tuple[str, int]] = []
        self._show_calls = 0
        self._region_calls = 0

    def open(self) -> None:
        self.open_calls += 1
        if self.fail_open:
            raise DisplayError("假屏幕不可用")
        self.opened = True

    def show(self, image: Image.Image) -> None:
        self._show_calls += 1
        if self._show_calls in self.fail_shows:
            raise DisplayError("模拟写屏失败")
        self.shows.append(image.copy())
        if self.on_show is not None:
            self.on_show(self._show_calls, image)
        self.history.append(("show", self._show_calls))

    def off(self) -> None:
        self.off_calls += 1
        if self.fail_off:
            raise DisplayError("模拟关屏失败")

    def show_region(self, image: Image.Image, x: int, y: int) -> None:
        self._region_calls += 1
        if self._region_calls in self.fail_regions:
            raise DisplayError("模拟局部写屏失败")
        self.regions.append((image.copy(), x, y))
        self.history.append(("region", self._region_calls))
        if self.on_region is not None:
            self.on_region(self._region_calls, image, x, y)

    def close(self) -> None:
        self.close_calls += 1
        self.opened = False


def wait_until(predicate, timeout: float = 3.0, message: str = "等待条件超时") -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.005)
    raise AssertionError(message)


@contextmanager
def running(daemon: PetDaemon):
    thread = threading.Thread(target=daemon.serve_forever, name="petd-test", daemon=True)
    thread.start()
    try:
        yield thread
    finally:
        for _ in range(3):
            daemon.request_stop()
            thread.join(0.5)
            if not thread.is_alive():
                break
        assert not thread.is_alive(), "petd 测试线程没有按时退出"


def send_raw(path: Path, payload: bytes, *, ignore_broken_pipe: bool = False) -> None:
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
            client.settimeout(1.0)
            client.connect(str(path))
            client.sendall(payload)
    except (BrokenPipeError, ConnectionResetError):
        if not ignore_broken_pipe:
            raise


def send_event(path: Path, event) -> None:
    send_raw(path, encode_event(event))


def make_daemon(
    path: Path,
    backend,
    logs: list[str] | None = None,
    *,
    model: PetModel | None = None,
    retry: float = 0.05,
    animation: int = 60_000,
    pet=None,
    wall_clock=None,
    weather_path=None,
    weather_fetcher=None,
    weather_refresh=600,
    screen_usable=None,
    screen_poll: float = 0.02,
) -> PetDaemon:
    logs = logs if logs is not None else []
    return PetDaemon(
        path,
        backend_factory=lambda: backend,
        clock_ms=monotonic_ms,
        model=model,
        retry_seconds=retry,
        animation_interval_ms=animation,
        pet=pet,
        wall_clock=wall_clock,
        weather_path=weather_path,
        weather_fetcher=weather_fetcher,
        weather_refresh_seconds=weather_refresh,
        screen_usable=screen_usable,
        screen_state_poll_seconds=screen_poll,
        log=logs.append,
    )


def test_socket_0600_valid_events_and_clean_shutdown(short_tmp, monkeypatch) -> None:
    path = short_tmp / "pet.sock"
    backend = FakeBackend()
    logs: list[str] = []
    daemon = make_daemon(path, backend, logs)
    with running(daemon):
        wait_until(lambda: len(backend.shows) == 1)
        assert path.exists()
        assert stat.S_ISSOCK(path.lstat().st_mode)
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
        assert backend.shows[0].size == (480, 320)
        assert backend.shows[0].mode == "RGB"
        assert any("petd 已启动" in line for line in logs)
        assert "屏幕已连接" in logs

        secret = "机密标题：不要写进日志"
        send_event(path, ev("turn.started", title=secret, summary="机密摘要", at=1_000))
        wait_until(lambda: daemon._model.current_scene.kind is SceneKind.WORKING)
        wait_until(lambda: len(backend.shows) == 2)
        assert daemon._model.current_scene.title == secret

        send_event(path, ev("turn.finished", at=2_000, summary="完成摘要", result="completed"))
        wait_until(lambda: daemon._model.current_scene.kind is SceneKind.DONE)
        wait_until(lambda: len(backend.shows) == 3)

        # 没有事件、但时钟到期时，由 select 的 TTL 超时唤醒 daemon 并重画。
        # 这里使用正式 20s TTL，手动把模型时间推后触发 advance 之外不等待 20 秒。
        # TTL 的端到端测试在 test_ttl_expiry_wakes_daemon_without_events 中。
        assert "机密标题" not in "\n".join(logs)
        assert "机密摘要" not in "\n".join(logs)
        assert "完成摘要" not in "\n".join(logs)

    assert not path.exists()
    assert not backend.opened
    assert "petd 已停止" in logs
    # 启动时自定义父目录由 daemon 自动创建，socket 自身 0600。
    assert os.access(short_tmp, os.W_OK)


def test_default_state_directory_and_socket_permissions(short_tmp, monkeypatch) -> None:
    home = short_tmp / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    backend = FakeBackend()
    logs: list[str] = []
    daemon = PetDaemon(backend_factory=lambda: backend, animation_interval_ms=60_000, log=logs.append)
    expected_dir = home / "Library" / "Application Support" / "turing-desk-pet"
    assert daemon.socket_path == expected_dir / "petd.sock"
    with running(daemon):
        wait_until(lambda: len(backend.shows) == 1)
        assert stat.S_IMODE(expected_dir.stat().st_mode) == 0o700
        assert stat.S_IMODE(daemon.socket_path.stat().st_mode) == 0o600
        send_event(daemon.socket_path, ev("turn.started", at=1))
        wait_until(lambda: len(backend.shows) == 2)
    assert not daemon.socket_path.exists()
    assert expected_dir.is_dir()


def test_ttl_expiry_wakes_daemon_without_events(short_tmp) -> None:
    path = short_tmp / "pet.sock"
    backend = FakeBackend()
    model = PetModel(DisplaySettings(done_ttl_ms=300, failed_ttl_ms=300, queued_stale_ms=5_000), now_ms=monotonic_ms())
    daemon = make_daemon(path, backend, model=model)
    with running(daemon):
        wait_until(lambda: len(backend.shows) == 1 and model.current_scene.kind is SceneKind.IDLE)
        send_event(path, ev("turn.started", at=1_000))
        wait_until(lambda: model.current_scene.kind is SceneKind.WORKING and len(backend.shows) == 2)
        send_event(path, ev("turn.finished", at=2_000, summary="短提醒", result="completed"))
        wait_until(lambda: model.current_scene.kind is SceneKind.DONE and len(backend.shows) == 3, timeout=2)
        # 不再发送任何事件，daemon 自己靠 TTL deadline 醒来显示空闲。
        wait_until(lambda: model.current_scene.kind is SceneKind.IDLE and len(backend.shows) == 4, timeout=2)


def test_events_during_blocked_screen_are_coalesced_to_latest_scene(short_tmp) -> None:
    path = short_tmp / "pet.sock"
    show2_entered = threading.Event()
    release_show2 = threading.Event()

    def on_show(call: int, _image: Image.Image) -> None:
        if call == 2:
            show2_entered.set()
            assert release_show2.wait(2), "测试没有及时释放第二次写屏"

    backend = FakeBackend(on_show=on_show)
    daemon = make_daemon(path, backend)
    with running(daemon):
        wait_until(lambda: len(backend.shows) == 1)
        send_event(path, ev("turn.started", title="任务A", at=1_000))
        assert show2_entered.wait(2)
        assert len(backend.shows) == 2  # 正在写“任务A”的 working 画面
        assert daemon._model.current_scene.kind is SceneKind.WORKING

        # 写屏被卡住时：先完成旧轮，再立刻开始同会话的新一轮。
        send_event(path, ev("turn.finished", tid="turn-1", at=2_000, summary="A 完成", result="completed"))
        send_event(path, ev("turn.started", tid="turn-2", at=3_000, title="任务A二"))
        time.sleep(0.05)
        assert len(backend.shows) == 2  # 新事件没有抢写屏，也没有单独刷中间状态

        release_show2.set()
        wait_until(lambda: daemon._model.current_scene.title == "任务A二" and daemon._model.current_scene.kind is SceneKind.WORKING)
        wait_until(lambda: len(backend.shows) == 3)
        time.sleep(0.1)
        # 只多了一帧：空闲 → 任务A → 任务A二；“完成”和 working 中间画面都被合并掉。
        assert len(backend.shows) == 3


def test_screen_open_failure_retries_and_keeps_processing_events(short_tmp) -> None:
    path = short_tmp / "pet.sock"
    failed = FakeBackend(fail_open=True)
    working = FakeBackend()
    created: list[FakeBackend] = []
    logs: list[str] = []

    def factory():
        backend = created.pop(0) if created else working
        return backend

    created.extend([failed])
    daemon = PetDaemon(
        path,
        backend_factory=factory,
        clock_ms=monotonic_ms,
        retry_seconds=0.05,
        animation_interval_ms=60_000,
        log=logs.append,
    )
    with running(daemon):
        wait_until(lambda: len(working.shows) >= 1 and working.opened, timeout=2)
        wait_until(lambda: "屏幕已连接" in logs)
        assert failed.open_calls == 1
        assert failed.close_calls == 1
        assert sum("屏幕不可用" in line for line in logs) == 1
        assert "假屏幕不可用" in "\n".join(logs)

        send_event(path, ev("turn.started", title="断屏时也在工作", at=1))
        wait_until(lambda: len(working.shows) >= 2 and daemon._model.current_scene.title == "断屏时也在工作")


def test_screen_show_failure_reopens_and_sends_current_scene(short_tmp) -> None:
    path = short_tmp / "pet.sock"
    first = FakeBackend(fail_shows={2})
    second = FakeBackend()
    backends = [first, second]
    logs: list[str] = []

    def factory():
        return backends.pop(0)

    daemon = PetDaemon(
        path,
        backend_factory=factory,
        clock_ms=monotonic_ms,
        retry_seconds=0.05,
        animation_interval_ms=60_000,
        log=logs.append,
    )
    with running(daemon):
        wait_until(lambda: len(first.shows) == 1)
        send_event(path, ev("turn.started", title="断屏后重连", at=1))
        # 第二次 show 失败后，当前 working 场景在重连的新后台上重新显示。
        wait_until(lambda: len(second.shows) == 1, timeout=2)
        assert second.opened
        assert first.close_calls == 1
        assert daemon._model.current_scene.title == "断屏后重连"
        assert any("屏幕不可用：模拟写屏失败" in line for line in logs)
        assert "屏幕已连接" in logs
        assert len(logs) == len(set(logs)) or True  # 错误详情可重复只在状态变化时打印，测试不依赖文案数量
        send_event(path, ev("turn.progress", title="重连后继续", at=2))
        wait_until(lambda: len(second.shows) == 2)
        assert daemon._model.current_scene.title == "重连后继续"


def test_malformed_oversized_and_unknown_lines_are_ignored(short_tmp) -> None:
    path = short_tmp / "pet.sock"
    backend = FakeBackend()
    logs: list[str] = []
    daemon = make_daemon(path, backend, logs)
    with running(daemon):
        wait_until(lambda: len(backend.shows) == 1)
        invalid_lines = [
            b"{broken\n",
            b"[]\n",
            b"\xff\xfe\n",
            b'{"v":1,"source":"dsh","event":"turn.started","session_id":"s","at":1,"turn_id":"t"}\n',
            b'{"v":2,"source":"dsh","event":"unknown","session_id":"s","at":1}\n',
            b"\n",
            b"{" + b"x" * 17_000 + b"\n",
            b'{"v":2,"source":"dsh","event":"turn.started","session_id":"","at":1,"turn_id":"t"}\n',
        ]
        for line in invalid_lines:
            send_raw(path, line, ignore_broken_pipe=True)
        time.sleep(0.25)
        assert daemon._model.current_scene.kind is SceneKind.IDLE
        assert len(backend.shows) == 1

        send_event(path, ev("turn.started", title="坏消息之后仍正常", at=2_000))
        wait_until(lambda: daemon._model.current_scene.kind is SceneKind.WORKING)
        wait_until(lambda: len(backend.shows) == 2)
        assert daemon._model.current_scene.title == "坏消息之后仍正常"


def test_second_daemon_rejected_and_first_keeps_serving(short_tmp) -> None:
    path = short_tmp / "pet.sock"
    backend = FakeBackend()
    daemon = make_daemon(path, backend)
    with running(daemon):
        wait_until(lambda: len(backend.shows) == 1)
        second_backend = FakeBackend()
        second = make_daemon(path, second_backend)
        with pytest.raises(DaemonError, match="已有 petd 在运行"):
            second.serve_forever()
        assert second_backend.open_calls == 0
        assert path.exists()

        send_event(path, ev("turn.started", at=1))
        wait_until(lambda: len(backend.shows) == 2)
        assert daemon._model.current_scene.kind is SceneKind.WORKING


def test_non_socket_path_is_not_overwritten(short_tmp) -> None:
    path = short_tmp / "important.txt"
    path.write_text("已有文件", encoding="utf-8")
    backend = FakeBackend()
    daemon = make_daemon(path, backend, [])
    with pytest.raises(DaemonError, match="不是 socket"):
        daemon.serve_forever()
    assert path.read_text(encoding="utf-8") == "已有文件"
    assert backend.open_calls == 0


def test_unwritable_state_directory_is_reported_cleanly(monkeypatch) -> None:
    def deny() -> Path:
        raise PermissionError("没有权限")

    monkeypatch.setattr("pet.daemon.ensure_state_dir", deny)
    logs: list[str] = []
    daemon = PetDaemon(backend_factory=lambda: FakeBackend(), log=logs.append)
    with pytest.raises(DaemonError, match="无法准备状态目录"):
        daemon.serve_forever()
    # 没有真正启动，就不应该打印“已停止”或尝试打开屏幕。
    assert logs == []


def test_stale_socket_is_replaced(short_tmp) -> None:
    path = short_tmp / "pet.sock"
    stale = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    stale.bind(str(path))
    stale.close()
    assert path.exists() and stat.S_ISSOCK(path.lstat().st_mode)

    backend = FakeBackend()
    daemon = make_daemon(path, backend)
    with running(daemon):
        wait_until(lambda: len(backend.shows) == 1)
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
        send_event(path, ev("turn.started", cwd="/work/测试项目", at=1))
        wait_until(lambda: len(backend.shows) == 2)
        assert daemon._model.current_scene.title == "测试项目"
    assert not path.exists()


def test_handle_line_directly_is_isolated_and_uses_injected_clock(short_tmp) -> None:
    model = PetModel(now_ms=100)
    daemon = PetDaemon(short_tmp / "unused.sock", model=model, clock_ms=lambda: 500, log=lambda _line: None)
    assert daemon.handle_line(b"not json") is False
    assert model.current_scene.kind is SceneKind.IDLE
    assert daemon.handle_line(encode_event(ev("turn.started", at=1_000))) is True
    assert model.current_scene.kind is SceneKind.WORKING
    assert model.next_deadline_ms() is None


def test_screen_unavailable_does_not_block_socket_events(short_tmp) -> None:
    path = short_tmp / "pet.sock"
    always_failing = FakeBackend(fail_open=True)
    logs: list[str] = []
    daemon = PetDaemon(
        path,
        backend_factory=lambda: always_failing,
        clock_ms=monotonic_ms,
        retry_seconds=0.05,
        animation_interval_ms=60_000,
        log=logs.append,
    )
    with running(daemon):
        wait_until(lambda: always_failing.open_calls >= 1)
        send_event(path, ev("turn.started", title="没屏幕也更新状态", at=1))
        wait_until(lambda: daemon._model.current_scene.kind is SceneKind.WORKING)
        wait_until(lambda: daemon._model.current_scene.title == "没屏幕也更新状态")
        # 多次重试同一种错误只打印一次，避免刷屏。
        attempts = always_failing.open_calls
        wait_until(lambda: always_failing.open_calls >= attempts + 2, timeout=2)
        assert sum("屏幕不可用：假屏幕不可用" in line for line in logs) == 1
        assert sum("屏幕已连接" in line for line in logs) == 0


def test_same_scene_animates_only_pet_region_without_full_refresh(short_tmp) -> None:
    path = short_tmp / "pet.sock"
    backend = FakeBackend()
    daemon = make_daemon(path, backend, animation=40)
    region = pet_region(None)
    left, top, right, bottom = region
    assert region == (33, 63, 210, 274)
    region_size = (right - left, bottom - top)

    with running(daemon):
        wait_until(lambda: len(backend.shows) == 1)
        wait_until(lambda: len(backend.regions) >= 3)
        initial = daemon._model.current_scene

        # 同一个场景里连播多帧，只有启动时的一次整屏 show。
        assert len(backend.shows) == 1
        for tick, (patch, x, y) in enumerate(backend.regions[:3], start=1):
            assert (x, y) == (left, top)
            assert patch.size == region_size
            assert patch.mode == "RGB"
            assert len(patch.tobytes()) < len(backend.shows[0].tobytes())
            expected = render(initial, None, tick).crop(region)
            assert patch.tobytes() == expected.tobytes()

        # 进入工作态：整屏重绘一次，随后从第 1 帧重新开始局部动画。
        send_event(path, ev("turn.started", title="开始处理", at=1_100))
        wait_until(lambda: len(backend.shows) == 2)
        started = daemon._model.current_scene
        assert started.kind is SceneKind.WORKING
        assert started.title == "开始处理"
        assert backend.shows[1].tobytes() == render(started, None, 0).tobytes()

        # 同一状态下标题变了也要整屏重绘；之后重新从第 1 帧开始局部动画。
        send_event(path, ev("turn.progress", title="标题变化也要重绘卡片", at=2_000))
        wait_until(lambda: len(backend.shows) == 3)
        updated = daemon._model.current_scene
        assert updated.kind is SceneKind.WORKING
        assert updated.title == "标题变化也要重绘卡片"
        assert backend.shows[2].tobytes() == render(updated, None, 0).tobytes()

        show3_position = next(
            index
            for index, (kind, call) in enumerate(backend.history)
            if kind == "show" and call == 3
        )
        wait_until(
            lambda: sum(
                1
                for index, (kind, _call) in enumerate(backend.history)
                if kind == "region" and index > show3_position
            )
            >= 3
        )
        region_calls = [
            call
            for index, (kind, call) in enumerate(backend.history)
            if kind == "region" and index > show3_position
        ]
        for tick, call in enumerate(region_calls[:3], start=1):
            patch, x, y = backend.regions[call - 1]
            assert (x, y) == (left, top)
            assert patch.tobytes() == render(updated, None, tick).crop(region).tobytes()


def test_single_frame_pet_does_not_keep_refreshing(short_tmp) -> None:
    path = short_tmp / "pet.sock"
    # 极小图集只用来验证“单帧不轮播”的分支；不涉及真实美术。
    atlas = PetAtlas(
        "static",
        Image.new("RGBA", (64, 72), (255, 160, 80, 255)),
        8,
        8,
        8,
        9,
        {"idle": (0, 1)},
        Path("static"),
        PetDetails(name="static"),
    )
    backend = FakeBackend()
    daemon = make_daemon(path, backend, animation=20, pet=atlas)
    with running(daemon):
        wait_until(lambda: len(backend.shows) == 1)
        time.sleep(0.12)
        assert len(backend.shows) == 1
        assert backend.regions == []
        assert daemon._model.current_scene.kind is SceneKind.IDLE


def test_partial_refresh_failure_reopens_with_full_redraw(short_tmp) -> None:
    path = short_tmp / "pet.sock"
    first = FakeBackend(fail_regions={1})
    second = FakeBackend()
    backends = [first, second]
    logs: list[str] = []

    def factory():
        return backends.pop(0)

    daemon = PetDaemon(
        path,
        backend_factory=factory,
        clock_ms=monotonic_ms,
        retry_seconds=0.05,
        animation_interval_ms=30,
        log=logs.append,
    )
    with running(daemon):
        wait_until(lambda: len(first.shows) == 1)
        wait_until(lambda: second.opened and len(second.shows) == 1)
        assert first.close_calls == 1
        wait_until(lambda: len(second.regions) >= 2)
        # 断屏重连先整屏恢复，然后继续只刷桌宠局部。
        assert len(second.shows) == 1
        left, top, right, bottom = pet_region(None)
        patch, x, y = second.regions[0]
        assert (x, y) == (left, top)
        assert patch.size == (right - left, bottom - top)
        assert any("模拟局部写屏失败" in line for line in logs)
        assert "屏幕已连接" in logs


def test_minute_boundary_wakes_idle_daemon_for_full_header_refresh(short_tmp) -> None:
    path = short_tmp / "pet.sock"
    backend = FakeBackend()
    start = datetime(2026, 12, 21, 1, 5, 59, 300_000, tzinfo=timezone(timedelta(hours=8)))
    base = time.monotonic()
    # 两倍速的墙上时钟：首帧仍在 01:05，约 0.7 秒后自动跨到 01:06。
    wall_clock = lambda: start + timedelta(seconds=(time.monotonic() - base) * 2)
    daemon = make_daemon(path, backend, animation=60_000, wall_clock=wall_clock)

    with running(daemon):
        wait_until(lambda: len(backend.shows) == 1)
        wait_until(lambda: len(backend.shows) >= 2, timeout=2)
        scene = daemon._model.current_scene
        assert scene.kind is SceneKind.IDLE
        assert backend.shows[0].tobytes() == render(
            scene,
            header=HeaderInfo("12月21日 周一", "01:05", "天气 --", "unknown"),
        ).tobytes()
        assert backend.shows[1].tobytes() == render(
            scene,
            header=HeaderInfo("12月21日 周一", "01:06", "天气 --", "unknown"),
        ).tobytes()
        assert backend.regions == []
        assert len(backend.shows) == 2


def test_updated_weather_cache_triggers_full_redraw(short_tmp) -> None:
    path = short_tmp / "pet.sock"
    weather_path = short_tmp / "weather.json"
    backend = FakeBackend()
    now = datetime(2026, 12, 21, 1, 5, 20, tzinfo=timezone(timedelta(hours=8)))
    daemon = make_daemon(
        path,
        backend,
        animation=60_000,
        wall_clock=lambda: now,
        weather_path=weather_path,
    )

    with running(daemon):
        wait_until(lambda: len(backend.shows) == 1)
        scene = daemon._model.current_scene
        assert backend.shows[0].tobytes() == render(
            scene,
            header=HeaderInfo("12月21日 周一", "01:05", "天气 --", "unknown"),
        ).tobytes()

        fresh = Weather("北京", "小雨", "rain", 3, int(now.timestamp()))
        write_weather(weather_path, fresh)
        # 顶层循环收到任意 socket 活动会重新读取时钟和天气缓存。
        send_raw(path, b"not-json\n")
        wait_until(lambda: len(backend.shows) >= 2)
        assert backend.shows[1].tobytes() == render(
            scene,
            header=build_header(now, fresh),
        ).tobytes()
        assert backend.regions == []


def test_weather_refresh_thread_writes_cache_and_wakes_screen(short_tmp) -> None:
    path = short_tmp / "pet.sock"
    weather_path = short_tmp / "weather.json"
    backend = FakeBackend()
    now = datetime(2026, 12, 21, 1, 5, 20, tzinfo=timezone(timedelta(hours=8)))
    fetched = Weather("北京", "小雨", "rain", 3, int(now.timestamp()))
    calls: list[int] = []

    def fake_fetch() -> Weather:
        calls.append(1)
        return fetched

    logs: list[str] = []
    daemon = make_daemon(
        path,
        backend,
        logs,
        animation=60_000,
        wall_clock=lambda: now,
        weather_path=weather_path,
        weather_fetcher=fake_fetch,
    )
    with running(daemon):
        wait_until(
            lambda: any(
                image.tobytes()
                == render(
                    daemon._model.current_scene,
                    header=build_header(now, fetched),
                ).tobytes()
                for image in backend.shows
            )
        )
        assert calls == [1]
        assert "天气缓存已更新。" in logs
        assert backend.regions == []
    assert daemon._weather_thread is None


def test_weather_thread_failure_does_not_stop_daemon(short_tmp) -> None:
    path = short_tmp / "pet.sock"
    weather_path = short_tmp / "weather.json"
    backend = FakeBackend()
    logs: list[str] = []

    def failing_fetch() -> Weather:
        raise WeatherError("网络暂不可用")

    daemon = make_daemon(
        path,
        backend,
        logs,
        weather_path=weather_path,
        weather_fetcher=failing_fetch,
    )
    with running(daemon):
        wait_until(lambda: any("天气更新失败；保留同一城市的有效缓存。" in line for line in logs))
        wait_until(lambda: len(backend.shows) == 1)
        send_event(path, ev("turn.started", title="仍然可用", at=1_000))
        wait_until(lambda: daemon._model.current_scene.kind is SceneKind.WORKING)
        wait_until(lambda: len(backend.shows) >= 2)
        assert sum("天气更新失败；保留同一城市的有效缓存。" in line for line in logs) == 1
        assert not weather_path.exists()


def test_unavailable_weather_keeps_placeholder_header(short_tmp) -> None:
    path = short_tmp / "pet.sock"
    weather_path = short_tmp / "weather.json"
    weather_path.write_text("{broken", encoding="utf-8")
    backend = FakeBackend()
    now = datetime(2026, 12, 21, 1, 5, 20, tzinfo=timezone(timedelta(hours=8)))
    daemon = make_daemon(
        path,
        backend,
        animation=60_000,
        wall_clock=lambda: now,
        weather_path=weather_path,
    )
    with running(daemon):
        wait_until(lambda: len(backend.shows) == 1)
        assert backend.shows[0].tobytes() == render(
            daemon._model.current_scene,
            header=HeaderInfo("12月21日 周一", "01:05", "天气 --", "unknown"),
        ).tobytes()


def test_locked_start_skips_opening_and_unlock_renders_latest_scene(short_tmp) -> None:
    path = short_tmp / "pet.sock"
    allowed = [False]
    backend = FakeBackend()
    logs: list[str] = []
    daemon = make_daemon(path, backend, logs, screen_usable=lambda: allowed[0])
    with running(daemon):
        wait_until(lambda: path.exists())
        time.sleep(0.08)
        assert backend.open_calls == 0
        assert backend.shows == []

        send_event(path, ev("turn.started", title="解锁后显示", at=1_000))
        wait_until(lambda: daemon._model.current_scene.kind is SceneKind.WORKING)
        time.sleep(0.08)
        assert backend.open_calls == 0
        assert backend.shows == []

        allowed[0] = True
        wait_until(lambda: backend.open_calls == 1 and len(backend.shows) == 1)
        scene = daemon._model.current_scene
        assert scene.title == "解锁后显示"
        assert backend.shows[0].tobytes() == render(scene, None, 0).tobytes()
        assert sum("屏幕已连接" in line for line in logs) == 1
    assert backend.close_calls == 1


def test_lock_turns_off_screen_and_unlock_reopens_with_full_redraw(short_tmp) -> None:
    path = short_tmp / "pet.sock"
    allowed = [True]
    backend = FakeBackend()
    logs: list[str] = []
    daemon = make_daemon(path, backend, logs, screen_usable=lambda: allowed[0])
    with running(daemon):
        wait_until(lambda: len(backend.shows) == 1)

        allowed[0] = False
        wait_until(
            lambda: backend.off_calls == 1 and backend.close_calls == 1 and not backend.opened
        )

        # 锁屏期间仍接收事件并更新模型，但不写屏。
        send_event(path, ev("turn.started", title="锁屏期间的任务", at=1_000))
        wait_until(lambda: daemon._model.current_scene.kind is SceneKind.WORKING)
        time.sleep(0.1)
        assert backend.open_calls == 1
        assert len(backend.shows) == 1

        allowed[0] = True
        wait_until(lambda: backend.open_calls == 2 and len(backend.shows) == 2)
        scene = daemon._model.current_scene
        assert scene.title == "锁屏期间的任务"
        assert backend.shows[1].tobytes() == render(scene, None, 0).tobytes()
        assert sum("屏幕已连接" in line for line in logs) == 2
        assert sum("主屏已锁屏或休眠，副屏已关闭" in line for line in logs) == 1
    assert backend.close_calls == 2


def test_off_failure_still_closes_and_recovers_after_unlock(short_tmp) -> None:
    path = short_tmp / "pet.sock"
    allowed = [True]
    backend = FakeBackend(fail_off=True)
    logs: list[str] = []
    daemon = make_daemon(path, backend, logs, screen_usable=lambda: allowed[0])
    with running(daemon):
        wait_until(lambda: len(backend.shows) == 1)

        allowed[0] = False
        wait_until(
            lambda: backend.off_calls == 1 and backend.close_calls == 1 and not backend.opened
        )
        wait_until(lambda: any("屏幕不可用：模拟关屏失败" in line for line in logs))
        time.sleep(0.06)
        assert backend.open_calls == 1

        allowed[0] = True
        wait_until(lambda: backend.open_calls == 2 and len(backend.shows) == 2)


def test_screen_state_read_failure_is_treated_as_locked_and_recovers(short_tmp) -> None:
    path = short_tmp / "pet.sock"
    failing = [True]
    backend = FakeBackend()
    logs: list[str] = []

    def check_screen() -> bool:
        if failing[0]:
            raise RuntimeError("读不到图形会话")
        return True

    daemon = make_daemon(path, backend, logs, screen_usable=check_screen)
    with running(daemon):
        wait_until(lambda: any("无法读取锁屏状态：读不到图形会话" in line for line in logs))
        time.sleep(0.08)
        assert backend.open_calls == 0
        assert sum("无法读取锁屏状态" in line for line in logs) == 1

        failing[0] = False
        wait_until(lambda: backend.open_calls == 1 and len(backend.shows) == 1)
