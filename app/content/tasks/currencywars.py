from PySide6.QtCore import QSignalBlocker
from qfluentwidgets import MessageBox

from app.common.icon import UiIcon
from app.common.mascot import Mascot
from app.card.comboboxsettingcard2 import ComboBoxSettingCard2
from app.card.switchsettingcard1 import SwitchSettingCard1
from app.card.spinboxsettingcard1 import SpinBoxSettingCard1
from app.card.expandable_switch_setting_card import ExpandableComboBoxSettingCard
from app.components.mascot_dialog import add_mascot
from module.config import cfg
from module.localization import tr
from module.search.setting_text import choice_texts
from tasks.weekly.currency_wars_strategy import (
    A820_ANAXA,
    DEFAULT_STRATEGY as CURRENCY_WARS_DEFAULT,
    HIGH_ANAXA,
    STRATEGY_NAMES,
    is_higher_rank_difficulty,
    needs_strategy_guidance,
)


def _strategy_description(strategy):
    if strategy == CURRENCY_WARS_DEFAULT:
        return tr("仅推荐最低难度使用；挑战较高难度请使用「快捷配置」或改选阵容策略")
    if strategy == HIGH_ANAXA:
        return tr("连击那刻夏阵容，适合刷晋升点、冲职级等较高难度")
    if strategy == A820_ANAXA:
        return tr("A820 高难专用阵容；超频博弈时自动切换为连击那刻夏")
    return tr("实验性策略；如需常规高难阵容可使用「快捷配置」")


def confirm_high_difficulty_strategy(window):
    """手动切到较高职级难度且仍使用通用策略时，询问是否查看高难度快捷配置。"""
    confirm = MessageBox(
        tr("要一起调整阵容策略吗？"),
        tr("当前使用的是通用策略，主要适用于最低难度。\n"
           "在较高难度下使用该策略，可能会导致通关失败。\n\n"
           "小三月已经为你准备好了更适合高难度的快捷配置，要试试看吗？"),
        window,
    )
    confirm.yesButton.setText(tr("查看快捷配置"))
    confirm.cancelButton.setText(tr("保持当前策略"))
    add_mascot(confirm, Mascot.SERIOUS)
    return bool(confirm.exec())


def build(host):
    prompting = False
    dismissed = False

    host.currencywarsTypeCard = ComboBoxSettingCard2(
        "currencywars_type",
        UiIcon.OPTIONS,
        tr('类别'),
        '',
        texts=choice_texts("currencywars_type"),
        parent=host.card_parent,
    )
    host.currencywarsBonusEnableCard = SwitchSettingCard1(
        UiIcon.DIAMOND,
        tr('自动执行位面饰品快速提取'),
        tr("在领取积分奖励后自动执行位面饰品快速提取消耗深度沉浸器"),
        "currencywars_bonus_enable",
        parent=host.card_parent,
    )
    host.currencywarsRankDifficultyCard = ComboBoxSettingCard2(
        "currencywars_rank_difficulty",
        UiIcon.GAUGE,
        tr('职级难度'),
        '',
        texts=choice_texts("currencywars_rank_difficulty"),
        parent=host.card_parent,
    )
    visible_strategies = (CURRENCY_WARS_DEFAULT, HIGH_ANAXA, A820_ANAXA)
    host.currencywarsStrategySelectCard = ExpandableComboBoxSettingCard(
        "currencywars_strategy",
        UiIcon.LIST,
        tr("货币战争策略"),
        _strategy_description(cfg.get_value("currencywars_strategy")),
        texts={tr(STRATEGY_NAMES[value]): value for value in visible_strategies},
        parent=host.card_parent,
    )
    if cfg.get_value("currencywars_strategy") not in visible_strategies:
        with QSignalBlocker(host.currencywarsStrategySelectCard.comboBox):
            host.currencywarsStrategySelectCard.comboBox.setCurrentIndex(-1)
        host.currencywarsStrategySelectCard.comboBox.setPlaceholderText(tr("实验性"))
    host.currencywarsInmatchGuideCard = SwitchSettingCard1(
        UiIcon.OPTIONS,
        tr('启用局内自动推荐攻略阵容'),
        tr('当自动读取推荐阵容失败时，会用你上面选的货币战争策略阵容'),
        "currencywars_inmatch_guide",
        parent=host.card_parent,
    )
    host.currencywarsInvestmentPriorityCard = ComboBoxSettingCard2(
        "currencywars_investment_priority",
        UiIcon.OPTIONS,
        tr("投资选项优先级"),
        "",
        texts=choice_texts("currencywars_investment_priority"),
        parent=host.card_parent,
    )
    host.currencywarsUnfinishedMatchCard = ComboBoxSettingCard2(
        "currencywars_unfinished_match",
        UiIcon.OPTIONS,
        tr("未完成对局"),
        "",
        texts=choice_texts("currencywars_unfinished_match"),
        parent=host.card_parent,
    )
    host.currencywarsFastModeCard = SwitchSettingCard1(
        UiIcon.ROCKET,
        tr('启用速通模式'),
        tr("仅在首领节点处理装备"),
        "currencywars_fast_mode",
        parent=host.card_parent,
    )
    host.currencywarsTimeLimitCard = SpinBoxSettingCard1(
        "currencywars_time_limit",
        UiIcon.TIMER,
        tr("总时限"),
        tr("单次运行的分钟数，0 表示不限时"),
        default=240,
        parent=host.card_parent,
    )

    def refresh_guidance_state(*_args):
        nonlocal dismissed
        strategy = cfg.get_value("currencywars_strategy")
        host.currencywarsStrategySelectCard.card.setContent(_strategy_description(strategy))
        if not needs_strategy_guidance(
            cfg.get_value("currencywars_rank_difficulty"),
            strategy,
            inmatch_guide=bool(cfg.get_value("currencywars_inmatch_guide", False)),
        ):
            dismissed = False

    def on_rank_difficulty_changed(index: int):
        nonlocal prompting, dismissed
        difficulty = host.currencywarsRankDifficultyCard.comboBox.itemData(index)
        if cfg.get_value("currencywars_rank_difficulty") != difficulty:
            return
        if not is_higher_rank_difficulty(difficulty):
            dismissed = False
            return
        if prompting or dismissed:
            return
        if not needs_strategy_guidance(
            difficulty,
            cfg.get_value("currencywars_strategy"),
            inmatch_guide=bool(cfg.get_value("currencywars_inmatch_guide", False)),
        ):
            return
        prompting = True
        try:
            open_presets = confirm_high_difficulty_strategy(host.window)
        finally:
            prompting = False
        if open_presets:
            callback = getattr(host, "open_presets", None)
            if callable(callback):
                callback()
        else:
            dismissed = True

    host.refresh_currencywars_guidance = refresh_guidance_state
    host.currencywarsRankDifficultyCard.comboBox.currentIndexChanged.connect(on_rank_difficulty_changed)
    return host.finish("currencywars", (
        ("currencywarsStrategySelectCard", ('currencywarsInmatchGuideCard', 'currencywarsInvestmentPriorityCard', 'currencywarsUnfinishedMatchCard')),
    ))
