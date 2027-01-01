"""假事件 CLI：事件构造、参数入口与真实 socket 联动。"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from pet.config import DisplaySettings
from pet.daemon import monotonic_ms
from pet.fake_events import DEMO_SESSION, WAITING_REQUEST_ID, build_events
from pet.model import PetModel, SceneKind
from pet.protocol import decode_event, encode_event
from tests.test_daemon import FakeBackend, make_daemon, running, wait_until


def run_cli(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "pet.fake_events", *args],
        capture_output=True,
        text=True,
        timeout=10,
        cwd=Path(__file__).resolve().parents[1],
    )


@pytest.mark.parametrize("scenario", ["idle", "working", "waiting", "done", "failed"])
def test_every_scenario_roundtrips_through_protocol(scenario: str) -> None:
    events = build_events(scenario, at_ms=123_456, title="测试标题")
    assert events
    for event in events:
        assert decode_event(encode_event(event)) == event
    if scenario == "idle":
        assert [event.event for event in events] == ["input.resolved", "session.ended"]
        assert events[0].request_id == WAITING_REQUEST_ID
    else:
        assert [event.event for event in events][:2] == ["input.resolved", "turn.started"]
        assert events[0].request_id == WAITING_REQUEST_ID
        assert events[1].title == "测试标题"
        assert events[1].session_id == DEMO_SESSION
        assert all(event.source == "dsh" and event.at == 123_456 for event in events)

    kinds = [event.event for event in events]
    if scenario == "working":
        assert kinds == ["input.resolved", "turn.started"]
    elif scenario == "waiting":
        assert kinds == ["input.resolved", "turn.started", "input.waiting"]
        waiting = events[-1]
        assert waiting.request_kind == "approval"
        assert waiting.tool == "shell"
        assert waiting.request_id == WAITING_REQUEST_ID
        assert waiting.summary == "需要你批准 · 运行 shell 命令"
    elif scenario == "done":
        assert kinds == ["input.resolved", "turn.started", "turn.finished"]
        assert events[-1].result == "completed"
        assert events[-1].turn_id == events[1].turn_id
    elif scenario == "failed":
        assert kinds == ["input.resolved", "turn.started", "turn.failed"]
        assert events[-1].error_code == "RequestTimeout"
        assert events[-1].summary == "请求超时，请稍后重试"
        assert events[-1].turn_id == events[1].turn_id


def test_codex_source_and_bad_inputs() -> None:
    events = build_events("working", source="codex", at_ms=1)
    assert all(event.source == "codex" for event in events)
    with pytest.raises(ValueError):
        build_events("nope")
    with pytest.raises(ValueError):
        build_events("working", source="other")


def test_cli_drives_daemon_through_all_five_scenes(short_tmp: Path, monkeypatch) -> None:
    monkeypatch.setattr("pet.model.CODEX_APPROVAL_GRACE_MS", 0)
    path = short_tmp / "pet.sock"
    backend = FakeBackend()
    model = PetModel(
        DisplaySettings(done_ttl_ms=150, failed_ttl_ms=150, queued_stale_ms=60_000),
        now_ms=monotonic_ms(),
    )
    daemon = make_daemon(path, backend, model=model)
    with running(daemon):
        wait_until(lambda: len(backend.shows) == 1 and model.current_scene.kind is SceneKind.IDLE)

        result = run_cli("working", "--socket", str(path), "--title", "来自 CLI 的工作标题")
        assert result.returncode == 0, result.stderr
        assert "已发送场景 working" in result.stdout
        wait_until(lambda: model.current_scene.kind is SceneKind.WORKING and len(backend.shows) == 2)
        assert model.current_scene.title == "来自 CLI 的工作标题"

        result = run_cli("idle", "--socket", str(path))
        assert result.returncode == 0, result.stderr
        wait_until(lambda: model.current_scene.kind is SceneKind.IDLE and len(backend.shows) == 3)

        result = run_cli("waiting", "--socket", str(path), "--source", "codex")
        assert result.returncode == 0, result.stderr
        wait_until(lambda: model.current_scene.kind is SceneKind.WAITING and len(backend.shows) == 4)
        wait = model.current_scene
        assert wait.source == "codex"
        assert wait.title == "发布前的最后检查"
        assert wait.summary == "请查看 Codex：shell"

        # 与 waiting 同一来源，才会清掉这一条等待。
        result = run_cli("done", "--socket", str(path), "--source", "codex")
        assert result.returncode == 0, result.stderr
        wait_until(lambda: model.current_scene.kind is SceneKind.DONE and len(backend.shows) == 5)
        assert model.current_scene.result == "completed"
        # 等待请求由 done 场景开头清掉，不会再挡住完成提醒。
        wait_until(lambda: model.current_scene.kind is SceneKind.IDLE and len(backend.shows) == 6, timeout=2)

        result = run_cli("failed", "--socket", str(path))
        assert result.returncode == 0, result.stderr
        wait_until(lambda: model.current_scene.kind is SceneKind.FAILED and len(backend.shows) == 7)
        assert model.current_scene.error_code == "RequestTimeout"
        wait_until(lambda: model.current_scene.kind is SceneKind.IDLE and len(backend.shows) == 8, timeout=2)


def test_cli_reports_missing_daemon_without_traceback(short_tmp: Path) -> None:
    result = run_cli("working", "--socket", str(short_tmp / "missing.sock"))
    assert result.returncode == 1
    assert "发送失败：无法连接 petd" in result.stderr
    assert "Traceback" not in result.stderr
