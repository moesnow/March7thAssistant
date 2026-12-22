"""总览「完整运行将执行」的调整顺序。只有“保存”会写入设置，多账号时跟着当前账号保存。"""
from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import QHBoxLayout, QTreeWidgetItem, QVBoxLayout
from qfluentwidgets import (
    BodyLabel, FluentIcon as FIF, InfoBarPosition, MessageBoxBase, PushButton, SubtitleLabel, ToolButton,
    TreeWidget,
)

from app.components.notice_bar import InfoBar
from module.config import cfg
from module.localization import tr
from module.overview import plan
from module.overview.order import OrderEditor
from .style import resolve_icon


def _step(unit):
    if unit == "universe" and cfg.get_value("universe_category") == "divergent":
        return "divergent_count"
    return unit


class RunOrderDialog(MessageBoxBase):
    def __init__(self, parent):
        super().__init__(parent)
        self.editor = OrderEditor(cfg)
        self.viewLayout.addWidget(SubtitleLabel(tr("调整完整运行顺序"), self.widget))
        self.hintLabel = BodyLabel(tr("日常准备里的几项互相依赖，只能整组移动，每日实训要排在它后面。"
                                      "每日实训或日常领奖排到其他任务前面时，完整运行最后会再领一次实训和无名勋礼奖励。"),
                                   self.widget)
        self.hintLabel.setWordWrap(True)
        self.viewLayout.addWidget(self.hintLabel)
        self.widget.setMinimumWidth(min(560, parent.width() - 32))
        self.yesButton.setText(tr("保存"))
        self.cancelButton.setText(tr("取消"))

        self.tree = TreeWidget(self.widget)
        self.tree.setHeaderHidden(True)
        self.tree.setMinimumHeight(min(600, max(220, parent.height() - 280)))
        self.tree.currentItemChanged.connect(self._show_selection)
        self.tree.itemPressed.connect(self._select_group)
        self.upButton = self._tool(FIF.UP, tr("上移"), lambda: self._move(-1))
        self.downButton = self._tool(FIF.DOWN, tr("下移"), lambda: self._move(1))
        toolbar = QVBoxLayout()
        toolbar.addWidget(self.upButton)
        toolbar.addWidget(self.downButton)
        toolbar.addStretch()
        content = QHBoxLayout()
        content.addWidget(self.tree, 1)
        content.addLayout(toolbar)
        self.viewLayout.addLayout(content)
        self.resetButton = PushButton(FIF.SYNC, tr("恢复默认"), self.widget)
        self.resetButton.clicked.connect(self._reset)
        self.buttonLayout.insertWidget(0, self.resetButton)
        self._rebuild(0)

    def _tool(self, icon, label, callback):
        button = ToolButton(icon, self.widget)
        button.setAccessibleName(label)
        button.setToolTip(label)
        button.clicked.connect(callback)
        return button

    @staticmethod
    def _node(parent, step):
        node = QTreeWidgetItem(parent)
        node.setIcon(0, resolve_icon(plan.STEPS[step].icon).icon())
        node.setText(0, tr(plan.STEP_NAMES[step]))
        return node

    def _rebuild(self, index):
        with QSignalBlocker(self.tree):
            self.tree.clear()
            for unit in self.editor.items:
                node = self._node(self.tree, _step(unit))
                if unit == "prepare":
                    for step in plan.PREPARATION:
                        # 组内各项只用来说明日常准备包含什么，不能单独选中。
                        self._node(node, step).setFlags(Qt.ItemFlag.ItemIsEnabled)
                    node.setExpanded(True)
            self.tree.setCurrentItem(self.tree.topLevelItem(min(max(index, 0), len(self.editor.items) - 1)))
        self._show_selection()
        self.resetButton.setEnabled(not self.editor.is_default())

    def _index(self):
        node = self.tree.currentItem()
        if node is None:
            return -1
        return self.tree.indexOfTopLevelItem(node.parent() or node)

    def _select_group(self, node, _column=0):
        if node.parent() is not None:
            self.tree.setCurrentItem(node.parent())

    def _show_selection(self, *_):
        index = self._index()
        self.upButton.setEnabled(self.editor.can_move(index, -1))
        self.downButton.setEnabled(self.editor.can_move(index, 1))

    def _move(self, offset):
        index = self._index()
        if self.editor.can_move(index, offset):
            self.editor.move(index, offset)
            self._rebuild(index + offset)

    def _reset(self):
        index = self._index()
        unit = self.editor.items[index] if index >= 0 else None
        self.editor.reset()
        self._rebuild(self.editor.items.index(unit) if unit in self.editor.items else 0)

    def validate(self):
        try:
            self.editor.save()
        except (ValueError, OSError) as error:
            InfoBar.error(tr("保存失败"), str(error), position=InfoBarPosition.TOP, parent=self)
            return False
        return True
