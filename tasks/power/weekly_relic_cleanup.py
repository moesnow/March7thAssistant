"""Weekly relic cleanup using the game's smart discard and quick select UI."""

import re

from module.automation import auto
from module.config import cfg
from module.logger import log
from module.screen import screen
from tasks.base.task_steps import FATAL_GAME_ERRORS
from .relicset import Relicset


def _crop(x1, y1, x2, y2):
    """Convert a 1920x1080 reference rectangle to Automation's crop format."""
    return (x1 / 1920, y1 / 1080, (x2 - x1) / 1920, (y2 - y1) / 1080)


class WeeklyRelicCleanup:
    PROTECTION_ON = "./assets/images/share/relicset/discard_protection_on.png"
    BREAK_SCREEN = _crop(75, 35, 300, 105)
    MAX_BATCHES = 8  # 3000-slot inventory, plus discarded/low-star split and empty check
    MATCH_RULE_LABELS = {
        "no_recommended": "不匹配任意推荐角色",
        "not_owned": "不匹配已拥有角色",
        "none": None,
    }
    SUBSTAT_RULE_LABELS = {
        "0": "0次",
        "1": "1次",
        "2": "2次",
        "none": None,
    }
    SALVAGE_MATERIAL_LABELS = {
        "remains": "遗器残骸",
        "exp": "遗失晶块",
    }
    LOW_STAR_MATERIAL_LABELS = ("遗失碎金", "遗失微尘", "遗失光尘")

    @staticmethod
    def _cfg_choice(key, default, valid):
        value = cfg.get_value(key, default)
        return value if isinstance(value, str) and value in valid else default

    @staticmethod
    def _visible(text, crop, retries=2):
        return bool(auto.find_element(text, "text", max_retries=retries,
                                      crop=crop, include=True))

    @staticmethod
    def _click(text, crop, retries=5):
        if not auto.click_element(text, "text", max_retries=retries,
                                  crop=crop, include=True):
            raise RuntimeError(f"未找到或无法点击：{text}")

    @staticmethod
    def _count(crop):
        label = auto.get_single_line_text(crop=crop, max_retries=3, retry_delay=0.5)
        match = re.search(r"(\d+)\s*/\s*500", label or "")
        if not match:
            raise RuntimeError(f"无法确认已选遗器数量：{label!r}")
        return int(match.group(1))

    @staticmethod
    def _protection_on():
        return bool(auto.find_element(WeeklyRelicCleanup.PROTECTION_ON, "image", 0.88,
                                      max_retries=2, crop=_crop(1375, 640, 1515, 725),
                                      scale_range=(0.6, 1.05)))

    @staticmethod
    def _ensure_protection():
        if WeeklyRelicCleanup._protection_on():
            return
        if not WeeklyRelicCleanup._visible("弃置保护", _crop(1295, 655, 1415, 704)):
            raise RuntimeError("无法确认弃置保护控件")
        # Only the switch is located by its fixed position; all text targets use OCR.
        if not auto.click_element(_crop(1415, 665, 1475, 698), "crop"):
            raise RuntimeError("无法开启弃置保护")
        if not WeeklyRelicCleanup._protection_on():
            raise RuntimeError("无法确认弃置保护已开启")

    @staticmethod
    def _select_five_star_material(has_five_star=False):
        cls = WeeklyRelicCleanup
        material = cls._cfg_choice("relic_salvage_five_star_material", "remains", cls.SALVAGE_MATERIAL_LABELS)
        if material == "remains":
            return
        target_label = cls.SALVAGE_MATERIAL_LABELS[material]
        material_crop = _crop(830, 860, 1440, 955)
        if has_five_star:
            cls._click(target_label, material_crop, retries=5)
            if not cls._visible(target_label, material_crop, retries=3):
                raise RuntimeError(f"点击五星分解产物后无法确认已选中：{target_label}")
            return
        if cls._visible("遗器残骸", material_crop, retries=3) or cls._visible(target_label, material_crop, retries=3):
            cls._click(target_label, material_crop, retries=5)
            if not cls._visible(target_label, material_crop, retries=3):
                raise RuntimeError(f"点击五星分解产物后无法确认已选中：{target_label}")
            return
        raise RuntimeError(f"无法确认五星分解产物选项（目标：{target_label}），停止分解")

    @staticmethod
    def _mark_smart_discard():
        cls = WeeklyRelicCleanup
        mode = cls._cfg_choice("weekly_relic_smart_discard_mode", "recommended", {"recommended", "custom_plan"})
        match_rule = cls._cfg_choice("weekly_relic_smart_discard_match_rule", "no_recommended", cls.MATCH_RULE_LABELS)
        substat_rule = cls._cfg_choice("weekly_relic_smart_discard_substat_rule", "0", cls.SUBSTAT_RULE_LABELS)

        cls._click("智能弃置", _crop(570, 945, 805, 1030))
        if not cls._visible("待弃置遗器", _crop(425, 295, 615, 345)):
            raise RuntimeError("未进入智能弃置弹窗")

        if mode == "custom_plan":
            # 沿用智能弃置弹窗当前已勾选的筛选条件，不点击全部清除
            log.info("智能弃置：沿用弹窗当前已勾选的筛选条件")
        else:
            cls._click("全部清除", _crop(570, 725, 935, 795))
            match_label = cls.MATCH_RULE_LABELS[match_rule]
            if match_label:
                cls._click(match_label, _crop(465, 430, 1480, 540))
            substat_label = cls.SUBSTAT_RULE_LABELS[substat_rule]
            if substat_label:
                cls._click(substat_label, _crop(465, 550, 1480, 645))

        cls._ensure_protection()

        count = cls._count(_crop(605, 302, 830, 350))
        if count == 0:
            log.info("智能弃置没有找到新的五星遗器")
            auto.press_key("esc")
            return 0

        cls._click("确认", _crop(985, 725, 1355, 795))
        if not cls._visible("批量弃置", _crop(755, 310, 930, 360), retries=5):
            raise RuntimeError("未出现批量弃置确认弹窗")
        # The action button itself identifies the selected mode. Clicking an
        # already selected radio could deselect it, as in the smart dialog.
        if not cls._visible("确认弃置", _crop(985, 790, 1355, 855)):
            raise RuntimeError("批量弃置模式未选中")
        cls._click("确认弃置", _crop(985, 790, 1355, 855))
        if not cls._visible("遗器分解", cls.BREAK_SCREEN, retries=5):
            raise RuntimeError("确认弃置后未返回遗器分解页")
        log.info(f"智能弃置已标记 {count} 件遗器")
        return count

    @staticmethod
    def _quick_select_once(*, include_discarded: bool, include_low_star: bool):
        cls = WeeklyRelicCleanup
        if not cls._visible("遗器分解", cls.BREAK_SCREEN, retries=5):
            raise RuntimeError("无法确认遗器分解页")
        cls._click("快速选择", _crop(1200, 950, 1430, 1030))
        if not cls._visible("快速选择", _crop(425, 295, 625, 350)):
            raise RuntimeError("未进入快速选择弹窗")
        if include_discarded:
            cls._click("全选已弃置", _crop(460, 415, 955, 475))
        if include_low_star:
            cls._click("4星及以下", _crop(460, 590, 955, 650))
        cls._click("确认", _crop(775, 725, 1145, 795))
        if not cls._visible("遗器分解", cls.BREAK_SCREEN, retries=5):
            raise RuntimeError("快速选择后未返回遗器分解页")
        return cls._count(_crop(610, 875, 830, 930))

    @staticmethod
    def _select_for_salvage(include_discarded, *, marked_count=0, allow_low_star_fallback=True):
        cls = WeeklyRelicCleanup
        material = cls._cfg_choice("relic_salvage_five_star_material", "remains", cls.SALVAGE_MATERIAL_LABELS)
        if include_discarded and material != "remains":
            # 配置非默认五星分解产物（如经验材料）时，先单独选择「全选已弃置」，与「4星及以下」彻底拆批，
            # 避免历史已弃置五星与低星混批时无法排除五星而误按原产物分解。
            discarded_count = cls._quick_select_once(include_discarded=True, include_low_star=False)
            if discarded_count > 0:
                cls._select_five_star_material(has_five_star=True)
                return discarded_count
            if marked_count > 0 or not allow_low_star_fallback:
                return 0
            return cls._quick_select_once(include_discarded=False, include_low_star=True)

        return cls._quick_select_once(include_discarded=include_discarded, include_low_star=True)

    @staticmethod
    def run(smart_discard=None, *, require_salvage=False):
        """Drain bounded 500-item batches; never complete on an uncertain UI."""
        if smart_discard is None:
            smart_discard = bool(cfg.get_value("weekly_relic_smart_discard_enable", False))
        material = WeeklyRelicCleanup._cfg_choice(
            "relic_salvage_five_star_material", "remains", WeeklyRelicCleanup.SALVAGE_MATERIAL_LABELS
        )
        split_discarded_and_low_star = bool(smart_discard and material != "remains")
        log.hr("每周清理遗器", 2)
        in_break_screen = False
        fatal = False
        total_salvaged = 0
        discarded_drained = False
        try:
            screen.change_to("bag_relicset")
            WeeklyRelicCleanup._click("分解", _crop(1130, 945, 1390, 1030))
            if not WeeklyRelicCleanup._visible("遗器分解", WeeklyRelicCleanup.BREAK_SCREEN, retries=5):
                raise RuntimeError("无法进入遗器分解页")
            in_break_screen = True

            for batch in range(WeeklyRelicCleanup.MAX_BATCHES):
                if WeeklyRelicCleanup._count(_crop(610, 875, 830, 930)) != 0:
                    raise RuntimeError("分解页已有其他选中的遗器，停止清理")
                if split_discarded_and_low_star and not discarded_drained:
                    marked_count = WeeklyRelicCleanup._mark_smart_discard()
                    count = WeeklyRelicCleanup._select_for_salvage(
                        True, marked_count=marked_count, allow_low_star_fallback=False
                    )
                    if count < marked_count:
                        raise RuntimeError(
                            f"快速选择后已选数量少于智能弃置数量：{count} < {marked_count}，停止清理"
                        )
                    if not count:
                        discarded_drained = True
                        count = WeeklyRelicCleanup._select_for_salvage(False)
                    else:
                        if not Relicset.start_break_down_relicset(use_ocr=True):
                            raise RuntimeError("遗器分解未完成")
                        total_salvaged += count
                        log.info(f"第 {batch + 1} 批分解了 {count} 件已弃置遗器")
                        if count < 500:
                            discarded_drained = True
                        continue
                else:
                    marked_count = WeeklyRelicCleanup._mark_smart_discard() if (smart_discard and not discarded_drained) else 0
                    count = WeeklyRelicCleanup._select_for_salvage(
                        smart_discard and not discarded_drained, marked_count=marked_count
                    )
                    if count < marked_count:
                        raise RuntimeError(
                            f"快速选择后已选数量少于智能弃置数量：{count} < {marked_count}，停止清理"
                        )

                if not count:
                    if require_salvage and total_salvaged == 0:
                        log.warning("没有找到可分解的遗器，未腾出背包空间")
                        return False
                    log.info("没有剩余可分解的遗器")
                    return True
                if not Relicset.start_break_down_relicset(use_ocr=True):
                    raise RuntimeError("遗器分解未完成")
                total_salvaged += count
                log.info(f"第 {batch + 1} 批分解了 {count} 件遗器")
                if count < 500:
                    return True
            raise RuntimeError("连续多批仍有待分解遗器，停止清理")
        except FATAL_GAME_ERRORS:
            fatal = True
            raise
        finally:
            if not fatal:
                if in_break_screen:
                    auto.press_key("esc")
                screen.change_to("main")
