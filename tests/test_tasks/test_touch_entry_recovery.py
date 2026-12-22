"""合成时钟验证副本进入预算、迟到页面与目录搜索诊断。"""
from types import SimpleNamespace
from unittest.mock import Mock

from PIL import Image
import pytest

from module.automation import automation
from module.automation.input_base import input_deadline, limit_input_deadline
from tasks.touch import power
from utils.pause import RunStopRequested


@pytest.fixture
def entry(monkeypatch):
    now = [0.0]
    sleeps = []

    def sleep(seconds):
        assert seconds >= 0
        sleeps.append(seconds)
        now[0] += seconds

    clock = SimpleNamespace(monotonic=lambda: now[0], sleep=sleep)
    auto = SimpleNamespace(find_element=Mock(return_value=None), screenshot_age=0.0)
    state = SimpleNamespace(
        now=now, sleeps=sleeps, clock=clock, auto=auto, screen=SimpleNamespace(current_screen=None),
        enter=Mock(), confirm=Mock(return_value=True), log=Mock(),
        pause=SimpleNamespace(checkpoint=Mock(), check_stop=Mock()),
        click_text=power._click_text,
    )
    monkeypatch.setattr(power, "time", clock)
    monkeypatch.setattr(power, "auto", auto)
    monkeypatch.setattr(power, "screen", state.screen)
    monkeypatch.setattr(power, "_click_instance_entry", state.enter)
    monkeypatch.setattr(power, "_click_text", state.confirm)
    monkeypatch.setattr(power, "pause_ctl", state.pause)
    monkeypatch.setattr(power, "log", state.log)
    return state


@pytest.mark.parametrize("stall", [200.0, 700.0])
@pytest.mark.parametrize("arrived", [False, True])
def test_late_dialog_returns_to_one_read_only_terminal_check(entry, stall, arrived):
    reads = []

    def locate(text, mode, **kwargs):
        assert mode == "text" and kwargs["include"] is True
        reads.append((text, kwargs["crop"], input_deadline.get(), automation._screenshot_retry_timeout.get()))
        if kwargs["crop"] == power.DIALOG:
            entry.now[0] += stall
            return True
        assert kwargs["crop"] == power.INSTANCE_TITLE
        return arrived and entry.now[0] >= power.ENTRY_TIMEOUT

    entry.auto.find_element.side_effect = locate
    if arrived:
        power._enter_instance(power.CAVERN, "示例副本")
        assert entry.screen.current_screen == "cavern"
        assert "终态复核确认已到达" in entry.log.info.call_args.args[0]
    else:
        with pytest.raises(power.PowerError, match=rf"未能进入指定副本 示例副本.*停顿 {stall:.0f}s"):
            power._enter_instance(power.CAVERN, "示例副本")
        assert entry.screen.current_screen is None
        assert f"停顿 {stall:.0f}s" in entry.log.warning.call_args.args[0]
    assert [read[1] for read in reads] == [power.INSTANCE_TITLE, power.DIALOG, power.INSTANCE_TITLE]
    assert all(read[2] == power.ENTRY_TIMEOUT for read in reads)
    assert reads[-1][3] == 3.0
    entry.confirm.assert_not_called()
    entry.enter.assert_called_once_with(power.CAVERN, "示例副本")
    assert input_deadline.get() is None


def test_slow_title_does_not_start_dialog_detection_after_deadline(entry):
    def locate(_text, _mode, **kwargs):
        assert kwargs["crop"] == power.INSTANCE_TITLE
        if entry.now[0] == 0:
            entry.now[0] = 120.0
            return False
        return True

    entry.auto.find_element.side_effect = locate
    power._enter_instance(power.CAVERN, "示例副本")
    assert entry.auto.find_element.call_count == 2
    assert entry.screen.current_screen == "cavern"
    entry.confirm.assert_not_called()


def test_title_identified_by_a_slow_iteration_is_accepted_without_input(entry):
    def locate(*_args, **_kwargs):
        entry.now[0] = 120.0
        return True

    entry.auto.find_element.side_effect = locate
    power._enter_instance(power.CAVERN, "示例副本")
    assert entry.screen.current_screen == "cavern"
    entry.auto.find_element.assert_called_once()
    entry.confirm.assert_not_called()


def test_exact_deadline_does_not_allow_a_confirmation(entry):
    def locate(_text, _mode, **kwargs):
        if kwargs["crop"] == power.DIALOG:
            entry.now[0] = power.ENTRY_TIMEOUT
            return True
        return False

    entry.auto.find_element.side_effect = locate
    with pytest.raises(power.PowerError, match="未能进入指定副本"):
        power._enter_instance(power.CAVERN, "示例副本")
    entry.confirm.assert_not_called()
    assert entry.auto.find_element.call_count == 3


def test_confirmations_have_a_shared_deadline_cooldown_and_attempt_limit(entry, monkeypatch):
    sent_at = []
    monkeypatch.setattr(power, "ENTRY_TIMEOUT", 6.0)

    def locate(_text, _mode, **kwargs):
        return kwargs["crop"] == power.DIALOG or entry.now[0] >= 5.0

    def confirm(*_args, **_kwargs):
        sent_at.append(entry.now[0])
        assert input_deadline.get() == 6.0
        assert entry.now[0] < input_deadline.get()
        return True

    entry.auto.find_element.side_effect = locate
    entry.confirm.side_effect = confirm
    power._enter_instance(power.CAVERN, "示例副本")
    assert len(sent_at) == 2
    assert sent_at[1] - sent_at[0] >= 2.0
    assert entry.screen.current_screen == "cavern"


@pytest.mark.parametrize("after_pause", [False, True])
def test_stale_dialog_frames_are_not_confirmed(entry, monkeypatch, after_pause):
    monkeypatch.setattr(power, "ENTRY_TIMEOUT", 1.0)

    def locate(_text, _mode, **kwargs):
        entry.auto.screenshot_age = 0.0
        if kwargs["crop"] == power.DIALOG:
            entry.auto.screenshot_age = 0.0 if after_pause else 15.0
            return True
        return False

    if after_pause:
        def checkpoint():
            entry.auto.screenshot_age = 15.0
        entry.pause.checkpoint.side_effect = checkpoint
    entry.auto.find_element.side_effect = locate
    with pytest.raises(power.PowerError):
        power._enter_instance(power.CAVERN, "示例副本")
    entry.confirm.assert_not_called()


@pytest.mark.parametrize("stop", [False, True])
def test_checkpoint_before_confirmation_rechecks_the_deadline_or_stop(entry, stop):
    dialog_seen = False

    def locate(_text, _mode, **kwargs):
        nonlocal dialog_seen
        if kwargs["crop"] == power.DIALOG:
            dialog_seen = True
            return True
        return False

    def checkpoint():
        if dialog_seen:
            if stop:
                raise RunStopRequested()
            entry.now[0] = power.ENTRY_TIMEOUT

    entry.auto.find_element.side_effect = locate
    entry.pause.checkpoint.side_effect = checkpoint
    with pytest.raises(RunStopRequested if stop else power.PowerError):
        power._enter_instance(power.CAVERN, "示例副本")
    entry.confirm.assert_not_called()
    assert entry.screen.current_screen is None


def test_outer_deadline_is_respected_and_sleep_is_truncated(entry, monkeypatch):
    monkeypatch.setattr(power, "ENTRY_TIMEOUT", 90.0)
    with limit_input_deadline(1.0):
        with pytest.raises(power.PowerError, match="^未能进入指定副本 示例副本$"):
            power._enter_instance(power.CAVERN, "示例副本")
        assert input_deadline.get() == 1.0
    assert entry.now[0] == 1.0
    assert entry.sleeps == [0.6, 0.4]
    assert entry.auto.find_element.call_count == 5
    entry.confirm.assert_not_called()


def test_stop_before_terminal_check_does_not_read_or_click_again(entry):
    def locate(_text, _mode, **kwargs):
        assert kwargs["crop"] == power.INSTANCE_TITLE
        entry.now[0] = power.ENTRY_TIMEOUT
        return False

    entry.auto.find_element.side_effect = locate
    entry.pause.check_stop.side_effect = RunStopRequested()
    with pytest.raises(RunStopRequested):
        power._enter_instance(power.CAVERN, "示例副本")
    entry.auto.find_element.assert_called_once()
    entry.confirm.assert_not_called()


@pytest.mark.parametrize("code", power.TRANSIENT_FRAME_ERRORS)
def test_transient_frame_failure_recovers_within_fifteen_seconds(entry, code):
    error = power.AdbError(code, "暂未取得画面")

    def locate(*_args, **_kwargs):
        if entry.now[0] < 1.0:
            entry.now[0] += 0.2
            raise error
        return True

    entry.auto.find_element.side_effect = locate
    power._enter_instance(power.CAVERN, "示例副本")
    assert entry.screen.current_screen == "cavern"
    assert entry.now[0] < 15.0
    entry.confirm.assert_not_called()


def test_continuous_transient_failures_do_not_restart_the_recovery_window(entry):
    error = power.AdbError("frame_timeout", "暂未取得画面")

    def locate(*_args, **_kwargs):
        entry.now[0] += 5.0
        raise error

    entry.auto.find_element.side_effect = locate
    with pytest.raises(power.AdbError) as caught:
        power._enter_instance(power.CAVERN, "示例副本")
    assert caught.value is error
    assert 15.0 <= entry.now[0] < 20.0
    entry.confirm.assert_not_called()


def test_a_successful_iteration_resets_the_transient_failure_window(entry):
    calls = 0

    def locate(_text, _mode, **kwargs):
        nonlocal calls
        if kwargs["crop"] == power.DIALOG:
            return False
        calls += 1
        if calls in (1, 3):
            entry.now[0] += 10.0
            raise power.AdbError("frame_timeout", "暂未取得画面")
        return calls >= 4

    entry.auto.find_element.side_effect = locate
    power._enter_instance(power.CAVERN, "示例副本")
    assert calls == 4
    assert entry.screen.current_screen == "cavern"


@pytest.mark.parametrize("terminal", [False, True])
def test_fatal_frame_errors_propagate_without_clicks(entry, terminal):
    error = power.AdbError("disconnected", "连接已断开")

    def locate(*_args, **_kwargs):
        if terminal and entry.now[0] == 0:
            entry.now[0] = power.ENTRY_TIMEOUT
            return False
        raise error

    entry.auto.find_element.side_effect = locate
    with pytest.raises(power.AdbError) as caught:
        power._enter_instance(power.CAVERN, "示例副本")
    assert caught.value is error
    entry.confirm.assert_not_called()


def test_transient_failure_of_the_terminal_check_reports_an_unconfirmed_entry(entry):
    def locate(*_args, **_kwargs):
        if entry.now[0] == 0:
            entry.now[0] = 100.0
            return False
        raise power.AdbError("frame_timeout", "暂未取得画面")

    entry.auto.find_element.side_effect = locate
    with pytest.raises(power.PowerError, match="停顿 100s"):
        power._enter_instance(power.CAVERN, "示例副本")
    assert entry.auto.find_element.call_count == 2
    entry.confirm.assert_not_called()


def test_terminal_check_stall_is_also_included_in_timeout_diagnostics(entry, monkeypatch):
    monkeypatch.setattr(power, "ENTRY_TIMEOUT", 1.0)

    def locate(*_args, **_kwargs):
        if entry.now[0] >= 1.0:
            entry.now[0] += 200.0
        return False

    entry.auto.find_element.side_effect = locate
    with pytest.raises(power.PowerError, match="停顿 200s"):
        power._enter_instance(power.CAVERN, "示例副本")
    assert "停顿 200s" in entry.log.warning.call_args.args[0]
    entry.confirm.assert_not_called()


@pytest.mark.parametrize("slow_stage", ["dialog", "confirmation"])
def test_real_automation_rechecks_a_late_page_without_dispatching_after_deadline(entry, monkeypatch, slow_stage):
    auto = object.__new__(automation.Automation)
    auto.window_title = "game"
    auto.logger = Mock()
    auto.input_handler = None
    auto._is_debug_enabled = lambda: False
    auto.mouse_click = Mock(return_value=True)
    captures = []

    def capture(_title, **kwargs):
        entry.now[0] += 0.05
        captures.append((kwargs["crop"], input_deadline.get(), automation._screenshot_retry_timeout.get()))
        return Image.new("RGB", (80, 40), (96, 96, 96)), (100, 80, 80, 40), 1

    def recognize():
        crop = captures[-1][0]
        if len(captures) == 1:
            auto.ocr_result = []
            return
        if crop == power.DIALOG:
            text = "是否传送"
            if slow_stage == "dialog":
                entry.now[0] += 200.0
        elif crop == power.DIALOG_CONFIRM:
            text = "确认"
            entry.now[0] += 100.0
        else:
            assert crop == power.INSTANCE_TITLE
            text = "示例副本"
        auto.ocr_result = [([(10, 10), (60, 10), (60, 30), (10, 30)], (text, 0.99))]

    auto.perform_ocr = Mock(side_effect=recognize)
    monkeypatch.setattr(power, "auto", auto)
    monkeypatch.setattr(power, "_click_text", entry.click_text)
    monkeypatch.setattr(automation, "time", entry.clock)
    monkeypatch.setattr(automation, "get_control_backend", lambda _cfg: "local")
    monkeypatch.setattr(automation.Screenshot, "take_screenshot", capture)

    power._enter_instance(power.CAVERN, "示例副本")
    assert entry.screen.current_screen == "cavern"
    assert len(captures) == (3 if slow_stage == "dialog" else 4)
    assert captures[-1] == (power.INSTANCE_TITLE, power.ENTRY_TIMEOUT, 3.0)
    assert entry.now[0] > power.ENTRY_TIMEOUT
    auto.mouse_click.assert_not_called()
    assert "终态复核确认已到达" in entry.log.info.call_args.args[0]


@pytest.mark.parametrize("stall, outer_deadline", [(200.0, None), (700.0, None), (20.0, 10.0)])
def test_search_timeout_logs_total_elapsed_and_longest_step(monkeypatch, stall, outer_deadline):
    now = [0.0]
    auto = SimpleNamespace(click_element_with_pos=Mock(), calculate_text_position=Mock())
    logger = Mock()

    def search(*_args):
        assert input_deadline.get() == (180.0 if outer_deadline is None else outer_deadline)
        now[0] = 1.0
        power._check_instance_search_deadline()
        now[0] += stall
        power._check_instance_search_deadline()

    monkeypatch.setattr(power, "time", SimpleNamespace(monotonic=lambda: now[0]))
    monkeypatch.setattr(power, "auto", auto)
    monkeypatch.setattr(power, "log", logger)
    monkeypatch.setattr(power, "_find_instance_entry_in_list", search)
    with limit_input_deadline(outer_deadline):
        with pytest.raises(power.PowerError, match="生存索引查找副本超时"):
            power._click_instance_entry(power.CAVERN, "示例副本")
        assert input_deadline.get() == outer_deadline
    assert power.INSTANCE_SEARCH_TIMEOUT == 180
    message = logger.warning.call_args.args[0]
    assert f"已耗时 {stall + 1:.1f}s" in message and f"最长检查间隔 {stall:.1f}s" in message
    auto.click_element_with_pos.assert_not_called()
    assert power._instance_search_timing.get() is None


def test_search_timeout_without_a_search_context_still_logs_budget_overrun(monkeypatch):
    logger = Mock()
    monkeypatch.setattr(power, "time", SimpleNamespace(monotonic=lambda: 190.0))
    monkeypatch.setattr(power, "log", logger)
    with limit_input_deadline(180.0):
        with pytest.raises(power.PowerError, match="生存索引查找副本超时"):
            power._check_instance_search_deadline()
    assert "已超出等待预算 10.0s" in logger.warning.call_args.args[0]
