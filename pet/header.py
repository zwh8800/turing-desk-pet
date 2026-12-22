"""顶栏现实信息：日期、星期、本地时间与天气摘要。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from .weather import Weather

WEEKDAYS = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")


@dataclass(frozen=True, slots=True)
class HeaderInfo:
    date_text: str
    time_text: str
    weather_text: str
    weather_kind: str = "unknown"


def local_now() -> datetime:
    return datetime.now().astimezone()


def build_header(now: datetime, weather: Weather | None = None, *, weather_enabled: bool = True) -> HeaderInfo:
    """把本地时刻和可选天气转成顶栏短文本；没有缓存时明确显示暂缺。"""

    date_text = f"{now.month}月{now.day}日 {WEEKDAYS[now.weekday()]}"
    time_text = f"{now.hour:02d}:{now.minute:02d}"
    if not weather_enabled:
        return HeaderInfo(date_text, time_text, "", "unknown")
    if weather is None:
        return HeaderInfo(date_text, time_text, "天气 --", "unknown")
    return HeaderInfo(date_text, time_text, weather.display_text, weather.kind)
