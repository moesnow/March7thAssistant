"""欢闹厨房活动流程的源码调试入口。"""
from __future__ import annotations

import argparse
import re
import sys
import time
from collections import Counter
from dataclasses import dataclass
from functools import cache
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

from utils.image_utils import ImageUtils
from tools.kitchen_home_guide import HOME_GUIDE_POINTS, identify_home_guide
from tools.kitchen_intro import identify_intro_step, run_intro_step
from tools.kitchen import (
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
)


HOME_TITLE = (.045, .03, .205, .09)
HOME_ACTION = (.74, .59, .86, .66)
HOME_UPGRADE = (.60, .61, .71, .69)
HOME_CAN_UPGRADE = (.595, .77, .685, .82)
SHOP_TITLE = (.04, .04, .12, .10)
SHOP_BALANCE = (.875, .035, .925, .085)
SHOP_DETAIL_TITLE = (.42, .11, .62, .19)
SHOP_DETAIL_PRICE = (.405, .475, .455, .52)
SHOP_DETAIL_BUTTON = (.51, .47, .57, .52)
SHOP_DETAIL_STATUS = (.31, .468, .69, .525)
COMIC_TITLE = (.42, .11, .62, .19)
COMIC_DRAW = (.35, .41, .63, .56)
COMIC_DONE = (.46, .82, .54, .89)
BRIEFING_TARGET = (.61, .43, .69, .52)
BRIEFING_TITLE = (.434, .365, .572, .425)
BRIEFING_FIRST_CARD = (.294, .11, .38, .205)
HOME_CHAPTER = (.635, .298, .784, .355)
THEME_BANNER = (.657, .293, .905, .355)
THEME_RECORD = (.60, .439, .96, .493)
THEME_ROUND_COUNT = (.895, .749, .94, .829)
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

    def description(self) -> str:
        details = f"，营业目标 {self.target}" if self.target is not None else ""
        if self.chapter is not None:
            details += f"，第{self.chapter}话"
        return self.name + details

# 逐个打开可升级设备的详情，从详情读取按钮状态和独立显示的价格。
SHOP_ITEMS = (
    ("冰淇淋机", (.072, .89), ("冰淇淋机",)),
    ("餐盘", (.375, .89), ("盘",)),
    ("草莓和蓝莓", (.84, .89), ("草莓", "蓝莓")),
    ("垃圾糕", (.89, .67), ("垃圾糕",)),
    ("二维马白巧牌", (.64, .89), ("白巧牌", "二维马")),
    ("鲷鱼烧", (.145, .68), ("鲷鱼",)),
)

def _number(text: str) -> int | None:
    match = re.search(r"\d+", text)
    return int(match.group()) if match else None


def _score_target(text: str) -> int | None:
    match = re.search(r"[/／](\d+)\D*$", text)
    return int(match.group(1)) if match else None


class _PageActionUnconfirmed(RuntimeError):
    """操作未确认，回到页面识别后再决定是否需要重试。"""


def _click(snapshot, point) -> None:
    import win32gui
    from module.automation import auto

    hwnd, (image, region, scale) = snapshot
    if win32gui.GetForegroundWindow() != hwnd:
        raise GameNotForeground("游戏窗口不在前台，已停止操作")
    auto.screenshot, auto.screenshot_pos, auto.screenshot_scale_factor = image, region, scale
    (screen_point,) = auto._window_points(point)
    if win32gui.GetAncestor(win32gui.WindowFromPoint(screen_point), 2) != hwnd:
        raise GameObscured("游戏窗口在操作位置被其他窗口遮挡", screen_point)
    if not auto.click_element_with_pos((screen_point, screen_point), press_duration=.055):
        raise _PageActionUnconfirmed("点击未发送")


def _drag(snapshot, start, end, duration=.35) -> None:
    import win32gui
    from module.automation import auto

    hwnd, (image, region, scale) = snapshot
    if win32gui.GetForegroundWindow() != hwnd:
        raise GameNotForeground("游戏窗口不在前台，已停止操作")
    auto.screenshot, auto.screenshot_pos, auto.screenshot_scale_factor = image, region, scale
    for screen_point in auto._window_points(start, end):
        if win32gui.GetAncestor(win32gui.WindowFromPoint(screen_point), 2) != hwnd:
            raise GameObscured("游戏窗口在拖拽路径被其他窗口遮挡", screen_point)
    if not auto.drag_mouse(start, end, duration=duration, take_screenshot=False):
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

    def read_after(key, condition, error):
        if win32gui.GetForegroundWindow() != hwnd:
            raise GameNotForeground("新菜谱教学期间游戏窗口不在前台")
        if auto.press_key(key, wait_time=.085) is False:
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
    if win32gui.GetForegroundWindow() != hwnd:
        raise GameNotForeground("新菜谱教学期间游戏窗口不在前台")
    if auto.press_key("space", wait_time=.085) is False:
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


def _upgrade_shop(log) -> None:
    """每次选择可支付的最低价升级，资金不足时正常返回。"""
    def shop_frame():
        snapshot = capture_game()
        if "店铺升级" not in _read_label(snapshot[1][0], SHOP_TITLE):
            raise _PageActionUnconfirmed("店铺页面已变化")
        return snapshot

    def leave_shop(reason):
        log(reason)
        _click(shop_frame(), (.966, .061))
        time.sleep(.8)

    def inspect_item(item, balance):
        name, point, aliases = item
        title = button = ""
        price = None
        for _ in range(2):
            _click(shop_frame(), point)
            deadline = time.monotonic() + 1.5
            previous = None
            while time.monotonic() < deadline:
                time.sleep(.15)
                selected = capture_game()
                image = selected[1][0]
                title = _read_label(image, SHOP_DETAIL_TITLE)
                if not any(alias in title for alias in aliases) or (name == "餐盘" and "烤盘" in title):
                    previous = None
                    continue
                price = _number(_read_label(image, SHOP_DETAIL_PRICE))
                button = _read_label(image, SHOP_DETAIL_BUTTON)
                if price is None:
                    button = _read_label(image, SHOP_DETAIL_STATUS) or button
                current = (button, price)
                if current == previous:
                    if any(word in button for word in ("金币", "满级", "不可升级", "解锁")):
                        return None
                    if price is not None and price > 0:
                        if price > balance:
                            return None
                        if button == "升级":
                            return selected, title, price
                previous = current
        log(f"跳过 {name}，两次读取均未确认详情（{title}，价格 {price}，按钮 {button}）")
        return None

    for _ in range(12):
        balance = _number(_read_label(shop_frame()[1][0], SHOP_BALANCE))
        if balance is None:
            leave_shop("无法读取金币余额，跳过本次升级")
            return
        choices = []
        for item in SHOP_ITEMS:
            detail = inspect_item(item, balance)
            if detail is not None:
                choices.append((detail[2], item))
        if not choices:
            leave_shop("没有可确认且可支付的升级，继续活动")
            return
        choices.sort(key=lambda choice: choice[0])
        log("本轮可升级 " + "、".join(f"{item[0]} {price}" for price, item in choices))
        detail = None
        for price, item in choices:
            detail = inspect_item(item, balance)
            if detail is not None:
                break
        if detail is None:
            leave_shop("没有可再次确认的升级，继续活动")
            return
        selected, title, confirmed_price = detail
        if confirmed_price != price:
            log(f"{title}价格识别从 {price} 变为 {confirmed_price}，重新比价")
            continue
        _click(selected, (.535, .496))
        deadline = time.monotonic() + 4
        while True:
            time.sleep(.2)
            new_balance = _number(_read_label(shop_frame()[1][0], SHOP_BALANCE))
            if new_balance == balance - price or time.monotonic() >= deadline:
                break
        if new_balance != balance - price:
            leave_shop(f"未确认{title}的扣款结果（原余额 {balance}，价格 {price}，当前余额 {new_balance}），本次停止购买")
            return
        log(f"已升级{title}，花费 {price}，剩余 {new_balance}")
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
        return KitchenPage("经营成功", "result-success" if "继续" in button else None)
    if "挑战失败" in result:
        button = _read_label(image, RETRY_LABEL)
        target = _score_target(_read_label(image, RESULT_SCORE))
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
        return KitchenPage("营业中", "run-shift", target)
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
            count = _read_label(image, THEME_ROUND_COUNT)
            if re.fullmatch(r"[1-9]\d*", count):
                return KitchenPage("主题店主页", "theme-complete")
            if "暂无记录" in _read_label(image, THEME_RECORD):
                return KitchenPage("主题店主页", action, can_upgrade=can_upgrade)
            return KitchenPage("主题店主页")
        chapter = re.search(r"第([1-4])话", _read_label(image, HOME_CHAPTER))
        return KitchenPage("活动主页", action, can_upgrade=can_upgrade, chapter=int(chapter.group(1)) if chapter else None)
    if "今日经营目标" in _read_label(image, BRIEFING_TITLE):
        label = _read_label(image, BRIEFING_START_LABEL)
        target = _number(_read_label(image, BRIEFING_TARGET))
        action = "begin-shift" if "开始营业" in label or "开始经营" in label else None
        chapter = re.fullmatch(r"([1-4])-1", _read_label(image, BRIEFING_FIRST_CARD))
        # 第一话只有两张卡片，1-1 位于中央偏左。
        if target == 400 and _read_label(image, (.410, .120, .472, .189)) == "1-1":
            return KitchenPage("今日经营目标", action, target, chapter=1)
        return KitchenPage("今日经营目标", action, target, chapter=int(chapter.group(1)) if chapter else None)
    return KitchenPage("未识别画面")


@cache
def _dialog_template(path: str):
    return ImageUtils.read_image(Path(__file__).resolve().parents[1] / path)


def _has_dialog_controls(image: Image.Image) -> bool:
    from tasks.tool.autoplot._config import Crop, Img, Threshold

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


def run_flow(directory: Path, *, max_minutes: int = 30, wait_for_game: int = 30) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    start = time.monotonic()
    def log(message: str) -> None:
        line = f"{time.monotonic() - start:.1f}s {message}"
        with (directory / "flow.log").open("a", encoding="utf-8") as output:
            output.write(line + "\n")
        print(line, flush=True)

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
    shop_checked = False
    target = None
    chapter = None
    opening = False
    fish_intro_done = False
    uncertain_since = time.monotonic()
    foreground_lost_since = None
    recovery_budget = max(1, min(wait_for_game, 60))

    def recover_game(error):
        nonlocal foreground_lost_since, uncertain_since
        now = time.monotonic()
        if foreground_lost_since is None:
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
        return snapshot

    while time.monotonic() - start < max_minutes * 60:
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
        if action == "theme-complete":
            log("已确认「神的甜品店」主题店经营记录，结束活动")
            return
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
                _click(snapshot, PAGE_CLICKS[action])
                if action == "result-success":
                    failed = 0
                    interrupted = 0
                    shop_checked = False
                    target = None
                    opening = False
                    fish_intro_done = False
                elif action == "result-retry":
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
                _upgrade_shop(log)
                shop_checked = True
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
                success = run_shift(
                    directory / f"shift-{rounds:02d}", single_order=False,
                    target=target, third=chapter == 3, detect_stations=True,
                )
                interrupted = 0
                expected_result = "result-success" if success else "result-retry"
                if success and target == 18888:
                    final_shift_cleared = True
                elif not success:
                    log("本局未达成目标，等待结算")
            elif action == "comic-draw":
                _drag(snapshot, (.25, .47), (.75, .47))
            elif action == "story":
                story_count += 1
                if advance_story(directory / f"story-{story_count:02d}", final_shift_cleared=final_shift_cleared):
                    log("欢闹厨房终局已通过，结束经营")
                    return
            action_succeeded = True
        except GameNotForeground as error:
            log("操作期间窗口失焦或被弹窗遮挡，等待恢复")
            recover_game(error)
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
    import pyautogui
    from module.ocr import ocr  # 先初始化 OCR，避免营业后启动占用时间

    _ = ocr
    try:
        previous_pause = pyautogui.PAUSE
        pyautogui.PAUSE = 0
        try:
            enter_kitchen(arguments.sample_dir / "entry", wait_for_game=arguments.wait_for_game,
                          resume_story=arguments.resume_kitchen_story)
            run_flow(arguments.sample_dir, max_minutes=arguments.max_minutes, wait_for_game=arguments.wait_for_game)
        finally:
            pyautogui.PAUSE = previous_pause
    except (OSError, RuntimeError, ValueError) as error:
        arguments.sample_dir.mkdir(parents=True, exist_ok=True)
        (arguments.sample_dir / "error.txt").write_text(str(error), encoding="utf-8")
        try:
            _save_sample(capture_game()[1][0], arguments.sample_dir / "error.jpg")
        except (OSError, RuntimeError, ValueError):
            pass
        print(str(error), file=sys.stderr, flush=True)
        return 1
    return 0


if __name__ == "__main__":
    # 各工作台通过包名导入本模块，一律使用同一组操作与异常类型。
    from tools.kitchen_flow import main as kitchen_main
    raise SystemExit(kitchen_main())
