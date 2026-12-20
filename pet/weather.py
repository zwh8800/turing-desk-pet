"""现实天气：ipip.net 公网归属地 → Open-Meteo 当前天气，本地缓存展示字段。"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
import tempfile
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable, Sequence
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from .config import (
    WEATHER_FETCH_TIMEOUT_SECONDS,
    WEATHER_MAX_AGE_SECONDS,
    WEATHER_REFRESH_SECONDS,
    default_weather_path,
)

IPIP_URL = "https://myip.ipip.net/"
GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search"
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
WEATHER_CACHE_VERSION = 1
WEATHER_KINDS = frozenset({"clear", "partly", "cloudy", "rain", "snow", "fog", "thunder", "unknown"})

# WMO 天气码 → 屏幕上的短文案与图标类别。未知码保留“未知”，不让旧缓存失效。
_WMO_CODES: dict[int, tuple[str, str]] = {
    0: ("晴", "clear"),
    1: ("少云", "partly"),
    2: ("多云", "partly"),
    3: ("阴", "cloudy"),
    45: ("雾", "fog"),
    48: ("雾凇", "fog"),
    51: ("毛毛雨", "rain"),
    53: ("毛毛雨", "rain"),
    55: ("毛毛雨", "rain"),
    56: ("冻雨", "rain"),
    57: ("冻雨", "rain"),
    61: ("小雨", "rain"),
    63: ("中雨", "rain"),
    65: ("大雨", "rain"),
    66: ("冻雨", "rain"),
    67: ("冻雨", "rain"),
    71: ("小雪", "snow"),
    73: ("中雪", "snow"),
    75: ("大雪", "snow"),
    77: ("雪粒", "snow"),
    80: ("阵雨", "rain"),
    81: ("阵雨", "rain"),
    82: ("强阵雨", "rain"),
    85: ("阵雪", "snow"),
    86: ("阵雪", "snow"),
    95: ("雷雨", "thunder"),
    96: ("雷阵雨", "thunder"),
    99: ("雷阵雨", "thunder"),
}


class WeatherError(RuntimeError):
    """天气更新失败；只影响这一轮网络请求，不影响 daemon 或宿主。"""


@dataclass(frozen=True, slots=True)
class Weather:
    city: str
    condition: str
    kind: str
    temperature_c: int
    fetched_at: int

    @property
    def display_text(self) -> str:
        return f"{self.condition} {self.temperature_c}°"


def describe_weather(code: int) -> tuple[str, str]:
    """把 WMO weather code 转成短中文文案和天气图标类别。"""

    return _WMO_CODES.get(code, ("未知", "unknown"))


def parse_ipip_city(text: str) -> str:
    """解析 ipip.net 的纯文本响应，取城市名；不保留公网 IP、运营商等字段。"""

    match = re.search(r"来自于\s*[：:]\s*(.+)", text)
    if match is None:
        raise WeatherError("ipip.net 归属地响应格式无法识别")
    location = match.group(1).strip()
    if "局域网" in location or "内网" in location:
        raise WeatherError("ipip.net 未返回公网归属地")
    fields = location.split()
    if not fields:
        raise WeatherError("ipip.net 未返回归属地")
    # 常见格式：“中国 北京 北京 电信”/“中国 广东 深圳 电信”，倒数第二项是城市。
    return fields[-2] if len(fields) >= 3 else fields[-1]


def _get_text(url: str, timeout: float) -> str:
    request = Request(
        url,
        headers={
            "User-Agent": "TuringDeskPet/1.0",
            "Accept": "application/json, text/plain;q=0.9",
        },
    )
    try:
        with urlopen(request, timeout=timeout) as response:
            payload = response.read(64 * 1024)
            charset = response.headers.get_content_charset() or "utf-8"
            return payload.decode(charset, errors="replace")
    except (HTTPError, URLError, TimeoutError, OSError) as exc:
        raise WeatherError(f"网络请求失败：{exc}") from exc


def _get_json(url: str, timeout: float) -> dict:
    try:
        payload = json.loads(_get_text(url, timeout))
    except ValueError as exc:
        raise WeatherError("天气接口返回的不是 JSON") from exc
    if not isinstance(payload, dict):
        raise WeatherError("天气接口响应格式无法识别")
    return payload


def geocode_city(city: str, *, timeout: float = WEATHER_FETCH_TIMEOUT_SECONDS) -> tuple[str, float, float]:
    """用 Open-Meteo 地理编码把中文城市名转成经纬度，只取第一项。"""

    query = urlencode({"name": city, "count": 1, "language": "zh", "format": "json"})
    payload = _get_json(f"{GEOCODE_URL}?{query}", timeout)
    results = payload.get("results")
    if not isinstance(results, list) or not results or not isinstance(results[0], dict):
        raise WeatherError(f"找不到城市：{city}")
    first = results[0]
    try:
        latitude = float(first["latitude"])
        longitude = float(first["longitude"])
    except (KeyError, TypeError, ValueError) as exc:
        raise WeatherError("地理编码响应缺少坐标") from exc
    name = first.get("name")
    return (name if isinstance(name, str) and name else city), latitude, longitude


def fetch_weather(
    city: str | None = None,
    *,
    timeout: float = WEATHER_FETCH_TIMEOUT_SECONDS,
    clock: Callable[[], float] = time.time,
) -> Weather:
    """查询一次天气；city 省略时由 ipip.net 按公网出口自动判断城市。"""

    if city is None:
        city = parse_ipip_city(_get_text(IPIP_URL, timeout))
    else:
        city = city.strip()
        if not city:
            raise WeatherError("城市名不能为空")

    resolved_city, latitude, longitude = geocode_city(city, timeout=timeout)
    query = urlencode(
        {
            "latitude": f"{latitude:.4f}",
            "longitude": f"{longitude:.4f}",
            "current": "temperature_2m,weather_code",
            "timezone": "auto",
        }
    )
    payload = _get_json(f"{FORECAST_URL}?{query}", timeout)
    current = payload.get("current")
    if not isinstance(current, dict):
        raise WeatherError("天气响应缺少 current 字段")
    try:
        temperature = float(current["temperature_2m"])
        code = int(current["weather_code"])
    except (KeyError, TypeError, ValueError) as exc:
        raise WeatherError("天气响应缺少温度或天气码") from exc
    if not math.isfinite(temperature):
        raise WeatherError("天气响应温度无效")
    condition, kind = describe_weather(code)
    return Weather(
        city=resolved_city,
        condition=condition,
        kind=kind,
        temperature_c=int(round(temperature)),
        fetched_at=int(clock()),
    )


def weather_to_dict(weather: Weather) -> dict:
    return {"version": WEATHER_CACHE_VERSION, **asdict(weather)}


def weather_from_dict(payload: object) -> Weather | None:
    """严格读取缓存字段；损坏或被手工改坏的缓存当作没有天气。"""

    if not isinstance(payload, dict) or payload.get("version") != WEATHER_CACHE_VERSION:
        return None
    city = payload.get("city")
    condition = payload.get("condition")
    kind = payload.get("kind")
    temperature = payload.get("temperature_c")
    fetched_at = payload.get("fetched_at")
    if (
        not isinstance(city, str)
        or not city
        or not isinstance(condition, str)
        or not condition
        or kind not in WEATHER_KINDS
        or isinstance(temperature, bool)
        or not isinstance(temperature, (int, float))
        or not math.isfinite(temperature)
        or isinstance(fetched_at, bool)
        or not isinstance(fetched_at, (int, float))
    ):
        return None
    return Weather(
        city=city,
        condition=condition,
        kind=kind,
        temperature_c=int(round(temperature)),
        fetched_at=int(fetched_at),
    )


def write_weather(path: str | Path, weather: Weather) -> None:
    """原子写入缓存；权限 0600，只包含当前展示所需字段，不含 IP 或位置明细。"""

    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(weather_to_dict(weather), ensure_ascii=False, sort_keys=True).encode("utf-8")
    descriptor, temporary_name = tempfile.mkstemp(prefix=f".{destination.name}.", dir=destination.parent)
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temporary, 0o600)
        os.replace(temporary, destination)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise


def load_weather(
    path: str | Path,
    *,
    now_epoch: float | None = None,
    max_age_seconds: float = WEATHER_MAX_AGE_SECONDS,
) -> Weather | None:
    """读取缓存；超过两小时的旧天气不再展示，避免把旧值当实时值。"""

    try:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    weather = weather_from_dict(payload)
    if weather is None:
        return None
    now = time.time() if now_epoch is None else now_epoch
    if now - weather.fetched_at > max_age_seconds:
        return None
    return weather


def watch(
    *,
    city: str | None = None,
    path: str | Path | None = None,
    interval_seconds: float = WEATHER_REFRESH_SECONDS,
    fetcher: Callable[[], Weather] | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> None:
    """常驻后台：启动立即更新，之后每 10 分钟刷新一次；失败保留旧缓存等待重试。"""

    destination = Path(path) if path is not None else default_weather_path()
    fetch = fetcher if fetcher is not None else (lambda: fetch_weather(city))
    last_error: str | None = None
    last_shown: tuple[str, str, int] | None = None
    while True:
        try:
            weather = fetch()
        except WeatherError as exc:
            message = str(exc)
            if message != last_error:
                print(f"天气更新失败：{message}", file=sys.stderr, flush=True)
            last_error = message
        else:
            last_error = None
            try:
                write_weather(destination, weather)
            except OSError as exc:
                if str(exc) != last_error:
                    print(f"天气缓存写入失败：{exc}", file=sys.stderr, flush=True)
                last_error = str(exc)
            else:
                shown = (weather.city, weather.condition, weather.temperature_c)
                if shown != last_shown:
                    print(f"天气已更新：{weather.city} {weather.display_text}", flush=True)
                    last_shown = shown
        sleep(max(1.0, interval_seconds))


def _positive_seconds(value: str) -> float:
    try:
        seconds = float(value)
    except ValueError:
        raise argparse.ArgumentTypeError("刷新间隔必须是数字") from None
    if seconds <= 0:
        raise argparse.ArgumentTypeError("刷新间隔必须大于 0")
    return seconds


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="pet.weather", description="通过 ipip.net 定位并更新桌面天气")
    parser.add_argument("--city", metavar="CITY", help="指定城市；省略时按 myip.ipip.net 的公网归属地自动判断")
    parser.add_argument("--watch", action="store_true", help="常驻定期刷新（LaunchAgent 后台使用）")
    parser.add_argument(
        "--interval",
        type=_positive_seconds,
        default=WEATHER_REFRESH_SECONDS,
        metavar="SECONDS",
        help=f"后台刷新间隔秒数（默认 {WEATHER_REFRESH_SECONDS}）",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.watch:
        try:
            watch(city=args.city, interval_seconds=args.interval)
        except KeyboardInterrupt:
            return 0
        return 0
    try:
        weather = fetch_weather(args.city)
        write_weather(default_weather_path(), weather)
    except (WeatherError, OSError) as exc:
        print(f"天气更新失败：{exc}", file=sys.stderr)
        return 1
    print(f"{weather.city}：{weather.display_text}（已写入 {default_weather_path()}）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
