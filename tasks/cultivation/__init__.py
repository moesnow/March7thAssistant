"""全角色与遗器自动化培养统一入口。

支持按子项独立开关与独立调试（only="plan" | "level" | "traces" | "relic" | None）：
- plan:   全 Box 材料缺口计算与 power_plan 同步
- level:  角色自动升级与晋阶
- traces: 角色自动行迹/技能加点
- relic:  遗器自动分阶强化与止损
"""

from __future__ import annotations

from typing import Any

from module.config import cfg
from module.logger import log
from module.screen import screen
from tasks.base.task_steps import FATAL_GAME_ERRORS
from tasks.character_export.reader import CharacterReader
from tasks.daily.box_build_planner import (
    load_exported_characters,
    mark_exported_characters_stale,
    sync_all_box_build_plan,
)
from .character_level import (
    _character_identity,
    _is_on_detail_tab,
    iter_matching_characters,
    run_character_leveling,
    upgrade_selected_character_level,
)
from .character_traces import (
    _needs_trace_upgrade,
    run_character_traces,
    upgrade_selected_character_traces,
)
from .relic_enhance import run_relic_enhancement
from .relic_equip import (
    _needs_relic_equip,
    run_relic_smart_equip,
    smart_equip_selected_character,
)


VALID_STEPS = ("plan", "level", "traces", "relic", "equip")


def _restore_full_frame_and_tab(active_reader: CharacterReader, tab: str) -> None:
    """在子步骤局部截图后先抓取完整全屏帧恢复坐标系，再切换并确认目标页签。"""
    if hasattr(active_reader, "grab"):
        active_reader.grab()
    if tab == "traces":
        active_reader.open_traces()
    else:
        active_reader.open_tab(tab)


def _recover_reader_to_detail(active_reader: CharacterReader) -> bool:
    """子步骤发生可恢复异常后，确认或切回详情页；失败时恢复原 reader.tab，不留下空状态。"""
    prev_tab = getattr(active_reader, "tab", "detail")
    try:
        on_detail = _is_on_detail_tab()
        if hasattr(active_reader, "grab"):
            active_reader.grab()
        if on_detail is True:
            if hasattr(active_reader, "tab"):
                active_reader.tab = "detail"
            return True
        if hasattr(active_reader, "tab"):
            active_reader.tab = None
        active_reader.open_tab("detail")
        return True
    except FATAL_GAME_ERRORS:
        raise
    except Exception as err:
        if hasattr(active_reader, "tab"):
            active_reader.tab = prev_tab
        log.warning(f"合并培养子步骤异常后未能恢复到角色详情页，停止本轮后续角色：{err}")
        return False


def _run_unified_character_pass(
    characters: list[dict[str, Any]],
    *,
    run_level: bool,
    run_traces: bool,
    run_equip: bool,
    target_level: int,
    target_basic: int,
    target_main: int,
    max_characters: int,
    reader: CharacterReader | None = None,
) -> dict[str, list[dict[str, Any]]]:
    """合并升级/行迹/智能装配为单趟角色界面遍历，每名候选角色只定位一次即依次完成多项培养，显著加速。"""
    cap = max(1, int(max_characters))
    level_cands = (
        sorted(
            [c for c in characters if int(c.get("level") or 0) < target_level],
            key=lambda c: (-int(c.get("level") or 0), str(c.get("name") or "")),
        )[:cap]
        if run_level else []
    )
    trace_cands = (
        sorted(
            [c for c in characters if _needs_trace_upgrade(c, target_basic=target_basic, target_main=target_main)],
            key=lambda c: (-int(c.get("level") or 0), str(c.get("name") or "")),
        )[:cap]
        if run_traces else []
    )
    equip_cands = (
        sorted(
            [c for c in characters if _needs_relic_equip(c)],
            key=lambda c: (-int(c.get("level") or 0), str(c.get("name") or "")),
        )[:cap]
        if run_equip else []
    )

    level_by_ident = {_character_identity(c): c for c in level_cands}
    trace_by_ident = {_character_identity(c): c for c in trace_cands}
    equip_by_ident = {_character_identity(c): c for c in equip_cands}

    merged_by_ident: dict[tuple[str | None, str], dict[str, Any]] = {}
    for group in (level_cands, trace_cands, equip_cands):
        for c in group:
            merged_by_ident.setdefault(_character_identity(c), c)

    out: dict[str, list[dict[str, Any]]] = {}
    if run_level:
        out["level"] = []
    if run_traces:
        out["traces"] = []
    if run_equip:
        out["equip"] = []

    if not merged_by_ident:
        log.info("所有角色均已满足等级、行迹与遗器目标，无需进入角色页培养")
        return out

    log.hr("角色统一培养（单趟合并：升级 → 行迹 → 智能装配）", 2)
    own_reader = reader is None
    active_reader = reader or CharacterReader()
    found_idents: set[tuple[str | None, str]] = set()
    try:
        screen.change_to("menu")
        screen.change_to("character")
        try:
            for name, summary in iter_matching_characters(active_reader, list(merged_by_ident.values())):
                ident = _character_identity(summary)
                found_idents.add(ident)
                aborted = False
                if ident in level_by_ident:
                    c = level_by_ident[ident]
                    log.info(f"[合并培养] 升级/晋阶：{name}（当前 {c.get('level')} 级 -> 目标 {target_level} 级）")
                    try:
                        outcome = upgrade_selected_character_level(target_level=target_level)
                        outcome["name"] = name
                        outcome["found"] = True
                        out["level"].append(outcome)
                    except FATAL_GAME_ERRORS:
                        raise
                    except Exception as err:
                        log.warning(f"[合并培养] 角色 {name} 升级/晋阶异常，保留已完成结果并尝试恢复：{err}")
                        out["level"].append({"name": name, "found": True, "error": str(err)})
                        if not _recover_reader_to_detail(active_reader):
                            aborted = True
                    else:
                        try:
                            if hasattr(active_reader, "grab"):
                                active_reader.grab()
                        except FATAL_GAME_ERRORS:
                            raise
                        except Exception as err:
                            log.warning(f"[合并培养] 角色 {name} 升级后抓帧恢复异常，保留已完成升级结果：{err}")
                            out.setdefault("_errors", []).append(f"{name}:level_post_grab:{err}")
                            if not _recover_reader_to_detail(active_reader):
                                aborted = True
                if aborted:
                    break
                if ident in trace_by_ident:
                    c = trace_by_ident[ident]
                    log.info(f"[合并培养] 行迹加点：{name}")
                    traces_recorded = False
                    try:
                        _restore_full_frame_and_tab(active_reader, "traces")
                        outcome = upgrade_selected_character_traces(
                            target_basic=target_basic,
                            target_main=target_main,
                            char_skills=c.get("skills"),
                        )
                        outcome["name"] = name
                        outcome["found"] = True
                        out["traces"].append(outcome)
                        traces_recorded = True
                    except FATAL_GAME_ERRORS:
                        raise
                    except Exception as err:
                        log.warning(f"[合并培养] 角色 {name} 行迹加点异常，保留已完成结果并尝试恢复：{err}")
                        out["traces"].append({"name": name, "found": True, "error": str(err)})
                        if not _recover_reader_to_detail(active_reader):
                            aborted = True
                    if traces_recorded and not aborted:
                        try:
                            _restore_full_frame_and_tab(active_reader, "detail")
                        except FATAL_GAME_ERRORS:
                            raise
                        except Exception as err:
                            log.warning(f"[合并培养] 角色 {name} 行迹结束后切回详情页异常，保留已完成结果：{err}")
                            out.setdefault("_errors", []).append(f"{name}:traces_post_detail:{err}")
                            if not _recover_reader_to_detail(active_reader):
                                aborted = True
                if aborted:
                    break
                if ident in equip_by_ident:
                    log.info(f"[合并培养] 官方智能装配：{name}")
                    equip_recorded = False
                    try:
                        _restore_full_frame_and_tab(active_reader, "relics")
                        outcome = smart_equip_selected_character()
                        outcome["name"] = name
                        outcome["found"] = True
                        out["equip"].append(outcome)
                        equip_recorded = True
                    except FATAL_GAME_ERRORS:
                        raise
                    except Exception as err:
                        log.warning(f"[合并培养] 角色 {name} 官方智能装配异常，保留已完成结果并尝试恢复：{err}")
                        out["equip"].append({"name": name, "found": True, "error": str(err)})
                        if not _recover_reader_to_detail(active_reader):
                            aborted = True
                    if equip_recorded and not aborted:
                        try:
                            _restore_full_frame_and_tab(active_reader, "detail")
                        except FATAL_GAME_ERRORS:
                            raise
                        except Exception as err:
                            log.warning(f"[合并培养] 角色 {name} 智能装配后切回详情页异常，保留已完成结果：{err}")
                            out.setdefault("_errors", []).append(f"{name}:equip_post_detail:{err}")
                            if not _recover_reader_to_detail(active_reader):
                                aborted = True
                if aborted:
                    break
        except FATAL_GAME_ERRORS:
            raise
        except Exception as err:
            log.warning(f"[合并培养] 角色顶栏遍历发生可恢复异常，保留已完成结果：{err}")
            out.setdefault("_errors", []).append(f"iter:{err}")
        for ident, c in level_by_ident.items():
            if ident not in found_idents:
                out["level"].append({"name": str(c.get("name") or ""), "found": False})
        for ident, c in trace_by_ident.items():
            if ident not in found_idents:
                out["traces"].append({"name": str(c.get("name") or ""), "found": False})
        for ident, c in equip_by_ident.items():
            if ident not in found_idents:
                out["equip"].append({"name": str(c.get("name") or ""), "found": False})
    finally:
        if own_reader:
            active_reader.close()
        try:
            screen.change_to("main")
        except FATAL_GAME_ERRORS:
            raise
        except Exception as err:
            log.debug(f"统一角色培养结束后返回主界面失败：{err}")
    return out


def _made_character_progress(summary: dict[str, Any]) -> bool:
    for item in summary.get("level") or []:
        if isinstance(item, dict) and (int(item.get("upgrades") or 0) > 0 or int(item.get("ascensions") or 0) > 0):
            return True
    for item in summary.get("traces") or []:
        if isinstance(item, dict) and int(item.get("upgraded") or 0) > 0:
            return True
    for item in summary.get("equip") or []:
        if isinstance(item, dict) and item.get("equipped") is True:
            return True
    return False


class Cultivation:
    @staticmethod
    def _run_isolated(step_name: str, fn):
        try:
            return fn()
        except FATAL_GAME_ERRORS:
            raise
        except Exception as err:
            log.warning(f"自动培养子项 [{step_name}] 执行失败，已安全跳过继续后续步骤：{err}")
            return {"error": str(err)}

    @staticmethod
    def run(only: str | None = None) -> dict[str, Any]:
        if only is not None and only not in VALID_STEPS:
            raise ValueError(f"无效的培养调试子项：{only}，可选值：{VALID_STEPS}")

        summary: dict[str, Any] = {}
        all_box_active = bool(cfg.get_value("build_target_all_box_enable", False)) or getattr(cfg, "build_target_scheme", None) == "all_box"
        run_plan = only == "plan" or (only is None and all_box_active)
        run_level = only == "level" or (only is None and bool(cfg.get_value("cultivate_level_enable", False)))
        run_traces = only == "traces" or (only is None and bool(cfg.get_value("cultivate_traces_enable", False)))
        run_equip = only == "equip" or (only is None and bool(cfg.get_value("cultivate_relic_smart_equip_enable", False)))
        run_relic = only == "relic" or (only is None and bool(cfg.get_value("cultivate_relic_enhance_enable", False)))

        if run_plan:
            summary["plan"] = Cultivation._run_isolated("plan", lambda: sync_all_box_build_plan(cfg))

        characters: list[dict[str, Any]] = []
        if run_level or run_traces or run_equip:
            characters = load_exported_characters(cfg)
            if not characters:
                log.warning("角色自动培养：未找到有效导出角色面板数据，跳过角色相关培养步骤")
                summary["_characters_unavailable"] = True

        max_chars = int(cfg.get_value("cultivate_max_characters_per_run", 2) or 2)
        target_level = int(cfg.get_value("build_target_all_box_target_level", 80) or 80)
        target_basic = int(cfg.get_value("build_target_all_box_basic_level", 6) or 6)
        target_main = int(cfg.get_value("build_target_all_box_skill_level", 10) or 10)

        if characters and only is None and sum(bool(x) for x in (run_level, run_traces, run_equip)) >= 2:
            unified = Cultivation._run_isolated(
                "character_unified",
                lambda: _run_unified_character_pass(
                    characters,
                    run_level=run_level,
                    run_traces=run_traces,
                    run_equip=run_equip,
                    target_level=target_level,
                    target_basic=target_basic,
                    target_main=target_main,
                    max_characters=max_chars,
                ),
            )
            if isinstance(unified, dict) and "error" in unified:
                summary["character_unified"] = unified
            elif isinstance(unified, dict):
                summary.update(unified)
        else:
            if run_level and characters:
                summary["level"] = Cultivation._run_isolated(
                    "level",
                    lambda: run_character_leveling(
                        characters,
                        target_level=target_level,
                        max_characters=max_chars,
                    ),
                )

            if run_traces and characters:
                summary["traces"] = Cultivation._run_isolated(
                    "traces",
                    lambda: run_character_traces(
                        characters,
                        target_basic=target_basic,
                        target_main=target_main,
                        max_characters=max_chars,
                    ),
                )

            if run_equip and characters:
                summary["equip"] = Cultivation._run_isolated(
                    "equip",
                    lambda: run_relic_smart_equip(
                        characters,
                        max_characters=max_chars,
                    ),
                )

        if run_relic:
            summary["relic"] = Cultivation._run_isolated(
                "relic",
                lambda: run_relic_enhancement(
                    target_level=int(cfg.get_value("cultivate_relic_target_level", 15) or 15),
                    min_good_substats=int(cfg.get_value("cultivate_relic_min_good_substats", 2) or 2),
                    max_enhances=int(cfg.get_value("cultivate_relic_max_enhances_per_run", 3) or 3),
                    discard_on_bad_roll=bool(cfg.get_value("cultivate_relic_discard_on_bad_roll", False)),
                ),
            )

        # 若角色升级/行迹/装配实际产生了进度，立即标记角色面板缓存待刷新，避免后续继续使用旧进度
        if _made_character_progress(summary):
            mark_exported_characters_stale(cfg)

        return summary


UNVERIFIED_STOP_REASONS = frozenset({
    "level_unreadable",
    "ascend_not_confirmed",
    "upgrade_not_confirmed",
    "ascend_button_unavailable",
    "entry_not_found",
    "unverified_dialog",
    "equip_not_confirmed",
})


def run(only: str | None = None) -> bool:
    summary = Cultivation.run(only=only)
    if not summary:
        return False
    if summary.get("_characters_unavailable"):
        return False
    if summary.get("_errors"):
        return False
    if "plan" in summary and summary["plan"] is None:
        return False
    for key, val in summary.items():
        if key.startswith("_"):
            continue
        if isinstance(val, dict):
            if "error" in val:
                return False
            if int(val.get("unverified_ocr_stops") or 0) > 0:
                return False
        elif isinstance(val, list) and val:
            for item in val:
                if not isinstance(item, dict):
                    continue
                if "error" in item:
                    return False
                if item.get("found") is False:
                    return False
                if item.get("stopped_reason") in UNVERIFIED_STOP_REASONS or item.get("reason") in UNVERIFIED_STOP_REASONS:
                    return False
    return True
