"""锁屏/主屏休眠状态读取：组合规则与当前 macOS 会话实测。"""

from __future__ import annotations

import pytest

from pet import screen_state


@pytest.mark.parametrize(
    ("locked", "asleep", "expected"),
    [
        (False, False, True),
        (True, False, False),
        (False, True, False),
        (True, True, False),
    ],
)
def test_screen_is_usable_requires_unlocked_and_awake(monkeypatch, locked, asleep, expected) -> None:
    monkeypatch.setattr(screen_state, "_session_is_locked", lambda: locked)
    monkeypatch.setattr(screen_state, "_main_display_is_asleep", lambda: asleep)
    assert screen_state.screen_is_usable() is expected


def test_screen_state_can_read_current_session() -> None:
    assert isinstance(screen_state.screen_is_usable(), bool)
