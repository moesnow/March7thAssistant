"""Epic 安装记录：新版客户端清单、卸载注册表与旧版清单。"""
import json
import sys
from types import SimpleNamespace

import pytest

from utils import epic_install as epic

ROOT = r"D:\Epic Games\HonkaiStarRail"
GAME = ROOT + r"\games\Star Rail Games\StarRail.exe"
APP_ID = "namespace:item:artifact"
EXPECTED = (ROOT.lower(), APP_ID)


def client_record(**changes):
    return {"installationId": "ID", "complete": True, "dir": ROOT, "namespace": "namespace", "itemId": "item",
            "artifactId": "artifact", "launchExecutable": "launcher_epic.exe", **changes}


@pytest.fixture
def sources(tmp_path, monkeypatch):
    """隔离本机 Epic 数据，返回三种来源的写入函数。"""
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    monkeypatch.setenv("PROGRAMDATA", str(tmp_path / "data"))
    registry = {}

    class Key:
        def __init__(self, values):
            self.values = values

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

    def open_key(parent, name):
        if isinstance(parent, Key):
            if isinstance(registry[name], OSError):
                raise registry[name]
            return Key(registry[name])
        if not registry:
            raise FileNotFoundError(name)
        return Key(None)

    def enum_key(_, index):
        if index >= len(registry):
            raise OSError("no more data")
        return list(registry)[index]

    def query(key, name):
        if name not in key.values:
            raise FileNotFoundError(name)
        return key.values[name], 1

    monkeypatch.setitem(sys.modules, "winreg", SimpleNamespace(
        HKEY_CURRENT_USER=object(), OpenKey=open_key, EnumKey=enum_key, QueryValueEx=query))

    def client(*lines):
        path = tmp_path / "local/com.epicgames.eglv2/installations.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"\n".join(line if isinstance(line, bytes) else json.dumps(line).encode() for line in lines))

    def legacy(name, **item):
        path = tmp_path / "data/Epic/EpicGamesLauncher/Data/Manifests" / f"{name}.item"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(item), encoding="utf-8")

    return SimpleNamespace(client=client, legacy=legacy, registry=registry)


def test_no_epic_data(sources):
    assert epic.find_epic_install(GAME) is None


def test_client_file_with_header_addon_and_broken_lines(sources):
    sources.client({"version": 1, "writtenAt": "now", "entries": 3}, b"", b"{", b"\xff\xfe", b"[]", b"null",
                   client_record(installationId="NODIR", dir=None), client_record(installationId="RELATIVE", dir="relative"),
                   client_record(installationId="NOAPP", artifactId=""), client_record(installationId=[]),
                   client_record(installationId="OTHER", dir=ROOT + "Other", artifactId="other"),
                   client_record(),
                   client_record(installationId="DLC", artifactId="dlc", parentInstallationId="ID", launchExecutable=None))
    assert epic.find_epic_install(GAME) == EXPECTED
    assert (ROOT, APP_ID, "launcher_epic.exe") in list(epic.installation_records())


def test_client_record_with_pending_update_is_still_installed(sources):
    # 有待安装更新时 complete 为 false，但游戏仍可由 Epic 启动。
    sources.client(client_record(complete=False, pendingVersion="2"))
    assert epic.find_epic_install(GAME) == EXPECTED


def test_client_file_with_bom(sources):
    sources.client(b"\xef\xbb\xbf" + json.dumps(client_record()).encode())
    assert epic.find_epic_install(GAME) == EXPECTED


def test_overlapping_client_records_are_rejected(sources):
    sources.client(client_record(), client_record(installationId="OVERLAP", dir=ROOT + r"\games", artifactId="overlap"))
    with pytest.raises(epic.EpicLaunchError, match="多个 Epic 安装记录"):
        epic.find_epic_install(GAME)


def test_deleted_client_record_releases_directory(sources):
    # 卸载时先改写为 complete=false，再追加不含目录的删除记录；之后同一目录可能装入其他版本。
    removed = client_record(), client_record(complete=False), {"installationId": "ID", "deleted": True}
    sources.client(*removed)
    assert epic.find_epic_install(GAME) is None
    sources.client(*removed, client_record(installationId="NEW", artifactId="new"))
    assert epic.find_epic_install(GAME) == (ROOT.lower(), "namespace:item:new")
    sources.client(*removed, client_record())
    assert epic.find_epic_install(GAME) == EXPECTED


def test_moved_client_record_uses_latest_directory(sources):
    sources.client(client_record(dir=r"C:\Old"), client_record())
    assert epic.find_epic_install(r"C:\Old\StarRail.exe") is None
    assert epic.find_epic_install(GAME) == EXPECTED


@pytest.mark.parametrize("client_lines", [None, [b"{"], [{"version": 2}]])
def test_registry_used_when_client_file_has_no_match(sources, client_lines):
    if client_lines:
        sources.client(*client_lines)
    sources.registry.update({
        "OtherProgram": {"InstallLocation": ROOT, "EpicAppId": "wrong"},
        "EpicGames-denied": PermissionError("denied"),
        "EpicGames-old": {"InstallLocation": ROOT},
        "EpicGames-number": {"InstallLocation": 1, "EpicAppId": APP_ID},
        "EpicGames-artifact": {"InstallLocation": ROOT, "EpicAppId": APP_ID}})
    assert epic.find_epic_install(GAME) == EXPECTED


def test_same_directory_uses_newest_source_only(sources):
    # 旧清单可能残留或缺少目录信息，不能与新版记录冲突。
    sources.client(client_record())
    sources.registry["EpicGames-stale"] = {"InstallLocation": ROOT.upper(), "EpicAppId": "stale"}
    sources.legacy("stale", InstallLocation=ROOT + "\\", AppName="artifact")
    assert epic.find_epic_install(GAME) == EXPECTED


def test_legacy_only_directory_is_kept_beside_client_records(sources):
    sources.client(client_record(dir=r"C:\Other", artifactId="other"))
    sources.legacy("game", InstallLocation=ROOT, AppName="artifact", CatalogNamespace="namespace", CatalogItemId="item")
    assert epic.find_epic_install(GAME) == EXPECTED


def test_without_windows_registry_or_local_app_data(sources, monkeypatch):
    monkeypatch.setitem(sys.modules, "winreg", None)
    monkeypatch.delenv("LOCALAPPDATA")
    sources.legacy("game", InstallLocation=ROOT, AppName="artifact")
    assert epic.find_epic_install(GAME) == (ROOT.lower(), "artifact")
