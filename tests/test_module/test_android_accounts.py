"""Android 触屏切号适配：设计坐标换算、登录记录判定与安全规则。"""

from types import SimpleNamespace

import pytest

from module.accounts import android_switch
from module.accounts.errors import AccountError

DESIGN_TO_LOGICAL = 2 / 3  # 1280×720 虚拟屏对应 LoginSwitch 的 1920×1080 设计坐标


def fake_state(frames, *, scale_factor=1):
    """按帧返回 (文字, 设计坐标 x, y, 宽, 高) 的假截图状态。"""
    iterator = iter(frames)

    class State:
        # 与 Automation 一致：screenshot_pos 已乘截图缩放系数，OCR 坐标除以系数后是逻辑坐标。
        screenshot_pos = (0, 0, 1280 * scale_factor, 720 * scale_factor)
        screenshot_scale_factor = scale_factor
        ocr_result = []
        screenshot = SimpleNamespace(crop=lambda area: SimpleNamespace(resize=lambda size: None))

        def perform_ocr(self, raise_on_error=False):
            rows = next(iterator)
            self.ocr_result = [
                (
                    [[x * DESIGN_TO_LOGICAL * scale_factor, y * DESIGN_TO_LOGICAL * scale_factor],
                     [x * DESIGN_TO_LOGICAL * scale_factor, y * DESIGN_TO_LOGICAL * scale_factor],
                     [(x + w) * DESIGN_TO_LOGICAL * scale_factor, (y + h) * DESIGN_TO_LOGICAL * scale_factor],
                     [(x + w) * DESIGN_TO_LOGICAL * scale_factor, (y + h) * DESIGN_TO_LOGICAL * scale_factor]],
                    (text, 0.99),
                )
                for text, x, y, w, h in rows
            ]

        def calculate_text_position(self, box, relative):
            return ([box[0][0] / scale_factor, box[0][1] / scale_factor],
                    [box[2][0] / scale_factor, box[2][1] / scale_factor])

    return State()


class Inputs:
    def __init__(self):
        self.clicks = []

    def mouse_click(self, x, y):
        self.clicks.append((round(x, 1), round(y, 1)))
        return True

    def mouse_drag(self, x1, y1, x2, y2, duration=0.5, end_pause=0.0, repeats=1):
        self.clicks.append(("drag", round(x1), round(y1), round(x2), round(y2)))
        return True


class Ocr:
    def recognize_multi_lines(self, image):
        return []


@pytest.fixture
def no_zoom(monkeypatch):
    monkeypatch.setattr(android_switch, "zoom_areas", lambda lines, hint=None: [])
    monkeypatch.setattr(android_switch, "_read_zoomed", lambda *args, **kwargs: [])


def test_coordinate_scaling_and_click(monkeypatch, no_zoom):
    state = fake_state([[("登出", 1780, 300, 60, 30)]], scale_factor=1)
    monkeypatch.setattr(android_switch, "auto", state)
    inputs = Inputs()
    lines = android_switch.lines_from_ocr(state)
    assert lines[0].text == "登出"
    assert lines[0].x == pytest.approx(1780)
    assert lines[0].y == pytest.approx(300)
    android_switch.click_design(state, inputs, 1780, 300)
    assert inputs.clicks == [(1187, 200)]


def test_scaled_screenshot_keeps_design_coordinates(monkeypatch, no_zoom):
    state = fake_state([[("登出", 1780, 300, 60, 30)]], scale_factor=2)
    monkeypatch.setattr(android_switch, "auto", state)
    lines = android_switch.lines_from_ocr(state)
    assert lines[0].x == pytest.approx(1780)
    assert lines[0].y == pytest.approx(300)
    inputs = Inputs()
    android_switch.click_design(state, inputs, lines[0].cx, lines[0].cy)
    assert inputs.clicks == [(1207, 210)]


def test_switch_logout_to_target_account(monkeypatch, no_zoom):
    frames = [
        # 标题页：当前登录的不是目标账号，点「登出」
        [("登出", 1780, 300, 60, 30), ("点击进入", 600, 800, 120, 40)],
        # 登出弹窗：保留与清除都未选中，先点「保留」
        [("退出登录", 800, 380, 120, 30), ("退出并保留登录记录", 720, 460, 320, 30),
         ("退出并清除登录记录", 720, 520, 320, 30), ("退出", 900, 600, 80, 30)],
        # 保留已选中（由 checked 桩返回 True）
        [("退出登录", 800, 380, 120, 30), ("退出并保留登录记录", 720, 460, 320, 30),
         ("退出并清除登录记录", 720, 520, 320, 30), ("退出", 900, 600, 80, 30)],
        # 记录列表：目标账号在展开列表里
        [("登录其他账号", 680, 360, 200, 30), ("138******11", 700, 420, 200, 30),
         ("昨天", 950, 460, 60, 30), ("138******66", 700, 480, 200, 30)],
        # 登录框：已选中目标账号，点「进入游戏」
        [("登录其他账号", 680, 360, 200, 30), ("138******66", 700, 420, 200, 30), ("进入游戏", 800, 800, 120, 40)],
        # 欢迎横幅核对通过
        [("138******66，欢迎进入游戏", 600, 150, 500, 40)],
        # 横幅消失，交回原启动流程
        [("点击进入", 600, 800, 120, 40)],
    ]
    state = fake_state(frames)
    monkeypatch.setattr(android_switch, "auto", state)
    monkeypatch.setattr(android_switch, "checked_radios", lambda *args: (True, False))
    inputs = Inputs()
    switch = android_switch.AndroidAccountSwitch("138******66", inputs=inputs, ocr_engine=Ocr())

    results = [switch.step() for _ in frames]
    assert results == ["acted", "acted", "acted", "acted", "acted", "done", "done"]
    # 第一下点的是「登出」，不是「点击进入」
    assert inputs.clicks[0] == (1207, 210)
    # 没点「清除登录记录」对应的坐标
    assert (540.0, 353.3) not in inputs.clicks


def test_switch_acted_flag_only_when_state_machine_clicks(monkeypatch, no_zoom):
    frames = [
        # 游戏还在加载：状态机只是等待，不算已进入「切换账号」阶段
        [("加载中", 600, 300, 120, 40)],
        # 到达标题页，状态机实际点「登出」才算开始切号
        [("登出", 1780, 300, 60, 30), ("点击进入", 600, 800, 120, 40)],
    ]
    state = fake_state(frames)
    monkeypatch.setattr(android_switch, "auto", state)
    switch = android_switch.AndroidAccountSwitch("138******66", inputs=Inputs(), ocr_engine=Ocr())
    assert switch.step() == "acted"
    assert switch.acted is False
    assert switch.step() == "acted"
    assert switch.acted is True


def test_switch_verification_error_does_not_mark_acted(monkeypatch, no_zoom):
    state = fake_state([[("安全验证", 700, 300, 200, 40)]])
    monkeypatch.setattr(android_switch, "auto", state)
    switch = android_switch.AndroidAccountSwitch("138******66", inputs=Inputs(), ocr_engine=Ocr())
    with pytest.raises(AccountError):
        switch.step()
    assert switch.acted is False


def test_verification_stops_immediately(monkeypatch, no_zoom):
    state = fake_state([[("安全验证", 700, 300, 200, 40)]])
    monkeypatch.setattr(android_switch, "auto", state)
    switch = android_switch.AndroidAccountSwitch("138******66", inputs=Inputs(), ocr_engine=Ocr())
    with pytest.raises(AccountError) as error:
        switch.step()
    assert error.value.reason == "account_verification"


def test_welcome_mismatch_stops_account(monkeypatch, no_zoom):
    frames = [
        [("138******11，欢迎进入游戏", 600, 150, 500, 40)],
    ]
    state = fake_state(frames)
    monkeypatch.setattr(android_switch, "auto", state)
    switch = android_switch.AndroidAccountSwitch("138******66", inputs=Inputs(), ocr_engine=Ocr())
    switch.switch.entered = True
    with pytest.raises(AccountError) as error:
        switch.step()
    assert error.value.reason == "account_mismatch"


def test_switch_chinese_nickname(monkeypatch, no_zoom):
    frames = [
        # 标题页：当前登录的不是目标账号，点「登出」
        [("登出", 1780, 300, 60, 30), ("点击进入", 600, 800, 120, 40)],
        # 4.8 点「登出」后先弹「确认切换账号？」，只点右边的「确认」
        [("确认切换账号？", 860, 470, 200, 30), ("取消", 760, 660, 57, 30), ("确认", 1060, 660, 57, 30)],
        # 登出弹窗：保留已选中
        [("退出登录", 800, 380, 120, 30), ("退出并保留登录记录", 720, 460, 320, 30),
         ("退出并清除登录记录", 720, 520, 320, 30), ("退出", 900, 600, 80, 30)],
        # 记录列表：目标是米游社中文昵称
        [("登录其他账号", 680, 360, 200, 30), ("大号B", 700, 420, 200, 30),
         ("昨天", 950, 460, 60, 30), ("小号A", 700, 480, 200, 30)],
        # 登录框：已选中目标账号，点「进入游戏」
        [("登录其他账号", 680, 360, 200, 30), ("小号A", 700, 420, 200, 30), ("进入游戏", 800, 800, 120, 40)],
        # 欢迎横幅核对通过
        [("小号A，欢迎进入游戏", 600, 150, 500, 40)],
        # 横幅消失，交回原启动流程
        [("点击进入", 600, 800, 120, 40)],
    ]
    state = fake_state(frames)
    monkeypatch.setattr(android_switch, "auto", state)
    monkeypatch.setattr(android_switch, "checked_radios", lambda *args: (True, False))
    inputs = Inputs()
    switch = android_switch.AndroidAccountSwitch("小号A", inputs=inputs, ocr_engine=Ocr())

    results = [switch.step() for _ in frames]
    assert results == ["acted", "acted", "acted", "acted", "acted", "done", "done"]
    # 确认弹窗点的是「确认」，没有点「取消」
    assert inputs.clicks[1] == (726, 450)


def test_bilibili_switch_flow(monkeypatch, no_zoom):
    """B 服登录记录弹窗按 B 服坐标推进，当前账号匹配时直接点「登录」。"""
    frames = [
        [("bilibili游戏", 840, 210, 240, 40), ("登录记录", 900, 290, 120, 30),
         ("小号A", 780, 410, 140, 30), ("登录", 930, 590, 60, 30),
         ("切换其他账号", 880, 705, 160, 28)],
        [("小号A，欢迎进入游戏", 827, 170, 351, 32)],
    ]
    state = fake_state(frames)
    monkeypatch.setattr(android_switch, "auto", state)
    inputs = Inputs()
    switch = android_switch.AndroidAccountSwitch("小号A", inputs=inputs, ocr_engine=Ocr(), bilibili=True)
    results = [switch.step() for _ in frames]
    assert results == ["acted", "done"]
    assert inputs.clicks == [(640, 403)]  # 设计坐标 (960,605) → 虚拟屏 (640,403)


def test_record_box_opens_mobile_dropdown_triangle(monkeypatch, no_zoom):
    """手机 4.8 登录框显示别的账号时要点准右侧下拉三角，不能点在账号行空白处。"""
    frames = [
        [("登录其他账号", 680, 360, 200, 30), ("浅帅gy", 750, 425, 200, 38), ("进入游戏", 800, 800, 120, 40)],
    ]
    state = fake_state(frames)
    monkeypatch.setattr(android_switch, "auto", state)
    inputs = Inputs()
    switch = android_switch.AndroidAccountSwitch("155******57", inputs=inputs, ocr_engine=Ocr())
    assert [switch.step() for _ in frames] == ["acted"]
    assert inputs.clicks == [(865, 296)]  # 设计坐标 (1298, 444) 换算到 1280×720 虚拟屏
    assert android_switch.MOBILE_TRIANGLE_X != 1198


def test_record_list_swipe_uses_virtual_screen_coordinates(monkeypatch, no_zoom):
    state = fake_state([[("登录其他账号", 680, 360, 200, 30), ("138******11", 700, 420, 200, 30),
                         ("昨天", 950, 460, 60, 30), ("138******22", 700, 480, 200, 30)]])
    monkeypatch.setattr(android_switch, "auto", state)
    inputs = Inputs()
    switch = android_switch.AndroidAccountSwitch("138******66", inputs=inputs, ocr_engine=Ocr(), clock=lambda: 10.0)
    assert switch.step() == "acted"
    assert inputs.clicks == [("drag", 640, 440, 640, 300)]
    assert android_switch.MOBILE_SCROLL_PATH[1] < 820  # 手机列表起点避开底部「登录其他账号」


def test_in_game_switch_clicks_sdk_phone_icon_on_virtual_screen(monkeypatch, no_zoom):
    """游戏内切换入口确认已在主界面后，复用主线模板定位点手机图标，不先杀游戏进程。"""
    from module.screen import screen as screen_manager

    state = fake_state([[("12+", 52, 67, 86, 56)]])
    monkeypatch.setattr(android_switch, "auto", state)
    inputs = Inputs()
    clicked = []

    def click_screen(target):
        clicked.append(target)
        # 主线模板定位到设计坐标 (76, 80)，换算到 1280×720 虚拟屏为 (51, 53)
        return inputs.mouse_click(51, 53)

    monkeypatch.setattr(screen_manager, "click_screen", click_screen)
    switch = android_switch.AndroidAccountSwitch("155******57", inputs=inputs, ocr_engine=Ocr(),
                                                 in_game=True, clock=lambda: 10.0,
                                                 main_screen=lambda: True, menu_screen=lambda: False)
    assert switch.step() == "acted"
    assert clicked == ["main"]
    assert inputs.clicks == [(51, 53)]
    assert switch.acted is True


def test_click_phone_reuses_mainline_screen_click_screen(monkeypatch):
    """点手机完全照主线 screen.click_screen('main')，匹配不到就不点，不回退固定坐标。"""
    from module.screen import screen as screen_manager

    called = []
    results = iter((False, True))

    def click_screen(target):
        called.append(target)
        return next(results)

    monkeypatch.setattr(screen_manager, "click_screen", click_screen)
    assert android_switch._click_phone() is False
    assert android_switch._click_phone() is True
    assert called == ["main", "main"]

    def broken(_target):
        raise RuntimeError("模板缺失")

    monkeypatch.setattr(screen_manager, "click_screen", broken)
    assert android_switch._click_phone() is False


def test_screen_matches_excludes_menu_when_checking_main(monkeypatch):
    """手机菜单页左上角同位置也有图标：先判 menu，避免把菜单误判成主界面重复点手机。"""
    from module.screen import screen as screen_manager

    checked = []

    def check_screen(name, *, take_screenshot=False):
        checked.append((name, take_screenshot))
        return name == "menu"

    monkeypatch.setattr(screen_manager, "check_screen", check_screen)
    assert android_switch._screen_matches("main") is False
    assert checked == [("menu", False)]  # 命中手机菜单直接排除主界面
    assert android_switch._screen_matches("menu") is True


def test_in_game_switch_waits_on_boot_without_clicking_or_stage_event(monkeypatch, no_zoom):
    """游戏还在启动/标题页时局内切换不盲点、不提前点亮「切换账号」阶段。"""
    frames = [
        [("警告：游戏前详阅", 850, 500, 260, 40)],
        [("点击进入", 600, 800, 120, 40), ("登出", 1780, 300, 60, 30)],
    ]
    state = fake_state(frames)
    monkeypatch.setattr(android_switch, "auto", state)
    inputs = Inputs()
    switch = android_switch.AndroidAccountSwitch("155******57", inputs=inputs, ocr_engine=Ocr(),
                                                 in_game=True, clock=lambda: 10.0,
                                                 main_screen=lambda: False, menu_screen=lambda: False)
    assert switch.step() == "idle"
    assert switch.acted is False
    assert switch.step() == "idle"
    assert switch.acted is False
    assert inputs.clicks == []


