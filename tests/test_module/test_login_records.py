"""游戏登录框里切换账号的判断规则。用假号码和实机截图量出来的坐标，不碰游戏。"""

import re
from dataclasses import replace

import pytest

from module.accounts.errors import AccountError
from module.accounts.login_records import (
    BANNER,
    DIALOG,
    Line,
    LoginSwitch,
    accounts_in,
    banner_account,
    classify,
    mask_hint,
    same_account,
    with_zoomed,
    zoom_areas,
)

TARGET, OTHER = "155******08", "166******08"  # 后两位相同，只能靠开头区分


def line(text, x, y, w=100, h=28):
    return Line(text, x, y, w, h)


def title():
    return [line("登出", 1809, 384, 41, 34), line("退出", 1805, 483, 47, 26), line("点击进入", 906, 999, 106, 31)]


def start_screen():
    return [line("登出", 1807, 388, 43, 27), line("退出", 1806, 484, 46, 25), line("开始游戏", 871, 814, 196, 48),
            line("星穹列车", 927, 898, 103, 28)]


def logout_dialog():
    return title() + [
        line("退出登录", 910, 397, 100, 28),
        line("退出并清除登录记录", 691, 465, 218, 22),
        line("下次在该设备需要重新登录当前账号", 718, 500, 288, 23),
        line("退出并保留登录记录", 714, 558, 195, 23),
        line("下次在该设备支持自动登录当前账号，请确保设备可信", 718, 593, 433, 22),
        line("取消", 784, 662, 57, 33),
        line("退出", 1059, 662, 58, 33),
    ]


def logged_out():
    return [line("12+", 52, 67, 86, 56), line("登入", 1807, 185, 43, 44), line("退出", 1806, 292, 45, 26)]


def record_box(current):
    return logged_out() + [line("miHoYo", 870, 368, 179, 60), line(current, 785, 482, 115, 27),
                           line("进入游戏", 909, 611, 104, 31), line("登录其他账号", 887, 690, 146, 27)]


def record_list(current, rows):
    lines = logged_out() + [line("miHoYo", 870, 368, 179, 60), line(current, 785, 482, 115, 27)]
    y = 549
    for text, when in rows:
        lines += [line(text, 785, y, 115, 27), line(when, 789, y + 42, 68, 24)]
        y += 89
    return lines + [line("登录其他账号", 898, y + 1, 123, 23)]


def welcome(shown):
    return start_screen() + [line(f"{shown}，欢迎进入游戏", 827, 170, 351, 32)]


def pieces(item):
    """放大重认时一行常被拆成号码头、星号、号码尾几段。"""
    parts = [part for part in re.split(r"(\*+)", item.text) if part]
    width = item.w / len(parts)
    return [Line(part, item.x + width * index, item.y, width, item.h) for index, part in enumerate(parts)]


def clipped_ocr(frame, clipped, *, zoom=True):
    """原尺寸下目标号码被吞掉星号旁边的字，放大重认的读法是对的，只是拆成了几段。"""

    def read():
        truth = frame()
        lines = [replace(item, text=item.text.replace(TARGET, clipped)) for item in truth]
        for area in zoom_areas(lines) if zoom else ():
            lines = with_zoomed(lines, area, [piece for item in truth if item.inside(area) for piece in pieces(item)])
        return lines

    return read


class FakeGame:
    """按点击切换画面的假游戏。点到删除记录、清除登录记录或退出游戏就直接判错。"""

    def __init__(self, *, current=OTHER, records=((OTHER, "刚刚"), (TARGET, "46分钟前")), keep=True,
                 keep_clickable=True, valid=(TARGET, OTHER), screen="title"):
        self.screen, self.current, self.records = screen, current, list(records)
        self.keep, self.keep_clickable, self.valid = keep, keep_clickable, set(valid)
        self.clicks, self.time = [], 0.0

    def frame(self):
        self.time += 10
        if self.screen == "welcome":
            self.screen = "start"
            return welcome(self.current)
        return {
            "title": title,
            "start": start_screen,
            "logout": logout_dialog,
            "box": lambda: record_box(self.current),
            "list": lambda: record_list(self.current, self.records),
            "credentials": lambda: [line("输入手机号", 800, 480, 200, 28), line("获取验证码", 900, 560, 120, 28)],
            "verify": lambda: [line("请完成安全验证", 820, 420, 280, 30)],
        }[self.screen]()

    def checked(self, keep_line, clear_line):
        return self.keep, not self.keep

    def click(self, x, y):
        self.clicks.append((round(x), round(y)))
        assert not (x >= 1740 and 470 <= y <= 520), "点到了退出游戏"
        assert not (x >= 1230 and 330 <= y <= 390), "点到了登录框的关闭按钮"
        if self.screen == "title" or self.screen == "start":
            if x >= 1740 and 370 <= y <= 430:
                self.screen = "logout"
        elif self.screen == "logout":
            assert not (y < 520 and x < 960), "点到了退出并清除登录记录"
            if 1040 <= x <= 1140 and 650 <= y <= 700:
                if self.keep:
                    self.screen = "box"
            elif 760 <= x <= 860 and 650 <= y <= 700:
                self.screen = "title"
            elif 540 <= y <= 600 and self.keep_clickable:
                self.keep = True
        elif self.screen == "box":
            if abs(x - 1198) < 30 and abs(y - 495) < 20:
                self.screen = "list"
            elif 900 <= x <= 1020 and 600 <= y <= 650:
                self.screen = "welcome" if self.current in self.valid else "credentials"
        elif self.screen == "list":
            assert x < 1140, "点到了删除登录记录"
            for index, (text, _) in enumerate(self.records):
                if abs(y - (562 + 89 * index)) < 20:
                    self.current = text
                    self.screen = "box"

    def switch(self, **options):
        options.setdefault("logout", True)
        return LoginSwitch(TARGET, frame=self.frame, click=self.click, checked=self.checked,
                           clock=lambda: self.time, **options)


def run(switch, limit=30):
    for _ in range(limit):
        if switch.step() == "done":
            return True
    return False


@pytest.mark.parametrize(("value", "expected"), [
    ("15512345608", "155******08"),
    ("+86 155-1234-5608", "155******08"),
    ("155＊＊＊＊＊＊08", "155******08"),
    ("Player.One@Example.com", "p***@example.com"),
    ("pl***@example.com", "pl***@example.com"),
    ("小号A", "小号a"),
    ("小**号", "小**号"),
    ("米游社昵称", "米游社昵称"),
    ("", ""),
])
def test_hint_keeps_only_masked_form(value, expected):
    assert mask_hint(value) == expected


@pytest.mark.parametrize("value", ["155", "******08", "155******", "1*5", "小*", "x" * 70])
def test_hint_needs_both_ends(value):
    with pytest.raises(ValueError):
        mask_hint(value)


def test_matching_accepts_miyoushe_nickname():
    assert same_account("小号A", "小号a")
    assert same_account("小号A", " 小号A ")
    assert not same_account("小号A", "小号B")
    assert same_account("小**号", "小***号")
    assert not same_account("小**号", "小***哥")
    assert banner_account("小号A，欢迎进入游戏") == "小号A"
    shown = accounts_in(record_list("小号A", [("小号A", "刚刚"), ("大号B", "3天前")]))
    assert [item.text for item in shown] == ["小号A", "小号A", "大号B"]


def test_title_and_logged_out_do_not_require_desktop_button_areas():
    # 手机版右侧按钮的安全边距与电脑版不同，坐标不在 RIGHT_BUTTONS 里也要能认出来。
    title_lines = [line("设置", 1560, 240, 50, 30), line("登出", 1600, 420, 50, 30),
                   line("点击进入", 800, 880, 100, 30)]
    assert classify(title_lines) == "title"
    assert classify([line("登入", 1600, 260, 50, 30), line("退出", 1600, 360, 50, 30)]) == "logged_out"


def test_nickname_banner_is_not_used_to_verify_in_game_name():
    # 米游社登录昵称和游戏内昵称可能不同：没进入时仍要登出切号，进入后不因横幅不同报错。
    switch = LoginSwitch("浅帅", logout=True, frame=lambda: welcome("浅帅gy"), click=lambda x, y: None,
                         checked=lambda keep, clear: (True, False))
    assert switch.step() == "waiting" and switch.need_logout
    switch.entered = True
    assert switch.step() == "done"


def confirm_switch():
    return title() + [line("确认切换账号？", 860, 470, 200, 30),
                      line("取消", 760, 660, 57, 30), line("确认", 1060, 660, 57, 30)]


def test_record_list_scrolls_down_to_find_target():
    other = "137******90"
    first = record_list(other, [(other, "刚刚")])
    second = record_list(other, [(TARGET, "刚刚")])
    frames = [first, second]
    swipes, clicks = [], []

    def frame():
        return frames[0]

    def swipe(x1, y1, x2, y2):
        swipes.append((x1, y1, x2, y2))
        frames[0] = second

    switch = LoginSwitch(TARGET, logout=True, frame=frame,
                         click=lambda x, y: clicks.append((round(x), round(y))),
                         checked=lambda keep, clear: (True, False), swipe=swipe, clock=lambda: 10.0)
    assert switch.step() == "acted"
    assert swipes == [(960, 820, 960, 480)]  # 手指向上滑，让下方记录滚上来
    assert clicks == []
    assert switch.step() == "acted"
    assert clicks and clicks[0][1] == 549 + 13  # 点目标行的号码，不是删除按钮


def test_record_list_stops_after_reaching_bottom():
    other = "137******90"
    frame = lambda: record_list(other, [(other, "刚刚")])
    swipes = []
    switch = LoginSwitch(TARGET, logout=True, frame=frame, click=lambda x, y: None,
                         checked=lambda keep, clear: (True, False),
                         swipe=lambda *args: swipes.append(args), clock=lambda: 10.0)
    # 前两次滑动后画面不变，判定到底并给出缺失账号的明确错误。
    with pytest.raises(AccountError) as error:
        for _ in range(8):
            switch.step()
    assert error.value.reason == "account_record_missing"


def test_record_list_without_time_still_scrolls_down():
    """手机版下拉列表可能漏读时间字样，只要出现多行账号就应下滑继续找目标。"""
    other = "137******90"
    first = [ln for ln in record_list(other, [(other, "刚刚"), ("166******90", "3天前")])
             if ln.text not in ("刚刚", "3天前")]
    assert classify(first) == "record_list"
    second = record_list(other, [(TARGET, "刚刚")])
    frames, swipes, clicks = [first, second], [], []

    def swipe(x1, y1, x2, y2):
        swipes.append((x1, y1, x2, y2))
        frames[0] = second

    switch = LoginSwitch(TARGET, logout=True, frame=lambda: frames[0],
                         click=lambda x, y: clicks.append((round(x), round(y))),
                         checked=lambda keep, clear: (True, False), swipe=swipe, clock=lambda: 10.0)
    assert switch.step() == "acted"
    assert swipes == [(960, 820, 960, 480)]
    assert clicks == []
    assert switch.step() == "acted"
    assert clicks and clicks[0][1] == 549 + 13


def test_dropdown_without_others_label_is_still_record_list():
    """下拉列表遮住「登录其他账号」时，出现两行以上账号仍判定为记录列表。"""
    rows = [line("138******11", 785, 549, 115, 27), line("166******90", 785, 638, 115, 27)]
    assert classify(rows) == "record_list"
    assert classify(record_box("138******11")) == "record_box"


def test_unrecognized_screen_after_record_box_still_scrolls():
    """点开下拉三角后 OCR 认不出画面（归为 other）时，也要继续下滑找目标账号。"""
    other = "137******90"
    frames = [record_box(other), [line("miHoYo", 870, 368, 179, 60)]]
    swipes, clicks = [], []

    def swipe(x1, y1, x2, y2):
        swipes.append((x1, y1, x2, y2))
        frames[0] = record_list(other, [(TARGET, "刚刚")])

    switch = LoginSwitch(TARGET, logout=True, frame=lambda: frames[0],
                         click=lambda x, y: clicks.append((round(x), round(y))),
                         checked=lambda keep, clear: (True, False), swipe=swipe, clock=lambda: 10.0)
    assert switch.step() == "acted"  # 登录框点下拉三角
    assert clicks == [(1198, 496)]
    frames[0] = frames[1]  # 点开下拉后 OCR 认不出画面
    assert switch.step() == "acted"  # 其他画面下滑
    assert swipes == [(960, 820, 960, 480)]
    assert switch.step() == "acted"  # 下滑后点到目标账号
    assert clicks[-1][1] == 549 + 13


def test_record_list_scrolls_when_account_lines_unreadable():
    """账号行 OCR 全漏读时，仍按列表下滑而不是干等或误报缺失账号。"""
    other = "137******90"
    first = [ln for ln in record_list(other, [(other, "刚刚")]) if not same_account(other, ln.text)]
    assert classify(first) == "record_list"
    second = record_list(other, [(TARGET, "刚刚")])
    frames, swipes, clicks = [first, second], [], []

    def swipe(x1, y1, x2, y2):
        swipes.append((x1, y1, x2, y2))
        frames[0] = second

    switch = LoginSwitch(TARGET, logout=True, frame=lambda: frames[0],
                         click=lambda x, y: clicks.append((round(x), round(y))),
                         checked=lambda keep, clear: (True, False), swipe=swipe, clock=lambda: 10.0)
    assert switch.step() == "acted"
    assert swipes == [(960, 820, 960, 480)]
    assert switch.step() == "acted"
    assert clicks and clicks[0][1] == 549 + 13


def test_unknown_screen_without_text_does_not_swipe():
    """Android 多账号：见过记录列表后画面完全读不出文字时，不按固定坐标盲滑，只等待。"""
    other = "137******90"
    frames = [record_list(other, [(other, "刚刚")]), [line("点击进入", 906, 999, 106, 31)]]
    swipes = []

    def swipe(*args):
        swipes.append(args)

    switch = LoginSwitch(TARGET, logout=True, frame=lambda: frames[0],
                         click=lambda x, y: None,
                         checked=lambda keep, clear: (True, False), swipe=swipe,
                         clock=lambda: 10.0, page_error_after=45.0)
    assert switch.step() == "acted"  # 记录列表里没有目标账号，正常下滑
    assert swipes == [(960, 820, 960, 480)]
    frames[0] = frames[1]  # 偶发异常画面：一行文字都读不出来
    assert switch.step() == "waiting"  # 不再盲滑固定坐标
    assert len(swipes) == 1


def test_unknown_screen_after_records_raises_page_error():
    """Android 多账号：流程深入登录界面后长时间停在识别不了的画面，报错交回上层触发杀后台重启切号。"""
    other = "137******90"
    now = [100.0]
    frames = [record_list(other, [(other, "刚刚")]), [line("点击进入", 906, 999, 106, 31)]]

    def frame():
        return frames[0]

    def swipe(*args):
        frames[0] = frames[1]

    switch = LoginSwitch(TARGET, logout=True, frame=frame, click=lambda x, y: None,
                         checked=lambda keep, clear: (True, False), swipe=swipe,
                         clock=lambda: now[0], page_error_after=45.0)
    assert switch.step() == "acted"  # 记录列表下滑
    frames[0] = frames[1]  # 之后一直停在识别不了的画面
    now[0] = 120.0
    assert switch.step() == "waiting"  # 没到阈值先等待
    now[0] = 170.0
    with pytest.raises(AccountError) as error:
        switch.step()
    assert error.value.reason == "account_page_unknown"


def test_desktop_switch_keeps_original_unknown_screen_behavior():
    """不传 page_error_after 时桌面端沿用原逻辑：仍按记录列表坐标下滑，也不新报页面异常。"""
    other = "137******90"
    now = [10.0]
    frames = [record_list(other, [(other, "刚刚")]), [line("点击进入", 906, 999, 106, 31)]]
    swipes = []

    def swipe(*args):
        swipes.append(args)

    switch = LoginSwitch(TARGET, logout=True, frame=lambda: frames[0],
                         click=lambda x, y: None,
                         checked=lambda keep, clear: (True, False), swipe=swipe, clock=lambda: now[0])
    assert switch.step() == "acted"
    frames[0] = frames[1]
    now[0] = 12.0
    assert switch.step() == "acted"  # 空签名不挡桌面端，仍按原逻辑下滑
    assert len(swipes) == 2

def test_confirm_switch_dialog_clicks_confirm_only():
    assert classify(confirm_switch()) == "confirm_switch"
    # 只有标题和「确认」，没有左边的「取消」时不算这个弹窗，也不点任何按钮。
    without_cancel = [line("确认切换账号？", 860, 470, 200, 30), line("确认", 1060, 660, 57, 30)]
    assert classify(without_cancel) != "confirm_switch"
    clicks = []
    switch = LoginSwitch(TARGET, logout=True, frame=lambda: confirm_switch(),
                         click=lambda x, y: clicks.append((round(x), round(y))),
                         checked=lambda keep, clear: (True, False))
    assert switch.step() == "acted"
    assert clicks == [(1088, 675)]  # 只点「确认」，不点「取消」


class BilibiliGame:
    """B 服登录窗：按参考任务包流程「手机图标→退出账号→确认→同意→选账号→登录」。"""

    def __init__(self):
        self.screen = "title"
        self.time = 0.0
        self.clicks = []

    def frame(self):
        self.time += 10
        if self.screen == "title":
            return [line("点击进入", 906, 999, 106, 31)]
        if self.screen == "menu":
            return [line("退出账号", 1730, 970, 150, 40)]
        if self.screen == "confirm":
            return [line("确认", 1040, 650, 60, 34)]
        if self.screen == "agree":
            return [line("同意并继续", 940, 660, 200, 36)]
        if self.screen == "list":
            return [line("小号A", 820, 520, 100, 30), line("大号B", 820, 580, 100, 30)]
        if self.screen == "login":
            return [line("小号A", 820, 520, 100, 30), line("登录", 930, 560, 60, 30)]
        return []

    def click(self, x, y):
        self.clicks.append((round(x), round(y)))
        if self.screen == "title" and abs(x - 76) < 5 and abs(y - 80) < 5:
            self.screen = "menu"
        elif self.screen == "menu" and x >= 1700 and y >= 940:
            self.screen = "confirm"
        elif self.screen == "confirm" and y >= 630:
            self.screen = "agree"
        elif self.screen == "agree" and y >= 640:
            self.screen = "list"
        elif self.screen == "list" and abs(x - 979) < 30 and abs(y - 442) < 30:
            self.screen = "list"
        elif self.screen == "list" and x <= 980 and 500 <= y <= 620:
            self.screen = "login"
        elif self.screen == "login" and 900 <= x <= 1000 and 540 <= y <= 600:
            self.screen = "title"


def bili_box(current):
    """B 服「登录记录」弹窗（设计坐标 1920×1080）。"""
    return [line("bilibili游戏", 840, 210, 240, 40),
            line("登录记录", 900, 290, 120, 30),
            line(current, 780, 410, 140, 30),
            line("登录", 930, 590, 60, 30),
            line("切换其他账号", 880, 705, 160, 28)]


def bili_list(current, rows):
    return bili_box(current) + [line(name, 780, 470 + i * 55, 140, 30) for i, name in enumerate(rows)]


def test_bilibili_switching_follows_reference_flow():
    """B 服沿用官服登录记录状态机，用 B 服坐标展开下拉、选账号、点登录。"""
    class Game:
        def __init__(self):
            self.screen = "box"
            self.time = 0.0
            self.clicks = []

        def frame(self):
            self.time += 10
            return {"box": bili_box(OTHER), "list": bili_list(OTHER, ["小号A", TARGET]),
                    "picked": bili_list(OTHER, ["小号A", TARGET]),
                    "welcome": welcome(TARGET)}[self.screen]

        def click(self, x, y):
            self.clicks.append((round(x), round(y)))
            if self.screen == "box":
                self.screen = "list"
            elif self.screen == "list" and y < 590:
                self.screen = "picked"
            elif self.screen == "picked" and y >= 590:
                self.screen = "welcome"

    game = Game()
    switch = LoginSwitch(TARGET, logout=True, bilibili=True, frame=game.frame, click=game.click,
                         checked=lambda keep, clear: (True, False), clock=lambda: game.time)
    assert run(switch, limit=20)
    assert game.clicks[0] == (1209, 425)  # 点 B 服下拉三角展开账号页
    assert (820, 540) in game.clicks  # 点目标账号行
    assert (960, 605) in game.clicks  # 点 B 服「登录」按钮


def test_cn_in_game_switch_follows_screenshot_entry():
    """官服「游戏内切换账号」按实机截图顺序：主界面手机图标→手机菜单右下角退出→返回登录页确认→标题页登出→确认切换账号→登录框选账号。"""
    class Game:
        def __init__(self):
            self.screen = "main"
            self.time = 0.0
            self.clicks = []

        def frame(self):
            self.time += 10
            return {
                "main": [line("12+", 52, 67, 86, 56)],
                # 手机菜单右侧栏只有图标，OCR 读不到「退出」文字。
                "menu": [line("好友", 880, 300, 60, 26), line("委托", 1080, 300, 60, 26)],
                "return_dialog": [line("提示", 940, 220, 60, 30),
                                  line("是否返回登录页面？", 820, 360, 280, 30),
                                  line("取消", 670, 690, 58, 28), line("确认", 1190, 690, 60, 28)],
                "title": [line("登出", 1785, 365, 44, 32), line("开始游戏", 850, 580, 160, 40)],
                "confirm": [line("确认切换账号？", 850, 400, 220, 30),
                            line("取消", 720, 586, 57, 30), line("确认", 1133, 586, 58, 30)],
                "logged_out": logged_out(),
                "box": record_box(TARGET),
                "welcome": welcome(TARGET),
            }[self.screen]

        def click(self, x, y):
            self.clicks.append((round(x), round(y)))
            self.screen = {
                "main": "menu", "menu": "return_dialog", "return_dialog": "title",
                "title": "confirm", "confirm": "logged_out", "logged_out": "box", "box": "welcome",
            }[self.screen]

    game = Game()
    switch = LoginSwitch(TARGET, logout=True, in_game=True, frame=game.frame, click=game.click,
                         checked=lambda keep, clear: (True, False), clock=lambda: game.time,
                         in_game_main=lambda: game.screen == "main",
                         in_game_menu=lambda: game.screen == "menu")
    assert [switch.step() for _ in range(7)] == ["acted"] * 7
    assert game.clicks[0] == (76, 80)  # 左上角手机图标（只在确认主界面后点）
    assert (1856, 975) in game.clicks  # 手机菜单右侧栏最下角退出图标（无文字，按实测坐标兜底）
    assert (1220, 704) in game.clicks  # 「是否返回登录页面？」弹窗的「确认」
    assert (1807, 381) in game.clicks  # 标题页右侧「登出」
    assert (1162, 601) in game.clicks  # 「确认切换账号？」弹窗的「确认」
    assert (1806, 740) not in game.clicks  # 旧坐标点在菜单空白处，不能再用
    assert len(game.clicks) == 7
    assert switch.step() == "done"  # 已进入目标账号


def test_no_login_click_after_entering_target():
    """点过「进入游戏」后，进场过渡画面被认成未登录标题页时不再点「登入」乱开登录框。"""

    class Game:
        def __init__(self):
            self.screen = "box"
            self.time = 0.0
            self.clicks = []

        def frame(self):
            self.time += 10
            screen = self.screen
            if screen == "splash":
                self.screen = "title"  # 过渡画面只停留一帧，下一帧回到已登录的标题页
            return {
                "box": record_box(TARGET),
                "splash": logged_out(),
                "title": title(),
            }[screen]

        def click(self, x, y):
            self.clicks.append((round(x), round(y)))
            if self.screen == "box":
                self.screen = "splash"

    game = Game()
    switch = LoginSwitch(TARGET, logout=True, frame=game.frame, click=game.click,
                         checked=lambda keep, clear: (True, False), clock=lambda: game.time)
    assert switch.step() == "acted"  # 登录框里当前选中的就是目标账号，点「进入游戏」
    assert switch.entered
    assert switch.step() == "waiting"  # 进场过渡画面被认成未登录标题页：只等待，不点「登入」
    assert switch.step() == "done"  # 回到标题页：切号完成，交回原启动流程
    assert len(game.clicks) == 1


def test_return_login_dialog_is_classified_and_uses_measured_confirm_fallback():
    """手机菜单退出后的「是否返回登录页面？」弹窗，漏读「确认」时仍点实测确认坐标。"""
    dialog = [line("提示", 940, 220, 60, 30), line("是否返回登录页面？", 820, 360, 280, 30),
              line("取消", 670, 690, 58, 28), line("确认", 1190, 690, 60, 28)]
    assert classify(dialog) == "return_login"

    class Game:
        def __init__(self):
            self.screen, self.time, self.clicks = "main", 0.0, []

        def frame(self):
            self.time += 10
            return {"main": [line("12+", 52, 67, 86, 56)],
                    "menu": [line("好友", 880, 300, 60, 26)],
                    "dialog": [item for item in dialog if item.text != "确认"]}[self.screen]

        def click(self, x, y):
            self.clicks.append((round(x), round(y)))
            self.screen = {"main": "menu", "menu": "dialog", "dialog": "title"}[self.screen]

    game = Game()
    switch = LoginSwitch(TARGET, logout=True, in_game=True, frame=game.frame, click=game.click,
                         checked=lambda keep, clear: (True, False), clock=lambda: game.time,
                         in_game_main=lambda: game.screen == "main", in_game_menu=lambda: game.screen == "menu")
    assert [switch.step() for _ in range(3)] == ["acted"] * 3
    assert game.clicks[0] == (76, 80)
    assert game.clicks[1] == (1856, 975)  # 点手机菜单右侧栏最下角退出图标
    assert game.clicks[2] == (1220, 704)  # 漏读「确认」时用实测坐标兜底


def test_cn_in_game_waits_until_main_screen_before_clicking():
    """启动/加载/标题页期间局内入口不点击、不进入「切换账号」阶段；确认主界面后才点手机图标。"""
    class Game:
        def __init__(self):
            self.screen = "splash"
            self.time = 0.0
            self.clicks = []

        def frame(self):
            self.time += 10
            return {
                "splash": [line("警告：游戏前详阅", 850, 500, 260, 40)],
                "title": title(),
                "main": [line("12+", 52, 67, 86, 56)],
            }[self.screen]

        def click(self, x, y):
            self.clicks.append((round(x), round(y)))

    game = Game()
    switch = LoginSwitch(TARGET, logout=True, in_game=True, frame=game.frame, click=game.click,
                         checked=lambda keep, clear: (True, False), clock=lambda: game.time,
                         in_game_main=lambda: game.screen == "main",
                         in_game_menu=lambda: False)
    assert classify(game.frame()) == "boot"
    assert switch.step() == "idle"  # 启动画面：不点、不开始切号
    assert game.clicks == []
    game.screen = "title"
    assert switch.step() == "idle"  # 标题页交给原启动流程点「点击进入」
    assert game.clicks == []
    game.screen = "main"
    assert switch.step() == "acted"  # 确认进入主界面后状态机才真正点手机图标
    assert game.clicks == [(76, 80)]


def test_cn_in_game_phone_click_uses_template_and_retries_once():
    """主线式点手机：只在确认主界面且非手机菜单时点，没打开菜单最多补发一次，不反复点同一位置。"""
    class Game:
        def __init__(self):
            self.time = 0.0
            self.phone_clicks = []
            self.clicks = []

        def frame(self):
            self.time += 2
            return [line("12+", 52, 67, 86, 56)]

        def phone_click(self):
            self.phone_clicks.append(round(self.time))
            return True  # 模板定位点一次，但界面始终留在主界面

        def click(self, x, y):
            self.clicks.append((round(x), round(y)))

    game = Game()
    switch = LoginSwitch(TARGET, logout=True, in_game=True, frame=game.frame, click=game.click,
                         checked=lambda keep, clear: (True, False), clock=lambda: game.time,
                         in_game_main=lambda: True, in_game_menu=lambda: False,
                         phone_click=game.phone_click, page_error_after=10)
    assert switch.step() == "acted"  # stage=phone 模板定位点一次
    assert switch.step() == "acted"  # stage=exit 确认仍在 main，按主线补发一次
    for _ in range(8):
        assert switch.step() == "waiting"
    assert len(game.phone_clicks) == 2
    assert game.clicks == []


def test_cn_in_game_menu_icon_does_not_repeat_phone_click():
    """点开手机后菜单页同位置图标也命中主界面模板，但菜单互斥后不再重复点手机，直接走菜单退出。"""
    class Game:
        def __init__(self):
            self.time = 0.0
            self.phone_clicks = 0
            self.clicks = []
            self.in_menu = False

        def frame(self):
            self.time += 1
            return ([line("好友", 880, 300, 60, 26)] if self.in_menu
                    else [line("12+", 52, 67, 86, 56)])

        def phone_click(self):
            self.phone_clicks += 1
            self.in_menu = True
            return True

        def click(self, x, y):
            self.clicks.append((round(x), round(y)))

    game = Game()
    # 菜单页左上角图标导致两个模板同时命中：主界面与手机菜单必须互斥，菜单优先
    switch = LoginSwitch(TARGET, logout=True, in_game=True, frame=game.frame, click=game.click,
                         checked=lambda keep, clear: (True, False), clock=lambda: game.time,
                         in_game_main=lambda: True, in_game_menu=lambda: game.in_menu,
                         phone_click=game.phone_click, page_error_after=10)
    assert switch.step() == "acted"  # 首次点手机
    assert switch.step() == "waiting"  # 菜单已展开，等待 2 秒后再点退出
    assert switch.step() == "acted"  # 按手机菜单退出按钮兜底
    assert switch._cn_entry == "confirm"
    assert game.phone_clicks == 1
    assert game.clicks == [(1856, 975)]


def test_cn_in_game_unknown_page_triggers_page_error():
    """点过手机后卡在既非主界面也非手机菜单的异常页，超时报 account_page_unknown 交回保底。"""
    class Game:
        def __init__(self):
            self.time = 0.0
            self.phone_clicks = 0
            self.clicks = []
            self.unknown = False

        def frame(self):
            self.time += 30
            return ([line("限时活动", 400, 300, 80, 30)] if self.unknown
                    else [line("12+", 52, 67, 86, 56)])

        def phone_click(self):
            self.phone_clicks += 1
            self.unknown = True
            return True

        def click(self, x, y):
            self.clicks.append((round(x), round(y)))

    game = Game()
    switch = LoginSwitch(TARGET, logout=True, in_game=True, frame=game.frame, click=game.click,
                         checked=lambda keep, clear: (True, False), clock=lambda: game.time,
                         in_game_main=lambda: not game.unknown, in_game_menu=lambda: False,
                         phone_click=game.phone_click, page_error_after=60)
    assert switch.step() == "acted"  # t=30 点手机进入 exit
    assert switch.step() == "waiting"  # t=60 异常页开始计时
    assert switch.step() == "waiting"  # t=90 还没到 60 秒
    with pytest.raises(AccountError) as error:
        switch.step()  # t=120 超过 60 秒触发保底
    assert error.value.reason == "account_page_unknown"
    assert game.phone_clicks == 1
    assert game.clicks == []


def test_boot_screens_are_not_misread_as_login_records():
    """健康游戏忠告/启动 logo 的成段文字不能当成登录记录列表去滑动或点账号。"""
    boot = [line("抵制不良游戏，拒绝盗版游戏。注意自我保护，谨防受骗上当。", 300, 380, 1300, 26),
            line("适度游戏益脑，沉迷游戏伤身。合理安排时间，享受健康生活。", 300, 430, 1300, 26),
            line("健康游戏忠告", 820, 320, 250, 34)]
    assert classify(boot) == "boot"
    assert classify([line("警告：游戏前详阅", 850, 480, 260, 40)]) == "boot"


def test_bilibili_account_list_scrolls_when_target_not_visible():
    """B 服登录记录下拉列表一屏找不到目标时同样下滑，不直接等待超时。"""
    class Game:
        def __init__(self):
            self.screen = "box"
            self.time = 0.0
            self.clicks = []
            self.swipes = []

        def frame(self):
            self.time += 10
            return {
                "box": bili_box(OTHER),
                "list1": bili_list(OTHER, ["小号A", "小号B"]),
                "list2": bili_list(OTHER, ["目标D"]),
                "welcome": welcome("目标D"),
            }[self.screen]

        def click(self, x, y):
            self.clicks.append((round(x), round(y)))
            if self.screen == "box":
                self.screen = "list1"
            elif self.screen == "list2" and y >= 590:  # 点「登录」
                self.screen = "welcome"
            elif self.screen == "welcome":
                self.screen = "done"

        def swipe(self, x1, y1, x2, y2):
            self.swipes.append((x1, y1, x2, y2))
            self.screen = "list2"

    game = Game()
    switch = LoginSwitch("目标D", logout=True, bilibili=True, frame=game.frame, click=game.click,
                         checked=lambda keep, clear: (True, False), swipe=game.swipe,
                         clock=lambda: game.time)
    assert run(switch, limit=10)
    assert game.swipes == [(950, 780, 950, 420)]  # 在 B 服账号列表区域内部下滑，不沿用官服路径
    assert (820, 485) in game.clicks  # 点下滑后出现的目标账号
    assert (960, 605) in game.clicks  # 点登录


def test_bilibili_falls_back_to_account_area_without_account_name():
    """B 服 OCR 读不到账号名时按坐标点账号页并登录，不误点「退出账号」。"""
    class Game:
        def __init__(self):
            self.screen = "box"
            self.time = 0.0
            self.clicks = []
            self.swipes = []

        def frame(self):
            self.time += 10
            return {
                "box": bili_box(""),
                "list": [line("登录记录", 900, 290, 120, 30), line("登录", 930, 590, 60, 30),
                         line("切换其他账号", 880, 705, 160, 28)],
                "welcome": welcome(TARGET),
            }[self.screen]

        def click(self, x, y):
            self.clicks.append((round(x), round(y)))
            if self.screen == "box":
                self.screen = "list"
            elif self.screen == "list" and y >= 590:
                self.screen = "welcome"

        def swipe(self, x1, y1, x2, y2):
            self.swipes.append((x1, y1, x2, y2))

    game = Game()
    switch = LoginSwitch(TARGET, logout=True, bilibili=True, frame=game.frame, click=game.click,
                         checked=lambda keep, clear: (True, False), swipe=game.swipe,
                         clock=lambda: game.time)
    assert run(switch, limit=15)
    assert game.clicks[0] == (1209, 444)  # 点 B 服下拉三角
    assert (720, 450) in game.clicks  # 按坐标点账号页首行
    assert (960, 605) in game.clicks  # 点「登录」
    assert all(not (x >= 1700 and y >= 940) for x, y in game.clicks)  # 不会误点「退出账号」


def test_bilibili_expanded_list_matches_english_nickname():
    """B 服展开的登录记录只有标题+账号行（无「登录」按钮），纯英文昵称也要能认出来并选中。"""
    def expanded(names):
        lines = [line("bilibili游戏", 840, 210, 240, 40), line("登录记录", 900, 290, 120, 30)]
        for i, name in enumerate(names):
            lines.append(line(name, 700, 400 + i * 90, 140, 30))
            lines.append(line("上次登录：刚刚", 700, 440 + i * 90, 200, 26))
        lines.append(line("登入", 1780, 260, 60, 30))  # 右上角「登入」图标
        return lines

    assert classify(expanded(["gddydd", "xjcic"]), bilibili=True) == "record_list"

    class Game:
        def __init__(self):
            self.screen = "box"
            self.time = 0.0
            self.clicks = []

        def frame(self):
            self.time += 10
            return {
                "box": bili_box("gddydd"),
                "list": expanded(["gddydd", "xjcic"]),
                "picked": bili_box("xjcic"),
                "welcome": welcome("xjcic"),
            }[self.screen]

        def click(self, x, y):
            self.clicks.append((round(x), round(y)))
            if self.screen == "box":
                self.screen = "list"
            elif self.screen == "list" and y < 590:
                self.screen = "picked"
            elif self.screen == "picked" and 590 <= y <= 630:
                self.screen = "welcome"

    game = Game()
    switch = LoginSwitch("xjcic", logout=True, bilibili=True, frame=game.frame, click=game.click,
                         checked=lambda keep, clear: (True, False), clock=lambda: game.time)
    assert run(switch, limit=15)
    assert game.clicks[0] == (1209, 425)  # 点 B 服下拉三角展开列表
    assert (740, 505) in game.clicks  # 点第二行英文昵称 xjcic
    assert (960, 605) in game.clicks  # 点「登录」
    # 展开列表不能被误判成未登录标题页而点右上角「登入」把列表关掉。
    assert all(not (x >= 1700 and y <= 300) for x, y in game.clicks)


def test_bilibili_missing_target_does_not_blind_click_first_row():
    """列表里的账号都读出来了但没有目标：下滑到底后报缺失，不再盲点首行登录别的号。"""
    expanded = [line("登录记录", 900, 290, 120, 30),
                line("gddydd", 700, 400, 140, 30), line("上次登录：刚刚", 700, 440, 200, 26),
                line("xjcic", 700, 490, 140, 30), line("上次登录：35天前", 700, 530, 200, 26),
                line("登入", 1780, 260, 60, 30)]

    class Game:
        def __init__(self):
            self.screen = "box"
            self.time = 0.0
            self.clicks = []
            self.swipes = []

        def frame(self):
            self.time += 10
            return {"box": bili_box("gddydd"), "list": expanded}[self.screen]

        def click(self, x, y):
            self.clicks.append((round(x), round(y)))
            if self.screen == "box":
                self.screen = "list"

        def swipe(self, x1, y1, x2, y2):
            self.swipes.append((x1, y1, x2, y2))

    game = Game()
    switch = LoginSwitch("浅帅 gy", logout=True, bilibili=True, frame=game.frame, click=game.click,
                         checked=lambda keep, clear: (True, False), swipe=game.swipe,
                         clock=lambda: game.time)
    with pytest.raises(AccountError) as error:
        run(switch, limit=15)
    assert error.value.reason == "account_record_missing"
    assert game.swipes  # 先尝试下滑
    assert all(not (600 <= x <= 960 and 480 <= y <= 620) for x, y in game.clicks)  # 没有盲点首行或登录


def test_bilibili_selected_account_skips_switch():
    switch = LoginSwitch(TARGET, logout=True, bilibili=True,
                         frame=lambda: welcome(TARGET), click=lambda x, y: None,
                         checked=lambda keep, clear: (True, False))
    assert switch.step() == "done"


def test_chinese_nickname_record_can_be_switched():
    game = FakeGame(records=((OTHER, "刚刚"), ("小号A", "46分钟前")), valid=("小号A", OTHER))
    switch = LoginSwitch("小号A", logout=True, frame=game.frame, click=game.click, checked=game.checked,
                         clock=lambda: game.time)
    assert run(switch) and game.current == "小号A"


def test_matching_ignores_star_count_but_needs_both_ends():
    assert same_account(TARGET, "155*****08")  # OCR 常把 6 个星号读成 5 个
    assert same_account(TARGET, " 155******08 ")
    assert not same_account(TARGET, OTHER)
    assert not same_account(TARGET, "155******09")
    assert same_account("p***@example.com", "pl****@Example.com")
    assert not same_account("p***@example.com", "pl****@example.org")
    assert banner_account(f"{TARGET}，欢迎进入游戏") == TARGET
    assert banner_account("欢迎进入游戏") == ""


@pytest.mark.parametrize("mark", list(""".,':;"。，、；：‘’“”·"""))
def test_phone_tail_with_one_extra_mark(mark):
    assert same_account("192******47", f"192*****4{mark}7")


@pytest.mark.parametrize(("hint", "shown"), [
    ("abc******47", "abc******4.7"),
    ("192***47", "192***4.7"),
    ("p***@example47.com", "p***@example4.7.com"),
    ("192******47", "192******4..7"),
    ("192******47", "192******4a7"),
    ("192******47", "192******4.8"),
    ("192******47", "193******4.7"),
    ("192******47", "192******4.723小时前"),
])
def test_phone_mark_fallback_rejects_other_accounts(hint, shown):
    assert not same_account(hint, shown)


def test_phone_mark_in_list_box_and_welcome():
    game = FakeGame()
    game.frame = clipped_ocr(game.frame, "155******0.8", zoom=False)
    switch = game.switch()
    assert run(switch)
    assert switch.entered and game.current == TARGET


def test_original_match_takes_priority_over_phone_mark():
    game = FakeGame(screen="list", records=[("155******0.8", "刚刚"), (TARGET, "昨天")])
    # 第二行记录只有放大后才读对，仍应优先于第一行的容错匹配。
    game.frame = clipped_ocr(game.frame, "155******0:8")
    assert run(game.switch())
    assert game.current == TARGET


def test_multiple_phone_mark_matches_stop_before_clicking():
    game = FakeGame(screen="list", records=[("155******0.8", "刚刚"), ("155*****0:8", "昨天")])
    with pytest.raises(AccountError) as error:
        run(game.switch())
    assert error.value.reason == "account_record_ambiguous"
    assert not game.clicks


def test_email_matching_tolerates_ocr_lookalikes():
    # 用户反馈：欢迎横幅里邮箱的 .com 被认成 .c0m，进的明明是目标账号却被判成别人。
    assert same_account("p***@example.com", "pl****e@example.c0m")
    assert same_account("p***@example.com", "pl****e@example,com")
    assert same_account("pl***@example.com", "p1****e@examp1e.com")
    assert same_account("o***@example.com", "0h****e@example.com")
    assert not same_account("p***@example.com", "pl****e@example.org")
    assert not same_account("p***@example.com", "ql****e@example.com")
    assert banner_account("pl****e@example.c0m，欢迎进入游戏") == "pl****e@example.c0m"
    assert banner_account("pl****e@example,com，欢迎进入游戏") == "pl****e@example,com"
    assert banner_account(f"{TARGET}欢迎进入游戏") == TARGET  # OCR 漏了逗号


@pytest.mark.parametrize(("lines", "screen"), [
    (title(), "title"),
    (start_screen(), "title"),
    (logout_dialog(), "logout_dialog"),
    (record_box(TARGET), "record_box"),
    (record_list(TARGET, [(TARGET, "刚刚"), (OTHER, "3天前")]), "record_list"),
    (welcome(TARGET), "welcome"),
    (logged_out(), "logged_out"),
    ([line("请完成安全验证", 820, 420, 280, 30)], "verification"),
    ([line("输入手机号", 800, 480, 200, 28)], "credentials"),
    ([line("bilibili账号登录", 800, 480, 200, 28)], "bilibili"),
    ([line("正在检查数据更新...", 229, 934, 229, 28)], "other"),
])
def test_screens(lines, screen):
    assert classify(lines) == screen


def test_header_is_the_selected_account():
    shown = accounts_in(record_list(OTHER, [(OTHER, "刚刚"), (TARGET, "46分钟前")]))
    assert [item.text for item in shown] == [OTHER, OTHER, TARGET]


def test_switches_through_saved_records_without_touching_danger():
    game = FakeGame()
    switch = game.switch()
    assert run(switch)
    assert switch.entered and game.current == TARGET
    # 登出 → 弹窗里的退出 → 展开 → 目标那行的号码 → 进入游戏
    assert game.clicks == [(1830, 401), (1088, 678), (1198, 496), (825, 652), (961, 626)]


def test_selected_record_is_entered_directly():
    game = FakeGame(screen="box", current=TARGET)
    assert run(game.switch())
    assert game.clicks == [(961, 626)]


def test_email_record_is_entered_despite_ocr_lookalikes():
    email = "pl****e@example.com"
    game = FakeGame(records=((OTHER, "刚刚"), (email, "46分钟前")), valid=(email, OTHER))
    frame = game.frame
    # 横幅和登录框字体不同，OCR 只在横幅里把 o 认成 0。
    game.frame = lambda: [line(item.text.replace(".com", ".c0m"), item.x, item.y, item.w, item.h)
                          if "欢迎" in item.text else item for item in frame()]
    switch = LoginSwitch("p***@example.com", logout=True, frame=game.frame, click=game.click,
                         checked=game.checked, clock=lambda: game.time)
    assert run(switch)
    assert switch.entered and game.current == email


def test_record_clipped_by_ocr_is_found_by_zoomed_reading():
    # issue #1486：登录记录里的号码在原尺寸下被吞掉星号后面的一位（末尾 22 认成 2），放大两倍再认才对。
    clipped = "155*****0"
    game = FakeGame()
    game.frame = clipped_ocr(game.frame, clipped, zoom=False)
    with pytest.raises(AccountError) as error:
        run(game.switch())
    assert error.value.reason == "account_record_missing"
    game = FakeGame()
    game.frame = clipped_ocr(game.frame, clipped)
    switch = game.switch()
    assert run(switch)  # 欢迎横幅里的号码同样被吞字，也靠放大的读法确认
    assert switch.entered and game.current == TARGET
    assert game.clicks == [(1830, 401), (1088, 678), (1198, 496), (825, 652), (961, 626)]


def test_zoomed_reading_stays_on_its_own_row():
    lines = record_list(OTHER, [(OTHER, "刚刚"), (TARGET, "46分钟前")])
    assert zoom_areas(lines) == [DIALOG]
    assert zoom_areas(welcome(TARGET)) == [BANNER]
    assert zoom_areas(logout_dialog()) == []
    merged = with_zoomed(lines, DIALOG, [piece for item in lines if item.inside(DIALOG) for piece in pieces(item)])
    assert [item.zoomed for item in accounts_in(merged)] == [OTHER, OTHER, TARGET]
    assert [item for item in merged if "*" not in item.text] == [item for item in lines if "*" not in item.text]
    # 放大后这一行没认出号码，就只用原来的读法。
    assert with_zoomed(lines, DIALOG, [line("刚刚", 789, 591, 68, 24)]) == lines


def test_keep_option_is_selected_first():
    game = FakeGame(keep=False)
    assert run(game.switch())
    assert game.clicks[1][1] == 570 and game.clicks[2] == (1088, 678)


def test_unconfirmed_keep_option_cancels_logout():
    game = FakeGame(keep=False, keep_clickable=False)
    switch = game.switch()
    with pytest.raises(AccountError, match="已取消登出") as error:
        run(switch)
    assert error.value.reason == "account_switch_failed"
    assert game.clicks[-1] == (812, 678) and game.screen == "title"


def test_dialog_without_cancel_button_stops_without_logging_out():
    game = FakeGame(screen="logout", keep=False, keep_clickable=False)
    frame = game.frame
    game.frame = lambda: [item for item in frame() if item.text != "取消"]
    with pytest.raises(AccountError, match="已停止切换") as error:
        run(game.switch())
    assert error.value.reason == "account_switch_failed"
    assert all(y == 570 for _, y in game.clicks) and game.screen == "logout"


def test_missing_and_ambiguous_records_fail_closed():
    game = FakeGame(records=[(OTHER, "刚刚")])
    with pytest.raises(AccountError) as error:
        run(game.switch())
    assert error.value.reason == "account_record_missing"
    game = FakeGame(records=[(OTHER, "刚刚"), (TARGET, "1小时前"), ("155*****08", "2天前")])
    with pytest.raises(AccountError) as error:
        run(game.switch())
    assert error.value.reason == "account_record_ambiguous"


def test_expired_record_is_reported_or_handed_to_password_login():
    expired = []
    game = FakeGame(valid=[OTHER])
    with pytest.raises(AccountError) as error:
        run(game.switch(on_expired=lambda: expired.append(True)))
    assert error.value.reason == "account_login_expired" and expired
    game = FakeGame(valid=[OTHER])
    switch = game.switch(allow_password=True)
    assert run(switch) and switch.password_fallback


def test_verification_stops_immediately():
    game = FakeGame(screen="verify")
    with pytest.raises(AccountError) as error:
        game.switch().step()
    assert error.value.reason == "account_verification" and game.clicks == []


def test_wrong_account_after_entering_is_refused():
    game = FakeGame(screen="box", current=TARGET)
    switch = game.switch()
    switch.step()
    game.current = OTHER  # 例如点进入后游戏登录了别的记录
    with pytest.raises(AccountError) as error:
        run(switch)
    assert error.value.reason == "account_mismatch"


def test_no_logout_when_the_game_already_signed_in_the_target():
    game = FakeGame()
    switch = game.switch(logout=False)
    assert switch.step() == "done" and game.clicks == []
    # 注册表说是目标账号，但游戏自动登录的是别人：登出重选。
    game = FakeGame(screen="welcome", current=OTHER)
    switch = game.switch(logout=False)
    assert run(switch) and game.current == TARGET
    x, y = game.clicks[0]
    assert x >= 1800 and 380 <= y <= 420


def test_unexpected_logout_dialog_is_cancelled():
    game = FakeGame(screen="logout")
    game.switch(logout=False).step()
    assert game.clicks == [(812, 678)] and game.screen == "title"


def test_switch_gives_up_after_timeout():
    game = FakeGame(screen="logout", keep=True)
    game.click = lambda x, y: None  # 游戏不响应
    with pytest.raises(AccountError) as error:
        run(game.switch(), limit=60)
    assert error.value.reason == "account_switch_failed"


def test_missing_hint_is_reported_at_the_record_box():
    game = FakeGame(screen="box")
    switch = LoginSwitch("", logout=True, frame=game.frame, click=game.click, checked=game.checked,
                         clock=lambda: game.time)
    with pytest.raises(AccountError) as error:
        switch.step()
    assert error.value.reason == "account_no_login_record"


def test_startup_exception_frame_does_not_scroll_or_report_missing():
    """隐私政策等异常画面交给进入游戏状态机，切号不下滑也不误报登录记录缺失。"""
    privacy = [
        line("bilibili游戏隐私政策提示", 700, 300, 500, 40),
        line("同意并继续", 860, 600, 200, 40),
        line("登录记录", 900, 290, 120, 30),
        line("其他账号", 780, 470, 140, 30),
        line("另一个账号", 780, 530, 140, 30),
    ]
    swipes, clicks = [], []
    switch = LoginSwitch("gddydd", logout=True, bilibili=True, frame=lambda: privacy,
                         click=lambda x, y: clicks.append((round(x), round(y))),
                         checked=lambda keep, clear: (True, False),
                         swipe=lambda *args: swipes.append(args), clock=lambda: 10.0)
    assert switch.step() == "waiting"
    assert not swipes and not clicks
