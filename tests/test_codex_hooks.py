"""Codex 用户级 hook 适配器与 hooks.json 合并安装的测试。"""

from __future__ import annotations

import importlib.util
import json
import os
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parent.parent
HOOK_FILE = ROOT / "codex-hooks" / "hook.py"
INSTALL_FILE = ROOT / "codex-hooks" / "install.py"


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


hook = _load_module("codex_hook", HOOK_FILE)
install = _load_module("codex_hook_install", INSTALL_FILE)


@pytest.fixture(autouse=True)
def _isolated_session_index(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(
        hook, "SESSION_INDEX_PATH", tmp_path / "session_index.jsonl"
    )


def _write_session_index(path: Path, lines: list[Any]) -> None:
    path.write_text(
        "\n".join(
            line if isinstance(line, str) else json.dumps(line, ensure_ascii=False)
            for line in lines
        )
        + "\n",
        encoding="utf-8",
    )


def payload(kind: str, **extra: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "session_id": "sess-1",
        "turn_id": "turn-1",
        "cwd": "/Users/me/project",
        "hook_event_name": kind,
    }
    base.update(extra)
    return base


def test_user_prompt_started_and_only_safe_metadata():
    event = hook.translate(
        payload("UserPromptSubmit", prompt="TOP-SECRET-PROMPT"), 1760000000123
    )
    assert event == {
        "v": 1,
        "source": "codex",
        "event": "turn.started",
        "session_id": "sess-1",
        "at": 1760000000123,
        "turn_id": "turn-1",
        "cwd": "/Users/me/project",
        "title": "project",
    }
    assert "TOP-SECRET-PROMPT" not in json.dumps(event, ensure_ascii=False)


def test_title_uses_latest_codex_session_name(tmp_path: Path):
    index = tmp_path / "session_index.jsonl"
    _write_session_index(
        index,
        [
            {"id": "other-session", "thread_name": "别的会话"},
            "{broken json",
            {"id": "sess-1", "thread_name": "旧名称"},
            {"id": "sess-1", "thread_name": "  优化日期栏吸附交互  "},
        ],
    )
    event = hook.translate(payload("UserPromptSubmit"), 1)
    assert event["title"] == "优化日期栏吸附交互"


@pytest.mark.parametrize(
    "lines",
    [
        [],
        ["{broken json"],
        [{"id": "sess-1", "thread_name": "   "}],
        [{"id": "sess-1", "thread_name": 123}],
        [{"id": "other-session", "thread_name": "别的会话"}],
    ],
)
def test_title_falls_back_to_cwd_without_usable_session_name(
    tmp_path: Path, lines: list[Any]
):
    _write_session_index(tmp_path / "session_index.jsonl", lines)
    assert hook.translate(payload("UserPromptSubmit"), 1)["title"] == "project"


def test_missing_session_index_falls_back_to_cwd():
    assert hook.translate(payload("UserPromptSubmit"), 1)["title"] == "project"


def test_title_from_session_index_is_clipped(tmp_path: Path):
    _write_session_index(
        tmp_path / "session_index.jsonl",
        [{"id": "sess-1", "thread_name": "会" * 600}],
    )
    event = hook.translate(payload("UserPromptSubmit"), 1)
    assert len(event["title"]) == hook.MAX_TITLE
    assert event["title"] == "会" * hook.MAX_TITLE


def test_permission_request_has_no_tool_input_or_decision():
    event = hook.translate(
        payload(
            "PermissionRequest",
            tool_name="shell",
            tool_input={"command": "TOP-SECRET-COMMAND"},
        ),
        1760000000200,
    )
    assert event == {
        "v": 1,
        "source": "codex",
        "event": "input.waiting",
        "session_id": "sess-1",
        "at": 1760000000200,
        "turn_id": "turn-1",
        "request_id": "codex:sess-1:turn-1:permission",
        "cwd": "/Users/me/project",
        "title": "project",
        "summary": "需要你批准：shell",
        "detail": {"request_kind": "approval", "tool": "shell"},
    }
    assert "TOP-SECRET-COMMAND" not in json.dumps(event, ensure_ascii=False)
    assert "decision" not in event and "stdout" not in event


def test_post_tool_use_progress():
    event = hook.translate(
        payload("PostToolUse", tool_name="shell", tool_response="ignored"), 1
    )
    assert event["event"] == "turn.progress"
    assert event["turn_id"] == "turn-1"
    assert "ignored" not in json.dumps(event, ensure_ascii=False)


def test_stop_ends_without_claiming_success_or_message():
    event = hook.translate(
        payload("Stop", last_assistant_message="TOP-SECRET-ANSWER", stop_hook_active=False),
        5,
    )
    assert event == {
        "v": 1,
        "source": "codex",
        "event": "turn.finished",
        "session_id": "sess-1",
        "at": 5,
        "turn_id": "turn-1",
        "cwd": "/Users/me/project",
        "title": "project",
        "summary": "本轮结束",
        "detail": {"result": "ended"},
    }
    assert "TOP-SECRET-ANSWER" not in json.dumps(event, ensure_ascii=False)


def test_interrupt_and_session_end():
    interrupted = hook.translate(payload("Interrupt"), 6)
    assert interrupted["event"] == "turn.interrupted"
    assert interrupted["turn_id"] == "turn-1"

    ended_payload = payload("SessionEnd", reason="other")
    ended_payload.pop("turn_id")
    ended = hook.translate(ended_payload, 7)
    assert ended["event"] == "session.ended"
    assert "turn_id" not in ended
    assert ended["title"] == "project"


def test_unknown_and_malformed_inputs_are_ignored():
    assert hook.translate(None, 1) is None
    assert hook.translate([], 1) is None
    assert hook.translate(payload("UnknownEvent"), 1) is None
    bad = payload("UserPromptSubmit")
    bad.pop("session_id")
    assert hook.translate(bad, 1) is None
    bad = payload("UserPromptSubmit")
    bad.pop("turn_id")
    assert hook.translate(bad, 1) is None
    bad = payload("PostToolUse")
    bad["session_id"] = ""
    assert hook.translate(bad, 1) is None


def test_long_fields_are_clipped_and_long_request_id_is_stable():
    event = hook.translate(
        payload(
            "PermissionRequest",
            session_id="s" * 300,
            turn_id="t" * 300,
            cwd="/" + "d" * 1500,
            tool_name="x" * 300,
        ),
        9,
    )
    assert len(event["session_id"]) == 256
    assert len(event["turn_id"]) == 256
    assert len(event["cwd"]) == 1024
    assert len(event["title"]) <= 512
    assert len(event["detail"]["tool"]) == 128
    assert len(event["request_id"]) <= 256
    assert event["request_id"].startswith("codex:")
    again = hook.translate(
        payload(
            "PermissionRequest",
            session_id="s" * 300,
            turn_id="t" * 300,
            tool_name="x" * 300,
        ),
        10,
    )
    assert again["request_id"] == event["request_id"]


def test_send_event_to_missing_socket_is_silent(short_tmp: Path):
    assert hook.send_event({"v": 1}, short_tmp / "missing.sock") is False


def _run_hook(
    stdin: bytes, socket_path: Path, codex_home: Path | None = None
) -> subprocess.CompletedProcess[bytes]:
    env = os.environ.copy()
    env["TURING_PET_SOCKET"] = str(socket_path)
    env["CODEX_HOME"] = str(
        codex_home if codex_home is not None else socket_path.parent
    )
    return subprocess.run(
        [sys.executable, str(HOOK_FILE)],
        input=stdin,
        capture_output=True,
        timeout=5,
        env=env,
    )


def _run_hook_with_server(
    stdin: bytes, socket_path: Path, codex_home: Path | None = None
) -> tuple[subprocess.CompletedProcess[bytes], bytes]:
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(str(socket_path))
    server.listen(1)
    received: list[bytes] = []

    def accept() -> None:
        try:
            conn, _ = server.accept()
            with conn:
                conn.settimeout(2)
                data = b""
                while not data.endswith(b"\n"):
                    chunk = conn.recv(4096)
                    if not chunk:
                        break
                    data += chunk
                received.append(data)
        finally:
            server.close()

    thread = threading.Thread(target=accept, daemon=True)
    thread.start()
    try:
        result = _run_hook(stdin, socket_path, codex_home)
        thread.join(timeout=3)
    finally:
        server.close()
    return result, received[0] if received else b""


def test_hook_subprocess_forwards_one_event_and_prints_nothing(short_tmp: Path):
    result, received = _run_hook_with_server(
        json.dumps(payload("PermissionRequest", tool_name="shell")).encode(),
        short_tmp / "pet.sock",
    )
    assert result.returncode == 0
    assert result.stdout == b""
    assert result.stderr == b""
    assert received.endswith(b"\n") and received.count(b"\n") == 1
    event = json.loads(received)
    assert event["source"] == "codex"
    assert event["event"] == "input.waiting"
    assert event["request_id"] == "codex:sess-1:turn-1:permission"


def test_hook_subprocess_reads_session_name_from_codex_home(short_tmp: Path):
    _write_session_index(
        short_tmp / "session_index.jsonl",
        [{"id": "sess-1", "thread_name": "屏幕上的会话标题"}],
    )
    result, received = _run_hook_with_server(
        json.dumps(payload("UserPromptSubmit")).encode(),
        short_tmp / "pet.sock",
        codex_home=short_tmp,
    )
    assert result.returncode == 0
    assert result.stdout == b""
    assert result.stderr == b""
    assert json.loads(received)["title"] == "屏幕上的会话标题"


def test_hook_subprocess_ignores_invalid_input_and_missing_daemon(short_tmp: Path):
    missing = short_tmp / "missing.sock"
    for data in (b"not json", b"{}", json.dumps(payload("Unknown")).encode()):
        result = _run_hook(data, missing)
        assert result.returncode == 0
        assert result.stdout == b""
        assert result.stderr == b""


def test_install_fresh_file_and_idempotent():
    command = install.hook_command()
    once = install.install_into({}, command)
    twice = install.install_into(once, command)
    assert twice == once
    assert set(once["hooks"]) == set(install.HOOK_EVENTS)
    for event in install.HOOK_EVENTS:
        groups = once["hooks"][event]
        assert len(groups) == 1
        entry = groups[0]["hooks"][0]
        expected = {"type": "command", "command": command}
        if event != "SessionEnd":
            expected["async"] = True
        assert entry == expected
    assert str(install.HOOK_PATH) in command
    assert str(install.PYTHON_PATH) in command


def test_install_preserves_existing_hooks_and_replaces_our_entry():
    command = install.hook_command()
    existing = {
        "description": "用户原有配置",
        "hooks": {
            "PreToolUse": [
                {"matcher": "Bash", "hooks": [{"type": "command", "command": "echo keep"}]}
            ],
            "Stop": [
                {
                    "hooks": [
                        {"type": "command", "command": "echo other"},
                        {"type": "command", "command": command, "async": True},
                    ]
                }
            ],
        },
    }
    merged = install.install_into(existing, command)
    assert merged["description"] == "用户原有配置"
    assert merged["hooks"]["PreToolUse"] == existing["hooks"]["PreToolUse"]
    assert merged["hooks"]["Stop"][0] == {
        "hooks": [{"type": "command", "command": "echo other"}]
    }
    assert merged["hooks"]["Stop"][1]["hooks"][0]["command"] == command
    assert len(merged["hooks"]["Stop"]) == 2
    assert existing["hooks"]["Stop"][0]["hooks"][0]["command"] == "echo other"


def test_install_rejects_unexpected_shape_without_changes():
    with pytest.raises(ValueError):
        install.install_into({"hooks": []}, install.hook_command())
    with pytest.raises(ValueError):
        install.install_into({"hooks": {"Stop": {}}}, install.hook_command())


def test_uninstall_keeps_other_hooks_and_deletes_empty_file(short_tmp: Path):
    command = install.hook_command()
    existing = {
        "hooks": {
            "PreToolUse": [
                {"matcher": "Bash", "hooks": [{"type": "command", "command": "echo keep"}]}
            ]
        }
    }
    merged = install.install_into(existing, command)
    removed = install.uninstall_from(merged)
    assert removed == existing
    assert install.uninstall_from(install.install_into({}, command)) == {}

    target = short_tmp / "hooks.json"
    assert install.main(["install", "--hooks-file", str(target)]) == 0
    raw = json.loads(target.read_text(encoding="utf-8"))
    assert set(raw["hooks"]) == set(install.HOOK_EVENTS)
    assert install.main(["uninstall", "--hooks-file", str(target)]) == 0
    assert not target.exists()


def test_install_cli_does_not_overwrite_malformed_file(short_tmp: Path, capsys):
    target = short_tmp / "hooks.json"
    target.write_text("{broken", encoding="utf-8")
    assert install.main(["install", "--hooks-file", str(target)]) == 1
    assert target.read_text(encoding="utf-8") == "{broken"
    assert "未做修改" in capsys.readouterr().err
