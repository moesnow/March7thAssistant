"""角色官方「智能装配 / 推荐遗器」自动穿戴与强化模块（独立可调试子任务）。"""

from __future__ import annotations

import time
from typing import Any

from module.automation import auto
from module.logger import log
from module.screen import screen
from tasks.base.task_steps import FATAL_GAME_ERRORS
from tasks.character_export.reader import CharacterReader
from .character_level import _character_identity, find_and_select_character, iter_matching_characters


def _crop(x1: int, y1: int, x2: int, y2: int) -> tuple[float, float, float, float]:
    return (x1 / 1920, y1 / 1080, (x2 - x1) / 1920, (y2 - y1) / 1080)


DIALOG_FULL_CROP = _crop(480, 260, 1440, 880)
CONFLICT_KEYWORDS = ("已被", "其他角色", "卸下", "替换其他", "正在穿戴")
SAFE_CONFIRM_KEYWORDS = ("装配", "穿戴", "方案", "遗器")


SMART_EQUIP_ENTRY_CROP = _crop(1360, 860, 1890, 1040)
HIGH_USAGE_PLAN_CROP = _crop(300, 340, 750, 480)
EQUIP_CONFIRM_CROP = _crop(1120, 740, 1680, 940)
DIALOG_CONFIRM_CROP = _crop(520, 620, 1460, 920)


def smart_equip_selected_character() -> dict[str, Any]:
    """在已选中的角色「遗器」页尝试调用官方「智能装配 / 高使用率方案 / 快速装配」一键装配遗器。"""
    # 1. 点击「智能装配」（不同版本可能显示为「智能装配」或「推荐装配」）
    if not auto.click_element(
        ("智能装配", "推荐装配", "遗器推荐"),
        "text",
        crop=SMART_EQUIP_ENTRY_CROP,
        max_retries=3,
        include=True,
    ):
        log.info("未在当前角色遗器页找到「智能装配」入口")
        return {"equipped": False, "reason": "entry_not_found"}

    time.sleep(1.5)

    # 2. 优先切换到官方「高使用率方案」（避免停留在空的「我的遗器」页）
    if auto.click_element("高使用率方案", "text", crop=HIGH_USAGE_PLAN_CROP, max_retries=2, include=True):
        time.sleep(0.8)

    # 3. 在智能装配预览页点击「快速装配 / 一键装配 / 确认装配 / 装备」
    if auto.find_element("已穿戴推荐", "text", crop=_crop(1100, 780, 1680, 960), max_retries=1, include=True):
        log.info("当前角色已穿戴推荐遗器，无需更换")
        auto.press_key("esc")
        time.sleep(0.8)
        return {"equipped": False, "reason": "already_optimal"}

    clicked = auto.click_element(
        ("应用方案", "快速装配", "一键装配", "确认装配", "装备"),
        "text",
        crop=EQUIP_CONFIRM_CROP,
        max_retries=3,
        include=True,
    )
    if not clicked:
        log.info("智能装配页未出现可点击的装配确认按钮（可能已为当前最佳或无可用遗器）")
        auto.press_key("esc")
        time.sleep(0.8)
        return {"equipped": False, "reason": "no_better_relics"}

    time.sleep(1.0)
    # 在同一帧读取弹窗正文，仅在正向确认无冲突弹窗时点击确认；冲突或无法识别时取消以防误拆其他角色配装
    auto.take_screenshot(crop=DIALOG_FULL_CROP)
    auto.perform_ocr()
    dialog_lines = [text for _, (text, _) in (auto.ocr_result or []) if text]
    dialog_text = " ".join(dialog_lines)

    if any(kw in dialog_text for kw in CONFLICT_KEYWORDS):
        log.info("检测到推荐遗器已被其他角色穿戴，取消替换以保护主力配装")
        auto.click_element("取消", "text", crop=DIALOG_CONFIRM_CROP, max_retries=2, include=True)
        time.sleep(0.6)
        auto.press_key("esc")
        time.sleep(0.8)
        return {"equipped": False, "reason": "conflict_protected"}

    confirmed_safe_dialog = False
    if "确认" in dialog_text:
        if any(kw in dialog_text for kw in SAFE_CONFIRM_KEYWORDS):
            confirmed_safe_dialog = bool(
                auto.click_element("确认", "text", crop=DIALOG_CONFIRM_CROP, max_retries=1, include=True)
            )
            if not confirmed_safe_dialog:
                log.warning("未能成功点击安全装配确认按钮，已取消并保守记为未确认")
                auto.click_element("取消", "text", crop=DIALOG_CONFIRM_CROP, max_retries=1, include=True)
                time.sleep(0.6)
                auto.press_key("esc")
                time.sleep(0.8)
                return {"equipped": False, "reason": "equip_not_confirmed"}
            time.sleep(1.0)
        else:
            log.warning("检测到未知确认弹窗且未正向确认安全装配，已取消以防误拆装备")
            auto.click_element("取消", "text", crop=DIALOG_CONFIRM_CROP, max_retries=2, include=True)
            time.sleep(0.6)
            auto.press_key("esc")
            time.sleep(0.8)
            return {"equipped": False, "reason": "unverified_dialog"}

    # 正向核验装配生效：看到「已穿戴推荐/已装备」，或安全确认弹窗已关闭且预览页仍可读、装配按钮已消失
    dialog_still_open = bool(
        confirmed_safe_dialog
        and auto.find_element("取消", "text", crop=DIALOG_CONFIRM_CROP, max_retries=1, include=True)
    )
    already_worn = bool(auto.find_element(("已穿戴推荐", "已装备"), "text", crop=_crop(1100, 740, 1680, 960), max_retries=1, include=True))
    still_waiting = bool(auto.find_element(("应用方案", "快速装配", "一键装配", "确认装配", "装备"), "text", crop=EQUIP_CONFIRM_CROP, max_retries=1, include=True))
    preview_readable = bool(
        already_worn
        or auto.find_element(("方案", "推荐", "智能装配", "套装"), "text", crop=_crop(240, 100, 1720, 960), max_retries=1, include=True)
    )
    if dialog_still_open:
        auto.click_element("取消", "text", crop=DIALOG_CONFIRM_CROP, max_retries=1, include=True)
        time.sleep(0.6)
    auto.press_key("esc")
    time.sleep(0.8)
    if already_worn or (confirmed_safe_dialog and not dialog_still_open and preview_readable and not still_waiting):
        log.info("官方智能装配遗器完成")
        return {"equipped": True, "reason": "ok"}
    log.info("官方智能装配未能正向确认生效，已保守记为未确认")
    return {"equipped": False, "reason": "equip_not_confirmed"}


def _needs_relic_equip(char: dict[str, Any]) -> bool:
    relics = char.get("relics") or {}
    pieces = relics.get("pieces") if isinstance(relics, dict) else []
    if len(pieces) < 6:
        return True
    return any(int(p.get("level") or 0) < 15 for p in pieces if isinstance(p, dict))


def run_relic_smart_equip(
    characters: list[dict[str, Any]],
    *,
    max_characters: int = 2,
    reader: CharacterReader | None = None,
) -> list[dict[str, Any]]:
    """对缺少完整遗器或未满级遗器的角色执行官方「智能装配」。"""
    candidates = [c for c in characters if _needs_relic_equip(c)]
    candidates.sort(key=lambda c: (-int(c.get("level") or 0), str(c.get("name") or "")))
    candidates = candidates[:max(1, int(max_characters))]

    if not candidates:
        log.info("所有角色均已穿戴完整 +15 遗器，无需智能装配")
        return []

    log.hr("角色遗器官方智能装配", 2)
    results: list[dict[str, Any]] = []
    own_reader = reader is None
    active_reader = reader or CharacterReader()
    try:
        screen.change_to("menu")
        screen.change_to("character")
        found_idents: set[tuple[str | None, str]] = set()
        for name, summary in iter_matching_characters(active_reader, candidates):
            found_idents.add(_character_identity(summary))
            log.info(f"开始为角色执行官方智能装配遗器：{name}")
            active_reader.open_tab("relics")
            time.sleep(1.0)
            outcome = smart_equip_selected_character()
            outcome["name"] = name
            outcome["found"] = True
            results.append(outcome)
            log.info(f"角色 {name} 智能装配结果：{outcome}")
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
            log.debug(f"智能装配后返回主界面失败：{err}")
    return results
