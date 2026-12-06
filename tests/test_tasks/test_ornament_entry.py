from types import SimpleNamespace
from unittest.mock import Mock, call

from PIL import Image
import pytest

from module.automation.automation import Automation
from tasks.power import instance
from tasks.power.policy import PowerError
from utils.pause import RunStopRequested


@pytest.mark.parametrize(
    "lamp, title_box, missed_reads, stop_at, outcome",
    [
        (True, None, 0, None, "ready"),
        (False, (55, 14, 92, 28), 0, None, "ready"),
        (False, (55, 14, 92, 28), 2, None, "ready"),
        (False, (103, 19, 78, 22), 0, None, "timeout"),
        (False, None, 0, None, "timeout"),
        (False, None, 0, 1, "stop"),
    ],
    ids=["lamp-only", "title-only", "title-missed-twice", "challenge-title", "unavailable", "user-stop"],
)
def test_ornament_entry_only_engages_after_an_arena_marker(
    monkeypatch, lamp, title_box, missed_reads, stop_at, outcome,
):
    now = 0.0
    title_reads = 0
    text = ""
    auto = Automation.__new__(Automation)
    auto.logger = Mock()
    auto.screenshot_scale_factor = 1
    auto._is_debug_enabled = lambda: False
    auto.press_key = Mock()
    auto.press_mouse = Mock()
    auto.click_element = Mock()

    def sleep(seconds):
        nonlocal now
        now += seconds

    def capture(crop=(0, 0, 1, 1), *_args):
        nonlocal now, text, title_reads
        if stop_at is not None and now >= stop_at:
            raise RunStopRequested()
        now += 0.01
        left, top, width, height = (round(crop[0] * 1920), round(crop[1] * 1080),
                                    max(1, round(crop[2] * 1920)), max(1, round(crop[3] * 1080)))
        auto.screenshot = Image.new("RGB", (width, height))
        auto.screenshot_pos = (left, top, width, height)
        text = ""
        if title_box is not None and width < 300:
            title_reads += 1
            x, y, w, h = title_box
            if title_reads > missed_reads and top <= y and y + h <= top + height:
                if left <= x and x + w <= left + width:
                    text = "差分宇宙"
                elif left <= x < left + width:
                    text = "差分宇"  # 实测挑战页的标题在窄区域内被裁断。
        return auto.screenshot, auto.screenshot_pos, 1

    def read():
        auto.ocr_result = [([(0, 0), (30, 0), (30, 20), (0, 20)], (text, 1.0))] if text else []

    def find_image(*_args):
        return ((223, 46), (259, 99), 123) if lamp else (None, None, 261227)

    auto.take_screenshot = capture
    auto.perform_ocr = read
    auto.find_image_element = find_image
    clock = SimpleNamespace(monotonic=lambda: now, sleep=sleep)
    monkeypatch.setattr(instance, "auto", auto)
    monkeypatch.setattr(instance, "time", clock)
    monkeypatch.setattr("utils.wait.time", clock)

    if outcome == "ready":
        instance.Instance._engage_ornament_boss()
        auto.press_key.assert_called_once_with("w", 3)
        assert auto.press_mouse.call_args_list == [call()] * 3
        if missed_reads:
            assert title_reads == missed_reads + 1
    else:
        error = RunStopRequested if outcome == "stop" else PowerError
        with pytest.raises(error):
            instance.Instance._engage_ornament_boss()
        auto.press_key.assert_not_called()
        auto.press_mouse.assert_not_called()
        assert now < 121
    auto.click_element.assert_not_called()
