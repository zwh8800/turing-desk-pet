"""测试共用的事件构造器；不参与 pytest 用例收集。"""

from __future__ import annotations

from pet.protocol import EVENT_TYPES, PROTOCOL_VERSION, TURN_REQUIRED_EVENTS, Event


def ev(kind: str, *, sid: str = "session-1", tid: str | None = None, at: int = 1_000, **fields):
    """构造一条合法的 v1 事件，未给出的必填字段使用稳定默认值。"""

    assert kind in EVENT_TYPES
    if tid is None and kind in TURN_REQUIRED_EVENTS:
        tid = "turn-1"
    if kind in {"input.waiting", "input.resolved"}:
        fields.setdefault("request_id", "req-1")
    if kind == "input.waiting":
        fields.setdefault("request_kind", "approval")
    if kind == "turn.finished":
        fields.setdefault("result", "completed")
    return Event(
        v=PROTOCOL_VERSION,
        source=fields.pop("source", "dsh"),
        event=kind,
        session_id=sid,
        at=at,
        turn_id=tid,
        **fields,
    )
