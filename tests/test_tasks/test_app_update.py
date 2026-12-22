# coding:utf-8
"""命令行/定时任务更新入口：托盘最小化状态应传递给更新器的回归测试。

GUI 处于托盘最小化状态时通过环境变量 MARCH7TH_START_MINIMIZED_TO_TRAY
告知任务子进程，更新完成后应保持最小化到托盘。
"""
from unittest.mock import Mock

import pytest

from module.update.version_check import VersionCheckError
from tasks.version import app_update


class TestStartMinimizedToTray:
    def test_env_one(self, monkeypatch):
        monkeypatch.setenv("MARCH7TH_START_MINIMIZED_TO_TRAY", "1")
        assert app_update.start_minimized_to_tray() is True

    def test_env_true(self, monkeypatch):
        monkeypatch.setenv("MARCH7TH_START_MINIMIZED_TO_TRAY", "true")
        assert app_update.start_minimized_to_tray() is True

    def test_env_true_case_insensitive(self, monkeypatch):
        monkeypatch.setenv("MARCH7TH_START_MINIMIZED_TO_TRAY", "TRUE")
        assert app_update.start_minimized_to_tray() is True

    def test_env_zero(self, monkeypatch):
        monkeypatch.setenv("MARCH7TH_START_MINIMIZED_TO_TRAY", "0")
        assert app_update.start_minimized_to_tray() is False

    def test_env_missing(self, monkeypatch):
        monkeypatch.delenv("MARCH7TH_START_MINIMIZED_TO_TRAY", raising=False)
        assert app_update.start_minimized_to_tray() is False


def test_detection_failure_returns_nonzero_exit_code(monkeypatch):
    monkeypatch.setattr(app_update, "supports_in_app_update", lambda platform=None: True)
    monkeypatch.setattr(app_update, "check_for_update", Mock(side_effect=VersionCheckError("HTTP 403")))
    start_updater = Mock()
    monkeypatch.setattr(app_update.subprocess, "Popen", start_updater)

    with pytest.raises(SystemExit) as error:
        app_update.start()

    assert error.value.code == 1
    start_updater.assert_not_called()


@pytest.mark.parametrize("deep", [False, True])
def test_cli_update_launches_updater_with_runtime_path(tmp_path, monkeypatch, deep):
    import os
    import shutil
    import sys
    from module.update.extractor import to_windows_long_path
    from module.update.version_check import UpdateInfo

    if deep and sys.platform != "win32":
        pytest.skip("Windows 扩展路径")
    install = tmp_path / "星铁 安装"
    if deep:
        install = install.joinpath(*["a" * 50 for _ in range(5)])
    updater = str(install / "March7th Updater.exe")
    os.makedirs(to_windows_long_path(str(install)), exist_ok=True)
    try:
        with open(to_windows_long_path(updater), "wb") as stream:
            stream.write(b"")
        orig_abspath = os.path.abspath
        monkeypatch.setattr(
            os.path,
            "abspath",
            lambda path: to_windows_long_path(updater) if path == "./March7th Updater.exe" else orig_abspath(path),
        )
        info = UpdateInfo(
            source="GitHub",
            url="https://example.com/pkg.7z",
            file_name="pkg.7z",
            version="v9.9.9",
            sha256="a" * 64,
        )
        monkeypatch.setattr(app_update, "supports_in_app_update", lambda platform=None: True)
        monkeypatch.setattr(app_update, "check_for_update", Mock(return_value=info))
        popen = Mock()
        monkeypatch.setattr(app_update.subprocess, "Popen", popen)

        with pytest.raises(SystemExit) as error:
            app_update.start()

        assert error.value.code == 0
        popen.assert_called_once()
        launched = popen.call_args.args[0]
        if sys.platform == "win32":
            assert (len(updater) >= 260) is deep
            expected = to_windows_long_path(updater) if deep else updater
        else:
            expected = updater
        assert launched[0] == expected
    finally:
        shutil.rmtree(to_windows_long_path(str(tmp_path / "星铁 安装")), ignore_errors=True)
