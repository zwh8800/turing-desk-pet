import base64
import importlib.util
import io
import json
import plistlib
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("turing_publish", ROOT / "packaging/publish.py")
publish = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(publish)

REPO = "zwh8800/turing-desk-pet"
SEED = bytes.fromhex("9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60")
PUBLIC = bytes.fromhex("d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a")
EMPTY_SIGNATURE = bytes.fromhex(
    "e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e06522490155"
    "5fb8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b"
)


def encoded(value: bytes) -> str:
    return base64.b64encode(value).decode()


def write_info(path: Path, public_key: bytes = PUBLIC, version: str = "0.3.0") -> None:
    path.write_bytes(plistlib.dumps({
        "CFBundleShortVersionString": version,
        "CFBundleVersion": version,
        "SUFeedURL": f"https://github.com/{REPO}/releases/latest/download/appcast.xml",
        "SUPublicEDKey": encoded(public_key),
        "SUEnableAutomaticChecks": True,
        "SUAutomaticallyUpdate": False,
    }))


def appcast_xml(*, version="0.3.0", length=0, tag="v0.3.0", signature=EMPTY_SIGNATURE,
                name="TuringDeskPet-0.3.0-arm64.dmg", url=None):
    endpoint = url or f"https://github.com/{REPO}/releases/download/{tag}/{name}"
    return f"""<?xml version="1.0" standalone="yes"?>
<rss xmlns:sparkle="http://www.andymatuschak.org/xml-namespaces/sparkle" version="2.0">
  <channel><title>Turing 桌宠</title><item><title>{version}</title>
    <sparkle:version>{version}</sparkle:version>
    <sparkle:shortVersionString>{version}</sparkle:shortVersionString>
    <enclosure url="{endpoint}" length="{length}" type="application/octet-stream"
      sparkle:edSignature="{encoded(signature)}"/>
  </item></channel>
</rss>""".encode()


@pytest.mark.parametrize("tag", ["v0.3.0", "v1.0.0", "v0.0.0"])
def test_check_version_accepts_exact_semantic_tags(tmp_path, tag):
    info = tmp_path / "Info.plist"
    write_info(info, version=tag.removeprefix("v"))
    assert publish.check_version(tag, info) == tag.removeprefix("v")


@pytest.mark.parametrize("tag", ["0.3.0", "v0.3", "v0.3.0-beta.1", "v01.2.3", "v0.3.0.1", "release", "v0.3.1"])
def test_check_version_rejects_nonrelease_or_mismatched_tags(tmp_path, tag):
    info = tmp_path / "Info.plist"
    write_info(info, version="0.3.0")
    with pytest.raises(ValueError):
        publish.check_version(tag, info)


@pytest.mark.parametrize("change", [
    {"SUEnableAutomaticChecks": False},
    {"SUAutomaticallyUpdate": True},
    {"SUFeedURL": "https://example.com/appcast.xml"},
    {"SUPublicEDKey": encoded(b"short")},
    {"SUPublicEDKey": "not base64!"},
])
def test_app_configuration_rejects_unsafe_update_settings(tmp_path, change):
    info = tmp_path / "Info.plist"
    write_info(info)
    document = plistlib.loads(info.read_bytes()) | change
    info.write_bytes(plistlib.dumps(document))
    with pytest.raises(ValueError):
        publish.app_configuration(info, REPO)


def test_ed25519_rfc8032_vector_and_malformed_inputs():
    assert publish.ed25519_public_key(SEED) == PUBLIC
    assert publish.ed25519_verify(PUBLIC, EMPTY_SIGNATURE, b"") is True
    assert publish.ed25519_verify(PUBLIC, EMPTY_SIGNATURE, b"changed") is False
    assert publish.ed25519_verify(PUBLIC, EMPTY_SIGNATURE[:-1] + bytes([EMPTY_SIGNATURE[-1] ^ 1]), b"") is False
    assert publish.ed25519_verify(b"short", EMPTY_SIGNATURE, b"") is False


def test_appcast_validation_checks_metadata_and_dmg_signature(tmp_path):
    dmg = tmp_path / "TuringDeskPet-0.3.0-arm64.dmg"
    dmg.write_bytes(b"")
    publish.validate_appcast(appcast_xml(), dmg=dmg, repo=REPO, tag="v0.3.0",
                             version="0.3.0", public_key=PUBLIC)
    for content in (
        appcast_xml(version="0.3.1"),
        appcast_xml(url="https://example.com/TuringDeskPet-0.3.0-arm64.dmg"),
        appcast_xml(length=1),
        appcast_xml(signature=b"\x00" * 64),
        appcast_xml(name="TuringDeskPet-0.4.0-arm64.dmg"),
        b"",
    ):
        with pytest.raises(ValueError):
            publish.validate_appcast(content, dmg=dmg, repo=REPO, tag="v0.3.0",
                                     version="0.3.0", public_key=PUBLIC)
    two_items = appcast_xml().replace(b"</channel>", b"<item></item></channel>")
    with pytest.raises(ValueError, match="只能列出"):
        publish.validate_appcast(two_items, dmg=dmg, repo=REPO, tag="v0.3.0",
                                 version="0.3.0", public_key=PUBLIC)


def test_make_appcast_requires_matching_key_and_never_writes_invalid_feed(tmp_path, monkeypatch):
    info = tmp_path / "Info.plist"
    write_info(info)
    dmg = tmp_path / "TuringDeskPet-0.3.0-arm64.dmg"
    dmg.write_bytes(b"")
    tools = tmp_path / "tools"
    tools.mkdir()
    tool = tools / "generate_appcast"
    tool.write_text(f"""#!{sys.executable}
import pathlib, sys
assert sys.stdin.read().strip() == {encoded(SEED)!r}
prefix = sys.argv[sys.argv.index("--download-url-prefix") + 1]
work = pathlib.Path(sys.argv[-1])
(work / "appcast.xml").write_text({appcast_xml().decode()!r}.replace("https://github.com/{REPO}/releases/download/v0.3.0/", prefix))
""")
    tool.chmod(0o755)
    output = tmp_path / "publish" / "appcast.xml"
    monkeypatch.setattr(publish.sys, "stdin", io.StringIO(encoded(SEED) + "\n"))
    version, _ = publish.make_appcast(dmg=dmg, output=output, tools=tools, repo=REPO,
                                      tag="v0.3.0", info_path=info)
    assert version == "0.3.0"
    assert b"sparkle:edSignature" in output.read_bytes()
    assert encoded(SEED) not in output.read_text()

    output.unlink()
    other_seed = bytes([SEED[0] ^ 1]) + SEED[1:]
    monkeypatch.setattr(publish.sys, "stdin", io.StringIO(encoded(other_seed) + "\n"))
    with pytest.raises(ValueError, match="不匹配"):
        publish.make_appcast(dmg=dmg, output=output, tools=tools, repo=REPO,
                             tag="v0.3.0", info_path=info)
    assert not output.exists()

    placeholder = tmp_path / "Placeholder.plist"
    placeholder.write_bytes(plistlib.dumps(plistlib.loads(info.read_bytes()) | {"SUPublicEDKey": "REPLACE_WITH_PRODUCTION_EDDSA_PUBLIC_KEY"}))
    with pytest.raises(ValueError, match="尚未配置生产"):
        publish.make_appcast(dmg=dmg, output=output, tools=tools, repo=REPO,
                             tag="v0.3.0", info_path=placeholder)
    assert not output.exists()


def release_fixture(tmp_path):
    info = tmp_path / "Info.plist"
    write_info(info)
    dmg = tmp_path / "TuringDeskPet-0.3.0-arm64.dmg"
    dmg.write_bytes(b"")
    feed = tmp_path / "appcast.xml"
    feed.write_bytes(appcast_xml())
    return info, dmg, feed


def test_release_lookup_lists_paginated_drafts_and_published_releases(monkeypatch):
    calls = []

    def fake_gh(*arguments, capture=False):
        calls.append(arguments)
        pages = [
            [{"id": 1, "tag_name": "v0.2.1", "draft": False}],
            [{"id": 2, "tag_name": "v0.3.0", "draft": True}],
        ]
        return subprocess.CompletedProcess(arguments, 0, json.dumps(pages), "")

    monkeypatch.setattr(publish, "_gh", fake_gh)
    assert publish._release_by_tag(REPO, "v0.3.0") == {"id": 2, "tag_name": "v0.3.0", "draft": True}
    assert calls == [("api", "repos/zwh8800/turing-desk-pet/releases?per_page=100",
                      "--paginate", "--slurp")]


def test_release_lookup_returns_none_when_tag_has_no_release(monkeypatch):
    monkeypatch.setattr(
        publish, "_gh",
        lambda *args, **kwargs: subprocess.CompletedProcess(args, 0, "[[], []]", ""),
    )
    assert publish._release_by_tag(REPO, "v0.3.0") is None


def test_release_refuses_to_overwrite_published_release(tmp_path, monkeypatch):
    info, dmg, feed = release_fixture(tmp_path)
    monkeypatch.setattr(publish, "_release_by_tag", lambda repo, tag: {"id": 1, "draft": False, "tag_name": tag})
    monkeypatch.setattr(publish, "_gh", lambda *args, **kwargs: pytest.fail("不得修改已公开 Release"))
    with pytest.raises(ValueError, match="已有正式 Release"):
        publish.release(repo=REPO, tag="v0.3.0", dmg=dmg, appcast=feed, info_path=info)


@pytest.mark.parametrize("existing_draft", [False, True])
def test_release_uploads_verifies_and_publishes_only_after_checks(tmp_path, monkeypatch, existing_draft):
    info, dmg, feed = release_fixture(tmp_path)
    draft_before = {"id": 7, "draft": True, "tag_name": "v0.3.0",
                    "assets": [{"id": 2, "name": "appcast.xml", "size": 999}]}
    draft_after = {"id": 7, "draft": True, "tag_name": "v0.3.0", "assets": [
        {"id": 1, "name": dmg.name, "size": dmg.stat().st_size},
        {"id": 2, "name": "appcast.xml", "size": feed.stat().st_size},
    ]}
    releases = iter([draft_before if existing_draft else None, draft_after])
    monkeypatch.setattr(publish, "_release_by_tag", lambda repo, tag: next(releases))
    calls = []

    def fake_gh(*arguments, capture=False):
        calls.append(arguments)
        if arguments[:2] == ("api", "-X"):
            return subprocess.CompletedProcess(arguments, 0, json.dumps({"id": 7, "draft": False, "tag_name": "v0.3.0"}), "")
        return subprocess.CompletedProcess(arguments, 0, "", "")

    def fake_download(repo, asset_id, destination):
        destination.write_bytes(dmg.read_bytes() if destination.name == dmg.name else feed.read_bytes())

    monkeypatch.setattr(publish, "_gh", fake_gh)
    monkeypatch.setattr(publish, "_download_asset", fake_download)
    publish.release(repo=REPO, tag="v0.3.0", dmg=dmg, appcast=feed, info_path=info)
    assert any(call[:2] == ("release", "create") for call in calls) is not existing_draft
    upload = next(call for call in calls if call[:2] == ("release", "upload"))
    assert "--clobber" in upload and str(dmg) in upload and str(feed) in upload
    patch = [call for call in calls if call[:2] == ("api", "-X")][0]
    assert patch[2:4] == ("PATCH", "repos/zwh8800/turing-desk-pet/releases/7")
    assert "draft=false" in patch and "make_latest=true" in patch
    assert calls.index(patch) == len(calls) - 1


def test_release_stops_before_publish_when_remote_assets_do_not_match(tmp_path, monkeypatch):
    info, dmg, feed = release_fixture(tmp_path)
    draft_after = {"id": 7, "draft": True, "tag_name": "v0.3.0", "assets": [
        {"id": 1, "name": dmg.name, "size": dmg.stat().st_size},
        {"id": 2, "name": "appcast.xml", "size": feed.stat().st_size},
    ]}
    release_values = iter([None, draft_after])
    monkeypatch.setattr(publish, "_release_by_tag", lambda repo, tag: next(release_values))
    calls = []
    monkeypatch.setattr(publish, "_gh", lambda *args, **kwargs: (calls.append(args), subprocess.CompletedProcess(args, 0, "", ""))[1])
    monkeypatch.setattr(publish, "_download_asset", lambda repo, asset_id, destination: destination.write_bytes(b"tampered"))
    with pytest.raises(ValueError, match="与本地文件不一致"):
        publish.release(repo=REPO, tag="v0.3.0", dmg=dmg, appcast=feed, info_path=info)
    assert not any(call[:2] == ("api", "-X") for call in calls)
