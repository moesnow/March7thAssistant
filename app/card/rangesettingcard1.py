from typing import Union

from PySide6.QtCore import QSignalBlocker, Qt, Signal, QSize
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QLabel, QToolButton
from qfluentwidgets import (SettingCard, FluentIconBase, SwitchButton, IndicatorPosition,
                            Slider, FluentIcon, qconfig, isDarkTheme, Theme)

from module.config import cfg


class _Slider(Slider):
    """平时排 268 宽；页面窄时最窄缩到 140，免得把整张卡片撑出视口。"""

    def sizeHint(self):
        hint = super().sizeHint()
        return QSize(max(hint.width(), 268), hint.height())


class RangeSettingCard1(SettingCard):
    """ Setting card with a slider """

    valueChanged = Signal(int)

    def __init__(self, configname: str, Range: dict, icon: Union[str, QIcon, FluentIconBase], title, content=None, parent=None, *, special_max: tuple[int, str] | None = None):
        """
        Parameters
        ----------
        configItem: RangeConfigItem
            configuration item operated by the card

        icon: str | QIcon | FluentIconBase
            the icon to be drawn

        title: str
            the title of card

        content: str
            the content of card

        parent: QWidget
            parent widget

        special_max: tuple[int, str] | None
            可选的滑块最右端特殊档位 (config_value, label_text)，例如 (0, "无限制")
        """
        super().__init__(icon, title, content, parent)
        self.configname = configname
        self._min_value = int(Range[0])
        self._max_value = int(Range[1])
        self._special_max = special_max
        self.slider = _Slider(Qt.Horizontal, self)
        self.valueLabel = QLabel(self)
        self.slider.setMinimumWidth(140)

        self.minusButton = QToolButton()  # 新增减按钮
        self.plusButton = QToolButton()   # 新增加按钮

        # 设置按钮样式和图标
        self.updateButtonStyle()

        self.minusButton.setFixedSize(28, 28)   # 设置按钮大小
        self.plusButton.setFixedSize(28, 28)    # 设置按钮大小
        self.minusButton.setIconSize(QSize(12, 12))  # 图标大小
        self.plusButton.setIconSize(QSize(12, 12))   # 图标大小

        self.slider.setSingleStep(1)

        # 监听主题变化
        qconfig.themeChanged.connect(self.updateButtonStyle)
        slider_max = self._max_value + 1 if self._special_max is not None else self._max_value
        self.slider.setRange(self._min_value, slider_max)
        self.setConfigValue(cfg.get_value(self.configname))

        self.hBoxLayout.addStretch(1)
        self.hBoxLayout.addWidget(self.valueLabel, 0, Qt.AlignmentFlag.AlignRight)
        self.hBoxLayout.addSpacing(10)
        self.hBoxLayout.addWidget(self.minusButton, 0, Qt.AlignmentFlag.AlignRight)  # 加入减号按钮
        self.hBoxLayout.addSpacing(4)  # 在减号按钮和滑块之间增加4像素间隔
        self.hBoxLayout.addWidget(self.slider, 0, Qt.AlignmentFlag.AlignRight)
        self.hBoxLayout.addSpacing(4)  # 在滑块和加号按钮之间增加4像素间隔
        self.hBoxLayout.addWidget(self.plusButton, 0, Qt.AlignmentFlag.AlignRight)   # 加入加号按钮
        self.hBoxLayout.addSpacing(16)

        self.valueLabel.setObjectName('valueLabel')
        # configname.valueChanged.connect(self.setValue)
        self.slider.valueChanged.connect(self.__onValueChanged)
        self.minusButton.clicked.connect(self.decreaseValue)        # 连接按钮信号
        self.plusButton.clicked.connect(self.increaseValue)        # 连接按钮信号

    def _config_to_slider(self, value: int) -> int:
        if self._special_max is not None and value == self._special_max[0]:
            return self._max_value + 1
        return max(self._min_value, min(self._max_value, value))

    def _slider_to_config(self, slider_value: int) -> int:
        if self._special_max is not None and slider_value > self._max_value:
            return self._special_max[0]
        return slider_value

    def _updateValueLabel(self, config_value: int) -> None:
        if self._special_max is not None and config_value == self._special_max[0]:
            self.valueLabel.setText(self._special_max[1])
        else:
            self.valueLabel.setNum(config_value)
        self.valueLabel.adjustSize()

    def setConfigValue(self, value) -> None:
        """刷新显示而不写回配置。"""
        if isinstance(value, bool):
            config_value = self._special_max[0] if self._special_max is not None else self._min_value
        else:
            try:
                config_value = int(value)
            except (TypeError, ValueError, OverflowError):
                config_value = self._special_max[0] if self._special_max is not None else self._min_value
        slider_value = self._config_to_slider(config_value)
        shown_value = self._slider_to_config(slider_value)
        with QSignalBlocker(self.slider):
            self.slider.setValue(slider_value)
        self._updateValueLabel(shown_value)

    def __onValueChanged(self, slider_value: int):
        """ slider value changed slot """
        config_value = self._slider_to_config(slider_value)
        self.setValue(config_value)
        self.valueChanged.emit(config_value)

    def setValue(self, value):
        slider_value = self._config_to_slider(int(value))
        config_value = self._slider_to_config(slider_value)
        cfg.set_value(self.configname, config_value)
        self._updateValueLabel(config_value)
        with QSignalBlocker(self.slider):
            self.slider.setValue(slider_value)

    def decreaseValue(self):
        value = self.slider.value()
        if value > self.slider.minimum():
            self.slider.setValue(value - 1)

    def increaseValue(self):
        value = self.slider.value()
        if value < self.slider.maximum():
            self.slider.setValue(value + 1)

    def updateButtonStyle(self):
        """根据当前主题更新按钮样式"""
        style = '''
            QToolButton {
                background-color: transparent;
                border: 1px solid %s;
                border-radius: 5px;
            }
            QToolButton:hover {
                background-color: %s;
            }
            QToolButton:pressed {
                background-color: %s;
            }
        '''

        if isDarkTheme():
            # 深色主题
            border_color = '#424242'
            hover_color = '#424242'
            pressed_color = '#333333'
        else:
            # 浅色主题
            border_color = '#E5E5E5'
            hover_color = '#E5E5E5'
            pressed_color = '#DDDDDD'

        self.minusButton.setStyleSheet(style % (border_color, hover_color, pressed_color))
        self.plusButton.setStyleSheet(style % (border_color, hover_color, pressed_color))

        # 更新图标
        self.minusButton.setIcon(FluentIcon.REMOVE.icon())
        self.plusButton.setIcon(FluentIcon.ADD.icon())
