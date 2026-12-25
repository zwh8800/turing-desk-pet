from dataclasses import replace
import json
import stat
import threading

import pytest
from PIL import Image

from pet.daemon import PetDaemon
from pet.model import RecentTask, Scene, SceneKind
from pet.settings import RuntimeSettings
from tests.helpers import ev
from tests.test_daemon import FakeBackend, running, send_event, wait_until


class ControlledBackend(FakeBackend):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.brightness = []
        self.fail_brightness = False

    def set_brightness(self, percent):
        if self.fail_brightness:
            raise RuntimeError("USB 不可用")
        self.brightness.append(percent)
        self.history.append(("brightness", percent))


def make_controlled(path, backend, output, **kwargs):
    return PetDaemon(path, backend_factory=lambda: backend, control_output=output.append,
                     animation_interval_ms=60_000, screen_state_poll_seconds=0.01,
                     retry_seconds=0.01, log=lambda _: None, **kwargs)


def submit(daemon, command, request="test", **fields):
    daemon.submit_control({"command": command, "requestId": request, **fields})


def result(output, request="test"):
    return next((message for message in output if message.get("requestId") == request), None)


def test_validate_does_not_apply_and_invalid_pet_preserves_configuration(short_tmp):
    output = []
    backend = ControlledBackend()
    daemon = make_controlled(short_tmp / "pet.sock", backend, output)
    settings = RuntimeSettings(revision=1, brightness=25)
    submit(daemon, "validate_config", config=settings.to_wire())
    assert result(output)["phase"] == "validated"
    assert daemon.runtime_settings == RuntimeSettings()
    assert not backend.brightness
    submit(daemon, "apply_config", request="bad", config=replace(settings, pet_path=str(short_tmp / "missing")).to_wire())
    assert result(output, "bad")["code"] == "invalid_config"
    assert daemon.runtime_settings == RuntimeSettings()
    assert daemon._controls.empty()


def test_apply_preserves_active_turn_and_reports_displayed_revision(short_tmp):
    output = []
    backend = ControlledBackend()
    daemon = make_controlled(short_tmp / "pet.sock", backend, output)
    with running(daemon):
        wait_until(lambda: len(backend.shows) == 1)
        send_event(daemon.socket_path, ev("turn.started", title="私密任务"))
        wait_until(lambda: len(backend.shows) == 2)
        submit(daemon, "apply_config", config=RuntimeSettings(revision=1, brightness=25, show_titles=False, done_seconds=40).to_wire())
        wait_until(lambda: result(output) is not None and daemon._displayed_revision == 1)
        assert result(output)["phase"] == "applied"
        assert backend.brightness == [25]
        assert daemon._model.current_scene.kind is SceneKind.WORKING
        assert daemon._model.current_scene.title == "私密任务"
        assert daemon._visible_scene(daemon._model.current_scene).title == ""
        idle = Scene(SceneKind.IDLE, recent_tasks=(RecentTask("私密任务", "completed"),))
        assert daemon._visible_scene(idle) == Scene(SceneKind.IDLE)
        assert daemon._model.settings.done_ttl_ms == 40_000
        assert "私密任务" not in json.dumps(output, ensure_ascii=False)
        submit(daemon, "apply_config", request="stale", config=RuntimeSettings().to_wire())
        wait_until(lambda: result(output, "stale") is not None)
        assert result(output, "stale")["code"] == "stale_revision"
        submit(daemon, "apply_config", request="same", config=daemon.runtime_settings.to_wire())
        wait_until(lambda: result(output, "same") is not None)
        assert result(output, "same")["ok"] is True
        assert backend.brightness == [25]


def test_pause_receives_events_and_resume_draws_latest(short_tmp):
    output = []
    backend = ControlledBackend()
    daemon = make_controlled(short_tmp / "pet.sock", backend, output)
    with running(daemon):
        wait_until(lambda: len(backend.shows) == 1)
        submit(daemon, "pause")
        wait_until(lambda: daemon._screen_status == "paused" and not backend.opened)
        send_event(daemon.socket_path, ev("turn.started"))
        wait_until(lambda: daemon._model.current_scene.kind is SceneKind.WORKING)
        assert len(backend.shows) == 1
        send_event(daemon.socket_path, ev("turn.failed", error_code="test_failure"))
        wait_until(lambda: daemon._model.current_scene.kind is SceneKind.FAILED)
        submit(daemon, "resume", request="resume")
        wait_until(lambda: backend.open_calls == 2 and len(backend.shows) == 2)
        assert daemon._model.current_scene.kind is SceneKind.FAILED
        assert backend.shows[-1].getpixel((0, 0)) != backend.shows[0].getpixel((0, 0))


@pytest.mark.parametrize("locked,asleep,follow,paused,allowed", [
    (False, False, True, False, True), (False, True, True, False, False),
    (False, True, False, False, True), (True, False, False, False, False),
    (True, True, False, False, False), (False, False, False, True, False),
])
def test_lock_sleep_pause_priority(short_tmp, locked, asleep, follow, paused, allowed):
    daemon = make_controlled(short_tmp / "pet.sock", ControlledBackend(), [],
                             runtime_settings=RuntimeSettings(follow_sleep=follow),
                             screen_state=lambda: (locked, asleep))
    daemon._paused = paused
    assert daemon._screen_is_allowed() is allowed


def test_control_waits_for_slow_frame_boundary(short_tmp):
    entered = threading.Event()
    release = threading.Event()
    output = []

    def slow_show(number, image):
        if number == 1:
            entered.set()
            assert release.wait(3)

    backend = ControlledBackend(on_show=slow_show)
    daemon = make_controlled(short_tmp / "pet.sock", backend, output)
    with running(daemon):
        assert entered.wait(3)
        try:
            submit(daemon, "apply_config", config=RuntimeSettings(revision=1, brightness=50).to_wire())
            assert not backend.brightness
            assert result(output) is None
        finally:
            release.set()
        wait_until(lambda: result(output) is not None)
        assert backend.history[:2] == [("show", 1), ("brightness", 50)]


@pytest.mark.parametrize("fields", [{}, {"scale": 1}, {"scale": 2}])
def test_preview_has_private_file_and_does_not_change_live_state(short_tmp, fields):
    output = []
    backend = ControlledBackend()
    daemon = make_controlled(short_tmp / "pet.sock", backend, output,
                             preview_directory=short_tmp / "previews")
    with running(daemon):
        wait_until(lambda: len(backend.shows) == 1)
        settings = daemon.runtime_settings
        submit(daemon, "preview", scene="failed", **fields)
        wait_until(lambda: result(output) is not None)
        message = result(output)
        assert message["ok"] is True
        path = short_tmp / "previews" / message["filename"]
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
        with Image.open(path) as image:
            assert image.size == (480 * fields.get("scale", 1), 320 * fields.get("scale", 1))
        assert daemon._model.current_scene.kind is SceneKind.IDLE
        assert daemon.runtime_settings == settings
        assert len(backend.shows) == 1
        assert backend.shows[0].size == (480, 320)
        submit(daemon, "preview", request="bad", scene="../../escape")
        wait_until(lambda: result(output, "bad") is not None)
        assert result(output, "bad")["ok"] is False


@pytest.mark.parametrize("scale", [1, 2])
def test_candidate_thumbnail_does_not_install_or_change_live_screen(short_tmp, scale):
    candidate = short_tmp / "candidate"
    candidate.mkdir()
    (candidate / "pet.json").write_text(json.dumps({
        "id": "candidate", "spriteVersionNumber": 1, "spritesheetPath": "sprite.png",
    }))
    Image.new("RGBA", (1536, 1872), "green").save(candidate / "sprite.png")
    output = []
    backend = ControlledBackend()
    daemon = make_controlled(short_tmp / "pet.sock", backend, output,
                             preview_directory=short_tmp / "previews")
    with running(daemon):
        wait_until(lambda: len(backend.shows) == 1)
        current = backend.shows[0].tobytes()
        submit(daemon, "preview", scene="idle", petPath=str(candidate), thumbnail=True, scale=scale)
        wait_until(lambda: result(output) is not None)
        assert result(output)["ok"] is True
        with Image.open(short_tmp / "previews" / result(output)["filename"]) as image:
            assert image.size == (160 * scale, 174 * scale)
        assert daemon.runtime_settings == RuntimeSettings()
        assert daemon._pet is None
        assert daemon._model.current_scene.kind is SceneKind.IDLE
        assert len(backend.shows) == 1 and backend.shows[0].tobytes() == current


def test_candidate_preview_result_carries_cleaned_pet_metadata(short_tmp):
    candidate = short_tmp / "candidate"
    candidate.mkdir()
    (candidate / "pet.json").write_text(json.dumps({
        "id": "candidate", "displayName": "  Pretty\n  Pet  ",
        "description": "  first\nsecond\x00  ", "author": "Someone", "kind": "character",
        "tags": ["a", "A", 3, "b" * 50, "c", "d", "e", "f", "g", "h", "i"],
        "vibes": ["calm", {"x": 1}],
        "spriteVersionNumber": 1, "spritesheetPath": "sprite.png",
    }), encoding="utf-8")
    Image.new("RGBA", (1536, 1872), "green").save(candidate / "sprite.png")
    output = []
    backend = ControlledBackend()
    daemon = make_controlled(short_tmp / "pet.sock", backend, output,
                             preview_directory=short_tmp / "previews")
    with running(daemon):
        wait_until(lambda: len(backend.shows) == 1)
        submit(daemon, "preview", scene="idle", petPath=str(candidate), thumbnail=True)
        wait_until(lambda: result(output) is not None)
    message = result(output)
    assert message["ok"] is True
    assert message["name"] == "Pretty Pet"
    assert message["description"] == "first second"
    assert message["author"] == "Someone"
    assert message["kind"] == "character"
    assert message["tags"] == ["a", "b" * 32, "c", "d", "e", "f", "g", "h"]
    assert message["vibes"] == ["calm"]
    assert "path" not in message and "image" not in message


def test_builtin_preview_result_has_builtin_metadata(short_tmp):
    output = []
    daemon = make_controlled(short_tmp / "pet.sock", ControlledBackend(), output,
                             preview_directory=short_tmp / "previews")
    with running(daemon):
        submit(daemon, "preview", scene="idle", thumbnail=True)
        wait_until(lambda: result(output) is not None)
    message = result(output)
    assert message["ok"] is True
    assert message["name"] == "内置橘猫"
    assert message["description"]
    assert message["tags"] == [] and message["vibes"] == []


@pytest.mark.parametrize("path", ["relative", "", "/missing", "/tmp/\x00bad", 1, []])
def test_candidate_preview_rejects_invalid_path_without_files(short_tmp, path):
    output = []
    daemon = make_controlled(short_tmp / "pet.sock", ControlledBackend(), output,
                             preview_directory=short_tmp / "previews")
    submit(daemon, "preview", scene="idle", petPath=path, thumbnail=True)
    assert result(output)["code"] == "preview_failed"
    assert daemon._controls.empty()
    assert not (short_tmp / "previews").exists()


@pytest.mark.parametrize("thumbnail", [1, "true", None])
def test_preview_rejects_non_boolean_thumbnail(short_tmp, thumbnail):
    output = []
    daemon = make_controlled(short_tmp / "pet.sock", ControlledBackend(), output,
                             preview_directory=short_tmp / "previews")
    submit(daemon, "preview", scene="idle", thumbnail=thumbnail)
    daemon._process_controls(None)
    assert result(output)["code"] == "preview_failed"
    assert not (short_tmp / "previews").exists()


@pytest.mark.parametrize("scale", [0, -1, 3, 100, True, False, 1.5, "2", None, [], {}])
def test_preview_rejects_invalid_scale_without_files_or_state_change(short_tmp, scale):
    output = []
    backend = ControlledBackend()
    daemon = make_controlled(short_tmp / "pet.sock", backend, output,
                             preview_directory=short_tmp / "previews")
    settings = daemon.runtime_settings
    scene = daemon._model.current_scene
    submit(daemon, "preview", scene="working", scale=scale)
    daemon._process_controls(None)
    assert result(output)["code"] == "preview_failed"
    assert not (short_tmp / "previews").exists()
    assert daemon.runtime_settings == settings
    assert daemon._model.current_scene == scene
    assert not backend.shows and backend.open_calls == 0


def test_animation_disabled_has_no_region_writes(short_tmp):
    output = []
    backend = ControlledBackend()
    daemon = make_controlled(short_tmp / "pet.sock", backend, output,
                             runtime_settings=RuntimeSettings(animation=False))
    daemon._animation_interval_ms = 10
    with running(daemon):
        wait_until(lambda: len(backend.shows) == 1)
        submit(daemon, "snapshot")
        wait_until(lambda: result(output) is not None)
        assert not backend.regions
        assert len(backend.shows) == 1


def test_brightness_failure_keeps_settings_for_reconnect(short_tmp):
    output = []
    backend = ControlledBackend()
    backend.fail_brightness = True
    daemon = make_controlled(short_tmp / "pet.sock", backend, output)
    with running(daemon):
        wait_until(lambda: len(backend.shows) == 1)
        submit(daemon, "apply_config", config=RuntimeSettings(revision=1, brightness=40).to_wire())
        wait_until(lambda: daemon._displayed_revision == 1)
        assert result(output)["ok"] is True
        assert daemon.runtime_settings.brightness == 40
        assert backend.close_calls == 1
        assert backend.open_calls == 2


def test_control_queue_is_bounded_and_rejects_equal_revision_change(short_tmp):
    output = []
    daemon = make_controlled(short_tmp / "pet.sock", ControlledBackend(), output)
    for number in range(40):
        submit(daemon, "pause", request=str(number))
    assert daemon._controls.qsize() == 32
    assert sum(message.get("code") == "busy" for message in output) == 8
    daemon._process_controls(None)
    submit(daemon, "apply_config", request="same", config=RuntimeSettings(brightness=25).to_wire())
    daemon._process_controls(None)
    assert result(output, "same")["code"] == "stale_revision"
    assert daemon.runtime_settings.brightness == 100
