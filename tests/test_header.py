"""顶栏现实信息与多种天气图标的离线渲染。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from pet.header import WEEKDAYS, HeaderInfo, build_header
from pet.model import Scene, SceneKind
from pet.render import render
from pet.weather import WEATHER_KINDS, Weather

SHANGHAI = timezone(timedelta(hours=8))
NOW = datetime(2026, 12, 21, 1, 5, 44, tzinfo=SHANGHAI)


def test_build_header_formats_chinese_date_weekday_and_time() -> None:
    assert WEEKDAYS == ("周一", "周二", "周三", "周四", "周五", "周六", "周日")
    assert build_header(NOW) == HeaderInfo("12月21日 周一", "01:05", "天气 --", "unknown")
    sunday = datetime(2026, 12, 27, 23, 59, tzinfo=SHANGHAI)
    assert build_header(sunday).date_text == "12月27日 周日"
    assert build_header(sunday).time_text == "23:59"


def test_build_header_uses_weather_display_fields() -> None:
    weather = Weather("北京", "多云", "partly", 8, 0)
    header = build_header(NOW, weather)
    assert header == HeaderInfo("12月21日 周一", "01:05", "多云 8°", "partly")


def test_header_changes_topbar_without_moving_pet_or_card() -> None:
    scene = Scene(
        kind=SceneKind.WORKING,
        source="dsh",
        title="检查顶栏",
        summary="现实时间与天气显示在中间。",
        working_count=1,
    )
    no_header = render(scene)
    with_header = render(scene, header=build_header(NOW, Weather("北京", "晴", "clear", -7, 0)))
    assert no_header.tobytes() != with_header.tobytes()
    # 顶栏以下（桌宠、卡片）保持原布局。
    assert no_header.crop((0, 48, 480, 320)).tobytes() == with_header.crop((0, 48, 480, 320)).tobytes()


def test_weather_icons_are_visually_distinct_when_rendered() -> None:
    rendered = {}
    for kind in WEATHER_KINDS:
        header = HeaderInfo("12月21日 周一", "01:05", "示例 8°", kind)
        rendered[kind] = render(Scene(kind=SceneKind.IDLE), header=header).crop((0, 0, 480, 48)).tobytes()
    # unknown 与 cloudy 复用了同一朵云，其余图标应彼此不同。
    assert len(set(rendered.values())) >= len(WEATHER_KINDS) - 1


def test_unknown_and_extra_long_header_still_fit() -> None:
    header = HeaderInfo("12月21日 周一", "01:05", "特大暴雨伴有雷暴大风冰雹", "thunder")
    image = render(Scene(kind=SceneKind.WORKING, source="dsh", title="天气", working_count=1), header=header)
    assert image.size == (480, 320)
    assert image.mode == "RGB"
