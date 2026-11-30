"""欢闹厨房的源码调试入口。识别游戏画面和待出的标准芭菲订单。"""
from __future__ import annotations

import argparse
import json
import re
import sys
import threading
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

from tools.kitchen_recipes import FISH, SCOOP, TOFU, stacked_ingredients
from utils.autoplot_config import Crop, Img, Threshold


REFERENCE_WIDTH = 1280
REFERENCE_HEIGHT = 720
ORDERS = (220, 120, 1230, 335)
HOME_START_LABEL = (0.738, 0.595, 0.842, 0.657)
BRIEFING_START_LABEL = (0.460, 0.831, 0.539, 0.881)
FRIEND_INTRO_TITLE = (.43, .035, .57, .095)
TIMER_LABEL = (.475, .04, .54, .095)
TIMER_TEXT = re.compile(r"(?:(\d+):)?(\d{1,2})")
ASSIST_BANNER = (.483, .118, .568, .164)
TOFU_KEY_LABEL = (.746, .674, .765, .706)
RETRY_LABEL = (0.568, 0.875, 0.649, 0.927)
LIVE_TARGET = (.836, .035, .938, .095)
MIXER_LABEL = (.036, .739, .117, .784)
RESULT_LABEL = (.438, .069, .613, .150)
EXIT_PROMPT = (.36, .445, .64, .52)
RESUME_LABEL = (.34, .59, .46, .65)
ICE_CREAM_TRAY = (225, 560, 321, 625)
ICE_CREAM_TRAY_BACK = (224, 530, 365, 573)
MAX_MIXER_HOLD = 7.2
PARFAIT_PLATE = (630, 570, 682, 612)
PREP_PLATE = (.515, .841)
SERVING_COUNTER = (380, 386, 852, 520)
COUNTER_DROPS = ((.365, .645), (.49, .645), (.615, .645))
# 垃圾桶里的猫猫升满级后会冒气泡要芭菲，送过去能触发时停。气泡在猫头顶，订单区之外。
CAT_BUBBLE = (1040, 340, 1225, 425)
CAT_POINT = (.885, .655)
CUSTOMER_CENTERS = (.268, .481, .694, .907)
BULK_TRAYS = {
    "整筐草莓": (.748, .835),
    "整筐蓝莓": (.901, .835),
    "整盘油豆腐": (.744, .638),
}
KITCHEN_EQUIPMENT = {
    "整台鲷鱼烧烤盘": (.150, .679),
    "整台搅拌机": (.078, .837),
    "整盒冰淇淋": (.212, .833),
    "整摞餐盘": (.369, .833),
}
DECORATION_RACK = "整盒装饰牌"
BULK_SOURCES = BULK_TRAYS | KITCHEN_EQUIPMENT | {DECORATION_RACK: (.634, .833)}
PARFAIT = "标准芭菲"
TRIPLE_FISH = (FISH, FISH, FISH)
TRIPLE_TOFU = "豆豆豆"
TRIPLE_SCOOP = "球球球"
PLATED_RECIPES = (PARFAIT, TRIPLE_TOFU, TRIPLE_SCOOP)
UNKNOWN_PLATE = "未确认组合"
Recipe = str | tuple[str, ...]
PixelFrame = Image.Image | np.ndarray
INGREDIENT_KEYS = {TOFU: "e", FISH: "q", SCOOP: "2"}
REFILL_BUTTONS = (
    ("3", (969, 629, 1013, 659)),
    ("4", (1152, 629, 1196, 659)),
    ("e", (943, 459, 987, 489)),
)
# 补货页里食材上方的进度条。游戏接受补货键后进度条立即开始变黄，没接受时保持深色。
REFILL_BARS = {
    "3": (906, 524, 1015, 538),
    "4": (1096, 524, 1209, 538),
    "e": (895, 355, 1008, 369),
}
REFILL_NAMES = {"3": "草莓", "4": "蓝莓", "e": "油豆腐"}
# 补货页整体兜底；进度条一直在涨时最多等这么久。
RESTOCK_LIMIT = 12
# 连续这么多秒没有任何一格进度条上涨，就交回调度先处理订单。
RESTOCK_STALL = 2.0
# 同一补货键按下后进度条都没动，最多补按几次。
RESTOCK_MISSES = 3
# 按 R 没能离开补货页后，这么多秒内不再按 R，等游戏自己切回。
RESTOCK_LEAVE_COOLDOWN = 4.0
RESTOCK_AUTO_RETURN = "游戏补满后自动切回制作页"
# 组合餐订单连续出现这么多秒才开始制作，避开气泡淡入和送达动画时的误识别。
COMBO_SETTLE = .6
# 自动补货模式下，食材连续不足这么多秒才试按一次 R 核实，之后至少隔这么久再试。
AUTO_RESTOCK_PROBE_AFTER = 6.0
AUTO_RESTOCK_PROBE_EVERY = 20.0
# 店铺里这些设备都显示「已满级」时，补货由游戏自动完成。
AUTO_RESTOCK_EQUIPMENT = frozenset({"草莓和蓝莓", "油豆腐"})
# 结算页的固定标题和按钮。另行读取 800 的关卡目标。
FAILED_SHIFT_MARKS = (
    (RESULT_LABEL, "51321363ccdcecd8c8d8e6d4daac932a"),
    (RETRY_LABEL, "cfef34924b6c496d4b6d4b0d34f20a0c"),
)


class GameNotForeground(RuntimeError):
    pass


class GameObscured(GameNotForeground):
    """游戏窗口仍在前台，但操作位置被弹窗或通知覆盖。"""

    def __init__(self, message: str, screen_point: tuple[int, int]):
        super().__init__(message)
        self.screen_point = screen_point


def _work_clock() -> float:
    """不含暂停时长的时钟：制作、教学等步骤的时限用它计算，暂停多久都不会被算成超时。"""
    from tools.kitchen_flow import paused_seconds

    return time.monotonic() - paused_seconds()


def _send_checked(verify, name, *args, pause=True, **kwargs):
    """先过暂停卡点，再核对窗口，然后立即发送输入。

    auto 上的输入方法入口都有暂停卡点：如果核对窗口之后才停在那里，恢复时会不经核对直接发送，
    可能把点击或按键送到暂停期间切出来的其他窗口。所以这里先过卡点、再调用 verify 核对
    （不通过时由它抛出异常），最后直接调用输入后端，中间不再有会阻塞的卡点。
    pause=False 用于已按住鼠标的拖动途中：暂停卡点会松开按键，等拖完再响应暂停。
    """
    from module.automation import auto

    if pause:
        from tools.kitchen_flow import _wait_out_pause

        # 经同一个卡点等待，暂停时长计入累计值，各级时限据此扣除。
        _wait_out_pause()
    verify()
    return getattr(auto.input_handler, name)(*args, **kwargs)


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


def _cat_wants_parfait(rgb: np.ndarray) -> bool:
    """猫猫头顶的白色气泡里有一份芭菲（蓝盘 + 草莓）。"""
    hsv = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)
    x1, y1, x2, y2 = CAT_BUBBLE
    blue = cv2.inRange(hsv[y1:y2, x1:x2], (97, 90, 70), (132, 255, 255))
    _, _, regions, _ = cv2.connectedComponentsWithStats(blue)
    for x, y, width, height, area in regions[1:]:
        if not (35 <= width <= 80 and 1.7 < width / height < 4.5 and area >= 200):
            continue
        x, y = int(x + x1), int(y + y1)
        hue, saturation, value = hsv[y - 23:y + 14, x - 12:x + int(width) // 2].transpose(2, 0, 1)
        red = ((hue < 12) | (hue > 168)) & (saturation > 105) & (value > 75)
        light = _order_background(hsv[y - 28:y + 22, x - 12:x + int(width) + 12])
        if red.mean() >= .2 and light.mean() >= .42:
            return True
    return False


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


def _order_delivering(part) -> bool:
    """订单格正在播放送达动画：底色闪成薄荷绿。实测待出订单最多 13%，送达动画超过 20%。"""
    hue, saturation, value = part.transpose(2, 0, 1)
    mint = (hue >= 55) & (hue <= 85) & (saturation >= 25) & (saturation <= 110) & (value > 165)
    return bool(mint.mean() > .2)


def _stacked_plates(hsv, origin, *, order_icon: bool, partial: bool = False) -> tuple[Order, ...]:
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
        if order_icon and _order_delivering(part):
            # 刚送达的那一格会闪薄荷绿并飘金色星星，餐品图标正在消失，不再是待出的订单。
            continue
        _, _, regions, _ = cv2.connectedComponentsWithStats(pink.astype("uint8"))
        tall_scoop = red.mean() < .07 and any(
            tall >= .60 * width and size >= .13 * width**2 for _, _, _, tall, size in regions[1:]
        )
        ingredients = (
            stacked_ingredients(part, width, physical=not order_icon, partial=partial)
            if orange.mean() > .035 or partial else ()
        )
        if ingredients == (TOFU, TOFU, TOFU):
            recipe = TRIPLE_TOFU
        elif ingredients:
            recipe = ingredients
        elif order_icon and tall_scoop:
            # 球球球在气泡里位于鲷鱼烧或油豆腐下一行时，取样区会带进上一行的橙色；
            # 以前因此落到「未确认组合」，这类订单永远不会被制作。
            recipe = TRIPLE_SCOOP
        elif orange.mean() < .035 and red.mean() < .07:
            if tall_scoop:
                recipe = TRIPLE_SCOOP
            elif not order_icon:
                recipe = UNKNOWN_PLATE
            else:
                continue
        elif order_icon and (orange.mean() > .075 or (orange.mean() > .035 and pink.mean() > .075)):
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


def _recognize_stacked_plates(hsv: np.ndarray) -> tuple[Order, ...]:
    x1, y1, x2, y2 = ORDERS
    return _stacked_plates(hsv[y1:y2, x1:x2], (x1, y1), order_icon=True)


def _tofu_plate_state(image: PixelFrame) -> tuple[bool, int]:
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
    # 喂猫猫触发时停后，计时器变成冰蓝底板，整个画面结霜，仍然是营业画面。
    # 实测时停画面这一块 71%~75% 是冰蓝色，其他营业、主页和结算画面最多 15%。
    if ((hue > 82) & (hue < 108) & (saturation > 70) & (value > 170)).mean() > .45:
        return True
    # 最后 30 秒会改用红色数字，仍然是营业画面。
    if (value < 110).mean() > .55 and gold.mean() > .035:
        return True
    # 最后十秒的放大红字会盖住中间，仍能用数字两侧的深色底板确认。
    left = rgb[35:63, 601:611].max(axis=2)
    right = rgb[35:63, 706:725].max(axis=2)
    return bool((left < 120).mean() > .65 and (right < 120).mean() > .55 and _timer_has_red_digits(rgb))


def _service_overlay(rgb: np.ndarray) -> str | None:
    # “友人来访”的金字与计时器同色同位置。左侧两个人头各自是独立圆点，时钟的外圈是连通的。
    badge = cv2.cvtColor(rgb[26:69, 553:608], cv2.COLOR_RGB2HSV)
    gold = cv2.inRange(badge, (8, 55, 125), (38, 255, 255))
    parts = cv2.connectedComponentsWithStats(gold)[2][1:]
    if any(15 <= x <= 19 and 5 <= y <= 9 and 10 <= w <= 15 and 10 <= h <= 15 for x, y, w, h, _ in parts):
        if any(32 <= x <= 36 and 10 <= y <= 14 and 6 <= w <= 10 and 6 <= h <= 10 for x, y, w, h, _ in parts):
            return "友人来访教学"

    # 确认框的浅色正文横跨中央，紧接黑色按钮栏。只采少量像素，不增加营业帧的 OCR 次数。
    panel = rgb[375:399:3, 350:930:7].min(axis=2)
    footer = rgb[419:427:2, 350:930:7].max(axis=2)
    if (panel > 175).mean() > .90 and (footer < 80).mean() > .90:
        return "中央确认框"

    # 菜谱说明两侧是全宽暗幕，中间上方有青色标题。
    sides = (rgb[180:310:9, 80:250:9], rgb[180:310:9, 1025:1220:9])
    if all((side.max(axis=2) < 80).mean() > .95 for side in sides):
        red, green, blue = rgb[137:165:2, 470:810:3].astype(np.int16).transpose(2, 0, 1)
        if ((green - red > 40) & (green > 125) & (blue > 110)).mean() > .035:
            return "菜谱说明"
    return None


def _has_wide_order(rgb: np.ndarray) -> bool:
    # 终局同一个顾客的横排订单占用多个普通顾客栏，倒计时的位置为空。
    card_edges = (rgb[151:174, 610:880], rgb[292:313, 609:870])
    if any((edge.min(axis=2) > 192).mean() <= .88 for edge in card_edges):
        return bool(_last_supply_order(cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)))
    hue, saturation, _ = cv2.cvtColor(rgb[540:638, 390:545], cv2.COLOR_RGB2HSV).transpose(2, 0, 1)
    if ((hue > 92) & (hue < 132) & (saturation > 60)).mean() > .60:
        return True
    return bool(_equipment_orders(cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)))


def _wide_order_customer(orders: tuple[Order, ...]) -> tuple[Order, ...]:
    return tuple(Order(CUSTOMER_CENTERS[1], order.y, order.recipe) for order in orders)


def _bulk_tray_orders(hsv: np.ndarray) -> tuple[Order, ...]:
    orders = []
    for index, (x, recipe) in enumerate(zip((639, 739, 840), BULK_TRAYS)):
        hue, saturation, value = hsv[192:268, x - 34:x + 34].transpose(2, 0, 1)
        checked = (hue >= 66) & (hue <= 91) & (saturation >= 70) & (value >= 135)
        if checked[22:52, 15:53].mean() > .10:
            continue
        if index == 0:
            ingredient = ((hue < 10) | (hue > 167)) & (saturation > 132) & (value >= 110)
        elif index == 1:
            ingredient = (hue >= 95) & (hue <= 132) & (saturation > 100) & (value >= 105)
        else:
            ingredient = (hue >= 10) & (hue <= 36) & (saturation >= 116) & (value >= 155)
        if ingredient.mean() > (.44 if index == 2 else .40):
            orders.append(Order(CUSTOMER_CENTERS[1], 230 / REFERENCE_HEIGHT, recipe))
    return tuple(orders)


def _equipment_orders(hsv: np.ndarray) -> tuple[Order, ...]:
    hue, saturation, value = hsv.transpose(2, 0, 1)
    orange = (hue >= 4) & (hue <= 29) & (saturation > 117) & (value > 148)
    aqua = (hue >= 80) & (hue <= 106) & (saturation > 90) & (value > 85)
    pink = ((hue < 16) | (hue > 162)) & (saturation > 26) & (saturation < 129) & (value > 167)
    blue = (hue >= 91) & (hue <= 132) & (saturation > 58) & (value > 110)
    visible = (
        (value[183:197, 649:821] < 122).mean() > .75 and orange[203:252, 655:812].mean() > .32,
        aqua[210:254, 910:950].mean() > .08 and orange[210:254, 910:950].mean() > .12,
        pink[194:263, 1008:1054].mean() > .70,
        blue[204:256, 1095:1157].mean() > .36,
    )
    checked = (hue >= 65) & (hue <= 83) & (saturation >= 65) & (value >= 140)
    return tuple(
        Order(CUSTOMER_CENTERS[1], 230 / REFERENCE_HEIGHT, recipe)
        for x, recipe, shown in zip((736, 932, 1031, 1129), KITCHEN_EQUIPMENT, visible)
        if shown and checked[213:243, x - 18:x + 18].mean() < .10
    )


def _last_supply_order(hsv: np.ndarray) -> tuple[Order, ...]:
    # 装饰牌出现在单独一格，主厨装备和盘子堆都已经交付。
    plate_hue, plate_sat, _ = hsv[550:635, 402:535].transpose(2, 0, 1)
    if ((plate_hue >= 93) & (plate_hue <= 132) & (plate_sat > 55)).mean() > .10:
        return ()
    hue, saturation, value = hsv[194:267, 611:666].transpose(2, 0, 1)
    paper = (hue >= 10) & (hue <= 37) & (saturation >= 30) & (saturation <= 155) & (value > 140)
    base = (hue >= 72) & (hue <= 106) & (saturation >= 22) & (value > 70) & (value < 184)
    if paper[:19, 11:43].mean() > .65 and base[60:].mean() > .45:
        return (Order(CUSTOMER_CENTERS[1], 230 / REFERENCE_HEIGHT, DECORATION_RACK),)
    return ()


def _wide_supply_orders(hsv: np.ndarray) -> tuple[Order, ...]:
    return _equipment_orders(hsv) or _bulk_tray_orders(hsv) or _last_supply_order(hsv)


def is_open_kitchen(image: Image.Image) -> bool:
    rgb = _rgb(image)
    if not _in_service(rgb):
        return _has_wide_order(rgb)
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


def _assist_banner_mask(rgb: np.ndarray) -> np.ndarray:
    return rgb[91:113, 629:711].min(axis=2) > 220


def _is_assisted_cooking(image: Image.Image, rgb: np.ndarray) -> bool:
    # 普通计数条显示数字。狂热时刻的白色描边汉字占据中间一段。
    return bool(_assist_banner_mask(rgb).mean() > .32 and "狂热时刻" in _read_label(image, ASSIST_BANNER))


def is_kitchen_exit_prompt(image: Image.Image) -> bool:
    return "继续经营" in _read_label(image, RESUME_LABEL) and "退出本次经营" in _read_label(image, EXIT_PROMPT)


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


def _wait_for_game(seconds: int, required_points=()):
    """等游戏回到前台（且操作点没被遮挡）。

    等待期间照常响应暂停和停止：失焦时用户切到小助手点暂停，要能停在卡点上；
    暂停时长不计入这里的等待时限，也不计入调用方的连续失焦预算（都按不含暂停的时钟计算）。
    """
    from tools.kitchen_flow import _wait_out_pause

    deadline = _work_clock() + seconds
    required_points = tuple(required_points)
    while True:
        _wait_out_pause()
        try:
            snapshot = capture_game()
            if required_points:
                import win32gui

                hwnd, (_, region, scale) = snapshot
                # 等待期间窗口可能被移动或缩放：已不在游戏客户区里的旧坐标不再等待，交回调用方按新画面重新换算。
                points = required_points
                if region is not None and len(region) >= 4:
                    left, top = region[0], region[1]
                    width, height = region[2] / (scale or 1), region[3] / (scale or 1)
                    points = tuple(
                        point for point in required_points
                        if left <= point[0] < left + width and top <= point[1] < top + height
                    )
                blocked = next(
                    (point for point in points
                     if win32gui.GetAncestor(win32gui.WindowFromPoint(point), 2) != hwnd),
                    None,
                )
                if blocked is not None:
                    raise GameObscured("游戏窗口在操作位置仍被其他窗口遮挡", blocked)
            return snapshot
        except GameNotForeground as error:
            if _work_clock() >= deadline:
                raise error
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


def _rgb(image: PixelFrame) -> np.ndarray:
    # 营业循环把同一帧的 1280×720 RGB 像素传给各工作台，OCR 和诊断仍用原图。
    if isinstance(image, np.ndarray):
        return image
    if image.mode != "RGB":
        image = image.convert("RGB")
    return np.asarray(image.resize((REFERENCE_WIDTH, REFERENCE_HEIGHT), Image.Resampling.BILINEAR))


def _pink_area(rgb: np.ndarray, box: tuple[int, int, int, int]) -> float:
    left, top, right, bottom = box
    r, g, b = rgb[top:bottom, left:right].astype(np.int16).transpose(2, 0, 1)
    return float(((r > 219) & (g > 125) & (g < 222) & (b > 113) & (r - b > 25)).mean())


def _pink_ratio(image: PixelFrame, box: tuple[int, int, int, int]) -> float:
    return _pink_area(_rgb(image), box)


def _has_initial_shift_target(image: Image.Image) -> bool:
    return re.search(r"800\D*$", _read_label(image, LIVE_TARGET)) is not None


def _countdown_is_red(image: Image.Image) -> bool:
    return _timer_has_red_digits(_rgb(image))


def _timer_has_red_digits(rgb: np.ndarray) -> bool:
    box = rgb[24:73, 557:734].astype(np.int16)
    red, green, blue = box.transpose(2, 0, 1)
    return bool(((red > 180) & (red - green > 65) & (red - blue > 35)).mean() > .055)


def _gold_ratio(image: PixelFrame, box: tuple[int, int, int, int]) -> float:
    left, top, right, bottom = box
    hsv = cv2.cvtColor(_rgb(image)[top:bottom, left:right], cv2.COLOR_RGB2HSV)
    hue, saturation, value = hsv.transpose(2, 0, 1)
    return float(((hue > 10) & (hue < 42) & (saturation > 62) & (value > 173)).mean())


def _is_restock_mode(image: PixelFrame) -> bool:
    return _gold_ratio(image, (1056, 339, 1113, 391)) > .4


def _restock_panel_visible(rgb: np.ndarray) -> bool:
    # 自动切回制作时，黄色切换图标会多留几帧，补货区下沿的白色虚线先消失。
    strip = rgb[690:702, 930:1260].astype(np.int16)
    white = (strip.min(axis=2) > 220) & (np.ptp(strip, axis=2) < 31)
    return white.mean(axis=1).max() > .32


def _restock_lit_buttons(rgb: np.ndarray) -> list[str]:
    result = []
    for name, box in REFILL_BUTTONS:
        left, top, right, bottom = box
        dark = rgb[top:bottom, left:right].max(axis=2) < 145
        # 只识别黄色按钮中央的深色加号，避免把金色豆腐和果篮当作按钮。
        if (dark[9:25, 20:24].mean() > .78 and dark[17:22, 10:34].mean() > .78
                and _gold_ratio(rgb, box) >= .35):
            result.append(name)
    return result


def _restock_full(rgb: np.ndarray) -> bool:
    red, blue, tofu = _stock_ratios(rgb)
    if red >= .64 and blue >= .85 and tofu >= .48:
        return True
    # 满货特效会短时遮住食材，三个进度条同时点满也算补满。
    # 但回到制作页后空竹筐本身也是金黄色，所以还要求每种食材至少看得到一部分，避免把空筐当成补满。
    return (
        all(_gold_ratio(rgb, bar) > .90 for bar in REFILL_BARS.values())
        and red >= .18 and blue >= .28 and tofu >= .12
    )


def _restock_stall_reason(panel: bool, lit: list[str], misses: Counter) -> str:
    """补货页一段时间没有进度时，说明卡在哪种状态。"""
    if not panel:
        return f"补货页 {RESTOCK_STALL:g} 秒没有完整显示，可能卡在切换页面"
    names = "、".join(REFILL_NAMES[name] for name in lit)
    if lit and all(misses[name] >= RESTOCK_MISSES for name in lit):
        return f"{names}连按 {RESTOCK_MISSES + 1} 次进度条都没动，游戏没有接收补货键"
    if not lit:
        return "补货页已没有缺货，游戏还没切回制作页"
    return f"{names}的补货 {RESTOCK_STALL:g} 秒没有进展"


_RETRY_ACTIONS = {
    "restock": "补货", "serve": "出餐", "combination": "制作组合餐", "parfait": "制作芭菲",
    "transfer": "转入冰淇淋", "discard": "清理制作区", "discard-stale": "清理过期餐盘",
    "discard-counter": "清理多余餐盘", "store": "放入小桌板", "cat": "喂猫猫", "grill": "补烤鲷鱼烧",
    "finish": "完成摆盘",
}


def _shift_event_text(step: str, detail: str = "") -> str | None:
    """把营业诊断步骤转成任务日志里给用户看的一句话。

    返回 None 的步骤（搅拌、单个配料等高频细节）只写进 progress.log，避免刷屏。
    """
    where = f"{detail} 的" if detail.startswith("位置") else ""
    if step.startswith(("stocked-", "stock-partial-")):
        seconds = float(step.rsplit("-", 1)[1].removesuffix("s"))
        # 游戏只在三样都补满后才自动切回制作页；满货特效会挡住库存，像素判断可能仍算未满。
        if step.startswith("stocked-") or detail == RESTOCK_AUTO_RETURN:
            return f"补货完成，用时 {seconds:.1f} 秒"
        return f"补货结束，部分食材未满，用时 {seconds:.1f} 秒"
    if step == "served-cat":
        return "给猫猫送芭菲，触发时停"
    if step == "served-pending":
        return f"出餐：{detail}"
    if step.startswith("served-counter-"):
        return f"出餐：{where}{step.removeprefix('served-counter-')}（取自小桌板）"
    if step == "served-parfait":
        return f"出餐：{where}标准芭菲"
    if step == "served-fish":
        return f"出餐：{where}鲷鱼烧"
    if step.startswith("served-"):
        return f"出餐：{where}{step.removeprefix('served-')}"
    if re.fullmatch(r"parfait-[\d.]+s", step):
        return f"标准芭菲做好了，用时 {float(step[8:-1]):.1f} 秒"
    if step.startswith("stored-"):
        return f"{step.removeprefix('stored-')}放到小桌板备用"
    if step.startswith("prepared-"):
        return f"{step.removeprefix('prepared-')}做好了"
    if step.startswith("recovered-"):
        return f"接回制作区里的{step.removeprefix('recovered-')}"
    if step.startswith("discarded-"):
        return "清理了一盘没人要的餐品"
    if step.startswith("retry-"):
        action = _RETRY_ACTIONS.get(step.removeprefix("retry-"), "操作")
        return f"{action}没有完成：{detail}，稍后重试" if detail else f"{action}没有完成，稍后重试"
    if step == "focus-customer":
        # detail 形如「位置 2，待出 1 项」
        slot, _, rest = detail.partition("，")
        return f"接待{slot} 的顾客" + (f"，还要出{rest.removeprefix('待出')}" if rest else "")
    return {
        "refill-repress": detail,
        "restock-auto": detail,
        "restock-manual": detail,
        "restock-probe": detail,
        "opening-stock-ready": "开局备货完成，开始接待顾客",
        "opening-stock-timeout": "开局备货时间到，开始接待顾客",
        "chef-assist-on": "刃接管了制作，这段时间只负责出餐",
        "chef-assist-off": "刃的接管结束，恢复制作",
        "grill-auto": detail,
        "hold-plate": detail,
        "key-unconfirmed": detail,
        "skip-combination": f"跳过做不出来的组合餐：{detail}",
        "unrecognized-combination": "有顾客点了认不出的组合餐，先处理其他订单",
        "abandoned-combination": f"{detail}已经没人点了，放弃这一盘",
        "recheck-parfait": detail,
        "refinish-plate": detail,
        "service-overlay": f"营业画面出现{detail}，暂停操作",
        "service-interrupted": "营业画面结束，等待结算结果",
        "service-resumed": detail,
        "success": "营业结算：经营成功",
        "failed": f"营业结算：挑战失败，{detail}" if detail else "营业结算：挑战失败",
        "unconfirmed-result": "营业画面结束，但没有识别到结算结果",
        "exit-prompt": "出现退出经营提示",
    }.get(step)


def enter_first_shift() -> None:
    from utils.admin import is_user_admin

    if not is_user_admin():
        raise PermissionError("星穹铁道以管理员身份运行，请用管理员权限运行源码，或手动点「开始营业」")

    import win32gui

    from module.automation import auto

    def guarded_click(snapshot, point, label, text="开始营业"):
        hwnd, (image, region, scale) = snapshot
        auto.screenshot, auto.screenshot_pos, auto.screenshot_scale_factor = image, region, scale
        (x, y), = auto._window_points(point)

        def verify():
            if win32gui.GetForegroundWindow() != hwnd:
                raise RuntimeError("游戏窗口不在前台，已停止操作")
            if win32gui.GetAncestor(win32gui.WindowFromPoint((x, y)), 2) != hwnd:
                raise GameObscured("开始营业按钮被其他窗口挡住，已停止操作", (x, y))

        if _send_checked(verify, "mouse_click", x, y) is False:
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


def _is_kitchen_epilogue(image: Image.Image) -> bool:
    return (
        "欢闹厨房" in _read_label(image, (.04, .254, .188, .287))
        and "和幻太子聊聊" in _read_label(image, (.04, .293, .152, .321))
    )


def _story_skip_point(image: Image.Image) -> tuple[float, float] | None:
    """在传入的游戏截图中用自动对话的 YOLO 模型定位跳过按钮。"""
    from module.automation import auto

    x, y, w, h = Crop.SKIP_BUTTON
    left, top = round(x * image.width), round(y * image.height)
    right, bottom = round((x + w) * image.width), round((y + h) * image.height)
    crop = cv2.cvtColor(np.asarray(image.crop((left, top, right, bottom)).convert("RGB")), cv2.COLOR_RGB2BGR)
    model_path, classes, wanted, input_size = auto._get_yolo_target_config(Img.SKIP_MODEL)
    session = auto._get_yolo_session(model_path)
    tensor, scale = auto._yolo_preprocess(crop, auto._resolve_yolo_input_size(session, input_size))
    prediction = session.run(None, {session.get_inputs()[0].name: tensor})[0][0]
    matches = auto._yolo_postprocess(prediction, scale, classes, wanted, Threshold.SKIP_YOLO)
    if matches:
        _, _, x1, y1, x2, y2 = matches[0]
        cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
        if 0 <= cx < right - left and 0 <= cy < bottom - top:
            return (left + float(cx)) / image.width, (top + float(cy)) / image.height
    return None


def _story_skip_confirm(image: Image.Image) -> bool:
    from tools.kitchen_flow import _dialog_template, _has_dialog_controls

    # 普通剧情帧显示对话控件；确认弹窗会把背景和这些控件一起模糊。
    # 先核对原生小助手的确认按钮，只在可能有弹窗时读取问题，避免每一帧都跑 OCR。
    button = _crop(image, (.58, .595, .64, .65)).convert("RGB").resize((115, 59), Image.Resampling.BILINEAR)
    pixels = cv2.cvtColor(np.asarray(button), cv2.COLOR_RGB2BGR)
    score = cv2.minMaxLoc(cv2.matchTemplate(pixels, _dialog_template(Img.CONFIRM), cv2.TM_CCOEFF_NORMED))[1]
    button_matches = score >= Threshold.CONFIRM_MATCH
    if not button_matches and _has_dialog_controls(image):
        return False
    question = _read_label(image, (.412, .463, .590, .509))
    if not all(word in question for word in ("是否", "跳过", "对话")):
        return False
    return button_matches or "确认" in _read_label(image, (.59, .60, .632, .643))


def _story_choice_or_continue(image: Image.Image):
    from tools.kitchen_flow import _dialog_template
    from utils.image_utils import ImageUtils

    for action, crop, templates, threshold in (
        ("choose-option", Crop.DIALOG_OPTIONS, (Img.SELECT, Img.MESSAGE, Img.EXIT), Threshold.DIALOG_OPTION_MATCH),
        ("continue", Crop.DIALOG_CONTINUE, (Img.CONTINUE,), Threshold.CONTINUE_MATCH),
    ):
        x, y, w, h = crop
        # 所有剧情模板都使用 1920×1080 的界面坐标。
        box = (
            round(x * image.width), round(y * image.height),
            round((x + w) * image.width), round((y + h) * image.height),
        )
        region = image.crop(box).resize((round(w * 1920), round(h * 1080)), Image.Resampling.BILINEAR)
        pixels = cv2.cvtColor(np.asarray(region.convert("RGB")), cv2.COLOR_RGB2BGR)
        for path in templates:
            template = _dialog_template(path)
            score, (left, top) = ImageUtils.scale_and_match_template(pixels, template)
            if score >= threshold:
                height, width = template.shape[:2]
                return action, (x + (left + width / 2) / 1920, y + (top + height / 2) / 1080)
    return None


def _story_subtitles(image: Image.Image) -> np.ndarray:
    return np.asarray(_crop(image, (.18, .80, .82, .93)).convert("L").resize((160, 30)), dtype=np.int16)


def advance_story(directory: Path, *, final_shift_cleared: bool = False, recover=None) -> bool:
    """逐帧推进剧情。终局尾声返回 True，进入活动或营业页面时将控制交回流程。

    剧情途中暂停或短暂失焦都留在这里处理，恢复后继续核对：终局尾声回到的是大世界，
    交回流程后不会再被识别成剧情，也就不会再核对尾声。recover 接收 GameNotForeground，
    等游戏回到前台后返回；不传时照旧抛出。暂停和失焦的时长不计入剧情时限。
    """
    from tools.kitchen_flow import _PageActionUnconfirmed, _PausedAction, _click, _current_page, _has_dialog_controls
    from utils.admin import is_user_admin

    if not is_user_admin():
        raise PermissionError("请以管理员身份运行源码以操作游戏")
    directory.mkdir(parents=True, exist_ok=True)
    from tools.kitchen_flow import _wait_out_pause, paused_seconds

    started = last_dialog = time.monotonic()
    last_action = None
    last_text = ignored_skip_text = None
    last_sent = 0.0
    attempts = sequence = 0
    pause_mark = paused_seconds()
    lost = 0.0

    def wait_for_focus(error):
        nonlocal lost, last_dialog
        if recover is None:
            raise error
        lost_at = time.monotonic()
        recover(error)
        lost += time.monotonic() - lost_at
        last_dialog = time.monotonic()

    # 暂停和失焦的时长不计入剧情的总时限和「多久没有可用操作」的等待。
    while time.monotonic() - started - lost - (paused_seconds() - pause_mark) < 180:
        if _wait_out_pause():
            last_dialog = time.monotonic()
            continue
        try:
            snapshot = capture_game()
        except GameNotForeground as error:
            wait_for_focus(error)
            continue
        image = snapshot[1][0]
        if _story_skip_confirm(image):
            step = "confirm-skip", (.611, .622)
            ignored_skip_text = None
        elif (skip := _story_skip_point(image)) is not None:
            step = "skip", skip
            ignored = last_action == "skip" and attempts >= 2 and time.monotonic() - last_sent >= .65
            if ignored or ignored_skip_text is not None:
                if _has_dialog_controls(image):
                    text = _story_subtitles(image)
                    if ignored or np.abs(text - ignored_skip_text).mean() < 3:
                        step = _story_choice_or_continue(image) or step
                    ignored_skip_text = text if step[0] != "skip" else None
        elif _is_progress_popup(image):
            step = "close-progress", (.5, .89)
        elif _has_dialog_controls(image):
            step = _story_choice_or_continue(image)
            if step is None:
                # 正在播放文字，还没有可选项或下一句箭头。
                if time.monotonic() - last_dialog > 25:
                    _save_sample(image, directory / "stalled-story.jpg")
                    raise RuntimeError("剧情对话持续 25 秒未出现可用操作，已保存截图")
                time.sleep(.12)
                continue
        else:
            if final_shift_cleared and _is_kitchen_epilogue(image):
                _save_sample(image, directory / "after-story.jpg")
                return True
            page = _current_page(image)
            kitchen_page = page.name != "未识别画面" and page.action != "story"
            if kitchen_page or "友人来访" in _read_label(image, (.556, .445, .729, .527)):
                _save_sample(image, directory / "after-story.jpg")
                return False
            if time.monotonic() - last_dialog > 25:
                _save_sample(image, directory / "unknown-after-story.jpg")
                raise RuntimeError("剧情转场后仍未识别到活动或教学页面，已保存截图")
            time.sleep(.15)
            continue

        action, point = step
        now = last_dialog = time.monotonic()
        # 对话选项和下一句可以连续出现。比较字幕区，避免反复点同一段停滞的文字。
        text = None
        if action in ("choose-option", "continue"):
            text = _story_subtitles(image)
        same_text = text is None or (last_text is not None and np.abs(text - last_text).mean() < 3)
        repeated = last_action == action and same_text
        if repeated and (now - last_sent < .65 or attempts >= 3):
            if attempts >= 3 and now - last_sent >= 5:
                _save_sample(image, directory / "stalled-story.jpg")
                raise RuntimeError(f"剧情操作 {action} 已尝试三次，画面仍未变化，已保存截图")
            time.sleep(.10)
            continue
        try:
            _click(snapshot, point)
        except _PausedAction:
            last_dialog = time.monotonic()
            continue
        except GameNotForeground as error:
            wait_for_focus(error)
            continue
        except _PageActionUnconfirmed:
            # 点击没送达：留在剧情里下一帧重试。交回流程的话，大世界尾声不会再被识别成剧情。
            time.sleep(.15)
            continue
        attempts = attempts + 1 if repeated else 1
        last_action, last_text, last_sent = action, text, now
        sequence += 1
        with (directory / "story.log").open("a", encoding="utf-8") as progress:
            progress.write(f"{sequence} {action} {point[0]:.3f},{point[1]:.3f}\n")
        time.sleep(.15)
    _save_sample(image, directory / "stalled-story.jpg")
    raise RuntimeError("剧情推进达到时限，已保存截图")


class ShiftEnded(Exception):
    pass


class ShiftInterrupted(RuntimeError):
    pass


class StepUnconfirmed(RuntimeError):
    pass


class StepPaused(StepUnconfirmed):
    """暂停打断了这一步：恢复后重新识别画面，不算失败，也不占用重试次数。"""


@dataclass
class _DiscardRetries:
    attempts: int = 0
    next_try: float = 0.0
    contents: tuple[float, float, float] | None = None
    changed_since: float | None = None

    def due(self, contents, now):
        # 星光会改变少量像素。配料持续变化才把它当作另一盘，重新给清理机会。
        if self.contents is not None and any(abs(a - b) > .065 for a, b in zip(contents, self.contents)):
            if self.changed_since is None:
                self.changed_since = now
            if now - self.changed_since < .5:
                return False
            self.attempts = 0
            self.next_try = 0.0
            self.contents = None
        self.changed_since = None
        return now >= self.next_try

    def failed(self, contents, now):
        # 同一盘先快速重试，再给瞬时遮挡两次恢复机会，然后等盘面发生变化。
        self.next_try = now + (2, 8, 20, float("inf"))[self.attempts]
        self.attempts += 1
        self.contents = contents
        self.changed_since = None


def _counter_fruit(hsv, x: int, y: int) -> bool:
    # 草莓和蓝莓必须各自在这只蓝盘里。浅蓝盘底和旁边盘子的果肉都不计入。
    red_hue, red_saturation, red_value = hsv[max(0, y - 34):y + 20, max(0, x - 57):max(0, x - 8)].transpose(2, 0, 1)
    blue_hue, blue_saturation, blue_value = hsv[max(0, y - 31):y + 17, x + 16:x + 60].transpose(2, 0, 1)
    strawberry = ((red_hue < 10) | (red_hue > 169)) & (red_saturation > 145) & (red_value > 100)
    blueberry = (blue_hue > 93) & (blue_hue < 132) & (blue_saturation > 118) & (blue_value < 190)
    return bool(strawberry.size and blueberry.size and strawberry.mean() > .27 and blueberry.mean() > .10)


def _counter_parfaits(rgb: np.ndarray) -> tuple[tuple[float, float], ...]:
    left, top, right, bottom = SERVING_COUNTER
    hsv = cv2.cvtColor(rgb[top:bottom, left:right], cv2.COLOR_RGB2HSV)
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
        center_y = round(y + .6 * height)
        if red.mean() > .18 and scoop.mean() > .12 and _counter_fruit(hsv, x, center_y):
            point = ((left + x) / REFERENCE_WIDTH, (top + center_y) / REFERENCE_HEIGHT)
            if not any(abs(point[0] - other[0]) < .045 for other in result):
                result.append(point)
    return tuple(sorted(result))


def _counter_position(x: float) -> int:
    return min(range(len(COUNTER_DROPS)), key=lambda index: abs(COUNTER_DROPS[index][0] - x))


def _counter_plan(has_combinations: bool) -> tuple[tuple[Recipe, tuple[float, float]], ...]:
    left, middle, right = COUNTER_DROPS
    if has_combinations:
        return ((PARFAIT, left), (TRIPLE_FISH, right), (PARFAIT, middle))
    return tuple((PARFAIT, point) for point in COUNTER_DROPS)


def _counter_stack_fallback(rgb: np.ndarray, plate: Order) -> Recipe:
    x, y = round(plate.x * REFERENCE_WIDTH), round(plate.y * REFERENCE_HEIGHT)
    hsv = cv2.cvtColor(rgb[y - 108:y + 12, x - 48:x + 44], cv2.COLOR_RGB2HSV)
    hue, saturation, value = hsv.transpose(2, 0, 1)
    amber = (hue >= 16) & (hue <= 35) & (saturation >= 105) & (value >= 158)
    if (
        min(amber[48:73, 7:37].mean(), amber[48:73, 59:88].mean()) > .63
        and amber[89:, 33:64].mean() > .42
        and max(amber[98:119, 4:22].mean(), amber[98:119, 73:92].mean()) < .15
    ):
        return TRIPLE_TOFU
    cube_top = (hue >= 13) & (hue <= 35) & (saturation >= 113) & (value >= 192)
    eye = (hue <= 17) & (saturation > 130) & (value <= 202)
    # 狂热滤镜会把豆腐下半截染成橙色。仍需看到上沿与豆腐脸上分开的两只眼睛。
    if not (
        cube_top[94:102, 30:66].mean() > .70
        and min(eye[103:115, 30:43].mean(), eye[103:115, 52:65].mean()) > .13
        and eye[103:115, 44:52].mean() < .10
    ):
        return UNKNOWN_PLATE
    pink = ((hue < 20) | (hue > 166)) & (saturation >= 20) & (saturation < 147) & (value >= 130)
    if pink[56:84, 26:70].mean() > .82:
        return TOFU, SCOOP
    tofu = (hue >= 17) & (hue <= 35) & (saturation >= 100) & (value >= 155)
    fish = (hue >= 4) & (hue <= 17) & (saturation >= 125) & (value >= 130)
    if (
        tofu[4:32, 28:68].mean() > .72
        and min(fish[43:79, 2:28].mean(), fish[43:79, 68:90].mean()) > .45
    ):
        return TOFU, FISH, TOFU
    return UNKNOWN_PLATE


def _counter_stock(image: Image.Image, third: bool, *, rgb=None) -> tuple[Order, ...]:
    rgb = _rgb(image) if rgb is None else rgb
    parfaits = tuple(Order(x, y) for x, y in _counter_parfaits(rgb))
    if not third:
        return parfaits
    left, top, right, bottom = SERVING_COUNTER
    top -= 36  # 三鱼组合的上排高出桌板。
    hsv = cv2.cvtColor(rgb[top:bottom, left:right], cv2.COLOR_RGB2HSV)
    other = _stacked_plates(hsv, (left, top), order_icon=False)
    result = []
    for x, _ in COUNTER_DROPS:
        known = next((plate for plate in parfaits if abs(plate.x - x) < .055), None)
        if known is None:
            candidates = [plate for plate in other if abs(plate.x - x) < .055 and .59 <= plate.y <= .70]
            known = min(candidates, key=lambda plate: abs(plate.x - x), default=None)
        if known is not None:
            if known.recipe == UNKNOWN_PLATE or (isinstance(known.recipe, tuple) and known.recipe != TRIPLE_FISH):
                precise = _counter_stack_fallback(rgb, known)
                if precise != UNKNOWN_PLATE:
                    known = Order(known.x, known.y, precise)
            result.append(known)
    return tuple(result)


def _prep_stack_recipe(image: PixelFrame, *, partial: bool = False) -> Recipe | None:
    hsv = cv2.cvtColor(_rgb(image)[490:655, 564:756], cv2.COLOR_RGB2HSV)
    return next(
        (plate.recipe for plate in _stacked_plates(hsv, (564, 490), order_icon=False, partial=partial)
         if abs(plate.x - PREP_PLATE[0]) < .05 and .76 <= plate.y <= .92),
        None,
    )


def _parfait_fruit(rgb: np.ndarray) -> tuple[bool, bool]:
    hsv = cv2.cvtColor(rgb[562:629, 597:729], cv2.COLOR_RGB2HSV)
    hue, saturation, value = hsv[:, :48].transpose(2, 0, 1)
    red = ((hue < 12) | (hue > 167)) & (saturation > 140) & (value > 130)
    hue, saturation, value = hsv[4:43, 90:].transpose(2, 0, 1)
    blue = (hue >= 95) & (hue <= 132) & (saturation > 95) & (value < 225)
    return bool(red.mean() > .30), bool(blue.mean() > .18)


def _parfait_full_fruit(rgb: np.ndarray) -> tuple[bool, bool]:
    # 水果从盘后往前摆。每种水果放足时，最后一份会填到盘子前沿。
    red = cv2.cvtColor(rgb[623:638, 635:663], cv2.COLOR_RGB2HSV)
    h, s, v = red.transpose(2, 0, 1)
    strawberry = ((h < 14) | (h > 165)) & (s > 130) & (v > 92)
    blue = cv2.cvtColor(rgb[629:638, 675:688], cv2.COLOR_RGB2HSV)
    h, s, v = blue.transpose(2, 0, 1)
    blueberry = (h >= 96) & (h <= 132) & (s >= 96) & (v < 225)
    return bool(strawberry.mean() > .38), bool(blueberry.mean() > .14)


def _parfait_has_badge(rgb: np.ndarray) -> bool:
    # 空格生效后，冰淇淋上方会出现带深色描边的浅色标牌。飞向盘子的标牌还不能出餐。
    patch = rgb[530:559, 667:706]
    h, s, v = cv2.cvtColor(patch, cv2.COLOR_RGB2HSV).transpose(2, 0, 1)
    cream = (h < 31) & (s < 104) & (v > 187)
    if cream.mean() > .21 and (v < 137).mean() > .07:
        return True
    # 首关备餐教学的青色高亮会给白巧牌染色，轮廓和牌上的图案仍然可见。
    gray = cv2.cvtColor(patch, cv2.COLOR_RGB2GRAY).astype(np.int16)
    return bool((np.abs(np.diff(gray, axis=1)) > 15).mean() > .28
                and (np.abs(np.diff(gray, axis=0)) > 15).mean() > .30)


def _finished_prep_recipe(image: PixelFrame) -> Recipe | None:
    rgb = _rgb(image)
    if not _tofu_plate_state(rgb)[0]:
        return None
    hsv = cv2.cvtColor(rgb[478:635, 590:736], cv2.COLOR_RGB2HSV)
    hue, saturation, value = hsv.transpose(2, 0, 1)
    tofu = (hue >= 17) & (hue <= 35) & (saturation >= 100) & (value >= 160)
    fish = (hue >= 4) & (hue <= 17) & (saturation >= 125) & (value >= 130)
    # 上下各有一块豆腐，鲷鱼烧在中间向蓝盘两侧伸出。
    if (
        tofu[:32, 51:98].mean() > .70 and tofu[106:142, 51:98].mean() > .26
        and fish[56:93, 19:47].mean() > .53 and fish[56:91, 100:120].mean() > .50
    ):
        return TOFU, FISH, TOFU
    hsv = hsv[46:]
    hue, saturation, value = hsv.transpose(2, 0, 1)
    amber = (hue >= 6) & (hue <= 35) & (saturation >= 100) & (value >= 130)
    # 豆豆豆的两块上层豆腐并排，第三块在下层中间。夹鲷鱼烧的长条堆叠不会命中这三格。
    if all(part.mean() > .60 for part in (amber[10:53, 27:64], amber[10:53, 86:123], amber[70:101, 59:89])):
        return TRIPLE_TOFU
    if _pink_area(rgb, PARFAIT_PLATE) >= .20 and all(_parfait_fruit(rgb)):
        return PARFAIT
    stacked = _prep_stack_recipe(rgb)
    return None if stacked == UNKNOWN_PLATE else stacked


def _assisted_prep_recipe(image: Image.Image, rgb: np.ndarray) -> Recipe | None:
    # 接管提示盖住上半盘。用提示下方仍可见的草莓、蓝莓和中央冰淇淋确认芭菲。
    hsv = cv2.cvtColor(rgb[575:626, 595:729], cv2.COLOR_RGB2HSV)
    hue, saturation, value = hsv.transpose(2, 0, 1)
    strawberry = ((hue < 15) | (hue > 167)) & (saturation > 115) & (value > 72)
    blueberry = (hue >= 95) & (hue <= 132) & (saturation > 95) & (value < 225)
    scoop = ((hue < 20) | (hue > 166)) & (saturation >= 20) & (saturation < 147) & (value >= 130)
    if (
        strawberry[:, :50].mean() > .40 and blueberry[:40, 92:].mean() > .35
        and scoop[1:43, 35:87].mean() > .65
    ):
        return PARFAIT
    return _finished_prep_recipe(rgb)


def _surplus_counter_plate(stored, orders, ready) -> Order | None:
    if len(stored) != len(COUNTER_DROPS):
        return None
    wanted = Counter(order.recipe for order in orders if _is_plated(order.recipe))
    portions = Counter(plate.recipe for plate in stored)
    if ready is not None:
        portions[ready] += 1
    if all(portions[recipe] >= count for recipe, count in wanted.items()):
        return None
    candidates = [
        plate for plate in stored
        if plate.recipe != UNKNOWN_PLATE and portions[plate.recipe] > wanted[plate.recipe]
    ]
    return min(candidates, key=lambda plate: wanted[plate.recipe], default=None)


def _stale_counter_plate(stored, orders, plan, seen, now, *, needs_space: bool) -> Order | None:
    """找出该丢掉的桌板餐品，避免某一格被永久占住。

    - 认不出的餐品：桌板三格全满、又有餐品要放时，连续 4 秒仍认不出就丢。
      实机：刃接手时在左格留下程序认不出的组合，三格占满后一直卡在那里。
    - 认得出但没人点、也不是这一格预定备货的餐品（如刃留下的球球球）：放了 15 秒以上就丢，把位置让给备货。
    seen 记录每一格当前餐品第一次出现的时间；识别结果一变就重新计时，狂热滤镜下的短暂误判不会触发丢弃。
    """
    full = len(stored) == len(COUNTER_DROPS)
    wanted = {order.recipe for order in orders}
    planned = {_counter_position(point[0]): recipe for recipe, point in plan}
    for plate in stored:
        position = _counter_position(plate.x)
        recipe, since = seen.get(position, (plate.recipe, now))
        if recipe != plate.recipe:
            continue
        age = now - since
        if plate.recipe == UNKNOWN_PLATE:
            if full and needs_space and age >= 4:
                return plate
        elif plate.recipe not in wanted and plate.recipe != planned.get(position) and age >= 15:
            return plate
    return None


def _has_prep_ingredients(image: PixelFrame) -> bool:
    rgb = _rgb(image)
    hsv = cv2.cvtColor(rgb[518:633, 600:725], cv2.COLOR_RGB2HSV)
    hue, saturation, value = hsv.transpose(2, 0, 1)
    warm = (hue < 37) & (saturation > 102) & (value > 120)
    return bool(warm.mean() > .04 or _pink_area(rgb, PARFAIT_PLATE) >= .20)


def _prep_ratios(image: PixelFrame) -> tuple[float, float, float]:
    hsv = cv2.cvtColor(_rgb(image)[474:639, 587:744], cv2.COLOR_RGB2HSV)
    tofu = cv2.inRange(hsv, (18, 115, 170), (35, 255, 255))
    fish = cv2.inRange(hsv, (4, 145, 150), (15, 255, 255))
    hue, saturation, value = hsv.transpose(2, 0, 1)
    pink = ((hue < 18) | (hue > 165)) & (saturation > 30) & (saturation < 127) & (value > 193)
    return float(tofu.mean() / 255), float(fish.mean() / 255), float(pink.mean())


def _discard_target(image: Image.Image) -> tuple[float, float] | None:
    rgb = _rgb(image).astype(np.int16)
    for x in (1151, 132):
        red, green, blue = rgb[555:640, x - 43:x + 43].transpose(2, 0, 1)
        white = (red > 219) & (green > 208) & (blue > 175) & (red - blue < 73)
        background = (red - green > 34) & (red - blue > 24) & (green < 130) & (red < 220)
        if .23 < white.mean() < .42 and white[25:35].mean() > .51 and background.mean() > .48:
            return x / REFERENCE_WIDTH, 597 / REFERENCE_HEIGHT
    return None


def _stock_ratios(image: PixelFrame) -> tuple[float, float, float]:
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
    # 教学时限不含暂停时长：首次填烤盘的按键卡点暂停再久，恢复后也接着做。
    deadline = _work_clock() + 15
    filled = False
    while _work_clock() < deadline:
        if win32gui.GetForegroundWindow() != hwnd:
            raise GameNotForeground("鲷鱼烧教学期间游戏窗口不在前台")
        if inspect_frame(image).serving and TIMER_TEXT.fullmatch(_read_label(image, TIMER_LABEL)):
            return
        if not filled and "烤盘" in _read_label(image, (.32, .60, .55, .68)):
            def foreground():
                if win32gui.GetForegroundWindow() != hwnd:
                    raise GameNotForeground("鲷鱼烧教学期间游戏窗口不在前台")

            filled = _send_checked(foreground, "press_key", "q", wait_time=.08) is not False
        prompt = _read_label(image, (.40, .52, .64, .61))
        states = grill_states(image)
        if "ready" in states and ("趁热" in prompt or "熟了" in prompt or ("起来" in prompt and "尝" in prompt)):
            slot = states.index("ready")
            auto.screenshot, auto.screenshot_pos, auto.screenshot_scale_factor = image, region, scale
            start = (GRILL_CENTERS[slot] / REFERENCE_WIDTH, .611)
            end = (.36, .445)
            points = auto._window_points(start, end)

            def unobscured():
                if win32gui.GetForegroundWindow() != hwnd:
                    raise GameNotForeground("鲷鱼烧教学期间游戏窗口不在前台")
                for point in points:
                    if win32gui.GetAncestor(win32gui.WindowFromPoint(point), 2) != hwnd:
                        raise GameObscured("鲷鱼烧教学被窗口遮挡", point)

            if not _send_checked(unobscured, "mouse_drag", *points[0], *points[1], .27):
                # 后台操作时鼠标投递可能被干扰而未完成，这是可恢复的：交回流程重新截图，在现有次数内重试。
                from tools.kitchen_flow import _PageActionUnconfirmed

                raise _PageActionUnconfirmed("鲷鱼烧教学拖拽未发送")
            # 拖拽发出不等于游戏收下：等烤位不再是熟鱼、教学提示翻页或进入营业，才算完成。
            # 未确认时交回流程有限重试，不能直接当成教学已完成。
            confirm_until = time.monotonic() + 2
            while time.monotonic() < confirm_until:
                time.sleep(.2)
                other, (image, region, scale) = capture_game()
                if other != hwnd:
                    raise RuntimeError("游戏窗口已变化，已停止输入")
                if (
                    (inspect_frame(image).serving and TIMER_TEXT.fullmatch(_read_label(image, TIMER_LABEL)))
                    or grill_states(image)[slot] != "ready"
                    or _read_label(image, (.40, .52, .64, .61)) != prompt
                ):
                    return
            from tools.kitchen_flow import _PageActionUnconfirmed

            raise _PageActionUnconfirmed("鲷鱼烧教学的出餐没有被游戏确认")
        time.sleep(.25)
        other, (image, region, scale) = capture_game()
        if other != hwnd:
            raise RuntimeError("游戏窗口已变化，已停止输入")
    raise RuntimeError("等待鲷鱼烧教学完成超时")


def run_shift(
    directory: Path, single_order: bool, second: bool = False, *, target: int | None = None, third: bool = False,
    detect_stations: bool = False, fish_maxed: bool = False, echo: Callable[[str], None] | None = None,
    auto_restock: bool = False, learned: dict | None = None,
) -> bool:
    """在 Windows 游戏前台完成已识别关卡的备货、制作和出餐。

    echo 接收给用户看的营业进度（补货、出餐、等待原因、结算），默认直接打印；
    逐帧诊断细节只写 progress.log。
    auto_restock 为真时（店铺显示草莓和蓝莓、油豆腐都已满级，或之前的营业已确认）不主动按 R 补货；
    本班判断出的结果写回 learned["auto_restock"]，供下一班沿用。
    """
    import win32gui

    from module.automation import auto
    from tools.kitchen_flow import _wait_out_pause, paused_seconds
    from utils.admin import is_user_admin
    from utils.pause import pause_ctl
    if second or detect_stations:
        from tools.kitchen_fish import GRILL_CENTERS, fish_orders, grill_states

    if not is_user_admin():
        raise PermissionError("请以管理员身份运行源码以操作游戏")
    directory.mkdir(parents=True, exist_ok=True)
    handled_intro = False
    service_seen = False
    deadline = time.monotonic() + 20
    while True:
        snapshot = capture_game()
        hwnd, (image, _, _) = snapshot
        if "友人来访" in _read_label(image, FRIEND_INTRO_TITLE):
            service_seen = False
            if second and target in (None, 1200) and not handled_intro:
                finish_fish_intro(snapshot)
                handled_intro = True
                deadline = time.monotonic() + 20
            elif detect_stations:
                raise ShiftInterrupted("接管前检测到友人来访教学")
        elif (is_open_kitchen(image) if detect_stations else inspect_frame(image).serving):
            if not detect_stations or service_seen:
                if detect_stations and is_kitchen_exit_prompt(image):
                    _save_sample(image, directory / "opening-exit-prompt.jpg")
                    raise ShiftInterrupted("接管前检测到退出经营提示")
                break
            service_seen = True
        else:
            service_seen = False
        if time.monotonic() >= deadline:
            raise RuntimeError("未检测到营业倒计时")
        time.sleep(.2)
    initial_rgb = _rgb(image)
    wide_order = not _in_service(initial_rgb) and _has_wide_order(initial_rgb)
    if detect_stations:
        second, combined = _kitchen_stations(image)
        second = second or wide_order
        third = third or combined or wide_order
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
    echo = echo or (lambda message: print(message, flush=True))
    last_said = 0.0
    wait_reason = None
    wait_since = wait_seen = wait_said = 0.0

    def say(message):
        """写到任务日志（图形界面读取的 stdout）。带上营业秒数，方便对照 progress.log。"""
        nonlocal last_said
        last_said = time.monotonic()
        echo(f"[营业 {last_said - started:.1f}s] {message}")

    def note_wait(reason):
        """主循环本轮没有操作时调用：同一原因持续 1.5 秒才说一次，之后每 8 秒提醒一次。"""
        nonlocal wait_reason, wait_since, wait_seen, wait_said
        now = time.monotonic()
        if reason != wait_reason or now - wait_seen > .6:
            wait_reason, wait_since, wait_said = reason, now, 0.0
        wait_seen = now
        if now - wait_since >= 1.5 and now - max(last_said, wait_said) >= (8 if wait_said else 1.5):
            wait_said = now
            say(f"等待：{reason}")

    def log_progress(step, detail=""):
        elapsed = time.monotonic() - started
        with progress_lock:
            with (directory / "progress.log").open("a", encoding="utf-8") as progress:
                progress.write(f"{elapsed:.2f}s {step} {detail}\n".rstrip() + "\n")
        text = _shift_event_text(step, detail)
        if text:
            say(text)

    def record(step, image, detail=""):
        nonlocal sequence
        sequence += 1
        _save_sample(image, directory / f"{sequence:03d}-{step}.jpg")
        log_progress(step, detail)

    latest_snapshot = None
    latest_rgb = None
    latest_capture_at = 0.0
    latest_supply_orders = ()
    next_service_frame = None
    orders_image = orders_stations = None
    orders_read = ()
    assist_glyphs = None
    assist_hold_until = 0.0

    def refresh():
        nonlocal cooking_assisted, latest_snapshot, latest_rgb, latest_capture_at, assist_glyphs, assist_hold_until
        nonlocal latest_supply_orders
        recover_until = time.monotonic() + 3
        first_missing = None
        overlay_since = None
        while True:
            other, frame = capture_game()
            captured_at = time.monotonic()
            if other != hwnd:
                raise RuntimeError("游戏窗口已变化，已停止输入")
            rgb = _rgb(frame[0])
            overlay = _service_overlay(rgb)
            if overlay:
                overlay_since = captured_at if overlay_since is None else overlay_since
                mixer_stop.set()
                if captured_at - overlay_since >= .55 or captured_at >= recover_until:
                    record("service-overlay", frame[0], overlay)
                    raise ShiftInterrupted(f"操作区出现{overlay}，返回活动页面识别")
            else:
                overlay_since = None
            if not overlay and (
                _in_service(rgb) or wide_order and (_has_wide_order(rgb) or _is_assisted_cooking(frame[0], rgb))
            ):
                if first_missing is not None:
                    log_progress("service-resumed", "营业画面恢复")
                latest_snapshot, latest_rgb, latest_capture_at = frame, rgb, captured_at
                glyphs = _assist_banner_mask(rgb)
                if assist_glyphs is not None and (glyphs != assist_glyphs).mean() < .10:
                    assist_hold_until = captured_at + 1.35
                elif _is_assisted_cooking(frame[0], rgb):
                    assist_glyphs = glyphs
                    assist_hold_until = captured_at + 1.35
                assisted = captured_at < assist_hold_until
                if assisted != cooking_assisted:
                    cooking_assisted = assisted
                    log_progress("chef-assist-on" if assisted else "chef-assist-off")
                latest_supply_orders = _wide_supply_orders(cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)) if wide_order else ()
                if cooking_assisted or latest_supply_orders:
                    if mixer_thread and mixer_thread.is_alive():
                        mixer_stop.set()
                        mixer_thread.join()
                elif not mixer_suspended:
                    update_mixer(frame[0], rgb)
                return frame
            if first_missing is None:
                first_missing = frame[0]
                mixer_stop.set()
            if time.monotonic() >= recover_until:
                record("service-interrupted", first_missing)
                raise ShiftEnded
            time.sleep(.15)

    def read_orders(image):
        nonlocal orders_image, orders_stations, orders_read
        stations = (second, third)
        if image is orders_image and stations == orders_stations:
            return orders_read
        rgb = latest_rgb if latest_snapshot is not None and image is latest_snapshot[0] else _rgb(image)
        hsv = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)
        if wide_order:
            trays = latest_supply_orders if latest_snapshot is not None and image is latest_snapshot[0] else _wide_supply_orders(hsv)
            if trays or not _has_wide_order(rgb):
                orders_image, orders_stations, orders_read = image, stations, trays
                return trays
        orders = _recognize_parfaits(hsv) + _recognize_tofu(hsv)
        if second:
            orders += tuple(Order(x, y, "鲷鱼烧") for x, y in fish_orders(image, hsv=hsv))
        if third:
            parfaits = tuple(order for order in orders if order.recipe == PARFAIT)
            stacked = tuple(
                plate for plate in _recognize_stacked_plates(hsv)
                if not any(abs(plate.x - order.x) < .04 and abs(plate.y - order.y) < .035 for order in parfaits)
            )
            orders = tuple(
                order for order in orders
                if not any(abs(order.x - plate.x) < .05 and -.115 <= order.y - plate.y <= .025 for plate in stacked)
            ) + stacked
        if wide_order:
            orders = _wide_order_customer(orders)
        orders_image, orders_stations, orders_read = image, stations, orders
        return orders

    def foreground():
        if win32gui.GetForegroundWindow() != hwnd:
            raise GameNotForeground("游戏窗口不在前台，已停止操作")

    def keys(*names, duration=.05, interval=.04, grill_fill=True, independent=False):
        if cooking_assisted:
            raise StepUnconfirmed("刃已接管制作")
        if latest_supply_orders and any(name != "r" for name in names):
            raise StepUnconfirmed("当前需要交付整件食材或设备")
        for index, name in enumerate(names):
            if index:
                time.sleep(interval)
            # 先过暂停卡点再核对前台：暂停期间用户可能切走窗口，恢复后要重新确认。
            if _send_checked(foreground, "press_key", name, wait_time=duration) is False:
                if independent:
                    log_progress("key-unconfirmed", f"按键 {name} 未发送")
                    continue
                raise StepUnconfirmed(f"按键 {name} 未发送")
            if name == "q" and grill_fill:
                log_progress("grill-fill")

    def wait_for(check, error, seconds=2, *, during_wait=None, production=True):
        # 等待期间 during_wait 可能发送按键并停在暂停卡点，暂停时长不计入确认时限。
        deadline = _work_clock() + seconds
        while True:
            frame = refresh()[0]
            if production and cooking_assisted:
                raise StepUnconfirmed("刃已接管制作")
            if production and latest_supply_orders:
                raise StepUnconfirmed("当前需要交付整件食材或设备")
            confirmed = check(frame)
            if not confirmed and _work_clock() >= deadline:
                raise StepUnconfirmed(error)
            if during_wait is not None:
                during_wait(frame)
            if confirmed:
                return frame
            time.sleep(.03 if cooking_assisted and not production else .07)

    def wait_for_pixels(check, error, seconds=2):
        return wait_for(lambda _: check(latest_rgb), error, seconds)

    def restock(image, *, rounds=4):
        """进补货页，逐格按下缺货食材，等游戏补满后自动切回制作页。

        实机规律（第 1 话 shift-01 的截图核对过）：
        - 按一次补货键只补一格：进度条涨一段后停住，按钮仍亮着，要再按才会继续涨，
          一般两三下才满。以前只认「按下后进度条涨过」，涨完一格就再也不按，干等到整段超时。
        - 补货开始后游戏会锁在补货页，按 R 无效；全部补满后才自动切回「制作」。
          所以补货中途绝不按 R：以前按不动就每圈再按，正赶上游戏自动切回时又被切进补货页，
          来回切换，制作时按的 3/4 也会变成补货键。
        - 3、4、E 同时按下时，游戏同一帧只认 3 和 4 中的一个，所以逐个按，并给每个键留出单独的帧。
        - 补货区下沿的白色虚线消失时可能正在切页，这时不按 3/4/E，免得被当成制作按键。

        何时结束等待：
        - 游戏自动切回制作页：正常结束。
        - 进度条在涨：继续等，整体最多 RESTOCK_LIMIT 秒兜底。
        - 某一格涨完并停住、按钮仍亮：立刻补按下一格。
        - 按下 0.5 秒进度条没动：游戏没收到这次按键，补按；同一键连续 RESTOCK_MISSES 次没反应就不再按。
        - 补货页没有缺货、进度条也停了：按一次 R 离开；R 按了没切回，说明游戏仍锁着补货页，
          短时间内不再按 R，交回调度。
        - 连续 RESTOCK_STALL 秒没有任何进度（切页卡住、按键全没反应）：交回调度先处理订单。
        rounds 保留给调用方，补货是否完成以游戏自动切回为准。
        """
        import pyautogui

        refill_started = time.monotonic()
        nonlocal restock_switch_failures, restock_leave_refused_at
        if not _is_restock_mode(latest_rgb):
            keys("r")
            try:
                image = wait_for_pixels(_is_restock_mode, "没有切换到补货模式", 1)
            except StepUnconfirmed:
                # 草莓和蓝莓、油豆腐升满级后，补货由游戏自动完成，按 R 不会再进入补货页。
                # 连续两次按 R 都进不去，就改为自动补货模式，免得每次白等 1 秒。
                # 不能只改 retry_after：attempt 捕获异常后会把它覆盖成几百毫秒后重试。
                restock_switch_failures += 1
                if restock_switch_failures >= 2 and not auto_restock:
                    set_auto_restock(True, "连续两次按 R 都没有进入补货页，视为游戏自动补货，不再主动按 R")
                raise
            restock_switch_failures = 0
            if auto_restock:
                # 试探时按 R 进了补货页：这一项还需要手动补，恢复手动补货。
                set_auto_restock(False, "按 R 进入了补货页，说明仍需手动补货，恢复手动补货")
        entered = time.monotonic()
        hard_deadline = entered + RESTOCK_LIMIT
        progress_at = entered
        anchors = {}
        last_rise = {}
        pressed_at = {}
        misses = Counter()
        announced = False
        left_by_key = False
        idle_since = None
        while _is_restock_mode(latest_rgb):
            now = time.monotonic()
            if cooking_assisted or latest_supply_orders:
                raise StepUnconfirmed("当前需要出餐，已暂停补货")
            for name, bar in REFILL_BARS.items():
                level = _gold_ratio(latest_rgb, bar)
                anchor = anchors.get(name)
                # 和上次确认上涨时的高度比，动画慢、每帧只涨一点也能累计出来。
                if anchor is not None and level > anchor + .02:
                    last_rise[name] = progress_at = now
                    misses[name] = 0
                    anchors[name] = level
                elif anchor is None or level < anchor - .15:
                    anchors[name] = level
            panel = _restock_panel_visible(latest_rgb)
            lit = _restock_lit_buttons(latest_rgb) if panel else []
            if lit and not announced:
                announced = True
                say("补货：" + "、".join(REFILL_NAMES[name] for name in lit) + " 不足，开始补货")
            due = []
            for name in lit:
                if name not in pressed_at:
                    due.append(name)
                    continue
                since_press = now - pressed_at[name]
                rose = last_rise.get(name, -1.) >= pressed_at[name]
                if rose and now - last_rise[name] >= .3 and since_press >= .45:
                    # 这一格已经补完、进度条停住了，按钮还亮着：补下一格。
                    due.append(name)
                elif not rose and since_press >= .5 and misses[name] < RESTOCK_MISSES:
                    # 按下 0.5 秒进度条没动：游戏没收到这次按键。
                    misses[name] += 1
                    due.append(name)
                    log_progress("refill-repress", f"{REFILL_NAMES[name]}按下后进度条没动，补按（第 {misses[name]} 次）")
            if due:
                idle_since = None
                log_progress("refill-press", "、".join(
                    f"{REFILL_NAMES[name]} {anchors.get(name, 0):.2f}" for name in due
                ))
                for index, name in enumerate(due):
                    pause_ctl.check_stop()
                    if pause_ctl.is_paused():
                        raise StepPaused("游戏操作已暂停，补货将在恢复后重新确认")
                    if win32gui.GetForegroundWindow() != hwnd:
                        raise GameNotForeground("补货时游戏窗口不在前台")
                    if index:
                        time.sleep(.06)
                    try:
                        pyautogui.keyDown(name, _pause=False)
                        time.sleep(.05)
                    except OSError as error:
                        raise StepUnconfirmed(f"未能按下补货键 {name.upper()}，将重新识别库存") from error
                    finally:
                        pyautogui.keyUp(name, _pause=False)
                    pressed_at[name] = time.monotonic()
            elif panel and not lit and now - max(last_rise.values(), default=-1.) > .4:
                # 补货页里没有缺货、进度条也没在走，游戏却没有自动切回：按一次 R 离开。
                # 刚按过 R 却没切回，说明游戏仍锁着补货页，冷却期内只等它自动切回，不再按。
                idle_since = idle_since or now
                if now - idle_since >= .8 and now - restock_leave_refused_at >= RESTOCK_LEAVE_COOLDOWN:
                    keys("r")
                    try:
                        image = wait_for_pixels(lambda rgb: not _is_restock_mode(rgb), "暂时无法回到制作模式", 1)
                    except StepUnconfirmed:
                        restock_leave_refused_at = time.monotonic()
                        raise StepUnconfirmed("补货页没有缺货，按 R 也没有切回制作页，游戏仍锁定补货页") from None
                    left_by_key = True
                    break
            else:
                idle_since = None
            if now - progress_at >= RESTOCK_STALL:
                raise StepUnconfirmed(_restock_stall_reason(panel, lit, misses))
            if now >= hard_deadline:
                raise StepUnconfirmed(f"补货 {RESTOCK_LIMIT} 秒仍没有补满并切回制作页")
            time.sleep(.08)
            image = refresh()[0]
        full = _restock_full(latest_rgb)
        status = "stocked" if full else "stock-partial"
        record(f"{status}-{time.monotonic() - refill_started:.2f}s", image,
               "按 R 离开补货页" if left_by_key else RESTOCK_AUTO_RETURN)
        return full

    parfait_stage = None
    parfait_started = parfait_after = parfait_deadline = 0.0
    # 每种水果一次按几下：新号第一关每下只放一份；之后按实际摆盘情况自动加。
    fruit_portions = 3 if target == 400 else (1 if third else 2)
    parfait_fruit_bumped = False

    def advance_parfait(image, *, start=False, during_handoff=False):
        nonlocal parfait_stage, parfait_started, parfait_after, parfait_deadline, ready
        nonlocal fruit_portions, parfait_fruit_bumped
        if cooking_assisted:
            return
        # 各阶段时限按不含暂停时长的时钟计算，阶段之间或按键时暂停不会让芭菲判成超时。
        now = _work_clock()
        try:
            if parfait_stage is None:
                if (
                    not start or ready is not None or not available("make") or _is_restock_mode(latest_rgb)
                    or (_pink_ratio(latest_rgb, ICE_CREAM_TRAY) < .11 and _pink_area(latest_rgb, PARFAIT_PLATE) < .20)
                    or (third and _has_prep_ingredients(latest_rgb))
                ):
                    return
                parfait_started = now
                log_progress("parfait-start", "出餐确认期间" if during_handoff else "")
                parfait_fruit_bumped = False
                if _pink_ratio(latest_rgb, PARFAIT_PLATE) < .20:
                    keys("tab", INGREDIENT_KEYS[SCOOP])
                parfait_stage = "scoop"
                parfait_deadline = _work_clock() + 2
            elif parfait_stage == "scoop" and _pink_ratio(latest_rgb, PARFAIT_PLATE) >= .20:
                # 新号第一关每次只能放一份；后续升级能一次放更多。实际是否放足由盘面确认。
                portions = fruit_portions
                red, blue = _parfait_full_fruit(latest_rgb)
                fruit_keys = []
                if not red:
                    fruit_keys.extend(["3"] * portions)
                if not blue:
                    fruit_keys.extend(["4"] * portions)
                keys(*fruit_keys, independent=True)
                parfait_stage = "fruit"
                parfait_after = _work_clock() + .35
                parfait_deadline = parfait_after + 2
            elif parfait_stage == "fruit":
                red, blue = _parfait_full_fruit(latest_rgb)
                if red and blue:
                    if _parfait_has_badge(latest_rgb):
                        # 店铺升级后，水果摆满时游戏可以直接补上白巧牌。
                        ready = PARFAIT
                        parfait_stage = None
                        record(f"parfait-{now - parfait_started:.2f}s", image)
                    else:
                        # 前期不会自动插牌：水果齐全后必须再按一次空格。
                        keys("space")
                        parfait_stage = "finish"
                        parfait_after = _work_clock() + .65
                        parfait_deadline = parfait_after + 1.5
                elif now >= parfait_deadline:
                    raise StepUnconfirmed("芭菲盘前沿仍缺草莓或蓝莓")
                elif now >= parfait_after and not (red and blue):
                    missing = [key for key, full in (("3", red), ("4", blue)) if not full]
                    if not parfait_fruit_bumped and fruit_portions < 3:
                        # 一轮水果没摆满：之后每份多按一下，省掉每份都要等 0.4 秒再补按。
                        parfait_fruit_bumped = True
                        fruit_portions += 1
                        log_progress("fruit-portions", f"每种水果改为一次按 {fruit_portions} 下")
                    keys(*missing, independent=True)
                    parfait_after = _work_clock() + .40
            elif parfait_stage in ("finish", "retry-finish"):
                if _parfait_has_badge(latest_rgb) and _pink_ratio(latest_rgb, PARFAIT_PLATE) >= .20:
                    ready = PARFAIT
                    parfait_stage = None
                    record(f"parfait-{now - parfait_started:.2f}s", image)
                elif now >= parfait_deadline:
                    raise StepUnconfirmed("空格后未看到盘中标牌，暂缓出餐")
                elif parfait_stage == "finish" and now >= parfait_after:
                    keys("space")
                    parfait_stage = "retry-finish"
            elif now >= parfait_deadline:
                raise StepUnconfirmed(f"芭菲制作等待超时（{parfait_stage}）")
        except StepUnconfirmed as error:
            parfait_stage = None
            retry_after["make"] = time.monotonic() + 1.2
            record("retry-parfait", image, str(error))

    scoop_count = 0
    mixed_steps = 0
    mixed_recipe = None
    mixed_contents = None
    ingredient_checks = {TOFU: (0, .025), FISH: (1, .040), SCOOP: (2, .023)}

    def prep_matches(image, recipe):
        rgb = latest_rgb if latest_snapshot is not None and latest_snapshot[0] is image else _rgb(image)
        if recipe == PARFAIT and not _parfait_has_badge(rgb):
            return False
        if _finished_prep_recipe(rgb) == recipe:
            return True
        if not isinstance(recipe, tuple) or mixed_contents is None or recipe != mixed_contents[0]:
            return False
        return _has_prep_ingredients(rgb) and all(
            abs(actual - confirmed) <= max(.027, .22 * confirmed)
            for actual, confirmed in zip(_prep_ratios(rgb), mixed_contents[1])
        )

    def make_mixed_plate(image, recipe):
        nonlocal mixed_steps, mixed_recipe, mixed_contents
        if mixed_recipe != recipe or not _has_prep_ingredients(latest_rgb):
            mixed_steps = 0
            mixed_contents = None
            mixed_recipe = recipe
        if not _tofu_plate_state(latest_rgb)[0]:
            mixed_steps = 0
            keys("tab")
            image = wait_for_pixels(lambda rgb: _tofu_plate_state(rgb)[0], "未找到组合餐的餐盘")
        visible = _prep_stack_recipe(latest_rgb, partial=True)
        if isinstance(visible, tuple) and recipe[:len(visible)] == visible:
            mixed_steps = max(mixed_steps, len(visible))
        elif not mixed_steps and _has_prep_ingredients(latest_rgb):
            raise StepUnconfirmed("盘内已有其他配料，不能继续按键")

        confirmed_fish = len(cooked_fish)
        for ingredient in recipe[mixed_steps:]:
            if ingredient == FISH:
                grill = grill_states(latest_rgb)
                if not confirmed_fish and "ready" not in grill:
                    return False
            elif ingredient == SCOOP and _pink_ratio(latest_rgb, ICE_CREAM_TRAY) < .11:
                return False
            key = INGREDIENT_KEYS[ingredient]
            channel, threshold = ingredient_checks[ingredient]
            before = _prep_ratios(latest_rgb)[channel]
            prefix = recipe[:mixed_steps + 1]
            keys(key, grill_fill=False)
            image = wait_for_pixels(
                lambda rgb: _prep_stack_recipe(rgb, partial=True) == prefix
                or _prep_ratios(rgb)[channel] > before + threshold,
                f"按 {key.upper()} 后未确认{ingredient}进盘",
            )
            if ingredient == FISH:
                # Q 可能立即补上空槽，重新识别每条鱼的熟度。
                confirmed_fish = max(0, confirmed_fish - 1)
                cooked_fish.clear()
            mixed_steps += 1
            log_progress("ingredient-added", f"{key.upper()}：{ingredient}（{mixed_steps}/{len(recipe)}）")
        keys("space")
        time.sleep(.25)
        image = refresh()[0]
        if not _has_prep_ingredients(latest_rgb):
            raise StepUnconfirmed("组合餐完成后未确认盘里有配料")
        mixed_contents = (recipe, _prep_ratios(latest_rgb))
        record(f"prepared-{_recipe_text(recipe)}", image)
        return True

    def make_stacked_plate(image, recipe):
        nonlocal scoop_count
        if isinstance(recipe, tuple):
            return make_mixed_plate(image, recipe)
        has_plate, tofu_pieces = _tofu_plate_state(latest_rgb)
        if recipe == TRIPLE_TOFU and _pink_ratio(latest_rgb, PARFAIT_PLATE) >= .20:
            return False
        if recipe == TRIPLE_SCOOP and tofu_pieces:
            return False
        if not has_plate:
            keys("tab")
            image = wait_for_pixels(lambda rgb: _tofu_plate_state(rgb)[0], "未找到备餐位的餐盘")
        if recipe == TRIPLE_TOFU:
            for piece in range(tofu_pieces + 1, 4):
                keys(INGREDIENT_KEYS[TOFU])
                image = wait_for_pixels(lambda rgb: _tofu_plate_state(rgb)[1] >= piece, f"未确认第 {piece} 块油豆腐落盘")
        else:
            if scoop_count == 0 and _pink_ratio(latest_rgb, PARFAIT_PLATE) >= .20:
                return False
            if _pink_ratio(latest_rgb, ICE_CREAM_TRAY) < .11:
                return False
            scoop_box = (611, 490, 718, 626)
            while scoop_count < 3:
                if _pink_ratio(latest_rgb, ICE_CREAM_TRAY) < .11:
                    return False
                before = _pink_ratio(latest_rgb, scoop_box)
                keys(INGREDIENT_KEYS[SCOOP])
                image = wait_for_pixels(lambda rgb: _pink_ratio(rgb, scoop_box) > before + .012, "未确认冰淇淋球落盘")
                scoop_count += 1
        keys("space")
        finished = wait_for_pixels(lambda rgb: _finished_prep_recipe(rgb) == recipe, "未确认组合餐的配料已配齐")
        record(f"prepared-{recipe}", finished)
        return True

    def drag(snapshot, start, end, *, duration=.27):
        if _wait_out_pause():
            # 暂停期间窗口可能移动或被遮挡，暂停前的坐标不能再用，恢复后重新截图确认。
            raise StepPaused("暂停已恢复，重新确认画面后再拖拽")
        auto.screenshot, auto.screenshot_pos, auto.screenshot_scale_factor = snapshot
        points = auto._window_points(start, end)

        def unobscured():
            foreground()
            for point in points:
                if win32gui.GetAncestor(win32gui.WindowFromPoint(point), 2) != hwnd:
                    raise GameObscured("拖拽路径被其他窗口遮挡", point)

        if not _send_checked(unobscured, "mouse_drag", *points[0], *points[1], duration):
            raise StepUnconfirmed("拖拽未发送")

    def discard_stalled_plate(recipes, contents):
        nonlocal mixer_suspended
        mixer_suspended = True
        try:
            if mixer_thread:
                mixer_stop.set()
                mixer_thread.join()
            snapshot = refresh()
            if (
                cooking_assisted or latest_supply_orders or _is_restock_mode(latest_rgb)
                or not _has_prep_ingredients(latest_rgb)
                or any(abs(a - b) > .065 for a, b in zip(_prep_ratios(latest_rgb), contents))
                or any(order.recipe not in recipes for order in read_orders(snapshot[0]))
            ):
                return False
            if not _parfait_has_badge(latest_rgb):
                # 实测只有摆上白巧牌的盘子拖得起来，半成品拖不动、垃圾桶也不会出现，以前因此反复「等待清理」。
                # 先按空格完成摆盘，再拖去丢弃。
                keys("space")
                time.sleep(.35)
                snapshot = refresh()
            drag_plate_to_bin(snapshot)
            image = wait_for_pixels(lambda rgb: not _has_prep_ingredients(rgb), "未确认制作位已清空", 1.5)
            record("discarded-stalled-plate", image)
            return True
        finally:
            mixer_suspended = False

    def discard_counter_plate(plate):
        snapshot = refresh()
        image = snapshot[0]
        if not cooking_assisted:
            return False
        stored = _counter_stock(image, third, rgb=latest_rgb)
        current = _surplus_counter_plate(stored, read_orders(image), _assisted_prep_recipe(image, latest_rgb))
        position = _counter_position(plate.x)
        if current is None or current.recipe != plate.recipe or _counter_position(current.x) != position:
            return False
        drag_plate_to_bin(snapshot, (current.x, current.y), counter=True)
        finished = wait_for(
            lambda frame: all(
                _counter_position(item.x) != position or item.recipe not in (current.recipe, UNKNOWN_PLATE)
                for item in _counter_stock(frame, third, rgb=latest_rgb)
            ),
            "未确认桌板上的多余餐盘已丢弃", .8, production=False,
        )
        record(f"discarded-counter-{_recipe_text(current.recipe)}", finished)
        return True

    def discard_stale_plate(plate):
        snapshot = refresh()
        position = _counter_position(plate.x)
        current = next(
            (item for item in _counter_stock(snapshot[0], third, rgb=latest_rgb) if _counter_position(item.x) == position),
            None,
        )
        if current is None or current.recipe != plate.recipe:
            return False
        drag_plate_to_bin(snapshot, (current.x, current.y), counter=True)
        finished = wait_for(
            lambda frame: all(
                _counter_position(item.x) != position for item in _counter_stock(frame, third, rgb=latest_rgb)
            ),
            "未确认桌板上的多余餐品已丢弃", 1.2, production=False,
        )
        counter_seen.pop(position, None)
        record(f"discarded-stale-{_recipe_text(current.recipe)}", finished)
        return True

    def drag_plate_to_bin(snapshot, source=PREP_PLATE, *, counter=False):
        auto.screenshot, auto.screenshot_pos, auto.screenshot_scale_factor = snapshot
        start, probe = auto._window_points(source, (.65, .84))

        def require_point(point):
            if win32gui.GetForegroundWindow() != hwnd:
                raise GameNotForeground("丢弃半成品时游戏窗口不在前台")
            if win32gui.GetAncestor(win32gui.WindowFromPoint(point), 2) != hwnd:
                raise GameObscured("丢弃半成品的拖拽路径被遮挡", point)

        if _send_checked(lambda: (require_point(start), require_point(probe)), "mouse_down", *start) is False:
            raise StepUnconfirmed("未能拿起卡住的盘子")
        dropped = False
        frame = snapshot
        try:
            time.sleep(.06)
            # 已按住盘子：途中不过暂停卡点（卡点会松开按键），拖完再响应暂停。
            if _send_checked(lambda: require_point(probe), "mouse_move", *probe, pause=False) is False:
                raise StepUnconfirmed("未能拖出垃圾桶")
            deadline = time.monotonic() + 1.2
            while time.monotonic() < deadline:
                time.sleep(.14)
                other, frame = capture_game()
                if other != hwnd:
                    raise GameNotForeground("拖动期间游戏窗口已变化")
                if not counter and _is_assisted_cooking(frame[0], _rgb(frame[0])):
                    raise StepUnconfirmed("刃已接管制作")
                target = _discard_target(frame[0])
                if target is None:
                    continue
                auto.screenshot, auto.screenshot_pos, auto.screenshot_scale_factor = frame
                (point,) = auto._window_points(target)
                if _send_checked(lambda: require_point(point), "mouse_move", *point, pause=False) is False:
                    raise StepUnconfirmed("未能移动到垃圾桶")
                time.sleep(.08)
                dropped = True
                break
            if not dropped:
                record("discard-bin-not-visible", frame[0])
                raise StepUnconfirmed("拖起盘子后未确认垃圾桶")
        finally:
            try:
                if not dropped and win32gui.GetForegroundWindow() == hwnd:
                    if win32gui.GetAncestor(win32gui.WindowFromPoint(start), 2) == hwnd:
                        auto.input_handler.mouse_move(*start)
            finally:
                auto.input_handler.mouse_up()
        record("discard-bin-visible", frame[0])
        time.sleep(.25)

    def store_reserve(snapshot, target, recipe):
        if third and not prep_matches(snapshot[0], recipe):
            raise StepUnconfirmed("未确认暂存位餐品与备货配方一致")
        drag(snapshot, PREP_PLATE, target)
        position = _counter_position(target[0])

        def new_plate_in_slot(frame):
            plates = _counter_stock(frame, third, rgb=latest_rgb)
            if third and _has_prep_ingredients(latest_rgb):
                return False
            return any(
                _counter_position(plate.x) == position and plate.recipe == recipe
                for plate in plates
            )

        image = wait_for(
            new_plate_in_slot,
            "未确认成品已放到小桌板", 1.4,
        )
        record(f"stored-{_recipe_text(recipe)}", image)
        return image

    def feed_cat(snapshot, start):
        nonlocal ready, scoop_count, mixed_steps, mixed_contents
        drag(snapshot, start, CAT_POINT, duration=.2)
        image = wait_for(
            lambda frame: not _cat_wants_parfait(latest_rgb), "猫猫没有收下芭菲", 1.2, production=False,
        )
        if start == PREP_PLATE:
            ready = None
            scoop_count = mixed_steps = 0
            mixed_contents = None
        record("served-cat", image)

    def deliver(order, snapshot, before_count, start, start_parfait):
        nonlocal next_service_frame
        slot = _customer_slot(order)
        parfait = order.recipe == PARFAIT
        from_counter = _is_plated(order.recipe) and start != PREP_PLATE
        position = None
        if from_counter:
            position = _counter_position(start[0])
            # 出餐循环刚从同一帧找到了精确匹配的盘子和订单。
            if not (cooking_assisted and snapshot is latest_snapshot and time.monotonic() - latest_capture_at <= .18):
                snapshot = refresh()
                source = next((plate for plate in _counter_stock(snapshot[0], third, rgb=latest_rgb) if (
                    _counter_position(plate.x) == position and plate.recipe == order.recipe
                )), None)
                if source is None:
                    raise StepUnconfirmed("出餐前未能确认小桌板上的盘子与订单一致")
                before_count = sum(
                    other.recipe == order.recipe and _customer_slot(other) == slot for other in read_orders(snapshot[0])
                )
                if not before_count:
                    raise StepUnconfirmed("出餐前订单已变化")
                start = (source.x, source.y)
        if third and _is_plated(order.recipe) and not from_counter:
            exact = (
                _assisted_prep_recipe(snapshot[0], latest_rgb) == order.recipe
                if cooking_assisted else prep_matches(snapshot[0], order.recipe)
            )
            if not exact:
                raise StepUnconfirmed("盘里的配料和当前订单不一致")
        def accepted(frame):
            remaining = sum(
                other.recipe == order.recipe and _customer_slot(other) == slot
                for other in read_orders(frame)
            )
            if remaining != before_count - 1:
                return False
            if cooking_assisted:
                return True
            if from_counter:
                return all(_counter_position(plate.x) != position for plate in _counter_stock(frame, third, rgb=latest_rgb))
            if isinstance(order.recipe, tuple):
                return _prep_stack_recipe(latest_rgb) != order.recipe
            if order.recipe == TRIPLE_TOFU:
                return _tofu_plate_state(latest_rgb)[1] == 0
            if order.recipe == TRIPLE_SCOOP:
                return _pink_ratio(latest_rgb, PARFAIT_PLATE) < .20
            if not parfait:
                return True
            return _pink_ratio(latest_rgb, PARFAIT_PLATE) < .20

        def continue_prep(frame):
            advance_parfait(frame, start=start_parfait, during_handoff=True)

        quick = cooking_assisted
        # 单块油豆腐和鲷鱼烧直接从料盒和烤盘拿，不占制作区。实机一位顾客常要 4~6 件，
        # 每件都干等游戏确认动画会让制作区连续停好几秒，所以拖得快一点、只短等一下。
        single = order.recipe in ("油豆腐", "鲷鱼烧") and not cooking_assisted
        drag(snapshot, start, (CUSTOMER_CENTERS[slot] - .12, .445), duration=.16 if quick or single else .27)
        try:
            image = wait_for(
                accepted, f"游戏没有确认{_recipe_text(order.recipe)}出餐", .45 if single else .85 if quick else 1.2,
                during_wait=continue_prep if not quick and start != PREP_PLATE else None,
                production=False,
            )
        except StepUnconfirmed:
            if not single:
                raise
            # 确认动画还没播完：先去做别的，下一帧再核对。0.8 秒内不再给这位顾客送同一样，避免重复送。
            retry_after[(slot, order.recipe)] = time.monotonic() + .8
            log_progress("served-pending", f"位置 {slot + 1} 的{_recipe_text(order.recipe)}已送出，稍后核对")
            return
        if cooking_assisted and image is latest_snapshot[0]:
            next_service_frame = latest_snapshot
        step = (
            f"served-counter-{_recipe_text(order.recipe)}" if from_counter
            else "served-parfait" if parfait
            else "served-fish" if order.recipe == "鲷鱼烧"
            else f"served-{_recipe_text(order.recipe)}"
        )
        record(step, image, f"位置 {slot + 1}")

    retry_after = {}
    restock_switch_failures = 0
    restock_leave_refused_at = -float("inf")
    shortage_since = None
    next_restock_probe = 0.0

    def set_auto_restock(value, reason):
        nonlocal auto_restock, restock_switch_failures
        auto_restock = value
        restock_switch_failures = 0
        if learned is not None:
            learned["auto_restock"] = value
        log_progress("restock-auto" if value else "restock-manual", reason)
    counter_seen = {}
    fish_served_since_fill = 0
    plate_failures = Counter()

    def available(action):
        return time.monotonic() >= retry_after.get(action, 0)

    def attempt(action, label, operation, *args, retry_delay=3, **kwargs):
        """执行一步操作：成功返回 True，失败返回 False 并延后重试；被暂停打断返回 None，不计失败。"""
        try:
            if operation(*args, **kwargs) is not False:
                return True
        except StepPaused:
            return None
        except StepUnconfirmed as error:
            record(f"retry-{label}", refresh()[0], str(error))
        retry_after[action] = time.monotonic() + retry_delay
        return False

    record("initial", image)
    say(
        f"开始营业，剩余 {remaining // 60}:{remaining % 60:02d}"
        + (f"，目标 {target}" if target else "")
        + ("，先备货再接待顾客" if not single_order and not read_orders(image) else "")
        + ("；草莓、蓝莓和油豆腐由游戏自动补货" if auto_restock else "")
    )
    arrivals = {}
    focused_slot = None
    ready = None
    opening_stock = not single_order and not read_orders(image)
    opening_stock_until = started + 18
    next_station_check = 0.0
    preparing = None
    preparing_until = 0.0
    preparation_failures = Counter()
    skipped_recipes = set()
    blocked_plate = False
    discard_retries = _DiscardRetries()
    idle_plate_since = 0.0
    orphaned_since = None
    unknown_slots = set()
    # 认不出的订单格第一次出现的时间。送达动画、气泡弹出只持续一瞬，持续 1.2 秒才算真的认不出。
    unknown_since = {}
    # 每个订单（位置、餐品）连续出现的起始时间，用来确认组合餐订单不是一闪而过的误识别。
    order_since = {}
    # 制作区这一盘组合餐交付未确认时是否已补按过空格。
    prep_refinished = False
    delivered = 0
    cooked_fish = set()
    mixer_thread = None
    cooking_assisted = False
    mixer_suspended = False
    mixer_stop = threading.Event()
    mixer_errors = []
    mixer_ready = "制作完成" in _read_label(image, MIXER_LABEL)
    mixer_label_after = 0.0
    mixer_transfer_until = 0.0
    mixer_low_ratio = 0.0
    mixer_started_at = 0.0
    mixer_retry_after = 0.0
    mixer_last_batch = 0.0
    mixer_transfer_ratio = 0.0
    mixer_transfer_retry = 0.0

    def park_ready(snapshot, counter_drop):
        nonlocal ready, scoop_count, mixed_steps, mixed_contents
        store_reserve(snapshot, counter_drop, ready)
        ready = None
        scoop_count = 0
        mixed_steps = 0
        mixed_contents = None

    def start_mixing(tray_ratio):
        nonlocal mixer_thread, mixer_low_ratio, mixer_started_at
        import pyautogui

        mixer_low_ratio = tray_ratio
        mixer_started_at = time.monotonic()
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
                while time.monotonic() - mixer_started_at < MAX_MIXER_HOLD and not mixer_stop.wait(.05):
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
        nonlocal mixer_low_ratio, mixer_last_batch, mixer_transfer_ratio, mixer_transfer_retry, mixer_retry_after
        now = time.monotonic()
        tray_ratio = _pink_area(rgb, ICE_CREAM_TRAY)
        if mixer_thread and not mixer_thread.is_alive():
            mixer_thread.join()
            mixer_thread = None
            mixer_retry_after = now + .25
            if mixer_errors:
                if isinstance(mixer_errors[0], GameNotForeground):
                    raise mixer_errors[0]
                raise RuntimeError(f"冰淇淋搅拌按键失败：{mixer_errors[0]}")
        if mixer_thread:
            mixer_low_ratio = min(mixer_low_ratio, tray_ratio)
            if tray_ratio >= .11 and tray_ratio > mixer_low_ratio + .14 and now - mixer_last_batch >= 1.2:
                log_progress("ice-cream-batch", f"{mixer_low_ratio:.2f} → {tray_ratio:.2f}（自动转入）")
                mixer_low_ratio = tray_ratio
                mixer_last_batch = now
                mixer_stop.set()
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
            and not _is_restock_mode(rgb)
        ):
            try:
                keys("1")
            except StepUnconfirmed as error:
                mixer_transfer_ratio = tray_ratio
                mixer_transfer_retry = now + 1
                record("retry-transfer", image, str(error))
                return
            mixer_ready = False
            mixer_transfer_ratio = tray_ratio
            mixer_transfer_until = now + 1.1
        elif (
            not mixer_thread and not mixer_ready and not mixer_transfer_until
            and not _is_restock_mode(rgb)
            and now >= mixer_retry_after and now - mixer_last_batch > 1
            and (tray_ratio < .88 or _pink_area(rgb, ICE_CREAM_TRAY_BACK) < .74)
        ):
            start_mixing(tray_ratio)

    pause_mark = paused_seconds()
    try:
        # 本局时限扣除暂停时长：读不到计时器的终局横排订单只有固定期限，暂停几分钟不能算成营业超时。
        while time.monotonic() < deadline + paused_seconds() - pause_mark:
            if (pause_ctl.is_paused() or pause_ctl.stop_requested) and mixer_thread:
                mixer_stop.set()
                mixer_thread.join()
            _wait_out_pause()
            snapshot, next_service_frame = next_service_frame, None
            if snapshot is None or time.monotonic() - latest_capture_at > .18:
                snapshot = refresh()
            image = snapshot[0]
            if detect_stations and not third and time.monotonic() >= next_station_check:
                grill_visible, third = _kitchen_stations(image)
                second = second or grill_visible
                next_station_check = time.monotonic() + 1
            grill = grill_states(latest_rgb) if second else ()
            if second and "empty" in grill:
                fish_served_since_fill = 0
            if second and "empty" in grill and not latest_supply_orders and not cooking_assisted and available("grill"):
                # 每卖掉一条鱼，下一帧先补回空烤位，不等待当前半成品或补货结束。
                if attempt("grill", "grill", keys, *(["q"] * grill.count("empty")), retry_delay=.15):
                    retry_after["grill"] = time.monotonic() + .15
                continue
            was_making_parfait = parfait_stage is not None
            if cooking_assisted:
                ready = _assisted_prep_recipe(image, latest_rgb)
                preparing = parfait_stage = mixed_contents = None
                scoop_count = mixed_steps = 0
                blocked_plate = opening_stock = False
                idle_plate_since = 0.0
                orphaned_since = None
            elif was_making_parfait:
                advance_parfait(image)
            orders = read_orders(image)
            bulk_order = any(order.recipe in BULK_SOURCES for order in orders)
            ordered_recipes = {order.recipe for order in orders}
            stored = _counter_stock(image, third, rgb=latest_rgb)
            stocked = {_counter_position(plate.x): plate.recipe for plate in stored}
            plan = _counter_plan(third)
            if fish_maxed or TRIPLE_FISH in skipped_recipes:
                # 鲷鱼烧烤盘满级后自动补鱼、烤得也快，现做就来得及，不必预留三鱼盘。
                # 三鱼盘在本关做不出来（例如第二话没有组合餐）时也一样：这一格改放芭菲，不让它一直空着。
                plan = tuple((PARFAIT if recipe == TRIPLE_FISH else recipe, point) for recipe, point in plan)
            free_reserves = [
                (recipe, point) for recipe, point in plan
                if not cooking_assisted and not single_order and recipe not in skipped_recipes
                and _counter_position(point[0]) not in stocked
            ]
            parfait_drop = next((point for recipe, point in free_reserves if recipe == PARFAIT), None)
            fish_drop = next((point for recipe, point in free_reserves if recipe == TRIPLE_FISH), None)
            fish_reserve_needed = fish_drop is not None
            resumable_recipe = None
            needs_finish = False
            if third and not cooking_assisted and ready is None and preparing is None and (
                not was_making_parfait and not _is_restock_mode(latest_rgb)
            ):
                visible = _prep_stack_recipe(latest_rgb, partial=True)
                if isinstance(visible, tuple):
                    resumable_recipe = next(
                        (order.recipe for order in orders if (
                            isinstance(order.recipe, tuple) and order.recipe not in skipped_recipes
                            and len(order.recipe) > len(visible) and order.recipe[:len(visible)] == visible
                        )),
                        None,
                    )
                recovered = _finished_prep_recipe(latest_rgb)
                if (recovered is None and resumable_recipe is None and _pink_area(latest_rgb, PARFAIT_PLATE) >= .20
                        and any(_parfait_full_fruit(latest_rgb)) and any(_parfait_fruit(latest_rgb))):
                    # 只有一侧水果放齐时，也能从半盘接回芭菲制作。
                    recovered = PARFAIT
                elif (recovered is None and resumable_recipe is None and visible == (SCOOP,)
                        and not any(_parfait_fruit(latest_rgb)) and not _parfait_has_badge(latest_rgb)):
                    # 组合餐放弃后只剩一球冰淇淋：补上水果和白巧牌做成标准芭菲，不再堵着制作区干等清理。
                    recovered = PARFAIT
                if resumable_recipe is None and recovered is not None:
                    if recovered == PARFAIT or recovered in ordered_recipes or (
                        recovered == TRIPLE_FISH and fish_reserve_needed
                    ):
                        needs_finish = True
                    else:
                        blocked_plate = True
                if needs_finish or resumable_recipe is not None:
                    blocked_plate = False
                    idle_plate_since = 0.0
                    if needs_finish and recovered == PARFAIT:
                        if _parfait_has_badge(latest_rgb):
                            ready = PARFAIT
                        elif available("make"):
                            red_full, blue_full = _parfait_full_fruit(latest_rgb)
                            red_stock, blue_stock, _ = _stock_ratios(latest_rgb)
                            if (red_full or red_stock >= .18) and (blue_full or blue_stock >= .28):
                                # 从盘内现有的水果接回。缺货时让本轮继续调度补货。
                                parfait_stage = "fruit"
                                parfait_started = parfait_after = _work_clock()
                                parfait_deadline = parfait_started + 2
                    elif needs_finish and available("finish"):
                        if attempt("finish", "finish", keys, "space", retry_delay=1):
                            ready = recovered
                            retry_after["finish"] = time.monotonic() + .5
                            next_service_frame = refresh()
                            record(f"recovered-{_recipe_text(ready)}", next_service_frame[0])
                        # 重新对同一帧读取订单和桌板，再决定出哪一单。
                        continue
                elif blocked_plate and not _has_prep_ingredients(latest_rgb):
                    blocked_plate = False
                    log_progress("plate-cleared")
                elif _has_prep_ingredients(latest_rgb):
                    idle_plate_since = idle_plate_since or time.monotonic()
                    if time.monotonic() - idle_plate_since >= 10:
                        blocked_plate = True
                else:
                    idle_plate_since = 0.0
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
            order_since = {
                key: order_since.get(key, seen_at) for key in {(_customer_slot(order), order.recipe) for order in orders}
            }
            occupied = set()
            for plate in stored:
                position = _counter_position(plate.x)
                occupied.add(position)
                if counter_seen.get(position, (None,))[0] != plate.recipe:
                    counter_seen[position] = (plate.recipe, seen_at)
            for position in set(counter_seen) - occupied:
                del counter_seen[position]
            if not cooking_assisted:
                if isinstance(ready, tuple):
                    if not prep_matches(image, ready):
                        ready = None
                elif ready == TRIPLE_TOFU:
                    if _tofu_plate_state(latest_rgb)[1] != 3:
                        ready = None
                elif ready and _pink_ratio(latest_rgb, PARFAIT_PLATE) < .20:
                    ready = None
            if ready is None:
                prep_refinished = False
            # 换顾客不会使原盘变成另一盘。餐品离开原位后，新盘才重新获得重试次数。
            if plate_failures:
                visible_sources = {("plate", _counter_position(p.x), p.recipe) for p in stored}
                if ready is not None:
                    visible_sources.add(("plate", -1, ready))
                for source in plate_failures.keys() - visible_sources:
                    del plate_failures[source]
                    retry_after.pop(source, None)
            special_plate = preparing or (ready if ready != PARFAIT else None)
            if special_plate is not None and special_plate not in ordered_recipes and not (
                special_plate == TRIPLE_FISH and fish_reserve_needed
            ):
                if orphaned_since is None:
                    orphaned_since = seen_at
                elif seen_at - orphaned_since >= 1:
                    ready = preparing = mixed_contents = None
                    scoop_count = mixed_steps = 0
                    blocked_plate = _has_prep_ingredients(latest_rgb)
                    orphaned_since = None
                    log_progress("abandoned-combination", _recipe_text(special_plate))
            else:
                orphaned_since = None
            if not blocked_plate and discard_retries.attempts:
                discard_retries = _DiscardRetries()
            blocked_contents = _prep_ratios(latest_rgb) if blocked_plate and ready is None else None
            discard_due = blocked_contents is not None and discard_retries.due(blocked_contents, seen_at)
            portions = Counter(plate.recipe for plate in stored)
            full_reserve = all(stocked.get(_counter_position(point[0])) == recipe for recipe, point in plan)
            if opening_stock and (full_reserve or seen_at >= opening_stock_until):
                opening_stock = False
                log_progress("opening-stock-ready" if full_reserve else "opening-stock-timeout")
            if ready is not None:
                portions[ready] += 1
            red, blue, tofu = _stock_ratios(latest_rgb)
            if not cooking_assisted and _is_restock_mode(latest_rgb):
                # 补货页由 restock 统一处理：补完等游戏自动切回，只有确实无事可做时才按一次 R。
                # 这里不能每圈都按 R，否则会和游戏的自动切回撞在一起，在补货和制作之间来回切换。
                if available("restock"):
                    attempt("restock", "restock", restock, image, rounds=1, retry_delay=1)
                else:
                    note_wait("补货页还没切回制作页，等游戏自动切回")
                    time.sleep(.12)
                continue

            rgb = latest_rgb
            slots = sorted(groups, key=lambda slot: (arrivals[slot], _customer_patience(rgb, slot)))
            if focused_slot not in groups:
                focused_slot = slots[0] if slots else None
                if focused_slot is not None:
                    log_progress("focus-customer", f"位置 {focused_slot + 1}，待出 {len(groups[focused_slot])} 项")
            elif slots[0] != focused_slot:
                slots.remove(focused_slot)
                slots.insert(0, focused_slot)
            if third:
                unresolved = {_customer_slot(order) for order in orders if order.recipe == UNKNOWN_PLATE}
                unknown_since = {slot: unknown_since.get(slot, seen_at) for slot in unresolved}
                lasting = {slot for slot, since in unknown_since.items() if seen_at - since >= 1.2}
                unknown_slots.intersection_update(lasting)
                if lasting - unknown_slots and available("order-unknown"):
                    record("unrecognized-combination", image)
                    retry_after["order-unknown"] = time.monotonic() + 5
                    unknown_slots.update(lasting)
            pending_plate = None
            focus_missing = None
            pending_tofu = any(order.recipe == "油豆腐" for order in orders)
            for slot in slots:
                for order in groups[slot]:
                    recipe = order.recipe
                    if not _is_plated(recipe) or recipe in skipped_recipes:
                        continue
                    if recipe != PARFAIT and seen_at - order_since.get((slot, recipe), seen_at) < COMBO_SETTLE:
                        # 组合餐订单要连续看到一会儿才开工：气泡淡入、送达闪烁时图标会被看错，
                        # 以前因此在小桌板已放满芭菲时还为不存在的「球球球」开工，留下一球冰淇淋堵住制作区。
                        continue
                    if portions[recipe]:
                        portions[recipe] -= 1
                    else:
                        if pending_plate is None:
                            pending_plate = recipe
                        if slot == focused_slot and focus_missing is None:
                            focus_missing = recipe
            idle = not any(order.recipe != UNKNOWN_PLATE and order.recipe not in skipped_recipes for order in orders)
            fruit_low = red < .18 or blue < .28
            demand = preparing or resumable_recipe or pending_plate
            reserve_recipe = None
            fish_cooked = len(cooked_fish) >= 3
            # 鱼还没烤好时先去填其他空位。以前开局按顺序轮到三鱼位就原地等烤鱼，其余空位一直不做。
            makeable_reserves = [recipe for recipe, _ in free_reserves if recipe != TRIPLE_FISH or fish_cooked]
            if opening_stock and makeable_reserves:
                reserve_recipe = makeable_reserves[0]
            elif fish_reserve_needed and fish_cooked:
                reserve_recipe = TRIPLE_FISH
            elif parfait_drop is not None:
                reserve_recipe = PARFAIT
            desired = demand or reserve_recipe
            prep_available = (
                not cooking_assisted and not bulk_order and ready is None and orphaned_since is None
                and not blocked_plate and not needs_finish and parfait_stage is None
            )
            can_start_parfait = prep_available and not fruit_low
            start_parfait = can_start_parfait and desired == PARFAIT
            ingredients_left = ()
            fish_for_combo = 0
            if isinstance(desired, tuple) and prep_available:
                if mixed_recipe == desired and preparing:
                    ingredients_left = desired[mixed_steps:]
                elif resumable_recipe == desired:
                    ingredients_left = desired[len(visible):]
                else:
                    ingredients_left = desired
                fish_for_combo = ingredients_left.count(FISH)
            fish_to_keep = fish_for_combo
            if fish_reserve_needed and ready != TRIPLE_FISH and desired != TRIPLE_FISH:
                fish_to_keep = max(fish_to_keep, 3)
            needs_fruit = desired == PARFAIT and not ready and fruit_low
            needs_tofu = (pending_tofu and tofu < .12) or (
                (desired == TRIPLE_TOFU or isinstance(desired, tuple) and TOFU in desired)
                and tofu < .27 and _tofu_plate_state(latest_rgb)[1] < 3
            )
            tray_has_scoop = _pink_ratio(latest_rgb, ICE_CREAM_TRAY) >= .11
            next_ingredient = ingredients_left[0] if ingredients_left else None
            combination_waiting = (
                (desired == TRIPLE_FISH and len(cooked_fish) < fish_for_combo)
                or (next_ingredient == FISH and not cooked_fish)
                or ((next_ingredient == SCOOP or desired == TRIPLE_SCOOP) and not tray_has_scoop)
            )
            make_combo = (
                prep_available and desired is not None and desired != PARFAIT
                and _is_plated(desired) and available("make") and not combination_waiting
            )
            make_parfait_now = start_parfait and available("make") and (
                tray_has_scoop or _pink_area(latest_rgb, PARFAIT_PLATE) >= .20
            )
            prep_expired = preparing is not None and _work_clock() >= preparing_until
            store_drop = parfait_drop if ready == PARFAIT else fish_drop if ready == TRIPLE_FISH else None
            if _cat_wants_parfait(latest_rgb) and available("cat"):
                # 先喂猫猫：时停期间顾客耐心不掉，比先给顾客多赚得多。优先用桌板上的芭菲，不打断制作区。
                cat_plate = next((plate for plate in stored if plate.recipe == PARFAIT), None)
                cat_start = (cat_plate.x, cat_plate.y) if cat_plate is not None else (
                    PREP_PLATE if ready == PARFAIT and not cooking_assisted else None
                )
                if cat_start is not None:
                    attempt("cat", "cat", feed_cat, snapshot, cat_start, retry_delay=2)
                    continue
            handled = False
            for slot in slots:
                for order in groups[slot]:
                    if order.recipe == UNKNOWN_PLATE:
                        continue
                    source = None
                    if _is_plated(order.recipe):
                        plate = next((p for p in stored if p.recipe == order.recipe
                                      and available(("plate", _counter_position(p.x), p.recipe))), None)
                        prep = ("plate", -1, order.recipe)
                        if ready == order.recipe and available(prep) and (plate is None or order.recipe != PARFAIT):
                            start, source = PREP_PLATE, prep
                        elif plate is not None:
                            start = (plate.x, plate.y)
                            source = ("plate", _counter_position(plate.x), plate.recipe)
                        else:
                            start = None
                    elif order.recipe == "鲷鱼烧":
                        keep = fish_to_keep
                        if slot == focused_slot and preparing is None and (
                            focus_missing is None or desired != focus_missing
                        ):
                            keep = 0
                        ready_fish = min(cooked_fish) if len(cooked_fish) > keep else None
                        start = (GRILL_CENTERS[ready_fish] / REFERENCE_WIDTH, .611) if ready_fish is not None else None
                    elif order.recipe in BULK_SOURCES:
                        start = BULK_SOURCES[order.recipe]
                    else:
                        start = (.702, .635) if tofu >= .12 else None
                    action = (slot, order.recipe)
                    if start is None or not available(action):
                        continue
                    count = sum(other.recipe == order.recipe for other in groups[slot])
                    replace_parfait = (
                        can_start_parfait and not single_order and demand is None
                        and order.recipe == PARFAIT and start != PREP_PLATE
                        and desired in (None, PARFAIT)
                    )
                    served = attempt(action, "serve", deliver, order, snapshot, count, start,
                                     start_parfait or replace_parfait, retry_delay=.65 if cooking_assisted else 3)
                    if served:
                        delivered += 1
                        if order.recipe == "鲷鱼烧":
                            cooked_fish.discard(ready_fish)
                            fish_served_since_fill += 1
                            if not fish_maxed and fish_served_since_fill >= 2:
                                # 连续送出两条鱼都没看到空烤位：烤盘已满级、会自动补鱼，不必再预留三鱼盘。
                                fish_maxed = True
                                log_progress("grill-auto", "烤盘会自动补鱼，小桌板改为全部备芭菲")
                        if source is not None:
                            plate_failures.pop(source, None)
                            retry_after.pop(source, None)
                        if start == PREP_PLATE:
                            ready = None
                            prep_refinished = False
                            scoop_count = 0
                            mixed_steps = 0
                            mixed_contents = None
                        if len(groups[slot]) == 1:
                            arrivals.pop(slot, None)
                            log_progress("customer-completed", f"位置 {slot + 1}")
                            if slot == focused_slot:
                                focused_slot = None
                            if single_order:
                                return True
                    elif served is False and source is not None:
                        # served 为 None 是被暂停打断，不算交付失败。
                        if (start == PREP_PLATE and order.recipe != PARFAIT and not cooking_assisted
                                and not prep_refinished):
                            # 组合餐的白巧牌位置随叠放高度变化，没有可靠的识别；游戏漏收最后一下空格时，
                            # 未摆牌的盘子拖不起来。先补按一次空格完成摆盘，再按交付失败计数。
                            prep_refinished = True
                            attempt("finish", "finish", keys, "space", retry_delay=.5)
                            log_progress("refinish-plate", f"{_recipe_text(order.recipe)}交付未确认，补按一次空格完成摆盘")
                        elif start == PREP_PLATE and order.recipe == PARFAIT and not cooking_assisted and not _parfait_has_badge(latest_rgb):
                            ready = None
                            if _pink_ratio(latest_rgb, PARFAIT_PLATE) >= .20:
                                parfait_stage = "fruit"
                                parfait_started = parfait_after = _work_clock()
                                parfait_deadline = parfait_started + 2
                            log_progress("recheck-parfait", "原盘未见白巧牌，返回制作")
                        else:
                            plate_failures[source] += 1
                            attempts = plate_failures[source]
                            delay = (.8, 2.5, float("inf"))[min(attempts, 3) - 1]
                            retry_after[source] = time.monotonic() + delay
                            if attempts == 3:
                                log_progress("hold-plate", "同一原位的餐品交付三次未确认，等待盘面变化")
                    handled = True
                    break
                if handled:
                    break
            if handled:
                continue
            if bulk_order:
                note_wait("整件食材或设备订单暂时交不了，等下一次机会")
                time.sleep(.12)
                continue
            stale = _stale_counter_plate(
                stored, orders, plan, counter_seen, seen_at,
                needs_space=cooking_assisted or pending_plate is not None or reserve_recipe is not None,
            )
            if stale is not None and available("discard-stale"):
                attempt("discard-stale", "discard-stale", discard_stale_plate, stale, retry_delay=3)
                continue
            if cooking_assisted:
                surplus = _surplus_counter_plate(stored, orders, ready)
                if surplus is not None and available("discard-counter"):
                    attempt("discard-counter", "discard-counter", discard_counter_plate, surplus, retry_delay=2)
                    continue
                note_wait("刃正在制作，做好后再出餐")
                time.sleep(.12)
                continue
            if parfait_stage is not None:
                continue
            if orphaned_since is not None:
                note_wait("确认制作区的组合餐是否还有人要")
                time.sleep(.12)
                continue
            if discard_due:
                try:
                    if discard_stalled_plate(ordered_recipes, blocked_contents):
                        blocked_plate = False
                        discard_retries = _DiscardRetries()
                        idle_plate_since = 0.0
                        mixed_contents = None
                    else:
                        discard_retries.next_try = time.monotonic() + .35
                except StepUnconfirmed as error:
                    discard_retries.failed(blocked_contents, time.monotonic())
                    record("retry-discard", refresh()[0], str(error))
                continue
            # 烤盘空位可提前制作，烤制在后台进行。
            if store_drop is not None and available("store"):
                attempt("store", "store", park_ready, snapshot, store_drop)
                continue
            stock_ahead = idle and (red < .34 or blue < .48 or tofu < .22)
            restock_due = (needs_fruit or needs_tofu or stock_ahead) and available("restock")
            if auto_restock:
                # 自动补货时游戏会自己补满，不主动按 R，也不做空闲备货。
                # 食材持续不足才试按一次 R 核实：进得了补货页说明判断错了，restock 会恢复手动补货。
                short = needs_fruit or needs_tofu
                shortage_since = (shortage_since or seen_at) if short else None
                restock_due = (
                    short and seen_at - shortage_since >= AUTO_RESTOCK_PROBE_AFTER
                    and seen_at >= next_restock_probe and available("restock")
                )
                if restock_due:
                    next_restock_probe = seen_at + AUTO_RESTOCK_PROBE_EVERY
                    log_progress("restock-probe", f"自动补货期间食材已持续不足 {seen_at - shortage_since:.0f} 秒，试按一次 R 核实")
            if restock_due:
                # 有顾客时只做一轮并行补货，随后立刻回到制作和交付；空闲时再补满。
                attempt(
                    "restock", "restock", restock, image,
                    rounds=1 if groups else 4,
                    retry_delay=.35 if groups else 1,
                )
            elif make_parfait_now:
                advance_parfait(image, start=True)
            elif make_combo or prep_expired:
                if preparing != desired:
                    preparing = desired
                    preparing_until = _work_clock() + 15
                retry_delay = .20
                try:
                    prepared = not prep_expired and make_stacked_plate(image, desired)
                except StepUnconfirmed as error:
                    retry_delay = 1.2
                    prepared = False
                    preparation_failures[desired] += 1
                    record("retry-combination", refresh()[0], str(error))
                if prepared:
                    ready = desired
                    prep_refinished = False
                    preparing = None
                    preparation_failures.pop(desired, None)
                else:
                    image = refresh()[0]
                    if preparation_failures[desired] >= 2 or _work_clock() >= preparing_until:
                        skipped_recipes.add(desired)
                        blocked_plate = _has_prep_ingredients(latest_rgb)
                        scoop_count = 0
                        mixed_steps = 0
                        mixed_contents = None
                        preparing = None
                        record("skip-combination", image, f"{_recipe_text(desired)}，继续处理其他订单")
                    retry_after["make"] = time.monotonic() + retry_delay
            else:
                if auto_restock and (needs_fruit or needs_tofu):
                    reason = "食材不足，等游戏自动补货"
                elif needs_fruit or needs_tofu or (stock_ahead and not auto_restock):
                    reason = "食材不足，刚才的补货没有完成，稍后再补"
                elif ready is not None:
                    reason = f"{_recipe_text(ready)}已做好，等顾客点单或小桌板空位"
                elif combination_waiting:
                    fish_wait = desired == TRIPLE_FISH or next_ingredient == FISH
                    reason = "鲷鱼烧还在烤" if fish_wait else "冰淇淋还在搅拌"
                elif start_parfait and available("make"):
                    reason = "冰淇淋还在搅拌，好了再做芭菲"
                elif blocked_plate:
                    reason = "制作区有用不上的餐品，等待清理"
                elif desired is not None and not available("make"):
                    reason = "上一步制作没有确认，稍后重试"
                elif groups:
                    reason = "暂时没有能交付或制作的餐品"
                else:
                    reason = "暂无顾客，备货已就绪"
                note_wait(reason)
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
                record("failed", image, f"已确认出餐 {delivered} 份")
                return False
            if is_kitchen_exit_prompt(image):
                record("exit-prompt", image)
                raise ShiftInterrupted("检测到退出经营提示") from None
            if is_open_kitchen(image):
                raise ShiftInterrupted("营业画面重新出现") from None
            time.sleep(.18)
        record("unconfirmed-result", image)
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
