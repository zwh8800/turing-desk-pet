"""事件状态机：身份、优先级、TTL、排队与乱序事件。"""

from __future__ import annotations

from pet.config import DisplaySettings
from pet.model import PetModel, RecentTask, Scene, SceneKind
from tests.helpers import ev

T0 = 1_000


def make_model() -> PetModel:
    return PetModel(
        DisplaySettings(done_ttl_ms=20_000, failed_ttl_ms=30_000, queued_stale_ms=600_000),
        now_ms=T0,
    )


def start(model: PetModel, *, source: str = "dsh", sid: str = "session-1", tid: str = "turn-1", at: int = T0, **fields) -> Scene:
    return model.handle(ev("turn.started", source=source, sid=sid, tid=tid, at=at, **fields), at)


def finish(model: PetModel, *, source: str = "dsh", sid: str = "session-1", tid: str = "turn-1", at: int, **fields) -> Scene:
    return model.handle(ev("turn.finished", source=source, sid=sid, tid=tid, at=at, **fields), at)


def waiting(model: PetModel, *, sid: str = "session-1", tid: str = "turn-1", at: int, request_id: str = "req-1", **fields) -> Scene:
    return model.handle(ev("input.waiting", sid=sid, tid=tid, at=at, request_id=request_id, **fields), at)


def test_idle_is_default() -> None:
    model = make_model()
    scene = model.current_scene
    assert scene == Scene(kind=SceneKind.IDLE)
    assert model.next_deadline_ms() is None


def test_start_progress_identity_fallback_and_explicit_title() -> None:
    model = make_model()
    scene = start(model, cwd="/Users/me/projects/demo")
    assert scene.kind is SceneKind.WORKING
    assert scene.source == "dsh"
    assert scene.title == "demo"
    assert scene.working_count == 1

    scene = model.handle(ev("turn.progress", cwd="/Users/me/projects/demo/src", at=T0 + 10), T0 + 10)
    assert scene.title == "src"

    scene = model.handle(ev("turn.progress", title="修复构建", cwd="/other/place", at=T0 + 20), T0 + 20)
    assert scene.title == "修复构建"
    scene = model.handle(ev("turn.progress", cwd="/another/place", at=T0 + 30), T0 + 30)
    assert scene.title == "修复构建"

    # 会话级标题一旦显式给出就保持；新的一轮没带标题也不会退回目录名。
    scene = start(model, tid="turn-2", at=T0 + 40, cwd="/Users/me/projects/new-one")
    assert scene.title == "修复构建"


def test_title_falls_back_to_short_session_id() -> None:
    model = make_model()
    scene = start(model, sid="session-1234567890")
    assert scene.title == "session-"
    assert len(scene.title) == 8


def test_session_updated_retitles_working_session_only() -> None:
    model = make_model()
    scene = start(model, cwd="/Users/me/projects/demo")
    assert scene.title == "demo"

    scene = model.handle(ev("session.updated", title="修复登录", at=T0 + 10), T0 + 10)
    assert scene.kind is SceneKind.WORKING
    assert scene.title == "修复登录"

    # 后续轮次事件没带标题，也保持已经更新的显式标题。
    scene = start(model, tid="turn-2", at=T0 + 20, cwd="/Users/me/projects/other")
    assert scene.kind is SceneKind.WORKING
    assert scene.title == "修复登录"

    scene = model.handle(ev("session.updated", sid="ghost", title="幽灵", at=T0 + 30), T0 + 30)
    assert scene.kind is SceneKind.WORKING
    assert scene.title == "修复登录"


def test_session_updated_retitles_waiting_without_changing_pending() -> None:
    model = make_model()
    start(model, at=T0)
    assert waiting(model, at=T0 + 10).kind is SceneKind.WAITING

    scene = model.handle(ev("session.updated", title="等一下", at=T0 + 20), T0 + 20)
    assert scene.kind is SceneKind.WAITING
    assert scene.title == "等一下"

    resolved = model.handle(ev("input.resolved", at=T0 + 30, request_id="req-1"), T0 + 30)
    assert resolved.kind is SceneKind.WORKING
    assert resolved.title == "等一下"


def test_session_updated_retitles_displayed_and_queued_done_reminders() -> None:
    model = make_model()
    start(model, sid="a", at=T0)
    assert finish(model, sid="a", at=T0 + 100).title == "a"
    start(model, sid="b", at=T0 + 200)
    finish(model, sid="b", at=T0 + 300)

    scene = model.handle(ev("session.updated", sid="a", title="完成 A", at=T0 + 400), T0 + 400)
    assert scene.kind is SceneKind.DONE
    assert scene.title == "完成 A"

    scene = model.handle(ev("session.updated", sid="b", title="排队 B", at=T0 + 500), T0 + 500)
    assert scene.title == "完成 A"
    scene = model.advance(T0 + 100 + 20_000)
    assert scene.kind is SceneKind.DONE
    assert scene.title == "排队 B"


def test_progress_for_unknown_or_other_turn_is_ignored() -> None:
    model = make_model()
    scene = model.handle(ev("turn.progress", sid="ghost", tid="turn-1", title="幽灵", at=T0), T0)
    assert scene.kind is SceneKind.IDLE

    start(model, cwd="/work/one")
    before = model.current_scene
    model.handle(ev("turn.progress", tid="turn-0", title="旧轮", cwd="/wrong", at=T0 + 10), T0 + 10)
    model.handle(ev("turn.progress", tid="turn-2", title="未来轮", cwd="/wrong", at=T0 + 20), T0 + 20)
    assert model.advance(T0 + 30) == before
    scene = model.handle(ev("turn.progress", tid="turn-1", cwd="/work/two", at=T0 + 40), T0 + 40)
    assert scene.title == "two"


def test_done_reminder_ttl_and_deadline() -> None:
    model = make_model()
    start(model, at=T0)
    done_at = T0 + 1_000
    scene = finish(model, at=done_at, summary="已生成报告")
    assert scene.kind is SceneKind.DONE
    assert scene.result == "completed"
    assert scene.title == "session-"
    assert scene.summary == "已生成报告"
    assert scene.working_count == 0
    assert model.next_deadline_ms() == done_at + 20_000

    assert model.advance(done_at + 19_999).kind is SceneKind.DONE
    assert model.advance(done_at + 20_000).kind is SceneKind.IDLE
    assert model.next_deadline_ms() is None


def test_failed_has_priority_and_preempts_done_then_done_resumes() -> None:
    model = make_model()
    start(model, sid="a", at=T0)
    assert finish(model, sid="a", at=T0 + 1_000).kind is SceneKind.DONE

    start(model, sid="b", at=T0 + 2_000)
    failed = model.handle(
        ev("turn.failed", sid="b", tid="turn-1", at=T0 + 3_000, summary="模型额度用尽", error_code="rate_limit"),
        T0 + 3_000,
    )
    assert failed.kind is SceneKind.FAILED
    assert failed.error_code == "rate_limit"
    assert failed.summary == "模型额度用尽"
    assert failed.title == "b"
    assert model.next_deadline_ms() == T0 + 3_000 + 30_000

    # a 的完成提醒在被抢占前已展示 2 秒；b 的失败提醒先展示完整 30 秒。
    assert model.advance(T0 + 32_999).kind is SceneKind.FAILED
    resumed = model.advance(T0 + 33_000)
    assert resumed.kind is SceneKind.DONE
    assert resumed.summary == ""  # 这是 a 的完成提醒
    assert resumed.title == "a"
    assert model.next_deadline_ms() == T0 + 33_000 + 18_000
    assert model.advance(T0 + 50_999).kind is SceneKind.DONE
    assert model.advance(T0 + 51_000).kind is SceneKind.IDLE


def test_same_kind_reminders_are_fifo() -> None:
    model = make_model()
    start(model, sid="wait", tid="turn-w", at=T0)
    waiting(model, sid="wait", tid="turn-w", at=T0, request_kind="question")
    start(model, sid="a", at=T0 + 100)
    finish(model, sid="a", at=T0 + 100, summary="先完成")
    start(model, sid="b", at=T0 + 200)
    finish(model, sid="b", at=T0 + 200, summary="后完成")
    scene = model.handle(ev("input.resolved", sid="wait", tid="turn-w", request_id="req-1", at=T0 + 300), T0 + 300)
    assert scene.kind is SceneKind.DONE
    assert scene.summary == "先完成"
    assert model.advance(T0 + 20_299).summary == "先完成"
    assert model.advance(T0 + 20_300).summary == "后完成"
    assert model.advance(T0 + 40_300).kind is SceneKind.WORKING
    assert model.advance(T0 + 40_300).title == "wait"
    model.handle(ev("session.ended", sid="wait", at=T0 + 40_300), T0 + 40_300)
    assert model.current_scene.kind is SceneKind.IDLE


def test_duplicate_terminal_and_wrong_turn_are_ignored() -> None:
    model = make_model()
    start(model, at=T0)
    finish(model, tid="turn-0", at=T0 + 100, summary="错误轮次")
    assert model.current_scene.kind is SceneKind.WORKING

    done = finish(model, at=T0 + 200, summary="完成一次")
    assert done.kind is SceneKind.DONE
    model.handle(ev("turn.finished", tid="turn-1", at=T0 + 300, result="blocked", summary="重复完成"), T0 + 300)
    model.handle(ev("turn.failed", tid="turn-1", at=T0 + 400, summary="重复失败"), T0 + 400)
    scene = model.advance(T0 + 500)
    assert scene.kind is SceneKind.DONE
    assert scene.summary == "完成一次"
    assert model.advance(T0 + 20_200).kind is SceneKind.IDLE


def test_duplicate_started_for_same_turn_keeps_working_and_pending() -> None:
    model = make_model()
    start(model, at=T0, cwd="/work/one")
    waiting(model, at=T0 + 100)
    scene = start(model, at=T0 + 200, cwd="/work/two")
    assert scene.kind is SceneKind.WAITING
    assert scene.summary == "需要你批准"
    assert scene.title == "two"


def test_new_turn_clears_old_reminder_and_discards_old_turn_completion() -> None:
    model = make_model()
    start(model, tid="turn-1", at=T0)
    finish(model, tid="turn-1", at=T0 + 100)
    assert model.current_scene.kind is SceneKind.DONE
    scene = start(model, tid="turn-2", at=T0 + 200)
    assert scene.kind is SceneKind.WORKING
    assert model.advance(T0 + 200 + 60_000).kind is SceneKind.WORKING

    model.handle(ev("turn.finished", tid="turn-1", at=T0 + 60_300, result="completed"), T0 + 60_300)
    assert model.current_scene.kind is SceneKind.WORKING


def test_interrupt_creates_no_reminder_and_clears_pending() -> None:
    model = make_model()
    start(model, at=T0)
    waiting(model, at=T0 + 100)
    scene = model.handle(ev("turn.interrupted", at=T0 + 200), T0 + 200)
    assert scene.kind is SceneKind.IDLE
    assert model.next_deadline_ms() is None
    assert model.advance(T0 + 600_000).kind is SceneKind.IDLE

    start(model, tid="turn-2", at=T0 + 600_000)
    assert finish(model, tid="turn-2", at=T0 + 600_100).kind is SceneKind.DONE
    scene = model.handle(ev("turn.interrupted", tid="turn-2", at=T0 + 600_200), T0 + 600_200)
    assert scene.kind is SceneKind.DONE  # 已结束的轮次不再被 interrupt 改写


def test_waiting_preempts_done_and_timer_pauses_then_resumes() -> None:
    model = make_model()
    start(model, sid="a", at=T0)
    finish(model, sid="a", at=T0 + 1_000)

    # 已展示 5 秒。
    assert model.advance(T0 + 6_000).kind is SceneKind.DONE

    start(model, sid="b", at=T0 + 6_100)
    scene = waiting(model, sid="b", at=T0 + 6_100, request_kind="question")
    assert scene.kind is SceneKind.WAITING
    assert scene.source == "dsh"
    assert scene.summary == "需要你回答"
    assert model.next_deadline_ms() is None

    # 等待 13 秒：完成提醒的计时不应流逝。
    assert model.advance(T0 + 19_100).kind is SceneKind.WAITING

    scene = model.handle(ev("input.resolved", sid="b", request_id="req-1", at=T0 + 19_100), T0 + 19_100)
    assert scene.kind is SceneKind.DONE
    assert scene.title == "a"
    # finish 后到等待到来前一共展示了 5.1 秒（含 100ms 的推进）。
    assert model.next_deadline_ms() == T0 + 19_100 + 14_900
    assert model.advance(T0 + 33_999).kind is SceneKind.DONE
    assert model.advance(T0 + 34_000).kind is SceneKind.WORKING
    assert model.advance(T0 + 34_000).title == "b"
    model.handle(ev("session.ended", sid="b", at=T0 + 34_000), T0 + 34_000)
    assert model.current_scene.kind is SceneKind.IDLE


def test_multiple_waits_order_more_count_dedup_and_default_summaries() -> None:
    model = make_model()
    start(model, sid="a", at=T0)
    start(model, sid="b", at=T0 + 10)

    scene = waiting(model, sid="a", at=T0 + 100, request_id="req-a", tool="bash")
    assert scene.summary == "需要你批准：bash"
    assert scene.more_count == 0

    scene = waiting(model, sid="b", at=T0 + 200, request_id="req-b", request_kind="question", summary="要部署吗？")
    assert scene.summary == "需要你批准：bash"
    assert scene.more_count == 1

    # 更早的请求在新请求到来后再次更新：保留原排队位置，只更新摘要。
    scene = waiting(model, sid="a", at=T0 + 300, request_id="req-a", tool="edit_file", summary="允许修改文件吗？")
    assert scene.summary == "允许修改文件吗？"
    assert scene.more_count == 1

    scene = waiting(model, sid="b", at=T0 + 400, request_id="req-b", request_kind="plan_review", summary="")
    # b 的等待更新了，但最早排队的是 a。
    assert scene.summary == "允许修改文件吗？"
    assert scene.more_count == 1

    scene = model.handle(ev("input.resolved", sid="a", request_id="req-a", at=T0 + 500), T0 + 500)
    assert scene.summary == "需要你审阅计划"
    assert scene.more_count == 0

    scene = model.handle(ev("input.resolved", sid="b", request_id="req-b", at=T0 + 600), T0 + 600)
    assert scene.kind is SceneKind.WORKING
    assert scene.working_count == 2
    assert scene.title == "2 个任务进行中"
    assert scene.source == "dsh"


def test_unknown_resolution_is_noop_and_other_turn_waiting_ignored() -> None:
    model = make_model()
    start(model, at=T0)
    waiting(model, at=T0 + 100, request_id="req-1")
    scene = model.handle(ev("input.resolved", request_id="req-unknown", at=T0 + 200), T0 + 200)
    assert scene.kind is SceneKind.WAITING
    assert scene.summary == "需要你批准"

    model.handle(ev("input.waiting", tid="turn-other", request_id="req-2", at=T0 + 300), T0 + 300)
    assert model.current_scene.summary == "需要你批准"

    # 本轮已结束之后到达的等待不算数。
    finish(model, at=T0 + 400)
    assert model.current_scene.kind is SceneKind.DONE
    model.handle(ev("input.waiting", tid="turn-1", request_id="req-3", at=T0 + 500), T0 + 500)
    assert model.current_scene.kind is SceneKind.DONE


def test_session_ended_clears_waiting_and_working() -> None:
    model = make_model()
    start(model, sid="a", at=T0)
    waiting(model, sid="a", at=T0 + 100)
    start(model, sid="b", at=T0 + 200)
    finish(model, sid="b", at=T0 + 300, summary="后台任务完成")
    assert model.current_scene.kind is SceneKind.WAITING

    scene = model.handle(ev("session.ended", sid="a", at=T0 + 400), T0 + 400)
    assert scene.kind is SceneKind.DONE
    assert scene.summary == "后台任务完成"

    model.handle(ev("session.ended", sid="b", at=T0 + 500), T0 + 500)
    # 结束会话只移除活跃状态，不丢弃已经排队的完成提醒。
    scene = model.advance(T0 + 600)
    assert scene.kind is SceneKind.DONE
    assert model.advance(T0 + 20_400).kind is SceneKind.IDLE


def test_never_shown_reminder_discarded_after_ten_minutes() -> None:
    model = make_model()
    start(model, sid="wait", tid="turn-w", at=T0)
    waiting(model, sid="wait", tid="turn-w", at=T0, request_kind="question")

    start(model, sid="a", at=T0 + 100)
    finish(model, sid="a", at=T0 + 100, summary="被挡住的完成")
    assert model.advance(T0 + 100 + 599_999).kind is SceneKind.WAITING

    scene = model.handle(
        ev("input.resolved", sid="wait", tid="turn-w", request_id="req-1", at=T0 + 100 + 600_000),
        T0 + 100 + 600_000,
    )
    assert scene.kind is SceneKind.WORKING  # 完成提醒从未轮到，已过 10 分钟被丢弃
    assert scene.title == "wait"
    assert model.advance(T0 + 100 + 600_001).kind is SceneKind.WORKING


def test_partially_shown_reminder_is_not_stale_and_keeps_remaining_time() -> None:
    model = make_model()
    start(model, sid="a", at=T0)
    finish(model, sid="a", at=T0 + 1_000)
    # 展示 0.1 秒后被等待抢占。
    assert model.advance(T0 + 1_100).kind is SceneKind.DONE
    start(model, sid="b", at=T0 + 1_100)
    waiting(model, sid="b", at=T0 + 1_100, request_kind="question")

    long_wait = T0 + 1_100 + 900_000
    assert model.advance(long_wait).kind is SceneKind.WAITING
    scene = model.handle(ev("input.resolved", sid="b", request_id="req-1", at=long_wait), long_wait)
    assert scene.kind is SceneKind.DONE
    assert model.next_deadline_ms() == long_wait + 19_900
    assert model.advance(long_wait + 19_899).kind is SceneKind.DONE
    assert model.advance(long_wait + 19_900).kind is SceneKind.WORKING
    assert model.advance(long_wait + 19_900).title == "b"
    model.handle(ev("session.ended", sid="b", at=long_wait + 19_900), long_wait + 19_900)
    assert model.current_scene.kind is SceneKind.IDLE


def test_clock_rolls_back_is_clamped() -> None:
    model = make_model()
    start(model, at=2_000)
    finish(model, at=3_000)
    assert model.advance(2_500).kind is SceneKind.DONE
    assert model.next_deadline_ms() == 3_000 + 20_000
    assert model.advance(22_999).kind is SceneKind.DONE
    assert model.advance(23_000).kind is SceneKind.IDLE


def test_mixed_sources_working_summary() -> None:
    model = make_model()
    start(model, source="dsh", sid="d", title="DSH 任务", at=T0)
    scene = start(model, source="codex", sid="c", title="Codex 任务", at=T0 + 10)
    assert scene.kind is SceneKind.WORKING
    assert scene.source is None
    assert scene.title == "2 个任务进行中"
    assert scene.working_count == 2
    assert scene.working_titles == ("DSH 任务", "Codex 任务")

    model.handle(ev("turn.finished", source="codex", sid="c", tid="turn-1", at=T0 + 20, result="completed"), T0 + 20)
    scene = model.advance(T0 + 30)
    assert scene.kind is SceneKind.DONE
    assert scene.source == "codex"
    assert scene.title == "Codex 任务"
    # 完成提醒优先于仍在工作的 DSH 会话。
    assert model.advance(T0 + 20_020).kind is SceneKind.WORKING
    assert model.current_scene.source == "dsh"
    assert model.current_scene.title == "DSH 任务"


def test_two_to_three_working_sessions_keep_titles_and_more_fall_back_to_summary() -> None:
    model = make_model()
    started = start(model, sid="one", title="修复登录", at=T0)
    assert started.title == "修复登录"
    assert started.working_titles == ("修复登录",)

    scene = start(model, sid="two", title="补全测试", at=T0 + 10)
    assert scene.working_count == 2
    assert scene.title == "2 个任务进行中"
    assert scene.working_titles == ("修复登录", "补全测试")

    scene = start(model, sid="three", title="更新文档", at=T0 + 20)
    assert scene.working_count == 3
    assert scene.title == "3 个任务进行中"
    assert scene.working_titles == ("修复登录", "补全测试", "更新文档")

    scene = start(model, sid="four", title="第四个任务", at=T0 + 30)
    assert scene.working_count == 4
    assert scene.title == "4 个任务进行中"
    assert scene.working_titles == ()

    scene = model.handle(ev("session.ended", sid="four", at=T0 + 40), T0 + 40)
    assert scene.kind is SceneKind.WORKING
    assert scene.title == "3 个任务进行中"
    assert scene.working_titles == ("修复登录", "补全测试", "更新文档")

    scene = model.handle(
        ev("turn.progress", sid="one", tid="turn-1", title="修复登录并补回归", at=T0 + 50),
        T0 + 50,
    )
    assert scene.working_titles == ("修复登录并补回归", "补全测试", "更新文档")

    scene = model.handle(ev("session.ended", sid="two", at=T0 + 60), T0 + 60)
    assert scene.title == "2 个任务进行中"
    assert scene.working_titles == ("修复登录并补回归", "更新文档")


def test_waiting_without_turn_id_on_existing_working_session() -> None:
    model = make_model()
    start(model, sid="codex-1", at=T0)
    scene = model.handle(
        ev("input.waiting", sid="codex-1", tid=None, request_id="r1", request_kind="approval", tool="shell", at=T0 + 50),
        T0 + 50,
    )
    assert scene.kind is SceneKind.WAITING
    assert scene.summary == "需要你批准：shell"
    scene = model.handle(ev("input.resolved", sid="codex-1", tid=None, request_id="r1", at=T0 + 60), T0 + 60)
    assert scene.kind is SceneKind.WORKING
    assert scene.title == "codex-1"


def test_idle_keeps_three_recent_tasks_after_reminders_and_sessions_end() -> None:
    model = make_model()
    for sid in "abcd":
        start(model, sid=sid, title=sid)
        finish(model, sid=sid, at=T0)
        model.handle(ev("session.ended", sid=sid), T0)
    assert not model.current_scene.recent_tasks
    for i in range(1, 5):
        scene = model.advance(T0 + i * 20_000)
    assert scene.kind is SceneKind.IDLE
    assert [task.title for task in scene.recent_tasks] == list("dcb")


def test_recent_tasks_follow_title_and_latest_turn_per_source() -> None:
    model = make_model()
    start(model, title="目录")
    finish(model, at=T0)
    model.handle(ev("session.updated", title="更新文档"), T0)
    start(model, source="codex", title="检查构建")
    finish(model, source="codex", at=T0, result="ended")
    model.advance(T0 + 20_000)
    assert model.advance(T0 + 40_000).recent_tasks == (
        RecentTask("检查构建", "ended"), RecentTask("更新文档", "completed"),
    )
    start(model, tid="next", at=T0 + 41_000)
    finish(model, tid="next", at=T0 + 41_000, result="blocked")
    assert model.advance(T0 + 61_000).recent_tasks == (RecentTask("检查构建", "ended"),)


def test_codex_auto_approval_clears_before_display() -> None:
    model = make_model()
    start(model, source="codex")
    assert waiting(model, source="codex", at=T0).kind is SceneKind.WORKING
    assert model.next_deadline_ms() == T0 + 10_000
    model.handle(ev("turn.progress", source="codex", at=T0 + 9000), T0 + 9000)
    assert model.next_deadline_ms() is None
    assert model.advance(T0 + 15_000).kind is SceneKind.WORKING


def test_codex_approval_delayed_and_excluded_from_wait_count() -> None:
    model = make_model()
    start(model, source="codex")
    waiting(model, source="codex", at=T0, tool="Bash")
    assert model.advance(T0 + 9999).kind is SceneKind.WORKING
    scene = waiting(model, at=T0 + 9999)
    assert scene.source == "dsh" and scene.more_count == 0
    scene = model.advance(T0 + 10_000)
    assert scene.kind is SceneKind.WAITING and scene.approval_unconfirmed
    assert scene.summary == "请查看 Codex：Bash" and scene.more_count == 1
