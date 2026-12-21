"""petd 命令行：亮度范围、默认值与素材参数接线。"""

from __future__ import annotations

import pytest

from pet import daemon as daemon_module
from pet.pets import PetSkinError


def test_parser_defaults_to_full_brightness_and_no_custom_pet() -> None:
    parser = daemon_module.build_parser()
    args = parser.parse_args([])
    assert args.brightness == 100
    assert args.pet is None
    assert parser.parse_args(["-b", "0"]).brightness == 0
    assert parser.parse_args(["--brightness", "100"]).brightness == 100


@pytest.mark.parametrize("value", ["-1", "101", "abc", "50.5"])
def test_parser_rejects_invalid_brightness(value) -> None:
    parser = daemon_module.build_parser()
    with pytest.raises(SystemExit) as excinfo:
        parser.parse_args(["--brightness", value])
    assert excinfo.value.code == 2


def test_main_wires_brightness_and_pet_into_daemon(monkeypatch) -> None:
    captured: dict = {}
    sentinel = object()

    class StubDaemon:
        def __init__(
            self,
            *,
            backend_factory,
            pet=None,
            wall_clock=None,
            weather_path=None,
            weather_fetcher=None,
            screen_usable=None,
        ) -> None:
            captured["backend_factory"] = backend_factory
            captured["pet"] = pet
            captured["wall_clock"] = wall_clock
            captured["weather_path"] = weather_path
            captured["weather_fetcher"] = weather_fetcher
            captured["screen_usable"] = screen_usable

        def serve_forever(self) -> None:
            captured["served"] = True

    monkeypatch.setattr(daemon_module, "PetDaemon", StubDaemon)
    monkeypatch.setattr(daemon_module, "UsbScreen", lambda brightness: ("screen", brightness))
    monkeypatch.setattr(daemon_module, "load_petdex", lambda path: sentinel if path == "包" else None)

    assert daemon_module.main(["--brightness", "37", "--pet", "包"]) == 0
    assert captured["served"] is True
    assert captured["pet"] is sentinel
    assert captured["backend_factory"]() == ("screen", 37)
    assert captured["wall_clock"] is daemon_module.local_now
    assert captured["weather_path"] == daemon_module.default_weather_path()
    assert captured["weather_fetcher"] is daemon_module.fetch_weather
    assert captured["screen_usable"] is daemon_module.screen_is_usable

    assert daemon_module.main([]) == 0
    assert captured["pet"] is None
    assert captured["backend_factory"]() == ("screen", 100)


def test_main_reports_bad_pet_before_starting(monkeypatch, capsys) -> None:
    def broken_loader(path):
        raise PetSkinError("素材坏了：缺少 idle")

    def must_not_run(*args, **kwargs):
        raise AssertionError("素材失败后不应启动 daemon")

    monkeypatch.setattr(daemon_module, "load_petdex", broken_loader)
    monkeypatch.setattr(daemon_module, "PetDaemon", must_not_run)

    assert daemon_module.main(["--pet", "不存在"]) == 1
    assert "petd 启动失败：素材坏了：缺少 idle" in capsys.readouterr().err
