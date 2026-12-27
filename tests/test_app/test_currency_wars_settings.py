import sys
from pathlib import Path

from module.localization import tr

import pytest
from PySide6.QtCore import Qt

from tasks.weekly.currency_wars_strategy import (
    A820_ANAXA,
    CURRENT_DIFFICULTY,
    DEFAULT_STRATEGY,
    HIGH_ANAXA,
    HIGH_FIREFLY,
    HIGH_SERVAL,
    HIGHEST_DIFFICULTY,
    LOWEST_DIFFICULTY,
    PROMOTION_CAP_DIFFICULTY,
    RANK_DIFFICULTIES,
    is_higher_rank_difficulty,
    needs_strategy_guidance,
)


pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="原生设置界面仅在 Windows 验证")


@pytest.fixture
def open_currency(qtbot, page_config, content_window):
    from app.task_interface import TaskInterface

    def open_page(yaml):
        config = page_config(yaml)
        interface = TaskInterface(content_window)
        qtbot.addWidget(interface)
        content_window.resize(1050, 800)
        interface.resize(content_window.size())
        content_window.show()
        interface.show()
        assert interface.showTask("currencywars")
        return config, interface.pages["currencywars"]

    return open_page


@pytest.mark.parametrize(("saved_limit", "expected"), [(None, 240), ("bad", 240), (120, 120)])
def test_currency_wars_time_limit_is_at_the_bottom_and_saves_minutes(open_currency, saved_limit, expected):
    contents = "currencywars_strategy: s2_anaxa_high\n"
    if saved_limit is not None:
        contents += f"currencywars_time_limit: {saved_limit}\n"
    config, page = open_currency(contents)
    widget = page.host

    card = widget.currencywarsTimeLimitCard
    section = page.views["advanced"]
    assert section.isAncestorOf(card)
    assert section.bodyLayout.itemAt(section.bodyLayout.count() - 1).widget() is card
    assert card.spinBox.value() == expected
    assert (card.spinBox.minimum(), card.spinBox.maximum()) == (0, 1440)
    card.spinBox.setValue(360)
    assert config.yaml.load(Path(config.config_path).read_text(encoding="utf-8"))["currencywars_time_limit"] == 360
    card.spinBox.setValue(0)
    assert config.yaml.load(Path(config.config_path).read_text(encoding="utf-8"))["currencywars_time_limit"] == 0


@pytest.mark.parametrize("legacy", ("aglaea", "seele", "s2_anaxa"))
def test_currency_wars_old_config_requires_explicit_migration(open_currency, legacy):
    config, page = open_currency(f"currencywars_strategy: {legacy}\n")
    widget = page.host
    assert config.get_value("currencywars_strategy") == legacy
    assert not page.notice.isHidden()
    page.notice.actionButton.click()
    config._load_config()
    assert config.get_value("currencywars_strategy") == HIGH_ANAXA
    assert widget.currencywarsStrategySelectCard.comboBox.currentData() == HIGH_ANAXA
    assert page.notice.isHidden()


@pytest.mark.parametrize(("configured", "displayed"), [
    (None, DEFAULT_STRATEGY),
    (DEFAULT_STRATEGY, DEFAULT_STRATEGY),
    (HIGH_ANAXA, HIGH_ANAXA),
    (HIGH_FIREFLY, None),
    (HIGH_SERVAL, None),
])
def test_currency_wars_settings_lists_default_and_anaxa_strategies(open_currency, configured, displayed):
    config, page = open_currency(f"currencywars_strategy: {configured}\n" if configured else "{}\n")
    widget = page.host

    assert page.notice.isHidden()
    combo = widget.currencywarsStrategySelectCard.comboBox
    assert [combo.itemData(index) for index in range(combo.count())] == [DEFAULT_STRATEGY, HIGH_ANAXA, A820_ANAXA]
    assert combo.currentData() == displayed
    config._load_config()
    assert config.get_value("currencywars_strategy") == (configured or DEFAULT_STRATEGY)
    if displayed is None:
        assert combo.text() == tr("实验性")
        combo.setCurrentIndex(0)
        config._load_config()
        assert config.get_value("currencywars_strategy") == DEFAULT_STRATEGY


def test_currency_wars_unfinished_match_defaults_to_restart_and_saves_resume(open_currency):
    config, page = open_currency("currencywars_strategy: s2_anaxa_high\n")
    widget = page.host

    card = widget.currencywarsUnfinishedMatchCard
    assert card.parent() is widget.currencywarsStrategySelectCard.view
    combo = card.comboBox
    assert combo.currentData() == "restart"
    combo.setCurrentIndex(combo.findData("resume"))
    config._load_config(save=False)
    assert config.get_value("currencywars_unfinished_match") == "resume"


def test_currency_wars_investment_priority_defaults_to_strategy_and_saves_catalog(open_currency, qtbot):
    config, page = open_currency("currencywars_strategy: default\n")
    widget = page.host

    card = widget.currencywarsInvestmentPriorityCard
    strategy = widget.currencywarsStrategySelectCard
    assert card.parent() is strategy.view
    assert not strategy.isExpand
    collapsed_height = strategy.height()
    with qtbot.waitSignal(strategy.expandAni.finished):
        qtbot.mouseClick(strategy.card.expandButton, Qt.MouseButton.LeftButton)
    assert strategy.isExpand and strategy.height() > collapsed_height
    for child in (card, widget.currencywarsUnfinishedMatchCard):
        assert not child.visibleRegion().isEmpty()
    combo = card.comboBox
    assert combo.currentData() == "strategy"
    combo.setCurrentIndex(combo.findData("catalog"))
    config._load_config(save=False)
    assert config.get_value("currencywars_investment_priority") == "catalog"


def test_currency_wars_quick_presets(open_currency):
    config, page = open_currency(
        "currencywars_strategy: aglaea\ncurrencywars_enable: false\ncurrencywars_timestamp: 123\n"
        "currencywars_investment_priority: catalog\ncurrencywars_unfinished_match: resume\n",
    )
    widget = page.host
    preset = page.header.presetButton
    assert page.header.isAncestorOf(preset)
    assert widget.currencywarsStrategySelectCard.isHidden()
    actions = preset.menu().actions()
    expected_values = (("overclock", "lowest", DEFAULT_STRATEGY, True),
                       ("overclock", PROMOTION_CAP_DIFFICULTY, HIGH_ANAXA, False),
                       ("normal", "highest", HIGH_ANAXA, False))
    assert len(actions) == len(expected_values)
    for action, expected in zip(actions, expected_values):
        action.trigger()
        config._load_config(save=False)
        assert (
            config.get_value("currencywars_type"),
            config.get_value("currencywars_rank_difficulty"),
            config.get_value("currencywars_strategy"),
            config.get_value("currencywars_fast_mode"),
        ) == expected
        assert (
            widget.currencywarsTypeCard.comboBox.currentData(),
            widget.currencywarsRankDifficultyCard.comboBox.currentData(),
            widget.currencywarsStrategySelectCard.comboBox.currentData(),
            widget.currencywarsFastModeCard.switchButton.isChecked(),
        ) == expected
        assert page.notice.isHidden()
        assert not widget.currencywarsStrategySelectCard.isHidden()
        assert config.get_value("currencywars_enable") is False
        assert config.get_value("currencywars_timestamp") == 123
        assert config.get_value("currencywars_investment_priority") == "catalog"
        assert config.get_value("currencywars_unfinished_match") == "resume"


def test_currency_wars_strategy_guidance_predicates():
    assert not is_higher_rank_difficulty(LOWEST_DIFFICULTY)
    for difficulty in (CURRENT_DIFFICULTY, HIGHEST_DIFFICULTY, PROMOTION_CAP_DIFFICULTY):
        assert difficulty in RANK_DIFFICULTIES
        assert is_higher_rank_difficulty(difficulty)
        assert needs_strategy_guidance(difficulty, DEFAULT_STRATEGY)
        assert not needs_strategy_guidance(difficulty, HIGH_ANAXA)
        assert not needs_strategy_guidance(difficulty, A820_ANAXA)
        assert not needs_strategy_guidance(difficulty, HIGH_FIREFLY)
        assert not needs_strategy_guidance(difficulty, "aglaea")
        assert not needs_strategy_guidance(difficulty, DEFAULT_STRATEGY, inmatch_guide=True)
    assert not is_higher_rank_difficulty(None)
    assert not is_higher_rank_difficulty("unknown")
    assert not needs_strategy_guidance(LOWEST_DIFFICULTY, DEFAULT_STRATEGY)
    assert not needs_strategy_guidance("unknown", DEFAULT_STRATEGY)


def test_default_strategy_display_name_and_dynamic_descriptions(open_currency):
    config, page = open_currency("{}\n")
    card = page.host.currencywarsStrategySelectCard
    combo = card.comboBox
    assert combo.itemText(combo.findData(DEFAULT_STRATEGY)) == tr("通用策略（仅推荐最低难度）")
    assert combo.currentData() == DEFAULT_STRATEGY
    assert "快捷配置" in card.card.contentLabel.text()
    assert config.get_value("currencywars_strategy") == DEFAULT_STRATEGY

    combo.setCurrentIndex(combo.findData(HIGH_ANAXA))
    assert "连击那刻夏" in card.card.contentLabel.text()

    combo.setCurrentIndex(combo.findData(A820_ANAXA))
    assert "A820" in card.card.contentLabel.text()


@pytest.mark.parametrize("difficulty", (HIGHEST_DIFFICULTY, PROMOTION_CAP_DIFFICULTY, CURRENT_DIFFICULTY))
def test_saved_high_difficulty_default_shows_persistent_notice_without_popup(open_currency, monkeypatch, difficulty):
    from app.content.tasks import currencywars as cw_module

    prompts = []
    monkeypatch.setattr(cw_module, "confirm_high_difficulty_strategy", lambda *_: prompts.append(True) or False)

    config, page = open_currency(
        f"currencywars_rank_difficulty: {difficulty}\ncurrencywars_strategy: {DEFAULT_STRATEGY}\n"
    )
    assert prompts == []
    assert page.notice.isHidden()
    assert not page.strategyNotice.isHidden()
    assert page.strategyNotice.actionButton.text() == tr("查看快捷配置")

    # 切走再切回页面也不会弹窗
    assert page.interface.showTask("power")
    assert page.interface.showTask("currencywars")
    assert prompts == []
    assert not page.strategyNotice.isHidden()

    # 点击常驻提示条里的快捷配置入口，直接展开页头快捷配置菜单
    page.strategyNotice.actionButton.click()
    assert page.header.presetButton.menu().isVisible()
    page.header.presetButton.menu().hide()
    assert config.get_value("currencywars_strategy") == DEFAULT_STRATEGY


@pytest.mark.parametrize("difficulty", (HIGHEST_DIFFICULTY, PROMOTION_CAP_DIFFICULTY, CURRENT_DIFFICULTY))
def test_manual_higher_difficulty_prompts_and_opens_presets_on_confirm(open_currency, monkeypatch, difficulty):
    from qfluentwidgets import MessageBox
    from app.common.mascot import Mascot
    from tests.test_app.mascot_assertions import assert_pose

    boxes = []

    def accept(box):
        boxes.append(box)
        return True

    monkeypatch.setattr(MessageBox, "exec", accept)

    config, page = open_currency(f"currencywars_rank_difficulty: {LOWEST_DIFFICULTY}\ncurrencywars_strategy: {DEFAULT_STRATEGY}\n")
    diff_combo = page.host.currencywarsRankDifficultyCard.comboBox
    assert page.strategyNotice.isHidden()

    diff_combo.setCurrentIndex(diff_combo.findData(difficulty))
    assert len(boxes) == 1
    box = boxes[0]
    assert box.titleLabel.text() == tr("要一起调整阵容策略吗？")
    assert "通用策略" in box.contentLabel.text()
    assert box.yesButton.text() == tr("查看快捷配置")
    assert box.cancelButton.text() == tr("保持当前策略")
    assert_pose(box.mascotLabel.pixmap(), Mascot.SERIOUS)
    # 确认只打开快捷配置菜单，未经选择不覆盖策略
    assert config.get_value("currencywars_rank_difficulty") == difficulty
    assert config.get_value("currencywars_strategy") == DEFAULT_STRATEGY
    assert page.header.presetButton.menu().isVisible()
    assert not page.strategyNotice.isHidden()

    # 从菜单中选择高难快捷配置后，不再二次弹窗且常驻提示自动消失
    rank_action = page.header.presetButton.menu().actions()[2]
    rank_action.trigger()
    assert len(boxes) == 1
    assert config.get_value("currencywars_strategy") == HIGH_ANAXA
    assert page.strategyNotice.isHidden()


def test_manual_higher_difficulty_keep_current_avoids_repeated_prompt_until_reset(open_currency, monkeypatch):
    from app.content.tasks import currencywars as cw_module

    prompts = []
    monkeypatch.setattr(cw_module, "confirm_high_difficulty_strategy", lambda *_: prompts.append(True) or False)

    config, page = open_currency(f"currencywars_rank_difficulty: {LOWEST_DIFFICULTY}\ncurrencywars_strategy: {DEFAULT_STRATEGY}\n")
    diff_combo = page.host.currencywarsRankDifficultyCard.comboBox

    # 切到最高职级 -> 弹窗，选择保持当前策略
    diff_combo.setCurrentIndex(diff_combo.findData(HIGHEST_DIFFICULTY))
    assert len(prompts) == 1
    assert config.get_value("currencywars_rank_difficulty") == HIGHEST_DIFFICULTY
    assert config.get_value("currencywars_strategy") == DEFAULT_STRATEGY
    assert not page.strategyNotice.isHidden()

    # 本轮刚明确选择保持当前策略，切到另一高难档位不重复打扰
    diff_combo.setCurrentIndex(diff_combo.findData(PROMOTION_CAP_DIFFICULTY))
    assert len(prompts) == 1
    assert not page.strategyNotice.isHidden()

    # 切回最低职级后常驻提示消失；再次手动升到高难会重新提醒
    diff_combo.setCurrentIndex(diff_combo.findData(LOWEST_DIFFICULTY))
    assert len(prompts) == 1
    assert page.strategyNotice.isHidden()

    diff_combo.setCurrentIndex(diff_combo.findData(HIGHEST_DIFFICULTY))
    assert len(prompts) == 2


@pytest.mark.parametrize("extra_yaml", [
    f"currencywars_strategy: {HIGH_ANAXA}\n",
    f"currencywars_strategy: {A820_ANAXA}\n",
    f"currencywars_strategy: {HIGH_FIREFLY}\n",
    f"currencywars_strategy: {DEFAULT_STRATEGY}\ncurrencywars_inmatch_guide: true\n",
])
def test_non_default_or_inmatch_guide_skips_prompt_and_notice(open_currency, monkeypatch, extra_yaml):
    from app.content.tasks import currencywars as cw_module

    prompts = []
    monkeypatch.setattr(cw_module, "confirm_high_difficulty_strategy", lambda *_: prompts.append(True) or False)

    _, page = open_currency(f"currencywars_rank_difficulty: {LOWEST_DIFFICULTY}\n{extra_yaml}")
    diff_combo = page.host.currencywarsRankDifficultyCard.comboBox
    diff_combo.setCurrentIndex(diff_combo.findData(HIGHEST_DIFFICULTY))
    assert prompts == []
    assert page.strategyNotice.isHidden()


def test_programmatic_changes_and_account_rebuild_never_prompt(open_currency, monkeypatch):
    from app.content.tasks import currencywars as cw_module

    prompts = []
    monkeypatch.setattr(cw_module, "confirm_high_difficulty_strategy", lambda *_: prompts.append(True) or False)

    config, page = open_currency(f"currencywars_rank_difficulty: {LOWEST_DIFFICULTY}\ncurrencywars_strategy: {DEFAULT_STRATEGY}\n")
    interface = page.interface

    # 程序性写入高难度（回显 / 同步 / 恢复共享）不弹窗，仅显示常驻提示
    config.set_value("currencywars_rank_difficulty", HIGHEST_DIFFICULTY)
    assert prompts == []
    assert page.host.currencywarsRankDifficultyCard.comboBox.currentData() == HIGHEST_DIFFICULTY
    assert not page.strategyNotice.isHidden()

    # 账号切换重建任务页不弹窗，仍显示常驻提示
    interface.rebuild(account_changed=True)
    rebuilt_page = interface.pages["currencywars"]
    assert prompts == []
    assert not rebuilt_page.strategyNotice.isHidden()

    # 快捷配置应用高难度预设不弹窗且隐藏常驻提示
    assert interface.model.apply_preset("currencywars", "rank")
    assert prompts == []
    assert rebuilt_page.strategyNotice.isHidden()
