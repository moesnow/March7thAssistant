"""第一关「友人来访」的画面提示与单步操作。"""
from __future__ import annotations

import time

import cv2
import numpy as np
from PIL import Image

from tools.kitchen import (
    FRIEND_INTRO_TITLE, ICE_CREAM_TRAY, MIXER_LABEL, PARFAIT, PREP_PLATE, GameNotForeground, _counter_parfaits,
    _finished_prep_recipe, _pink_area,
    _is_restock_mode, _read_label, _recognize_parfaits, _recognize_tofu, _rgb, _stock_ratios, capture_game,
)


# 提示框会随工作台移动。台面上常驻的「去补货」「长按搅拌」不是教学指令。
PROMPT_MARKS = {
    "hold-mixer": ("长按", "冰淇淋机"),
    "collect-mixer": ("等一段时间", "别的工作"),
    "enter-restock": ("敲醒垃圾糕", "补货"),
    "opening-restock": ("店员拍打到", "补货"),
    "refill-tofu": ("油豆腐", "点击补货"),
    "leave-restock": ("再点一次", "退出补货"),
    "show-patience": ("客人的耐心", "有限"),
    "explain-patience": ("耐心耗尽", "离店"),
    "serve-tofu": ("试吃", "油豆腐"),
    "explain-storage": ("备餐区", "储存", "甜品"),
    "store-parfait": ("做好一份甜品", "放到备餐区"),
    "refill-strawberry": ("草莓", "补满"),
    "refill-blueberry": ("蓝莓", "补满"),
    "transfer-to-tray": ("冰淇淋球", "备餐区"),
    "take-plate": ("放置", "空盘"),
    "add-scoop": ("标准芭菲", "冰淇淋球"),
    "add-strawberry": ("加入", "草莓"),
    "add-highlighted-fruit": ("再加", "份吧"),
    "last-strawberry": ("标准芭菲", "草莓"),
    "add-blueberry": ("除了草莓", "蓝莓"),
    "last-blueberry": ("标准芭菲", "蓝莓"),
    "add-badge": ("配料齐全", "标牌"),
    "serve-parfait": ("芭菲", "拖拽", "给我"),
}

KEYS = {
    "enter-restock": "r", "opening-restock": "r", "leave-restock": "r", "transfer-to-tray": "1",
    "collect-mixer": "1", "take-plate": "tab", "add-scoop": "2", "add-badge": "space", "refill-tofu": "e",
    "add-strawberry": "3", "extra-strawberry": "3", "last-strawberry": "3",
    "add-blueberry": "4", "extra-blueberry": "4", "last-blueberry": "4",
}


KEY_POINTS = {
    "r": (.884, .602), "1": (.070, .819), "tab": (.37, .813), "2": (.21, .811),
    "3": (.775, .83), "4": (.92, .83), "space": (.635, .821), "e": (.744, .645),
}


def _prompt_text(image: Image.Image) -> str:
    from module.ocr import ocr

    hsv = cv2.cvtColor(np.asarray(image.convert("RGB")), cv2.COLOR_RGB2HSV)
    lines = []
    for box, (text, confidence) in ocr.recognize_multi_lines(image) or ():
        if confidence < .65:
            continue
        points = np.asarray(box)
        left, top = np.maximum(points.min(axis=0).astype(int), 0)
        right, bottom = points.max(axis=0).astype(int)
        patch = hsv[top:bottom, left:right]
        if not patch.size:
            continue
        hue, saturation, value = patch.transpose(2, 0, 1)
        if (value < 105).mean() < .40:
            continue
        aqua = (hue > 75) & (hue < 102) & (saturation > 48) & (value > 142)
        orange = (hue > 6) & (hue < 29) & (saturation > 115) & (value > 157)
        if aqua.mean() > .04 or orange.mean() > .07:
            lines.append((top, left, "".join(text.split())))
    return "".join(text for _, _, text in sorted(lines))


def _highlighted_fruit(image):
    # 「再加1份」没有说是哪种水果，看篮子上沿的青色长边框。两个框不明确时先等待。
    hsv = cv2.cvtColor(_rgb(image)[471:519], cv2.COLOR_RGB2HSV)
    hue, saturation, value = hsv.transpose(2, 0, 1)
    cyan = (hue > 76) & (hue < 101) & (saturation > 45) & (value > 170)
    highlights = [name for name, left in (("strawberry", 908), ("blueberry", 1101))
                  if cyan[:, left:left + 122].mean(axis=1).max() > .8]
    return highlights[0] if len(highlights) == 1 else None


def _order_point(image, step):
    rgb = _rgb(image)
    hsv = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)
    if step == "serve-parfait":
        if _finished_prep_recipe(rgb) != PARFAIT:
            return None
        orders = _recognize_parfaits(hsv)
        offset = (-.110, .104)
    else:
        orders = _recognize_tofu(hsv)
        if step == "serve-tofu":
            if _stock_ratios(rgb)[2] < .05:
                return None
            offset = (-.118, .090)
        else:
            # 高亮的耐心条在豆腐订单图标左边。
            offset = (-.048, .004)
    if len(orders) == 1:
        return orders[0].x + offset[0], orders[0].y + offset[1]
    return None


def identify_intro_step(image: Image.Image) -> str | None:
    """返回画面明确要求的动作。等待、其他教学或辨认不清时返回 None。"""
    if "友人来访" not in _read_label(image, FRIEND_INTRO_TITLE):
        return None
    prompt = _prompt_text(image)
    matches = [step for step, marks in PROMPT_MARKS.items() if all(mark in prompt for mark in marks)]
    if len(matches) != 1:
        return None
    step = matches[0]
    if step == "add-highlighted-fruit":
        fruit = _highlighted_fruit(image)
        return f"extra-{fruit}" if fruit else None
    if step in ("serve-parfait", "show-patience", "explain-patience", "serve-tofu") and _order_point(image, step) is None:
        return None
    if step == "store-parfait":
        rgb = _rgb(image)
        if _finished_prep_recipe(rgb) != PARFAIT or len(_counter_parfaits(rgb)) >= 3:
            return None
    if step == "collect-mixer" and "制作完成" not in _read_label(image, MIXER_LABEL):
        return None
    if (step.startswith("refill-") or step == "leave-restock") and not _is_restock_mode(image):
        return None
    if step == "transfer-to-tray" and _is_restock_mode(image):
        # 刚补满时会先显示下一句，等游戏自行收起补货界面。
        return None
    return step


def _press(hwnd, key):
    import win32gui
    from tools.kitchen_flow import _PageActionUnconfirmed, _hold_for_pause

    from tools.kitchen import _send_checked

    _hold_for_pause()

    def foreground():
        if win32gui.GetForegroundWindow() != hwnd:
            raise GameNotForeground("教学按键前游戏窗口失焦")

    if _send_checked(foreground, "press_key", key, wait_time=.08) is False:
        raise _PageActionUnconfirmed(f"教学按键 {key} 未发送")


def _hold_mixer(hwnd):
    """长按 1 搅拌。暂停时先松开按键，再在卡点等到恢复，由流程重新识别当前教学步骤。

    以前暂停时直接返回，流程会把它当成执行过一次，暂停几次就耗尽同一提示的重试次数。
    """
    import pyautogui
    import win32gui
    from tools.kitchen_flow import _hold_for_pause
    from utils.pause import pause_ctl

    def check_window():
        if win32gui.GetForegroundWindow() != hwnd:
            raise GameNotForeground("搅拌教学时游戏窗口失焦")

    _hold_for_pause()
    check_window()
    deadline = time.monotonic() + 5.5
    next_read = time.monotonic() + .45
    try:
        pyautogui.keyDown("1")
        while time.monotonic() < deadline:
            check_window()
            pause_ctl.check_stop()
            if pause_ctl.is_paused():
                break
            if time.monotonic() >= next_read:
                other, (image, _, _) = capture_game()
                if other != hwnd:
                    raise GameNotForeground("搅拌教学时游戏窗口已切换")
                if "制作完成" in _read_label(image, MIXER_LABEL) or "友人来访" not in _read_label(image, FRIEND_INTRO_TITLE):
                    break
                next_read = time.monotonic() + .40
            time.sleep(.05)
    finally:
        pyautogui.keyUp("1")
    # 搅拌中途收到暂停：按键已松开，在这里等到恢复，然后要求重新识别。
    _hold_for_pause()


def _target_changed(before, after, key):
    if key == "r":
        return _is_restock_mode(before) != _is_restock_mode(after)
    if key == "1":
        return abs(_pink_area(_rgb(after), ICE_CREAM_TRAY) - _pink_area(_rgb(before), ICE_CREAM_TRAY)) > .05
    if key == "e":
        return abs(_stock_ratios(before)[2] - _stock_ratios(after)[2]) > .04
    # 出盘和加料会改变制作区。文字尚未翻页而食材已经落盘时不能重复点击。
    old = _rgb(before)[506:645, 580:748].astype(np.int16)
    new = _rgb(after)[506:645, 580:748].astype(np.int16)
    return (np.max(np.abs(new - old), axis=2) > 35).mean() > .055


def _read_same_window(hwnd):
    other = capture_game()
    if other[0] != hwnd:
        raise GameNotForeground("教学操作期间游戏窗口已切换")
    return other


def _key_or_click(snapshot, step, key, *, fruit_index=None):
    from tools.kitchen_flow import _PageActionUnconfirmed, _click

    hwnd, (before, _, _) = snapshot
    try:
        _press(hwnd, key)
    except _PageActionUnconfirmed:
        pass  # 仍要复核画面，按键返回失败也可能已经送到游戏。
    for delay in (.18, .20):
        time.sleep(delay)
        current = _read_same_window(hwnd)
        after = current[1][0]
        if identify_intro_step(after) != step:
            return None
        if fruit_index is None:
            changed = _target_changed(before, after, key)
        else:
            changed = _stock_ratios(after)[fruit_index] > _stock_ratios(before)[fruit_index] + .04
        if changed:
            return current
    # 两次复核仍是同一句教学，目标也没有变化。只对当前控件补一次鼠标。
    _click(current, KEY_POINTS[key])
    return None


def _refill_fruit(snapshot, step):
    index, key = (0, "3") if step == "refill-strawberry" else (1, "4")
    for _ in range(3):
        snapshot = _key_or_click(snapshot, step, key, fruit_index=index)
        if snapshot is None:
            return


def run_intro_step(snapshot, step: str) -> None:
    """执行当前提示的一次操作，交由主流程重新截图确认进度。"""
    from tools.kitchen_flow import _PageActionUnconfirmed, _click, _drag

    hwnd = snapshot[0]
    snapshot = capture_game()
    if snapshot[0] != hwnd:
        raise GameNotForeground("执行教学步骤前游戏窗口已切换")
    if identify_intro_step(snapshot[1][0]) != step:
        raise _PageActionUnconfirmed("教学提示已变化，重新识别下一步")
    if step == "hold-mixer":
        _hold_mixer(hwnd)
    elif step in KEYS:
        _key_or_click(snapshot, step, KEYS[step])
    elif step in ("refill-strawberry", "refill-blueberry"):
        _refill_fruit(snapshot, step)
    elif step == "explain-storage":
        _click(snapshot, (.485, .639))
    elif step == "store-parfait":
        _click(snapshot, (.519, .84))
    elif step in ("serve-parfait", "show-patience", "explain-patience", "serve-tofu"):
        point = _order_point(snapshot[1][0], step)
        if point is None:
            raise _PageActionUnconfirmed("教学顾客订单或食材已变化")
        if step in ("show-patience", "explain-patience"):
            _click(snapshot, point)
        else:
            source = (.744, .645) if step == "serve-tofu" else PREP_PLATE
            _drag(snapshot, source, point, duration=.45)
    else:
        raise ValueError(f"没有对应的第一关教学操作：{step}")
