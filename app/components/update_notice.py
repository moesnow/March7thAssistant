"""更新页、下载窗口和浮动提示复用同一组警告与错误图形。"""
from qfluentwidgets import FluentIconBase

from app.common.notice import NoticeLevel
from app.common.run_result import LEVEL_BADGES
from app.components.notice_bar import show_notice
from app.pages.common import NoticeStrip
from app.pages.style import glyph, status_line


class _UpdateAlert(FluentIconBase):
    def __init__(self, level: NoticeLevel, color=None):
        self.tone, self.mark = LEVEL_BADGES[level]
        self.color = color

    def render(self, painter, rect, **kwargs):
        glyph(painter, self.mark, rect, self.color or status_line(self.tone))


class UpdateNoticeStrip(NoticeStrip):
    ICONS = {
        **NoticeStrip.ICONS,
        "warning": _UpdateAlert(NoticeLevel.WARNING),
        "error": _UpdateAlert(NoticeLevel.ERROR),
    }

    @classmethod
    def tooltip_icon(cls, level: NoticeLevel, text_color):
        # 后台提示使用强调色底板，警告图形跟随标题文字，保证对比度。
        if level == NoticeLevel.WARNING:
            return _UpdateAlert(level, text_color)
        return cls.ICONS[level.value]


def show_update_notice(level: NoticeLevel, text: str, **kwargs):
    bar = show_notice(level, text, **kwargs)
    if bar is not None and level in (NoticeLevel.WARNING, NoticeLevel.ERROR):
        # 保留 Fluent 自身的级别、底色和关闭计时，只替换图标控件绘制的内容。
        bar.iconWidget.icon = UpdateNoticeStrip.ICONS[level.value]
        bar.iconWidget.update()
    return bar
