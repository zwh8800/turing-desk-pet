import json
import threading
from dataclasses import replace
from datetime import datetime, timezone

import pytest

from pet.daemon import PetDaemon
from pet.header import build_header
from pet.settings import RuntimeSettings, SettingsError, WeatherCity
from pet.weather import Weather, fetch_weather, load_weather, write_weather

CITY = WeatherCity(1, "北京", "北京", "中国", 39.9, 116.4)
NOW = 1797787557


@pytest.mark.parametrize("field,value", [
    ("id", True), ("id", -1), ("name", ""), ("name", "x" * 129), ("country", None),
    ("latitude", 91), ("latitude", float("nan")), ("longitude", 181), ("longitude", True),
])
def test_city_config_rejects_bad_values(field, value):
    city = CITY.to_wire() | {field: value}
    with pytest.raises(SettingsError):
        RuntimeSettings.from_wire(RuntimeSettings().to_wire() | {"weatherCity": city})


def test_city_roundtrip_and_optional_defaults():
    settings = RuntimeSettings(weather_city=CITY, weather_enabled=False)
    assert RuntimeSettings.from_wire(settings.to_wire()) == settings
    assert RuntimeSettings.from_wire({"schemaVersion": 1}).weather_city is None


def test_selected_city_skips_ip_and_geocoding(monkeypatch):
    from pet import weather as module
    urls = []
    monkeypatch.setattr(module, "_get_text", lambda *args: pytest.fail("不能查询 IP"))
    monkeypatch.setattr(module, "geocode_city", lambda *args, **kwargs: pytest.fail("不能重新挑城市"))
    def forecast(url, timeout):
        urls.append(url)
        return {"current": {"temperature_2m": 8, "weather_code": 0}}
    monkeypatch.setattr(module, "_get_json", forecast)
    assert fetch_weather(location=CITY, clock=lambda: NOW).city == CITY.name
    assert len(urls) == 1 and "latitude=39.9000" in urls[0]


def test_cache_binds_city_without_coordinates_and_disabled_header(short_tmp):
    path = short_tmp / "weather.json"
    weather = Weather("北京", "晴", "clear", 8, NOW)
    write_weather(path, weather, location="city:1")
    assert load_weather(path, now_epoch=NOW) is None
    assert load_weather(path, now_epoch=NOW, location="city:1") == weather
    assert load_weather(path, now_epoch=NOW, location="city:2") is None
    data = json.loads(path.read_text())
    assert data["version"] == 2
    assert "latitude" not in data and "longitude" not in data
    assert build_header(datetime.fromtimestamp(NOW, timezone.utc), weather, weather_enabled=False).weather_text == ""


def apply(daemon, settings):
    daemon.submit_control({"requestId": "test", "command": "apply_config", "config": settings.to_wire()})
    daemon._process_controls(None)


def test_inflight_old_city_cannot_replace_new_cache(short_tmp):
    entered = threading.Event()
    release = threading.Event()
    finished = threading.Event()
    calls = []
    def fetch(city):
        calls.append(city)
        if len(calls) == 1:
            entered.set()
            assert release.wait(3)
            return Weather("旧城市", "晴", "clear", 1, NOW)
        return Weather(city.name, "阴", "cloudy", 2, NOW)
    path = short_tmp / "weather.json"
    daemon = PetDaemon(short_tmp / "petd.sock", weather_path=path, weather_location_fetcher=fetch,
                       runtime_settings=RuntimeSettings(weather_city=CITY),
                       wall_clock=lambda: datetime.fromtimestamp(NOW, timezone.utc),
                       log=lambda message: finished.set() if message == "天气缓存已更新。" else None)
    daemon._start_weather_refresh()
    try:
        assert entered.wait(3)
        new_city = replace(CITY, id=2, name="新城市")
        apply(daemon, RuntimeSettings(revision=1, weather_city=new_city))
        assert daemon._cached_weather(NOW) is None
        release.set()
        assert finished.wait(3)
    finally:
        release.set()
        daemon._stop_weather_refresh()
    assert len(calls) == 2
    cached = load_weather(path, now_epoch=NOW, location="city:2")
    assert cached is not None and cached.city == "新城市"
    assert "旧城市" not in path.read_text()


def test_disable_discards_inflight_and_blocks_new_requests(short_tmp):
    entered = threading.Event()
    release = threading.Event()
    returned = threading.Event()
    calls = []
    def fetch(city):
        calls.append(city)
        entered.set()
        assert release.wait(3)
        returned.set()
        return Weather("北京", "晴", "clear", 8, NOW)
    path = short_tmp / "weather.json"
    daemon = PetDaemon(short_tmp / "petd.sock", weather_path=path, weather_location_fetcher=fetch, log=lambda _: None)
    daemon._start_weather_refresh()
    try:
        assert entered.wait(3)
        apply(daemon, RuntimeSettings(revision=1, weather_enabled=False))
        release.set()
        assert returned.wait(3)
        for index in range(100):
            daemon.submit_control({"requestId": str(index), "command": "refresh_weather"})
            daemon._process_controls(None)
        assert daemon._weather_summary()["status"] == "disabled"
    finally:
        release.set()
        daemon._stop_weather_refresh()
    assert len(calls) == 1 and not path.exists()


def test_manual_refreshes_coalesce_while_inflight(short_tmp):
    entered = threading.Event()
    release = threading.Event()
    calls = []
    def fetch(city):
        calls.append(city)
        entered.set()
        assert release.wait(3)
        return Weather("北京", "晴", "clear", 8, NOW)
    daemon = PetDaemon(short_tmp / "petd.sock", weather_path=short_tmp / "weather.json",
                       weather_location_fetcher=fetch, log=lambda _: None)
    daemon._start_weather_refresh()
    try:
        assert entered.wait(3)
        for index in range(100):
            daemon.submit_control({"requestId": str(index), "command": "refresh_weather"})
            daemon._process_controls(None)
        assert not daemon._weather_signal.is_set()
    finally:
        release.set()
        daemon._stop_weather_refresh()
    assert len(calls) == 1
