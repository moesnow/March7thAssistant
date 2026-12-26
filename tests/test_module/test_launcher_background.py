"""启动器后台 UIA 匹配、PrintWindow 兜底、子窗口点击及更新/预下载编排单测。"""
import sys
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock

import pytest
from PIL import Image

from module.automation.launcher_uia import (
    LauncherElement,
    has_dialog_element,
    rect_in_crop,
    screen_to_client_point,
    select_best_match,
)


def test_rect_in_crop_and_screen_to_client_handle_minimized_offset():
    # 实测最小化时 Win32 客户区原点为 (-32000, -32000)，按钮坐标随之平移。
    origin = (-32000, -32000)
    size = (1280, 720)
    cancel_rect = (-31348, -31517, -31280, -31480)
    assert rect_in_crop(cancel_rect, origin, size, (0.15, 0.15, 0.70, 0.75)) is True
    assert rect_in_crop(cancel_rect, origin, size, (0.60, 0.70, 0.40, 0.30)) is False
    cx = (cancel_rect[0] + cancel_rect[2]) // 2
    cy = (cancel_rect[1] + cancel_rect[3]) // 2
    assert screen_to_client_point((cx, cy), origin, size) == (686, 501)
    assert screen_to_client_point((-32001, -32000), origin, size) is None


def test_select_best_match_prefers_interactive_button_and_respects_crop():
    origin = (320, 125)
    size = (1280, 720)
    elements = [
        # 新闻区含同名文字，不在右下角裁剪框内。
        LauncherElement(control_type="Text", name="开始游戏", rect=(460, 730, 560, 760)),
        # 被禁用的按钮必须跳过。
        LauncherElement(control_type="Button", name="开始游戏", rect=(1288, 729, 1476, 785), is_enabled=False, has_direct_action=True),
        # 按钮内的 Text 子节点。
        LauncherElement(control_type="Text", name="开始游戏", rect=(1360, 745, 1432, 769)),
        # 真正的交互 Button 节点。
        LauncherElement(control_type="Button", name="开始游戏", rect=(1288, 729, 1476, 785), default_action="press", has_direct_action=True),
    ]
    match = select_best_match(
        elements,
        ("开始游戏", "Start Game"),
        include=False,
        crop=(0.60, 0.70, 0.40, 0.30),
        client_origin=origin,
        client_size=size,
        top_hwnd=100,
        target_hwnd=200,
    )
    assert match is not None
    assert match.element.control_type == "Button"
    assert match.matched_text == "开始游戏"
    assert match.coordinates == ((1288, 729), (1476, 785))


def test_select_best_match_uses_tight_clickable_parent_rect_for_text_button():
    origin = (320, 125)
    size = (1280, 720)
    elements = [
        LauncherElement(
            control_type="Text",
            name="预下载",
            rect=(1210, 745, 1264, 769),
            action_rect=(1150, 739, 1280, 775),
            has_direct_action=True,
        )
    ]
    match = select_best_match(
        elements,
        ("预下载",),
        crop=(0.50, 0.70, 0.45, 0.30),
        client_origin=origin,
        client_size=size,
        top_hwnd=100,
        target_hwnd=200,
    )
    assert match is not None
    assert match.coordinates == ((1150, 739), (1280, 775))


def test_has_dialog_element_detects_element_plus_close_button():
    assert has_dialog_element([LauncherElement("Button", "开始游戏", (0, 0, 10, 10))]) is False
    assert has_dialog_element([LauncherElement("Button", "el.dialog.close", (0, 0, 10, 10))]) is True


def test_launcher_automation_prefers_uia_and_falls_back_to_printwindow_ocr(monkeypatch):
    import module.automation.launcher_automation as la_mod
    from module.ocr import ocr

    win32_api = Mock()
    win32_api.find_render_hwnd.return_value = 200
    win32_api.get_client_geometry.return_value = ((100, 50), (1280, 720))
    win32_api.post_click_screen.return_value = True

    uia_client = Mock()
    uia_client.snapshot_elements.return_value = [
        LauncherElement("Button", "更新游戏", (1060, 650, 1260, 710), default_action="press", has_direct_action=True)
    ]
    recognize = Mock(return_value=[])
    monkeypatch.setattr(ocr, "recognize_multi_lines", recognize)

    auto = la_mod.LauncherAutomation(
        "米哈游启动器",
        Mock(),
        hwnd_resolver=lambda: 100,
        win32_api=win32_api,
        uia_client=uia_client,
    )
    assert auto.click_element(("更新游戏", "Update"), "text", crop=(0.60, 0.70, 0.40, 0.30), include=False) is True
    win32_api.capture_window.assert_not_called()
    recognize.assert_not_called()
    win32_api.post_click_screen.assert_called_once_with(100, 1160, 680)

    # UIA 未命中时回退到 PrintWindow 后台截图 + OCR，同样使用后台点击。
    uia_client.snapshot_elements.return_value = []
    win32_api.post_click_screen.reset_mock()
    win32_api.capture_window.return_value = (Image.new("RGB", (512, 216)), (868, 554, 512, 216), 1.0)
    recognize.return_value = [([[40, 50], [160, 50], [160, 90], [40, 90]], ("Update Game", 0.98))]

    assert auto.click_element(("更新游戏", "Update Game"), "text", crop=(0.60, 0.70, 0.40, 0.30), include=False) is True
    win32_api.capture_window.assert_called_once_with(100, crop=(0.60, 0.70, 0.40, 0.30))
    win32_api.post_click_screen.assert_called_once_with(100, 968, 624)


def test_launcher_automation_skips_ocr_when_uia_dom_is_healthy_and_misses(monkeypatch):
    import module.automation.launcher_automation as la_mod
    from module.ocr import ocr

    win32_api = Mock()
    win32_api.find_render_hwnd.return_value = 200
    win32_api.get_client_geometry.return_value = ((100, 50), (1280, 720))

    uia_client = Mock()
    # UIA 返回了健康的多节点 DOM 树，只是页面上确实没有“立即更新”。
    uia_client.snapshot_elements.return_value = [
        LauncherElement("Document", "", (100, 50, 1380, 770)),
        LauncherElement("Button", "开始游戏", (1060, 650, 1260, 710), default_action="press", has_direct_action=True),
    ]
    recognize = Mock(side_effect=AssertionError("UIA DOM 健康时不应触发冗余 OCR"))
    monkeypatch.setattr(ocr, "recognize_multi_lines", recognize)

    auto = la_mod.LauncherAutomation(
        "米哈游启动器",
        Mock(),
        hwnd_resolver=lambda: 100,
        win32_api=win32_api,
        uia_client=uia_client,
    )
    assert auto.find_element(("立即更新",), "text", include=False) is None
    win32_api.capture_window.assert_not_called()
    recognize.assert_not_called()


def test_launcher_automation_falls_back_to_ocr_when_uia_returns_single_legacy_pane(monkeypatch):
    import module.automation.launcher_automation as la_mod
    from module.ocr import ocr

    win32_api = Mock()
    win32_api.find_render_hwnd.return_value = 200
    win32_api.get_client_geometry.return_value = ((100, 50), (1280, 720))
    win32_api.capture_window.return_value = (Image.new("RGB", (400, 200)), (900, 550, 400, 200), 1.0)

    uia_client = Mock()
    # 仅返回 1 个未唤醒的 Chrome Legacy Window 占位节点时，必须回退 PrintWindow + OCR。
    uia_client.snapshot_elements.return_value = [
        LauncherElement("Pane", "Chrome Legacy Window", (100, 50, 1380, 770)),
    ]
    recognize = Mock(return_value=[([[20, 30], [120, 30], [120, 60], [20, 60]], ("立即更新", 0.99))])
    monkeypatch.setattr(ocr, "recognize_multi_lines", recognize)

    auto = la_mod.LauncherAutomation(
        "米哈游启动器",
        Mock(),
        hwnd_resolver=lambda: 100,
        win32_api=win32_api,
        uia_client=uia_client,
    )
    assert auto.find_element(("立即更新",), "text", include=False) == ((920, 580), (1020, 610))
    win32_api.capture_window.assert_called_once()


def test_launcher_automation_click_falls_back_to_do_default_action(monkeypatch):
    import module.automation.launcher_automation as la_mod

    win32_api = Mock()
    win32_api.find_render_hwnd.return_value = 200
    win32_api.get_client_geometry.return_value = ((0, 0), (1280, 720))
    win32_api.post_click_screen.return_value = False

    uia_client = Mock()
    uia_client.snapshot_elements.return_value = [
        LauncherElement("Button", "确认下载", (600, 480, 720, 520), default_action="press", has_direct_action=True)
    ]
    uia_client.do_default_action_for_match.return_value = True

    auto = la_mod.LauncherAutomation(
        "米哈游启动器",
        Mock(),
        hwnd_resolver=lambda: 100,
        win32_api=win32_api,
        uia_client=uia_client,
    )
    assert auto.click_element(("确认下载",), "text", include=False) is True
    uia_client.do_default_action_for_match.assert_called_once()


def test_launcher_automation_returns_none_cleanly_when_minimized_and_uia_misses(monkeypatch):
    import module.automation.launcher_automation as la_mod

    win32_api = Mock()
    win32_api.find_render_hwnd.return_value = 200
    win32_api.get_client_geometry.return_value = ((-32000, -32000), (1280, 720))
    win32_api.capture_window.return_value = None  # 最小化时 PrintWindow 不可用，绝不回退 mss。

    uia_client = Mock()
    uia_client.snapshot_elements.return_value = []

    auto = la_mod.LauncherAutomation(
        "米哈游启动器",
        Mock(),
        hwnd_resolver=lambda: 100,
        win32_api=win32_api,
        uia_client=uia_client,
    )
    assert auto.find_element(("更新游戏",), "text", include=False) is None
    assert auto.capture_notification_screenshot() is None


@pytest.mark.skipif(sys.platform != "win32", reason="LauncherController 依赖 Windows API")
def test_launcher_controller_filters_windows_by_process_name(monkeypatch):
    import module.game.launcher as launcher_mod

    windows = {
        11: ("米哈游启动器", "chrome.exe"),
        22: ("米哈游启动器", "HYP.exe"),
    }
    monkeypatch.setattr(launcher_mod.win32gui, "EnumWindows", lambda cb, res: [cb(h, res) for h in windows])
    monkeypatch.setattr(launcher_mod.win32gui, "IsWindowVisible", lambda _h: True)
    monkeypatch.setattr(launcher_mod.win32gui, "GetWindowText", lambda h: windows[h][0])
    monkeypatch.setattr(launcher_mod.win32process, "GetWindowThreadProcessId", lambda h: (1, h))
    monkeypatch.setattr(launcher_mod.psutil, "Process", lambda pid: SimpleNamespace(name=lambda: windows[pid][1]))

    ctrl = launcher_mod.LauncherController("launcher.exe", "HYP", "米哈游启动器")
    assert ctrl.get_window_handle() == 22


def test_update_via_launcher_does_not_switch_to_foreground_and_handles_minimized_notify(monkeypatch):
    import tasks.game as game

    monkeypatch.setattr(game, "cfg", SimpleNamespace(
        launcher_path="launcher.exe",
        launcher_process_name="HYP",
        launcher_title_name="HoYoPlay",
        update_game_timeout=1,
    ))
    monkeypatch.setattr(game.os.path, "exists", lambda _: True)
    monkeypatch.setattr(game.time, "sleep", lambda _: None)
    monkeypatch.setattr(game, "log", Mock())
    notify_mock = Mock()
    monkeypatch.setattr(game, "notif", SimpleNamespace(notify=notify_mock))
    base_notify_mock = Mock()
    monkeypatch.setattr(game.Base, "send_notification_with_screenshot", base_notify_mock)

    launcher = Mock()
    launcher.start_game_process.return_value = True
    launcher.wait_for_window.return_value = 100
    launcher.get_window_handle.return_value = 100
    launcher.get_process_id.return_value = 500
    launcher.switch_to_game.side_effect = AssertionError("不应将启动器切到前台")

    launcher_auto = Mock()
    launcher_auto.wait_for_ready.return_value = True
    launcher_auto.capture_notification_screenshot.return_value = None  # 模拟启动器已最小化
    # 顺序：稍后(False) -> 立即更新(False) -> 更新游戏(True) -> 重试(True) -> 重试(False)
    launcher_auto.click_element.side_effect = [False, False, True, True, False]
    launcher_auto.find_element.side_effect = [((1000, 650), (1200, 710))]

    launcher_module = ModuleType("module.game.launcher")
    launcher_module.LauncherController = Mock(return_value=launcher)
    automation_module = ModuleType("module.automation.launcher_automation")
    automation_module.LauncherAutomation = Mock(return_value=launcher_auto)
    monkeypatch.setitem(sys.modules, launcher_module.__name__, launcher_module)
    monkeypatch.setitem(sys.modules, automation_module.__name__, automation_module)

    game.update_via_launcher()

    launcher.switch_to_game.assert_not_called()
    launcher.wait_for_window.assert_called_once()
    launcher.stop_game.assert_called_once()
    # 最小化时跳过截图通知，改发文字通知，不误触游戏截图。
    base_notify_mock.assert_not_called()
    notify_mock.assert_called_once()


def test_self_update_waits_until_modal_closes_even_if_background_start_exists(monkeypatch):
    import tasks.game as game

    monkeypatch.setattr(game.time, "sleep", lambda _: None)
    monkeypatch.setattr(game, "log", Mock())
    monkeypatch.setattr(game, "notif", SimpleNamespace(notify=Mock()))

    launcher = Mock()
    # 第一次检测仍在原 PID 且弹窗未关，第二次 PID 变更（重启完成）
    launcher.get_process_id.side_effect = [100, 100, 200]
    launcher_auto = Mock()
    launcher_auto.capture_notification_screenshot.return_value = None
    launcher_auto.click_element.side_effect = [False, True]  # 稍后=False, 立即更新=True
    launcher_auto.has_dialog.side_effect = [True, False]
    launcher_auto.find_element.side_effect = [None, ((1000, 650), (1200, 710))]

    assert game._handle_launcher_self_update(launcher, launcher_auto) is True
    assert launcher.get_process_id.call_count == 3


def test_pre_download_waits_for_confirm_dialog_and_keeps_launcher_running(monkeypatch):
    import tasks.game as game

    monkeypatch.setattr(game.time, "sleep", lambda _: None)
    monkeypatch.setattr(game, "log", Mock())
    base_notify_mock = Mock()
    monkeypatch.setattr(game.Base, "send_notification_with_screenshot", base_notify_mock)

    launcher = Mock()
    launcher_auto = Mock()
    shot = Image.new("RGB", (100, 100))
    launcher_auto.capture_notification_screenshot.return_value = shot
    # 点预下载成功 -> 第一次弹窗未出(False) -> 第二次点确认下载成功(True)
    launcher_auto.click_element.side_effect = [True, False, True]

    assert game._click_pre_download(launcher, launcher_auto) is True
    base_notify_mock.assert_called_once()
    launcher.stop_game.assert_not_called()
