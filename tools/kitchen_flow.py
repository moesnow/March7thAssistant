"""欢闹厨房活动流程的源码调试入口。"""
from __future__ import annotations

import argparse
import re
import sys
import time
from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass
from functools import cache
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

from utils.autoplot_config import Crop, Img, Threshold
from utils.image_utils import ImageUtils
from tools.kitchen_home_guide import HOME_GUIDE_POINTS, identify_home_guide
from tools.kitchen_intro import identify_intro_step, run_intro_step
from tools.kitchen import (
    _send_checked,
    _work_clock,
    BRIEFING_START_LABEL,
    FRIEND_INTRO_TITLE,
    GameObscured,
    GameNotForeground,
    PREP_PLATE,
    RESULT_LABEL,
    RETRY_LABEL,
    ShiftInterrupted,
    TOFU_KEY_LABEL,
    _is_progress_popup,
    _read_label,
    _rgb,
    _save_sample,
    _story_skip_confirm,
    _tofu_plate_state,
    _wait_for_game,
    advance_story,
    capture_game,
    finish_fish_intro,
    is_kitchen_exit_prompt,
    is_open_kitchen,
    run_shift,
    AUTO_RESTOCK_EQUIPMENT,
)


HOME_TITLE = (.045, .03, .205, .09)
HOME_ACTION = (.74, .59, .86, .66)
HOME_UPGRADE = (.60, .61, .71, .69)
HOME_CAN_UPGRADE = (.595, .77, .685, .82)
SHOP_TITLE = (.04, .04, .12, .10)
SHOP_BALANCE = (.866, .041, .92, .08)  # 只框住金币后的深色底条：太宽会读进右侧华夫饼纹理，太窄会裁掉首位数字
SHOP_DETAIL_TITLE = (.42, .11, .62, .19)
SHOP_DETAIL_PRICE = (.405, .475, .455, .52)
SHOP_DETAIL_BUTTON = (.51, .47, .57, .52)
COMIC_TITLE = (.42, .11, .62, .19)
COMIC_DRAW = (.35, .41, .63, .56)
COMIC_DONE = (.46, .82, .54, .89)
BRIEFING_TARGET = (.61, .43, .69, .52)
BRIEFING_TITLE = (.434, .365, .572, .425)
BRIEFING_FIRST_CARD = (.294, .11, .38, .205)
HOME_CHAPTER = (.635, .298, .784, .355)
THEME_BANNER = (.657, .293, .905, .355)
REWARD_LIST_TITLE = (.258, .238, .355, .301)
LIVE_SCORE = (.804, .047, .91, .085)
LIVE_SCORE_WIDE = (.82, .025, .94, .105)
LIVE_GOAL = (.859, .046, .909, .084)
RESULT_SCORE = (.545, .566, .706, .643)
UPGRADE_PROMPT = (.36, .45, .64, .50)
KNOWN_GOALS = (400, 800, 1200, 1800, 2400, 3300, 4200, 4400, 5100, 6000, 6500, 10000, 18888)
RECIPE_GUIDE_TITLE = (.32, .192, .68, .232)
RECIPE_GUIDE_CLOSE = (.45, .80, .55, .85)
HEAT_INTRO_RULE = (.44, .319, .54, .342)


@dataclass(frozen=True)
class KitchenPage:
    name: str
    action: str | None = None
    target: int | None = None
    can_upgrade: bool = False
    guide_page: int | None = None
    chapter: int | None = None
    # 和 PAGE_CLICKS 默认位置不同时，由页面识别给出实际要点的位置。
    click: tuple[float, float] | None = None

    def description(self) -> str:
        details = f"，营业目标 {self.target}" if self.target is not None else ""
        if self.chapter is not None:
            details += f"，第{self.chapter}话"
        return self.name + details

@dataclass(frozen=True)
class ShopItem:
    name: str
    point: tuple[float, float]
    label: tuple[float, float, float, float]
    aliases: tuple[str, ...]
    excludes: tuple[str, ...] = ()


# 店铺页每台设备下方的标签直接显示升级价格，或「已满级」「暂不可升级」；未解锁的设备不显示标签。
# 详情弹窗打开时这些标签仍然可见，所以整页只读一次截图，只点开真正要买的那一项。
SHOP_ITEMS = (
    ShopItem("鲷鱼烧", (.145, .68), (.125, .655, .215, .71), ("鲷鱼",)),
    ShopItem("油豆腐", (.76, .672), (.725, .645, .81, .70), ("豆腐",)),
    ShopItem("垃圾糕", (.89, .67), (.865, .645, .955, .70), ("垃圾糕",)),
    ShopItem("冰淇淋机", (.072, .89), (.055, .868, .14, .922), ("冰淇淋机",)),
    ShopItem("冰淇淋盒", (.235, .89), (.20, .868, .29, .922), ("冰淇淋",), ("冰淇淋机",)),
    ShopItem("餐盘", (.375, .89), (.35, .868, .445, .922), ("盘",), ("烤盘",)),
    ShopItem("二维马白巧牌", (.64, .89), (.62, .868, .705, .922), ("白巧牌", "二维马")),
    ShopItem("草莓和蓝莓", (.84, .89), (.81, .868, .905, .922), ("草莓", "蓝莓")),
)


def _number(text: str) -> int | None:
    match = re.search(r"\d+", text)
    return int(match.group()) if match else None


def _shop_label_price(text: str) -> int | None:
    """标签上的升级价格；满级、暂不可升级或看不到标签时返回 None。"""
    if any(word in text for word in ("满级", "不可", "解锁")):
        return None
    # 只取三位以上的数字，避免把等级角标「Lv.1」或金币图标误读成价格。
    match = re.search(r"\d{3,}", text.replace(",", "").replace("，", ""))
    return int(match.group()) if match else None


def _shop_label_lit(image, box) -> bool:
    """游戏自己的「买得起」提示：钱够的设备标签是浅色底加绿色箭头，钱不够或不可升级时是深色底。

    这个判断不依赖金币数字的 OCR，余额读错时仍能发现可以买的升级。
    """
    rgb = _rgb(image)
    height, width = rgb.shape[:2]
    left, top, right, bottom = box
    patch = rgb[round(top * height):round(bottom * height), round(left * width):round(right * width)]
    return bool(patch.size and (patch.min(axis=2) > 200).mean() > .3)


def _shop_offers(image, maxed: set | None = None) -> list[tuple[int | None, ShopItem, bool]]:
    """从店铺页一次读出可升级设备：(价格, 设备, 标签是否亮起)。

    价格读不出、但标签亮起的设备也保留（价格为 None，排在最后），点开详情时再读价格。
    传入 maxed 时顺便记下显示「已满级」的设备。
    """
    offers = []
    for item in SHOP_ITEMS:
        text = _read_label(image, item.label)
        if maxed is not None and "满级" in text:
            maxed.add(item.name)
        price = _shop_label_price(text)
        lit = _shop_label_lit(image, item.label)
        if price is not None or lit:
            offers.append((price, item, lit))
    return sorted(offers, key=lambda offer: (offer[0] is None, offer[0] or 0))


# 失焦恢复后游戏在前台持续这么多秒，下一次失焦重新计时。
FOREGROUND_STABLE_SECONDS = 15.0


def _known_goal(value: int | None) -> int | None:
    """只认已知关卡的营业目标。读不准的数字一律当成未知，

    不能把误读的目标（例如 18888 读成 188882）当成已知关卡传下去，否则终局通关既对不上目标，
    也走不到「关卡未知、由尾声确认」的兜底。
    """
    return value if value in KNOWN_GOALS else None


def _score_target(text: str) -> int | None:
    match = re.search(r"[/／](\d+)\D*$", text)
    return int(match.group(1)) if match else None


class _PageActionUnconfirmed(RuntimeError):
    """操作未确认，回到页面识别后再决定是否需要重试。"""


class _PausedAction(_PageActionUnconfirmed):
    """暂停打断了这次操作：已在卡点等到恢复。画面和窗口可能都变了，重新截图识别，不计入重试次数。"""


_paused_total = 0.0


def _controller_paused(pause_ctl) -> float | None:
    """暂停控制器自己累计的暂停秒数；测试替身等不提供时返回 None。"""
    total = getattr(pause_ctl, "paused_seconds", None)
    return float(total) if isinstance(total, (int, float)) else None


def paused_seconds() -> float:
    """本进程在暂停卡点上累计等待的秒数。

    以暂停控制器的累计值为准，覆盖所有卡点：厨房自己的卡点、auto 输入方法的卡点，
    以及后台输入后端在拖拽途中自己等待的卡点。入口、流程、营业等带时限的循环记下开始时的值，
    把期间增加的部分加回时限，暂停时长就不会被算成超时。
    """
    from utils.pause import pause_ctl

    return _paused_total + (_controller_paused(pause_ctl) or 0.0)


def _wait_out_pause() -> bool:
    """暂停中则阻塞到恢复（停止指令照常抛出）。返回这次是否暂停过。

    暂停时长由暂停控制器自己累计；控制器不提供累计值时（测试替身）才在这里计时，避免重复计算。
    """
    global _paused_total
    from utils.pause import pause_ctl

    if not pause_ctl.is_paused():
        pause_ctl.checkpoint()
        return False
    paused_at = time.monotonic()
    try:
        pause_ctl.checkpoint()
    finally:
        if _controller_paused(pause_ctl) is None:
            _paused_total += time.monotonic() - paused_at
    return True


def _hold_for_pause() -> None:
    """发送输入前调用，必须放在前台和遮挡检查之前。

    暂停中先阻塞到恢复（停止指令照常抛出），然后要求调用方重新截图，
    不能用暂停前的截图和窗口位置继续点击。没有暂停时立即返回。
    """
    if _wait_out_pause():
        raise _PausedAction("暂停已恢复，重新识别当前画面")


def _click(snapshot, point) -> None:
    import win32gui
    from module.automation import auto

    _hold_for_pause()
    hwnd, (image, region, scale) = snapshot
    auto.screenshot, auto.screenshot_pos, auto.screenshot_scale_factor = image, region, scale
    (screen_point,) = auto._window_points(point)

    def unobscured():
        if win32gui.GetForegroundWindow() != hwnd:
            raise GameNotForeground("游戏窗口不在前台，已停止操作")
        if win32gui.GetAncestor(win32gui.WindowFromPoint(screen_point), 2) != hwnd:
            raise GameObscured("游戏窗口在操作位置被其他窗口遮挡", screen_point)

    # 核对后立即按下；按住期间不过暂停卡点，松开必须执行。
    if _send_checked(unobscured, "mouse_down", *screen_point) is False:
        raise _PageActionUnconfirmed("点击未发送")
    try:
        time.sleep(.055)
    finally:
        auto.input_handler.mouse_up()


def _drag(snapshot, start, end, duration=.35) -> None:
    import win32gui
    from module.automation import auto

    _hold_for_pause()
    hwnd, (image, region, scale) = snapshot
    auto.screenshot, auto.screenshot_pos, auto.screenshot_scale_factor = image, region, scale
    points = auto._window_points(start, end)

    def unobscured():
        if win32gui.GetForegroundWindow() != hwnd:
            raise GameNotForeground("游戏窗口不在前台，已停止操作")
        for screen_point in points:
            if win32gui.GetAncestor(win32gui.WindowFromPoint(screen_point), 2) != hwnd:
                raise GameObscured("游戏窗口在拖拽路径被其他窗口遮挡", screen_point)

    if not _send_checked(unobscured, "mouse_drag", *points[0], *points[1], duration):
        raise _PageActionUnconfirmed("拖拽未发送")


def _recipe_guide_page(image) -> tuple[int, int] | None:
    title = _read_label(image, RECIPE_GUIDE_TITLE)
    unlock = "菜谱" in title and ("揭秘" in title or "解锁" in title)
    if not (title.startswith("如何制作") or unlock):
        return None
    # 当前页为实心亮青色圆点，其余圆点为空心。
    rgb = _rgb(image)[445:462, 560:720].astype("int16")
    red, green, blue = rgb.transpose(2, 0, 1)
    dots = ((green - red > 30) & (green > 100) & (blue > 65)).astype("uint8")
    _, _, regions, centers = cv2.connectedComponentsWithStats(dots)
    pages = sorted(
        (int(x), int(y))
        for (_, _, width, height, _), (x, y) in zip(regions[1:], centers[1:])
        if 5 <= width <= 12 and 5 <= height <= 12 and 5 <= y <= 11
    )
    active = [page for page, (x, y) in enumerate(pages, 1) if dots[y - 2:y + 3, x - 2:x + 3].mean() > .65]
    return (active[0], len(pages)) if len(active) == 1 else None


def _tofu_intro_order(image) -> bool:
    # 第三话教学的固定顾客，订单图标是蓝盘上的三块豆腐。
    hsv = cv2.cvtColor(_rgb(image)[206:284, 845:927], cv2.COLOR_RGB2HSV)
    blue = cv2.inRange(hsv, (92, 65, 85), (132, 255, 255))
    tofu = cv2.inRange(hsv, (6, 100, 145), (34, 255, 255))
    return bool(blue.mean() > 20 and tofu.mean() > 32)


def _finish_tofu_intro(snapshot, directory: Path) -> None:
    import win32gui
    from module.automation import auto

    hwnd = snapshot[0]

    def foreground():
        if win32gui.GetForegroundWindow() != hwnd:
            raise GameNotForeground("新菜谱教学期间游戏窗口不在前台")

    def read_after(key, condition, error):
        if _send_checked(foreground, "press_key", key, wait_time=.085) is False:
            raise _PageActionUnconfirmed(f"新菜谱教学的 {key} 按键未发送")
        deadline = time.monotonic() + 2
        confirmed = False
        while time.monotonic() < deadline:
            time.sleep(.15)
            current = capture_game()
            if current[0] != hwnd:
                raise RuntimeError("游戏窗口已变化，已停止教学操作")
            visible = condition(current[1][0])
            if confirmed and visible:
                return current
            confirmed = visible
        raise _PageActionUnconfirmed(error)

    has_plate, tofu_count = _tofu_plate_state(snapshot[1][0])
    if not has_plate:
        snapshot = read_after("tab", lambda image: _tofu_plate_state(image)[0], "豆豆豆教学未确认空盘")
    for index in range(tofu_count + 1, 4):
        snapshot = read_after(
            "e", lambda image: _tofu_plate_state(image)[1] == index, f"未确认第 {index} 块油豆腐落盘",
        )
        _save_sample(snapshot[1][0], directory / f"recipe-tofu-{index}.jpg")
    if _send_checked(foreground, "press_key", "space", wait_time=.085) is False:
        raise _PageActionUnconfirmed("豆豆豆教学未能添加白巧片")
    time.sleep(.35)
    snapshot = capture_game()
    if snapshot[0] != hwnd:
        raise RuntimeError("游戏窗口已变化，已停止教学操作")
    if not _tofu_intro_order(snapshot[1][0]):
        raise _PageActionUnconfirmed("豆豆豆教学的订单已变化")
    _drag(snapshot, PREP_PLATE, (.57, .445), duration=.3)
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        time.sleep(.18)
        other, (image, _, _) = capture_game()
        if other != hwnd:
            raise RuntimeError("游戏窗口已变化，已停止教学操作")
        if not _tofu_intro_order(image) and _tofu_plate_state(image)[1] == 0:
            _save_sample(image, directory / "recipe-tofu-served.jpg")
            return
    raise _PageActionUnconfirmed("游戏未确认豆豆豆教学出餐")


def _upgrade_shop(log, directory: Path | None = None, status: dict | None = None) -> None:
    """每次选择可支付的最低价升级，资金不足时正常返回。

    status 传入字典时，写入 status["maxed"]：最后一次读到「已满级」的设备名。
    """
    shots = 0

    def keep(image, reason):
        # 每次在店铺做决定时留一张截图，余额或价格读错时可以直接对照。
        nonlocal shots
        if directory is not None:
            shots += 1
            _save_sample(image, directory / f"shop-{shots:02d}-{reason}.jpg")

    def shop_frame():
        snapshot = capture_game()
        if "店铺升级" not in _read_label(snapshot[1][0], SHOP_TITLE):
            raise _PageActionUnconfirmed("店铺页面已变化")
        return snapshot

    def leave_shop(reason):
        log(reason)
        _click(shop_frame(), (.966, .061))
        time.sleep(.8)

    def stable_offers():
        # 进店和刚升级完时，入场横幅、金币数字和标签都有动画。
        # 间隔约 0.4 秒连续三次读到相同的余额和价格表才采用，最多等约 4 秒。
        history = []
        image = None
        for _ in range(10):
            image = shop_frame()[1][0]
            maxed = set()
            history.append((_number(_read_label(image, SHOP_BALANCE)), _shop_offers(image, maxed)))
            if status is not None:
                status["maxed"] = maxed
            if len(history) >= 3 and history[-1] == history[-2] == history[-3]:
                break
            time.sleep(.4)
        keep(image, "prices")
        return history[-1]

    def open_detail(item, price):
        """点开要买的设备，确认详情里的名称、价格和「升级」按钮都对得上。"""
        title = button = ""
        detail_price = None
        for _ in range(2):
            _click(shop_frame(), item.point)
            deadline = time.monotonic() + 2
            previous = None
            while time.monotonic() < deadline:
                time.sleep(.15)
                selected = capture_game()
                image = selected[1][0]
                title = _read_label(image, SHOP_DETAIL_TITLE)
                if not any(alias in title for alias in item.aliases) or any(word in title for word in item.excludes):
                    previous = None
                    continue
                detail_price = _number(_read_label(image, SHOP_DETAIL_PRICE))
                button = _read_label(image, SHOP_DETAIL_BUTTON)
                current = (detail_price, button)
                price_matches = detail_price == price if price is not None else detail_price is not None
                if current == previous and price_matches and "升级" in button and "不可" not in button:
                    return selected, title, detail_price
                previous = current
        log(
            f"跳过 {item.name}：店铺页显示 {price or '价格未读出'} 可升级，但点开后没有确认到对应的升级按钮"
            f"（详情标题 {title or '无'}，价格 {detail_price}，按钮 {button or '无'}）"
        )
        return None

    def label_state(image, item):
        # 比较解析后的价格和亮暗，而不是原始文字，避免 OCR 多读一个符号就误判为「已变化」。
        return _shop_label_price(_read_label(image, item.label)), _shop_label_lit(image, item.label)

    skipped = set()
    for _ in range(12):
        balance, offers = stable_offers()
        # 两层判断：金币数字够，或者游戏把这台设备的标签点亮（游戏自己判断钱够）。任一成立就尝试。
        # 余额数字读错时，标签亮起仍能兜底；真买不起时游戏不会扣钱，下面的扣款确认会发现并停止。
        candidates = [
            (price, item, lit) for price, item, lit in offers
            if item.name not in skipped and (lit or (balance is not None and price is not None and price <= balance))
        ]
        summary = "、".join(
            f"{item.name} {price if price is not None else '?'}{'（标签亮起）' if lit else ''}"
            for price, item, lit in offers
        ) or "无"
        if not candidates:
            if balance is None:
                leave_shop(f"没有读出金币余额，标签也都没有亮起；可升级设备：{summary}，继续活动")
            else:
                leave_shop(f"金币 {balance}，可升级设备：{summary}；没有买得起的升级，继续活动")
            return
        price, item, lit = candidates[0]
        if lit and (balance is None or price is None or price > balance):
            log(f"金币读数 {balance} 显示买不起{item.name}，但游戏已点亮它的标签，以游戏提示为准继续尝试")
        log(f"金币 {balance}，可升级设备：{summary}；先升级最便宜的{item.name}")
        detail = open_detail(item, price)
        if detail is None:
            skipped.add(item.name)
            continue
        selected, title, price = detail
        before = label_state(selected[1][0], item)
        _click(selected, (.535, .496))
        deadline = time.monotonic() + 4
        while True:
            time.sleep(.2)
            image = shop_frame()[1][0]
            new_balance = _number(_read_label(image, SHOP_BALANCE))
            # 扣款确认也有两层：余额正好减少了价格，或者这台设备的标签变了（价格变成下一级、变暗或满级）。
            paid = balance is not None and new_balance == balance - price
            changed = label_state(image, item) != before
            if paid or changed or time.monotonic() >= deadline:
                break
        if not (paid or changed):
            keep(image, "unconfirmed")
            leave_shop(
                f"点了升级但没有确认{title}升级成功（原余额 {balance}，价格 {price}，当前余额 {new_balance}，标签没有变化），"
                "本次停止购买"
            )
            return
        evidence = "余额已扣除" if paid else "设备标签已变化"
        log(f"已升级{title}，花费 {price}，剩余 {new_balance}（{evidence}）")
    leave_shop("本次升级检查达到上限，继续活动")


def identify_page(image) -> KitchenPage:
    """只读取画面，识别当前页面和画面上可以确认的操作。"""
    friend_intro = "友人来访" in _read_label(image, FRIEND_INTRO_TITLE)
    if is_kitchen_exit_prompt(image):
        return KitchenPage("退出经营提示", "resume-after-exit-prompt")
    if _is_progress_popup(image):
        return KitchenPage("赶稿进度提示", "close-progress")
    prompt = _read_label(image, UPGRADE_PROMPT)
    if "可升级" in prompt and ("经营" in prompt or "营业" in prompt):
        direct = _read_label(image, (.32, .59, .47, .65))
        start = "prompt-continue" if "直接经营" in direct or "直接营业" in direct else None
        return KitchenPage("升级提醒", start, can_upgrade="店铺升级" in _read_label(image, (.54, .59, .68, .65)))
    result = _read_label(image, RESULT_LABEL)
    if "挑战成功" in result or "经营成功" in result:
        button = _read_label(image, (.46, .86, .54, .93))
        if "继续" in button:
            return KitchenPage("经营成功", "result-success")
        # 神的甜品店主题店的结算页没有「继续」，只有左「重新挑战」、右「返回」：点返回。
        if "返回" in _read_label(image, (.53, .875, .68, .925)):
            return KitchenPage("经营成功", "result-success", click=(.607, .9))
        return KitchenPage("经营成功")
    if "挑战失败" in result:
        button = _read_label(image, RETRY_LABEL)
        target = _known_goal(_score_target(_read_label(image, RESULT_SCORE)))
        return KitchenPage("经营失败", "result-retry" if "重新挑战" in button else None, target)
    guide = _recipe_guide_page(image)
    if guide is not None:
        page, count = guide
        action = f"recipe-guide-{page}" if page < count else None
        if page == count and "关闭" in _read_label(image, RECIPE_GUIDE_CLOSE):
            action = "close-recipe-guide"
        return KitchenPage(f"菜谱说明 {page}/{count}", action, guide_page=page)
    if friend_intro:
        if "火爆" in _read_label(image, HEAT_INTRO_RULE):
            return KitchenPage("火爆教学", "heat-intro")
        if _tofu_intro_order(image) and _read_label(image, TOFU_KEY_LABEL) == "E":
            return KitchenPage("豆豆豆教学", "tofu-intro", 3300)
        fish_prompt = _read_label(image, (.40, .52, .64, .61))
        if "烤盘" in _read_label(image, (.32, .60, .55, .68)) or "趁热" in fish_prompt or "熟了" in fish_prompt:
            return KitchenPage("鲷鱼烧教学", "fish-intro", 1200)
        step = identify_intro_step(image)
        if step is not None:
            return KitchenPage("首单制作教学", f"first-intro-{step}", chapter=1)
        return KitchenPage("友人来访")
    if is_open_kitchen(image):
        target = _score_target(_read_label(image, LIVE_SCORE)) or _score_target(_read_label(image, LIVE_SCORE_WIDE))
        if target not in KNOWN_GOALS:
            # 分隔符和右侧图标会干扰 OCR，单独截取目标数字复核。
            goal = _read_label(image, LIVE_GOAL)
            if goal.isdigit() and int(goal) in KNOWN_GOALS:
                target = int(goal)
            elif goal == "1400" and _read_label(image, (.870, .037, .91, .088)) == "400":
                # 首关实拍里斜线被读作 1，再只读它右侧的三个数字。
                target = 400
        return KitchenPage("营业中", "run-shift", _known_goal(target))
    if "神人点评" in _read_label(image, (.17, .09, .26, .15)):
        if len(_read_label(image, (.60, .70, .88, .79))) >= 3:
            return KitchenPage("神人点评", "review-option")
        return KitchenPage("神人点评", "review-return" if "返回" in _read_label(image, (.69, .79, .79, .86)) else None)
    if "解锁新漫画" in _read_label(image, COMIC_TITLE):
        if "涂抹绘制" in _read_label(image, COMIC_DRAW):
            return KitchenPage("解锁新漫画", "comic-draw")
        return KitchenPage("解锁新漫画", "comic-done" if "完成" in _read_label(image, COMIC_DONE) else None)
    if "店铺升级" in _read_label(image, SHOP_TITLE):
        return KitchenPage("店铺升级", "shop")
    if "开店酬劳" in _read_label(image, REWARD_LIST_TITLE):
        return KitchenPage("开店酬劳", "close-reward-list")
    if "欢闹厨房" in _read_label(image, HOME_TITLE):
        label = _read_label(image, HOME_ACTION)
        action = None
        if "进入剧情" in label:
            action = "enter-story"
        elif "开始营业" in label or "开始经营" in label:
            action = "open-briefing"
        can_upgrade = "店铺升级" in _read_label(image, HOME_UPGRADE) and "可升级" in _read_label(image, HOME_CAN_UPGRADE)
        if "神的甜品店" in _read_label(image, THEME_BANNER):
            # 主题店不管以前有没有记录，每次运行脚本都要营业一轮；是否结束由流程按本次营业结果决定。
            return KitchenPage("主题店主页", action, can_upgrade=can_upgrade)
        chapter = re.search(r"第([1-4])话", _read_label(image, HOME_CHAPTER))
        return KitchenPage("活动主页", action, can_upgrade=can_upgrade, chapter=int(chapter.group(1)) if chapter else None)
    if "今日经营目标" in _read_label(image, BRIEFING_TITLE):
        label = _read_label(image, BRIEFING_START_LABEL)
        target = _known_goal(_number(_read_label(image, BRIEFING_TARGET)))
        action = "begin-shift" if "开始营业" in label or "开始经营" in label else None
        chapter = re.fullmatch(r"([1-4])-1", _read_label(image, BRIEFING_FIRST_CARD))
        # 第一话只有两张卡片，1-1 位于中央偏左。
        if target == 400 and _read_label(image, (.410, .120, .472, .189)) == "1-1":
            return KitchenPage("今日经营目标", action, target, chapter=1)
        return KitchenPage("今日经营目标", action, target, chapter=int(chapter.group(1)) if chapter else None)
    return KitchenPage("未识别画面")


@cache
def _dialog_template(path: str):
    if getattr(sys, "frozen", False):
        root = Path(sys.executable).resolve().parent
    else:
        root = Path(__file__).resolve().parents[1]
    return ImageUtils.read_image(root / path)


def _has_dialog_controls(image: Image.Image) -> bool:
    for crop, templates, threshold in (
        (Crop.DIALOG_START, Img.START, Threshold.START_MATCH),
        (Crop.DIALOG_CONTINUE, (Img.CONTINUE,), Threshold.CONTINUE_MATCH),
        (Crop.DIALOG_HIDE, (Img.HIDE,), Threshold.HIDE_MATCH),
    ):
        x, y, w, h = crop
        box = (
            round(x * image.width), round(y * image.height),
            round((x + w) * image.width), round((y + h) * image.height),
        )
        # 沿用剧情识别的 1080p 模板，仅缩放原截图上对应的小区域。
        region = image.crop(box).resize((round(w * 1920), round(h * 1080)), Image.Resampling.BILINEAR)
        pixels = cv2.cvtColor(np.asarray(region.convert("RGB")), cv2.COLOR_RGB2BGR)
        for path in templates:
            score, _ = ImageUtils.scale_and_match_template(pixels, _dialog_template(path))
            if score >= threshold:
                return True
    return False


def _current_page(image) -> KitchenPage:
    page = identify_page(image)
    if page.name in ("活动主页", "未识别画面"):
        guide_action = identify_home_guide(image)
        if guide_action is not None:
            return KitchenPage("首次开业指引", guide_action, chapter=1)
    if page.name == "未识别画面" and (_has_dialog_controls(image) or _story_skip_confirm(image)):
        return KitchenPage("剧情对话", "story")
    return page


PAGE_CLICKS = {
    **HOME_GUIDE_POINTS,
    "close-reward-list": (.782, .270),
    "close-progress": (.5, .89),
    "prompt-shop": (.61, .622),
    "prompt-continue": (.39, .622),
    "result-success": (.5, .9),
    "result-retry": (.607, .9),
    "resume-after-exit-prompt": (.39, .62),
    "heat-intro": (.52, .14),
    "close-recipe-guide": (.5, .823),
    "review-option": (.74, .75),
    "review-return": (.74, .825),
    "comic-done": (.5, .86),
    "open-shop": (.664, .70),
    "enter-story": (.85, .71),
    "open-briefing": (.85, .71),
    "begin-shift": (.5, .857),
}


@contextmanager
def fast_input():
    """厨房期间关掉 pyautogui 每次按下/松开后默认的 0.1 秒停顿。

    不关的话每按一个键要约 0.25 秒，一份芭菲光按键就多花一秒多，补货、搅拌和出餐也一起变慢。
    源码调试入口和主程序 `main.py kitchen` 都必须经过这里。
    """
    import pyautogui

    previous = pyautogui.PAUSE
    pyautogui.PAUSE = 0
    try:
        yield
    finally:
        pyautogui.PAUSE = previous


def run_flow(directory: Path, *, max_minutes: int = 30, wait_for_game: int = 30, echo=None) -> bool:
    """连续经营到终局，再到「神的甜品店」营业一轮。

    返回 True 表示全部完成；返回 False 表示主线已完成，但没能自动完成神的甜品店这一轮，
    调用方应按未完成处理。无法继续时抛出 RuntimeError。
    echo 接收给用户看的进度。主程序传入日志模块，图形界面才能按「时间 | 级别」显示；
    不传时（源码调试）照旧带秒数直接打印。
    """
    directory.mkdir(parents=True, exist_ok=True)
    start = time.monotonic()
    def log(message: str) -> None:
        line = f"{time.monotonic() - start:.1f}s {message}"
        with (directory / "flow.log").open("a", encoding="utf-8") as output:
            output.write(line + "\n")
        if echo is None:
            print(line, flush=True)
        else:
            echo(message)

    last_action = None
    retry_intro_at = 0.0
    last_page = None
    attempts = Counter()
    expected_result = None
    retry_counted = False
    stalled_since = None
    failed = 0
    interrupted = 0
    rounds = 0
    story_count = 0
    final_shift_cleared = False
    # 本局是否已由 run_shift 正常返回成功并记过账；结算页据此补记，避免重复或漏记。
    shift_success_recorded = False
    # 成功的这一局不知道是哪一关时，由随后的剧情是否出现终局尾声来确认是否通关。
    cleared_unknown = False
    theme_visited = False
    # 本次运行在主题店成功营业的轮数；只认这次运行的结果，不看游戏里以前的记录。
    in_theme = False
    theme_rounds = 0
    shop_checked = False
    # 进过店铺时记下哪些设备已满级；没进过时由营业中自动判断。
    shop_status = {}
    target = None
    chapter = None
    opening = False
    fish_intro_done = False
    uncertain_since = time.monotonic()
    foreground_lost_since = None
    recovery_budget = max(1, min(wait_for_game, 60))

    recovered_at = None

    def recover_game(error):
        nonlocal foreground_lost_since, uncertain_since, recovered_at
        # 连续失焦预算按不含暂停的时钟计算：失焦期间用户点了暂停，暂停多久都不会被算成失焦超时。
        now = _work_clock()
        # 只限制连续失焦：上次恢复后游戏已在前台正常运行一阵（例如营业了好几分钟），这次按新的一次计时；
        # 恢复后很快又失焦或被遮挡，仍累计在同一次里，避免弹窗反复遮挡时无限等待。
        if foreground_lost_since is None or (
            recovered_at is not None and now - recovered_at >= FOREGROUND_STABLE_SECONDS
        ):
            foreground_lost_since = now
        remaining = recovery_budget - (now - foreground_lost_since)
        if remaining <= 0:
            raise RuntimeError(
                f"游戏窗口连续 {recovery_budget} 秒失焦或被其他窗口遮挡，已停止输入；请关闭弹窗后重新运行"
            ) from error
        points = (error.screen_point,) if isinstance(error, GameObscured) else ()
        try:
            snapshot = _wait_for_game(remaining, required_points=points)
        except GameNotForeground as wait_error:
            raise RuntimeError(
                f"游戏窗口连续 {recovery_budget} 秒失焦或被其他窗口遮挡，已停止输入；请关闭弹窗后重新运行"
            ) from wait_error
        uncertain_since = time.monotonic()
        recovered_at = _work_clock()
        return snapshot

    pause_mark = paused_seconds()
    # 暂停时长不计入经营总时限。
    while time.monotonic() - start - (paused_seconds() - pause_mark) < max_minutes * 60:
        if _wait_out_pause():
            # 暂停期间阻塞在这里，不截图也不计入等待和重试；恢复后重新识别当前页面。
            uncertain_since = time.monotonic()
            stalled_since = None
            continue
        try:
            snapshot = capture_game()
        except GameNotForeground as error:
            log("游戏暂时失焦或被弹窗遮挡，等待恢复")
            snapshot = recover_game(error)
        image = snapshot[1][0]
        page = _current_page(image)
        if page.chapter is not None:
            if chapter is not None and chapter != page.chapter:
                interrupted = 0
            chapter = page.chapter
        if page != last_page:
            log(f"当前页面：{page.description()}")
            last_page = page

        action = page.action
        # 主题店结算后先显示约 1 秒普通活动主页才换成主题店主页，以前在这一秒里又开了一班。
        # 本次已在主题店营业成功，回到任一主页就结束。
        if theme_rounds and page.name in ("活动主页", "主题店主页"):
            log("本次已在「神的甜品店」完成一轮营业，结束活动")
            return True
        if page.name == "主题店主页":
            in_theme = True
        if page.name in ("活动主页", "主题店主页") and page.can_upgrade and not shop_checked:
            action = "open-shop"
        elif page.name == "升级提醒" and page.can_upgrade and not shop_checked:
            action = "prompt-shop"
        elif action == "fish-intro" and fish_intro_done:
            action = None
        elif action == "run-shift":
            target = target or page.target

        if action is not None and action == expected_result:
            # 营业和流程均已确认同一次结算，下一轮才能重新计算操作次数。
            attempts.clear()
            expected_result = None
            retry_counted = False
            stalled_since = None
        if action and action.startswith("first-intro-") and action == last_action and time.monotonic() < retry_intro_at:
            time.sleep(.08)
            continue
        if action is not None and attempts[action] >= 3:
            if stalled_since is None:
                stalled_since = time.monotonic()
                log(f"操作 {action} 已执行三次，等待画面自行切换")
            if time.monotonic() - stalled_since >= 5:
                _save_sample(image, directory / "stalled-page.jpg")
                raise RuntimeError(f"当前页面：{page.description()}，反复执行 {action} 仍未确认进展，已保存截图")
            time.sleep(.35)
            continue
        if action is None:
            if time.monotonic() - uncertain_since > (30 if opening else 20):
                _save_sample(image, directory / "unknown-page.jpg")
                raise RuntimeError(f"当前页面：{page.description()}，等待可执行操作超时，已保存截图")
            time.sleep(.25 if opening else .4)
            continue
        if interrupted >= 2 and (
            action == "begin-shift" or (page.name == "主题店主页" and action == "open-briefing")
        ):
            if page.target is not None and target is not None and page.target != target:
                interrupted = 0
            else:
                _save_sample(image, directory / "interrupted-restart.jpg")
                raise RuntimeError("同一关连续两次营业中断且未确认结算，已暂停重新开局，诊断截图已保存")

        action_succeeded = False
        try:
            if action in PAGE_CLICKS:
                if action == "result-retry" and not retry_counted and failed >= 2:
                    raise RuntimeError("连续两次重试未通过，已停止重试")
                _click(snapshot, page.click or PAGE_CLICKS[action])
                if action == "result-success":
                    if not shift_success_recorded:
                        # 营业途中失焦或被打断，但结算页显示成功：在这里补记终局通关和主题店轮次。
                        if target == 18888:
                            final_shift_cleared = True
                        if in_theme:
                            theme_rounds += 1
                    # 这一局不知道是哪一关（直接接管结算页，或营业时没读出目标数字）：接下来的剧情若出现
                    # 已核对的终局尾声，就据此确认通关；知道关卡时仍只认终局目标。
                    cleared_unknown = target is None
                    shift_success_recorded = False
                    failed = 0
                    interrupted = 0
                    shop_checked = False
                    target = None
                    opening = False
                    fish_intro_done = False
                elif action == "result-retry":
                    shift_success_recorded = False
                    target = page.target or target
                    if not retry_counted:
                        failed += 1
                        retry_counted = True
                    interrupted = 0
                    opening = True
                    fish_intro_done = False
                elif action == "begin-shift":
                    target = page.target
                    opening = True
                    fish_intro_done = False
            elif action.startswith("recipe-guide-"):
                _click(snapshot, (.958, .47))
                opening = True
            elif action == "shop":
                log("进入店铺，检查可升级设备")
                _upgrade_shop(log, directory, shop_status)
                shop_checked = True
                if shop_status.get("maxed"):
                    log("已满级设备：" + "、".join(sorted(shop_status["maxed"])))
                if AUTO_RESTOCK_EQUIPMENT <= shop_status.get("maxed", set()) and shop_status.get("auto_restock") is False:
                    # 之前营业时确认过要手动补货，现在店铺显示已满级：下一班重新按自动补货处理。
                    del shop_status["auto_restock"]
            elif action.startswith("first-intro-"):
                opening = True
                run_intro_step(snapshot, action.removeprefix("first-intro-"))
            elif action == "tofu-intro":
                target = 3300
                opening = True
                _finish_tofu_intro(snapshot, directory)
            elif action == "fish-intro":
                target = 1200
                opening = True
                finish_fish_intro(snapshot)
                fish_intro_done = True
            elif action == "run-shift":
                opening = False
                rounds += 1
                # 先清掉上一局的记账：本局若中途抛出异常，结算页要按未记账处理。
                shift_success_recorded = False
                success = run_shift(
                    directory / f"shift-{rounds:02d}", single_order=False,
                    target=target, third=chapter == 3, detect_stations=True,
                    fish_maxed="鲷鱼烧" in shop_status.get("maxed", ()), echo=echo,
                    # 店铺显示补货设备都已满级，或之前的营业已确认按 R 进不了补货页：由游戏自动补货。
                    auto_restock=shop_status.get(
                        "auto_restock", AUTO_RESTOCK_EQUIPMENT <= shop_status.get("maxed", set()),
                    ),
                    learned=shop_status,
                )
                interrupted = 0
                expected_result = "result-success" if success else "result-retry"
                shift_success_recorded = bool(success)
                if success and in_theme:
                    theme_rounds += 1
                if success and target == 18888:
                    final_shift_cleared = True
                elif not success:
                    log("本局未达成目标，等待结算")
            elif action == "comic-draw":
                _drag(snapshot, (.25, .47), (.75, .47))
            elif action == "story":
                story_count += 1
                # 剧情途中暂停会抛出 _PausedAction，恢复后重新进入剧情；所以等剧情正常结束后才清掉「关卡未知」。
                epilogue = advance_story(
                    directory / f"story-{story_count:02d}", final_shift_cleared=final_shift_cleared or cleared_unknown,
                    recover=recover_game,
                )
                cleared_unknown = False
                if epilogue:
                    final_shift_cleared = True
                    if theme_visited:
                        if theme_rounds:
                            log("欢闹厨房终局已通过，结束经营")
                            return True
                        log("欢闹厨房终局已通过，但没有在「神的甜品店」完成营业，请手动和幻太子对话后营业一轮")
                        return False
                    # 终局后还差两步才能拿满奖励：和幻太子对话，再在「神的甜品店」营业一轮。
                    theme_visited = True
                    log("欢闹厨房终局已通过，前往「神的甜品店」和幻太子对话并营业一轮")
                    from tools.kitchen_entry import enter_kitchen
                    try:
                        enter_kitchen(directory / "theme-entry", wait_for_game=wait_for_game, log=log, max_seconds=180)
                    except RuntimeError as error:
                        log(f"未能自动进入神的甜品店：{error}。主线已完成，请手动和幻太子对话后营业一轮")
                        return False
            action_succeeded = True
        except GameNotForeground as error:
            log("操作期间窗口失焦或被弹窗遮挡，等待恢复")
            recover_game(error)
            continue
        except _PausedAction:
            # 暂停不是操作失败：不计入同一操作的重试次数，恢复后重新识别。
            uncertain_since = time.monotonic()
            continue
        except _PageActionUnconfirmed as error:
            log(f"{error}，重新识别当前页面")
        except ShiftInterrupted as error:
            interrupted += 1
            log(f"{error}，重新识别当前页面")

        if page.guide_page is not None and action != last_action:
            _save_sample(image, directory / f"recipe-guide-{page.guide_page}.jpg")
        attempts[action] += 1
        stalled_since = None
        uncertain_since = time.monotonic()
        if action_succeeded:
            foreground_lost_since = None
        last_action = action
        log(action)
        if action.startswith("first-intro-"):
            # 新提示一出现即可按键；同一提示仍在退场时不重复发键。
            retry_intro_at = time.monotonic() + .65
            time.sleep(.10)
        else:
            time.sleep(.6)
    raise RuntimeError("活动流程达到时限")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="欢闹厨房活动连续经营")
    parser.add_argument("--sample-dir", type=Path, help="诊断画面和经营记录目录")
    parser.add_argument("--identify-page", action="store_true", help="只识别当前前台游戏页面，不执行点击")
    parser.add_argument("--resume-kitchen-story", action="store_true", help="从已知属于欢闹厨房的剧情对话继续")
    parser.add_argument("--wait-for-game", type=int, choices=range(61), default=30, metavar="0-60")
    parser.add_argument("--max-minutes", type=int, choices=range(1, 121), default=30, metavar="1-120")
    arguments = parser.parse_args(argv)
    if sys.platform != "win32":
        parser.error("目前只支持 Windows 本地游戏窗口")
    from tools.kitchen_entry import ENTRY_NAMES, enter_kitchen, inspect_entry

    if arguments.identify_page:
        try:
            _, (image, _, _) = _wait_for_game(arguments.wait_for_game)
            description = ENTRY_NAMES.get(inspect_entry(image).kind) or _current_page(image).description()
            print(f"当前页面：{description}", flush=True)
        except (OSError, RuntimeError, ValueError) as error:
            print(str(error), file=sys.stderr, flush=True)
            return 1
        return 0
    if arguments.sample_dir is None:
        parser.error("连续经营需要 --sample-dir")
    from utils.admin import is_user_admin
    if not is_user_admin():
        print("请以管理员身份运行源码以操作游戏", file=sys.stderr)
        return 1
    from module.ocr import ocr  # 先初始化 OCR，避免营业后启动占用时间

    _ = ocr
    try:
        with fast_input():
            enter_kitchen(arguments.sample_dir / "entry", wait_for_game=arguments.wait_for_game,
                          resume_story=arguments.resume_kitchen_story)
            completed = run_flow(arguments.sample_dir, max_minutes=arguments.max_minutes,
                                 wait_for_game=arguments.wait_for_game)
    except (OSError, RuntimeError, ValueError) as error:
        arguments.sample_dir.mkdir(parents=True, exist_ok=True)
        (arguments.sample_dir / "error.txt").write_text(str(error), encoding="utf-8")
        try:
            _save_sample(capture_game()[1][0], arguments.sample_dir / "error.jpg")
        except (OSError, RuntimeError, ValueError):
            pass
        print(str(error), file=sys.stderr, flush=True)
        return 1
    return 0 if completed else 1


if __name__ == "__main__":
    # 各工作台通过包名导入本模块，一律使用同一组操作与异常类型。
    from tools.kitchen_flow import main as kitchen_main
    raise SystemExit(kitchen_main())
