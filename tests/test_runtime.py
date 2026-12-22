"""私有核心入口与生命周期：使用独立 socket 和假屏幕。"""

from __future__ import annotations

import fcntl
import json
import os
import queue
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from pathlib import Path

import pytest
from PIL import Image

from pet.daemon import DaemonAlreadyRunning, DaemonError, PetDaemon
from pet.model import Scene, SceneKind
from pet.preview import PreviewScreen
from pet.render import render
from pet.runtime import CONTROL_MAX_BYTES, StatusWriter
from tests.helpers import ev
from tests.test_daemon import FakeBackend, make_daemon, running, send_event, wait_until

ROOT = Path(__file__).resolve().parent.parent
CORE_TIMEOUT = 30 if os.environ.get("TURING_TEST_CORE") else 4


@contextmanager
def core_process(directory: Path):
    executable = os.environ.get("TURING_TEST_CORE")
    command = [executable] if executable else [sys.executable, "-m", "pet.runtime"]
    process = subprocess.Popen(
        [*command, "--preview-output", str(directory)], cwd=ROOT,
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    messages = queue.Queue()

    def read_output():
        for line in process.stdout:
            messages.put(json.loads(line))

    reader = threading.Thread(target=read_output, daemon=True)
    reader.start()
    try:
        yield process, messages
    finally:
        if not process.stdin.closed:
            process.stdin.close()
        try:
            process.wait(timeout=CORE_TIMEOUT)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=2)
            pytest.fail("私有核心未响应管道关闭")
        reader.join(timeout=1)
        if sys.exc_info()[0] is not None:
            print(process.stderr.read().decode("utf-8", errors="replace"))
            print(list(messages.queue))
        process.stdout.close()
        process.stderr.close()


def await_message(messages, *, status=None, code=None, kind=None):
    deadline = time.monotonic() + CORE_TIMEOUT
    while time.monotonic() < deadline:
        message = messages.get(timeout=max(0.01, deadline - time.monotonic()))
        assert message["controlVersion"] == 1
        if status is not None and message.get("status") == status:
            return message
        if code is not None and message.get("code") == code:
            return message
        if kind is not None and message.get("type") == kind:
            return message
    raise AssertionError("未收到预期核心消息")


def test_eof_turns_off_preview_and_cleans_socket(short_tmp):
    with core_process(short_tmp) as (process, messages):
        await_message(messages, status="connected")
        image = Image.open(short_tmp / "screen.png")
        assert image.size == (480, 320)
        process.stdin.close()
        assert process.wait(timeout=CORE_TIMEOUT) == 0
        await_message(messages, status="stopped")
        state = json.loads((short_tmp / "screen.json").read_text())
        assert state["powered"] is False
        assert state["connected"] is False
        assert state["fullFrames"] >= 1
        assert not (short_tmp / "petd.sock").exists()


def test_stop_command_and_malformed_control(short_tmp):
    with core_process(short_tmp) as (process, messages):
        await_message(messages, status="connected")
        process.stdin.write(b'not-json\n{"controlVersion":99}\n')
        process.stdin.write(b'{"controlVersion":1,"requestId":"unsupported","command":"other"}\n')
        process.stdin.flush()
        await_message(messages, code="unknown_command")
        process.stdin.write(b'{"controlVersion":1,"requestId":"stop-1","command":"stop"}\n')
        process.stdin.flush()
        message = await_message(messages, kind="ack")
        assert message["requestId"] == "stop-1"
        assert process.wait(timeout=CORE_TIMEOUT) == 0


def test_invalid_command_types_do_not_stop_core(short_tmp):
    with core_process(short_tmp) as (process, messages):
        await_message(messages, status="connected")
        for command in [None, [], {}, True, 1]:
            process.stdin.write((json.dumps({"controlVersion": 1, "requestId": "invalid", "command": command}) + "\n").encode())
            process.stdin.flush()
            await_message(messages, code="unknown_command")
            assert process.poll() is None


def test_oversized_control_stops_without_unbounded_buffer(short_tmp):
    with core_process(short_tmp) as (process, messages):
        await_message(messages, status="connected")
        process.stdin.write(b"x" * (CONTROL_MAX_BYTES + 1) + b"\n")
        process.stdin.flush()
        assert process.wait(timeout=CORE_TIMEOUT) == 0
        assert json.loads((short_tmp / "screen.json").read_text())["powered"] is False


def test_conflicting_core_does_not_touch_existing_socket(short_tmp):
    with core_process(short_tmp) as (first, messages):
        await_message(messages, status="connected")
        inode = (short_tmp / "petd.sock").stat().st_ino
        with core_process(short_tmp) as (second, errors):
            await_message(errors, code="already_running")
            assert second.wait(timeout=CORE_TIMEOUT) == 73
        assert first.poll() is None
        assert (short_tmp / "petd.sock").stat().st_ino == inode


def test_events_render_without_exposing_titles_on_stdout(short_tmp):
    with core_process(short_tmp) as (process, messages):
        await_message(messages, status="connected")
        path = short_tmp / "screen.png"
        before = path.read_bytes()
        send_event(short_tmp / "petd.sock", ev("turn.started", title="私密任务标题"))
        wait_until(lambda: path.read_bytes() != before)
        assert "私密任务标题" not in json.dumps(list(messages.queue), ensure_ascii=False)
        process.stdin.close()
        process.wait(timeout=CORE_TIMEOUT)
        assert "私密任务标题" not in process.stderr.read().decode()


@pytest.mark.parametrize("kind", list(SceneKind))
def test_real_core_entry_renders_each_scene(short_tmp, kind):
    with core_process(short_tmp) as (process, messages):
        await_message(messages, status="connected")
        events = [] if kind == SceneKind.IDLE else [ev("turn.started", title="离线验收")]
        if kind == SceneKind.WAITING:
            events.append(ev("input.waiting"))
        elif kind == SceneKind.DONE:
            events.append(ev("turn.finished"))
        elif kind == SceneKind.FAILED:
            events.append(ev("turn.failed", error_code="preview_failure"))
        for event in events:
            send_event(short_tmp / "petd.sock", event)
        expected = render(Scene(kind=kind)).getpixel((0, 0))

        def matches_scene():
            with Image.open(short_tmp / "screen.png") as frame:
                assert frame.size == (480, 320)
                return frame.getpixel((0, 0)) == expected

        wait_until(matches_scene)


def test_signal_shutdown_turns_off_screen(short_tmp):
    with core_process(short_tmp) as (process, messages):
        await_message(messages, status="connected")
        process.terminate()
        assert process.wait(timeout=CORE_TIMEOUT) == 0
        assert json.loads((short_tmp / "screen.json").read_text())["powered"] is False


def test_daemon_lock_covers_socket_preparation_and_is_reusable(short_tmp):
    path = short_tmp / "pet.sock"
    first = make_daemon(path, FakeBackend())
    first._acquire_lock()
    try:
        second = make_daemon(path, FakeBackend())
        with pytest.raises(DaemonAlreadyRunning):
            second.serve_forever()
        assert not path.exists()
    finally:
        first._release_lock()
    lock_path = short_tmp / "pet.sock.lock"
    inode = lock_path.stat().st_ino
    with running(second):
        wait_until(lambda: path.exists())
    assert lock_path.stat().st_ino == inode
    assert lock_path.stat().st_mode & 0o777 == 0o600


def test_lock_rejects_symlink_and_failed_bind_releases_lock(short_tmp):
    target = short_tmp / "target"
    target.write_text("保留")
    path = short_tmp / "pet.sock"
    lock = short_tmp / "pet.sock.lock"
    lock.symlink_to(target)
    daemon = make_daemon(path, FakeBackend())
    with pytest.raises(DaemonError):
        daemon.serve_forever()
    assert target.read_text() == "保留"
    lock.unlink()
    path.write_text("不是 socket")
    with pytest.raises(DaemonError):
        daemon.serve_forever()
    with lock.open("r+") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    assert path.read_text() == "不是 socket"


def test_shutdown_off_failure_still_releases_everything(short_tmp):
    backend = FakeBackend(fail_off=True)
    daemon = make_daemon(short_tmp / "pet.sock", backend)
    with running(daemon):
        wait_until(lambda: len(backend.shows) == 1)
    assert backend.off_calls == 1
    assert backend.close_calls == 1
    assert daemon._lock_fd is None


def test_status_callback_cannot_break_daemon(short_tmp):
    def broken_status(value):
        raise ValueError("模拟 UI 失败")

    backend = FakeBackend()
    daemon = PetDaemon(short_tmp / "pet.sock", backend_factory=lambda: backend,
                       status=broken_status, log=lambda _: None)
    with running(daemon):
        wait_until(lambda: len(backend.shows) == 1)
    assert backend.off_calls == 1


def test_status_writer_never_blocks_when_parent_is_not_reading():
    read_fd, write_fd = os.pipe()
    writer = StatusWriter(write_fd)
    try:
        start = time.monotonic()
        for _ in range(5000):
            writer.send(type="status", status="unavailable")
        assert time.monotonic() - start < 1
        assert writer._messages.qsize() <= 16
    finally:
        os.close(read_fd)
        writer.close()
        os.close(write_fd)


def test_snapshot_pressure_preserves_control_results_and_latest_snapshot():
    read_fd, write_fd = os.pipe()
    os.set_blocking(write_fd, False)
    while True:
        try:
            os.write(write_fd, b" \n" * 2048)
        except BlockingIOError:
            break
    writer = StatusWriter(write_fd)
    received = []

    def read_output():
        with os.fdopen(read_fd, "rb") as stream:
            for line in stream:
                if line.strip():
                    received.append(json.loads(line))

    reader = threading.Thread(target=read_output, daemon=True)
    try:
        for index in range(8):
            writer.send(type="result", requestId=str(index), ok=True)
        for revision in range(1000):
            writer.send(type="snapshot", snapshot={"activeRevision": revision})
        assert writer._messages.qsize() <= 8
        reader.start()
        wait_until(lambda: any(message.get("snapshot", {}).get("activeRevision") == 999 for message in received))
        assert {message["requestId"] for message in received if message["type"] == "result"} == {str(index) for index in range(8)}
    finally:
        writer.close()
        os.close(write_fd)
        if reader.ident is not None:
            reader.join(1)
        else:
            os.close(read_fd)


def test_preview_local_update_preserves_other_pixels_and_exit_state(short_tmp):
    screen = PreviewScreen(short_tmp)
    screen.open()
    screen.show(Image.new("RGB", (480, 320), "white"))
    screen.show_region(Image.new("RGB", (10, 10), "red"), 20, 30)
    image = Image.open(short_tmp / "screen.png")
    assert image.getpixel((20, 30)) == (255, 0, 0)
    assert image.getpixel((0, 0)) == (255, 255, 255)
    screen.off()
    screen.close()
    assert json.loads((short_tmp / "screen.json").read_text()) == {
        "connected": False, "powered": False, "fullFrames": 1, "regionFrames": 1,
    }
