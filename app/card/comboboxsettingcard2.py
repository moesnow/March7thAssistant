from qfluentwidgets import (ComboBox, SettingCard, FluentIcon, FluentIconBase)
from typing import Union
from PySide6.QtCore import Qt, QSignalBlocker
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QPushButton

from module.config import cfg
from module.connection_values import build_target_supported
from module.instance_limits import ECHO
from module.localization import get_instance_names, get_raw_instance_names, tr, trc
from utils.desktop import open_log_folder
from ..tools.check_theme_change import applyTheme, current_theme_preference
from ..common.holiday import (
    HOLIDAY_AUTO,
    HOLIDAY_OFF,
    configured_holiday_preference,
    holiday_clock,
    holiday_options,
    normalize_holiday_preference,
)
from ..common.icon import UiIcon
from ..components.evey_decoration import EveyControlDecoration
from app.common.signal_bus import signalBus


class ComboBoxSettingCard2(SettingCard):
    """ Setting card with a combo box """

    def __init__(self, configname: str, icon: Union[str, QIcon, FluentIconBase], title, content=None, texts=None, parent=None):
        super().__init__(icon, title, content, parent)
        self.configname = configname
        self.comboBox = ComboBox(self)
        self.hBoxLayout.addWidget(self.comboBox, 0, Qt.AlignmentFlag.AlignRight)
        self.hBoxLayout.addSpacing(16)

        for key, value in texts.items():
            self.comboBox.addItem(key, userData=value)
            if value == cfg.get_value(configname):
                self.comboBox.setCurrentText(key)

        self.comboBox.currentIndexChanged.connect(self._onCurrentIndexChanged)

    def _onCurrentIndexChanged(self, index: int):
        cfg.set_value(self.configname, self.comboBox.itemData(index))


class ComboBoxSettingCardEchoInstance(SettingCard):
    """历战余响打哪一个。只改 instance_names 里历战余响这一项，其余副本类型仍在清体力的「副本名称」里选。"""

    def __init__(self, icon: Union[str, QIcon, FluentIconBase], title, parent=None):
        super().__init__(icon, title, tr("每周 3 次奖励都打这个副本"), parent)
        self.comboBox = ComboBox(self)
        self.comboBox.setPlaceholderText(tr("未选择"))
        self.hBoxLayout.addWidget(self.comboBox, 0, Qt.AlignmentFlag.AlignRight)
        self.hBoxLayout.addSpacing(16)
        bosses = get_instance_names().get(tr(ECHO), {})
        # 不列「无」：不想打就关掉「加入完整运行」。
        for name in get_raw_instance_names().get(ECHO, {}):
            if name != "无":
                boss = bosses.get(tr(name))
                self.comboBox.addItem(f"{tr(name)} · {boss}" if boss else tr(name), userData=name)
        self.setConfigValue(self._names().get(ECHO))
        self.comboBox.currentIndexChanged.connect(self._onCurrentIndexChanged)

    @staticmethod
    def _names():
        names = cfg.get_value("instance_names")
        return names if isinstance(names, dict) else {}

    def setConfigValue(self, name):
        """配置里是「无」或列表里没有的副本时显示「未选择」，不替用户选第一项。"""
        with QSignalBlocker(self.comboBox):
            self.comboBox.setCurrentIndex(self.comboBox.findData(name))
        self.refreshNote()

    def refreshNote(self):
        chosen = self.comboBox.currentIndex() >= 0
        if cfg.get_value("build_target_enable") and build_target_supported(cfg):
            text = (tr("已启用培养目标：培养目标里有历战余响时打它，没有时才打这个") if chosen
                    else tr("已启用培养目标：培养目标里有历战余响时打它，没有时不打（这里还没选）"))
        else:
            text = tr("每周 3 次奖励都打这个副本") if chosen else tr("还没选副本，不会打历战余响")
        self.setContent(text)

    def _onCurrentIndexChanged(self, index: int):
        name = self.comboBox.itemData(index)
        if name is not None:
            cfg.set_value("instance_names", {**self._names(), ECHO: name})
        self.refreshNote()


class ComboBoxSettingCardTheme(ComboBoxSettingCard2):
    """Include Evernight in the theme list once unlocked."""

    def __init__(self, window):
        self._window = window if hasattr(window, '_evernight') else None
        super().__init__(
            'ui_theme', FluentIcon.BRUSH, tr('界面主题'), tr('选择应用的显示主题'),
            texts={tr('跟随系统'): 'auto', tr('浅色'): 'light', tr('深色'): 'dark'},
        )
        self.eveyDecoration = EveyControlDecoration(
            self.comboBox, 'evey-decoration-wide.png', (-52, -15, 14, 15))
        if self._window is None:
            return
        self.setEvernightMode(window._evernight_active)
        if window._evernight.unlocked:
            self.showEvernightOption()

    def showEvernightOption(self):
        with QSignalBlocker(self.comboBox):
            index = self.comboBox.findData('evernight')
            if index < 0:
                self.comboBox.addItem(tr('长夜'), userData='evernight')
                index = self.comboBox.count() - 1
            if self._window._evernight.selected:
                self.comboBox.setCurrentIndex(index)

    def setEvernightMode(self, active):
        self.eveyDecoration.setActive(active)

    def _onCurrentIndexChanged(self, index):
        if self._window is None:
            super()._onCurrentIndexChanged(index)
            applyTheme(None)
        elif not self._window.set_ui_theme(self.comboBox.itemData(index)):
            previous = self.comboBox.findData(current_theme_preference(self._window))
            with QSignalBlocker(self.comboBox):
                self.comboBox.setCurrentIndex(max(0, previous))


class ComboBoxSettingCardHoliday(ComboBoxSettingCard2):
    """节日限定外观设置卡：与深浅色主题独立，切换后即时刷新。"""

    def __init__(self, window, parent=None):
        self._window = window if hasattr(window, 'set_ui_holiday_theme') else None
        texts = {
            (trc('holiday_theme', '关闭') if value == HOLIDAY_OFF else tr(label)): value
            for value, label in holiday_options()
        }
        super().__init__(
            'ui_holiday_theme',
            UiIcon.SPARKLE,
            tr('节日限定外观'),
            tr('按日期自动切换节日外观，也可手动指定或关闭'),
            texts=texts,
            parent=parent,
        )
        self.setConfigValue(cfg.get_value('ui_holiday_theme', HOLIDAY_AUTO), refresh=False)

    def setConfigValue(self, value, *, refresh=True):
        normalized = normalize_holiday_preference(value)
        with QSignalBlocker(self.comboBox):
            index = self.comboBox.findData(normalized)
            self.comboBox.setCurrentIndex(max(0, index))
        if refresh:
            holiday_clock().refresh()

    def _onCurrentIndexChanged(self, index: int):
        preference = self.comboBox.itemData(index)
        if self._window is None:
            super()._onCurrentIndexChanged(index)
            holiday_clock().refresh()
        elif not self._window.set_ui_holiday_theme(preference):
            self.setConfigValue(configured_holiday_preference(cfg), refresh=False)


class ComboBoxSettingCardLog(SettingCard):
    """ Setting card with a combo box """

    def __init__(self, configname: str, icon: Union[str, QIcon, FluentIconBase], title, content=None, texts=None, parent=None):
        super().__init__(icon, title, content, parent)
        self.configname = configname

        self.button = QPushButton(tr("打开日志文件夹"), self)
        self.button.setObjectName('primaryButton')
        self.hBoxLayout.addWidget(self.button, 0, Qt.AlignmentFlag.AlignRight)
        self.hBoxLayout.addSpacing(10)
        self.button.clicked.connect(self._onClicked)

        self.comboBox = ComboBox(self)
        self.hBoxLayout.addWidget(self.comboBox, 0, Qt.AlignmentFlag.AlignRight)
        self.hBoxLayout.addSpacing(16)

        for key, value in texts.items():
            self.comboBox.addItem(key, userData=value)
            if value == cfg.get_value(configname):
                self.comboBox.setCurrentText(key)

        self.comboBox.currentIndexChanged.connect(self._onCurrentIndexChanged)

    def _onCurrentIndexChanged(self, index: int):
        cfg.set_value(self.configname, self.comboBox.itemData(index))

    def _onClicked(self):
        open_log_folder()


class ComboBoxSettingCardLanguage(ComboBoxSettingCard2):
    """Combo box setting card specialized for UI language changes.

    Requests an in-place language refresh after the popup has closed.
    """

    def _onCurrentIndexChanged(self, index: int):
        new_val = self.comboBox.itemData(index)
        # 由主窗口在刷新事务中保存配置，失败时才能恢复原值（包括 auto）。
        # 不与已保存值比较：等待期间选回原语言，也必须覆盖之前的请求。
        signalBus.uiLanguageChanged.emit(new_val)
