"""遗器自动强化与止损培养模块（独立可调试子任务）。

参考 Fribbels 有效词条筛选与分阶止损思路：
- 读取遗器详情区的等级与副词条，统计高价值有效词条数量（双暴、速度、百分比攻击/生命/防御、击破特攻、效果命中、效果抵抗）；
- 在背包-遗器界面对符合条件的 5 星未满级遗器按阶段（+3/+6/+9/+12/+15）点击「强化」→「快捷放入」→「强化」；
- 每次强化后重新评估副词条：若低于设定有效词条门槛，立即止损（可选自动标记弃置，由后续遗器清理自动分解回收）。
"""

from __future__ import annotations

import re
import time
from typing import Any

from module.automation import auto
from module.logger import log
from module.screen import screen
from tasks.base.task_steps import FATAL_GAME_ERRORS


def _crop(x1: int, y1: int, x2: int, y2: int) -> tuple[float, float, float, float]:
    return (x1 / 1920, y1 / 1080, (x2 - x1) / 1920, (y2 - y1) / 1080)


RELIC_DETAIL_CROP = _crop(1340, 120, 1890, 760)
RELIC_HEADER_CROP = _crop(1340, 120, 1890, 210)
RELIC_ENHANCE_BTN_CROP = _crop(1420, 920, 1890, 1040)
ENHANCE_QUICK_ADD_CROP = _crop(1650, 575, 1900, 655)
ENHANCE_SLOTS_CROP = _crop(1475, 645, 1890, 880)
ENHANCE_CONFIRM_CROP = _crop(1420, 920, 1890, 1040)
RELIC_DISCARD_ICON_CROP = _crop(1750, 260, 1885, 340)

# 高价值副词条权重表（仿 Fribbels 通用有效词条权重，小词条权重折半）
GOOD_SUBSTAT_KEYWORDS: dict[str, float] = {
    "暴击率": 1.0,
    "暴击伤害": 1.0,
    "速度": 1.0,
    "击破特攻": 0.85,
    "效果命中": 0.75,
    "效果抵抗": 0.65,
}
PERCENT_STAT_KEYWORDS = ("攻击力", "生命值", "防御力")
MAIN_ONLY_STAT_KEYWORDS = (
    "能量恢复效率",
    "治疗量加成",
    "物理属性伤害提高",
    "火属性伤害提高",
    "冰属性伤害提高",
    "雷属性伤害提高",
    "风属性伤害提高",
    "量子属性伤害提高",
    "虚数属性伤害提高",
    "属性伤害提高",
)


def score_relic_substats(ocr_lines: list[str]) -> dict[str, Any]:
    """根据遗器右侧详情页 OCR 文本解析当前等级与有效副词条评分。"""
    level: int | None = None
    good_count = 0
    weighted_score = 0.0
    matched_stats: list[str] = []

    cleaned_lines = [(raw or "").strip() for raw in (ocr_lines or []) if (raw or "").strip()]
    joined = "\n".join(cleaned_lines)
    lv_match = re.search(r"\+(\d{1,2})", joined)
    if lv_match:
        level = int(lv_match.group(1))

    # 跳过主属性行（含仅主词条属性如能量恢复效率/属性伤/治疗量，始终位于第一条属性），对其余副属性行评分
    seen_stat_lines = 0
    for line in cleaned_lines:
        if "可激活" in line:
            continue
        if seen_stat_lines == 0 and any(k in line for k in MAIN_ONLY_STAT_KEYWORDS):
            seen_stat_lines += 1
            continue
        is_percent = "%" in line
        matched_key = None
        weight = 0.0
        for key, w in GOOD_SUBSTAT_KEYWORDS.items():
            if key in line:
                matched_key = key
                weight = w
                break
        if matched_key is None:
            for key in PERCENT_STAT_KEYWORDS:
                if key in line:
                    matched_key = f"{key}%" if is_percent else key
                    weight = 0.75 if is_percent else 0.25
                    break
        if matched_key is None:
            continue

        seen_stat_lines += 1
        if seen_stat_lines == 1:
            # 第一条通常是主词条，不计入副词条数量
            continue
        matched_stats.append(matched_key)
        weighted_score += weight
        if weight >= 0.75:
            good_count += 1

    return {
        "level": level,
        "good_substats": good_count,
        "weighted_score": round(weighted_score, 2),
        "substats": matched_stats,
        "has_ocr": bool(cleaned_lines),
        "title": cleaned_lines[0] if cleaned_lines else "",
    }


def _is_five_star_relic_selected() -> bool:
    """正向校验右侧详情标题栏呈现五星遗器的金橙色调，无法确认时返回 False 避免强化低星遗器。"""
    shot = auto.take_screenshot(crop=RELIC_HEADER_CROP)
    frame = shot[0] if isinstance(shot, tuple) and shot else None
    if frame is None or not hasattr(frame, "convert"):
        return False
    try:
        import numpy as np
        arr = np.asarray(frame.convert("RGB"), dtype=np.int16)
        r, g, b = arr[:, :, 0], arr[:, :, 1], arr[:, :, 2]
        # 五星遗器标题底色为暖金/琥珀色（高 R、中 G、低 B），与四星紫/三星蓝/二星绿明显区分
        gold_mask = (r >= 135) & (g >= 85) & (b <= 105) & ((r - b) >= 50) & (r > g)
        return float(gold_mask.mean()) >= 0.08
    except Exception:
        return False


def _read_current_relic_info() -> dict[str, Any]:
    auto.take_screenshot(crop=RELIC_DETAIL_CROP)
    auto.perform_ocr()
    lines = [text for _, (text, _) in (auto.ocr_result or [])]
    return score_relic_substats(lines)


def _step_enhance_once() -> bool:
    """在遗器强化页面执行一次「自动置入」→ 确认槽位变化 →「强化」。"""
    before = auto.take_screenshot(crop=ENHANCE_SLOTS_CROP)
    before_frame = before[0].copy() if isinstance(before, tuple) and before and hasattr(before[0], "copy") else None
    if not auto.click_element(("自动置入", "快捷放入", "自动放入", "放入至下一阶段"), "text", crop=ENHANCE_QUICK_ADD_CROP, max_retries=3, include=True):
        return False
    time.sleep(0.8)
    after = auto.take_screenshot(crop=ENHANCE_SLOTS_CROP)
    after_frame = after[0].copy() if isinstance(after, tuple) and after and hasattr(after[0], "copy") else None
    if before_frame is not None and after_frame is not None:
        from tasks.base.list_drag import changed_ratio
        if changed_ratio(before_frame, after_frame) < 0.03:
            return False
    if not auto.click_element("强化", "text", crop=ENHANCE_CONFIRM_CROP, max_retries=3, include=True):
        return False
    time.sleep(1.5)
    # 强化成功后可能弹出新词条/结果提示，点空白关闭
    auto.click_element("点击空白处关闭", "text", crop=_crop(600, 820, 1320, 1050), max_retries=2, include=True)
    time.sleep(0.6)
    return True


def run_relic_enhancement(
    *,
    target_level: int = 15,
    min_good_substats: int = 2,
    max_enhances: int = 3,
    discard_on_bad_roll: bool = False,
) -> dict[str, Any]:
    """在背包-遗器页面自动筛选并分阶强化具备高价值副词条的未满级遗器。"""
    log.hr("遗器自动强化培养", 2)
    enhanced_count = 0
    stopped_loss_count = 0
    unverified_ocr_stops = 0
    scanned = 0
    in_enhance_page = False

    # 左侧遗器网格前 2 排共 8 个格子的 1920x1080 中心坐标
    grid_positions = [
        (170 + col * 145, 220 + row * 175)
        for row in range(2)
        for col in range(6)
    ]

    try:
        screen.change_to("bag_relicset")
        time.sleep(1.0)
        # 背包默认按等级降序（+15 在最前），若检测到降序图标则切换为升序，优先找到 +0 未强化胚子
        descending = auto.find_element("./assets/images/share/synthesis/descend.png", "image", 0.85, crop=_crop(300, 930, 560, 1050))
        if descending and auto.click_element_with_pos(descending):
            log.info("遗器列表已切换为升序，优先扫描未满级遗器")
            time.sleep(0.8)

        # 获取窗口屏幕原点与宽高，将 1920x1080 客户区网格坐标换算为实际屏幕点击坐标
        auto.take_screenshot(crop=(0, 0, 1, 1))
        win_left, win_top, win_w, win_h = getattr(auto, "screenshot_pos", (0, 0, 1920, 1080))
        if not win_w or not win_h:
            win_left, win_top, win_w, win_h = 0, 0, 1920, 1080

        for cx, cy in grid_positions:
            if enhanced_count >= max_enhances:
                break
            scanned += 1
            sx = win_left + cx * win_w / 1920.0
            sy = win_top + cy * win_h / 1080.0
            if not auto.click_element_with_pos(((sx - 20, sy - 20), (sx + 20, sy + 20))):
                continue
            time.sleep(0.6)

            if not _is_five_star_relic_selected():
                log.debug("跳过非五星或无法确认星级的遗器")
                continue

            info = _read_current_relic_info()
            if not info["has_ocr"] or info["level"] is None:
                log.debug("遗器详情 OCR 未读取到有效等级，跳过")
                continue
            if info["level"] >= target_level:
                continue
            if info["good_substats"] < min_good_substats:
                log.debug(f"跳过遗器（+{info['level']}，有效副词条 {info['good_substats']} < {min_good_substats}）")
                continue

            if not auto.click_element("强化", "text", crop=RELIC_ENHANCE_BTN_CROP, max_retries=2, include=True):
                continue
            in_enhance_page = True
            time.sleep(1.0)

            steps_done = 0
            current_level = info["level"]
            relic_title = info["title"]
            this_relic_stopped_loss = False
            for _ in range(5):
                if not _step_enhance_once():
                    log.info("遗器强化材料或信用点不足，结束本次遗器强化")
                    break
                steps_done += 1
                enhanced_count += 1
                after = _read_current_relic_info()
                # 强化后必须读到实际等级上升且副词条完整（五星 +3 及以上必然具备 4 条副词条），否则立刻停止投入且绝不误弃置
                min_expected_substats = 4 if (after["level"] is not None and after["level"] >= 3) else 3
                if (
                    not after["has_ocr"]
                    or after["level"] is None
                    or after["level"] <= current_level
                    or len(after["substats"]) < min_expected_substats
                ):
                    unverified_ocr_stops += 1
                    log.warning(
                        f"遗器强化后未能完整确认结果（level={after['level']}, substats={after['substats']}），停止继续投入且不弃置"
                    )
                    break
                current_level = after["level"]
                log.info(
                    f"遗器强化完成：+{after['level']}，有效副词条 {after['good_substats']}（{after['substats']}）"
                )
                if after["level"] >= target_level or enhanced_count >= max_enhances:
                    break
                # +6 及以上若有效副词条仍不达标，立即止损（仅标记当前这一件）
                if after["level"] >= 6 and after["good_substats"] < min_good_substats:
                    this_relic_stopped_loss = True
                    stopped_loss_count += 1
                    log.info(f"遗器强化止损：+{after['level']} 有效词条不足，停止继续投入")
                    break

            auto.press_key("esc")
            in_enhance_page = False
            time.sleep(0.8)

            # 仅对本件触发止损的遗器执行弃置，且退出强化页后再次核对当前选中项仍为本件
            if discard_on_bad_roll and this_relic_stopped_loss:
                check_back = _read_current_relic_info()
                if check_back["has_ocr"] and check_back["level"] == current_level and (
                    not relic_title or check_back["title"] == relic_title
                ):
                    auto.click_element("弃置", "text", crop=RELIC_DISCARD_ICON_CROP, max_retries=1, include=True)
                else:
                    log.warning("退出强化页后未能确认仍选中同一件遗器，跳过自动弃置")

            if steps_done == 0:
                break

        log.info(f"遗器自动强化结束：扫描 {scanned} 件，强化 {enhanced_count} 次，止损 {stopped_loss_count} 件")
        return {
            "scanned": scanned,
            "enhanced_steps": enhanced_count,
            "stopped_loss": stopped_loss_count,
            "unverified_ocr_stops": unverified_ocr_stops,
        }
    finally:
        if in_enhance_page:
            auto.press_key("esc")
            time.sleep(0.5)
        try:
            screen.change_to("main")
        except FATAL_GAME_ERRORS:
            raise
        except Exception as err:
            log.debug(f"遗器强化后返回主界面失败：{err}")
