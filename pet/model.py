"""唯一的会话状态模型与展示优先级实现。"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Literal

from .config import DEFAULT_SETTINGS, DisplaySettings
from .protocol import Event, plain_text


CODEX_APPROVAL_GRACE_MS = 10_000


class SceneKind(StrEnum):
    IDLE = "idle"
    WORKING = "working"
    WAITING = "waiting"
    DONE = "done"
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class RecentTask:
    title: str
    result: str


@dataclass(frozen=True, slots=True)
class Scene:
    """渲染器唯一依赖的纯数据；相同 Scene 不重复刷屏。"""

    kind: SceneKind
    source: str | None = None
    title: str = ""
    summary: str = ""
    result: str | None = None
    error_code: str | None = None
    working_count: int = 0
    more_count: int = 0
    working_titles: tuple[str, ...] = ()
    approval_unconfirmed: bool = False
    recent_tasks: tuple[RecentTask, ...] = ()


@dataclass(slots=True)
class Pending:
    request_id: str
    kind: str
    summary: str
    tool: str | None
    since: int
    order: int
    approval_unconfirmed: bool

    @property
    def visible_at(self) -> int:
        return self.since + (CODEX_APPROVAL_GRACE_MS if self.approval_unconfirmed else 0)


@dataclass(slots=True)
class _Session:
    source: str
    session_id: str
    title: str
    cwd_short: str = ""
    title_is_explicit: bool = False
    turn_id: str | None = None
    working: bool = False
    pending: dict[str, Pending] = field(default_factory=dict)
    terminal_result: str | None = None


@dataclass(slots=True)
class _Reminder:
    reminder_id: int
    kind: Literal[SceneKind.DONE, SceneKind.FAILED]
    source: str
    session_id: str
    title: str
    summary: str
    result: str | None
    error_code: str | None
    created_at: int
    displayed_ms: int = 0


def _cwd_short(cwd: str | None) -> str:
    if not cwd:
        return ""
    cleaned = plain_text(cwd)
    if not cleaned:
        return ""
    stripped = cleaned.rstrip("/\\")
    if not stripped:
        return cleaned[0] if cleaned else ""
    return stripped.replace("\\", "/").rsplit("/", 1)[-1]


def _pending_summary(kind: str, tool: str | None, summary: str | None) -> str:
    text = plain_text(summary) if summary else ""
    if text:
        return text
    clean_tool = plain_text(tool) if tool else ""
    if kind == "approval":
        return f"需要你批准：{clean_tool}" if clean_tool else "需要你批准"
    if kind == "plan_review":
        return "需要你审阅计划"
    return "需要你回答"


class PetModel:
    """按接收顺序处理事件；时间只用于展示计时与过期。"""

    def __init__(
        self,
        settings: DisplaySettings = DEFAULT_SETTINGS,
        *,
        now_ms: int = 0,
    ) -> None:
        self.settings = settings
        self._now = now_ms
        self._sessions: dict[tuple[str, str], _Session] = {}
        self._reminders: list[_Reminder] = []
        # 按结束顺序保存，独立于提醒计时和会话生命周期。
        self._recent: dict[tuple[str, str], RecentTask] = {}
        self._next_reminder_id = 0
        self._next_pending_order = 0
        self._displayed_reminder_id: int | None = None
        self._displayed_since_ms = now_ms
        self._scene = Scene(kind=SceneKind.IDLE)

    @property
    def current_scene(self) -> Scene:
        return self._scene

    def advance(self, now_ms: int) -> Scene:
        self._advance_to(now_ms)
        self._refresh_scene(now_ms)
        return self._scene

    def handle(self, event: Event, now_ms: int) -> Scene:
        self._advance_to(now_ms)

        name = event.event
        if name == "session.ended":
            self._sessions.pop((event.source, event.session_id), None)
        elif name == "session.updated":
            self._on_session_updated(event)
        elif name == "turn.started":
            self._on_turn_started(event, now_ms)
        elif name == "turn.progress":
            self._on_turn_progress(event)
        elif name == "input.waiting":
            self._on_input_waiting(event, now_ms)
        elif name == "input.resolved":
            self._on_input_resolved(event)
        elif name == "turn.finished":
            self._on_turn_finished(event, now_ms)
        elif name == "turn.failed":
            self._on_turn_failed(event, now_ms)
        elif name == "turn.interrupted":
            self._on_turn_interrupted(event)

        self._refresh_scene(now_ms)
        return self._scene

    def next_deadline_ms(self) -> int | None:
        deadlines = [
            pending.visible_at
            for session in self._sessions.values()
            for pending in session.pending.values()
            if pending.visible_at > self._now
        ]
        reminder = self._reminder(self._displayed_reminder_id)
        if reminder is not None:
            deadlines.append(self._now + max(0, self._ttl_ms(reminder.kind) - reminder.displayed_ms))
        return min(deadlines, default=None)

    # -- 状态变化 ---------------------------------------------------------

    def _ensure_session(self, event: Event) -> _Session:
        key = (event.source, event.session_id)
        session = self._sessions.get(key)
        if session is None:
            session = _Session(
                source=event.source,
                session_id=event.session_id,
                title=plain_text(event.session_id[:8]) or event.session_id[:8],
            )
            self._sessions[key] = session
        self._update_identity(session, event)
        return session

    def _update_identity(self, session: _Session, event: Event) -> None:
        if event.cwd:
            short = _cwd_short(event.cwd)
            if short:
                session.cwd_short = short
        if event.title:
            title = plain_text(event.title)
            if title:
                session.title = title
                session.title_is_explicit = True
        if not session.title_is_explicit:
            if session.cwd_short:
                session.title = session.cwd_short
            elif not session.title:
                session.title = plain_text(session.session_id[:8]) or session.session_id[:8]

    def _on_session_updated(self, event: Event) -> None:
        session = self._session(event)
        if session is None:
            return
        self._update_identity(session, event)
        key = (event.source, event.session_id)
        if key in self._recent:
            self._recent[key] = RecentTask(session.title, self._recent[key].result)
        for reminder in self._reminders:
            if reminder.source == event.source and reminder.session_id == event.session_id:
                reminder.title = session.title

    def _on_turn_started(self, event: Event, now_ms: int) -> None:
        assert event.turn_id is not None
        key = (event.source, event.session_id)
        previous = self._sessions.get(key)
        if previous is not None and previous.turn_id == event.turn_id:
            # 同一轮的重发不重开状态，也不清掉这轮已经出现的等待。
            self._update_identity(previous, event)
            return

        session = self._ensure_session(event)
        self._recent.pop(key, None)
        session.turn_id = event.turn_id
        session.working = True
        session.pending.clear()
        session.terminal_result = None
        self._reminders = [
            reminder
            for reminder in self._reminders
            if not (
                reminder.source == event.source
                and reminder.session_id == event.session_id
            )
        ]
        if self._reminder(self._displayed_reminder_id) is None:
            self._displayed_reminder_id = None

    def _on_turn_progress(self, event: Event) -> None:
        session = self._session(event)
        if session is None or not session.working or session.turn_id != event.turn_id:
            return
        self._update_identity(session, event)
        session.pending.clear()

    def _on_input_waiting(self, event: Event, now_ms: int) -> None:
        assert event.request_id is not None
        assert event.request_kind is not None
        key = (event.source, event.session_id)
        existing_session = self._sessions.get(key)
        if existing_session is not None and event.turn_id is not None:
            if (
                existing_session.turn_id is not None
                and existing_session.turn_id != event.turn_id
            ):
                return
            if (
                existing_session.turn_id == event.turn_id
                and not existing_session.working
            ):
                return

        session = self._ensure_session(event)
        summary = _pending_summary(event.request_kind, event.tool, event.summary)
        # PermissionRequest 也可能交给 Codex 自动审核，工具结束前无法确认是否需要人工操作。
        unconfirmed = event.source == "codex" and event.request_kind == "approval"
        if unconfirmed:
            summary = f"请查看 Codex：{plain_text(event.tool) if event.tool else '工具调用'}"
        existing = session.pending.get(event.request_id)
        if existing is not None:
            existing.approval_unconfirmed = unconfirmed
            existing.kind = event.request_kind
            existing.summary = summary
            existing.tool = event.tool
            return
        session.pending[event.request_id] = Pending(
            request_id=event.request_id,
            kind=event.request_kind,
            summary=summary,
            tool=event.tool,
            since=now_ms,
            order=self._next_pending_order,
            approval_unconfirmed=unconfirmed,
        )
        self._next_pending_order += 1

    def _on_input_resolved(self, event: Event) -> None:
        assert event.request_id is not None
        session = self._session(event)
        if session is not None:
            session.pending.pop(event.request_id, None)

    def _on_turn_finished(self, event: Event, now_ms: int) -> None:
        assert event.result is not None
        session = self._current_working_session(event)
        if session is None:
            return
        self._update_identity(session, event)
        session.pending.clear()
        session.working = False
        session.terminal_result = event.result
        if event.result in {"completed", "ended"}:
            self._recent[(event.source, event.session_id)] = RecentTask(session.title, event.result)
            if len(self._recent) > 3:
                del self._recent[next(iter(self._recent))]
        self._add_reminder(
            kind=SceneKind.DONE,
            session=session,
            summary=plain_text(event.summary) if event.summary else "",
            result=event.result,
            error_code=None,
            created_at=now_ms,
        )

    def _on_turn_failed(self, event: Event, now_ms: int) -> None:
        session = self._current_working_session(event)
        if session is None:
            return
        self._update_identity(session, event)
        session.pending.clear()
        session.working = False
        session.terminal_result = "failed"
        self._add_reminder(
            kind=SceneKind.FAILED,
            session=session,
            summary=plain_text(event.summary) if event.summary else "",
            result=None,
            error_code=plain_text(event.error_code) if event.error_code else None,
            created_at=now_ms,
        )

    def _on_turn_interrupted(self, event: Event) -> None:
        session = self._current_working_session(event)
        if session is None:
            return
        self._update_identity(session, event)
        session.pending.clear()
        session.working = False
        session.terminal_result = None

    def _add_reminder(
        self,
        *,
        kind: Literal[SceneKind.DONE, SceneKind.FAILED],
        session: _Session,
        summary: str,
        result: str | None,
        error_code: str | None,
        created_at: int,
    ) -> None:
        self._next_reminder_id += 1
        self._reminders.append(
            _Reminder(
                reminder_id=self._next_reminder_id,
                kind=kind,
                source=session.source,
                session_id=session.session_id,
                title=session.title,
                summary=summary,
                result=result,
                error_code=error_code,
                created_at=created_at,
            )
        )

    def _session(self, event: Event) -> _Session | None:
        return self._sessions.get((event.source, event.session_id))

    def _current_working_session(self, event: Event) -> _Session | None:
        session = self._session(event)
        if session is None or not session.working or session.turn_id != event.turn_id:
            return None
        return session

    # -- 展示计时与过期 ---------------------------------------------------

    def _advance_to(self, now_ms: int) -> None:
        if now_ms < self._now:
            now_ms = self._now
        elapsed = now_ms - self._displayed_since_ms
        reminder = self._reminder(self._displayed_reminder_id)
        if reminder is not None and elapsed > 0:
            reminder.displayed_ms += elapsed
        self._now = now_ms
        self._displayed_since_ms = now_ms
        self._prune_reminders()

    def _prune_reminders(self) -> None:
        kept: list[_Reminder] = []
        for reminder in self._reminders:
            if reminder.displayed_ms >= self._ttl_ms(reminder.kind):
                continue
            never_shown = (
                reminder.displayed_ms == 0
                and reminder.reminder_id != self._displayed_reminder_id
            )
            if (
                never_shown
                and self._now - reminder.created_at >= self.settings.queued_stale_ms
            ):
                continue
            kept.append(reminder)
        self._reminders = kept
        if self._reminder(self._displayed_reminder_id) is None:
            self._displayed_reminder_id = None

    def _ttl_ms(self, kind: Literal[SceneKind.DONE, SceneKind.FAILED]) -> int:
        if kind == SceneKind.FAILED:
            return self.settings.failed_ttl_ms
        return self.settings.done_ttl_ms

    def _reminder(self, reminder_id: int | None) -> _Reminder | None:
        if reminder_id is None:
            return None
        for reminder in self._reminders:
            if reminder.reminder_id == reminder_id:
                return reminder
        return None

    def _refresh_scene(self, now_ms: int) -> None:
        self._now = max(self._now, now_ms)
        scene, shown_reminder_id = self._select_scene()
        if shown_reminder_id != self._displayed_reminder_id:
            self._displayed_reminder_id = shown_reminder_id
            self._displayed_since_ms = self._now
        self._scene = scene

    def _select_scene(self) -> tuple[Scene, int | None]:
        pending_entries: list[tuple[_Session, Pending]] = [
            (session, pending)
            for session in self._sessions.values()
            for pending in session.pending.values()
            if pending.visible_at <= self._now
        ]
        if pending_entries:
            session, pending = min(
                pending_entries, key=lambda item: (item[1].since, item[1].order)
            )
            return (
                Scene(
                    kind=SceneKind.WAITING,
                    source=session.source,
                    title=session.title,
                    summary=pending.summary,
                    approval_unconfirmed=pending.approval_unconfirmed,
                    more_count=len(pending_entries) - 1,
                ),
                None,
            )

        for kind in (SceneKind.FAILED, SceneKind.DONE):
            candidates = [
                reminder for reminder in self._reminders if reminder.kind == kind
            ]
            if candidates:
                reminder = min(
                    candidates, key=lambda item: (item.created_at, item.reminder_id)
                )
                return (
                    Scene(
                        kind=kind,
                        source=reminder.source,
                        title=reminder.title,
                        summary=reminder.summary,
                        result=reminder.result,
                        error_code=reminder.error_code,
                        working_count=0,
                        more_count=0,
                    ),
                    reminder.reminder_id,
                )

        working_sessions = [
            session for session in self._sessions.values() if session.working
        ]
        if working_sessions:
            count = len(working_sessions)
            titles = tuple(session.title for session in working_sessions)
            if count == 1:
                session = working_sessions[0]
                return (
                    Scene(
                        kind=SceneKind.WORKING,
                        source=session.source,
                        title=session.title,
                        working_count=1,
                        working_titles=titles,
                    ),
                    None,
                )
            sources = {session.source for session in working_sessions}
            return (
                Scene(
                    kind=SceneKind.WORKING,
                    source=next(iter(sources)) if len(sources) == 1 else None,
                    title=f"{count} 个任务进行中",
                    working_count=count,
                    working_titles=titles if count <= 3 else (),
                ),
                None,
            )

        return Scene(kind=SceneKind.IDLE, recent_tasks=tuple(reversed(self._recent.values()))), None
