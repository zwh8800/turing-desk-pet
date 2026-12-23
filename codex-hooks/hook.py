#!/usr/bin/env python3
"""Codex 用户级 hooks 到 petd 的单向适配入口。"""

from __future__ import annotations

import hashlib
import json
import os
import socket
import sys
import time
from pathlib import Path
from typing import Any

PROTOCOL_VERSION = 2
MAX_LINE_BYTES = 16 * 1024
MAX_SESSION_ID = 256
MAX_TURN_ID = 256
MAX_REQUEST_ID = 256
MAX_TITLE = 512
MAX_CWD = 1024
MAX_SUMMARY = 1024
MAX_TOOL = 128
TIMEOUT_SECONDS = 0.1

DEFAULT_SOCKET_PATH = (
    Path.home() / "Library/Application Support/turing-desk-pet/petd.sock"
)
SOCKET_PATH = Path(os.environ.get("TURING_PET_SOCKET", str(DEFAULT_SOCKET_PATH)))
SESSION_INDEX_PATH = (
    Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    / "session_index.jsonl"
)

EVENT_MAP = {
    "UserPromptSubmit": "turn.started",
    "PermissionRequest": "input.waiting",
    "PostToolUse": "turn.progress",
    "Stop": "turn.finished",
    "Interrupt": "turn.interrupted",
    "SessionEnd": "session.ended",
}
TURN_REQUIRED = frozenset(
    {"UserPromptSubmit", "PermissionRequest", "PostToolUse", "Stop", "Interrupt"}
)


def _text(value: Any, max_length: int) -> str | None:
    if not isinstance(value, str) or not value:
        return None
    return value[:max_length]


def _title_from_cwd(cwd: str | None) -> str | None:
    if not cwd:
        return None
    name = Path(cwd).name
    return _text(name or cwd, MAX_TITLE)


def _title_from_session_index(session_id: str) -> str | None:
    """读取 Codex 的会话索引；同一会话以最后一条记录为准。"""

    title: str | None = None
    try:
        with SESSION_INDEX_PATH.open(encoding="utf-8") as index:
            for line in index:
                try:
                    record = json.loads(line)
                except (TypeError, ValueError):
                    continue
                if not isinstance(record, dict) or record.get("id") != session_id:
                    continue
                name = record.get("thread_name")
                title = _text(name.strip(), MAX_TITLE) if isinstance(name, str) else None
    except (OSError, UnicodeError):
        return None
    return title


def _permission_request_id(session_id: str, turn_id: str) -> str:
    raw = f"codex:{session_id}:{turn_id}:permission"
    if len(raw) <= MAX_REQUEST_ID:
        return raw
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    return f"codex:{digest}"


def translate(payload: Any, now_ms: int) -> dict[str, Any] | None:
    """把一个 Codex hook 输入转成协议 v2 事件；不合法就返回 None。"""

    if not isinstance(payload, dict):
        return None
    kind = payload.get("hook_event_name")
    if not isinstance(kind, str) or kind not in EVENT_MAP:
        return None

    session_id = _text(payload.get("session_id"), MAX_SESSION_ID)
    if session_id is None:
        return None
    turn_id = _text(payload.get("turn_id"), MAX_TURN_ID)
    if kind in TURN_REQUIRED and turn_id is None:
        return None

    event: dict[str, Any] = {
        "v": PROTOCOL_VERSION,
        "source": "codex",
        "event": EVENT_MAP[kind],
        "session_id": session_id,
        "at": int(now_ms),
    }
    if turn_id is not None and kind != "SessionEnd":
        event["turn_id"] = turn_id

    cwd = _text(payload.get("cwd"), MAX_CWD)
    title = _title_from_session_index(session_id) or _title_from_cwd(cwd)
    if cwd is not None:
        event["cwd"] = cwd
    if title is not None:
        event["title"] = title

    if kind == "PermissionRequest":
        tool = _text(payload.get("tool_name"), MAX_TOOL)
        event["request_id"] = _permission_request_id(session_id, turn_id or "")
        event["summary"] = _text(
            f"需要你批准：{tool or '工具调用'}", MAX_SUMMARY
        )
        event["detail"] = {"request_kind": "approval"}
        if tool is not None:
            event["detail"]["tool"] = tool
    elif kind == "Stop":
        event["summary"] = "本轮结束"
        event["detail"] = {"result": "ended"}

    return event


def send_event(event: dict[str, Any], socket_path: Path | None = None) -> bool:
    """单行 JSON 发给 petd；任何失败都静默返回 False。"""

    try:
        line = (
            json.dumps(event, ensure_ascii=False, separators=(",", ":")) + "\n"
        ).encode("utf-8")
        if len(line) > MAX_LINE_BYTES:
            return False
        path = SOCKET_PATH if socket_path is None else socket_path
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
            conn.settimeout(TIMEOUT_SECONDS)
            conn.connect(str(path))
            conn.sendall(line)
        return True
    except Exception:
        return False


def main() -> int:
    try:
        payload = json.loads(sys.stdin.buffer.read())
        event = translate(payload, int(time.time() * 1000))
        if event is not None:
            send_event(event)
    except Exception:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
