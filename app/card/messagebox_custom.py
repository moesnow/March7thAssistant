from PySide6.QtCore import QEasingCurve, QEvent, Qt, QThread, QUrl, QSize, QVariantAnimation, Signal, Slot
from PySide6.QtWidgets import QLabel, QHBoxLayout, QVBoxLayout, QToolButton, QCompleter, QSizePolicy, QWidget
from PySide6.QtGui import QPixmap, QDesktopServices, QFont
from qfluentwidgets import (MessageBox, LineEdit, ComboBox, EditableComboBox, DateTimeEdit,
                            BodyLabel, FluentStyleSheet, TextEdit, Slider, FluentIcon, qconfig, StrongBodyLabel,
                            isDarkTheme, PrimaryPushSettingCard, InfoBar, InfoBarPosition, PushButton, CheckBox, SimpleCardWidget,
                            TextBrowser, setCustomStyleSheet)
from app.components.ascii_spin_box import AsciiSpinBox
from app.common.accent import accent_html
from app.common.mascot import Mascot
from app.components.mascot_dialog import add_mascot
from app.components.update_banner import UpdateBanner
from app.overview.style import primary_button_qss
from app.pages.common import is_evernight
from qfluentwidgets import FluentIcon as FIF
from typing import Optional
from app.common.scroll_dialog import (SplitFadeDialogMixin, available_host_size,
                                      build_scroll_area)
from module.config import cfg
from module.search.setting_text import technique_labels
from module.localization import tr, get_raw_instance_names, get_instance_names, instance_display_to_raw
import datetime
import json
import time
import base64
import html
import markdown
from module.update.changelog import VersionNote, changelog_url, clean_release_body
from module.update.version_check import VersionCheckError, normalize_custom_update_source, test_custom_update_source


def _cleanup_infobars(widget):
    """Safely hide/close/delete any InfoBar children of `widget`.

    This helps avoid QPainter warnings when a parent widget is closing
    while an InfoBar is still animating/painting.
    """
    try:
        for bar in widget.findChildren(InfoBar):
            try:
                bar.hide()
            except Exception:
                pass
            try:
                bar.close()
            except Exception:
                pass
            try:
                bar.deleteLater()
            except Exception:
                pass
    except Exception:
        pass


def setup_completer(combo_box, items):
    """
    为 EditableComboBox 设置自动补全器
    :param combo_box: EditableComboBox 实例
    :param items: 选项列表
    """
    completer = QCompleter(items)
    completer.setCaseSensitivity(Qt.CaseInsensitive)  # 设置大小写不敏感
    completer.setFilterMode(Qt.MatchContains)  # 设置匹配模式为包含（支持部分匹配）
    combo_box.setCompleter(completer)


class SliderWithSpinBox(QHBoxLayout):
    def __init__(self, min_value: int, max_value: int, step: int = 1, parent=None):
        super().__init__()

        font = QFont()
        font.setPointSize(11)

        # 创建滑块
        self.slider = Slider(Qt.Horizontal, parent)
        self.slider.setRange(min_value, max_value)
        self.slider.setSingleStep(step)
        self.slider.setMinimumWidth(268)  # 与 RangeSettingCard1 保持一致

        # 创建数字显示
        self.valueLabel = QLabel(parent)
        self.valueLabel.setFont(font)
        self.valueLabel.setNum(min_value)
        self.valueLabel.setObjectName('valueLabel')

        # 创建加减按钮
        self.minusButton = QToolButton(parent)
        self.plusButton = QToolButton(parent)

        # 设置按钮样式
        self.updateButtonStyle()

        self.minusButton.setFixedSize(28, 28)
        self.plusButton.setFixedSize(28, 28)
        self.minusButton.setIconSize(QSize(12, 12))
        self.plusButton.setIconSize(QSize(12, 12))

        # 布局
        self.addStretch(1)
        self.addWidget(self.valueLabel)
        self.addSpacing(10)
        self.addWidget(self.minusButton)
        self.addSpacing(4)
        self.addWidget(self.slider)
        self.addSpacing(4)
        self.addWidget(self.plusButton)
        self.addSpacing(16)

        # 监听主题变化
        qconfig.themeChanged.connect(self.updateButtonStyle)

        # 连接信号
        self.slider.valueChanged.connect(self.__onValueChanged)
        self.minusButton.clicked.connect(self.decreaseValue)
        self.plusButton.clicked.connect(self.increaseValue)

    def __onValueChanged(self, value: int):
        self.valueLabel.setNum(value)
        self.valueLabel.adjustSize()

    def setValue(self, value: int):
        self.slider.setValue(value)
        self.valueLabel.setNum(value)
        self.valueLabel.adjustSize()

    def value(self) -> int:
        return self.slider.value()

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


class MessageBoxImage(MessageBox):
    def __init__(self, title: str, content: str, image: Optional[str | QPixmap], parent=None):
        super().__init__(title, content, parent)
        if image is not None:
            self.imageLabel = QLabel(parent)
            if isinstance(image, QPixmap):
                self.imageLabel.setPixmap(image)
            elif isinstance(image, str):
                self.imageLabel.setPixmap(QPixmap(image))
            else:
                raise ValueError("Unsupported image type.")
            self.imageLabel.setScaledContents(True)

            imageIndex = self.vBoxLayout.indexOf(self.textLayout) + 1
            self.vBoxLayout.insertWidget(imageIndex, self.imageLabel, 0, Qt.AlignmentFlag.AlignCenter)


class MessageBoxSupport(MessageBoxImage):
    def __init__(self, title: str, content: str, image: str, parent=None):
        super().__init__(title, content, image, parent)

        self.yesButton.setText(tr('下次一定'))
        self.cancelButton.setHidden(True)
        self._supportPixmap = QPixmap(self.imageLabel.pixmap())
        self.imageLabel.setScaledContents(False)
        # 先排好完整的文字和小人，图片只使用剩余高度，避免触发文字滚动。
        self.vBoxLayout.removeWidget(self.imageLabel)
        add_mascot(self, Mascot.LATER, style_button=not is_evernight())
        self._supportHeader = self.vBoxLayout.itemAt(0).layout()
        self.vBoxLayout.insertWidget(1, self.imageLabel, 0, Qt.AlignmentFlag.AlignCenter)
        self.vBoxLayout.setSizeConstraint(QVBoxLayout.SizeConstraint.SetNoConstraint)
        self._hBoxLayout.setContentsMargins(24, 24, 24, 24)
        self._fitSupportImage()
        if parent is not None:
            parent.installEventFilter(self)

    def _fitSupportImage(self):
        margins = self._hBoxLayout.contentsMargins()
        frame = self.widget.contentsMargins()
        source_size = self._supportPixmap.deviceIndependentSize().toSize()
        width = min(self.width() - margins.left() - margins.right(),
                    max(self.buttonGroup.minimumWidth(), self._supportHeader.sizeHint().width(),
                        source_size.width()) + frame.left() + frame.right())
        inner_width = max(1, width - frame.left() - frame.right())
        header_height = self._supportHeader.heightForWidth(inner_width)
        if header_height < 0:
            header_height = self._supportHeader.sizeHint().height()
        chrome = header_height + self.buttonGroup.height() + frame.top() + frame.bottom()
        image_height = max(1, min(source_size.height(),
                                  self.height() - margins.top() - margins.bottom() - chrome))
        image_size = source_size.scaled(QSize(inner_width, image_height), Qt.AspectRatioMode.KeepAspectRatio)
        ratio = self.devicePixelRatioF()
        pixmap = self._supportPixmap.scaled(image_size * ratio, Qt.AspectRatioMode.KeepAspectRatio,
                                           Qt.TransformationMode.SmoothTransformation)
        pixmap.setDevicePixelRatio(ratio)
        self.imageLabel.setPixmap(pixmap)
        self.imageLabel.setFixedSize(image_size)
        self.widget.setFixedSize(width, chrome + image_size.height())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, '_supportHeader'):
            self._fitSupportImage()

    def showEvent(self, event):
        if self.parentWidget() is not None:
            self.resize(self.parentWidget().size())
        self._fitSupportImage()
        super().showEvent(event)

    def eventFilter(self, obj, event):
        if obj is self.parentWidget() and event.type() == QEvent.Type.Resize:
            self.resize(event.size())
        return super().eventFilter(obj, event)


class MessageBoxAnnouncement(MessageBoxImage):
    def __init__(self, title: str, content: str, image: Optional[str | QPixmap], parent=None):
        super().__init__(title, content, image, parent)

        self.yesButton.setText(tr('收到'))
        self.cancelButton.setHidden(True)
        self.setContentCopyable(True)


class MessageBoxHtml(MessageBox):
    def __init__(self, title: str, content: str, parent=None):
        content = accent_html(content)
        super().__init__(title, content, parent)

        self.buttonLayout.removeWidget(self.yesButton)
        self.buttonLayout.removeWidget(self.cancelButton)
        self.textLayout.removeWidget(self.contentLabel)
        self.contentLabel.clear()

        self.contentLabel = BodyLabel(content, parent)
        self.contentLabel.setObjectName("contentLabel")
        self.contentLabel.setOpenExternalLinks(True)
        self.contentLabel.linkActivated.connect(self.open_url)
        self.contentLabel.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        FluentStyleSheet.DIALOG.apply(self.contentLabel)

        self.buttonLayout.addWidget(self.cancelButton, 1, Qt.AlignmentFlag.AlignVCenter)
        self.buttonLayout.addWidget(self.yesButton, 1, Qt.AlignmentFlag.AlignVCenter)
        self.textLayout.addWidget(self.contentLabel, 0, Qt.AlignmentFlag.AlignTop)

    def open_url(self, url):
        QDesktopServices.openUrl(QUrl(url))


def style_card_button(card):
    """设置卡上的主按钮换成和其他页面一致的深粉。"""
    light, dark = primary_button_qss(is_evernight())
    disabled = ("QPushButton:disabled { background-color: rgba(255, 255, 255, 0.16); border: none; color: rgba(255, 255, 255, 0.43); }"
                if isDarkTheme() else
                "QPushButton:disabled { background-color: rgb(205, 205, 205); border: none; color: rgba(255, 255, 255, 0.9); }")
    card.button.setStyleSheet(
        "QPushButton { border-radius: 5px; padding: 5px 18px; font: 14px 'Segoe UI', 'Microsoft YaHei', 'PingFang SC'; }"
        + (dark if isDarkTheme() else light).replace("PrimaryPushButton", "QPushButton") + disabled)


def style_plain(button):
    """主操作在卡片上时，底部的主按钮用普通样式。"""
    setCustomStyleSheet(
        button,
        "PrimaryPushButton { background: rgba(255, 255, 255, 0.7); border: 1px solid rgba(0, 0, 0, 0.073); color: black; }"
        "PrimaryPushButton:hover { background: rgba(249, 249, 249, 0.5); }"
        "PrimaryPushButton:pressed { background: rgba(249, 249, 249, 0.3); color: rgba(0, 0, 0, 0.63); }",
        "PrimaryPushButton { background: rgba(255, 255, 255, 0.06); border: 1px solid rgba(255, 255, 255, 0.053); color: white; }"
        "PrimaryPushButton:hover { background: rgba(255, 255, 255, 0.084); }"
        "PrimaryPushButton:pressed { background: rgba(255, 255, 255, 0.033); color: rgba(255, 255, 255, 0.786); }")


class MessageBoxHtmlUpdate(SplitFadeDialogMixin, MessageBox):
    historyCancelled = Signal()

    def __init__(self, title: str, content: str, parent=None):
        content = accent_html(content)
        super().__init__(title, content, parent)

        self.buttonLayout.removeWidget(self.yesButton)
        self.buttonLayout.removeWidget(self.cancelButton)
        self.textLayout.removeWidget(self.contentLabel)
        self.contentLabel.clear()
        self._scroll = None
        host_width, host_height = available_host_size(parent)
        self.textLayout.removeWidget(self.titleLabel)
        self.titleLabel.hide()
        self.banner = UpdateBanner(title, self.widget, height=92 if host_height < 720 else 116)
        self.vBoxLayout.insertWidget(0, self.banner)
        self.notesLabel = StrongBodyLabel(tr('更新日志 |･ω･)'), self.widget)
        self.textLayout.addWidget(self.notesLabel)
        self.textLayout.setContentsMargins(24, 16, 24, 20)
        self.textLayout.setSpacing(10)

        self.contentLabel = BodyLabel(content, parent)
        self.contentLabel.setObjectName("contentLabel")
        self.contentLabel.setOpenExternalLinks(True)
        self.contentLabel.linkActivated.connect(self.open_url)
        self.contentLabel.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.contentLabel.setMinimumWidth(500)
        self.contentLabel.setWordWrap(True)
        FluentStyleSheet.DIALOG.apply(self.contentLabel)

        self.buttonLayout.addWidget(self.cancelButton, 1, Qt.AlignmentFlag.AlignVCenter)
        self.buttonLayout.addWidget(self.yesButton, 1, Qt.AlignmentFlag.AlignVCenter)

        self.githubUpdateCard = PrimaryPushSettingCard(
            tr('立即更新'),
            FIF.GITHUB,
            tr('开源渠道'),
            tr("直接从 GitHub 下载并更新")
        )

        self.mirrorchyanUpdateCard = PrimaryPushSettingCard(
            tr('立即更新'),
            FIF.CLOUD,
            tr('Mirror酱 服务 ⚡'),
            tr("Mirror酱 用户可以通过 CDK 高速更新（支持任意版本间增量更新）")
        )
        for card in (self.githubUpdateCard, self.mirrorchyanUpdateCard):
            style_card_button(card)
        style_plain(self.yesButton)

        # 仅更新日志放进限高滚动区：日志再长也只在内部滚动，
        # 两张更新卡片固定在滚动区之外，始终可见可点。
        # 弹窗必须装进父窗口（遮罩尺寸跟随父窗口而非屏幕），细节见 app.common.scroll_dialog。
        content_container = QWidget(self)
        content_layout = QVBoxLayout(content_container)
        content_layout.setContentsMargins(0, 0, 0, 0)
        content_layout.addWidget(self.contentLabel)
        self._history_closed = False
        self._history_sections = ()
        self._history_limit = 10
        self.historyStatusLabel = BodyLabel("", content_container)
        self.historyStatusLabel.setWordWrap(True)
        self.historyStatusLabel.hide()
        self.moreHistoryButton = PushButton(tr("显示更早的更新记录"), content_container)
        self.moreHistoryButton.hide()
        self.moreHistoryButton.clicked.connect(self._showMoreHistory)
        self.fullHistoryLabel = BodyLabel("", content_container)
        self.fullHistoryLabel.setOpenExternalLinks(True)
        self.fullHistoryLabel.hide()
        content_layout.insertWidget(0, self.historyStatusLabel)
        content_layout.addWidget(self.moreHistoryButton)
        content_layout.addWidget(self.fullHistoryLabel)
        content_layout.addStretch(1)

        # 卡片先进布局并强制布局计算：PrimaryPushSettingCard 的 sizeHint 偏小
        # （约 34px，实际 70px），必须取布局后的真实高度才能算准非滚动部分。
        self.textLayout.addWidget(self.githubUpdateCard, 0, Qt.AlignmentFlag.AlignTop)
        self.textLayout.addWidget(self.mirrorchyanUpdateCard, 0, Qt.AlignmentFlag.AlignTop)
        self.textLayout.activate()

        # 非滚动部分的高度：横幅 + 布局边距 + 小标题 + 两张更新卡片 + 按钮区 + 间距 + 余量
        chrome = (self.banner.height()
                  + self.textLayout.contentsMargins().top()
                  + self.textLayout.contentsMargins().bottom()
                  + self.notesLabel.sizeHint().height()
                  + self.githubUpdateCard.height()
                  + self.mirrorchyanUpdateCard.height()
                  + self.buttonGroup.height()
                  + self.textLayout.spacing() * 4
                  + 24)
        self._scroll = build_scroll_area(content_container, host_width, host_height, chrome)
        self.textLayout.insertWidget(1, self._scroll)
        self._scroll_max_height = self._scroll.maximumHeight()
        self._history_settled = False
        self._heightAnimation = QVariantAnimation(self)
        self._heightAnimation.setDuration(180)
        self._heightAnimation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._heightAnimation.valueChanged.connect(lambda value: self._scroll.setFixedHeight(int(value)))

    def prepareHistory(self, current: str, target: str, latest_note: str):
        self._history_target = target
        self.banner.setVersions(current, target)
        self._history_sections = (VersionNote(target, clean_release_body(latest_note)),)
        self.historyStatusLabel.setText(tr("正在加载历史更新记录……"))
        self.historyStatusLabel.show()
        self.fullHistoryLabel.setText(accent_html(
            '<style>a {color: #f18cb9; font-weight: bold;}</style>'
            '<a href="' + html.escape(changelog_url(target), quote=True) + '">'
            + html.escape(tr("查看完整更新日志")) + '</a>'))
        self.fullHistoryLabel.show()
        # 加载期间按上限预留高度，补充历史记录时不移动更新卡片和底部按钮；
        # 加载结束（成功或失败）后再按实际内容收紧，短日志不留大片空白。
        self._scroll.setFixedHeight(self._scroll_max_height)
        self._renderHistory()

    @Slot(object)
    def setHistory(self, result):
        if self._history_closed or not result.sections:
            return
        if result.sections[0].version != getattr(self, "_history_target", None):
            return
        self._history_sections = result.sections
        if result.partial:
            text = tr("以下为已收录的更新记录，部分历史版本可能未收录")
        elif len(result.sections) > 1:
            text = tr("已加载 {count} 份版本更新记录").format(count=len(result.sections))
        else:
            text = ""
        self.historyStatusLabel.setText(text)
        self.historyStatusLabel.setVisible(bool(text))
        self._history_settled = True
        self._renderHistory()

    @Slot(str)
    def setHistoryError(self, message):
        if not self._history_closed:
            self.historyStatusLabel.setText(message)
            self.historyStatusLabel.show()
            self._history_settled = True
            self._fitHistoryHeight()

    def _showMoreHistory(self):
        self._history_limit += 10
        self._renderHistory()

    def _renderHistory(self):
        scroll_position = self._scroll.verticalScrollBar().value()
        body = "\n\n".join(
            f"### {section.version}\n\n{section.markdown}"
            for section in self._history_sections[:self._history_limit]
        )
        self.contentLabel.setText(accent_html(
            '<style>a {color: #f18cb9; font-weight: bold;}</style>' + markdown.markdown(body)))
        remaining = len(self._history_sections) - self._history_limit
        if remaining > 0:
            self.moreHistoryButton.setText(tr("继续显示更早的更新记录（还有 {count} 份）").format(count=remaining))
        self.moreHistoryButton.setVisible(remaining > 0)
        self.contentLabel.updateGeometry()
        self._scroll.widget().layout().activate()
        self._scroll.verticalScrollBar().setValue(scroll_position)
        if self._history_settled:
            self._fitHistoryHeight()

    def _fitHistoryHeight(self):
        """历史记录加载结束后，滚动区按内容定高（不超过上限）；收紧时用短动画过渡。"""
        if not self.isVisible():
            return  # 还没显示时宽度不准，留到 showEvent 再算
        container = self._scroll.widget()
        layout = container.layout()
        layout.activate()
        width = self._scroll.viewport().width()
        content = (layout.totalHeightForWidth(width) if layout.hasHeightForWidth()
                   else layout.totalSizeHint().height())
        target = min(content, self._scroll_max_height)
        self._heightAnimation.stop()
        current = self._scroll.height()
        if target >= current:
            self._scroll.setFixedHeight(target)
            return
        self._heightAnimation.setStartValue(current)
        self._heightAnimation.setEndValue(target)
        self._heightAnimation.start()

    def showEvent(self, e):
        super().showEvent(e)
        if self._history_settled:
            self._fitHistoryHeight()

    def done(self, code):
        self._history_closed = True
        self.historyCancelled.emit()
        super().done(code)

    def open_url(self, url):
        QDesktopServices.openUrl(QUrl(url))


class MessageBoxTutorial(MessageBox):
    """通知方式配置教程对话框"""

    def __init__(self, title: str, tutorial_html: str, parent=None):
        super().__init__(title, "", parent)

        self.textLayout.removeWidget(self.contentLabel)
        self.contentLabel.clear()

        self.yesButton.setText(tr('关闭'))
        self.cancelButton.setHidden(True)

        self.buttonGroup.setMinimumWidth(580)
        self.setMinimumWidth(620)

        # 教程样式
        tutorial_style = """
        <style>
        body {
            font-size: 14px;
            line-height: 1.6;
        }
        h3 {
            color: #f18cb9;
            margin-top: 8px;
            margin-bottom: 4px;
        }
        h4 {
            margin-top: 12px;
            margin-bottom: 4px;
            border-bottom: 1px solid #eee;
            padding-bottom: 4px;
        }
        a {
            color: #f18cb9;
            font-weight: bold;
        }
        code {
            background-color: rgba(128, 128, 128, 0.15);
            padding: 2px 6px;
            border-radius: 4px;
            font-family: Consolas, Monaco, monospace;
        }
        ol, ul {
            margin-left: 20px;
            margin-top: 4px;
            margin-bottom: 4px;
        }
        li {
            margin-bottom: 4px;
        }
        .tip {
            background-color: rgba(241, 140, 185, 0.1);
            border-left: 3px solid #f18cb9;
            padding: 8px 12px;
            margin: 8px 0;
            border-radius: 0 4px 4px 0;
        }
        .warning {
            background-color: rgba(255, 183, 77, 0.1);
            border-left: 3px solid #ffb74d;
            padding: 8px 12px;
            margin: 8px 0;
            border-radius: 0 4px 4px 0;
        }
        </style>
        """

        # 根据主题调整样式
        if isDarkTheme():
            tutorial_style = tutorial_style.replace("border-bottom: 1px solid #eee;", "border-bottom: 1px solid #444;")

        full_html = tutorial_style + tutorial_html

        # 创建 TextBrowser 显示教程
        self.tutorialBrowser = TextBrowser(self)
        self.tutorialBrowser.setText(accent_html(full_html))
        self.tutorialBrowser.setOpenExternalLinks(True)
        self.tutorialBrowser.anchorClicked.connect(self._open_url)
        self.tutorialBrowser.setMinimumHeight(400)
        self.tutorialBrowser.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

        # 自定义滚动条样式
        custom_scrollbar_qss = """
            QTextBrowser {
                background: transparent;
                border: none;
                selection-background-color: --ThemeColorPrimary;
            }
            QScrollBar:vertical {
                background: transparent;
                width: 10px;
                margin: 0px;
            }
            QScrollBar::handle:vertical {
                background: rgba(128, 128, 128, 150);
                border-radius: 4px;
                min-height: 30px;
                margin: 2px 1px 2px 1px;
            }
            QScrollBar::handle:vertical:hover {
                background: rgba(128, 128, 128, 200);
            }
            QScrollBar::add-line:vertical,
            QScrollBar::sub-line:vertical {
                height: 0px;
                background: transparent;
            }
        """
        setCustomStyleSheet(self.tutorialBrowser, custom_scrollbar_qss, custom_scrollbar_qss)

        self.textLayout.addWidget(self.tutorialBrowser, 1, Qt.AlignmentFlag.AlignTop)

    def _open_url(self, url):
        QDesktopServices.openUrl(url)


class MessageBoxUpdate(MessageBoxHtmlUpdate):
    def __init__(self, title: str, content: str, parent=None):
        super().__init__(title, content, parent)

        self.yesButton.setText(tr('手动下载'))
        self.cancelButton.setText(tr('好的'))


class MessageBoxDisclaimer(MessageBoxHtml):
    def __init__(self, title: str, content: str, parent=None):
        super().__init__(title, content, parent)

        self.yesButton.setText(tr('退出'))
        self.cancelButton.setText(tr('我已知晓'))
        self.setContentCopyable(True)
        self._opened_at: float | None = time.monotonic()
        self._min_confirm_seconds = 10

    def exec(self):
        """记录打开时间后再阻塞式显示。"""
        self._opened_at = time.monotonic()
        return super().exec()

    def _confirm_waited_long_enough(self) -> bool:
        return self._opened_at is not None and (time.monotonic() - self._opened_at) >= self._min_confirm_seconds

    def _show_fast_warning(self):
        InfoBar.error(
            title=base64.b64decode("6ZiF6K+75pe26Ze05aSq55+t5LqG77yM5aSa5YGc55WZ5LiA5Lya5ZCnKO+8vuKIgO+8vuKXjyk=").decode("utf-8"),
            content="",
            orient=Qt.Horizontal,
            isClosable=True,
            position=InfoBarPosition.TOP,
            duration=5000,
            parent=self
        )

    def accept(self):
        # if not self._confirm_waited_long_enough():
        #     self._show_fast_warning()
        #     return
        _cleanup_infobars(self)
        super().accept()

    def reject(self):
        if not self._confirm_waited_long_enough():
            self._show_fast_warning()
            self._opened_at = time.monotonic()
            return
        _cleanup_infobars(self)
        super().reject()


class MessageBoxEdit(MessageBox):
    def __init__(self, title: str, content: str, parent=None, *, password=False):
        super().__init__(title, "" if password else content, parent)

        self.textLayout.removeWidget(self.contentLabel)
        self.contentLabel.clear()

        self.yesButton.setText(tr('确认'))
        self.cancelButton.setText(tr('取消'))

        self.lineEdit = LineEdit(self)
        if password:
            self.lineEdit.setEchoMode(LineEdit.EchoMode.Password)
        self.lineEdit.setText(content)
        self.textLayout.addWidget(self.lineEdit, 0, Qt.AlignmentFlag.AlignTop)

        self.buttonGroup.setMinimumWidth(480)

    def getText(self):
        return self.lineEdit.text()


class _CustomSourceTestThread(QThread):
    testFinished = Signal(object)

    def __init__(self, url: str, parent=None):
        super().__init__(parent)
        self.url = url

    def run(self):
        result = test_custom_update_source(
            self.url,
            prerelease=bool(cfg.get_value("update_prerelease_enable")),
            full=bool(cfg.get_value("update_full_enable")),
        )
        self.testFinished.emit(result)


class MessageBoxCustomUpdateSource(MessageBox):
    def __init__(self, title: str, content: str, parent=None):
        super().__init__(title, "", parent)

        self.textLayout.removeWidget(self.contentLabel)
        self.contentLabel.clear()
        self.contentLabel.hide()

        self.yesButton.setText(tr('确认'))
        self.cancelButton.setText(tr('取消'))

        # qfluentwidgets.MessageBox.__init__ 会按空 content 对 widget 调用 setFixedSize，
        # 必须解除高度上限锁并设置合适的宽度范围，避免标题/提示/状态文本被纵向裁切。
        self.widget.setMinimumSize(520, 0)
        self.widget.setMaximumSize(560, 16777215)
        self.buttonGroup.setMinimumWidth(520)

        self.titleLabel.setMinimumHeight(max(30, self.titleLabel.fontMetrics().height() + 8))
        self.titleLabel.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)

        self.hintLabel = BodyLabel(
            tr("请填写支持 GitHub 加速代理的 URL 前缀（必须以 http:// 或 https:// 开头，例如 https://ghfast.top/、https://gh-proxy.com/）"),
            self,
        )
        self.hintLabel.setWordWrap(True)
        self.hintLabel.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        self.textLayout.addWidget(self.hintLabel)

        input_row = QHBoxLayout()
        self.lineEdit = LineEdit(self)
        self.lineEdit.setPlaceholderText("https://ghfast.top/")
        self.lineEdit.setText(content)
        self.testButton = PushButton(tr("测试连接"), self)
        self.testButton.clicked.connect(self._on_test_clicked)
        input_row.addWidget(self.lineEdit, 1)
        input_row.addWidget(self.testButton)
        self.textLayout.addLayout(input_row)

        self.statusLabel = BodyLabel("", self)
        self.statusLabel.setWordWrap(True)
        self.statusLabel.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        self.statusLabel.hide()
        self.textLayout.addWidget(self.statusLabel)

        self._test_thread = None
        self.destroyed.connect(self._cleanup_test_thread)
        self._adjust_dialog_size()

    def _adjust_dialog_size(self):
        margins = self.textLayout.contentsMargins()
        content_width = max(472, self.widget.minimumWidth() - margins.left() - margins.right())
        self.titleLabel.setMinimumHeight(max(30, self.titleLabel.fontMetrics().height() + 8))
        self.hintLabel.setMinimumHeight(
            max(self.hintLabel.heightForWidth(content_width), self.hintLabel.fontMetrics().height() + 4) + 4
        )
        if self.statusLabel.isVisible() and self.statusLabel.text():
            self.statusLabel.setMinimumHeight(
                max(self.statusLabel.heightForWidth(content_width), self.statusLabel.fontMetrics().height() + 4) + 4
            )
        else:
            self.statusLabel.setMinimumHeight(0)
        self.textLayout.activate()
        self.vBoxLayout.activate()
        self.widget.adjustSize()

    def showEvent(self, event):
        super().showEvent(event)
        self._adjust_dialog_size()

    def _cleanup_test_thread(self):
        thread = self._test_thread
        if thread is not None:
            if thread.isRunning():
                thread.wait(11000)
            thread.deleteLater()
            self._test_thread = None

    def _set_status(self, text: str, *, ok: bool | None = None):
        if not text:
            self.statusLabel.hide()
            self.statusLabel.setText("")
            self._adjust_dialog_size()
            return
        if ok is True:
            self.statusLabel.setStyleSheet("color: #107c10;")
        elif ok is False:
            self.statusLabel.setStyleSheet("color: #c42b1c;")
        else:
            self.statusLabel.setStyleSheet("")
        self.statusLabel.setText(text)
        self.statusLabel.show()
        self._adjust_dialog_size()

    def _on_test_clicked(self):
        raw = self.lineEdit.text().strip()
        if not raw:
            self._set_status(tr("请先输入自定义更新源地址"), ok=False)
            return
        try:
            normalized = normalize_custom_update_source(raw)
        except VersionCheckError as error:
            self._set_status(str(error), ok=False)
            return

        existing = self._test_thread
        if existing is not None:
            if existing.isRunning():
                return
            existing.deleteLater()
            self._test_thread = None

        self.testButton.setEnabled(False)
        self._set_status(tr("正在测试自定义更新源…"))
        thread = _CustomSourceTestThread(normalized, self)
        thread.testFinished.connect(self._on_test_finished)
        self._test_thread = thread
        thread.start()

    def _on_test_finished(self, result):
        self.testButton.setEnabled(True)
        self._set_status(result.message, ok=result.ok)

    def accept(self):
        try:
            normalized = normalize_custom_update_source(self.lineEdit.text())
        except VersionCheckError as error:
            self._set_status(str(error), ok=False)
            return
        self.lineEdit.setText(normalized)
        self._cleanup_test_thread()
        super().accept()

    def reject(self):
        self._cleanup_test_thread()
        super().reject()

    def getText(self):
        return self.lineEdit.text().strip()


class MessageBoxEditCode(MessageBox):
    def __init__(self, title: str, content: str, parent=None):
        super().__init__(title, content, parent)

        self.textLayout.removeWidget(self.contentLabel)
        self.contentLabel.clear()

        self.yesButton.setText(tr('确认'))
        self.cancelButton.setText(tr('取消'))

        # 操作按钮：获取最新兑换码 / 查看已使用 / 清空已使用
        buttonRow = QHBoxLayout()
        self.fetchButton = PushButton(tr('获取最新兑换码'), self)
        self.viewUsedButton = PushButton(tr('查看已使用兑换码'), self)
        self.clearUsedButton = PushButton(tr('清空已使用兑换码'), self)
        buttonRow.addWidget(self.fetchButton)
        buttonRow.addWidget(self.viewUsedButton)
        buttonRow.addWidget(self.clearUsedButton)
        buttonRow.addStretch(1)
        self.textLayout.addLayout(buttonRow)

        self.textEdit = TextEdit(self)
        self.textEdit.setFixedHeight(250)
        self.textEdit.setText(self.content)
        self.textLayout.addWidget(self.textEdit, 0, Qt.AlignmentFlag.AlignTop)

        self.buttonGroup.setMinimumWidth(480)

    def getText(self):
        return self.textEdit.toPlainText()

    def accept(self):
        _cleanup_infobars(self)
        super().accept()

    def reject(self):
        _cleanup_infobars(self)
        super().reject()


class MessageBoxDate(MessageBox):
    def __init__(self, title: str, content: datetime, parent=None):
        super().__init__(title, "", parent)

        self.textLayout.removeWidget(self.contentLabel)
        self.contentLabel.clear()

        self.yesButton.setText(tr('确认'))
        self.cancelButton.setText(tr('取消'))

        self.datePicker = DateTimeEdit(self)
        self.datePicker.setDateTime(content)
        self._default_datetime = content
        self._epoch_datetime = datetime.datetime.fromtimestamp(0)

        shortcutLayout = QHBoxLayout()
        self.resetButton = PushButton(tr("重置时间"), self)
        self.nowButton = PushButton(tr("设置为当前时间"), self)
        shortcutLayout.addWidget(self.resetButton)
        shortcutLayout.addWidget(self.nowButton)
        shortcutLayout.addStretch(1)

        self.textLayout.addWidget(self.datePicker, 0, Qt.AlignmentFlag.AlignTop)
        self.textLayout.addLayout(shortcutLayout)

        self.buttonGroup.setMinimumWidth(480)

        self.resetButton.clicked.connect(self.reset_default_time)
        self.nowButton.clicked.connect(self.set_current_time)

    def getDateTime(self):
        return self.datePicker.dateTime().toPython()

    def reset_default_time(self):
        # Reset to epoch start to match timestamp 0
        self.datePicker.setDateTime(self._epoch_datetime)

    def set_current_time(self):
        self.datePicker.setDateTime(datetime.datetime.now())


class MessageBoxInstance(MessageBox):
    def __init__(self, title: str, content: dict, parent=None):
        super().__init__(title, "", parent)

        self.textLayout.removeWidget(self.contentLabel)
        self.contentLabel.clear()

        self.yesButton.setText(tr('确认'))
        self.cancelButton.setText(tr('取消'))

        self.buttonGroup.setMinimumWidth(480)

        font = QFont()
        font.setPointSize(11)

        # Load localized instance names (keys are raw Chinese, values' descriptions are localized)
        self.template = get_instance_names()

        self.comboBox_dict = {}
        for type, names in self.template.items():
            horizontalLayout = QHBoxLayout()

            titleLabel = QLabel(type, parent)
            # titleLabel.setFont(font)
            # titleLabel.setMinimumWidth(100)
            horizontalLayout.addWidget(titleLabel)

            # comboBox = ComboBox()
            comboBox = EditableComboBox()

            has_default = False
            item_list = []
            for name, info in names.items():
                item_name = f"{name}（{info}）"
                comboBox.addItem(item_name)
                item_list.append(item_name)
                raw_type, raw_name = instance_display_to_raw(type, name)
                if content[instance_display_to_raw(type)] == raw_name:
                    comboBox.setCurrentText(item_name)
                    has_default = True
            if not has_default:
                comboBox.setText(type)
            # 设置自动补全
            setup_completer(comboBox, item_list)

            horizontalLayout.addWidget(comboBox)
            self.textLayout.addLayout(horizontalLayout)
            self.comboBox_dict[type] = comboBox

        self.titleLabelInfo = QLabel(tr("说明：清体力是根据选择的副本类型来判断，副本名称也会用于双倍活动"), parent)
        self.titleLabelInfo.setFont(font)
        self.textLayout.addWidget(self.titleLabelInfo, 0, Qt.AlignmentFlag.AlignTop)

    def validate_inputs(self):
        """验证所有输入是否匹配可选项"""
        for type, comboBox in self.comboBox_dict.items():
            input_text = comboBox.text()

            # 构建有效选项列表（包含完整的"名称（信息）"格式）
            valid_options = set()
            for name, info in self.template[type].items():
                valid_options.add(f"{name}（{info}）")
                # 也允许只输入名称部分（向后兼容）
                valid_options.add(name)

            # 检查输入是否匹配任一有效选项
            if input_text not in valid_options:
                InfoBar.error(
                    title=tr('输入错误'),
                    content=tr('"{type}"的输入"{input_text}"不在可选项中，请重新选择').format(type=type, input_text=input_text),
                    orient=Qt.Horizontal,
                    isClosable=True,
                    position=InfoBarPosition.TOP,
                    duration=3000,
                    parent=self
                )
                return False

        return True

    def accept(self):
        """重写accept方法以添加验证并在关闭前清理 InfoBar，避免 QPainter 冲突"""
        if self.validate_inputs():
            # 在对话框真正关闭前，清理任何还存在的 InfoBar
            _cleanup_infobars(self)
            super().accept()

    def reject(self):
        """在拒绝/取消时也清理 InfoBar，避免在销毁期间 InfoBar 仍在绘制。"""
        _cleanup_infobars(self)
        try:
            super().reject()
        except Exception:
            try:
                self.close()
            except Exception:
                pass


class MessageBoxInstanceChallengeCount(MessageBox):
    def __init__(self, title: str, content: dict, parent=None):
        super().__init__(title, "", parent)

        self.textLayout.removeWidget(self.contentLabel)
        self.contentLabel.clear()

        self.yesButton.setText(tr('确认'))
        self.cancelButton.setText(tr('取消'))

        self.buttonGroup.setMinimumWidth(300)

        font = QFont()
        font.setPointSize(11)

        self.template = {
            "拟造花萼（金）": 24,
            "拟造花萼（赤）": 24,
            "凝滞虚影": 8,
            "侵蚀隧洞": 6,
            "饰品提取": 6,
            "历战余响": 3
        }
        self.slider_dict = {}
        for type, count in self.template.items():
            horizontalLayout = QHBoxLayout()
            horizontalLayout.setContentsMargins(24, 8, 24, 8)  # 增加边距使布局更加美观

            # 创建标签
            titleLabel = QLabel(tr(type), parent)
            titleLabel.setFont(font)
            horizontalLayout.addWidget(titleLabel)

            # 创建滑块组件
            sliderLayout = SliderWithSpinBox(1, count, 1, self)
            sliderLayout.setValue(content[type])
            horizontalLayout.addLayout(sliderLayout)
            self.slider_dict[type] = sliderLayout

            self.textLayout.addLayout(horizontalLayout)


class MessageBoxNotifyTemplate(MessageBox):
    def __init__(self, title: str, content: dict, parent=None):
        super().__init__(title, "", parent)

        self.textLayout.removeWidget(self.contentLabel)
        self.contentLabel.clear()

        self.yesButton.setText(tr('确认'))
        self.cancelButton.setText(tr('取消'))

        self.buttonGroup.setMinimumWidth(480)

        font = QFont()
        font.setPointSize(9)
        self.textLayout.setSpacing(4)

        self.lineEdit_dict = {}
        for id, template in content.items():
            lineEdit = LineEdit(self)
            lineEdit.setText(template.replace("\n", r"\n"))
            lineEdit.setFont(font)

            lineEdit.setFixedHeight(22)
            self.buttonLayout.setContentsMargins(24, 10, 24, 10)
            self.textLayout.setContentsMargins(24, 24, 24, 6)
            self.textLayout.addWidget(lineEdit, 0, Qt.AlignmentFlag.AlignTop)

            self.lineEdit_dict[id] = lineEdit

        self.titleLabelInfo = QLabel(tr("说明：{ } 中的内容会在实际发送时被替换，\\n 代表换行"), parent)
        self.textLayout.addWidget(self.titleLabelInfo, 0, Qt.AlignmentFlag.AlignTop)


class MessageBoxTeam(MessageBox):
    def __init__(self, title: str, content: list, template: dict, parent=None):
        super().__init__(title, "", parent)

        self.textLayout.removeWidget(self.contentLabel)
        self.contentLabel.clear()

        self.yesButton.setText(tr('确认'))
        self.cancelButton.setText(tr('取消'))

        self.buttonGroup.setMinimumWidth(400)

        font = QFont()
        font.setPointSize(11)

        self.template = template

        self.tech_map = technique_labels()

        self.comboBox_list = []
        for i in range(1, 5):
            # 将 titleLabel 与两个下拉框放在同一行
            horizontalLayout = QHBoxLayout()

            titleLabel = QLabel(tr("{index}号位").format(index=i), parent)
            titleLabel.setFont(font)
            # titleLabel.setMinimumWidth(60)
            titleLabel.setAlignment(Qt.AlignmentFlag.AlignVCenter)
            horizontalLayout.addWidget(titleLabel)

            charComboBox = EditableComboBox()
            charComboBox.setMinimumWidth(130)
            charComboBox.addItems(self.template.values())
            charComboBox.setCurrentText(self.template[content[i - 1][0]])
            setup_completer(charComboBox, list(self.template.values()))
            horizontalLayout.addWidget(charComboBox)

            techComboBox = ComboBox()
            techComboBox.setMinimumWidth(130)
            techComboBox.addItems(self.tech_map.values())
            techComboBox.setCurrentText(self.tech_map[content[i - 1][1]])
            horizontalLayout.addWidget(techComboBox)

            self.textLayout.addLayout(horizontalLayout)

            self.comboBox_list.append((charComboBox, techComboBox))

        self.titleLabelInfo = QLabel(tr("每个队伍只允许一名角色配置为“秘技 / 开怪”"), parent)
        self.titleLabelInfo.setFont(font)
        self.textLayout.addWidget(self.titleLabelInfo, 0, Qt.AlignmentFlag.AlignTop)

    def validate_inputs(self):
        """验证所有输入是否匹配可选项"""
        valid_chars = set(self.template.values())
        valid_techs = set(self.tech_map.values())

        for i, (charComboBox, techComboBox) in enumerate(self.comboBox_list, 1):
            char_text = charComboBox.text()
            tech_text = techComboBox.currentText()

            if char_text not in valid_chars:
                InfoBar.error(
                    title=tr('输入错误'),
                    content=tr('第{i}号位角色"{char_text}"不在可选项中，请重新选择').format(i=i, char_text=char_text),
                    orient=Qt.Horizontal,
                    isClosable=True,
                    position=InfoBarPosition.TOP,
                    duration=3000,
                    parent=self
                )
                return False

            if tech_text not in valid_techs:
                InfoBar.error(
                    title=tr('输入错误'),
                    content=tr('第{i}号位秘技"{tech_text}"不在可选项中，请重新选择').format(i=i, tech_text=tech_text),
                    orient=Qt.Horizontal,
                    isClosable=True,
                    position=InfoBarPosition.TOP,
                    duration=3000,
                    parent=self
                )
                return False

        return True

    def accept(self):
        """重写accept方法以添加验证并在关闭前清理 InfoBar"""
        if self.validate_inputs():
            _cleanup_infobars(self)
            super().accept()

    def reject(self):
        _cleanup_infobars(self)
        try:
            super().reject()
        except Exception:
            try:
                self.close()
            except Exception:
                pass


class MessageBoxFriends(MessageBox):
    def __init__(self, title: str, content: list, template: dict, parent=None):
        super().__init__(title, "", parent)

        self.textLayout.removeWidget(self.contentLabel)
        self.contentLabel.clear()

        self.yesButton.setText(tr('确认'))
        self.cancelButton.setText(tr('取消'))

        self.buttonGroup.setMinimumWidth(400)

        font = QFont()
        font.setPointSize(12)

        self.template = template

        self.comboBox_list = []
        for i in range(1, 7):

            charComboBox = EditableComboBox()
            charComboBox.setMaximumWidth(150)
            charComboBox.addItems(self.template.values())
            charComboBox.setCurrentText(self.template[content[i - 1][0]])
            setup_completer(charComboBox, list(self.template.values()))

            nameLineEdit = LineEdit()
            nameLineEdit.setMaximumWidth(150)
            nameLineEdit.setText(content[i - 1][1])

            horizontalLayout = QHBoxLayout()
            horizontalLayout.addWidget(charComboBox)
            horizontalLayout.addWidget(nameLineEdit)
            self.textLayout.addLayout(horizontalLayout)

            self.comboBox_list.append((charComboBox, nameLineEdit))

        self.titleLabelInfo = QLabel(tr("说明：左侧选择角色后，在右侧对应的文本框中填写好友名称。\n例如好友名称为“持明上網”，填写“持明上”也可以匹配成功，\n若好友名称留空则只查找选择的角色。"), parent)
        self.textLayout.addWidget(self.titleLabelInfo, 0, Qt.AlignmentFlag.AlignTop)

    def validate_inputs(self):
        """验证所有输入是否匹配可选项"""
        valid_chars = set(self.template.values())

        for i, (charComboBox, nameLineEdit) in enumerate(self.comboBox_list, 1):
            char_text = charComboBox.text()

            if char_text not in valid_chars:
                InfoBar.error(
                    title=tr('输入错误'),
                    content=tr('第{i}个好友角色"{char_text}"不在可选项中，请重新选择').format(i=i, char_text=char_text),
                    orient=Qt.Horizontal,
                    isClosable=True,
                    position=InfoBarPosition.TOP,
                    duration=3000,
                    parent=self
                )
                return False

        return True

    def accept(self):
        """重写accept方法以添加验证并在关闭前清理 InfoBar"""
        if self.validate_inputs():
            _cleanup_infobars(self)
            super().accept()

    def reject(self):
        _cleanup_infobars(self)
        try:
            super().reject()
        except Exception:
            try:
                self.close()
            except Exception:
                pass


class MessageBoxPowerPlan(MessageBox):
    """体力计划配置对话框"""

    def __init__(self, title: str, content: list | None, parent=None, keep_plan: bool = False, *, continue_after_plan: bool = True):
        super().__init__(title, "", parent)

        self.textLayout.removeWidget(self.contentLabel)
        self.contentLabel.clear()

        self.yesButton.setText(tr('确认'))
        self.cancelButton.setText(tr('取消'))

        self.buttonGroup.setMinimumWidth(500)

        font = QFont()
        font.setPointSize(11)

        # Load localized instance names (keys are raw Chinese, values' descriptions are localized)
        self.template = get_instance_names()

        # 副本类型列表
        self.instance_types = list(self.template.keys())

        # 存储所有计划行的控件
        self.plan_rows = []

        # 添加说明
        self.titleLabelInfo = QLabel(tr("体力计划会在清体力前优先执行，未勾选保留时，完成后会自动从列表中删除"), parent)
        self.titleLabelInfo.setFont(font)
        self.textLayout.addWidget(self.titleLabelInfo, 0, Qt.AlignmentFlag.AlignTop)

        optionsLayout = QHBoxLayout()
        self.keepPlanCheckBox = CheckBox(tr("保留体力计划"), self)
        self.keepPlanCheckBox.setChecked(keep_plan)
        optionsLayout.addWidget(self.keepPlanCheckBox)

        self.continueAfterPlanCheckBox = CheckBox(tr("完成计划后继续清体力"), self)
        self.continueAfterPlanCheckBox.setChecked(bool(continue_after_plan))
        optionsLayout.addWidget(self.continueAfterPlanCheckBox)
        optionsLayout.addStretch(1)
        self.textLayout.addLayout(optionsLayout)

        # 计划列表容器
        self.planLayout = QVBoxLayout()
        self.textLayout.addLayout(self.planLayout)

        # 根据已有内容添加计划行
        for plan in content or ():
            if (isinstance(plan, (list, tuple)) and len(plan) == 3
                    and isinstance(plan[0], str) and isinstance(plan[1], str)
                    and tr(plan[1]) in self._valid_instance_names(tr(plan[0]))
                    and isinstance(plan[2], int) and not isinstance(plan[2], bool)
                    and 1 <= plan[2] <= 999):
                self.add_plan_row(tr(plan[0]), tr(plan[1]), int(plan[2]), loading=True)
            else:
                layout = QHBoxLayout()
                label = QLabel(str(plan), self)
                label.setTextFormat(Qt.TextFormat.PlainText)
                label.setWordWrap(True)
                layout.addWidget(label, 1)
                self._append_plan_row(layout, {"raw_plan": plan})

        # 添加按钮
        addButtonLayout = QHBoxLayout()
        self.addButton = PushButton(tr("添加计划"), self)
        self.addButton.clicked.connect(self.add_plan_row)
        addButtonLayout.addWidget(self.addButton)
        addButtonLayout.addStretch(1)
        self.textLayout.addLayout(addButtonLayout)

    def _update_plan_row_actions(self):
        """同步更新每一行操作按钮状态"""
        for index, row in enumerate(self.plan_rows):
            row["move_up_button"].setEnabled(index > 0)

    def _remove_plan_layout(self, row_layout):
        """从计划布局中移除指定行布局"""
        for index in range(self.planLayout.count()):
            item = self.planLayout.itemAt(index)
            if item and item.layout() is row_layout:
                self.planLayout.takeAt(index)
                return

    def _move_plan_row_up(self, row):
        """将指定计划上移一行"""
        try:
            current_index = self.plan_rows.index(row)
        except ValueError:
            return

        if current_index <= 0:
            return

        self._remove_plan_layout(row["layout"])
        self.plan_rows.insert(current_index - 1, self.plan_rows.pop(current_index))
        self.planLayout.insertLayout(current_index - 1, row["layout"])
        self._update_plan_row_actions()

    def add_plan_row(self, instance_type=None, instance_name=None, count=1, *, loading=False):
        """添加一行体力计划配置"""
        # 检查是否已达到最大数量限制
        if not loading and len(self.plan_rows) >= 8:
            InfoBar.warning(
                title=tr('无法添加'),
                content=tr('已达到最大计划数量'),
                orient=Qt.Horizontal,
                isClosable=True,
                position=InfoBarPosition.TOP,
                duration=3000,
                parent=self
            )
            return

        horizontalLayout = QHBoxLayout()

        # 副本类型下拉框
        typeComboBox = ComboBox()
        typeComboBox.setMinimumWidth(140)
        typeComboBox.addItems(self.instance_types)
        if instance_type and instance_type in self.instance_types:
            typeComboBox.setCurrentText(instance_type)
        else:
            typeComboBox.setCurrentIndex(0)

        # 副本名称下拉框
        nameComboBox = EditableComboBox()
        nameComboBox.setMinimumWidth(320)

        # 次数输入框
        countSpinBox = AsciiSpinBox()
        countSpinBox.setMinimum(1)
        countSpinBox.setMaximum(999)
        countSpinBox.setValue(count if count else 1)
        countSpinBox.setMinimumWidth(120)

        # 更新副本名称选项的函数
        def update_instance_names(selected_type):
            nameComboBox.clear()
            if selected_type in self.template:
                item_list = []
                for name, info in self.template[selected_type].items():
                    item_name = f"{name}（{info}）"
                    nameComboBox.addItem(item_name)
                    item_list.append(item_name)
                setup_completer(nameComboBox, item_list)

        # 初始化副本名称
        current_type = typeComboBox.currentText()
        update_instance_names(current_type)
        if instance_name:
            # 如果instance_name已包含括号说明，直接使用；否则尝试匹配并格式化
            if "（" in instance_name and "）" in instance_name:
                nameComboBox.setCurrentText(instance_name)
            else:
                # 查找对应的说明并格式化
                if current_type in self.template and instance_name in self.template[current_type]:
                    formatted_name = f"{instance_name}（{self.template[current_type][instance_name]}）"
                    nameComboBox.setCurrentText(formatted_name)
                else:
                    print(f"Warning: Could not find description for instance name '{instance_name}' under type '{current_type}'")
                    nameComboBox.setText(instance_name)

        # 连接副本类型改变信号
        typeComboBox.currentTextChanged.connect(update_instance_names)

        horizontalLayout.addWidget(QLabel(tr("类型：")))
        horizontalLayout.addWidget(typeComboBox)
        horizontalLayout.addWidget(QLabel(tr("名称：")))
        horizontalLayout.addWidget(nameComboBox)
        horizontalLayout.addWidget(QLabel(tr("次数：")))
        horizontalLayout.addWidget(countSpinBox)
        self._append_plan_row(horizontalLayout, {
            "type_combo": typeComboBox, "name_combo": nameComboBox, "count_spin": countSpinBox,
        })

    def _append_plan_row(self, layout, row):
        delete_button = PushButton(tr("删除"), self)
        delete_button.setMaximumWidth(60)
        move_up_button = PushButton(tr("上移"), self)
        move_up_button.setMaximumWidth(60)

        def delete_row():
            self._remove_plan_layout(layout)
            for i in reversed(range(layout.count())):
                widget = layout.itemAt(i).widget()
                if widget:
                    widget.setParent(None)
                    widget.deleteLater()
            layout.deleteLater()
            self.plan_rows.remove(row)
            self._update_plan_row_actions()

        move_up_button.clicked.connect(lambda: self._move_plan_row_up(row))
        delete_button.clicked.connect(delete_row)
        layout.addWidget(move_up_button)
        layout.addWidget(delete_button)
        self.planLayout.addLayout(layout)
        row.update(layout=layout, move_up_button=move_up_button, delete_button=delete_button)
        self.plan_rows.append(row)
        self._update_plan_row_actions()

    def get_plans(self):
        """获取所有计划，并把显示文本还原为中文原始值"""
        plans = []
        for row in self.plan_rows:
            if "raw_plan" in row:
                plans.append(row["raw_plan"])
                continue
            typeCombo = row["type_combo"]
            nameCombo = row["name_combo"]
            countSpin = row["count_spin"]
            instance_type = typeCombo.currentText()
            instance_name = nameCombo.text()

            # 将显示的（可能已本地化）文本恢复为原始中文
            raw_type, raw_name = instance_display_to_raw(instance_type, instance_name)

            count = countSpin.value()
            if raw_type and raw_name and count > 0:
                plans.append([raw_type, raw_name, count])
        return plans

    def should_keep_plan(self):
        """返回是否应在执行后保留整份体力计划。"""
        return self.keepPlanCheckBox.isChecked()

    def should_continue_after_plan(self):
        return self.continueAfterPlanCheckBox.isChecked()

    def _valid_instance_names(self, instance_type):
        options = set()
        skip_name = tr("无")
        for name, info in self.template.get(instance_type, {}).items():
            if name != skip_name:
                options.update((name, f"{name}（{info}）"))
        return options

    def validate_inputs(self):
        """验证所有输入是否匹配可选项"""
        for i, row in enumerate(self.plan_rows, 1):
            if "raw_plan" in row:
                continue
            typeCombo = row["type_combo"]
            nameCombo = row["name_combo"]
            instance_type = typeCombo.currentText()
            input_text = nameCombo.text()

            if not instance_type or instance_type not in self.template:
                InfoBar.error(
                    title=tr('输入错误'),
                    content=tr('第{i}个计划的副本类型无效').format(i=i),
                    orient=Qt.Horizontal,
                    isClosable=True,
                    position=InfoBarPosition.TOP,
                    duration=3000,
                    parent=self
                )
                return False

            # 检查输入是否匹配任一有效选项
            if input_text not in self._valid_instance_names(instance_type):
                InfoBar.error(
                    title=tr('输入错误'),
                    content=tr('第{i}个计划的副本名称"{input_text}"不在可选项中，请重新选择').format(i=i, input_text=input_text),
                    orient=Qt.Horizontal,
                    isClosable=True,
                    position=InfoBarPosition.TOP,
                    duration=3000,
                    parent=self
                )
                return False

        return True

    def accept(self):
        """确认并保存"""
        if self.validate_inputs():
            _cleanup_infobars(self)
            super().accept()

    def reject(self):
        """取消"""
        _cleanup_infobars(self)
        try:
            super().reject()
        except Exception:
            try:
                self.close()
            except Exception:
                pass


class MessageBoxCloseWindow(MessageBox):
    """关闭窗口询问对话框"""

    def __init__(self, parent=None):
        super().__init__(
            tr('关闭确认'),
            tr('您希望如何处理程序?'),
            parent
        )

        # 修改按钮文本
        self.yesButton.setText(tr('最小化到托盘'))
        self.cancelButton.setText(tr('关闭程序'))

        # 添加记住选择的复选框
        self.rememberCheckBox = CheckBox(tr('记住我的选择,下次不再询问'), self)
        self.textLayout.addWidget(self.rememberCheckBox)

        # 存储用户的选择
        self.action = None  # 'minimize' 或 'close'
        add_mascot(self, Mascot.WAVE)

    def accept(self):
        """用户选择最小化到托盘"""
        self.action = 'minimize'
        if self.rememberCheckBox.isChecked():
            cfg.set_value('close_window_action', 'minimize')
        _cleanup_infobars(self)
        super().accept()

    def reject(self):
        """用户选择关闭程序"""
        self.action = 'close'
        if self.rememberCheckBox.isChecked():
            cfg.set_value('close_window_action', 'close')
        _cleanup_infobars(self)
        super().reject()


class MessageBoxInstanceTeam(MessageBox):
    """副本队伍映射配置对话框"""

    def __init__(self, title: str, default_team: int, teams: list[dict], parent=None):
        super().__init__(title, "", parent)
        self.default_team = default_team
        self.teams = teams or []

        self.instance_names = get_raw_instance_names()

        self.textLayout.removeWidget(self.contentLabel)
        self.contentLabel.clear()

        self.yesButton.setText(tr("确认"))
        self.cancelButton.setText(tr("取消"))

        self.buttonGroup.setMinimumWidth(600)

        self.defaultTeamSpinbox = None
        self.ruleLayout = None
        self.rule_widgets = []

        self._setup_layouts()
        self._setup_datas()
    
    def _setup_layouts(self):
        top_section = self._setup_top_section()
        table_section = self._setup_table_section()
        self.textLayout.addLayout(top_section)
        self.textLayout.addLayout(table_section)

    def _setup_datas(self):
        for team in self.teams:
            self._add_rule_row(team.get("instance_name"), team.get("team_number", self.default_team))

    def _setup_top_section(self):
        """设置全局区域 - 默认队伍"""
        self.defaultTeamSpinbox = AsciiSpinBox()
        self.defaultTeamSpinbox.setMinimum(1)
        self.defaultTeamSpinbox.setMaximum(12)
        self.defaultTeamSpinbox.setValue(self.default_team)
        self.defaultTeamSpinbox.setMinimumWidth(120)

        hLayout = QHBoxLayout()
        hLayout.addWidget(QLabel(tr("当没有匹配到任何规则时，默认出战队伍：")))
        hLayout.addStretch(1)
        hLayout.addWidget(self.defaultTeamSpinbox)

        # 应用布局
        cardContainer = SimpleCardWidget(self)
        vLayout = QVBoxLayout(cardContainer)
        vLayout.addLayout(hLayout)

        layoutWrapper = QVBoxLayout()
        layoutWrapper.addWidget(cardContainer)
        return layoutWrapper

    def _setup_table_section(self):
        """设置表格区域 - 规则列表"""

        # 规则列表容器
        self.ruleLayout = QVBoxLayout()

        # 添加按钮
        buttonLayout = QHBoxLayout()
        addButton = PushButton(tr("添加"), self)
        addButton.clicked.connect(self._add_rule_row)
        buttonLayout.addWidget(addButton, alignment=Qt.AlignmentFlag.AlignCenter)

        # 应用布局
        cardContainer = SimpleCardWidget(self)
        vLayout = QVBoxLayout(cardContainer)
        vLayout.addLayout(self.ruleLayout)
        vLayout.addLayout(buttonLayout)

        layoutWrapper = QVBoxLayout()
        layoutWrapper.addWidget(cardContainer)
        return layoutWrapper

    def _add_rule_row(self, instance_name=None, team_number=None):
        """添加一行副本队伍规则配置"""
        horizontalLayout = QHBoxLayout()

        # 副本名称下拉框
        nameComboBox = EditableComboBox()
        nameComboBox.setMinimumWidth(280)

        # 加载所有副本名称选项
        for itype, names_dict in self.instance_names.items():
            for iname in names_dict:
                if iname == "无":
                    continue
                display_type = tr(itype)
                display_name = tr(iname)
                if not display_type.endswith(("）", "」")):
                    display_type = display_type + " "
                if not display_name.startswith(("（", "「")):
                    display_name = " " + display_name
                nameComboBox.addItem(f"{display_type}-{display_name}", userData=iname)

        if instance_name:
            index = nameComboBox.findData(instance_name)
            if index >= 0:
                nameComboBox.setCurrentIndex(index)

        setup_completer(nameComboBox, [item.text for item in nameComboBox.items])

        # 队伍编号选择框
        teamSpinBox = AsciiSpinBox()
        teamSpinBox.setMinimum(1)
        teamSpinBox.setMaximum(12)
        teamSpinBox.setValue(team_number or 3)
        teamSpinBox.setMinimumWidth(120)

        # 删除按钮
        deleteButton = PushButton(tr("删除"), self)
        deleteButton.setMaximumWidth(60)

        def delete_row():
            horizontalLayout.setParent(None)
            for i in reversed(range(horizontalLayout.count())):
                widget = horizontalLayout.itemAt(i).widget()
                if widget:
                    widget.setParent(None)
                    widget.deleteLater()
            if (nameComboBox, teamSpinBox, deleteButton) in self.rule_widgets:
                self.rule_widgets.remove((nameComboBox, teamSpinBox, deleteButton))

        deleteButton.clicked.connect(delete_row)

        # 应用布局
        horizontalLayout.addWidget(QLabel(tr("名称：")))
        horizontalLayout.addWidget(nameComboBox)
        horizontalLayout.addWidget(QLabel(tr("队伍：")))
        horizontalLayout.addWidget(teamSpinBox)
        horizontalLayout.addWidget(deleteButton)

        self.ruleLayout.addLayout(horizontalLayout)
        self.rule_widgets.append((nameComboBox, teamSpinBox, deleteButton))

    def get_rules(self):
        """获取所有规则配置"""
        teams = []
        for nameCombo, teamSpin, _ in self.rule_widgets:
            instance_name = nameCombo.currentData()
            team_number = teamSpin.value()

            if instance_name and team_number > 0:
                teams.append({"instance_name": instance_name, "team_number": team_number})

        return teams

    def get_default_team(self):
        """获取默认队伍编号"""
        if self.defaultTeamSpinbox:
            return self.defaultTeamSpinbox.value()
        return 3

    def accept(self):
        """确认并保存"""
        _cleanup_infobars(self)
        super().accept()

    def reject(self):
        """取消"""
        _cleanup_infobars(self)
        try:
            super().reject()
        except Exception:
            try:
                self.close()
            except Exception:
                pass
