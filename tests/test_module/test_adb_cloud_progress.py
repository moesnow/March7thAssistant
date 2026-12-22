"""使用实机队列布局校验只读日志，未知进度不影响继续等待。"""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from module.game.adb_cloud import _Text
from module.game import adb_cloud_progress as progress
from utils.pause import RunStopRequested, pause_ctl


def text(value, x=408, y=321, width=430):
    return _Text(value, x, y, x + width, y + 24)


@pytest.fixture
def reporter(monkeypatch):
    clock = SimpleNamespace(now=0.0)
    logger = Mock()
    monkeypatch.setattr(progress, "time", SimpleNamespace(monotonic=lambda: clock.now))
    monkeypatch.setattr(progress, "log", logger)
    return SimpleNamespace(clock=clock, log=logger, progress=progress.CloudQueueProgress())


@pytest.mark.parametrize("rows,expected", [
    ([text("预估排队时间30分钟以上，建议开拓者错峰进行游戏～")],
     "预估排队时间30分钟以上，建议开拓者错峰进行游戏～"),
    ([text("预计等待时间", 568, 288, 134), text("20~30分钟", 566, 350, 120)],
     "预计等待时间，20～30分钟"),
    ([text("前方还有 28 人", 396, 182, 250)], "前方还有28人"),
    ([text("云端正在扩容，稍后安排进入")], "云端正在扩容，稍后安排进入"),
    ([text("等待 00:25")], "等待00:25"),
])
def test_observed_and_unknown_progress_wording_is_reported(reporter, rows, expected):
    reporter.progress.observe(rows)
    reporter.log.info.assert_called_once_with(f"ADB 云 App 排队进度：{expected}")
    reporter.log.error.assert_not_called()
    reporter.log.warning.assert_not_called()


def test_spinning_header_advertising_and_buttons_are_not_progress(reporter):
    reporter.progress.observe([text("排队中..", 394, 144),
                               text("C云服务器资源紧张，请您耐心等待.", 396, 182),
                               text("预估排队时间30分钟以上"),
                               text("购买礼包赠送30分钟", 413, 400),
                               text("边排边看", 888, 316, 20),
                               text("去加速", 746, 460, 63),
                               text("退出排队", 577, 554, 91)])
    reporter.log.info.assert_called_once_with("ADB 云 App 排队进度：预估排队时间30分钟以上")


def test_changes_need_confirmation_and_unchanged_progress_has_a_heartbeat(reporter):
    current = [text("预计等待30分钟以上")]
    changed = [text("预计等待20~30分钟")]
    reporter.progress.observe(current)
    reporter.clock.now = 2
    reporter.progress.observe(changed)
    reporter.clock.now = 4
    reporter.progress.observe(current)
    assert reporter.log.info.call_count == 1
    for instant in (8, 9):
        reporter.clock.now = instant
        reporter.progress.observe(changed)
    assert reporter.log.info.call_count == 1
    reporter.clock.now = 10
    reporter.progress.observe(changed)
    assert reporter.log.info.call_count == 2
    reporter.clock.now = 12
    reporter.progress.observe([text("预计等待20～30分钟")])
    assert reporter.log.info.call_count == 2
    reporter.clock.now = 70
    reporter.progress.observe(changed)
    assert [call.args[0] for call in reporter.log.info.call_args_list] == [
        "ADB 云 App 排队进度：预计等待30分钟以上",
        "ADB 云 App 排队进度：预计等待20～30分钟",
        "ADB 云 App 仍在排队：预计等待20～30分钟",
    ]


def test_missing_or_unlocated_progress_uses_periodic_queue_status(reporter):
    reporter.progress.observe([])
    reporter.clock.now = 59
    reporter.progress.heartbeat()
    reporter.log.info.assert_not_called()
    reporter.clock.now = 60
    reporter.progress.heartbeat()
    reporter.log.info.assert_called_once_with("ADB 云 App 仍在排队，等待进度更新")
    reporter.clock.now = 120
    reporter.progress.observe([text("另一种未知布局中的提示", 10, 20, 100)])
    assert reporter.log.info.call_count == 2
    reporter.log.error.assert_not_called()
    reporter.log.warning.assert_not_called()


def test_old_progress_is_not_presented_as_a_current_reading(reporter):
    reporter.progress.observe([text("预计等待10~20分钟")])
    reporter.clock.now = 60
    reporter.progress.heartbeat()
    assert reporter.log.info.call_args.args == ("ADB 云 App 仍在排队，等待进度更新",)


def test_observer_failure_is_local_and_later_reads_can_recover(reporter, monkeypatch):
    read = progress._progress_text
    monkeypatch.setattr(progress, "_progress_text", Mock(side_effect=ValueError("未见过的格式")))
    reporter.progress.observe([text("未知文案")])
    reporter.log.info.assert_not_called()
    reporter.log.error.assert_not_called()
    reporter.log.warning.assert_not_called()
    monkeypatch.setattr(progress, "_progress_text", read)
    reporter.clock.now = 2
    reporter.progress.observe([text("云端准备中，稍后进入")])
    reporter.log.info.assert_called_once_with("ADB 云 App 排队进度：云端准备中，稍后进入")


@pytest.mark.parametrize("method", ["observe", "heartbeat"])
def test_stop_is_not_swallowed_by_optional_reporting(reporter, monkeypatch, method):
    monkeypatch.setattr(pause_ctl, "_enabled", True)
    monkeypatch.setattr(pause_ctl, "_stop_requested", True)
    with pytest.raises(RunStopRequested):
        getattr(reporter.progress, method)([text("未知文案")]) if method == "observe" else reporter.progress.heartbeat()
    reporter.log.info.assert_not_called()


def test_log_write_failure_does_not_abort_waiting(reporter):
    reporter.log.info.side_effect = OSError("日志文件暂时不可写")
    reporter.progress.observe([text("预计等待10分钟")])
    reporter.clock.now = 60
    reporter.progress.heartbeat()
    reporter.log.error.assert_not_called()
