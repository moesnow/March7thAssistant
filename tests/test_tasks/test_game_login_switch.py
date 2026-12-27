"""按账号启动、在游戏登录框里切号时的启动流程：切完之前不点进入，也不点「登录其他账号」。"""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest


@pytest.fixture
def startup(monkeypatch):
    import tasks.game as game
    cfg = SimpleNamespace(cloud_game_enable=False, auto_set_resolution_enable=False,
                          auto_battle_detect_enable=False, auto_lower_graphics_enable=False,
                          game_optimization_enable=False, start_game_timeout=1,
                          auto_set_game_path_enable=False, update_via_launcher=False)
    controller = Mock(launch_method="direct", game_path="test/StarRail.exe", process_name="StarRail.exe",
                      launched_new_process=True)
    controller.switch_to_game.return_value = False
    controller.start_game_process.return_value = True
    controller.is_game_running.return_value = False
    controller.get_resolution.return_value = (1920, 1080)
    monkeypatch.setattr(game, "cfg", cfg)
    monkeypatch.setattr(game, "StarRailController", Mock(return_value=controller))
    windows = Mock()
    windows.return_value.process_running.return_value = False
    monkeypatch.setattr(game, "WindowsInputApi", windows)
    monkeypatch.setattr(game, "process_session_id", lambda: 1)
    monkeypatch.setattr(game, "auto", SimpleNamespace(input_handler=SimpleNamespace(is_background=False),
                                                      press_mouse=Mock(), find_element=Mock(return_value=None)))
    monkeypatch.setattr(game.time, "sleep", Mock())
    monkeypatch.setattr(game, "begin_temporary_graphics", Mock())
    monkeypatch.setattr(game, "restore_temporary_graphics", Mock())
    monkeypatch.setattr(game, "screen", Mock(get_current_screen=Mock(return_value=True), current_screen="main"))

    def wait_until(condition, _timeout, *_args):
        # 只有点进入的那一步按轮次重复，其余等待直接成立。
        if condition.__name__ != "check_and_click_enter":
            return True
        return any(condition() for _ in range(10))

    monkeypatch.setattr(game, "wait_until", wait_until)
    return game, controller


def run_with(game, monkeypatch, states):
    steps = iter(states)
    switch = Mock(step=Mock(side_effect=lambda: next(steps, "done")))
    monkeypatch.setattr(game, "game_login_switch", lambda config: switch)
    clicks = []

    def click(target, *_args, **_kwargs):
        clicks.append((switch.step.call_count, target))
        return target.endswith("/click_enter.png")

    game.auto.click_element = Mock(side_effect=click)
    game.start_game()
    return switch, clicks


def test_enter_waits_until_the_switch_is_done(startup, monkeypatch):
    game, _ = startup
    switch, clicks = run_with(game, monkeypatch, ["waiting", "acted", "acted", "waiting", "done"])
    entered = [step for step, target in clicks if target.endswith("/click_enter.png")]
    assert entered == [5]
    assert not any(target.endswith("/login_switch_account.png") for _, target in clicks)
    assert not any(target.endswith("/start_game.png") and step < 5 for step, target in clicks)
    # 切号点了东西的那一轮不再点别的。
    assert not any(step in (2, 3) for step, _ in clicks)
    # 等待的那几轮仍处理热更新确认、重启和协议弹窗。
    waited = {target.rsplit("/", 1)[-1] for step, target in clicks if step in (1, 4)}
    assert waited == {"confirm.png", "restart.png", "agree_update.png"}


def test_no_switch_needed_enters_at_once(startup, monkeypatch):
    game, _ = startup
    switch, clicks = run_with(game, monkeypatch, ["done"])
    assert switch.step.call_count == 1 and clicks[0][1].endswith("/click_enter.png")


def test_japanese_entry_reuses_version_ocr_after_switch(startup, monkeypatch):
    game, _ = startup
    game.cfg.game_language = "ja_JP"
    switch = Mock(step=Mock(side_effect=["waiting", "done", "done", "done"]))
    monkeypatch.setattr(game, "game_login_switch", lambda config: switch)
    auto = game.auto
    auto.click_element = Mock(return_value=False)
    auto.click_element_with_pos = Mock(return_value=True)
    auto.screenshot = SimpleNamespace(width=1920, height=1080)
    auto.screenshot_pos = (100, 50, 1920, 1080)
    auto.screenshot_scale_factor = 1
    start = ((950, 890), (1160, 940))
    enter = ((950, 1000), (1160, 1050))
    points = iter([("点击进入", ((100, 90), (300, 150))), ("开始游戏", start), ("点击进入", enter)])

    def find(target, kind, *args, **kwargs):
        if target == ("点击进入", "开始游戏"):
            assert switch.step.call_count > 1
            assert kwargs == dict(need_ocr=False, take_screenshot=False, include=False)
            auto.matched_text, point = next(points)
            return point
        return None

    auto.find_element.side_effect = find
    game.start_game()
    assert [call.args[0] for call in auto.click_element_with_pos.call_args_list] == [start, enter]


def test_frame_rereads_accounts_zoomed_at_any_window_size(monkeypatch):
    # issue #1486：号码区域按设计分辨率放大两倍重认，坐标换回设计分辨率；点击仍用原尺寸认出的位置。
    from PIL import Image

    import tasks.game.login_switch as executor

    def box(x1, y1, x2, y2, scale=1280 / 1920, left=0, top=0):
        x1, y1, x2, y2 = ((x1 - left) * scale, (y1 - top) * scale, (x2 - left) * scale, (y2 - top) * scale)
        return [[x1, y1], [x2, y1], [x2, y2], [x1, y2]]

    native = [[box(1810, 193, 1852, 224), ("登入", 0.99)], [box(787, 638, 901, 663), ("155*****2", 0.87)]]
    zoomed = [[box(787, 638, 838, 663, 2, 600, 300), ("155", 0.99)],
              [box(840, 638, 878, 663, 2, 600, 300), ("******", 0.97)],
              [box(880, 638, 901, 663, 2, 600, 300), ("22", 0.99)]]
    sizes = []

    def recognize(image):
        sizes.append(image.shape[:2])
        return zoomed

    monkeypatch.setattr(executor, "auto", SimpleNamespace(
        screenshot=Image.new("RGB", (1280, 720)), screenshot_pos=(0, 0, 1280, 720), screenshot_scale_factor=1,
        ocr_result=native, take_screenshot=lambda: None, perform_ocr=lambda **_: None,
        calculate_text_position=lambda points, _relative: (tuple(points[0]), tuple(points[2]))))
    monkeypatch.setattr(executor, "ocr", SimpleNamespace(recognize_multi_lines=recognize))
    row = next(item for item in executor.frame() if "*" in item.text)
    assert sizes == [(1400, 1440)]
    assert row.readings == ("155*****2", "155******22")
    assert (round(row.x), round(row.y)) == (787, 638)


def test_switch_failure_keeps_the_game_and_stops(startup, monkeypatch):
    game, controller = startup
    switch = Mock(step=Mock(side_effect=game.AccountError("account_verification", "需要安全验证")))
    monkeypatch.setattr(game, "game_login_switch", lambda config: switch)
    game.auto.click_element = Mock(return_value=False)
    with pytest.raises(game.AccountError) as error:
        game.start_game()
    assert error.value.reason == "account_verification"
    controller.stop_game.assert_not_called()
    assert controller.start_game_process.call_count == 1
