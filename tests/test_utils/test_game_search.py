import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from utils import epic_install, game_search as search


def game(tmp, subdir):
    path = tmp / subdir / "StarRail.exe"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch()
    return str(path)


def test_search_order_filter_dedup_and_epic_owner(tmp_path, monkeypatch):
    monkeypatch.setattr(search, "sys", SimpleNamespace(platform="win32"))
    paths = {key: game(tmp_path, key) for key in ("configured", "running", "cn", "global", "default", "menu", "epic/Game")}
    epic_second = game(tmp_path, "first-channel")
    other_epic = game(tmp_path, "second-channel/custom/bin")
    records = [(str(tmp_path / "epic"), "app", ""), (str(tmp_path / "first-channel"), "a", ""),
               (str(tmp_path / "second-channel"), "b", "custom/bin/StarRail.exe")]
    monkeypatch.setattr(search, "installation_records", lambda: records)
    duplicate = paths["configured"].upper().replace(os.sep, "/")
    isfile = os.path.isfile
    monkeypatch.setattr(search.os.path, "isfile", lambda path: path == duplicate or isfile(path))
    monkeypatch.setattr(search, "_running_paths", lambda: [duplicate, paths["running"], epic_second])
    monkeypatch.setattr(search, "_hoyoplay_paths", lambda: [paths["cn"], paths["global"], "missing"])
    monkeypatch.setattr(search, "_default_path", lambda: paths["default"])
    monkeypatch.setattr(search, "_start_menu_path", lambda: paths["menu"])
    assert search.search_games(paths["configured"]) == [
        search.Found(paths["configured"], "configured"), search.Found(paths["running"], "running"),
        search.Found(epic_second, "epic"), search.Found(paths["cn"], "hoyoplay"),
        search.Found(paths["global"], "hoyoplay"), search.Found(paths["default"], "default"),
        search.Found(paths["menu"], "start_menu"), search.Found(paths["epic/Game"], "epic"),
        search.Found(other_epic, "epic")]


@pytest.mark.parametrize("broken", ["_running_paths", "_hoyoplay_paths", "_default_path", "_start_menu_path", "installation_records"])
def test_bad_source_does_not_hide_others(tmp_path, monkeypatch, broken):
    monkeypatch.setattr(search, "sys", SimpleNamespace(platform="win32"))
    for name in ("_running_paths", "_hoyoplay_paths", "_default_path", "_start_menu_path", "installation_records"):
        if name in ("_default_path", "_start_menu_path"):
            result = game(tmp_path, name)
        elif name == "installation_records":
            result = []
        else:
            result = [game(tmp_path, name)]
        monkeypatch.setattr(search, name, Mock(side_effect=OSError("denied")) if name == broken else Mock(return_value=result))
    found = search.search_games(game(tmp_path, "configured"))
    assert len(found) == (5 if broken == "installation_records" else 4)
    assert found[0].source == "configured"


def test_manifest_conflict_and_non_windows(tmp_path, monkeypatch):
    monkeypatch.setattr(search, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setenv("PROGRAMDATA", str(tmp_path))
    directory = tmp_path / "Epic/EpicGamesLauncher/Data/Manifests"
    directory.mkdir(parents=True)
    root = r"D:\Epic\TestInstall"
    path = root + r"\Game\StarRail.exe"
    for i in (1, 2):
        (directory / f"{i}.item").write_text(json.dumps({"InstallLocation": root, "AppName": str(i)}), encoding="utf-8")
        assert search.epic_managed(path) == (i == 1)
    with pytest.raises(epic_install.EpicLaunchError):
        epic_install.find_epic_install(path)
    monkeypatch.setattr(search, "sys", SimpleNamespace(platform="linux"))
    reader = Mock(side_effect=AssertionError)
    monkeypatch.setattr(search, "installation_records", reader)
    monkeypatch.setattr(search, "_wine_game_path", lambda: None)
    monkeypatch.setenv("HOME", str(tmp_path / "empty-home"))
    assert search.search_games(path) == [] and not search.epic_managed(path)
    reader.assert_not_called()


def test_legacy_detection_accepts_ini_directory_and_keeps_order(tmp_path, monkeypatch):
    monkeypatch.setattr(search, "sys", SimpleNamespace(platform="win32"))
    config = SimpleNamespace(game_path=str(tmp_path / "missing"), set_value=Mock())
    detected = tmp_path / "old-install"
    detected.mkdir()
    ini = tmp_path / "Star Rail" / "config.ini"
    ini.parent.mkdir()
    ini.write_text(f"game_install_path={detected}\n", encoding="utf-8")
    monkeypatch.setenv("ProgramFiles", str(tmp_path))
    monkeypatch.setattr(search, "_hoyoplay_path", Mock(return_value=None))
    monkeypatch.setattr(search, "_start_menu_path", Mock(side_effect=AssertionError))
    search.detect_game_path(config)
    config.set_value.assert_called_once_with("game_path", str(detected / "StarRail.exe"))
    config.game_path = game(tmp_path, "existing")
    search.detect_game_path(config)
    search._hoyoplay_path.assert_called_once()
    search._start_menu_path.assert_not_called()


def test_wine_detection_prefers_launcher_config(tmp_path, monkeypatch):
    monkeypatch.setattr(search, "sys", SimpleNamespace(platform="linux"))
    monkeypatch.setenv("HOME", str(tmp_path / "empty-home"))
    prefix = tmp_path / ".wine"
    game_dir = prefix / "drive_d" / "Star Rail"
    game_dir.mkdir(parents=True)
    (game_dir / "StarRail.exe").touch()
    launcher_dir = prefix / "drive_c" / "Program Files" / "Star Rail"
    launcher_dir.mkdir(parents=True)
    (launcher_dir / "config.ini").write_text("game_install_path=D:\\Star Rail\\n", encoding="utf-8")
    monkeypatch.setenv("WINEPREFIX", str(prefix))

    config = SimpleNamespace(game_path=str(tmp_path / "missing"), set_value=Mock())
    search.detect_game_path(config)
    config.set_value.assert_called_once_with("game_path", str(game_dir / "StarRail.exe"))
    assert search.launch_method_for_path(str(game_dir / "StarRail.exe")) == "direct"
    assert search.search_games("") == [search.Found(str(game_dir / "StarRail.exe"), "wine")]


def test_wine_detection_falls_back_to_bounded_scan(tmp_path, monkeypatch):
    prefix = tmp_path / "wine"
    deep = prefix / "drive_c" / "Games" / "Star Rail"
    deep.mkdir(parents=True)
    (deep / "StarRail.exe").touch()
    # 超过扫描深度的目录不再展开，也不误报。
    far = prefix / "drive_c" / "a" / "b" / "c" / "d"
    far.mkdir(parents=True)
    (far / "StarRail.exe").touch()
    windows = prefix / "drive_c" / "windows"
    windows.mkdir()
    (windows / "StarRail.exe").touch()
    monkeypatch.setenv("WINEPREFIX", str(prefix))

    assert search._wine_game_paths() == [str(deep / "StarRail.exe")]
    assert search._wine_game_path() == str(deep / "StarRail.exe")


def test_wine_detection_resolves_deep_install_directory(tmp_path, monkeypatch):
    # config.ini 指向超过有界扫描深度的安装目录：只有解析 game_install_path 才能找到。
    monkeypatch.setenv("HOME", str(tmp_path / "empty-home"))
    prefix = tmp_path / ".wine"
    launcher_dir = prefix / "drive_c" / "Program Files" / "Star Rail"
    launcher_dir.mkdir(parents=True)
    install = prefix / "drive_c" / "a" / "b" / "c" / "d" / "Star Rail"
    install.mkdir(parents=True)
    (install / "StarRail.exe").touch()
    (launcher_dir / "config.ini").write_text(
        "game_install_path=C:\\a\\b\\c\\d\\Star Rail\n", encoding="utf-8")
    monkeypatch.setenv("WINEPREFIX", str(prefix))

    assert search._wine_game_paths() == [str(install / "StarRail.exe")]


def test_wine_detection_uses_dosdevices_mapping(tmp_path, monkeypatch):
    # 非 C 盘只有 Wine dosdevices 映射、没有 drive_X 目录时仍能解析安装目录。
    monkeypatch.setenv("HOME", str(tmp_path / "empty-home"))
    prefix = tmp_path / ".wine"
    launcher_dir = prefix / "drive_c" / "Program Files" / "Star Rail"
    launcher_dir.mkdir(parents=True)
    mapped = prefix / "dosdevices" / "d:" / "Star Rail"
    mapped.mkdir(parents=True)
    (mapped / "StarRail.exe").touch()
    (launcher_dir / "config.ini").write_text(
        "game_install_path=D:\\Star Rail\n", encoding="utf-8")
    monkeypatch.setenv("WINEPREFIX", str(prefix))

    assert search._wine_game_paths() == [str(mapped / "StarRail.exe")]


def test_wine_detection_without_prefix(tmp_path, monkeypatch):
    monkeypatch.setenv("WINEPREFIX", str(tmp_path / "absent"))
    assert search._wine_game_paths() == []
    monkeypatch.delenv("WINEPREFIX")
    monkeypatch.setattr(search.os.path, "isdir", lambda path: False)
    assert search._wine_prefix() is None


def flatpak_home(tmp_path, config_text):
    home = tmp_path / "home"
    app_data = (home / ".var" / "app" / "moe.launcher.the-honkers-railway-launcher"
                / "data" / "honkers-railway-launcher")
    app_data.mkdir(parents=True)
    (app_data / "config.json").write_text(config_text, encoding="utf-8")
    return home


@pytest.mark.parametrize("initial_path", ["template", "", None])
def test_flatpak_detection_reads_launcher_config(tmp_path, monkeypatch, initial_path):
    monkeypatch.setattr(search, "sys", SimpleNamespace(platform="linux"))
    monkeypatch.delenv("WINEPREFIX", raising=False)
    game_dir = tmp_path / "Games" / "HSR"
    game_dir.mkdir(parents=True)
    (game_dir / "StarRail.exe").touch()
    home = flatpak_home(tmp_path, json.dumps({
        "game": {"path": {"global": str(game_dir), "china": str(tmp_path / "absent")}},
    }))
    # Windows 上 expanduser("~") 读取 USERPROFILE 而不是 HOME。
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))

    default = str(tmp_path / "template" / "StarRail.exe")
    config = SimpleNamespace(game_path=default if initial_path == "template" else initial_path,
                             game_launch_method="direct", _account_defaults={"game_path": default},
                             set_value=Mock(), set_values=Mock())
    search.detect_game_path(config)
    config.set_values.assert_called_once_with({
        "game_path": str(game_dir / "StarRail.exe"),
        "game_launch_method": "flatpak",
    })
    config.set_value.assert_not_called()
    assert search.launch_method_for_path(str(game_dir / "StarRail.exe")) == "flatpak"
    assert search.search_games("") == [search.Found(str(game_dir / "StarRail.exe"), "flatpak")]
    assert search.search_games(str(game_dir / "StarRail.exe")) == [
        search.Found(str(game_dir / "StarRail.exe"), "flatpak")
    ]


@pytest.mark.parametrize("method", ["direct", "epic"])
def test_flatpak_detection_keeps_explicit_launch_method(tmp_path, monkeypatch, method):
    monkeypatch.setattr(search, "sys", SimpleNamespace(platform="linux"))
    monkeypatch.delenv("WINEPREFIX", raising=False)
    game_dir = tmp_path / "Games" / "HSR"
    game_dir.mkdir(parents=True)
    (game_dir / "StarRail.exe").touch()
    home = flatpak_home(tmp_path, json.dumps({"game": {"path": {"global": str(game_dir)}}}))
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))

    config = SimpleNamespace(game_path=str(tmp_path / "old" / "StarRail.exe"), game_launch_method=method,
                             set_value=Mock(), set_values=Mock())
    search.detect_game_path(config)
    config.set_value.assert_called_once_with("game_path", str(game_dir / "StarRail.exe"))
    config.set_values.assert_not_called()


def test_flatpak_detection_survives_broken_config(tmp_path, monkeypatch):
    home = flatpak_home(tmp_path, "{not json")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    assert search._flatpak_game_paths() == []
    config_path = (tmp_path / "home" / ".var" / "app" / "moe.launcher.the-honkers-railway-launcher"
                   / "data" / "honkers-railway-launcher" / "config.json")
    config_path.write_text(json.dumps({"game": {"path": {"global": 5, "china": None}}}),
                           encoding="utf-8")
    assert search._flatpak_game_paths() == []


def test_flatpak_launch_mismatch_checks_edition(tmp_path, monkeypatch):
    game_dir = tmp_path / "Games" / "Global"
    other_dir = tmp_path / "Games" / "China"
    for directory in (game_dir, other_dir):
        directory.mkdir(parents=True)
        (directory / "StarRail.exe").touch()
    home = flatpak_home(tmp_path, json.dumps({
        "launcher": {"edition": "global"},
        "game": {"path": {"global": str(game_dir), "china": str(other_dir)}},
    }))
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))

    assert search.flatpak_launch_mismatch(str(game_dir / "StarRail.exe")) is None
    message = search.flatpak_launch_mismatch(str(other_dir / "StarRail.exe"))
    assert message and str(game_dir) in message and str(other_dir) in message
    # 启动器配置缺失时不提示，由启动器自行决定。
    monkeypatch.setenv("HOME", str(tmp_path / "no-home"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "no-home"))
    assert search.flatpak_launch_mismatch(str(other_dir / "StarRail.exe")) is None
    assert search.flatpak_launch_mismatch("") is None


def test_flatpak_launch_mismatch_resolves_symlinked_directory(tmp_path, monkeypatch):
    game_dir = tmp_path / "Games" / "Global"
    game_dir.mkdir(parents=True)
    (game_dir / "StarRail.exe").touch()
    link_root = tmp_path / "dosdevices"
    link_root.mkdir()
    link_dir = link_root / "z"
    try:
        link_dir.symlink_to(game_dir, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("当前平台不允许创建目录符号链接")
    home = flatpak_home(tmp_path, json.dumps({
        "launcher": {"edition": "global"},
        "game": {"path": {"global": str(game_dir)}},
    }))
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))

    assert search.flatpak_launch_mismatch(str(link_dir / "StarRail.exe")) is None


def test_wine_detection_wins_over_flatpak(tmp_path, monkeypatch):
    monkeypatch.setattr(search, "sys", SimpleNamespace(platform="linux"))
    monkeypatch.delenv("WINEPREFIX", raising=False)
    home = tmp_path / "home"
    wine_game_dir = home / ".wine" / "drive_c" / "Games" / "HSR"
    wine_game_dir.mkdir(parents=True)
    (wine_game_dir / "StarRail.exe").touch()
    flatpak_game_dir = tmp_path / "flatpak-game"
    flatpak_game_dir.mkdir()
    (flatpak_game_dir / "StarRail.exe").touch()
    app_data = (home / ".var" / "app" / "moe.launcher.the-honkers-railway-launcher"
                / "data" / "honkers-railway-launcher")
    app_data.mkdir(parents=True)
    (app_data / "config.json").write_text(
        json.dumps({"game": {"path": {"global": str(flatpak_game_dir)}}}), encoding="utf-8")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))

    config = SimpleNamespace(game_path=str(tmp_path / "missing"), set_value=Mock())
    search.detect_game_path(config)
    config.set_value.assert_called_once_with("game_path", str(wine_game_dir / "StarRail.exe"))


def test_shortcut_and_registry_adapters(tmp_path, monkeypatch):
    monkeypatch.setenv("ProgramData", str(tmp_path))
    path = game(tmp_path, "actual")
    shortcut = tmp_path / "Microsoft/Windows/Start Menu/Programs/崩坏：星穹铁道/崩坏：星穹铁道.lnk"
    shortcut.parent.mkdir(parents=True)
    shortcut.touch()
    (tmp_path / "config.ini").write_text(f"game_install_path={os.path.dirname(path)}\n", encoding="utf-8")
    monkeypatch.setitem(sys.modules, "pylnk3", SimpleNamespace(Lnk=lambda _: SimpleNamespace(work_dir=str(tmp_path))))
    assert search._start_menu_path() == path
    registry = SimpleNamespace(get_game_path=Mock(side_effect=OSError), get_launcher_path=Mock(return_value=path))
    monkeypatch.setitem(sys.modules, "utils.registry.star_rail_setting", registry)
    config = SimpleNamespace(launcher_path="", set_value=Mock())
    assert search._hoyoplay_path() is None
    assert search.detect_launcher_path(config)
    config.set_value.assert_called_once_with("launcher_path", path)
    config.launcher_path = path
    search.detect_launcher_path(config)
    registry.get_launcher_path.assert_called_once()
    config.launcher_path = ""
    registry.get_launcher_path.side_effect = PermissionError
    assert search.detect_launcher_path(config) is False


def test_running_filter_and_both_registry_servers(tmp_path, monkeypatch):
    import psutil
    import importlib.util

    winreg = SimpleNamespace(HKEY_CURRENT_USER=1)
    monkeypatch.setitem(sys.modules, "winreg", winreg)
    spec = importlib.util.spec_from_file_location("fake_registry_game_paths", Path(__file__).resolve().parents[2] / "utils/registry/star_rail_setting.py")
    registry = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(registry)
    paths = [game(tmp_path, region) for region in ("cn", "global")]
    reader = Mock(side_effect=[os.path.dirname(p) for p in paths])
    monkeypatch.setattr(registry, "read_registry_value", reader)
    assert list(registry.game_paths()) == paths
    reader.side_effect = [PermissionError(), os.path.dirname(paths[1])]
    assert list(registry.game_paths(skip_errors=True)) == paths[1:]
    reader.side_effect = PermissionError()
    with pytest.raises(PermissionError):
        registry.get_game_path()
    monkeypatch.setattr(psutil, "process_iter", lambda attrs: [
        SimpleNamespace(info={"name": "helper.exe", "exe": paths[0]}),
        SimpleNamespace(info={"name": "STARRAIL.EXE", "exe": paths[1]})])
    assert list(search._running_paths()) == paths[1:]


@pytest.mark.skipif(sys.platform != "win32", reason="Windows 配置初始化")
@pytest.mark.parametrize("auto,deferred,expected", [(True, False, ["game", "launcher"]), (True, True, []), (False, False, [])])
def test_config_import_retains_detection_order_and_worker_deferral(tmp_path, monkeypatch, auto, deferred, expected):
    import runpy
    from module.accounts import runtime

    fake = SimpleNamespace(auto_set_game_path_enable=auto, python_exe_path=sys.executable, version="test", set_value=Mock())
    monkeypatch.setitem(sys.modules, "module.config.config", SimpleNamespace(Config=lambda *_: fake))
    monkeypatch.setattr(runtime, "defer_path_detection", lambda config: deferred)
    monkeypatch.setenv("ProgramData", str(tmp_path))
    calls = []
    monkeypatch.setattr(search, "detect_game_path", lambda config: calls.append("game"))
    monkeypatch.setattr(search, "detect_launcher_path", lambda config: calls.append("launcher"))
    runpy.run_path("module/config/__init__.py")
    assert calls == expected


@pytest.mark.skipif(sys.platform != "linux", reason="Linux 配置初始化")
@pytest.mark.parametrize("auto,deferred,expected", [(True, False, ["game"]), (True, True, []), (False, False, [])])
def test_config_import_detects_game_path_without_launcher(monkeypatch, auto, deferred, expected):
    import runpy
    from module.accounts import runtime

    fake = SimpleNamespace(auto_set_game_path_enable=auto, python_exe_path=sys.executable, version="test", set_value=Mock())
    monkeypatch.setitem(sys.modules, "module.config.config", SimpleNamespace(Config=lambda *_: fake))
    monkeypatch.setattr(runtime, "defer_path_detection", lambda config: deferred)
    # 无头环境下配置导入会补设云游戏环境变量，清理以免泄漏到其它测试。
    monkeypatch.delenv("MARCH7TH_CLOUD_GAME_ENABLE", raising=False)
    calls = []
    monkeypatch.setattr(search, "detect_game_path", lambda config: calls.append("game"))
    monkeypatch.setattr(search, "detect_launcher_path", lambda config: calls.append("launcher"))
    runpy.run_path("module/config/__init__.py")
    assert calls == expected


@pytest.mark.skipif(sys.platform != "linux", reason="Linux 配置初始化")
@pytest.mark.parametrize("display", [None, ":0"])
def test_config_import_defaults_cloud_without_display(monkeypatch, display):
    # 无图形会话的 Linux 保持云游戏默认值；有会话时默认本地。
    import runpy

    fake = SimpleNamespace(auto_set_game_path_enable=False, python_exe_path=sys.executable,
                           version="test", set_value=Mock())
    monkeypatch.setitem(sys.modules, "module.config.config", SimpleNamespace(Config=lambda *_: fake))
    monkeypatch.delenv("MARCH7TH_CLOUD_GAME_ENABLE", raising=False)
    if display is None:
        monkeypatch.delenv("DISPLAY", raising=False)
    else:
        monkeypatch.setenv("DISPLAY", display)
    runpy.run_path("module/config/__init__.py")
    if display is None:
        assert os.environ.get("MARCH7TH_CLOUD_GAME_ENABLE") == "true"
    else:
        assert os.environ.get("MARCH7TH_CLOUD_GAME_ENABLE") is None
