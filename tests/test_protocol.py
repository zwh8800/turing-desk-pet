"""协议 v2：合法消息往返、严格校验与文本清洗。"""

from __future__ import annotations

import json

import pytest

from pet.config import SOCKET_MAX_LINE_BYTES
from pet.protocol import (
    PROTOCOL_VERSION,
    Event,
    ProtocolError,
    decode_event,
    encode_event,
    plain_text,
)


def base(**overrides):
    wire = {
        "v": PROTOCOL_VERSION,
        "source": "dsh",
        "event": "turn.started",
        "session_id": "session-1",
        "at": 0,
        "turn_id": "turn-1",
    }
    wire.update(overrides)
    return wire


def decode_wire(wire: dict) -> Event:
    return decode_event(json.dumps(wire, ensure_ascii=False).encode("utf-8"))


@pytest.mark.parametrize(
    "event",
    [
        Event(v=PROTOCOL_VERSION, source="dsh", event="turn.started", session_id="s1", at=0, turn_id="t1", cwd="/a/项目", title="修复登录"),
        Event(v=PROTOCOL_VERSION, source="codex", event="turn.progress", session_id="s1", at=1, turn_id="t1", summary="运行测试"),
        Event(v=PROTOCOL_VERSION, source="dsh", event="input.waiting", session_id="s1", at=2, turn_id="t1", request_id="r1", request_kind="approval", tool="bash", summary="允许运行 shell 吗？"),
        Event(v=PROTOCOL_VERSION, source="codex", event="input.waiting", session_id="s1", at=3, request_id="r2", request_kind="question", summary="要继续吗？"),
        Event(v=PROTOCOL_VERSION, source="dsh", event="input.resolved", session_id="s1", at=4, request_id="r1"),
        Event(v=PROTOCOL_VERSION, source="dsh", event="turn.finished", session_id="s1", at=5, turn_id="t1", result="completed", summary="已修复"),
        Event(v=PROTOCOL_VERSION, source="codex", event="turn.finished", session_id="s1", at=6, turn_id="t1", result="blocked"),
        Event(v=PROTOCOL_VERSION, source="codex", event="turn.failed", session_id="s1", at=7, turn_id="t1", error_code="rate_limit", summary="额度不足"),
        Event(v=PROTOCOL_VERSION, source="dsh", event="turn.interrupted", session_id="s1", at=8, turn_id="t1"),
        Event(v=PROTOCOL_VERSION, source="dsh", event="session.updated", session_id="s1", at=9, title="新标题"),
        Event(v=PROTOCOL_VERSION, source="dsh", event="session.ended", session_id="s1", at=10),
    ],
)
def test_encode_decode_roundtrip(event: Event) -> None:
    encoded = encode_event(event)
    assert encoded.endswith(b"\n")
    assert encoded.count(b"\n") == 1
    assert decode_event(encoded) == event
    assert decode_event(encoded.rstrip(b"\n")) == event


def test_encode_keeps_utf8_text_and_uses_detail_for_detail_fields() -> None:
    event = Event(v=PROTOCOL_VERSION, source="dsh", event="input.waiting", session_id="s1", at=2, request_id="r1", request_kind="approval", tool="bash", summary="允许吗？")
    encoded = encode_event(event)
    assert "允许吗？".encode("utf-8") in encoded
    wire = json.loads(encoded)
    assert wire["detail"] == {"request_kind": "approval", "tool": "bash"}
    assert "request_kind" not in wire
    assert wire["v"] == 2


def test_protocol_version_is_two() -> None:
    assert PROTOCOL_VERSION == 2


def test_optional_fields_extra_fields_and_empty_strings() -> None:
    event = decode_wire(base(session_id="会话", title="", cwd="", unknown="忽略"))
    assert event.session_id == "会话"
    assert event.title is None
    assert event.cwd is None
    assert event.turn_id == "turn-1"
    assert event.request_id is None

    event = decode_wire(base(detail=None))
    assert event.event == "turn.started"


@pytest.mark.parametrize(
    "raw",
    [
        b"",
        b"not json",
        b"[]",
        b"null",
        b'"text"',
        b"{broken",
        b"\xff\xfe",
        "｛".encode("utf-8"),
        b'{"v":1}',
    ],
)
def test_rejects_non_object_or_invalid_json(raw: bytes) -> None:
    with pytest.raises(ProtocolError):
        decode_event(raw)


def test_non_text_input_rejected() -> None:
    with pytest.raises(ProtocolError):
        decode_event(123)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "overrides",
    [
        {"v": 1},
        {"v": "1"},
        {"v": True},
        {"v": 1.0},
        {"v": None},
        {"source": "other"},
        {"source": None},
        {"event": "turn.completed"},
        {"event": None},
        {"session_id": ""},
        {"session_id": 123},
        {"session_id": "s" * 257},
        {"at": -1},
        {"at": True},
        {"at": 1.0},
        {"at": "0"},
        {"turn_id": ""},
        {"turn_id": "t" * 257},
        {"turn_id": None},
        {"cwd": 1},
        {"cwd": "x" * 1025},
        {"title": "x" * 513},
        {"summary": "x" * 1025},
        {"request_id": 123},
    ],
)
def test_rejects_invalid_envelope_fields(overrides: dict) -> None:
    wire = base()
    if overrides.get("turn_id", "keep") is None:
        wire.pop("turn_id", None)
    wire.update(overrides)
    if overrides.get("turn_id") is None and "turn_id" in overrides:
        wire.pop("turn_id", None)
    with pytest.raises(ProtocolError):
        decode_wire(wire)


def test_unknown_version_and_event_are_distinct_errors_without_raw_text() -> None:
    with pytest.raises(ProtocolError, match="不支持的协议版本"):
        decode_wire(base(v=1))
    with pytest.raises(ProtocolError, match="未知事件"):
        decode_wire(base(event="secret.event"))
    with pytest.raises(ProtocolError) as info:
        decode_wire(base(event="泄露的原文"))
    assert "泄露" not in str(info.value)


@pytest.mark.parametrize(
    "event,extra",
    [
        ("turn.progress", {"turn_id": None}),
        ("turn.finished", {"turn_id": None, "detail": {"result": "completed"}}),
        ("turn.failed", {"turn_id": None}),
        ("turn.interrupted", {"turn_id": None}),
        ("input.waiting", {"request_id": None, "detail": {"request_kind": "approval"}}),
        ("input.waiting", {"request_id": "", "detail": {"request_kind": "approval"}}),
        ("input.waiting", {"request_id": "r1", "detail": {}}),
        ("input.waiting", {"request_id": "r1", "detail": {"request_kind": "permission"}}),
        ("input.waiting", {"request_id": "r1", "detail": []}),
        ("input.waiting", {"request_id": "r1", "detail": {"request_kind": "approval", "tool": "t" * 129}}),
        ("input.resolved", {"request_id": None}),
        ("session.updated", {"title": None}),
        ("session.updated", {"title": ""}),
        ("turn.finished", {"detail": {"result": "success"}}),
        ("turn.finished", {"detail": {"result": None}}),
        ("turn.failed", {"detail": {"error_code": "e" * 129}}),
        ("turn.failed", {"detail": {"error_code": 500}}),
    ],
)
def test_rejects_missing_or_invalid_event_required_fields(event: str, extra: dict) -> None:
    wire = base(event=event)
    for key, value in extra.items():
        if value is None:
            wire.pop(key, None)
        else:
            wire[key] = value
    with pytest.raises(ProtocolError):
        decode_wire(wire)


def test_valid_waiting_and_finished_with_optional_fields() -> None:
    scene = decode_wire(base(event="input.waiting", request_id="r1", detail={"request_kind": "plan_review"}))
    assert scene.request_kind == "plan_review"
    assert scene.tool is None
    scene = decode_wire(base(event="turn.finished", detail={"result": "max_tokens"}))
    assert scene.result == "max_tokens"
    scene = decode_wire(base(event="input.waiting", request_id="r1", detail={"request_kind": "approval", "tool": ""}))
    assert scene.tool is None
    scene = decode_wire(base(event="turn.failed", detail={"error_code": ""}))
    assert scene.error_code is None


def test_rejects_oversized_raw_message_and_too_large_unicode() -> None:
    raw = json.dumps(base(title="x" * 20000)).encode()
    assert len(raw) > SOCKET_MAX_LINE_BYTES
    with pytest.raises(ProtocolError, match="消息过长"):
        decode_event(raw)
    surrogate_raw = json.dumps(base(title="\ud800"), ensure_ascii=True).encode("ascii")
    with pytest.raises(ProtocolError, match="不是合法 Unicode 文本"):
        decode_event(surrogate_raw)


def test_plain_text_removes_controls_and_collapses_whitespace() -> None:
    assert plain_text("  第一行\r\n\t第二行   ") == "第一行 第二行"
    assert plain_text("a\x00b\x1fc\u202ed\u200be") == "abcde"
    assert plain_text("a\u00a0\u3000b") == "a b"
    assert plain_text("") == ""
    assert plain_text("  \n\t ") == ""
    # 只做纯文本处理，不解释 HTML/Markdown。
    assert plain_text("<b>不解析</b> **星号**") == "<b>不解析</b> **星号**"


def test_short_session_is_prefix() -> None:
    from pet.protocol import short_session

    assert short_session("1234567890abc") == "12345678"
    assert short_session("短") == "短"
