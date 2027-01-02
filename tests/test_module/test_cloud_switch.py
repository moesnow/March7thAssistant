"""云游戏 App 先在大厅切账号再进入游戏的流程测试。"""

from PIL import Image
import pytest

from module.accounts import cloud_switch
from module.accounts.cloud_switch import CloudAccountSwitch, lines_from_cloud
from module.accounts.login_records import Line
from module.game import adb_cloud

TARGET, OTHER = "155******08", "166******08"
UID = "262941357"


def text_row(text, left, top, width, height):
    return adb_cloud._Text(text, left, top, left + width, top + height)


def design_row(text, left, top, width=100, height=28):
    """按 LoginSwitch 设计坐标构造虚拟屏 OCR 行（1280×720 下坐标为 2/3）。"""
    scale = 1280 / 1920
    return text_row(text, left * scale, top * scale, width * scale, height * scale)


def lobby_rows(uid=UID):
    return [text_row("免费时长", 415, 605, 90, 24), text_row("598分钟", 415, 633, 70, 24),
            text_row("开始游戏", 1020, 635, 100, 30), text_row(f"通行证ID: {uid}", 1080, 10, 160, 24)]


def confirm_rows():
    return [text_row("确认切换账号?", 580, 290, 140, 26),
            text_row("取消", 500, 390, 60, 26), text_row("确认", 740, 390, 60, 26)]


def gate_rows():
    return [text_row("点击任意地方登录", 560, 650, 160, 30)]


def record_box_rows(current=TARGET):
    # 官方登录记录框：本帧只需登录框里的账号、进入游戏和登录其他账号。
    return [design_row("miHoYo", 870, 368, 179, 60), design_row(current, 785, 482, 115, 27),
            design_row("进入游戏", 909, 611, 104, 31), design_row("登录其他账号", 887, 690, 146, 27)]


def plain_lines(image, rows, *, ocr_engine=None, hint=None):
    sx, sy = 1920 / image.width, 1080 / image.height
    return [Line(r.text, r.left * sx, r.top * sy, (r.right - r.left) * sx, (r.bottom - r.top) * sy)
            for r in rows]


class Inputs:
    def __init__(self):
        self.clicks = []
        self.swipes = []

    def mouse_click(self, x, y):
        self.clicks.append((x, y))
        return True

    def mouse_drag(self, x1, y1, x2, y2, duration=0.4):
        self.swipes.append((x1, y1, x2, y2, duration))
        return True


def make_switch(monkeypatch, *, uid=OTHER, hint=TARGET, on_start=None):
    monkeypatch.setattr(cloud_switch, "lines_from_cloud", plain_lines)
    now = [100.0]
    switcher = CloudAccountSwitch(hint, uid=uid, clock=lambda: now[0], on_start=on_start)
    return switcher, now


def test_cloud_switch_runs_exit_confirm_gate_then_reuses_login_records(monkeypatch):
    switcher, now = make_switch(monkeypatch)
    inputs = Inputs()
    image = Image.new("RGB", (1280, 720))

    assert switcher.start_in_lobby(image, lobby_rows(), inputs) == "acted"
    assert inputs.clicks[-1] == (1198, 47)  # 大厅右上角切换账号图标，按虚拟屏原图坐标
    assert switcher.phase == "confirm"

    now[0] += 3
    assert switcher.step(image, confirm_rows(), inputs) == "acted"
    assert inputs.clicks[-1] == (770, 403)
    assert switcher.phase == "gate"

    now[0] += 3
    assert switcher.step(image, gate_rows(), inputs) == "acted"
    assert inputs.clicks[-1] == (640, 665)
    assert switcher.phase == "login"

    # 官服登录记录框复用 LoginSwitch 的设计坐标，点「进入游戏」换算回 1280×720 虚拟屏。
    now[0] += 6
    assert switcher.step(image, record_box_rows(TARGET), inputs) == "acted"
    assert inputs.clicks[-1] == (641, 418)
    assert switcher._login.entered

    now[0] += 3
    assert switcher.step(image, lobby_rows(uid="999999999"), inputs) == "done"
    assert switcher.done


def test_cloud_switch_reports_start_only_when_actually_switching(monkeypatch):
    started = []
    switcher, _ = make_switch(monkeypatch, on_start=lambda: started.append(1))
    inputs = Inputs()
    image = Image.new("RGB", (1280, 720))
    assert switcher.start_in_lobby(image, lobby_rows(), inputs) == "acted"
    assert started == [1]
    assert switcher.begun


def test_cloud_switch_skips_when_lobby_uid_already_matches(monkeypatch):
    started = []
    switcher, _ = make_switch(monkeypatch, uid=UID, on_start=lambda: started.append(1))
    inputs = Inputs()
    image = Image.new("RGB", (1280, 720))

    assert switcher.start_in_lobby(image, lobby_rows(uid=UID), inputs) == "done"
    assert switcher.done and not inputs.clicks
    assert started == []


def test_cloud_switch_without_uid_always_switches(monkeypatch):
    switcher, _ = make_switch(monkeypatch, uid="")
    inputs = Inputs()
    image = Image.new("RGB", (1280, 720))

    assert switcher.needs_switch(lobby_rows())
    assert switcher.start_in_lobby(image, lobby_rows(), inputs) == "acted"
    assert inputs.clicks == [(1198, 47)]


def test_cloud_lobby_page_requires_start_game_and_free_time():
    # 与 CloudAppStartup 现有大厅判断一致：只有「开始游戏」+「免费时长」才算进入大厅。
    assert cloud_switch._is_lobby_rows(lobby_rows())
    assert not cloud_switch._is_lobby_rows(gate_rows())
    assert not cloud_switch._is_lobby_rows(record_box_rows())
    assert not cloud_switch._is_lobby_rows(confirm_rows())


def test_cloud_lines_are_scaled_to_login_design_coordinates():
    image = Image.new("RGB", (1280, 720))
    rows = [text_row("进入游戏", 600, 400, 120, 24)]
    lines = lines_from_cloud(image, rows, ocr_engine=object(), hint=None)
    assert len(lines) == 1
    line = lines[0]
    assert (line.text, line.x, line.y, line.w, line.h) == ("进入游戏", 900, 600, 180, 36)


def test_cloud_switch_confirm_dialog_requires_title_and_confirm_button():
    assert cloud_switch._confirm_dialog_point(confirm_rows()) == (770, 403)
    rows = [text_row("确认切换账号?", 580, 290, 140, 26), text_row("取消", 500, 390, 60, 26)]
    assert cloud_switch._confirm_dialog_point(rows) == cloud_switch.CLOUD_CONFIRM_FALLBACK
    assert cloud_switch._confirm_dialog_point([text_row("取消", 500, 390, 60, 26)]) is None
