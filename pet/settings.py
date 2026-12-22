"""原生应用的持久配置协议；事件协议与显示状态模型保持独立。"""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path


class SettingsError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class WeatherCity:
    id: int
    name: str
    admin: str
    country: str
    latitude: float
    longitude: float

    def to_wire(self) -> dict:
        return {"id": self.id, "name": self.name, "admin": self.admin, "country": self.country,
                "latitude": self.latitude, "longitude": self.longitude}

    @classmethod
    def from_wire(cls, value: object) -> WeatherCity:
        if not isinstance(value, dict) or set(value) != {"id", "name", "admin", "country", "latitude", "longitude"}:
            raise SettingsError("城市字段不完整")
        if type(value["id"]) is not int or not 0 <= value["id"] <= 2**53 - 1:
            raise SettingsError("城市 id 无效")
        for key in ("name", "admin", "country"):
            if not isinstance(value[key], str) or len(value[key]) > 128 or "\x00" in value[key]:
                raise SettingsError("城市名称无效")
        if not value["name"].strip():
            raise SettingsError("城市名称为空")
        for key, limit in (("latitude", 90), ("longitude", 180)):
            number = value[key]
            if type(number) not in (int, float) or not math.isfinite(number) or not -limit <= number <= limit:
                raise SettingsError("城市坐标无效")
        return cls(**value)


@dataclass(frozen=True, slots=True)
class RuntimeSettings:
    revision: int = 0
    brightness: int = 100
    pet_path: str | None = None
    follow_sleep: bool = True
    animation: bool = True
    show_titles: bool = True
    done_seconds: int = 20
    failed_seconds: int = 30
    weather_enabled: bool = True
    weather_city: WeatherCity | None = None

    @property
    def weather_location(self) -> str:
        return "auto" if self.weather_city is None else f"city:{self.weather_city.id}"

    def to_wire(self) -> dict:
        return {
            "schemaVersion": 1,
            "revision": self.revision,
            "brightness": self.brightness,
            "petPath": self.pet_path,
            "followSleep": self.follow_sleep,
            "animation": self.animation,
            "showTitles": self.show_titles,
            "doneSeconds": self.done_seconds,
            "failedSeconds": self.failed_seconds,
            "weatherEnabled": self.weather_enabled,
            "weatherCity": self.weather_city.to_wire() if self.weather_city is not None else None,
        }

    @classmethod
    def from_wire(cls, value: object) -> RuntimeSettings:
        if not isinstance(value, dict) or type(value.get("schemaVersion")) is not int or value["schemaVersion"] != 1:
            raise SettingsError("不支持的配置版本")
        defaults = cls().to_wire()
        if set(value) - set(defaults):
            raise SettingsError("配置含未知字段")
        fields = defaults | value
        for name, minimum, maximum in (
            ("revision", 0, 2**53 - 1), ("brightness", 0, 100),
            ("doneSeconds", 5, 120), ("failedSeconds", 5, 120),
        ):
            number = fields[name]
            if type(number) is not int or not minimum <= number <= maximum:
                raise SettingsError(f"{name} 超出允许范围")
        for name in ("followSleep", "animation", "showTitles", "weatherEnabled"):
            if type(fields[name]) is not bool:
                raise SettingsError(f"{name} 必须是布尔值")
        path = fields["petPath"]
        if path is not None and (
            not isinstance(path, str) or not path or len(path) > 4096
            or "\x00" in path or not Path(path).is_absolute()
        ):
            raise SettingsError("素材必须使用本地绝对路径")
        return cls(
            revision=fields["revision"], brightness=fields["brightness"], pet_path=path,
            follow_sleep=fields["followSleep"], animation=fields["animation"],
            show_titles=fields["showTitles"], done_seconds=fields["doneSeconds"],
            failed_seconds=fields["failedSeconds"], weather_enabled=fields["weatherEnabled"],
            weather_city=WeatherCity.from_wire(fields["weatherCity"]) if fields["weatherCity"] is not None else None,
        )
