"""Linux 自动游戏路径识别：只保存核实存在、确属游戏的 StarRail.exe。

Wine 下 proc.exe() 常是 wine/preloader 加载器而非游戏本体，
直接写回 game_path 会让下一轮把 Wine 自己当游戏启动。
"""

from types import SimpleNamespace

import pytest

import tasks.game as game_task
from module.game import linux


class FakeProc:
    def __init__(self, exe=None, cmdline=()):
        self._exe = exe
        self._cmdline = list(cmdline)

    def exe(self):
        if self._exe is None:
            raise OSError("no exe")
        return self._exe

    def cmdline(self):
        return list(self._cmdline)


@pytest.fixture
def linux_platform(monkeypatch):
    monkeypatch.setattr(game_task.sys, "platform", "linux")


def test_get_process_path_prefers_verified_game_exe(linux_platform, tmp_path, monkeypatch):
    game = tmp_path / "games" / "StarRail.exe"
    game.parent.mkdir(parents=True)
    game.touch()
    wine = tmp_path / "usr" / "bin" / "wine"
    wine.parent.mkdir(parents=True)
    wine.touch()

    procs = [
        # exe() 是 wine 加载器，命令行里才有真正的游戏路径。
        FakeProc(exe=str(wine), cmdline=(str(wine), str(game))),
    ]
    monkeypatch.setattr(linux, "find_game_processes", lambda name: procs)
    assert game_task.get_process_path("StarRail") == str(game)


def test_get_process_path_rejects_unverified_paths(linux_platform, tmp_path, monkeypatch):
    missing = tmp_path / "gone" / "StarRail.exe"
    wine = tmp_path / "wine"
    wine.touch()
    procs = [
        FakeProc(exe=str(wine), cmdline=(str(wine), str(missing))),
        FakeProc(exe=None, cmdline=(str(wine),)),
    ]
    monkeypatch.setattr(linux, "find_game_processes", lambda name: procs)
    # 无法确认游戏本体时返回 None，由调用方保留原配置。
    assert game_task.get_process_path("StarRail") is None


def test_get_process_path_without_processes(linux_platform, monkeypatch):
    monkeypatch.setattr(linux, "find_game_processes", lambda name: [])
    assert game_task.get_process_path("StarRail") is None


def test_get_process_path_maps_wine_windows_path(linux_platform, tmp_path, monkeypatch):
    prefix = tmp_path / "prefix"
    game = prefix / "drive_c" / "Games" / "StarRail.exe"
    game.parent.mkdir(parents=True)
    game.touch()
    monkeypatch.setenv("WINEPREFIX", str(prefix))
    procs = [FakeProc(exe=str(tmp_path / "wine"), cmdline=("wine", r"C:\Games\StarRail.exe"))]
    monkeypatch.setattr(linux, "find_game_processes", lambda name: procs)
    assert game_task.get_process_path("StarRail") == str(game)
