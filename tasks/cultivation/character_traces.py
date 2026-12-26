"""角色自动行迹与技能加点模块（独立可调试子任务）。"""

from __future__ import annotations

import re
import time
from typing import Any

from module.automation import auto
from module.logger import log
from module.screen import screen
from tasks.base.task_steps import FATAL_GAME_ERRORS
from tasks.character_export.reader import CharacterReader
from .character_level import _character_identity, find_and_select_character, iter_matching_characters

BASIC_SKILL_TYPES = frozenset({"普攻", "忆灵技", "忆灵天赋"})


def _crop(x1: int, y1: int, x2: int, y2: int) -> tuple[float, float, float, float]:
    return (x1 / 1920, y1 / 1080, (x2 - x1) / 1920, (y2 - y1) / 1080)


TRACE_CANVAS_CROP = _crop(280, 120, 1460, 960)
TRACE_ACTION_CROP = _crop(1420, 860, 1890, 1040)
TRACE_COST_CROP = _crop(1420, 680, 1890, 880)
TRACE_LABEL_RE = re.compile(r"^(\d+)\s*/\s*(\d+)$")


def _target_for_node(
    cur: int,
    cap: int,
    *,
    target_basic: int,
    target_main: int,
    basic_caps: set[int] | None = None,
) -> int:
    """结合导出技能类型判定节点上限，避免星魂加成导致 6/7 普攻被误当成主技能继续升级。"""
    if basic_caps and cap in basic_caps:
        return min(cap, target_basic)
    # 无导出技能元数据时，分母 <= 7（6 或星魂 +1 后的 7）按普攻目标保守封顶，避免超升普攻
    if cap <= 7:
        return min(cap, target_basic)
    return min(cap, target_main)


def _scan_all_trace_nodes() -> list[tuple[tuple[float, float], int, int]]:
    """扫描当前行迹画布上的全部 `当前/上限` 文本节点（含已满级），用于正向核验升级结果。"""
    auto.take_screenshot(crop=TRACE_CANVAS_CROP)
    auto.perform_ocr()
    left, top, _, _ = auto.screenshot_pos
    nodes: list[tuple[tuple[float, float], int, int]] = []
    for box, (text, _) in (auto.ocr_result or []):
        match = TRACE_LABEL_RE.match((text or "").replace(" ", ""))
        if not match:
            continue
        cur, cap = int(match.group(1)), int(match.group(2))
        cx = left + sum(p[0] for p in box) / len(box)
        cy = top + sum(p[1] for p in box) / len(box) - 36  # 文本在技能图标正下方，上移点击节点圆心
        nodes.append(((cx, cy), cur, cap))
    return nodes


def _find_unmaxed_trace_nodes(
    target_basic: int = 6,
    target_main: int = 10,
    *,
    char_skills: list[dict[str, Any]] | None = None,
) -> list[tuple[tuple[float, float], int, int]]:
    """扫描当前行迹画布上的 `当前/上限` 文本节点，返回尚未达标的点击坐标。"""
    basic_caps: set[int] = set()
    for s in (char_skills or []):
        if isinstance(s, dict) and str(s.get("type") or "").strip() in BASIC_SKILL_TYPES:
            cap_val = s.get("max_level")
            if isinstance(cap_val, int):
                basic_caps.add(cap_val)

    nodes: list[tuple[tuple[float, float], int, int]] = []
    for (cx, cy), cur, cap in _scan_all_trace_nodes():
        target = _target_for_node(
            cur, cap, target_basic=target_basic, target_main=target_main, basic_caps=basic_caps
        )
        if cur >= target:
            continue
        nodes.append(((cx, cy), cur, target))
    # 优先升级高上限核心技能（战技/终结技/天赋），再升普攻
    nodes.sort(key=lambda item: (-item[2], item[1]))
    return nodes


def upgrade_selected_character_traces(
    *,
    target_basic: int = 6,
    target_main: int = 10,
    max_upgrades: int = 12,
    char_skills: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """在已选中的角色页打开「行迹」，逐个尝试升级未满级技能节点，仅在确认等级提升后计入成功。"""
    upgraded = 0
    skipped_insufficient = 0
    node_drawer_open = False

    def _close_node_drawer() -> None:
        nonlocal node_drawer_open
        if node_drawer_open:
            auto.press_key("esc")
            time.sleep(0.8)
            node_drawer_open = False

    try:
        for _ in range(max_upgrades):
            nodes = _find_unmaxed_trace_nodes(
                target_basic=target_basic, target_main=target_main, char_skills=char_skills
            )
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
                node_drawer_open = True
                time.sleep(0.8)

                # 检测按钮本身是否显示「材料不足」（位于 TRACE_ACTION_CROP）
                if auto.find_element("材料不足", "text", crop=TRACE_ACTION_CROP, max_retries=1, include=True):
                    skipped_insufficient += 1
                    _close_node_drawer()
                    continue

                if auto.click_element(("升级", "激活"), "text", crop=TRACE_ACTION_CROP, max_retries=2, include=True):
                    time.sleep(1.0)
                    # 确认是否存在弹窗拦截（如信用点/材料不足提示）
                    if auto.find_element(("材料不足", "信用点不足"), "text", crop=_crop(600, 320, 1320, 760), max_retries=1, include=True):
                        skipped_insufficient += 1
                        auto.press_key("esc")
                        time.sleep(0.6)
                        _close_node_drawer()
                        continue
                    # 先收起右侧技能详情抽屉，使行迹画布回到原始坐标系后再正向回扫节点等级
                    _close_node_drawer()
                    after_all = _scan_all_trace_nodes()
                    confirmed_increased = any(
                        abs(nx - cx) < 40 and abs(ny - cy) < 40 and ncur > cur
                        for (nx, ny), ncur, _ in after_all
                    )
                    if not confirmed_increased:
                        log.info(f"行迹节点（{cur}/{target}）点击后未能正向读到等级上升，不计为成功")
                        continue
                    upgraded += 1
                    progressed_in_round = True
                    log.info(f"行迹/技能加点成功（{cur} -> {cur + 1}/{target}，本角色累计 {upgraded} 次）")
                    time.sleep(0.6)
                    break

                _close_node_drawer()

            if not progressed_in_round:
                log.info("当前角色所有待升级行迹均因材料或前置条件限制无法继续，结束本角色行迹培养")
                break
    finally:
        # 兜底：若循环异常中断时右侧抽屉仍处于打开状态，按一次 esc 收起以恢复左侧页签栏
        _close_node_drawer()

    return {
        "upgraded": upgraded,
        "skipped_insufficient": skipped_insufficient,
    }


def _needs_trace_upgrade(char: dict[str, Any], target_basic: int = 6, target_main: int = 10) -> bool:
    for skill in char.get("skills") or []:
        if not isinstance(skill, dict):
            continue
        skill_type = str(skill.get("type") or "").strip()
        if not skill_type or not isinstance(skill.get("level"), int):
            continue
        cur = int(skill["level"])
        is_basic = skill_type in BASIC_SKILL_TYPES
        cap = int(skill.get("max_level") or (6 if is_basic else 10))
        target = min(cap, target_basic if is_basic else target_main)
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
        skills_by_ident = {_character_identity(c): c.get("skills") for c in candidates}
        found_idents: set[tuple[str | None, str]] = set()
        for name, summary in iter_matching_characters(active_reader, candidates):
            ident = _character_identity(summary)
            found_idents.add(ident)
            log.info(f"开始培养角色行迹：{name}")
            active_reader.open_traces()
            time.sleep(1.0)
            outcome = upgrade_selected_character_traces(
                target_basic=target_basic,
                target_main=target_main,
                max_upgrades=max_upgrades_per_character,
                char_skills=skills_by_ident.get(ident),
            )
            outcome["name"] = name
            outcome["found"] = True
            results.append(outcome)
            log.info(f"角色 {name} 行迹培养结束：{outcome}")
        for cand in candidates:
            if _character_identity(cand) not in found_idents:
                results.append({"name": str(cand.get("name") or ""), "found": False})
    finally:
        if own_reader:
            active_reader.close()
        try:
            screen.change_to("main")
        except FATAL_GAME_ERRORS:
            raise
        except Exception as err:
            log.debug(f"角色行迹培养后返回主界面失败：{err}")
    return results
