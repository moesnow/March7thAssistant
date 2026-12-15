"""角色自动升级与晋阶模块（独立可调试子任务）。"""

from __future__ import annotations

import re
import time
from typing import Any

from module.automation import auto
from module.config import cfg
from module.logger import log
from module.screen import screen
from tasks.character_export.reader import CharacterReader


# 1920x1080 参考坐标裁剪
def _crop(x1: int, y1: int, x2: int, y2: int) -> tuple[float, float, float, float]:
    return (x1 / 1920, y1 / 1080, (x2 - x1) / 1920, (y2 - y1) / 1080)


ACTION_BTN_CROP = _crop(1460, 920, 1890, 1040)
AUTO_ADD_CROP = _crop(1200, 820, 1890, 1040)
CONFIRM_CROP = _crop(900, 680, 1480, 960)
RECEIPT_CROP = _crop(600, 820, 1320, 1050)
LEVEL_INFO_CROP = _crop(1340, 180, 1890, 340)


def _normalize(name: str) -> str:
    return (name or "").strip().replace("•", "·").replace("・", "·").replace(" ", "")


def iter_matching_characters(
    reader: CharacterReader,
    target_names: list[str],
    *,
    max_pages: int = 16,
):
    """单次遍历角色顶栏，遇到目标角色即 yield，避免多次调用时停在末页找不到前页角色。"""
    remaining = {_normalize(n): n for n in target_names if str(n or "").strip()}
    if not remaining:
        return
    reader.reset()
    slots = reader.avatar_slots()
    for page in range(max_pages):
        if not remaining:
            break
        for x in slots:
            if not remaining:
                break
            reader.select_avatar(x, required=False)
            reader.open_tab("detail")
            try:
                summary = reader.finish_summary(reader.begin_summary())
            except Exception:
                continue
            norm = _normalize(summary.get("name", ""))
            if norm in remaining:
                matched = remaining.pop(norm)
                log.info(f"角色定位成功：{matched}（第 {page + 1} 页）")
                yield matched, summary
        if not remaining or not reader.next_avatars():
            break
        slots = reader.avatar_slots()[1:]
    for missing in remaining.values():
        log.warning(f"未在角色顶栏找到目标角色：{missing}")


def find_and_select_character(reader: CharacterReader, target_name: str, *, max_pages: int = 16) -> bool:
    """在角色页顶栏按角色中文名定位并选中目标角色。"""
    for _name, _summary in iter_matching_characters(reader, [target_name], max_pages=max_pages):
        return True
    return False


def _read_current_level_pair() -> tuple[int, int] | None:
    auto.take_screenshot(crop=LEVEL_INFO_CROP)
    auto.perform_ocr()
    joined = " ".join(text for _, (text, _) in (auto.ocr_result or []))
    match = re.search(r"(\d+)\s*/\s*(\d+)", joined)
    if not match:
        return None
    cur, cap = int(match.group(1)), int(match.group(2))
    return (cur, cap) if cur <= cap else None


def _dismiss_receipt():
    time.sleep(1.2)
    if auto.click_element("点击空白处关闭", "text", crop=RECEIPT_CROP, max_retries=3, include=True):
        time.sleep(0.8)
        return
    auto.click_element("确认", "text", crop=CONFIRM_CROP, max_retries=2, include=True)
    time.sleep(0.8)


def upgrade_selected_character_level(target_level: int = 80, *, max_steps: int = 8) -> dict[str, Any]:
    """对当前已选中的角色执行自动升级与晋阶，直到达到 target_level 或材料不足。"""
    upgrades = 0
    ascensions = 0
    stopped_reason = "reached_target"

    for _ in range(max_steps):
        lv_pair = _read_current_level_pair()
        if lv_pair and lv_pair[0] >= target_level:
            stopped_reason = "reached_target"
            break

        # 1. 优先处理「晋阶」（突破等级上限）
        if auto.click_element("晋阶", "text", crop=ACTION_BTN_CROP, max_retries=2, include=True):
            time.sleep(1.2)
            if auto.find_element("材料不足", "text", crop=_crop(1200, 740, 1890, 1040), max_retries=1, include=True):
                log.info("晋阶材料不足，停止当前角色晋阶")
                stopped_reason = "insufficient_materials"
                auto.press_key("esc")
                time.sleep(0.8)
                break
            if auto.click_element(("晋阶", "确认"), "text", crop=_crop(1200, 860, 1890, 1040), max_retries=3, include=True):
                ascensions += 1
                log.info(f"执行角色晋阶成功（累计 {ascensions} 次）")
                _dismiss_receipt()
                continue
            stopped_reason = "ascend_button_unavailable"
            auto.press_key("esc")
            time.sleep(0.8)
            break

        # 2. 处理「升级」（自动放入经验书并点击升级）
        if auto.click_element("升级", "text", crop=ACTION_BTN_CROP, max_retries=2, include=True):
            time.sleep(1.2)
            if auto.click_element("自动放入", "text", crop=AUTO_ADD_CROP, max_retries=3, include=True):
                time.sleep(0.8)
                if auto.click_element("升级", "text", crop=ACTION_BTN_CROP, max_retries=3, include=True):
                    upgrades += 1
                    log.info(f"执行角色升级成功（累计 {upgrades} 次）")
                    _dismiss_receipt()
                    continue
            log.info("经验书或信用点不足，停止当前角色升级")
            stopped_reason = "insufficient_materials"
            auto.press_key("esc")
            time.sleep(0.8)
            break

        stopped_reason = "no_upgrade_button"
        break

    return {
        "upgrades": upgrades,
        "ascensions": ascensions,
        "stopped_reason": stopped_reason,
    }


def run_character_leveling(
    characters: list[dict[str, Any]],
    *,
    target_level: int = 80,
    max_characters: int = 2,
    reader: CharacterReader | None = None,
) -> list[dict[str, Any]]:
    """对未满级角色依次执行自动升级/晋阶。"""
    candidates = [
        c for c in characters
        if int(c.get("level") or 0) < target_level
    ]
    # 优先升级等级较高、离满级更近的角色，便于快速形成即战力
    candidates.sort(key=lambda c: (-int(c.get("level") or 0), str(c.get("name") or "")))
    candidates = candidates[:max(1, int(max_characters))]

    if not candidates:
        log.info(f"所有角色均已达到 {target_level} 级，无需自动升级")
        return []

    log.hr("角色自动升级与晋阶", 2)
    results: list[dict[str, Any]] = []
    own_reader = reader is None
    active_reader = reader or CharacterReader()
    try:
        screen.change_to("menu")
        screen.change_to("character")
        level_by_name = {str(c.get("name") or "").strip(): c.get("level") for c in candidates if str(c.get("name") or "").strip()}
        target_names = list(level_by_name.keys())
        found_names: set[str] = set()
        for name, _summary in iter_matching_characters(active_reader, target_names):
            found_names.add(name)
            log.info(f"开始培养角色等级：{name}（当前 {level_by_name.get(name)} 级 -> 目标 {target_level} 级）")
            outcome = upgrade_selected_character_level(target_level=target_level)
            outcome["name"] = name
            outcome["found"] = True
            results.append(outcome)
            log.info(f"角色 {name} 升级阶段结束：{outcome}")
        for name in target_names:
            if name not in found_names:
                results.append({"name": name, "found": False})
    finally:
        if own_reader:
            active_reader.close()
        try:
            screen.change_to("main")
        except Exception as err:
            log.debug(f"角色升级结束后返回主界面失败：{err}")
    return results
