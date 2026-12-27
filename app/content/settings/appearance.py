from PySide6.QtCore import QSignalBlocker
from PySide6.QtWidgets import QFileDialog
from qfluentwidgets import FluentIcon as FIF, SwitchSettingCard
from app.common.icon import UiIcon
from app.common.notice import NoticeEvent
from app.components.notice_bar import show_notice
from app.content.settings_state import reset_reason
from app.card.comboboxsettingcard2 import (
    ComboBoxSettingCard2,
    ComboBoxSettingCardHoliday,
    ComboBoxSettingCardLanguage,
    ComboBoxSettingCardTheme,
)
from app.card.switchsettingcard1 import SwitchSettingCard1
from app.card.pushsettingcard1 import DualPushSettingCard
from app.card.fontsettingcard import FontSettingCard
from app.pages.common import elide_label
from module.config import cfg
from module.localization import tr
from module.localization.languages import AUTO_LANGUAGE, available_languages
from module.overview.cards import background_path
from module.settings_registry import find_setting


class DesktopShortcutCard(SwitchSettingCard):
    """只有明确保存为 true 才允许修改桌面，写入失败时还原开关。"""

    def __init__(self, icon, title, content, key, parent):
        super().__init__(icon, title, content, parent=parent)
        self.key = key
        self.switchButton.setOffText(tr('关'))
        self.switchButton.setOnText(tr('开'))
        self.setConfigValue(cfg.get_value(key, False))
        self.checkedChanged.connect(self._save)

    def setConfigValue(self, value):
        with QSignalBlocker(self.switchButton):
            self.setValue(value is True)

    def setValue(self, checked):
        self.switchButton.setChecked(checked)

    def _save(self, checked):
        error = reset_reason(find_setting(self.key))
        if not error:
            try:
                cfg.set_value(self.key, checked)
                return
            except OSError as exc:
                error = tr("无法保存设置：{error}").format(error=exc)
        self.setConfigValue(cfg.get_value(self.key, False))
        show_notice(NoticeEvent.FAILED.level, error, title=self.titleLabel.text(), parent=self.window())


def build(host):
    def choose_background():
        path, _ = QFileDialog.getOpenFileName(host.card_parent, tr('选择图片'), '', 'Images (*.png *.jpg *.jpeg *.webp *.bmp)')
        if path:
            set_background(path)

    def set_background(path):
        cfg.set_value('banner_path', path)
        host.overviewBackgroundCard.setContent(path or tr('星轨背景'))

    host.overviewBackgroundCard = DualPushSettingCard(
        tr('选择图片'), tr('恢复默认'), FIF.PHOTO, tr('问候区背景图'),
        background_path(cfg) or tr('星轨背景'),
        parent=host.card_parent,
    )
    host.overviewMascotCard = SwitchSettingCard1(
        UiIcon.PERSON, tr('显示 Q 版小人'), None, 'overview_show_mascot',
        parent=host.card_parent,
    )
    host.themeCard = ComboBoxSettingCardTheme(host.window)
    host.themeCard.setParent(host.card_parent)
    host.holidayThemeCard = ComboBoxSettingCardHoliday(host.window, parent=host.card_parent)
    host.desktopShortcutIconCard = DesktopShortcutCard(
        UiIcon.DESKTOP, tr('同步桌面快捷方式图标'), tr('查找已有快捷方式，图标跟随角色和节日外观'),
        'desktop_shortcut_icon', host.card_parent,
    )
    host.desktopShortcutNameCard = DesktopShortcutCard(
        FIF.TAG, tr('同步桌面快捷方式名称'), tr('查找已有快捷方式，按角色切换中文名称'),
        'desktop_shortcut_name', host.card_parent,
    )
    host.uiFontCard = FontSettingCard(
        "ui_font", FIF.FONT, tr('界面字体'),
        tr('选择界面显示使用的字体，重启后生效'),
        parent=host.card_parent,
    )
    host.codeFontCard = FontSettingCard(
        "code_font", FIF.CODE, tr('代码字体'),
        tr('用于日志、帮助代码块和运行提示，重启后生效'),
        parent=host.card_parent,
    )
    host.closeWindowActionCard = ComboBoxSettingCard2(
        "close_window_action",
        FIF.CLOSE,
        tr('关闭窗口时'),
        tr('选择关闭窗口时的默认行为，也可以在关闭时由对话框询问'),
        texts={tr('询问'): 'ask', tr('最小化到托盘'): 'minimize', tr('关闭程序'): 'close'},
        parent=host.card_parent,
    )
    host.windowMemoryCard = ComboBoxSettingCard2(
        "window_memory",
        FIF.LAYOUT,
        tr('窗口记忆'),
        tr('选择启动时恢复的窗口状态'),
        texts={tr('记忆窗口大小'): 'size', tr('记忆窗口位置'): 'position', tr('记忆窗口大小和位置'): 'size_and_position', tr('都不记忆'): 'none'},
        parent=host.card_parent,
    )
    host.languageCard = ComboBoxSettingCardLanguage(
        "ui_language",
        FIF.LANGUAGE,
        find_setting('ui_language').title,
        '切换后即时生效 / 切換後即時生效 / 切り替え後すぐ適用 / 변경 즉시 적용 / Takes effect immediately',
        texts={tr('自动'): AUTO_LANGUAGE, **available_languages()},
        parent=host.card_parent,
    )
    elide_label(host.languageCard.titleLabel)
    host.overviewBackgroundCard.leftClicked.connect(choose_background)
    host.overviewBackgroundCard.rightClicked.connect(lambda: set_background(''))
    return host.finish("appearance")
