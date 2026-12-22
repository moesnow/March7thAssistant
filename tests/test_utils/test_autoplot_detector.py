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
