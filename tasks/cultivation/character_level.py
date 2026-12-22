"""角色自动升级与晋阶模块（独立可调试子任务）。"""

from __future__ import annotations

import re
import time
from typing import Any

from module.automation import auto
from module.config import cfg
from module.logger import log
from module.screen import screen
from tasks.base.task_steps import FATAL_GAME_ERRORS
from tasks.character_export.reader import CharacterReader


# 1920x1080 参考坐标裁剪
def _crop(x1: int, y1: int, x2: int, y2: int) -> tuple[float, float, float, float]:
    return (x1 / 1920, y1 / 1080, (x2 - x1) / 1920, (y2 - y1) / 1080)


ACTION_BTN_CROP = _crop(1460, 920, 1890, 1040)
AUTO_ADD_CROP = _crop(1200, 820, 1890, 1040)
CONFIRM_CROP = _crop(900, 680, 1480, 960)
RECEIPT_CROP = _crop(600, 820, 1320, 1050)
LEVEL_INFO_CROP = _crop(1340, 180, 1890, 340)
DETAIL_TITLE_CROP = _crop(100, 35, 320, 60)
NON_DETAIL_TAB_TITLES = ("行迹", "遗器", "光锥", "星魂", "信息")


def _is_on_detail_tab() -> bool | None:
    """识别左上角页签标题：True=确认在详情页，False=确认在其他页签，None=无法确认。"""
    try:
        auto.take_screenshot(crop=DETAIL_TITLE_CROP)
        auto.perform_ocr()
        joined = "".join(str(text or "") for _, (text, _) in (auto.ocr_result or []))
        if "详情" in joined:
            return True
        if any(tab in joined for tab in NON_DETAIL_TAB_TITLES):
            return False
    except FATAL_GAME_ERRORS:
        raise
    except Exception:
        return None
    return None


def _normalize(name: str) -> str:
    return (name or "").strip().replace("•", "·").replace("・", "·").replace(" ", "")


def _character_identity(item: dict[str, Any]) -> tuple[str | None, str]:
    """与 character_export 一致的身份键：开拓者按 (None, 命途) 识别，普通角色按 (名称, 命途) 识别。"""
    is_tb = bool(item.get("is_trailblazer"))
    path = _normalize(str(item.get("path") or ""))
    name = None if is_tb else _normalize(str(item.get("name") or ""))
    return (name, path)


_TRAILBLAZER_INTRO_PARTIAL_KEYWORDS = ("登上星穹列车", "星核带来的危机", "与星穹列车同行")


def _parse_trailblazer_intro_strict(lines) -> bool | None:
    """复用 character_export.parser.is_trailblazer_intro，但仅识得开拓者简介首句/局部时返回 None 避免误判为非开拓者。"""
    from tasks.character_export import parser as export_parser

    verdict = export_parser.is_trailblazer_intro(lines)
    if verdict is not False:
        return verdict
    title = next((i for i, line in enumerate(lines) if getattr(line, "text", None) == "角色简介"), None)
    if title is None:
        return None
    text = "".join("".join(str(getattr(line, "text", "") or "") for line in lines[title + 1:]).split())
    if any(kw in text for kw in _TRAILBLAZER_INTRO_PARTIAL_KEYWORDS):
        return None
    return False


def _identify_trailblazer_via_intro(reader: Any) -> bool | None:
    if isinstance(reader, CharacterReader) and hasattr(reader, "_submit"):
        from tasks.character_export.reader import INTRO_BOX

        previous = reader.tab
        try:
            reader.open_tab("info")
            pending = reader._submit(reader.frame, INTRO_BOX)
        finally:
            reader.open_tab(previous)
        return _parse_trailblazer_intro_strict(pending.result())
    if hasattr(reader, "read_trailblazer_intro"):
        return reader.read_trailblazer_intro()
    return None


def iter_matching_characters(
    reader: CharacterReader,
    targets: list[Any],
    *,
    max_pages: int = 16,
):
    """单次遍历角色顶栏，按角色身份（含开拓者标记与命途）或名称匹配并 yield。"""
    remaining_by_identity: dict[tuple[str | None, str], dict[str, Any]] = {}
    remaining_by_name: dict[str, str] = {}
    for entry in targets:
        if isinstance(entry, dict):
            ident = _character_identity(entry)
            if ident[0] is not None or ident[1]:
                remaining_by_identity[ident] = entry
        elif str(entry or "").strip():
            remaining_by_name[_normalize(str(entry))] = str(entry).strip()

    if not remaining_by_identity and not remaining_by_name:
        return
    reader.reset()
    slots = reader.avatar_slots()
    for page in range(max_pages):
        if not remaining_by_identity and not remaining_by_name:
            break
        seen_on_page: list[str] = []
        for x in slots:
            if not remaining_by_identity and not remaining_by_name:
                break
            reader.select_avatar(x, required=False)
            reader.open_tab("detail")
            try:
                summary = reader.finish_summary(reader.begin_summary())
            except FATAL_GAME_ERRORS:
                raise
            except Exception as err:
                # 先抓完整帧原地重读，避免已在详情页时因单次 OCR 漏读而重复点击详情页签抛错
                try:
                    if hasattr(reader, "grab"):
                        reader.grab()
                    summary = reader.finish_summary(reader.begin_summary())
                except FATAL_GAME_ERRORS:
                    raise
                except Exception as retry_err:
                    # 仅在正向确认当前不在详情页时才尝试切回详情页，且失败时恢复原 reader.tab
                    on_detail = _is_on_detail_tab()
                    if hasattr(reader, "grab"):
                        reader.grab()
                    if on_detail is False:
                        prev_tab = getattr(reader, "tab", "detail")
                        try:
                            if hasattr(reader, "tab"):
                                reader.tab = None
                            reader.open_tab("detail")
                            summary = reader.finish_summary(reader.begin_summary())
                        except FATAL_GAME_ERRORS:
                            raise
                        except Exception as switch_err:
                            if hasattr(reader, "tab"):
                                reader.tab = prev_tab
                            log.warning(f"角色顶栏第 {page + 1} 页切回详情页重试失败：{switch_err}")
                            continue
                    else:
                        log.warning(f"角色顶栏第 {page + 1} 页读取摘要失败：{retry_err or err}")
                        continue
            # 复用 character_export 的开拓者身份判定：头像未识别时先查简介页，再按非歧义名字兜底，仍不确定则跳过
            if summary.get("is_trailblazer") is None:
                from tasks.character_export import parser as export_parser
                identified = None
                try:
                    identified = _identify_trailblazer_via_intro(reader)
                except FATAL_GAME_ERRORS:
                    raise
                except Exception:
                    identified = None
                name_str = str(summary.get("name") or "")
                switchable = bool(summary.get("switchable"))
                switchable_known = getattr(export_parser, "SWITCHABLE_CHARACTERS", frozenset())
                # 可切换命途却不在已知非主角可切换名单中时，简介返回 False 存在矛盾，保守跳过不误判为同名普通角色
                if identified is False and switchable and name_str and name_str not in switchable_known:
                    continue
                if identified is None and name_str:
                    # 可切换命途且名字恰好与已知可切换角色同名（如存护开拓者昵称「三月七」）时无法仅靠名字区分，安全跳过
                    if switchable and name_str in switchable_known:
                        continue
                    identified = export_parser.is_trailblazer(name_str, switchable)
                if identified is None:
                    continue
                summary = dict(summary)
                summary["is_trailblazer"] = identified is True
            seen_on_page.append(f"{summary.get('name')}({summary.get('path')})")
            ident = _character_identity(summary)
            if ident in remaining_by_identity:
                matched_char = remaining_by_identity.pop(ident)
                label = str(matched_char.get("name") or summary.get("name") or "开拓者")
                log.info(f"角色身份定位成功：{label}（命途={summary.get('path')}，第 {page + 1} 页）")
                yield label, summary
                continue
            # 仅当调用方传入纯字符串且当前屏幕不是开拓者时才按名称匹配
            if remaining_by_name and not summary.get("is_trailblazer"):
                norm = _normalize(summary.get("name", ""))
                if norm in remaining_by_name:
                    matched = remaining_by_name.pop(norm)
                    log.info(f"角色定位成功：{matched}（第 {page + 1} 页）")
                    yield matched, summary
        log.debug(f"角色顶栏第 {page + 1} 页已扫描：{seen_on_page}")
        if (not remaining_by_identity and not remaining_by_name) or not reader.next_avatars():
            log.info(f"角色顶栏扫描结束于第 {page + 1} 页（本页：{seen_on_page}）")
            break
        slots = reader.avatar_slots()[1:]
    for missing in remaining_by_identity.values():
        log.warning(f"未在角色顶栏找到目标角色：{missing.get('name')}（命途={missing.get('path')}）")
    for missing in remaining_by_name.values():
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
    """对当前已选中的角色执行自动升级与晋阶，仅在确认等级或上限实际提升后计入成功。"""
    upgrades = 0
    ascensions = 0
    stopped_reason = "step_limit_reached"

    for _ in range(max_steps):
        lv_pair = _read_current_level_pair()
        if lv_pair is None:
            stopped_reason = "level_unreadable"
            break
        if lv_pair[0] >= target_level:
            stopped_reason = "reached_target"
            break

        # 1. 优先处理「晋阶」（突破等级上限）
        if auto.click_element("晋阶", "text", crop=ACTION_BTN_CROP, max_retries=2, include=True):
            time.sleep(1.2)
            if (
                auto.find_element("材料不足", "text", crop=_crop(1200, 740, 1890, 1040), max_retries=1, include=True)
                or auto.find_element("材料合成", "text", crop=_crop(1200, 740, 1890, 1040), max_retries=1, include=True)
                or auto.find_element("快速刷取", "text", crop=_crop(1200, 740, 1890, 1040), max_retries=1, include=True)
            ):
                log.info("晋阶材料不足，停止当前角色晋阶")
                stopped_reason = "insufficient_materials"
                auto.press_key("esc")
                time.sleep(0.8)
                break
            if auto.click_element(("晋阶", "确认"), "text", crop=_crop(1200, 860, 1890, 1040), max_retries=3, include=True):
                _dismiss_receipt()
                after_pair = _read_current_level_pair()
                if after_pair and after_pair[1] > lv_pair[1]:
                    ascensions += 1
                    log.info(f"执行角色晋阶成功（上限 {lv_pair[1]} -> {after_pair[1]}，累计 {ascensions} 次）")
                    continue
                stopped_reason = "ascend_not_confirmed"
                break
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
                    _dismiss_receipt()
                    after_pair = _read_current_level_pair()
                    if after_pair and after_pair[0] > lv_pair[0]:
                        upgrades += 1
                        log.info(f"执行角色升级成功（等级 {lv_pair[0]} -> {after_pair[0]}，累计 {upgrades} 次）")
                        continue
                    stopped_reason = "upgrade_not_confirmed"
                    break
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
        level_by_ident = {_character_identity(c): c.get("level") for c in candidates}
        found_idents: set[tuple[str | None, str]] = set()
        for name, summary in iter_matching_characters(active_reader, candidates):
            ident = _character_identity(summary)
            found_idents.add(ident)
            log.info(f"开始培养角色等级：{name}（当前 {level_by_ident.get(ident)} 级 -> 目标 {target_level} 级）")
            outcome = upgrade_selected_character_level(target_level=target_level)
            outcome["name"] = name
            outcome["found"] = True
            results.append(outcome)
            log.info(f"角色 {name} 升级阶段结束：{outcome}")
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
            log.debug(f"角色升级结束后返回主界面失败：{err}")
    return results
