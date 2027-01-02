"""CLI 复用对话检测时不加载截图工具或 Qt GUI。"""

import os
import subprocess
import sys
from pathlib import Path


def test_dialogue_detector_runs_without_gui_dependencies():
    script = """
import importlib.abc
import sys
from unittest.mock import Mock

blocked = []

class NoGui(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if any(fullname == prefix or fullname.startswith(prefix + '.')
               for prefix in ('PySide6', 'qfluentwidgets', 'app', 'tasks.tool')):
            blocked.append(fullname)
            raise ImportError('GUI dependency unavailable: ' + fullname)

sys.meta_path.insert(0, NoGui())
from utils import autoplot_detector as detector

automation = Mock()
automation.find_element.side_effect = [False, True]
detector.auto = automation
assert detector.SceneDetector.is_dialog_scene() is True
automation.take_screenshot.assert_called_once_with(crop=detector.Crop.DIALOG_START)
assert automation.find_element.call_count == 2

automation.click_element.return_value = True
assert detector.SceneDetector.click_confirm(max_retries=1) is True
assert detector.SceneDetector.click_continue() is True
assert automation.click_element.call_count == 2

# 在完全没有 GUI 包的进程里走真正的暂离恢复入口，已回办公室时直接继续。
from PIL import Image
from tasks.weekly.unknowable import UnknowableDomain
from tasks.weekly.unknowable_ui import Frame, Label
task = UnknowableDomain(preserve_run=True)
office = Frame(Image.new('RGB', (1920, 1080)), [Label('黑塔的办公室', (120, 28))])
task._observe = Mock(return_value=office)
assert task._wait_after_leave() is office
assert not blocked, blocked
assert 'tasks.tool' not in sys.modules
assert 'PySide6' not in sys.modules
"""
    environment = dict(os.environ, MARCH7TH_CONFIG_READONLY="1")
    result = subprocess.run(
        [sys.executable, "-B", "-X", "utf8", "-c", script],
        cwd=Path(__file__).resolve().parents[2],
        env=environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_shared_frame_reuses_single_capture_and_crops_in_memory(monkeypatch):
    from unittest.mock import Mock
    from PIL import Image
    from utils import autoplot_detector as detector

    full = Image.new("RGB", (1920, 1080), (10, 20, 30))
    observed = []
    automation = Mock()
    automation.take_screenshot.return_value = (full, (100, 50, 1920, 1080), 1)
    automation.is_rgb_ratio_above_threshold.return_value = False

    def record_find(_target, _kind, _threshold, **kwargs):
        observed.append((kwargs.get("crop"), kwargs.get("take_screenshot"), automation.screenshot.size, automation.screenshot_pos))
        return None

    automation.find_element.side_effect = record_find
    automation.click_element.side_effect = lambda *_a, **kw: (
        observed.append((kw.get("crop"), kw.get("take_screenshot"), automation.screenshot.size, automation.screenshot_pos)) or False
    )
    monkeypatch.setattr(detector, "auto", automation)

    with detector.shared_frame():
        assert detector.SceneDetector.is_dialog_scene() is False
        assert detector.SceneDetector.is_auto_battle_off() is None
        detector.SceneDetector.handle_phone_dialogs()
        detector.SceneDetector.click_close()

    assert automation.take_screenshot.call_count == 1
    assert all(flag is False for _, flag, _, _ in observed)
    assert automation.screenshot is full
    assert automation.screenshot_pos == (100, 50, 1920, 1080)
    assert observed[0][2] == (98, 58)
    assert observed[0][3] == (222, 81, 98, 58)


def test_shared_frame_invalidates_after_successful_click(monkeypatch):
    from unittest.mock import Mock
    from PIL import Image
    from utils import autoplot_detector as detector

    frame1 = Image.new("RGB", (1920, 1080), (1, 1, 1))
    frame2 = Image.new("RGB", (1920, 1080), (2, 2, 2))
    automation = Mock()
    automation.take_screenshot.side_effect = [
        (frame1, (0, 0, 1920, 1080), 1),
        (frame2, (0, 0, 1920, 1080), 1),
    ]
    automation.is_rgb_ratio_above_threshold.return_value = False
    automation.click_element.return_value = True
    monkeypatch.setattr(detector, "auto", automation)

    with detector.shared_frame():
        detector.SceneDetector.handle_phone_dialogs()

    assert automation.take_screenshot.call_count == 2
    assert automation.screenshot is frame2


def test_detector_keeps_per_crop_capture_outside_shared_frame(monkeypatch):
    from unittest.mock import Mock
    from utils import autoplot_detector as detector

    automation = Mock()
    automation.find_element.return_value = None
    automation.click_element.return_value = False
    monkeypatch.setattr(detector, "auto", automation)

    detector.SceneDetector.is_dialog_scene()
    detector.SceneDetector.is_auto_battle_off()
    detector.SceneDetector.click_close()

    automation.take_screenshot.assert_called_once_with(crop=detector.Crop.DIALOG_START)
    assert any(call.kwargs.get("take_screenshot") is True for call in automation.find_element.call_args_list)
    assert automation.click_element.call_args.kwargs.get("take_screenshot") is True

