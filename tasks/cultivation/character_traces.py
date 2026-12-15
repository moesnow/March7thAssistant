"""角色自动行迹与技能加点模块（独立可调试子任务）。"""

from __future__ import annotations

import re
import time
from typing import Any

from module.automation import auto
from module.logger import log
from module.screen import screen
from tasks.character_export.reader import CharacterReader
from .character_level import find_and_select_character, iter_matching_characters


def _crop(x1: int, y1: int, x2: int, y2: int) -> tuple[float, float, float, float]:
    return (x1 / 1920, y1 / 1080, (x2 - x1) / 1920, (y2 - y1) / 1080)


TRACE_CANVAS_CROP = _crop(280, 120, 1460, 960)
TRACE_ACTION_CROP = _crop(1420, 860, 1890, 1040)
TRACE_COST_CROP = _crop(1420, 680, 1890, 880)
TRACE_LABEL_RE = re.compile(r"^(\d+)\s*/\s*(\d+)$")


def _find_unmaxed_trace_nodes(target_basic: int = 6, target_main: int = 10) -> list[tuple[tuple[float, float], int, int]]:
    """扫描当前行迹画布上的 `当前/上限` 文本节点，返回尚未达标的点击坐标。"""
    auto.take_screenshot(crop=TRACE_CANVAS_CROP)
    auto.perform_ocr()
    left, top, _, _ = auto.screenshot_pos
    nodes: list[tuple[tuple[float, float], int, int]] = []
    for box, (text, _) in (auto.ocr_result or []):
        match = TRACE_LABEL_RE.match((text or "").replace(" ", ""))
        if not match:
            continue
        cur, cap = int(match.group(1)), int(match.group(2))
        target = min(cap, target_basic if cap <= 6 else target_main)
        if cur >= target:
            continue
        cx = left + sum(p[0] for p in box) / len(box)
        cy = top + sum(p[1] for p in box) / len(box) - 36  # 文本在技能图标正下方，上移点击节点圆心
        nodes.append(((cx, cy), cur, target))
    # 优先升级高上限核心技能（战技/终结技/天赋），再升普攻
    nodes.sort(key=lambda item: (-item[2], item[1]))
    return nodes


def upgrade_selected_character_traces(
    *,
    target_basic: int = 6,
    target_main: int = 10,
    max_upgrades: int = 12,
) -> dict[str, Any]:
    """在已选中的角色页打开「行迹」，逐个尝试升级未满级技能节点。"""
    upgraded = 0
    skipped_insufficient = 0

    for _ in range(max_upgrades):
        nodes = _find_unmaxed_trace_nodes(target_basic=target_basic, target_main=target_main)
        if not nodes:
            log.info("当前角色行迹页面未发现待升级的技能节点")
            break
        log.info(f"检测到 {len(nodes)} 个待升级行迹节点：{[(cur, tgt) for _, cur, tgt in nodes]}")

        progressed_in_round = False
        for (cx, cy), cur, target in nodes:
            if upgraded >= max_upgrades:
                break
            if not auto.click_element_with_pos(((cx - 12, cy - 12), (cx + 12, cy + 12))):
                continue
            time.sleep(0.8)

            # 检测按钮本身是否显示「材料不足」（位于 TRACE_ACTION_CROP，无需按 esc，避免退出整个行迹树）
            if auto.find_element("材料不足", "text", crop=TRACE_ACTION_CROP, max_retries=1, include=True):
                skipped_insufficient += 1
                continue

            if auto.click_element(("升级", "激活"), "text", crop=TRACE_ACTION_CROP, max_retries=2, include=True):
                time.sleep(1.0)
                # 确认是否存在弹窗拦截（如信用点/材料不足提示）
                if auto.find_element(("材料不足", "信用点不足"), "text", crop=_crop(600, 320, 1320, 760), max_retries=1, include=True):
                    skipped_insufficient += 1
                    auto.press_key("esc")
                    time.sleep(0.6)
                    continue
                upgraded += 1
                progressed_in_round = True
                log.info(f"行迹/技能加点成功（{cur} -> {cur + 1}/{target}，本角色累计 {upgraded} 次）")
                time.sleep(0.6)
                break

        if not progressed_in_round:
            log.info("当前角色所有待升级行迹均因材料或前置条件限制无法继续，结束本角色行迹培养")
            break

    # 仅在确认仍处于全屏「行迹」子页时按一次 esc 返回角色详情页，避免误退出角色界面
    if auto.find_element("行迹", "text", crop=_crop(0, 0, 260, 120), max_retries=1, include=True):
        auto.press_key("esc")
        time.sleep(0.8)

    return {
        "upgraded": upgraded,
        "skipped_insufficient": skipped_insufficient,
    }


def _needs_trace_upgrade(char: dict[str, Any], target_basic: int = 6, target_main: int = 10) -> bool:
    for skill in char.get("skills") or []:
        if not isinstance(skill, dict):
            continue
        cur = int(skill.get("level") or 0)
        cap = int(skill.get("max_level") or (6 if skill.get("type") in ("普攻", "忆灵技", "忆灵天赋") else 10))
        target = min(cap, target_basic if cap <= 6 else target_main)
        if cur < target:
            return True
    return False


def run_character_traces(
    characters: list[dict[str, Any]],
    *,
    target_basic: int = 6,
    target_main: int = 10,
    max_characters: int = 2,
    max_upgrades_per_character: int = 12,
    reader: CharacterReader | None = None,
) -> list[dict[str, Any]]:
    """对未满技能角色依次执行自动行迹/技能加点。"""
    candidates = [
        c for c in characters
        if _needs_trace_upgrade(c, target_basic=target_basic, target_main=target_main)
    ]
    candidates.sort(key=lambda c: (-int(c.get("level") or 0), str(c.get("name") or "")))
    candidates = candidates[:max(1, int(max_characters))]

    if not candidates:
        log.info("所有角色技能均已达到目标等级，无需自动点行迹")
        return []

    log.hr("角色自动行迹与技能加点", 2)
    results: list[dict[str, Any]] = []
    own_reader = reader is None
    active_reader = reader or CharacterReader()
    try:
        screen.change_to("menu")
        screen.change_to("character")
        target_names = [str(c.get("name") or "").strip() for c in candidates if str(c.get("name") or "").strip()]
        found_names: set[str] = set()
        for name, _summary in iter_matching_characters(active_reader, target_names):
            found_names.add(name)
            log.info(f"开始培养角色行迹：{name}")
            active_reader.open_traces()
            time.sleep(1.0)
            outcome = upgrade_selected_character_traces(
                target_basic=target_basic,
                target_main=target_main,
                max_upgrades=max_upgrades_per_character,
            )
            outcome["name"] = name
            outcome["found"] = True
            results.append(outcome)
            log.info(f"角色 {name} 行迹培养结束：{outcome}")
        for name in target_names:
            if name not in found_names:
                results.append({"name": name, "found": False})
    finally:
        if own_reader:
            active_reader.close()
        try:
            screen.change_to("main")
        except Exception as err:
            log.debug(f"角色行迹培养后返回主界面失败：{err}")
    return results
