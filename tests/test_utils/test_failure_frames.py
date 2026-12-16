"""失败现场取帧、运行记录去重与恢复、诊断图保留期。"""
from datetime import datetime
from io import BytesIO
import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from PIL import Image
import pytest

from module import automation, game
from module.automation.automation import _screenshot_retry_timeout
from module.automation.background_input import GameWindowLost
from module.automation.screenshot import Screenshot
from module.config import platform
from module.game.adb_transport import AdbError, RESOLUTION
from tasks.base import task_steps
from utils import paths, pause, runs, screenshot_util


@pytest.fixture
def capture(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "_layout", paths.select(tmp_path, tmp_path))
    monkeypatch.setattr(runs, "_current_session", None)
    monkeypatch.setattr(runs, "_screenshots_cleaned", True)
    monkeypatch.setattr(screenshot_util, "_notified_runs", set())
    monkeypatch.setenv(runs.CONTROL_FILE_ENV, str(tmp_path / "control"))
    monkeypatch.setattr(platform, "get_control_backend", lambda _: "local")
    monkeypatch.setattr(Screenshot, "get_window", Mock(return_value=object()))
    monkeypatch.setattr(pause, "pause_ctl", SimpleNamespace(check_stop=Mock()))
    image = Image.new("RGB", (64, 36), "white")
    image.paste("blue", (0, 0, 32, 36))
    auto = SimpleNamespace(window_title="测试窗口", input_handler=None, screenshot=image,
                           take_screenshot=Mock(return_value=True))
    monkeypatch.setattr(automation, "auto", auto)
    monkeypatch.setattr(task_steps, "raise_if_cloud_floating_ball", Mock())
    monkeypatch.setattr(task_steps, "screen", Mock())
    session = runs.RunSession.begin(task="main", capture=False)
    return SimpleNamespace(auto=auto, session=session, logger=Mock(), root=tmp_path)


@pytest.mark.parametrize("result", [False, RuntimeError("未确认邮箱附件状态")])
def test_step_failure_is_saved_before_navigation_and_not_repeated_by_observer(capture, result):
    def fail():
        if isinstance(result, Exception):
            raise result
        return result

    def back(*args, **kwargs):
        assert len(capture.session.record["frames"]) == 1
        assert Path(capture.session.record["screenshot"]).is_file()

    task_steps.screen.change_to.side_effect = back
    action = lambda: task_steps.run_steps((("邮件", fail), ("支援", lambda: True)))
    assert runs.observe_step("reward", action)() is False
    capture.auto.take_screenshot.assert_called_once_with()
    frame, = capture.session.record["frames"]
    assert frame["step"] == "reward" and frame["kind"] == "step"
    assert frame["error"] == ("邮件未完成" if result is False else "邮件失败：未确认邮箱附件状态")
    assert datetime.fromisoformat(frame["time"]).tzinfo is not None


@pytest.mark.parametrize("error", [AdbError("disconnected", "设备已断开"), GameWindowLost("窗口已关闭"),
                                 pause.RunStopRequested()])
def test_run_steps_does_not_capture_fatal_errors_or_stop(capture, error):
    later = Mock()
    with pytest.raises(type(error)):
        task_steps.run_steps((("邮件", Mock(side_effect=error)), ("支援", later)))
    capture.auto.take_screenshot.assert_not_called()
    later.assert_not_called()
    assert capture.session.record["frames"] == []


@pytest.mark.parametrize("result", [False, ValueError("按钮无法识别")])
def test_observe_step_saves_failed_result_and_exception(capture, result):
    action = Mock(side_effect=result) if isinstance(result, Exception) else lambda: result
    observed = runs.observe_step("power", action)
    if isinstance(result, Exception):
        with pytest.raises(type(result)):
            observed()
    else:
        assert observed() is False
    frame, = capture.session.record["frames"]
    assert frame["step"] == "power" and frame["kind"] == "step"
    assert frame["error"] == (str(result) if isinstance(result, Exception) else "power未完成")
    assert capture.session.record["steps"][-1]["status"] == "failed"


def test_observer_does_not_attribute_a_previous_steps_error(capture):
    capture.session.last_error = "上一步的错误"
    assert runs.observe_step("power", lambda: False)() is False
    assert capture.session.record["frames"][0]["error"] == "power未完成"


def test_task_saved_image_is_not_captured_again(capture):
    def action():
        screenshot_util.save_error_screenshot(capture.logger, error="领奖仍待核对")
        return False

    assert runs.observe_step("weekly_currencywars", lambda: task_steps.run_steps((("货币战争", action),)))() is False
    capture.auto.take_screenshot.assert_called_once_with()
    frame, = capture.session.record["frames"]
    assert frame["kind"] == "task" and frame["error"] == "领奖仍待核对"


def test_recovery_reuses_the_attached_image(capture):
    error = task_steps.GameRecoveryError("已保留当前画面")
    error.screenshot = screenshot_util.save_error_screenshot(capture.logger, error=str(error))
    with pytest.raises(task_steps.GameRecoveryError):
        runs.observe_step("weekly_currencywars", Mock(side_effect=error))()
    capture.auto.take_screenshot.assert_called_once_with()
    frame, = capture.session.record["frames"]
    assert frame["kind"] == "recovery" and frame["file"] == error.screenshot


def test_successful_retry_restores_all_previous_frames_even_after_retention(capture):
    for index in range(3):
        runs.register_failure_screenshot(f"old-{index}.png", error="旧错误")
    before = list(capture.session.record["frames"])
    before_image = capture.session.record["screenshot"]

    def retry():
        for index in range(4):
            runs.register_failure_screenshot(f"retry-{index}.png", error="随后恢复")
        return True

    assert runs.observe_step("daily", retry)() is True
    assert capture.session.record["frames"] == before
    assert capture.session.record["screenshot"] == before_image
    assert capture.session.record["screenshot_step"] is None


def test_rolled_back_retry_does_not_suppress_a_later_failure_in_the_action(capture):
    def retry():
        screenshot_util.save_error_screenshot(capture.logger, error="重试前的错误")
        return True

    def action():
        assert runs.observe_step("power", retry)() is True
        return False

    assert task_steps.run_steps((("清体力", action),)) is False
    assert capture.auto.take_screenshot.call_count == 2
    frame, = capture.session.record["frames"]
    assert frame["error"] == "清体力未完成"


def test_retains_first_and_two_latest_frames_and_limits_raw_error(capture):
    error = "UID 123456789 / 未脱敏错误" * 30
    for index in range(6):
        capture.session.update_record(current_step=f"step-{index}")
        runs.register_failure_screenshot(f"error_{index}.png", error=error)
    record = runs.load_run(capture.session.run_id)
    assert [frame["file"] for frame in record["frames"]] == ["error_0.png", "error_4.png", "error_5.png"]
    assert all(frame["error"] == error[:300] for frame in record["frames"])
    assert record["screenshot"] == "error_5.png" and record["screenshot_step"] == "step-5"


@pytest.mark.parametrize("mode", ["RGB", "RGBA", "L"])
def test_nearly_solid_images_are_not_saved(capture, mode):
    image = Image.new("RGB", (64, 36), (18, 20, 24))
    image.putpixel((0, 0), (22, 24, 28))
    capture.auto.screenshot = image.convert(mode)
    assert screenshot_util.save_error_screenshot(capture.logger) is None
    assert not list(Path(paths.error_screenshots_dir()).glob("*.png"))
    assert capture.session.record["frames"] == []


@pytest.mark.parametrize("during_capture", [False, True])
def test_stop_request_never_saves_a_frame(capture, during_capture):
    if during_capture:
        capture.auto.take_screenshot.side_effect = pause.RunStopRequested()
    else:
        pause.pause_ctl.check_stop.side_effect = pause.RunStopRequested()
    assert screenshot_util.save_error_screenshot(capture.logger) is None
    assert capture.auto.take_screenshot.call_count == int(during_capture)
    assert capture.session.record["frames"] == []
    with pytest.raises(pause.RunStopRequested):
        runs.observe_step("daily", Mock(side_effect=pause.RunStopRequested()))()
    assert capture.session.record["steps"][-1]["status"] == "interrupted"


@pytest.mark.parametrize("fault", ["closed_window", "closed_cloud", "capture_error", "no_frame", "write_error"])
def test_capture_failures_are_quiet_and_leave_result_unchanged(capture, monkeypatch, fault):
    if fault == "closed_window":
        Screenshot.get_window.return_value = False
    elif fault == "closed_cloud":
        monkeypatch.setattr(platform, "get_control_backend", lambda _: "cloud")
        monkeypatch.setattr(game.cloud_game, "driver", None)
    elif fault == "capture_error":
        capture.auto.take_screenshot.side_effect = OSError("截图不可用")
    elif fault == "no_frame":
        capture.auto.screenshot = None
    else:
        monkeypatch.setattr(capture.auto.screenshot, "save", Mock(side_effect=OSError("目录不可写")))
    assert runs.observe_step("daily", lambda: False)() is False
    assert capture.session.record["frames"] == []
    if fault in ("closed_window", "closed_cloud"):
        capture.auto.take_screenshot.assert_not_called()


def test_background_capture_only_attempts_once(capture):
    capture.auto.input_handler = SimpleNamespace(is_background=True)

    def take():
        assert _screenshot_retry_timeout.get() == 0

    capture.auto.take_screenshot.side_effect = take
    assert screenshot_util.save_error_screenshot(capture.logger)
    capture.auto.take_screenshot.assert_called_once_with()
    assert _screenshot_retry_timeout.get() == 60


def test_adb_uses_bounded_error_frame_without_normal_capture(capture, monkeypatch):
    monkeypatch.setattr(platform, "get_control_backend", lambda _: "adb")
    controller = SimpleNamespace(capture_error_frame=Mock(return_value=(capture.auto.screenshot, None, 1)))
    monkeypatch.setattr(game, "get_game_controller", lambda backend: controller)
    assert screenshot_util.save_error_screenshot(capture.logger)
    controller.capture_error_frame.assert_called_once_with(timeout=2.0)
    capture.auto.take_screenshot.assert_not_called()


@pytest.mark.parametrize("display,physical", [(0, None), (0, "cached-display"), (8, None), (None, None)])
def test_adb_error_capture_supports_virtual_and_emulator_screens_without_recovery(display, physical):
    from module.game import adb

    controller = adb.AdbGameController(SimpleNamespace())
    controller._display_id = display
    controller._emulator_physical_display_id = physical
    image = Image.new("RGB", RESOLUTION)
    png = BytesIO()
    image.save(png, format="PNG")
    controller._service = SimpleNamespace(adb=SimpleNamespace(run=Mock(return_value=png.getvalue())))
    controller._capture_virtual = Mock(return_value=(1, image))
    controller._poll_events = Mock(side_effect=AssertionError("错误截图不恢复设备"))
    result = controller.capture_error_frame(timeout=2)
    if display is None:
        assert result is False
        controller._service.adb.run.assert_not_called()
        return
    assert result[0].size == RESOLUTION
    if display == 0:
        call = controller._service.adb.run.call_args
        assert call.args == (("exec-out", "screencap", "-p", "-d", physical) if physical else
                             ("exec-out", "screencap", "-p"))
        assert call.kwargs["binary"] is True and 0 < call.kwargs["timeout"] <= 2
        controller._capture_virtual.assert_not_called()
    else:
        controller._service.adb.run.assert_not_called()
        assert controller._capture_virtual.call_args.kwargs["fresh"] is True


def test_adb_error_capture_discards_frames_received_after_deadline(monkeypatch):
    from module.game import adb

    controller = adb.AdbGameController(SimpleNamespace())
    controller._display_id = 0
    clock = SimpleNamespace(now=0.0)
    monkeypatch.setattr(adb, "time", SimpleNamespace(monotonic=lambda: clock.now))
    image = Image.new("RGB", RESOLUTION)
    png = BytesIO()
    image.save(png, format="PNG")

    def late(*args, **kwargs):
        clock.now = 2.1
        return png.getvalue()

    controller._service = SimpleNamespace(adb=SimpleNamespace(run=Mock(side_effect=late)))
    assert controller.capture_error_frame(timeout=2) is False


def test_version_and_report_hint_are_logged_once_per_run(capture):
    for _ in range(4):
        assert screenshot_util.save_error_screenshot(capture.logger)
    messages = [call.args[0] for call in capture.logger.info.call_args_list]
    assert sum(message.startswith("错误截图已保存: ") for message in messages) == 4
    assert sum(message.startswith("当前软件版本: ") for message in messages) == 1
    hint = "可以在「运行 → 运行记录」里选中这次运行，点「上报问题」把日志和截图发给开发者"
    assert messages.count(hint) == 1
    capture.session.update_record(frames=[], screenshot=None, screenshot_step=None)
    screenshot_util.save_error_screenshot(capture.logger)
    runs.RunSession.begin(task="daily", capture=False)
    screenshot_util.save_error_screenshot(capture.logger)
    messages = [call.args[0] for call in capture.logger.info.call_args_list]
    assert sum(message.startswith("当前软件版本: ") for message in messages) == 2
    assert messages.count(hint) == 2


def test_cleanup_only_removes_old_generated_files_and_scans_once(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "_layout", paths.select(tmp_path, tmp_path))
    monkeypatch.setattr(runs, "_screenshots_cleaned", False)
    monkeypatch.setattr(paths, "readonly_role", lambda: False)
    directory = Path(paths.error_screenshots_dir())
    directory.mkdir(parents=True)
    now = 1_800_000_000
    monkeypatch.setattr(runs.time, "time", lambda: now)
    old = ("error_2026-01-01_00-00-00.png", "adb-check-20260101-000000-123456.png", "unknowable_1234567890.png")
    kept = ("error_2026-01-02_00-00-00_012345.png", "error_2026-01-03_00-00-00.png",
            "private.png", "error_personal.png", "adb-check-private.png", "unknowable_notes.png")
    for name in (*old, *kept):
        file = directory / name
        file.touch()
        age = 10 if name == kept[0] else 14 if name == kept[1] else 15
        os.utime(file, (now - age * 86400, now - age * 86400))
    (directory / "error_folder.png").mkdir()
    scan = Mock(wraps=runs.log_retention.screenshots)
    monkeypatch.setattr(runs.log_retention, "screenshots", scan)
    runs.cleanup_old_screenshots()
    runs.cleanup_old_screenshots()
    scan.assert_called_once_with()
    assert not any((directory / name).exists() for name in old)
    assert all((directory / name).exists() for name in kept)
    assert (directory / "error_folder.png").is_dir()


def test_cleanup_kitchen_only_removes_expired_generated_files(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "_layout", paths.select(tmp_path, tmp_path))
    monkeypatch.setattr(runs, "_screenshots_cleaned", False)
    monkeypatch.setattr(paths, "readonly_role", lambda: False)
    root = Path(paths.logs_dir()) / "kitchen"
    now = 1_800_000_000
    monkeypatch.setattr(runs.time, "time", lambda: now)
    expired = ("flow.log", "recipe-guide-1.jpg", "shop-01-prices.jpg", "entry/entry-01.jpg",
               "story-02/after-story.jpg", "shift-14/003-parfait-1.38s.jpg",
               "shift-14/004-stored-标准芭菲.jpg", "shift-14/progress.log")
    kept = ("private.jpg", "shift-14/004-private.jpg", "shift-14/notes.log",
            "other/001-initial.jpg", "shift-14/backup/001-initial.jpg")
    for name in (*expired, *kept, "shift-14/005-failed.jpg"):
        file = root / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.touch()
        age = 7 if name.endswith("failed.jpg") else 8
        os.utime(file, (now - age * 86400, now - age * 86400))

    runs.cleanup_old_screenshots()

    assert not any((root / name).exists() for name in expired)
    assert all((root / name).is_file() for name in kept)
    assert (root / "shift-14/005-failed.jpg").is_file()


def test_kitchen_cleanup_skips_linked_shift(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "logs_dir", lambda: str(tmp_path))
    shift = tmp_path / "kitchen" / "shift-01"
    shift.mkdir(parents=True)
    sample = shift / "001-initial.jpg"
    sample.touch()
    monkeypatch.setattr(Path, "is_junction", lambda path: path == shift)
    assert not list(runs.log_retention.kitchen_samples())


def test_readonly_role_and_cleanup_errors_are_silent(monkeypatch):
    monkeypatch.setattr(runs, "_screenshots_cleaned", False)
    monkeypatch.setattr(paths, "readonly_role", lambda: True)
    scan = Mock(side_effect=PermissionError("不可读"))
    monkeypatch.setattr(Path, "iterdir", scan)
    runs.cleanup_old_screenshots()
    scan.assert_not_called()
    monkeypatch.setattr(paths, "readonly_role", lambda: False)
    runs.cleanup_old_screenshots()
    runs.cleanup_old_screenshots()
    scan.assert_called_once()
