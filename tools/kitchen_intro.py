"""第一关「友人来访」的画面提示与单步操作。"""
from __future__ import annotations

import time

import cv2
import numpy as np
from PIL import Image

from tools.kitchen import (
    FRIEND_INTRO_TITLE, MIXER_LABEL, PARFAIT, PREP_PLATE, GameNotForeground, _finished_prep_recipe,
    _is_restock_mode, _read_label, _recognize_parfaits, _rgb, _stock_ratios, capture_game,
)


# 提示框会随工作台移动。台面上常驻的「去补货」「长按搅拌」不是教学指令。
PROMPT_MARKS = {
    "hold-mixer": ("长按", "冰淇淋机"),
    "collect-mixer": ("等一段时间", "别的工作"),
    "enter-restock": ("敲醒垃圾糕", "补货"),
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
    "collect-mixer": "1", "take-plate": "tab", "add-scoop": "2", "add-badge": "space",
    "add-strawberry": "3", "extra-strawberry": "3", "last-strawberry": "3",
    "add-blueberry": "4", "extra-blueberry": "4", "last-blueberry": "4",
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


def _delivery_point(image):
    rgb = _rgb(image)
    if _finished_prep_recipe(rgb) != PARFAIT:
        return None
    orders = _recognize_parfaits(cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV))
    if len(orders) != 1:
        return None
    # 首位顾客身体在订单气泡左下方，拖到实测能收餐的身体位置。
    return orders[0].x - .110, orders[0].y + .104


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
    if step == "serve-parfait" and _delivery_point(image) is None:
        return None
    if step == "collect-mixer" and "制作完成" not in _read_label(image, MIXER_LABEL):
        return None
    if step.startswith("refill-") and not _is_restock_mode(image):
        return None
    if step == "transfer-to-tray" and _is_restock_mode(image):
        # 刚补满时会先显示下一句，等游戏自行收起补货界面。
        return None
    return step


def _press(hwnd, key):
    import win32gui
    from module.automation import auto
    from tools.kitchen_flow import _PageActionUnconfirmed

    if win32gui.GetForegroundWindow() != hwnd:
        raise GameNotForeground("教学按键前游戏窗口失焦")
    if auto.press_key(key, wait_time=.08) is False:
        raise _PageActionUnconfirmed(f"教学按键 {key} 未发送")


def _hold_mixer(hwnd):
    import pyautogui
    import win32gui
    from utils.pause import pause_ctl

    def check_window():
        if win32gui.GetForegroundWindow() != hwnd:
            raise GameNotForeground("搅拌教学时游戏窗口失焦")

    check_window()
    pause_ctl.check_stop()
    if pause_ctl.is_paused():
        return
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


def _refill_fruit(snapshot, step):
    hwnd, (image, _, _) = snapshot
    index, key = (0, "3") if step == "refill-strawberry" else (1, "4")
    # 从中途接手时库存可能已经有一份或两份。每次确认库存增加、提示没变才继续。
    for _ in range(3):
        before = _stock_ratios(image)[index]
        _press(hwnd, key)
        time.sleep(.18)
        other, (image, _, _) = capture_game()
        if other != hwnd:
            raise GameNotForeground("补货教学时游戏窗口已切换")
        if identify_intro_step(image) != step or _stock_ratios(image)[index] <= before + .04:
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
        _press(hwnd, KEYS[step])
    elif step == "enter-restock":
        _click(snapshot, (.884, .602))
    elif step in ("refill-strawberry", "refill-blueberry"):
        _refill_fruit(snapshot, step)
    elif step == "transfer-to-tray":
        _click(snapshot, (.070, .819))
    elif step == "serve-parfait":
        point = _delivery_point(snapshot[1][0])
        if point is None:
            raise _PageActionUnconfirmed("教学顾客订单或盘中芭菲已变化")
        _drag(snapshot, PREP_PLATE, point, duration=.45)
    else:
        raise ValueError(f"没有对应的第一关教学操作：{step}")
