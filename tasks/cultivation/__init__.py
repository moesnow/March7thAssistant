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
from tasks.base.task_steps import FATAL_GAME_ERRORS
from tasks.daily.box_build_planner import load_exported_characters, sync_all_box_build_plan
from .character_level import run_character_leveling
from .character_traces import run_character_traces
from .relic_enhance import run_relic_enhancement
from .relic_equip import run_relic_smart_equip


VALID_STEPS = ("plan", "level", "traces", "relic", "equip")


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

        return summary


UNVERIFIED_STOP_REASONS = frozenset({
    "level_unreadable",
    "ascend_not_confirmed",
    "upgrade_not_confirmed",
    "ascend_button_unavailable",
    "unverified_dialog",
    "equip_not_confirmed",
})


def run(only: str | None = None) -> bool:
    summary = Cultivation.run(only=only)
    if not summary:
        return False
    if summary.get("_characters_unavailable"):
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
            if all(isinstance(item, dict) and item.get("found") is False for item in val):
                return False
            for item in val:
                if not isinstance(item, dict):
                    continue
                if item.get("stopped_reason") in UNVERIFIED_STOP_REASONS or item.get("reason") in UNVERIFIED_STOP_REASONS:
                    return False
    return True
