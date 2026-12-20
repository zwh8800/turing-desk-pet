"""天气：归属地解析、WMO 映射、缓存时效与刷新进程的容错。"""

from __future__ import annotations

import json
import stat
from email.message import Message
from urllib.parse import parse_qs, urlparse

import pytest

from pet import weather as weather_module
from pet.weather import (
    Weather,
    WeatherError,
    describe_weather,
    fetch_weather,
    geocode_city,
    load_weather,
    parse_ipip_city,
    watch,
    weather_from_dict,
    weather_to_dict,
    write_weather,
)

NOW = 1_797_787_557


def sample_weather(**overrides) -> Weather:
    payload = {
        "city": "北京",
        "condition": "晴",
        "kind": "clear",
        "temperature_c": -7,
        "fetched_at": NOW,
    }
    payload.update(overrides)
    return Weather(**payload)


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        (0, ("晴", "clear")),
        (1, ("少云", "partly")),
        (2, ("多云", "partly")),
        (3, ("阴", "cloudy")),
        (45, ("雾", "fog")),
        (63, ("中雨", "rain")),
        (73, ("中雪", "snow")),
        (80, ("阵雨", "rain")),
        (86, ("阵雪", "snow")),
        (96, ("雷阵雨", "thunder")),
        (999, ("未知", "unknown")),
    ],
)
def test_describe_weather_maps_wmo_codes_to_short_chinese_labels(code, expected) -> None:
    assert describe_weather(code) == expected


@pytest.mark.parametrize(
    ("response", "expected"),
    [
        ("当前 IP：240e:1234::1  来自于：中国 北京 北京  电信", "北京"),
        ("当前 IP：1.2.3.4  来自于：中国 广东 深圳  电信", "深圳"),
        ("当前 IP：1.2.3.4  来自于：日本 东京", "东京"),
        ("当前 IP：1.2.3.4  来自于：美国 加利福尼亚州 洛杉矶  千橡", "洛杉矶"),
    ],
)
def test_parse_ipip_city_extracts_city_only(response, expected) -> None:
    assert parse_ipip_city(response) == expected


@pytest.mark.parametrize(
    "response",
    [
        "",
        "当前 IP：1.2.3.4",
        "当前 IP：192.168.1.3 来自于：局域网 局域网",
        "当前 IP：10.0.0.1 来自于：内网",
        "来自于：",
    ],
)
def test_parse_ipip_city_rejects_unknown_or_private_responses(response) -> None:
    with pytest.raises(WeatherError):
        parse_ipip_city(response)


def test_geocode_city_requests_first_chinese_result(monkeypatch) -> None:
    captured: dict = {}

    def fake_get_json(url, timeout):
        captured["url"] = url
        captured["timeout"] = timeout
        return {"results": [{"name": "北京市", "latitude": 39.9075, "longitude": 116.39723}]}

    monkeypatch.setattr(weather_module, "_get_json", fake_get_json)
    assert geocode_city("北京", timeout=2.5) == ("北京市", 39.9075, 116.39723)
    query = parse_qs(urlparse(captured["url"]).query)
    assert query["name"] == ["北京"]
    assert query["count"] == ["1"]
    assert query["language"] == ["zh"]
    assert captured["timeout"] == 2.5


def test_geocode_city_reports_missing_results(monkeypatch) -> None:
    monkeypatch.setattr(weather_module, "_get_json", lambda url, timeout: {"generationtime_ms": 0.2})
    with pytest.raises(WeatherError, match="找不到城市"):
        geocode_city("不存在的地方")


def test_fetch_weather_detects_city_then_reads_current_conditions(monkeypatch) -> None:
    urls: list[str] = []

    def fake_text(url, timeout):
        urls.append(url)
        return "当前 IP：240e:1234::1  来自于：中国 北京 北京  电信"

    def fake_json(url, timeout):
        urls.append(url)
        return {
            "current": {
                "temperature_2m": -7.2,
                "weather_code": 0,
            }
        }

    monkeypatch.setattr(weather_module, "_get_text", fake_text)
    monkeypatch.setattr(weather_module, "_get_json", fake_json)
    monkeypatch.setattr(weather_module, "geocode_city", lambda city, *, timeout: ("北京", 39.9075, 116.39723))

    weather = fetch_weather(clock=lambda: float(NOW) + 0.7)
    assert weather == Weather("北京", "晴", "clear", -7, NOW)
    assert urls[0] == "https://myip.ipip.net/"
    forecast_query = parse_qs(urlparse(urls[-1]).query)
    assert forecast_query["latitude"] == ["39.9075"]
    assert forecast_query["longitude"] == ["116.3972"]
    assert forecast_query["current"] == ["temperature_2m,weather_code"]
    assert forecast_query["timezone"] == ["auto"]


def test_fetch_weather_with_explicit_city_skips_ip_lookup(monkeypatch) -> None:
    monkeypatch.setattr(
        weather_module,
        "_get_text",
        lambda url, timeout: (_ for _ in ()).throw(AssertionError("不应访问 ipip.net")),
    )
    monkeypatch.setattr(weather_module, "geocode_city", lambda city, *, timeout: (city, 31.2, 121.5))
    monkeypatch.setattr(
        weather_module,
        "_get_json",
        lambda url, timeout: {"current": {"temperature_2m": 8.0, "weather_code": 2}},
    )
    weather = fetch_weather("上海", clock=lambda: float(NOW))
    assert weather.city == "上海"
    assert weather.condition == "多云"
    assert weather.kind == "partly"
    assert weather.temperature_c == 8


@pytest.mark.parametrize(
    ("forecast", "message"),
    [
        ({"current": None}, "缺少 current"),
        ({"current": {"temperature_2m": 8.0}}, "缺少温度或天气码"),
        ({"current": {"temperature_2m": float("nan"), "weather_code": 0}}, "温度无效"),
    ],
)
def test_fetch_weather_rejects_incomplete_or_invalid_payloads(monkeypatch, forecast, message) -> None:
    monkeypatch.setattr(weather_module, "geocode_city", lambda city, *, timeout: (city, 31.2, 121.5))
    monkeypatch.setattr(weather_module, "_get_json", lambda url, timeout: forecast)
    with pytest.raises(WeatherError, match=message):
        fetch_weather("上海")


def test_weather_cache_roundtrip_has_only_display_fields_and_is_private(short_tmp) -> None:
    path = short_tmp / "state" / "weather.json"
    weather = sample_weather()
    write_weather(path, weather)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert set(payload) == {"version", "city", "condition", "kind", "temperature_c", "fetched_at"}
    assert "240e" not in path.read_text(encoding="utf-8")
    assert load_weather(path, now_epoch=NOW + 30) == weather


def test_weather_cache_expires_after_two_hours_and_survives_bad_files(short_tmp) -> None:
    path = short_tmp / "weather.json"
    write_weather(path, sample_weather())
    assert load_weather(path, now_epoch=NOW + 2 * 60 * 60 + 1) is None

    for broken in ("{", "[]", '"text"', "{}", '{"version": 1}'):
        path.write_text(broken, encoding="utf-8")
        assert load_weather(path, now_epoch=NOW) is None
    assert load_weather(short_tmp / "missing.json", now_epoch=NOW) is None


@pytest.mark.parametrize(
    "overrides",
    [
        {"version": 9},
        {"kind": "tornado"},
        {"temperature_c": True},
        {"temperature_c": float("inf")},
        {"fetched_at": False},
        {"city": ""},
        {"condition": None},
    ],
)
def test_weather_cache_rejects_wrong_types_and_versions(overrides) -> None:
    payload = weather_to_dict(sample_weather())
    payload.update(overrides)
    assert weather_from_dict(payload) is None


def test_watch_writes_cache_and_logs_changes_without_spamming(short_tmp, capsys) -> None:
    path = short_tmp / "weather.json"
    fetched = sample_weather()
    outcomes = [WeatherError("网络暂时不可用"), WeatherError("网络暂时不可用"), fetched, fetched]
    sleeps: list[float] = []

    def fake_fetch():
        outcome = outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    def fake_sleep(seconds):
        sleeps.append(seconds)
        if not outcomes:
            raise StopIteration

    with pytest.raises(StopIteration):
        watch(path=path, fetcher=fake_fetch, sleep=fake_sleep, interval_seconds=0.1)
    output = capsys.readouterr()
    assert sleeps == [1.0, 1.0, 1.0, 1.0]
    assert output.err.count("天气更新失败：网络暂时不可用") == 1
    assert output.out.strip() == "天气已更新：北京 晴 -7°"
    assert load_weather(path, now_epoch=NOW + 10) == fetched


def test_weather_cli_writes_default_cache_and_reports_failure(short_tmp, monkeypatch, capsys) -> None:
    path = short_tmp / "weather.json"
    monkeypatch.setattr(weather_module, "default_weather_path", lambda: path)
    monkeypatch.setattr(weather_module, "fetch_weather", lambda city: sample_weather())
    assert weather_module.main(["--city", "北京"]) == 0
    assert f"北京：晴 -7°（已写入 {path}）" in capsys.readouterr().out
    assert load_weather(path, now_epoch=NOW + 1) == sample_weather()

    monkeypatch.setattr(
        weather_module,
        "fetch_weather",
        lambda city: (_ for _ in ()).throw(WeatherError("网络不可用")),
    )
    assert weather_module.main([]) == 1
    assert "天气更新失败：网络不可用" in capsys.readouterr().err


def test_get_text_uses_utf8_and_wraps_transport_errors(monkeypatch) -> None:
    class Response:
        headers = Message()
        headers["Content-Type"] = "text/plain; charset=utf-8"

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self, limit):
            assert limit == 64 * 1024
            return "当前 IP：1.2.3.4 来自于：中国 北京 北京 电信".encode()

    monkeypatch.setattr(weather_module, "urlopen", lambda request, timeout: Response())
    assert "北京" in weather_module._get_text("https://myip.ipip.net/", 5.0)

    monkeypatch.setattr(
        weather_module,
        "urlopen",
        lambda request, timeout: (_ for _ in ()).throw(TimeoutError("超时")),
    )
    with pytest.raises(WeatherError, match="网络请求失败"):
        weather_module._get_text("https://myip.ipip.net/", 5.0)
