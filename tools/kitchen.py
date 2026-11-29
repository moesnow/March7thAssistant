"""欢闹厨房的源码调试入口。识别游戏画面和待出的标准芭菲订单。"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from dataclasses import asdict, dataclass
from pathlib import Path

import cv2
import numpy as np
from PIL import Image


REFERENCE_WIDTH = 1280
REFERENCE_HEIGHT = 720
ORDERS = (220, 120, 1230, 335)
HOME_START_LABEL = (0.738, 0.595, 0.842, 0.657)
BRIEFING_START_LABEL = (0.460, 0.831, 0.539, 0.881)
RETRY_LABEL = (0.568, 0.875, 0.649, 0.927)
LIVE_TARGET = (.836, .035, .938, .095)
MIXER_LABEL = (.036, .739, .117, .784)
RESULT_LABEL = (.438, .069, .613, .150)
ICE_CREAM_TRAY = (225, 560, 321, 625)
PARFAIT_PLATE = (630, 570, 682, 612)
PREP_PLATE = (.515, .841)
SERVING_COUNTER = (380, 386, 852, 520)
COUNTER_DROP = (.49, .645)
CUSTOMER_CENTERS = (.268, .481, .694, .907)
REFILL_BUTTONS = (
    ("3", (969, 629, 1013, 659)),
    ("4", (1152, 629, 1196, 659)),
    ("e", (943, 459, 987, 489)),
)
# 结算页的固定标题和按钮。另行读取 800 的关卡目标。
FAILED_SHIFT_MARKS = (
    (RESULT_LABEL, "51321363ccdcecd8c8d8e6d4daac932a"),
    (RETRY_LABEL, "cfef34924b6c496d4b6d4b0d34f20a0c"),
)


class GameNotForeground(RuntimeError):
    pass


@dataclass(frozen=True)
class Order:
    x: float
    y: float
    recipe: str = "标准芭菲"


@dataclass(frozen=True)
class KitchenFrame:
    serving: bool
    orders: tuple[Order, ...] = ()


def _recognize_parfaits(hsv) -> tuple[Order, ...]:
    # 备餐台也有蓝盘，所以只在顾客订单区找蓝盘、草莓和浅色订单背景。
    x1, y1, x2, y2 = ORDERS
    blue = cv2.inRange(hsv[y1:y2, x1:x2], (97, 90, 70), (132, 255, 255))
    _, _, regions, _ = cv2.connectedComponentsWithStats(blue)
    orders = []
    for x, y, width, height, area in regions[1:]:
        if not (35 <= width <= 80 and 1.7 < width / height < 4.5 and area >= 200):
            continue
        x, y = int(x + x1), int(y + y1)
        width, height = int(width), int(height)
        hue, saturation, value = hsv[y - 23:y + 14, x - 12:x + width // 2].transpose(2, 0, 1)
        red = ((hue < 12) | (hue > 168)) & (saturation > 105) & (value > 75)
        background = hsv[y - 28:y + 22, x - 12:x + width + 12]
        light = _order_background(background)
        if red.mean() >= 0.22 and light.mean() >= 0.42:
            orders.append(Order((x + width / 2) / REFERENCE_WIDTH, (y + height / 2) / REFERENCE_HEIGHT))
    return tuple(sorted(orders, key=lambda order: (order.x, order.y)))


def _recognize_tofu(hsv) -> tuple[Order, ...]:
    x1, y1, x2, y2 = ORDERS
    orange = cv2.inRange(hsv[y1:y2, x1:x2], (7, 108, 150), (39, 255, 255))
    _, _, regions, _ = cv2.connectedComponentsWithStats(orange)
    orders = []
    for x, y, width, height, area in regions[1:]:
        if not (19 <= width <= 34 and 19 <= height <= 34 and 0.8 < width / height < 1.23):
            continue
        if area < width * height * 0.6:
            continue
        x, y = int(x + x1), int(y + y1)
        background = hsv[y - 8:y + height + 8, x - 8:x + width + 8]
        if _order_background(background).mean() >= 0.49:
            orders.append(Order((x + width / 2) / REFERENCE_WIDTH, (y + height / 2) / REFERENCE_HEIGHT, "油豆腐"))
    return tuple(orders)


def _order_background(hsv):
    hue, saturation, value = hsv.transpose(2, 0, 1)
    # 上菜时格子会短暂闪绿，同一格还可能有第二块待送的豆腐。
    return (value > 165) & ((saturation < 35) | ((hue > 64) & (hue < 80) & (saturation < 110)))


def inspect_frame(image: Image.Image) -> KitchenFrame:
    if abs(image.width / image.height - 16 / 9) > 0.02:
        raise ValueError("欢闹厨房需要 16:9 的游戏客户区截图")

    rgb = _rgb(image)
    if not _in_service(rgb):
        return KitchenFrame(False)
    hsv = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)
    return KitchenFrame(True, _recognize_parfaits(hsv) + _recognize_tofu(hsv))


def _in_service(rgb: np.ndarray) -> bool:
    # 营业倒计时是深色底板加金色数字。主页和结算弹窗不能当作营业画面。
    hue, saturation, value = cv2.cvtColor(rgb[34:64, 601:705], cv2.COLOR_RGB2HSV).transpose(2, 0, 1)
    gold = (hue > 11) & (hue < 35) & (saturation > 60) & (value > 165)
    # 最后 30 秒会改用红色数字，仍然是营业画面。
    if (value < 110).mean() > .55 and gold.mean() > .035:
        return True
    # 最后十秒的放大红字会盖住中间，仍能用数字两侧的深色底板确认。
    left = rgb[35:63, 601:611].max(axis=2)
    right = rgb[35:63, 706:725].max(axis=2)
    return bool((left < 120).mean() > .65 and (right < 120).mean() > .55 and _timer_has_red_digits(rgb))


def capture_game():
    if sys.platform != "win32":
        raise ValueError("目前只支持 Windows 本地游戏窗口")
    import win32gui

    from module.automation.screenshot import Screenshot
    from module.config import cfg
    from module.config.platform import get_control_backend
    from utils.dpi import configure_dpi_awareness

    if get_control_backend(cfg) != "local":
        raise ValueError("目前只支持 Windows 本地游戏窗口")
    configure_dpi_awareness()
    window = Screenshot.get_window(cfg.game_title_name)
    if not window or win32gui.GetForegroundWindow() != window._hWnd:
        raise GameNotForeground("请先将星穹铁道窗口切到前台")
    result = Screenshot.take_screenshot(cfg.game_title_name, use_background_screenshot=False, require_background=False)
    if not result or win32gui.GetForegroundWindow() != window._hWnd:
        raise GameNotForeground("无法截取游戏，请打开星穹铁道并将窗口切到前台")
    return window._hWnd, result


def _wait_for_game(seconds: int):
    deadline = time.monotonic() + seconds
    while True:
        try:
            return capture_game()
        except GameNotForeground:
            if time.monotonic() >= deadline:
                raise
        time.sleep(.20)


def _crop(image: Image.Image, box: tuple[float, float, float, float]) -> Image.Image:
    left, top, right, bottom = box
    return image.crop(
        (int(image.width * left), int(image.height * top), int(image.width * right), int(image.height * bottom))
    )


def _read_label(image: Image.Image, box: tuple[float, float, float, float]) -> str:
    from module.ocr import ocr

    results = ocr.recognize_multi_lines(_crop(image, box), recognition_only=True) or ()
    return "".join(text.replace(" ", "") for _, (text, _) in results)


def _matches_failed_shift(image: Image.Image) -> bool:
    for box, signature in FAILED_SHIFT_MARKS:
        gray = np.asarray(_crop(image, box).convert("L").resize((17, 8), Image.Resampling.LANCZOS))
        bits = np.packbits(gray[:, 1:] > gray[:, :-1]).tobytes()
        if (int.from_bytes(bits) ^ int(signature, 16)).bit_count() > 12:
            return False
    return re.search(r"800\D*$", _read_label(image, (.608, .576, .680, .641))) is not None


def _rgb(image: Image.Image) -> np.ndarray:
    return np.asarray(image.convert("RGB").resize((REFERENCE_WIDTH, REFERENCE_HEIGHT), Image.Resampling.BILINEAR))


def _pink_ratio(image: Image.Image, box: tuple[int, int, int, int]) -> float:
    left, top, right, bottom = box
    r, g, b = _rgb(image)[top:bottom, left:right].astype(np.int16).transpose(2, 0, 1)
    return float(((r > 219) & (g > 125) & (g < 222) & (b > 113) & (r - b > 25)).mean())


def _has_initial_shift_target(image: Image.Image) -> bool:
    return re.search(r"800\D*$", _read_label(image, LIVE_TARGET)) is not None


def _countdown_is_red(image: Image.Image) -> bool:
    return _timer_has_red_digits(_rgb(image))


def _timer_has_red_digits(rgb: np.ndarray) -> bool:
    box = rgb[24:73, 557:734].astype(np.int16)
    red, green, blue = box.transpose(2, 0, 1)
    return bool(((red > 180) & (red - green > 65) & (red - blue > 35)).mean() > .055)


def _gold_ratio(image: Image.Image, box: tuple[int, int, int, int]) -> float:
    left, top, right, bottom = box
    hsv = cv2.cvtColor(_rgb(image)[top:bottom, left:right], cv2.COLOR_RGB2HSV)
    hue, saturation, value = hsv.transpose(2, 0, 1)
    return float(((hue > 10) & (hue < 42) & (saturation > 62) & (value > 173)).mean())


def _is_restock_mode(image: Image.Image) -> bool:
    return _gold_ratio(image, (1056, 339, 1113, 391)) > .4


def enter_first_shift() -> None:
    from utils.admin import is_user_admin

    if not is_user_admin():
        raise PermissionError("星穹铁道以管理员身份运行，请用管理员权限运行源码，或手动点「开始营业」")

    import win32gui

    from module.automation import auto

    def guarded_click(snapshot, point, label, text="开始营业"):
        hwnd, (image, region, scale) = snapshot
        if win32gui.GetForegroundWindow() != hwnd:
            raise RuntimeError("游戏窗口不在前台，已停止操作")
        auto.screenshot, auto.screenshot_pos, auto.screenshot_scale_factor = image, region, scale
        (x, y), = auto._window_points(point)
        if win32gui.GetAncestor(win32gui.WindowFromPoint((x, y)), 2) != hwnd:
            raise RuntimeError("开始营业按钮被其他窗口挡住，已停止操作")
        if auto.mouse_click(x, y) is False:
            raise RuntimeError("开始营业点击未发送")
        deadline = time.monotonic() + 4
        while time.monotonic() < deadline:
            time.sleep(0.25)
            current = capture_game()
            if text not in _read_label(current[1][0], label):
                return current
        raise RuntimeError("游戏没有响应点击，请手动点「开始营业」")

    snapshot = capture_game()
    image = snapshot[1][0]
    if _countdown_is_red(image) and _has_initial_shift_target(image):
        deadline = time.monotonic() + 35
        while time.monotonic() < deadline and not _matches_failed_shift(image):
            time.sleep(.4)
            snapshot = capture_game()
            image = snapshot[1][0]
        if inspect_frame(image).serving:
            raise RuntimeError("上一轮仍在结算前的倒计时，未开始新试做")
    if inspect_frame(image).serving:
        if _has_initial_shift_target(image):
            return
        raise RuntimeError("游戏已在营业，但没有确认 1-2 的目标")
    if _matches_failed_shift(image):
        snapshot = guarded_click(snapshot, (0.607, 0.900), RETRY_LABEL, "重新挑战")
    elif (
        "欢闹厨房" in _read_label(image, (0.044, 0.030, 0.202, 0.084))
        and "第1话" in _read_label(image, (0.635, 0.298, 0.784, 0.355))
        and "开始营业" in _read_label(image, HOME_START_LABEL)
    ):
        snapshot = guarded_click(snapshot, (0.803, 0.635), HOME_START_LABEL)

    # 主页按钮只会打开目标页。当前实测的 1-2 独立确认后才开始计时。
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        image = snapshot[1][0]
        if inspect_frame(image).serving:
            return
        if (
            "今日经营目标" in _read_label(image, (0.434, 0.365, 0.572, 0.425))
            and "1-2" == _read_label(image, (0.515, 0.126, 0.590, 0.200))
            and "开始营业" in _read_label(image, BRIEFING_START_LABEL)
        ):
            guarded_click(snapshot, (0.500, 0.857), BRIEFING_START_LABEL)
            return
        time.sleep(0.25)
        snapshot = capture_game()
    raise RuntimeError("未确认 1-2 关卡的经营目标页，已停止输入")


def _save_sample(image: Image.Image, file: Path) -> None:
    from PIL import ImageDraw

    redacted = image.copy()
    # 调试画面不包含左下角的账号标识。
    ImageDraw.Draw(redacted).rectangle((0, int(image.height * .95), int(image.width * .16), image.height), fill="black")
    redacted.save(file, quality=92)


def sample_shift(directory: Path, seconds: int) -> bool:
    directory.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + seconds
    sequence = 0
    saw_orders = False
    while time.monotonic() < deadline:
        _, (image, _, _) = capture_game()
        result = inspect_frame(image)
        sequence += 1
        _save_sample(image, directory / f"frame-{sequence:03d}.jpg")
        if result.orders:
            saw_orders = True
            print(json.dumps(asdict(result), ensure_ascii=False), flush=True)
        time.sleep(1)
    print(f"记录了 {sequence} 张游戏画面", flush=True)
    return saw_orders


class ShiftEnded(Exception):
    pass


class StepUnconfirmed(RuntimeError):
    pass


def _counter_parfait(image: Image.Image) -> tuple[float, float] | None:
    left, top, right, bottom = SERVING_COUNTER
    hsv = cv2.cvtColor(_rgb(image)[top:bottom, left:right], cv2.COLOR_RGB2HSV)
    blue = cv2.inRange(hsv, (97, 90, 70), (132, 255, 255))
    _, _, regions, _ = cv2.connectedComponentsWithStats(blue)
    for x, y, width, height, area in regions[1:]:
        if not (35 <= width <= 160 and 22 <= height <= 105 and area >= 700):
            continue
        if y + top + height < 432:
            continue
        # 蓝莓和盘底相连。它们左边要同时看得到草莓和浅粉色冰淇淋。
        part = hsv[max(0, y - height // 5):y + 3 * height // 5, max(0, x - width):x + width // 8]
        hue, saturation, value = part.transpose(2, 0, 1)
        red = ((hue < 12) | (hue > 168)) & (saturation > 105) & (value > 75)
        scoop = ((hue < 23) | (hue > 170)) & (saturation > 18) & (saturation < 134) & (value > 195)
        if red.mean() > .18 and scoop.mean() > .12:
            return ((left + x) / REFERENCE_WIDTH, (top + y + .6 * height) / REFERENCE_HEIGHT)
    return None


def _stock_ratios(image: Image.Image) -> tuple[float, float, float]:
    hsv = cv2.cvtColor(_rgb(image)[351:640, 865:1246], cv2.COLOR_RGB2HSV)
    hue, saturation, value = hsv.transpose(2, 0, 1)
    red = ((hue < 12) | (hue > 171)) & (saturation > 150)
    blue = (hue > 96) & (hue < 132) & (saturation > 100)
    orange = (hue > 7) & (hue < 29) & (saturation > 140) & (value > 180)
    return (
        float(red[192:289, 27:179].mean()),
        float(blue[182:289, 223:].mean()),
        float(orange[:127, :162].mean()),
    )


def _customer_slot(order: Order) -> int:
    return min(range(len(CUSTOMER_CENTERS)), key=lambda slot: abs(CUSTOMER_CENTERS[slot] - order.x))


def _customer_patience(rgb: np.ndarray, slot: int) -> float:
    x = round((CUSTOMER_CENTERS[slot] - .054) * REFERENCE_WIDTH)
    hsv = cv2.cvtColor(rgb[145:322, x - 3:x + 4], cv2.COLOR_RGB2HSV)
    _, saturation, value = hsv.transpose(2, 0, 1)
    return float(((saturation > 42) & (value > 148)).mean())


def run_shift(directory: Path, single_order: bool) -> bool:
    """在 Windows 游戏前台完成 1-2 的备货、制作和出餐。"""
    import win32gui

    from module.automation import auto
    from utils.admin import is_user_admin

    if not is_user_admin():
        raise PermissionError("请以管理员身份运行源码以操作游戏")
    directory.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + 12
    while True:
        hwnd, (image, _, _) = capture_game()
        if inspect_frame(image).serving:
            break
        if time.monotonic() >= deadline:
            raise RuntimeError("未检测到营业倒计时")
        time.sleep(.2)
    if not _has_initial_shift_target(image):
        raise RuntimeError("未确认 1-2 的营业目标")
    started = time.monotonic()
    sequence = 0

    def record(step, image, detail=""):
        nonlocal sequence
        sequence += 1
        elapsed = time.monotonic() - started
        _save_sample(image, directory / f"{sequence:03d}-{step}.jpg")
        with (directory / "progress.log").open("a", encoding="utf-8") as progress:
            progress.write(f"{elapsed:.2f}s {step} {detail}\n".rstrip() + "\n")

    def refresh():
        other, frame = capture_game()
        if other != hwnd:
            raise RuntimeError("游戏窗口已变化，已停止输入")
        if not _in_service(_rgb(frame[0])):
            raise ShiftEnded
        return frame

    def keys(*names, duration=.07):
        for name in names:
            if win32gui.GetForegroundWindow() != hwnd:
                raise RuntimeError("游戏窗口不在前台，已停止操作")
            if auto.press_key(name, wait_time=duration) is False:
                raise StepUnconfirmed(f"按键 {name} 未发送")
            time.sleep(.055)

    def wait_for(check, error, seconds=2):
        deadline = time.monotonic() + seconds
        while True:
            frame = refresh()[0]
            if check(frame):
                return frame
            if time.monotonic() >= deadline:
                raise StepUnconfirmed(error)
            time.sleep(.07)

    def restock(image):
        refill_started = time.monotonic()
        if not _is_restock_mode(image):
            keys("r")
            image = wait_for(_is_restock_mode, "没有切换到补货模式", 1)
        for _ in range(4):
            for name, button in REFILL_BUTTONS:
                if not _is_restock_mode(image):
                    break
                if _gold_ratio(image, button) >= .35:
                    keys(name)
                    image = refresh()[0]
            if not _is_restock_mode(image):
                break
            time.sleep(.12)
            image = refresh()[0]
        if _is_restock_mode(image):
            # 某个补货键暂时不可用时，退出补货继续使用手头库存。
            keys("r")
            image = wait_for(lambda frame: not _is_restock_mode(frame), "暂时无法回到制作模式", 1)
        red, blue, tofu = _stock_ratios(image)
        status = "stocked" if red >= .64 and blue >= .85 and tofu >= .48 else "stock-partial"
        record(f"{status}-{time.monotonic() - refill_started:.2f}s", image)
        return status == "stocked"

    def mix_ice_cream(image):
        if "制作完成" in _read_label(image, MIXER_LABEL):
            return image
        keys("1", duration=5.2)
        return wait_for(
            lambda frame: "制作完成" in _read_label(frame, MIXER_LABEL),
            "冰淇淋制作超时", 3,
        )

    def make_parfait(image):
        began = time.monotonic()
        if _pink_ratio(image, PARFAIT_PLATE) < .20:
            if _pink_ratio(image, ICE_CREAM_TRAY) < .11:
                # 长按制作，松开后另外点一次 1 才能收进方盘。
                mix_ice_cream(image)
                keys("1")
                image = wait_for(
                    lambda frame: _pink_ratio(frame, ICE_CREAM_TRAY) >= .11,
                    "没有确认冰淇淋已收进方盘",
                )
                record("ice-cream-batch", image)
            keys("tab", "2")
            wait_for(
                lambda frame: _pink_ratio(frame, PARFAIT_PLATE) >= .20,
                "没有确认冰淇淋已放进芭菲盘",
            )
        keys("3", "3", "4", "4")
        # 最后一颗水果的动画落地后，空格才会放上装饰。
        time.sleep(.25)
        keys("space")
        time.sleep(.30)
        image = refresh()[0]
        record(f"parfait-{time.monotonic() - began:.2f}s", image)
        return image

    def drag(snapshot, start, end):
        auto.screenshot, auto.screenshot_pos, auto.screenshot_scale_factor = snapshot
        if win32gui.GetForegroundWindow() != hwnd:
            raise RuntimeError("游戏窗口不在前台，已停止操作")
        for point in auto._window_points(start, end):
            if win32gui.GetAncestor(win32gui.WindowFromPoint(point), 2) != hwnd:
                raise RuntimeError("出餐路径被其他窗口挡住，已停止操作")

        if not auto.drag_mouse(start, end, duration=.27, take_screenshot=False):
            raise StepUnconfirmed("拖拽未发送")
        time.sleep(.20)

    def store_parfait(snapshot):
        drag(snapshot, PREP_PLATE, COUNTER_DROP)
        image = wait_for(
            lambda frame: _counter_parfait(frame) is not None and _pink_ratio(frame, PARFAIT_PLATE) < .20,
            "未确认芭菲已放到小桌板", 1.4,
        )
        record("stored-parfait", image)

    def deliver(order, snapshot, before_count, start):
        slot = _customer_slot(order)
        parfait = order.recipe == "标准芭菲"
        def accepted(frame):
            remaining = sum(
                other.recipe == order.recipe and _customer_slot(other) == slot
                for other in inspect_frame(frame).orders
            )
            if remaining != before_count - 1:
                return False
            if not parfait:
                return True
            return _pink_ratio(frame, PARFAIT_PLATE) < .20 if start == PREP_PLATE else _counter_parfait(frame) is None

        drag(snapshot, start, (CUSTOMER_CENTERS[slot] - .12, .445))
        image = wait_for(
            accepted, f"游戏没有确认{order.recipe}出餐", 1.2,
        )
        step = "served-counter" if parfait and start != PREP_PLATE else "served-parfait" if parfait else "served-tofu"
        record(step, image)

    retry_after = {}

    def available(action):
        return time.monotonic() >= retry_after.get(action, 0)

    def attempt(action, label, operation, *args, retry_delay=3):
        try:
            if operation(*args) is not False:
                return True
        except StepUnconfirmed as error:
            record(f"retry-{label}", refresh()[0], str(error))
        retry_after[action] = time.monotonic() + retry_delay
        return False

    record("initial", image)
    arrivals = {}
    ready = False
    premixed = False
    delivered = 0
    try:
        while time.monotonic() - started < (28 if single_order else 100):
            snapshot = refresh()
            image = snapshot[0]
            orders = inspect_frame(image).orders
            groups = {}
            for order in orders:
                groups.setdefault(_customer_slot(order), []).append(order)
            seen_at = time.monotonic()
            arrivals = {slot: arrivals.get(slot, seen_at) for slot in groups}
            ready = ready and _pink_ratio(image, PARFAIT_PLATE) >= .20
            stored = _counter_parfait(image)
            red, blue, tofu = _stock_ratios(image)
            if _is_restock_mode(image):
                if available("restock"):
                    attempt("restock", "restock", restock, image)
                else:
                    time.sleep(.12)
                continue

            rgb = _rgb(image)
            slots = sorted(groups, key=lambda slot: (arrivals[slot], _customer_patience(rgb, slot)))
            pending_parfait = False
            pending_tofu = False
            handled = False
            for slot in slots:
                for order in groups[slot]:
                    parfait = order.recipe == "标准芭菲"
                    pending_parfait |= parfait
                    pending_tofu |= not parfait
                    start = (stored or (PREP_PLATE if ready else None)) if parfait else (.702, .635) if tofu >= .12 else None
                    action = (slot, order.recipe)
                    if start is None or not available(action):
                        continue
                    count = sum(other.recipe == order.recipe for other in groups[slot])
                    if attempt(action, "serve", deliver, order, snapshot, count, start):
                        delivered += 1
                        if parfait and start == PREP_PLATE:
                            ready = False
                        if len(groups[slot]) == 1:
                            arrivals.pop(slot, None)
                            if single_order:
                                return True
                    handled = True
                    break
                if handled:
                    break
            if handled:
                continue
            idle = not slots
            if idle and ready and stored is None and available("store"):
                if attempt("store", "store", store_parfait, snapshot, retry_delay=6):
                    ready = False
                continue
            # 空档剩约两份时提前补；有客人时只在缺对应配料的情况下补。
            fruit_low = red < .18 or blue < .28
            needs_stock = (pending_parfait and not ready and stored is None and fruit_low) or (pending_tofu and tofu < .12)
            stock_ahead = idle and (red < .34 or blue < .48 or tofu < .22)
            if (needs_stock or stock_ahead) and available("restock"):
                attempt("restock", "restock", restock, image)
            elif (pending_parfait or idle) and not ready and not fruit_low and available("make"):
                tray_empty = _pink_ratio(image, ICE_CREAM_TRAY) < .11
                if attempt("make", "make", make_parfait, image):
                    ready = True
                    if tray_empty:
                        premixed = False
            elif idle and ready and not premixed and _pink_ratio(image, ICE_CREAM_TRAY) < .65 and available("mix"):
                if attempt("mix", "mix", mix_ice_cream, image):
                    record("premixed", refresh()[0])
                    premixed = True
            else:
                time.sleep(.12)
    except ShiftEnded:
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            other, (image, _, _) = capture_game()
            if other != hwnd:
                raise RuntimeError("游戏窗口已变化，已停止操作")
            result = _read_label(image, RESULT_LABEL)
            if "挑战成功" in result or "经营成功" in result:
                record("success", image)
                return True
            if "挑战失败" in result:
                record("failed", image)
                print(f"挑战失败，已确认出餐 {delivered} 份", file=sys.stderr)
                return False
            time.sleep(.18)
        raise RuntimeError("营业画面结束，未确认结算结果") from None
    raise RuntimeError("营业调试已达到时限")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="识别欢闹厨房营业画面和标准芭菲订单")
    parser.add_argument("--enter-first-shift", action="store_true", help="识别第 1 话主页后点击开始营业")
    parser.add_argument("--sample-dir", type=Path, help="将短时校准采样写入指定目录")
    parser.add_argument("--sample-seconds", type=int, choices=range(1, 91), metavar="1-90", default=30)
    parser.add_argument("--wait-for-game", type=int, choices=range(61), default=0, metavar="0-60",
                        help="最多等待多少秒，让游戏切到前台")
    parser.add_argument("--retry-failed", type=int, choices=range(4), default=0, metavar="0-3",
                        help="在同一次启动内重试已确认挑战失败的 1-2 关卡")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--image", type=Path, help="读取已有的 16:9 游戏截图")
    mode.add_argument("--screenshot", type=Path, help="保存一张游戏截图并遮住账号标识，无需管理员权限")
    mode.add_argument("--prepare", action="store_true", help="校准 1-2 的备料和第一位顾客")
    mode.add_argument("--run-shift", action="store_true", help="持续经营 1-2，直到结算")
    arguments = parser.parse_args(argv)
    operating = arguments.prepare or arguments.run_shift
    if (arguments.image or arguments.screenshot) and (arguments.enter_first_shift or arguments.sample_dir):
        parser.error("--image 和 --screenshot 不能与游戏窗口操作或连续采样一起使用")
    if operating and not arguments.sample_dir:
        parser.error("--prepare 和 --run-shift 需要 --sample-dir")
    if arguments.retry_failed and not (arguments.run_shift and arguments.enter_first_shift):
        parser.error("--retry-failed 需要同时使用 --run-shift 和 --enter-first-shift")
    directory = arguments.sample_dir
    try:
        if operating:
            import pyautogui

            if arguments.wait_for_game:
                _wait_for_game(arguments.wait_for_game)
            pause = pyautogui.PAUSE
            pyautogui.PAUSE = 0
            try:
                for attempt in range(arguments.retry_failed + 1):
                    if arguments.retry_failed:
                        directory = arguments.sample_dir / f"attempt-{attempt + 1:02d}"
                    if arguments.enter_first_shift:
                        enter_first_shift()
                    if run_shift(directory, single_order=arguments.prepare):
                        return 0
                return 1
            finally:
                pyautogui.PAUSE = pause
        if arguments.image:
            with Image.open(arguments.image) as image:
                result = inspect_frame(image)
        else:
            _, (image, _, _) = _wait_for_game(arguments.wait_for_game)
            if arguments.screenshot:
                arguments.screenshot.parent.mkdir(parents=True, exist_ok=True)
                _save_sample(image, arguments.screenshot)
                print(arguments.screenshot.resolve())
                return 0
            if arguments.enter_first_shift:
                enter_first_shift()
                _, (image, _, _) = capture_game()
            if arguments.sample_dir:
                return 0 if sample_shift(arguments.sample_dir, arguments.sample_seconds) else 1
            result = inspect_frame(image)
    except (OSError, RuntimeError, ValueError) as error:
        if directory:
            directory.mkdir(parents=True, exist_ok=True)
            (directory / "error.txt").write_text(str(error), encoding="utf-8")
            try:
                _, (image, _, _) = capture_game()
                _save_sample(image, directory / "error.jpg")
            except (OSError, RuntimeError, ValueError):
                pass
        print(str(error), file=sys.stderr)
        return 1
    print(json.dumps(asdict(result), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
