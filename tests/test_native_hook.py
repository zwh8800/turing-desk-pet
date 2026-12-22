import importlib.util
import json
import os
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("reference_hook", ROOT / "codex-hooks/hook.py")
reference = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(reference)


@pytest.fixture
def native_hook():
    path = Path(os.environ.get("TURING_TEST_HOOK", ROOT / "build/hook/pet-hook"))
    if sys.platform != "darwin" or not path.is_file():
        pytest.skip("需要本机构建的原生 pet-hook")
    return path


def invoke(executable, payload, directory):
    environment = dict(os.environ, CODEX_HOME=str(directory), TURING_PET_SOCKET=str(directory / "pet.sock"))
    data = payload if isinstance(payload, bytes) else json.dumps(payload, ensure_ascii=False).encode()
    result = subprocess.run([str(executable)], input=data, capture_output=True, env=environment, timeout=3)
    assert result.returncode == 0 and result.stdout == b"" and result.stderr == b""
    return result


def exchange(executable, payload, directory):
    received = []
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as server:
        server.bind(str(directory / "pet.sock"))
        server.listen()
        server.settimeout(2)
        def receive():
            connection, _ = server.accept()
            with connection:
                connection.settimeout(2)
                data = bytearray()
                while b"\n" not in data:
                    chunk = connection.recv(4096)
                    if not chunk:
                        break
                    data.extend(chunk)
                received.append(json.loads(data))
        thread = threading.Thread(target=receive)
        thread.start()
        try:
            invoke(executable, payload, directory)
            thread.join(timeout=3)
            assert not thread.is_alive() and len(received) == 1
        finally:
            thread.join(timeout=3)
    return received[0]


@pytest.mark.parametrize("kind", ["UserPromptSubmit", "PermissionRequest", "PostToolUse", "Stop", "Interrupt", "SessionEnd"])
def test_native_hook_matches_reference(native_hook, short_tmp, monkeypatch, kind):
    monkeypatch.setattr(reference, "SESSION_INDEX_PATH", short_tmp / "session_index.jsonl")
    payload = {"hook_event_name": kind, "session_id": "session", "turn_id": "turn", "cwd": "/Users/test/项目",
               "tool_name": "shell", "prompt": "PRIVATE_PROMPT", "tool_input": "PRIVATE_ARGUMENTS",
               "last_assistant_message": "PRIVATE_OUTPUT"}
    event = exchange(native_hook, payload, short_tmp)
    assert abs(event["at"] - int(time.time() * 1000)) < 3000
    assert event == reference.translate(payload, event["at"])
    assert "PRIVATE" not in json.dumps(event)


@pytest.mark.parametrize("data", [b"", b"{", b"null", b"[]", b'{"hook_event_name":[]}',
                                   b'{"hook_event_name":"Unknown"}',
                                   b'{"hook_event_name":"Stop","session_id":"s"}', b"x" * (64 * 1024 + 1)])
def test_native_hook_failures_are_silent(native_hook, short_tmp, data):
    invoke(native_hook, data, short_tmp)


def test_native_hook_uses_latest_title_and_bounds_unicode(native_hook, short_tmp, monkeypatch):
    index = short_tmp / "session_index.jsonl"
    index.write_text('{bad}\n' + json.dumps({"id": "s" * 256, "thread_name": "旧标题"}) + "\n"
                     + json.dumps({"id": "s" * 256, "thread_name": " 新标题 "}) + "\n")
    monkeypatch.setattr(reference, "SESSION_INDEX_PATH", index)
    payload = {"hook_event_name": "PermissionRequest", "session_id": "s" * 300, "turn_id": "t" * 300,
               "cwd": "/" + "d" * 1500, "tool_name": "😺" * 200}
    event = exchange(native_hook, payload, short_tmp)
    assert event == reference.translate(payload, event["at"])
    assert event["title"] == "新标题"
    assert len(event["request_id"]) <= 256 and len(event["detail"]["tool"]) == 128


def test_native_hook_missing_socket_and_open_stdin_exit_zero(native_hook, short_tmp):
    payload = {"hook_event_name": "Stop", "session_id": "s", "turn_id": "t"}
    invoke(native_hook, payload, short_tmp)
    process = subprocess.Popen([str(native_hook)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               env=dict(os.environ, CODEX_HOME=str(short_tmp), TURING_PET_SOCKET=str(short_tmp / "missing.sock")))
    try:
        process.wait(timeout=2)
        assert process.returncode == 0
        assert process.stdout.read() == b"" and process.stderr.read() == b""
    finally:
        process.stdin.close()
        if process.poll() is None:
            process.kill()
            process.wait()
