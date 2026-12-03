# coding:utf-8
"""命令行/定时任务更新入口：托盘最小化状态应传递给更新器的回归测试。

GUI 处于托盘最小化状态时通过环境变量 MARCH7TH_START_MINIMIZED_TO_TRAY
告知任务子进程，更新完成后应保持最小化到托盘。
"""
from unittest.mock import Mock

import pytest

from module.update.version_check import VersionCheckError
from tasks import version as version_task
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
    monkeypatch.setattr(app_update, "check_for_update", Mock(side_effect=VersionCheckError("HTTP 403")))
    start_updater = Mock()
    monkeypatch.setattr(app_update.subprocess, "Popen", start_updater)

    with pytest.raises(SystemExit) as error:
        app_update.start()

    assert error.value.code == 1
    start_updater.assert_not_called()


@pytest.mark.parametrize("source, custom_url", [
    ("GhFast", ""),
    ("Custom", "https://mirror.example.com"),
    ("MirrorChyan", ""),
])
def test_cli_update_uses_configured_source_without_fallback(monkeypatch, source, custom_url):
    fake_cfg = Mock(
        update_source=source,
        mirrorchyan_cdk="cdk-123",
        update_prerelease_enable=True,
        update_full_enable=False,
        custom_update_source=custom_url,
    )
    monkeypatch.setattr(app_update, "cfg", fake_cfg)
    check = Mock(return_value=None)
    monkeypatch.setattr(app_update, "check_for_update", check)

    app_update.start()

    check.assert_called_once_with(
        source,
        "cdk-123",
        True,
        full=False,
        mirrorchyan_fallback=False,
        custom_url=custom_url,
    )


@pytest.mark.parametrize("source, custom_url", [
    ("GhFast", ""),
    ("Custom", "https://mirror.example.com"),
    ("MirrorChyan", ""),
])
def test_loop_version_check_uses_configured_source_without_fallback(monkeypatch, source, custom_url):
    fake_cfg = Mock(
        check_update=True,
        update_source=source,
        mirrorchyan_cdk="cdk-123",
        update_prerelease_enable=False,
        update_full_enable=False,
        custom_update_source=custom_url,
        version="v2026.10.16",
    )
    monkeypatch.setattr(version_task, "cfg", fake_cfg)
    check = Mock(return_value=None)
    monkeypatch.setattr(version_task, "check_for_update", check)

    version_task.start()

    check.assert_called_once_with(
        source=source,
        cdk="cdk-123",
        prerelease=False,
        full=False,
        mirrorchyan_fallback=False,
        custom_url=custom_url,
    )
