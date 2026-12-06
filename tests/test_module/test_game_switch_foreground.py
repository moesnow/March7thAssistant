"""GameControllerBase.switch_to_game 的前台短路与日志降级测试。"""
import ctypes
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from module.game.base import GameControllerBase


class _DummyController(GameControllerBase):
    def __init__(self, hwnd, logger):
        super().__init__(logger=logger)
        self._hwnd = hwnd
        self.set_foreground_window_with_retry = Mock()

    def start_game_process(self) -> bool:
        return True

    def stop_game(self) -> bool:
        return True

    def get_window_handle(self) -> int:
        return self._hwnd

    def get_input_handler(self):
        return None

    def copy(self, text: str) -> None:
        pass


def _mock_user32(monkeypatch, *, is_window=1, is_iconic=0, foreground_hwnd=0):
    user32 = SimpleNamespace(
        IsWindow=Mock(return_value=is_window),
        IsIconic=Mock(return_value=is_iconic),
        GetForegroundWindow=Mock(return_value=foreground_hwnd),
    )
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(user32=user32), raising=False)
    return user32


def test_switch_to_game_skips_activation_and_logs_when_already_foreground(monkeypatch):
    _mock_user32(monkeypatch, is_window=1, is_iconic=0, foreground_hwnd=100)
    logger = Mock()
    controller = _DummyController(100, logger)

    assert controller.switch_to_game() is True
    controller.set_foreground_window_with_retry.assert_not_called()
    logger.info.assert_not_called()
    logger.debug.assert_not_called()


def test_switch_to_game_activates_and_logs_debug_when_not_foreground(monkeypatch):
    _mock_user32(monkeypatch, is_window=1, is_iconic=0, foreground_hwnd=200)
    logger = Mock()
    controller = _DummyController(100, logger)

    assert controller.switch_to_game() is True
    assert controller.switch_to_game() is True
    assert controller.set_foreground_window_with_retry.call_count == 2
    logger.info.assert_not_called()
    assert logger.debug.call_count == 2
    logger.debug.assert_called_with("窗口已切换到前台")


def test_switch_to_game_does_not_skip_when_minimized(monkeypatch):
    _mock_user32(monkeypatch, is_window=1, is_iconic=1, foreground_hwnd=100)
    logger = Mock()
    controller = _DummyController(100, logger)

    assert controller.switch_to_game() is True
    controller.set_foreground_window_with_retry.assert_called_once_with(100)
    logger.info.assert_not_called()
    logger.debug.assert_called_once_with("窗口已切换到前台")


@pytest.mark.parametrize("hwnd", [0, None])
def test_switch_to_game_handles_missing_window_handle(hwnd):
    logger = Mock()
    controller = _DummyController(hwnd, logger)

    assert controller.switch_to_game() is False
    controller.set_foreground_window_with_retry.assert_not_called()
    logger.debug.assert_called_once_with("窗口未找到")
    logger.info.assert_not_called()
    logger.error.assert_not_called()


def test_switch_to_game_handles_missing_windll_on_non_windows(monkeypatch):
    monkeypatch.delattr(ctypes, "windll", raising=False)
    logger = Mock()
    controller = _DummyController(100, logger)

    assert GameControllerBase.is_foreground_window(100) is False
    assert controller.switch_to_game() is True
    controller.set_foreground_window_with_retry.assert_called_once_with(100)
    logger.info.assert_not_called()
    logger.debug.assert_called_once_with("窗口已切换到前台")


def test_switch_to_game_logs_error_when_activation_fails(monkeypatch):
    _mock_user32(monkeypatch, is_window=1, is_iconic=0, foreground_hwnd=200)
    logger = Mock()
    controller = _DummyController(100, logger)
    controller.set_foreground_window_with_retry.side_effect = RuntimeError("denied")

    assert controller.switch_to_game() is False
    logger.info.assert_not_called()
    logger.error.assert_called_once_with("激活窗口时发生错误：denied")
