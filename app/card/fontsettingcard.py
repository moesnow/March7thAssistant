from typing import Union

from PySide6.QtCore import Qt, QSignalBlocker
from PySide6.QtGui import QIcon
from qfluentwidgets import ComboBox, FluentIconBase, SettingCard

from app.common.fonts import AUTO_FONT, installed_font_families, normalize_font_family, resolve_font_family
from module.config import cfg
from module.localization import tr


class FontSettingCard(SettingCard):
    """Pick an installed system font, or keep the platform default."""

    def __init__(self, configname: str, icon: Union[str, QIcon, FluentIconBase],
                 title, content=None, parent=None):
        super().__init__(icon, title, content, parent)
        self.configname = configname
        self._extra_value = None
        self.comboBox = ComboBox(self)
        self.comboBox.setMinimumWidth(220)
        self.comboBox.setMaxVisibleItems(16)
        self.comboBox.addItem(tr("跟随系统"), userData=AUTO_FONT)
        self._installed = installed_font_families()
        for family in self._installed.values():
            self.comboBox.addItem(family, userData=family)
        self.hBoxLayout.addWidget(self.comboBox, 0, Qt.AlignmentFlag.AlignRight)
        self.hBoxLayout.addSpacing(16)
        self.setConfigValue(cfg.get_value(configname, AUTO_FONT))
        self.comboBox.currentIndexChanged.connect(self._onCurrentIndexChanged)

    def setConfigValue(self, value):
        """Show the saved value even if that font is no longer installed."""
        value = normalize_font_family(value)
        if value != AUTO_FONT:
            value = resolve_font_family(value, self._installed) or value
        with QSignalBlocker(self.comboBox):
            if self._extra_value is not None:
                index = self.comboBox.findData(self._extra_value)
                if index >= 0:
                    self.comboBox.removeItem(index)
                self._extra_value = None
            index = self.comboBox.findData(value)
            if index < 0:
                self.comboBox.addItem(f"{value} ({tr('未安装')})", userData=value)
                index = self.comboBox.count() - 1
                self._extra_value = value
            self.comboBox.setCurrentIndex(index)

    def _onCurrentIndexChanged(self, index: int):
        value = self.comboBox.itemData(index)
        if value is not None:
            cfg.set_value(self.configname, value)
