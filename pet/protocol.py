"""事件协议 v2：解析、校验和序列化。"""

from __future__ import annotations

import json
import unicodedata
from dataclasses import dataclass
from typing import Any

from .config import SOCKET_MAX_LINE_BYTES

PROTOCOL_VERSION = 2
SOURCES = frozenset({"dsh", "codex"})
EVENT_TYPES = frozenset(
    {
        "turn.started",
        "turn.progress",
        "input.waiting",
        "input.resolved",
        "turn.finished",
        "turn.failed",
        "turn.interrupted",
        "session.updated",
        "session.ended",
    }
)
TURN_REQUIRED_EVENTS = frozenset(
    {
        "turn.started",
        "turn.progress",
        "turn.finished",
        "turn.failed",
        "turn.interrupted",
    }
)
REQUEST_KINDS = frozenset({"approval", "question", "plan_review"})
FINISHED_RESULTS = frozenset({"completed", "ended", "blocked", "max_tokens"})

MAX_SESSION_ID = 256
MAX_TURN_ID = 256
MAX_REQUEST_ID = 256
MAX_TITLE = 512
MAX_CWD = 1024
MAX_SUMMARY = 1024
MAX_TOOL = 128
MAX_ERROR_CODE = 128


class ProtocolError(ValueError):
    """只带固定原因的安全协议错误，不携带事件原文。"""


@dataclass(frozen=True, slots=True)
class Event:
    v: int
    source: str
    event: str
    session_id: str
    at: int
    turn_id: str | None = None
    request_id: str | None = None
    cwd: str | None = None
    title: str | None = None
    summary: str | None = None
    request_kind: str | None = None
    tool: str | None = None
    result: str | None = None
    error_code: str | None = None

    def to_wire(self) -> dict[str, Any]:
        wire: dict[str, Any] = {
            "v": self.v,
            "source": self.source,
            "event": self.event,
            "session_id": self.session_id,
            "at": self.at,
        }
        for name in ("turn_id", "request_id", "cwd", "title", "summary"):
            value = getattr(self, name)
            if value is not None:
                wire[name] = value
        detail: dict[str, str] = {}
        for name in ("request_kind", "tool", "result", "error_code"):
            value = getattr(self, name)
            if value is not None:
                detail[name] = value
        if detail:
            wire["detail"] = detail
        return wire


def _text(
    value: Any,
    name: str,
    *,
    max_length: int,
    required: bool = False,
) -> str | None:
    if value is None:
        if required:
            raise ProtocolError(f"缺少 {name}")
        return None
    if not isinstance(value, str):
        raise ProtocolError(f"{name} 不是字符串")
    if required and not value:
        raise ProtocolError(f"{name} 为空")
    if len(value) > max_length:
        raise ProtocolError(f"{name} 过长")
    try:
        value.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise ProtocolError(f"{name} 不是合法 Unicode 文本") from exc
    if not value:
        return None
    return value


def _required_text(value: Any, name: str, max_length: int) -> str:
    text = _text(value, name, max_length=max_length, required=True)
    assert text is not None
    return text


def decode_event(raw: bytes | str) -> Event:
    """把单行协议消息解析成 Event；失败时抛 ProtocolError。"""

    if isinstance(raw, bytes):
        if len(raw) > SOCKET_MAX_LINE_BYTES:
            raise ProtocolError("消息过长")
        try:
            raw = raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ProtocolError("不是 UTF-8") from exc
    elif isinstance(raw, str):
        try:
            encoded = raw.encode("utf-8")
        except UnicodeEncodeError as exc:
            raise ProtocolError("不是合法 Unicode 文本") from exc
        if len(encoded) > SOCKET_MAX_LINE_BYTES:
            raise ProtocolError("消息过长")
    else:
        raise ProtocolError("不是文本")

    try:
        obj = json.loads(raw)
    except (json.JSONDecodeError, RecursionError) as exc:
        raise ProtocolError("不是合法的 JSON") from exc
    if not isinstance(obj, dict):
        raise ProtocolError("消息不是对象")

    version = obj.get("v")
    if isinstance(version, bool) or not isinstance(version, int):
        raise ProtocolError("缺少或非法 v")
    if version != PROTOCOL_VERSION:
        raise ProtocolError("不支持的协议版本")

    source = obj.get("source")
    if not isinstance(source, str) or source not in SOURCES:
        raise ProtocolError("未知 source")

    event_name = obj.get("event")
    if not isinstance(event_name, str) or event_name not in EVENT_TYPES:
        raise ProtocolError("未知事件")

    session_id = _required_text(obj.get("session_id"), "session_id", MAX_SESSION_ID)
    at = obj.get("at")
    if isinstance(at, bool) or not isinstance(at, int) or at < 0:
        raise ProtocolError("缺少或非法 at")

    turn_id = _text(obj.get("turn_id"), "turn_id", max_length=MAX_TURN_ID)
    if event_name in TURN_REQUIRED_EVENTS and turn_id is None:
        raise ProtocolError("缺少 turn_id")

    request_id = _text(
        obj.get("request_id"), "request_id", max_length=MAX_REQUEST_ID
    )
    if event_name in {"input.waiting", "input.resolved"} and request_id is None:
        raise ProtocolError("缺少 request_id")

    cwd = _text(obj.get("cwd"), "cwd", max_length=MAX_CWD)
    title = _text(obj.get("title"), "title", max_length=MAX_TITLE)
    summary = _text(obj.get("summary"), "summary", max_length=MAX_SUMMARY)
    if event_name == "session.updated" and title is None:
        raise ProtocolError("缺少 title")

    detail_obj = obj.get("detail", {})
    if detail_obj is None:
        detail_obj = {}
    if not isinstance(detail_obj, dict):
        raise ProtocolError("detail 不是对象")

    request_kind: str | None = None
    tool: str | None = None
    result: str | None = None
    error_code: str | None = None

    if event_name == "input.waiting":
        kind = detail_obj.get("request_kind")
        if not isinstance(kind, str) or kind not in REQUEST_KINDS:
            raise ProtocolError("缺少或非法 detail.request_kind")
        request_kind = kind
        tool = _text(detail_obj.get("tool"), "detail.tool", max_length=MAX_TOOL)
    elif event_name == "turn.finished":
        result_value = detail_obj.get("result")
        if not isinstance(result_value, str) or result_value not in FINISHED_RESULTS:
            raise ProtocolError("缺少或非法 detail.result")
        result = result_value
    elif event_name == "turn.failed":
        error_code = _text(
            detail_obj.get("error_code"),
            "detail.error_code",
            max_length=MAX_ERROR_CODE,
        )

    return Event(
        v=version,
        source=source,
        event=event_name,
        session_id=session_id,
        at=at,
        turn_id=turn_id,
        request_id=request_id,
        cwd=cwd,
        title=title,
        summary=summary,
        request_kind=request_kind,
        tool=tool,
        result=result,
        error_code=error_code,
    )


def encode_event(event: Event) -> bytes:
    """把 Event 序列化为一行 UTF-8 JSON，以换行结尾。"""

    return (
        json.dumps(event.to_wire(), ensure_ascii=False, separators=(",", ":"))
        .encode("utf-8")
        + b"\n"
    )


_CONTROL_CATEGORIES = frozenset({"Cc", "Cf", "Cs"})


def plain_text(value: str) -> str:
    """把任意宿主文本压成一行普通文字，不解释任何标记。"""

    chars: list[str] = []
    for char in value:
        if char in "\r\n\t":
            chars.append(" ")
        elif unicodedata.category(char) in _CONTROL_CATEGORIES:
            continue
        else:
            chars.append(char)
    return " ".join("".join(chars).split())


def short_session(session_id: str) -> str:
    return session_id[:8]
