from dataclasses import replace

import pytest

from pet.settings import RuntimeSettings, SettingsError


def test_defaults_and_round_trip():
    settings = RuntimeSettings()
    assert RuntimeSettings.from_wire({"schemaVersion": 1}) == settings
    assert RuntimeSettings.from_wire(settings.to_wire()) == settings
    custom = replace(settings, revision=42, brightness=0, pet_path="/tmp/pet.json", follow_sleep=False,
                     animation=False, show_titles=False, done_seconds=5, failed_seconds=120)
    assert RuntimeSettings.from_wire(custom.to_wire()) == custom


@pytest.mark.parametrize("field,value", [
    ("schemaVersion", True), ("schemaVersion", 2), ("schemaVersion", 1.0),
    ("revision", -1), ("revision", 2**53), ("revision", True),
    ("brightness", -1), ("brightness", 101), ("brightness", 50.5),
    ("doneSeconds", 4), ("doneSeconds", 121), ("failedSeconds", False),
    ("followSleep", 1), ("animation", "false"), ("showTitles", None),
    ("petPath", ""), ("petPath", "relative.json"), ("petPath", "https://example.test/pet.json"),
    ("petPath", "/tmp/\x00pet"), ("petPath", "/" + "a" * 4096),
    ("unknown", 1),
])
def test_invalid_configuration_is_rejected(field, value):
    with pytest.raises(SettingsError):
        RuntimeSettings.from_wire(RuntimeSettings().to_wire() | {field: value})


@pytest.mark.parametrize("value", [None, [], "config", {}, 1])
def test_invalid_envelope_is_rejected(value):
    with pytest.raises(SettingsError):
        RuntimeSettings.from_wire(value)
