"""假事件 CLI：没有 DSH / Codex 时，手动驱动 petd 验证五种画面。"""

from __future__ import annotations

import argparse
import socket
import sys
import time
from pathlib import Path

from .config import default_socket_path
from .protocol import Event, PROTOCOL_VERSION, SOURCES, encode_event

DEMO_SESSION = "demo-session"
WAITING_REQUEST_ID = "demo-waiting-request"
SCENARIOS = ("idle", "working", "waiting", "done", "failed")

_DEFAULT_TITLES = {
    "working": "整理今天的笔记",
    "waiting": "发布前的最后检查",
    "done": "整理今天的笔记",
    "failed": "生成周报",
}
_TURN_IDS = {
    "working": "demo-working",
    "waiting": "demo-waiting",
    "done": "demo-done",
    "failed": "demo-failed",
}


def _base_event(kind: str, *, source: str, session: str, at: int, **fields) -> Event:
    return Event(
        v=PROTOCOL_VERSION,
        source=source,
        event=kind,
        session_id=session,
        at=at,
        **fields,
    )


def build_events(
    scenario: str,
    *,
    source: str = "dsh",
    session: str = DEMO_SESSION,
    title: str | None = None,
    at_ms: int | None = None,
) -> list[Event]:
    """构造一个演示场景对应的事件序列。"""

    if scenario not in SCENARIOS:
        raise ValueError(f"未知场景：{scenario}")
    if source not in SOURCES:
        raise ValueError(f"未知来源：{source}")
    at = int(time.time() * 1000) if at_ms is None else at_ms
    base = {"source": source, "session": session, "at": at}

    # 先消化上一轮演示的等待请求；没有这个请求时 petd 会安静忽略。
    events = [
        _base_event("input.resolved", request_id=WAITING_REQUEST_ID, **base),
    ]
    if scenario == "idle":
        events.append(_base_event("session.ended", **base))
        return events

    turn_id = _TURN_IDS[scenario]
    events.append(
        _base_event(
            "turn.started",
            turn_id=turn_id,
            title=title or _DEFAULT_TITLES[scenario],
            **base,
        )
    )
    if scenario == "waiting":
        events.append(
            _base_event(
                "input.waiting",
                turn_id=turn_id,
                request_id=WAITING_REQUEST_ID,
                summary="需要你批准 · 运行 shell 命令",
                request_kind="approval",
                tool="shell",
                **base,
            )
        )
    elif scenario == "done":
        events.append(
            _base_event(
                "turn.finished",
                turn_id=turn_id,
                summary="任务已经完成",
                result="completed",
                **base,
            )
        )
    elif scenario == "failed":
        events.append(
            _base_event(
                "turn.failed",
                turn_id=turn_id,
                summary="请求超时，请稍后重试",
                error_code="RequestTimeout",
                **base,
            )
        )
    return events


def send_event(socket_path: Path, event: Event, *, timeout: float = 2.0) -> None:
    """每个事件使用一条短连接发送一行协议 JSON。"""

    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.settimeout(timeout)
        client.connect(str(socket_path))
        client.sendall(encode_event(event))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m pet.fake_events",
        description=(
            "向本机 petd 发送假事件，用于没有 DSH/Codex 时验收屏幕。"
            "idle 只清理演示会话并解决演示等待；已完成/失败提醒会按 TTL 自然消失。"
        ),
    )
    parser.add_argument("scenario", choices=SCENARIOS, help="要演示的场景")
    parser.add_argument(
        "--socket",
        type=Path,
        default=None,
        help="petd 的 Unix socket（默认使用正式状态目录）",
    )
    parser.add_argument(
        "--source",
        choices=sorted(SOURCES),
        default="dsh",
        help="演示事件来源，默认 dsh",
    )
    parser.add_argument("--title", default=None, help="覆盖卡片上的会话标题")
    args = parser.parse_args(argv)

    socket_path = args.socket if args.socket is not None else default_socket_path()
    events = build_events(
        args.scenario,
        source=args.source,
        title=args.title,
    )
    try:
        for event in events:
            send_event(socket_path, event)
    except OSError as exc:
        print(
            f"发送失败：无法连接 petd（{socket_path}）：{exc}",
            file=sys.stderr,
        )
        return 1
    print(f"已发送场景 {args.scenario}（{len(events)} 条事件）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
