"""用真实对话框验证调整顺序只改草稿，保存后才写入设置。"""
from unittest.mock import Mock

import pytest
from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import QDialog, QWidget

from app.overview import order_dialog as ui
from module.localization import tr
from module.overview import plan
from module.overview.order import OrderEditor
from tests.test_module.test_overview_shortcuts import Config

CUSTOM = ["prepare", "reward", "daily", *(key for key in plan.ORDER_UNITS if key not in ("prepare", "reward", "daily"))]


@pytest.fixture
def dialog(qtbot, monkeypatch):
    cfg = Config(universe_category="divergent")
    monkeypatch.setattr(ui, "cfg", cfg)
    host = QWidget()
    qtbot.addWidget(host)
    host.resize(1060, 900)
    host.show()

    def create():
        box = ui.RunOrderDialog(host)
        box.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        return box

    yield create, cfg
    host.hide()


def select(box, unit):
    box.tree.setCurrentItem(box.tree.topLevelItem(box.editor.items.index(unit)))


def test_preparation_moves_as_a_group_and_daily_stays_after_it(dialog):
    create, cfg = dialog
    box = create()
    names = [box.tree.topLevelItem(i).text(0) for i in range(box.tree.topLevelItemCount())]
    assert tr(plan.STEP_NAMES["divergent_count"]) in names and tr(plan.STEP_NAMES["lc3"]) not in names
    group = box.tree.topLevelItem(0)
    assert [group.child(i).text(0) for i in range(group.childCount())] == [tr(plan.STEP_NAMES[k]) for k in plan.PREPARATION]
    assert not group.child(0).flags() & Qt.ItemFlag.ItemIsSelectable
    box.tree.itemPressed.emit(group.child(3), 0)
    assert box.tree.currentItem() is group
    assert not box.upButton.isEnabled() and box.downButton.isEnabled() and not box.resetButton.isEnabled()
    select(box, "daily")
    while box.upButton.isEnabled():
        box.upButton.click()
    assert box.editor.items[:2] == ["prepare", "daily"] and box.tree.currentItem().text(0) == tr("每日实训")
    select(box, "prepare")
    assert not box.downButton.isEnabled() and box.resetButton.isEnabled() and not cfg.writes
    QTimer.singleShot(0, box.yesButton.click)
    assert box.exec() == QDialog.DialogCode.Accepted
    assert cfg.values[plan.ORDER_KEY][:2] == ["prepare", "daily"] and cfg.writes == [plan.ORDER_KEY]


def test_restore_default_keeps_the_selected_task_and_saves_an_empty_list(dialog):
    create, cfg = dialog
    cfg.values[plan.ORDER_KEY] = list(CUSTOM)
    box = create()
    assert box.editor.items[:3] == ["prepare", "reward", "daily"]
    select(box, "fight")
    box.resetButton.click()
    assert box.editor.is_default() and not box.resetButton.isEnabled()
    assert box.editor.items[box._index()] == "fight"
    assert box.validate() and cfg.values[plan.ORDER_KEY] == []


def test_conflicting_save_keeps_the_dialog_open(dialog, monkeypatch):
    create, cfg = dialog
    error = Mock()
    monkeypatch.setattr(ui.InfoBar, "error", error)
    box = create()
    box.show()
    other = OrderEditor(cfg)
    other.move(other.items.index("reward"), -1)
    other.save()
    select(box, "fight")
    box.upButton.click()
    box.yesButton.click()
    assert error.call_count == 1 and box.isVisible() and cfg.writes == [plan.ORDER_KEY]
    QTimer.singleShot(0, box.cancelButton.click)
    assert box.exec() == QDialog.DialogCode.Rejected
