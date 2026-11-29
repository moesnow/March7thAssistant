"""欢闹厨房的源码调试入口。识别游戏画面和待出的标准芭菲订单。"""
from __future__ import annotations

import argparse
import json
import re
import sys
import threading
import time
from collections import Counter, deque
from dataclasses import asdict, dataclass
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

from tools.kitchen_recipes import FISH, SCOOP, TOFU, stacked_ingredients


REFERENCE_WIDTH = 1280
REFERENCE_HEIGHT = 720
ORDERS = (220, 120, 1230, 335)
HOME_START_LABEL = (0.738, 0.595, 0.842, 0.657)
BRIEFING_START_LABEL = (0.460, 0.831, 0.539, 0.881)
FRIEND_INTRO_TITLE = (.43, .035, .57, .095)
TIMER_LABEL = (.475, .04, .54, .095)
TIMER_TEXT = re.compile(r"(?:(\d+):)?(\d{1,2})")
TOFU_KEY_LABEL = (.746, .674, .765, .706)
RETRY_LABEL = (0.568, 0.875, 0.649, 0.927)
LIVE_TARGET = (.836, .035, .938, .095)
MIXER_LABEL = (.036, .739, .117, .784)
RESULT_LABEL = (.438, .069, .613, .150)
ICE_CREAM_TRAY = (225, 560, 321, 625)
PARFAIT_PLATE = (630, 570, 682, 612)
PREP_PLATE = (.515, .841)
SERVING_COUNTER = (380, 386, 852, 520)
COUNTER_DROPS = ((.365, .645), (.49, .645), (.615, .645))
CUSTOMER_CENTERS = (.268, .481, .694, .907)
PARFAIT = "标准芭菲"
TRIPLE_TOFU = "豆豆豆"
TRIPLE_SCOOP = "球球球"
PLATED_RECIPES = (PARFAIT, TRIPLE_TOFU, TRIPLE_SCOOP)
UNKNOWN_PLATE = "未确认组合"
Recipe = str | tuple[str, ...]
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
    recipe: Recipe = PARFAIT


def _is_plated(recipe: Recipe) -> bool:
    return isinstance(recipe, tuple) or recipe in PLATED_RECIPES


def _recipe_text(recipe: Recipe) -> str:
    return "、".join(recipe) if isinstance(recipe, tuple) else recipe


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


def _stacked_plates(hsv, origin, *, order_icon: bool) -> tuple[Order, ...]:
    blue = cv2.inRange(hsv, (93, 62, 100), (132, 255, 255))
    _, _, regions, _ = cv2.connectedComponentsWithStats(blue)
    result = []
    min_width, max_width = (35, 97) if order_icon else (65, 185)
    for x, y, width, height, area in regions[1:]:
        if not (min_width <= width <= max_width and .12 * width <= height <= .57 * width and area >= 180):
            continue
        if y < 30:
            continue
        part = hsv[max(0, y - int(.93 * width)):y + height, max(0, x - 6):x + width + 6]
        if order_icon and _order_background(part).mean() < .35:
            continue
        hue, saturation, value = part.transpose(2, 0, 1)
        orange = (hue >= 6) & (hue < 35) & (saturation > 105) & (value > 146)
        pink = ((hue < 20) | (hue > 166)) & (saturation >= 23) & (saturation < 135) & (value > 186)
        red = ((hue < 12) | (hue > 167)) & (saturation > 133) & (value > 113)
        ingredients = stacked_ingredients(part, width) if orange.mean() > .06 else ()
        if ingredients == (TOFU, TOFU, TOFU):
            recipe = TRIPLE_TOFU
        elif ingredients:
            recipe = ingredients
        elif orange.mean() < .035 and red.mean() < .07:
            _, _, regions, _ = cv2.connectedComponentsWithStats(pink.astype("uint8"))
            if any(tall >= .60 * width and size >= .13 * width**2 for _, _, _, tall, size in regions[1:]):
                recipe = TRIPLE_SCOOP
            elif not order_icon:
                recipe = UNKNOWN_PLATE
            else:
                continue
        elif order_icon and orange.mean() > .11:
            recipe = UNKNOWN_PLATE
        elif not order_icon:
            recipe = UNKNOWN_PLATE
        else:
            continue
        result.append(Order(
            (origin[0] + x + width / 2) / REFERENCE_WIDTH,
            (origin[1] + y + height / 2) / REFERENCE_HEIGHT,
            recipe,
        ))
    return tuple(result)


def _recognize_stacked_plates(image: Image.Image) -> tuple[Order, ...]:
    x1, y1, x2, y2 = ORDERS
    hsv = cv2.cvtColor(_rgb(image)[y1:y2, x1:x2], cv2.COLOR_RGB2HSV)
    return _stacked_plates(hsv, (x1, y1), order_icon=True)


def _tofu_plate_state(image: Image.Image) -> tuple[bool, int]:
    hsv = cv2.cvtColor(_rgb(image)[532:626, 611:718], cv2.COLOR_RGB2HSV)
    blue = cv2.inRange(hsv, (90, 56, 100), (132, 255, 255))
    tofu = cv2.inRange(hsv, (6, 100, 145), (34, 255, 255))
    size = cv2.countNonZero(tofu)
    # 用实测空盘及一、二、三块豆腐的面积区分数量。
    return bool(blue.mean() > 16), sum(size > threshold for threshold in (1600, 4000, 6300))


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


def is_open_kitchen(image: Image.Image) -> bool:
    rgb = _rgb(image)
    if not _in_service(rgb):
        return False
    hsv = cv2.cvtColor(rgb[26:67, 555:602], cv2.COLOR_RGB2HSV)
    gold = cv2.inRange(hsv, (8, 55, 125), (38, 255, 255))
    contours, _ = cv2.findContours(gold, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    for contour in contours:
        _, _, width, height = cv2.boundingRect(contour)
        area = cv2.contourArea(contour)
        if 29 <= width <= 37 and 26 <= height <= 35 and area >= 550:
            if 4 * np.pi * area > .78 * cv2.arcLength(contour, True)**2:
                return True
    return TIMER_TEXT.fullmatch(_read_label(image, TIMER_LABEL)) is not None


def _kitchen_stations(image: Image.Image) -> tuple[bool, bool]:
    grill = _rgb(image)[465:488, 20:347].max(axis=2)
    has_grill = bool((grill < 100).mean() > .5)
    return has_grill, has_grill and _read_label(image, TOFU_KEY_LABEL) == "E"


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


def _pink_area(rgb: np.ndarray, box: tuple[int, int, int, int]) -> float:
    left, top, right, bottom = box
    r, g, b = rgb[top:bottom, left:right].astype(np.int16).transpose(2, 0, 1)
    return float(((r > 219) & (g > 125) & (g < 222) & (b > 113) & (r - b > 25)).mean())


def _pink_ratio(image: Image.Image, box: tuple[int, int, int, int]) -> float:
    return _pink_area(_rgb(image), box)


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


def _is_progress_popup(image: Image.Image) -> bool:
    if "点击空白处关闭" not in _read_label(image, (.43, .86, .56, .91)):
        return False
    # 解锁设备时标题偏上，只有进度变化时标题位于画面中央。
    for box in ((.64, .34, .89, .43), (.64, .43, .89, .54)):
        if "赶稿进度提升" in _read_label(image, box):
            return True
    return False


def advance_story(directory: Path) -> None:
    """在当前剧情里优先跳过，无法跳过时选择对话选项或推进文字。"""
    import win32gui
    from module.automation import auto
    from tasks.tool.autoplot._detector import SceneDetector
    from utils.admin import is_user_admin

    if not is_user_admin():
        raise PermissionError("请以管理员身份运行源码以操作游戏")
    directory.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    last_dialog = started
    last_skip = 0.0
    seen_dialog = False
    sequence = 0
    while time.monotonic() - started < 180:
        hwnd, (image, region, scale) = capture_game()
        auto.screenshot, auto.screenshot_pos, auto.screenshot_scale_factor = image, region, scale
        confirmation = _read_label(image, (.38, .45, .62, .53))
        if _is_progress_popup(image):
            point = (.5, .89)
            action = "close-progress"
            seen_dialog = True
            last_dialog = time.monotonic()
        elif "是否" in confirmation and "对话" in confirmation:
            point = (.61, .622)
            action = "confirm-skip"
            seen_dialog = True
            last_dialog = time.monotonic()
        elif SceneDetector.is_dialog_scene():
            seen_dialog = True
            last_dialog = time.monotonic()
            if time.monotonic() - last_skip > 4:
                point = (.76, .055)
                action = "skip"
                last_skip = time.monotonic()
            elif SceneDetector.has_dialog_options():
                if win32gui.GetForegroundWindow() != hwnd:
                    raise GameNotForeground("游戏窗口不在前台，已停止操作")
                SceneDetector.click_dialog_option()
                time.sleep(.6)
                continue
            elif SceneDetector.click_continue():
                time.sleep(.5)
                continue
            else:
                time.sleep(.35)
                continue
        else:
            if seen_dialog and time.monotonic() - last_dialog > 12:
                _save_sample(image, directory / "after-story.jpg")
                home = _read_label(image, (.045, .03, .205, .09))
                if "欢闹厨房" in home:
                    return
                raise RuntimeError("剧情画面已变化，但尚未确认回到欢闹厨房主页")
            time.sleep(.5)
            continue

        auto.screenshot, auto.screenshot_pos, auto.screenshot_scale_factor = image, region, scale
        (screen_point,) = auto._window_points(point)
        if win32gui.GetForegroundWindow() != hwnd or win32gui.GetAncestor(win32gui.WindowFromPoint(screen_point), 2) != hwnd:
            raise GameNotForeground("游戏窗口不在前台或被遮挡，已停止操作")
        if auto.mouse_click(*screen_point) is False:
            raise RuntimeError(f"剧情操作 {action} 未发送")
        sequence += 1
        with (directory / "story.log").open("a", encoding="utf-8") as progress:
            progress.write(f"{sequence} {action}\n")
        time.sleep(.7)
    raise RuntimeError("剧情推进达到时限，已停止操作")


class ShiftEnded(Exception):
    pass


class ShiftInterrupted(RuntimeError):
    pass


class StepUnconfirmed(RuntimeError):
    pass


def _counter_parfaits(image: Image.Image) -> tuple[tuple[float, float], ...]:
    left, top, right, bottom = SERVING_COUNTER
    hsv = cv2.cvtColor(_rgb(image)[top:bottom, left:right], cv2.COLOR_RGB2HSV)
    blue = cv2.inRange(hsv, (97, 90, 70), (132, 255, 255))
    _, _, regions, _ = cv2.connectedComponentsWithStats(blue)
    result = []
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
            point = ((left + x) / REFERENCE_WIDTH, (top + y + .6 * height) / REFERENCE_HEIGHT)
            if not any(abs(point[0] - other[0]) < .045 for other in result):
                result.append(point)
    return tuple(sorted(result))


def _free_counter_drop(stored: tuple[tuple[float, float], ...]) -> tuple[float, float] | None:
    return next((point for point in COUNTER_DROPS if all(abs(point[0] - item[0]) >= .105 for item in stored)), None)


def _counter_position(x: float) -> int:
    return min(range(len(COUNTER_DROPS)), key=lambda index: abs(COUNTER_DROPS[index][0] - x))


def _idle_recipe(stored: tuple[Order, ...], recent: deque[Recipe]) -> Recipe | None:
    recipes = [plate.recipe for plate in stored]
    if len(recipes) >= len(COUNTER_DROPS) + 1:
        return None
    if recipes.count(PARFAIT) < 2:
        return PARFAIT
    if len(recipes) - recipes.count(PARFAIT) >= 2:
        return None
    choices = [recipe for recipe, _ in Counter(recent).most_common()]
    choices.extend((TRIPLE_TOFU, TRIPLE_SCOOP))
    return next((recipe for recipe in choices if recipe not in recipes), None)


def _counter_stock(image: Image.Image, third: bool) -> tuple[Order, ...]:
    parfaits = tuple(Order(x, y) for x, y in _counter_parfaits(image))
    if not third:
        return parfaits
    left, top, right, bottom = SERVING_COUNTER
    hsv = cv2.cvtColor(_rgb(image)[top:bottom, left:right], cv2.COLOR_RGB2HSV)
    other = _stacked_plates(hsv, (left, top), order_icon=False)
    result = []
    for x, _ in COUNTER_DROPS:
        known = next((plate for plate in parfaits if abs(plate.x - x) < .055), None)
        if known is None:
            candidates = [plate for plate in other if abs(plate.x - x) < .055 and .59 <= plate.y <= .70]
            known = min(candidates, key=lambda plate: abs(plate.x - x), default=None)
        if known is not None:
            result.append(known)
    return tuple(result)


def _prep_stack_recipe(image: Image.Image) -> Recipe | None:
    hsv = cv2.cvtColor(_rgb(image)[490:655, 564:756], cv2.COLOR_RGB2HSV)
    return next(
        (plate.recipe for plate in _stacked_plates(hsv, (564, 490), order_icon=False)
         if abs(plate.x - PREP_PLATE[0]) < .05 and .76 <= plate.y <= .92),
        None,
    )


def _finished_prep_recipe(image: Image.Image) -> Recipe | None:
    if not _tofu_plate_state(image)[0]:
        return None
    stacked = _prep_stack_recipe(image)
    if stacked is not None and stacked != UNKNOWN_PLATE:
        return stacked
    hsv = cv2.cvtColor(_rgb(image)[524:635, 590:736], cv2.COLOR_RGB2HSV)
    hue, saturation, value = hsv.transpose(2, 0, 1)
    amber = (hue >= 6) & (hue <= 35) & (saturation >= 100) & (value >= 130)
    # 豆豆豆的两块上层豆腐并排，第三块在下层中间。夹鲷鱼烧的长条堆叠不会命中这三格。
    if all(part.mean() > .60 for part in (amber[10:53, 27:64], amber[10:53, 86:123], amber[70:101, 59:89])):
        return TRIPLE_TOFU
    strawberry = ((hue < 12) | (hue > 167)) & (saturation > 140) & (value > 130)
    blueberry = (hue >= 95) & (hue <= 132) & (saturation > 95) & (value < 225)
    if (
        _pink_ratio(image, PARFAIT_PLATE) >= .20
        and strawberry[38:105, 7:55].mean() > .30
        and blueberry[42:81, 97:139].mean() > .25
    ):
        return PARFAIT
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


def finish_fish_intro(snapshot) -> None:
    import win32gui

    from module.automation import auto
    from tools.kitchen_fish import GRILL_CENTERS, grill_states

    hwnd, (image, region, scale) = snapshot
    deadline = time.monotonic() + 15
    filled = False
    while time.monotonic() < deadline:
        if win32gui.GetForegroundWindow() != hwnd:
            raise GameNotForeground("鲷鱼烧教学期间游戏窗口不在前台")
        if inspect_frame(image).serving and TIMER_TEXT.fullmatch(_read_label(image, TIMER_LABEL)):
            return
        if not filled and "烤盘" in _read_label(image, (.32, .60, .55, .68)):
            filled = auto.press_key("q", wait_time=.08) is not False
        prompt = _read_label(image, (.40, .52, .64, .61))
        states = grill_states(image)
        if "ready" in states and ("趁热" in prompt or "熟了" in prompt or ("起来" in prompt and "尝" in prompt)):
            slot = states.index("ready")
            auto.screenshot, auto.screenshot_pos, auto.screenshot_scale_factor = image, region, scale
            start = (GRILL_CENTERS[slot] / REFERENCE_WIDTH, .611)
            end = (.36, .445)
            for point in auto._window_points(start, end):
                if win32gui.GetAncestor(win32gui.WindowFromPoint(point), 2) != hwnd:
                    raise RuntimeError("鲷鱼烧教学被窗口遮挡")
            if not auto.drag_mouse(start, end, duration=.27, take_screenshot=False):
                raise RuntimeError("鲷鱼烧教学拖拽未发送")
            return
        time.sleep(.25)
        other, (image, region, scale) = capture_game()
        if other != hwnd:
            raise RuntimeError("游戏窗口已变化，已停止输入")
    raise RuntimeError("等待鲷鱼烧教学完成超时")


def run_shift(
    directory: Path, single_order: bool, second: bool = False, *, target: int | None = None, third: bool = False,
    detect_stations: bool = False,
) -> bool:
    """在 Windows 游戏前台完成已识别关卡的备货、制作和出餐。"""
    import win32gui

    from module.automation import auto
    from utils.admin import is_user_admin
    from utils.pause import pause_ctl
    if second or detect_stations:
        from tools.kitchen_fish import GRILL_CENTERS, fish_orders, grill_states

    if not is_user_admin():
        raise PermissionError("请以管理员身份运行源码以操作游戏")
    directory.mkdir(parents=True, exist_ok=True)
    handled_intro = False
    deadline = time.monotonic() + 20
    while True:
        snapshot = capture_game()
        hwnd, (image, _, _) = snapshot
        if "友人来访" in _read_label(image, FRIEND_INTRO_TITLE):
            if second and target in (None, 1200) and not handled_intro:
                finish_fish_intro(snapshot)
                handled_intro = True
                deadline = time.monotonic() + 20
        elif (is_open_kitchen(image) if detect_stations else inspect_frame(image).serving):
            break
        if time.monotonic() >= deadline:
            raise RuntimeError("未检测到营业倒计时")
        time.sleep(.2)
    if detect_stations:
        second, combined = _kitchen_stations(image)
        third = third or combined
    elif target is None and second:
        deadline = time.monotonic() + 4
        while True:
            target = _read_label(image, (.82, .025, .92, .105))
            if re.search(r"(1200|1800|2400|4400)\D*$", target):
                break
            if time.monotonic() >= deadline:
                raise RuntimeError(f"未确认第二话的营业目标，识别为 {target}")
            time.sleep(.2)
            _, (image, _, _) = capture_game()
    elif target is None and not _has_initial_shift_target(image):
        raise RuntimeError("未确认 1-2 的营业目标")
    started = time.monotonic()
    timer = TIMER_TEXT.fullmatch(_read_label(image, TIMER_LABEL))
    remaining = int(timer.group(1) or 0) * 60 + int(timer.group(2)) if timer else 255
    deadline = started + (28 if single_order else remaining + 45)
    sequence = 0
    progress_lock = threading.Lock()

    def log_progress(step, detail=""):
        elapsed = time.monotonic() - started
        with progress_lock:
            with (directory / "progress.log").open("a", encoding="utf-8") as progress:
                progress.write(f"{elapsed:.2f}s {step} {detail}\n".rstrip() + "\n")

    def record(step, image, detail=""):
        nonlocal sequence
        sequence += 1
        _save_sample(image, directory / f"{sequence:03d}-{step}.jpg")
        log_progress(step, detail)

    def refresh():
        for attempt in range(4):
            other, frame = capture_game()
            if other != hwnd:
                raise RuntimeError("游戏窗口已变化，已停止输入")
            rgb = _rgb(frame[0])
            if _in_service(rgb):
                update_mixer(frame[0], rgb)
                return frame
            if attempt < 3:
                time.sleep(.15)
        raise ShiftEnded

    def read_orders(image):
        orders = inspect_frame(image).orders
        if second:
            orders += tuple(Order(x, y, "鲷鱼烧") for x, y in fish_orders(image))
        if third:
            stacked = _recognize_stacked_plates(image)
            orders = tuple(
                order for order in orders
                if not any(abs(order.x - plate.x) < .05 and -.115 <= order.y - plate.y <= .025 for plate in stacked)
            ) + stacked
        return orders

    def keys(*names, duration=.07):
        for name in names:
            if win32gui.GetForegroundWindow() != hwnd:
                raise GameNotForeground("游戏窗口不在前台，已停止操作")
            if auto.press_key(name, wait_time=duration) is False:
                raise StepUnconfirmed(f"按键 {name} 未发送")
            if name == "q":
                log_progress("grill-fill")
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

    def make_parfait(image):
        began = time.monotonic()
        if _pink_ratio(image, PARFAIT_PLATE) < .20:
            if _pink_ratio(image, ICE_CREAM_TRAY) < .11:
                return False
            keys("tab", "2")
            wait_for(
                lambda frame: _pink_ratio(frame, PARFAIT_PLATE) >= .20,
                "没有确认冰淇淋已放进芭菲盘",
            )
        if third:
            keys("3", "4")
        else:
            keys("3", "3", "4", "4")
        # 最后一颗水果的动画落地后，空格才会放上装饰。
        time.sleep(.25)
        keys("space")
        time.sleep(.30)
        image = refresh()[0]
        if third:
            image = wait_for(lambda frame: _finished_prep_recipe(frame) == PARFAIT, "未确认芭菲的配料已配齐")
        record(f"parfait-{time.monotonic() - began:.2f}s", image)
        return image

    scoop_count = 0
    mixed_steps = 0

    def make_mixed_plate(image, recipe):
        nonlocal mixed_steps
        if not _tofu_plate_state(image)[0]:
            if mixed_steps:
                mixed_steps = 0
            keys("tab")
            image = wait_for(lambda frame: _tofu_plate_state(frame)[0], "未找到组合餐的餐盘")
        for ingredient in recipe[mixed_steps:]:
            if ingredient == FISH:
                grill = grill_states(image)
                slot = next((index for index in sorted(cooked_fish) if grill[index] != "empty"), None)
                if slot is None:
                    return False
                start = (GRILL_CENTERS[slot] / REFERENCE_WIDTH, .611)
                drag(refresh(), start, PREP_PLATE)
                image = wait_for(lambda frame: grill_states(frame)[slot] == "empty", "未确认鲷鱼烧离开烤位")
                cooked_fish.discard(slot)
            elif ingredient == SCOOP:
                if _pink_ratio(image, ICE_CREAM_TRAY) < .11:
                    return False
                box = (611, 490, 718, 626)
                before = _pink_ratio(image, box)
                keys("2")
                image = wait_for(lambda frame: _pink_ratio(frame, box) > before + .012, "未确认混合餐的冰淇淋球")
            else:
                box = (586, 480, 744, 643)
                before = _gold_ratio(image, box)
                keys("e")
                image = wait_for(lambda frame: _gold_ratio(frame, box) > before + .025, "未确认混合餐的油豆腐")
            mixed_steps += 1
        # 任一配料拖拽失败或堆叠样式与订单不同，保留截图供定位。
        wait_for(lambda frame: _prep_stack_recipe(frame) == recipe, "成品配料与组合订单不一致")
        keys("space")
        time.sleep(.25)
        record(f"prepared-{_recipe_text(recipe)}", refresh()[0])
        return True

    def make_stacked_plate(image, recipe):
        nonlocal scoop_count
        if isinstance(recipe, tuple):
            return make_mixed_plate(image, recipe)
        has_plate, tofu_pieces = _tofu_plate_state(image)
        if recipe == TRIPLE_TOFU and _pink_ratio(image, PARFAIT_PLATE) >= .20:
            return False
        if recipe == TRIPLE_SCOOP and tofu_pieces:
            return False
        if not has_plate:
            keys("tab")
            image = wait_for(lambda frame: _tofu_plate_state(frame)[0], "未找到备餐位的餐盘")
        if recipe == TRIPLE_TOFU:
            for piece in range(tofu_pieces + 1, 4):
                keys("e")
                image = wait_for(lambda frame: _tofu_plate_state(frame)[1] >= piece, f"未确认第 {piece} 块油豆腐落盘")
        else:
            if scoop_count == 0 and _pink_ratio(image, PARFAIT_PLATE) >= .20:
                return False
            if _pink_ratio(image, ICE_CREAM_TRAY) < .11:
                return False
            scoop_box = (611, 490, 718, 626)
            while scoop_count < 3:
                if _pink_ratio(image, ICE_CREAM_TRAY) < .11:
                    return False
                before = _pink_ratio(image, scoop_box)
                keys("2")
                image = wait_for(lambda frame: _pink_ratio(frame, scoop_box) > before + .012, "未确认冰淇淋球落盘")
                scoop_count += 1
        time.sleep(.25)
        keys("space")
        time.sleep(.25)
        finished = wait_for(lambda frame: _finished_prep_recipe(frame) == recipe, "未确认组合餐的配料已配齐")
        record(f"prepared-{recipe}", finished)
        return True

    def drag(snapshot, start, end):
        auto.screenshot, auto.screenshot_pos, auto.screenshot_scale_factor = snapshot
        if win32gui.GetForegroundWindow() != hwnd:
            raise GameNotForeground("游戏窗口不在前台，已停止操作")
        for point in auto._window_points(start, end):
            if win32gui.GetAncestor(win32gui.WindowFromPoint(point), 2) != hwnd:
                raise StepUnconfirmed("拖拽路径暂时被其他窗口遮挡")

        if not auto.drag_mouse(start, end, duration=.27, take_screenshot=False):
            raise StepUnconfirmed("拖拽未发送")
        time.sleep(.20)

    counter_recipes = {}

    def read_counter(image):
        plates = _counter_stock(image, third)
        return tuple(
            Order(plate.x, plate.y, counter_recipes.get(_counter_position(plate.x), plate.recipe))
            if plate.recipe == UNKNOWN_PLATE else plate
            for plate in plates
        )

    def store_plate(snapshot, stored, target, recipe):
        if third and _finished_prep_recipe(snapshot[0]) != recipe:
            raise StepUnconfirmed("暂存位的餐品和待存成品不一致")
        drag(snapshot, PREP_PLATE, target)
        position = _counter_position(target[0])
        old_count = len(stored)
        image = wait_for(
            lambda frame: (
                len(plates := read_counter(frame)) > old_count
                and any(_counter_position(plate.x) == position for plate in plates)
            ),
            "未确认成品已放到小桌板", 1.4,
        )
        counter_recipes[position] = recipe
        record(f"stored-{_recipe_text(recipe)}", image)

    def deliver(order, snapshot, before_count, start):
        slot = _customer_slot(order)
        parfait = order.recipe == PARFAIT
        from_counter = _is_plated(order.recipe) and start != PREP_PLATE
        if third and _is_plated(order.recipe) and not from_counter and _finished_prep_recipe(snapshot[0]) != order.recipe:
            raise StepUnconfirmed("盘里的配料和当前订单不一致")
        counter_count = len(read_counter(snapshot[0])) if from_counter else 0
        def accepted(frame):
            remaining = sum(
                other.recipe == order.recipe and _customer_slot(other) == slot
                for other in read_orders(frame)
            )
            if remaining != before_count - 1:
                return False
            if from_counter:
                return len(read_counter(frame)) < counter_count
            if isinstance(order.recipe, tuple):
                return _prep_stack_recipe(frame) != order.recipe
            if order.recipe == TRIPLE_TOFU:
                return _tofu_plate_state(frame)[1] == 0
            if order.recipe == TRIPLE_SCOOP:
                return _pink_ratio(frame, PARFAIT_PLATE) < .20
            if not parfait:
                return True
            return _pink_ratio(frame, PARFAIT_PLATE) < .20

        drag(snapshot, start, (CUSTOMER_CENTERS[slot] - .12, .445))
        image = wait_for(
            accepted, f"游戏没有确认{_recipe_text(order.recipe)}出餐", 1.2,
        )
        step = (
            f"served-counter-{_recipe_text(order.recipe)}" if from_counter
            else "served-parfait" if parfait
            else "served-fish" if order.recipe == "鲷鱼烧"
            else f"served-{_recipe_text(order.recipe)}"
        )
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
    ready = None
    next_station_check = 0.0
    preparing = None
    recent_combos = deque(maxlen=16)
    visible_combos = set()
    delivered = 0
    grill_attempt = 0.0
    cooked_fish = set()
    mixer_thread = None
    mixer_stop = threading.Event()
    mixer_errors = []
    mixer_ready = "制作完成" in _read_label(image, MIXER_LABEL)
    mixer_label_after = 0.0
    mixer_transfer_until = 0.0
    mixer_low_ratio = 0.0
    mixer_last_batch = 0.0
    mixer_transfer_ratio = 0.0
    mixer_transfer_retry = 0.0

    def start_mixing(tray_ratio):
        nonlocal mixer_thread, mixer_low_ratio
        import pyautogui

        mixer_low_ratio = tray_ratio
        mixer_errors.clear()
        mixer_stop.clear()

        def hold():
            pressed = False
            try:
                if win32gui.GetForegroundWindow() != hwnd:
                    raise GameNotForeground("游戏窗口不在前台，已停止搅拌")
                if pause_ctl.is_paused() or pause_ctl.stop_requested:
                    return
                pyautogui.keyDown("1")
                pressed = True
                log_progress("mixer-start")
                while not mixer_stop.wait(.05):
                    if win32gui.GetForegroundWindow() != hwnd:
                        raise GameNotForeground("游戏窗口不在前台，已停止搅拌")
                    if pause_ctl.is_paused() or pause_ctl.stop_requested:
                        break
            except Exception as error:
                mixer_errors.append(error)
            finally:
                if pressed:
                    try:
                        pyautogui.keyUp("1")
                        log_progress("mixer-release")
                    except Exception as error:
                        mixer_errors.append(error)

        mixer_thread = threading.Thread(target=hold, name="kitchen-mixer")
        mixer_thread.start()

    def update_mixer(image, rgb):
        nonlocal mixer_thread, mixer_ready, mixer_label_after, mixer_transfer_until
        nonlocal mixer_low_ratio, mixer_last_batch, mixer_transfer_ratio, mixer_transfer_retry
        now = time.monotonic()
        tray_ratio = _pink_area(rgb, ICE_CREAM_TRAY)
        if mixer_thread and not mixer_thread.is_alive():
            mixer_thread.join()
            mixer_thread = None
            if mixer_errors:
                if isinstance(mixer_errors[0], GameNotForeground):
                    raise mixer_errors[0]
                raise RuntimeError(f"冰淇淋搅拌按键失败：{mixer_errors[0]}")
        if mixer_thread:
            mixer_low_ratio = min(mixer_low_ratio, tray_ratio)
            if tray_ratio >= .11 and tray_ratio > mixer_low_ratio + .14 and now - mixer_last_batch >= 1.2:
                log_progress("ice-cream-batch", f"{mixer_low_ratio:.2f} → {tray_ratio:.2f}（持续搅拌）")
                mixer_low_ratio = tray_ratio
                mixer_last_batch = now
        if not mixer_transfer_until and now >= mixer_label_after:
            mixer_label_after = now + .35
            label = _read_label(image, MIXER_LABEL)
            if "长按搅拌" in label:
                mixer_ready = False
            elif not mixer_ready and "制作完成" in label and now - mixer_last_batch > .75:
                mixer_ready = True
                if mixer_thread:
                    log_progress("mixer-ready")
                    mixer_stop.set()
        if mixer_transfer_until:
            if tray_ratio >= .11 and tray_ratio > mixer_transfer_ratio + .08:
                mixer_transfer_until = 0
                record("ice-cream-batch", image)
            elif now >= mixer_transfer_until:
                mixer_transfer_until = 0
                mixer_transfer_retry = now + (1 if tray_ratio < .11 else 2)
                mixer_ready = "制作完成" in _read_label(image, MIXER_LABEL)
                record("retry-transfer", image, "没有确认冰淇淋已收进方盘")
        if (
            mixer_ready and not mixer_thread and not mixer_transfer_until and tray_ratio < .72
            and (now >= mixer_transfer_retry or tray_ratio < mixer_transfer_ratio - .12)
            and not _is_restock_mode(image)
        ):
            keys("1")
            mixer_ready = False
            mixer_transfer_ratio = tray_ratio
            mixer_transfer_until = now + 1.1
        elif (
            not mixer_thread and not mixer_ready and not mixer_transfer_until
            and not _is_restock_mode(image)
        ):
            start_mixing(tray_ratio)

    try:
        while time.monotonic() < deadline:
            if (pause_ctl.is_paused() or pause_ctl.stop_requested) and mixer_thread:
                mixer_stop.set()
                mixer_thread.join()
            pause_ctl.checkpoint()
            snapshot = refresh()
            image = snapshot[0]
            if detect_stations and not third and time.monotonic() >= next_station_check:
                grill_visible, third = _kitchen_stations(image)
                second = second or grill_visible
                next_station_check = time.monotonic() + 1
            if third and ready is None and preparing is None and not _is_restock_mode(image):
                ready = _finished_prep_recipe(image)
                if ready is not None:
                    keys("space")
                    image, region, scale = refresh()
                    snapshot = (image, region, scale)
                    record(f"recovered-{_recipe_text(ready)}", image)
            orders = read_orders(image)
            grill = grill_states(image) if second else ()
            for index, state in enumerate(grill):
                if state == "empty":
                    cooked_fish.discard(index)
                elif state == "ready":
                    cooked_fish.add(index)
            groups = {}
            for order in orders:
                groups.setdefault(_customer_slot(order), []).append(order)
            seen_at = time.monotonic()
            arrivals = {slot: arrivals.get(slot, seen_at) for slot in groups}
            if isinstance(ready, tuple):
                if _prep_stack_recipe(image) != ready:
                    ready = None
            elif ready == TRIPLE_TOFU:
                if _tofu_plate_state(image)[1] != 3:
                    ready = None
            elif ready and _pink_ratio(image, PARFAIT_PLATE) < .20:
                ready = None
            stored = read_counter(image)
            positions = {_counter_position(plate.x) for plate in stored}
            for position in counter_recipes.keys() - positions:
                del counter_recipes[position]
            red, blue, tofu = _stock_ratios(image)
            if _is_restock_mode(image):
                if available("restock"):
                    attempt("restock", "restock", restock, image)
                else:
                    time.sleep(.12)
                continue

            rgb = _rgb(image)
            slots = sorted(groups, key=lambda slot: (arrivals[slot], _customer_patience(rgb, slot)))
            if third:
                current_combos = {
                    (slot, order.recipe) for slot, items in groups.items()
                    for order in items if _is_plated(order.recipe) and order.recipe != PARFAIT
                }
                for slot in slots:
                    for order in groups[slot]:
                        identity = (slot, order.recipe)
                        if identity in current_combos and identity not in visible_combos:
                            recent_combos.append(order.recipe)
                if any(order.recipe == UNKNOWN_PLATE for order in orders) and available("order-unknown"):
                    record("unrecognized-combination", image)
                    retry_after["order-unknown"] = time.monotonic() + 5
                visible_combos = current_combos
            pending_plate = None
            pending_tofu = False
            handled = False
            for slot in slots:
                for order in groups[slot]:
                    if order.recipe == UNKNOWN_PLATE:
                        continue
                    if pending_plate is None and _is_plated(order.recipe):
                        pending_plate = order.recipe
                    pending_tofu |= order.recipe == "油豆腐"
                    if _is_plated(order.recipe):
                        plate = next((plate for plate in stored if plate.recipe == order.recipe), None)
                        start = (plate.x, plate.y) if plate else PREP_PLATE if ready == order.recipe else None
                    elif order.recipe == "鲷鱼烧":
                        ready_fish = next((i for i in sorted(cooked_fish) if grill[i] != "empty"), None)
                        start = (GRILL_CENTERS[ready_fish] / REFERENCE_WIDTH, .611) if ready_fish is not None else None
                    else:
                        start = (.702, .635) if tofu >= .12 else None
                    action = (slot, order.recipe)
                    if start is None or not available(action):
                        continue
                    count = sum(other.recipe == order.recipe for other in groups[slot])
                    if attempt(action, "serve", deliver, order, snapshot, count, start):
                        delivered += 1
                        if order.recipe == "鲷鱼烧":
                            cooked_fish.discard(ready_fish)
                        if _is_plated(order.recipe):
                            if start == PREP_PLATE:
                                ready = None
                                scoop_count = 0
                                mixed_steps = 0
                            else:
                                counter_recipes.pop(_counter_position(start[0]), None)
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
            # 烤盘空位可提前制作，烤制在后台进行。
            if second and "empty" in grill and time.monotonic() >= grill_attempt:
                keys(*(["q"] * grill.count("empty")))
                grill_attempt = time.monotonic() + 1
                continue
            counter_drop = _free_counter_drop(tuple((plate.x, plate.y) for plate in stored))
            if ready and (idle or pending_plate not in (None, ready)) and counter_drop is not None and available("store"):
                if attempt("store", "store", store_plate, snapshot, stored, counter_drop, ready, retry_delay=3):
                    ready = None
                    scoop_count = 0
                    mixed_steps = 0
                continue
            # 空档剩约两份时提前补；有客人时只在缺对应配料的情况下补。
            fruit_low = red < .18 or blue < .28
            idle_recipe = (_idle_recipe(stored, recent_combos) if third else PARFAIT) if idle and not ready else None
            desired = preparing or pending_plate or idle_recipe
            needs_fruit = desired == PARFAIT and not ready and not stored and fruit_low
            needs_tofu = (pending_tofu and tofu < .12) or (
                (desired == TRIPLE_TOFU or isinstance(desired, tuple) and TOFU in desired)
                and tofu < .27 and _tofu_plate_state(image)[1] < 3
            )
            stock_ahead = idle and (red < .34 or blue < .48 or tofu < .22)
            if (needs_fruit or needs_tofu or stock_ahead) and available("restock"):
                attempt("restock", "restock", restock, image)
            elif not ready and desired == PARFAIT and not fruit_low and available("make"):
                if _pink_ratio(image, ICE_CREAM_TRAY) >= .11 and attempt("make", "make", make_parfait, image):
                    ready = PARFAIT
            elif not ready and desired is not None and desired != PARFAIT and _is_plated(desired) and available("make"):
                preparing = desired
                if attempt("make", "make", make_stacked_plate, image, desired, retry_delay=1.5):
                    ready = desired
                    preparing = None
                elif not (scoop_count or mixed_steps or _tofu_plate_state(refresh()[0])[1]):
                    preparing = None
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
        raise ShiftInterrupted("营业画面中断，未确认结算结果") from None
    finally:
        mixer_stop.set()
        if mixer_thread:
            mixer_thread.join()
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
    mode.add_argument("--run-second", action="store_true", help="持续经营已支持的第二话关卡，直到结算")
    mode.add_argument("--advance-story", action="store_true", help="跳过当前剧情并自动选择对话")
    arguments = parser.parse_args(argv)
    operating = arguments.prepare or arguments.run_shift or arguments.run_second or arguments.advance_story
    if (arguments.image or arguments.screenshot) and (arguments.enter_first_shift or arguments.sample_dir):
        parser.error("--image 和 --screenshot 不能与游戏窗口操作或连续采样一起使用")
    if operating and not arguments.sample_dir:
        parser.error("--prepare、--run-shift、--run-second 和 --advance-story 需要 --sample-dir")
    if arguments.run_second and arguments.enter_first_shift:
        parser.error("--run-second 需要先进入 2-1，不支持 --enter-first-shift")
    if arguments.advance_story and arguments.enter_first_shift:
        parser.error("--advance-story 不能与 --enter-first-shift 同时使用")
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
                if arguments.advance_story:
                    advance_story(directory)
                    return 0
                for attempt in range(arguments.retry_failed + 1):
                    if arguments.retry_failed:
                        directory = arguments.sample_dir / f"attempt-{attempt + 1:02d}"
                    if arguments.enter_first_shift:
                        enter_first_shift()
                    if run_shift(directory, single_order=arguments.prepare, second=arguments.run_second):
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
