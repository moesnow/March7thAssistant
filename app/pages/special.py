"""专项任务页的控件：左侧按状态分组的列表、页头、运行前须知和全部领完时的空状态。数据来自 SpecialModel。"""
from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget
from qfluentwidgets import (Action, BodyLabel, CaptionLabel, FluentIcon, IconWidget, PrimaryPushButton,
                            PrimarySplitPushButton, PushButton, RoundMenu, SearchLineEdit, SimpleCardWidget,
                            StrongBodyLabel, SubtitleLabel, isDarkTheme, setFont)

from app.common.icon import NoticeIcon
from app.common.mascot import Mascot, load_mascot
from app.common.notice import NoticeLevel
from app.common.scroll_area import PageScrollArea
from app.components.notice_bar import InfoBar, show_notice
from app.overview.style import brand, notice_colors, palette, text_color, with_alpha
from app.overview.widgets import ElidedLabel, IconTile, LinkButton, Pill
from module.localization import tr
from module.search import normalize
from .common import (Chevron, NoticeStrip, SideActions, column_width, elide_label, icon_of, is_evernight, secondary,
                     style_primary)

FAINT = (QColor(0, 0, 0, 120), QColor(255, 255, 255, 120))
NORMAL = (QColor(0, 0, 0), QColor(255, 255, 255))


class Mark(QWidget):
    """运行前须知每一条前面的标记：满足打勾，不满足打叉，程序判断不了的是一个点。"""

    def __init__(self, state, parent=None):
        super().__init__(parent)
        self.state = state
        self.setFixedSize(16, 16)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        colors = palette()
        if self.state == "ok":
            painter.setPen(QPen(QColor(colors.success), 1.9, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                                Qt.PenJoinStyle.RoundJoin))
            painter.drawPolyline(QPolygonF([QPointF(3.5, 8.6), QPointF(6.7, 11.6), QPointF(12.6, 4.8)]))
        elif self.state == "fail":
            painter.setPen(QPen(QColor(colors.error), 1.9, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.drawLine(QPointF(4.5, 4.5), QPointF(11.5, 11.5))
            painter.drawLine(QPointF(11.5, 4.5), QPointF(4.5, 11.5))
        else:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(text_color(secondary=True))
            painter.drawEllipse(QPointF(8, 8.5), 2.3, 2.3)


class RequirementStrip(QWidget):
    """运行前须知：能自动判断的打勾或打叉，判断不了的列出来提醒；有不满足的就换成警告色。"""
    actionClicked = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._kind = "info"
        self._checks = None
        self._cells = []
        self.iconWidget = NoticeIcon(NoticeStrip.ICONS["info"], self)
        self.titleLabel = StrongBodyLabel(tr("运行前须知"), self)
        self.actionButton = LinkButton("", self, size=13)
        self.actionButton.hide()
        self.actionButton.clicked.connect(self.actionClicked)
        self.grid = QGridLayout()
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setHorizontalSpacing(28)
        self.grid.setVerticalSpacing(6)
        self.grid.setColumnStretch(0, 1)
        self.grid.setColumnStretch(1, 1)
        head = QHBoxLayout()
        head.setSpacing(10)
        head.addWidget(self.titleLabel)
        head.addStretch(1)
        head.addWidget(self.actionButton)
        column = QVBoxLayout()
        column.setSpacing(8)
        column.addLayout(head)
        column.addLayout(self.grid)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(14, 11, 16, 12)
        layout.setSpacing(10)
        layout.addWidget(self.iconWidget, 0, Qt.AlignmentFlag.AlignTop)
        layout.addLayout(column, 1)

    def kind(self):
        return self._kind

    def setChecks(self, checks, *, action=""):
        self._kind = "warning" if any(check.state == "fail" for check in checks) else "info"
        self.iconWidget.setIcon(NoticeStrip.ICONS[self._kind])
        if checks != self._checks:
            for cell in self._cells:
                self.grid.removeWidget(cell)
                cell.hide()
                cell.deleteLater()
            self._cells = []
            for index, check in enumerate(checks):
                cell = QWidget(self)
                row = QHBoxLayout(cell)
                row.setContentsMargins(0, 0, 0, 0)
                row.setSpacing(8)
                row.addWidget(Mark(check.state, cell), 0, Qt.AlignmentFlag.AlignTop)
                label = BodyLabel(check.text, cell)
                label.setWordWrap(True)
                row.addWidget(label, 1)
                self.grid.addWidget(cell, index // 2, index % 2)
                self._cells.append(cell)
            self._checks = checks
        self.actionButton.setText(action)
        self.actionButton.setVisible(bool(action))
        self.actionButton.setEvernight(is_evernight())
        self.update()

    def paintEvent(self, event):
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        background, foreground = notice_colors(self._kind, is_evernight(), rect)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(with_alpha(foreground, 0.22), 1))
        painter.setBrush(background)
        painter.drawRoundedRect(rect, 6, 6)


class SpecialRow(QWidget):
    """列表的一行：图标、名称、状态；限时活动在右边标「限时」。没有加入完整运行的开关。"""
    clicked = Signal(str)

    def __init__(self, task, parent=None):
        super().__init__(parent)
        self.task = task
        self.taskId = task.id
        self._selected = self._hover = self._faded = False
        self.setFixedHeight(54)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.iconWidget = IconWidget(icon_of(task.icon), self)
        self.iconWidget.setFixedSize(18, 18)
        self.nameLabel = StrongBodyLabel(tr(task.name), self)
        elide_label(self.nameLabel)  # 列表固定宽度，英文的「Simulated Universe: Unknowable Domain」放不下
        self.statusLabel = secondary(ElidedLabel(self, size=12))
        self.tag = Pill(self, height=20)
        self.tag.setVisible(task.ends is not None)
        column = QVBoxLayout()
        column.setSpacing(0)
        column.addWidget(self.nameLabel)
        column.addWidget(self.statusLabel)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(14, 4, 12, 4)
        layout.setSpacing(12)
        layout.addWidget(self.iconWidget)
        layout.addLayout(column, 1)
        layout.addWidget(self.tag, 0, Qt.AlignmentFlag.AlignVCenter)

    def setState(self, state):
        self.statusLabel.setFullText(state.row)
        faded = state.kind in ("done", "ended")
        if faded != self._faded:
            self._faded = faded
            self.nameLabel.setTextColor(*(FAINT if faded else NORMAL))
        if not self.tag.isHidden():
            self.tag.setPill(tr("限时"), "accent", evernight=is_evernight())
        self.update()

    def setSelected(self, selected):
        self._selected = bool(selected)
        self.update()

    def enterEvent(self, event):
        self._hover = True
        self.update()

    def leaveEvent(self, event):
        self._hover = False
        self.update()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit(self.taskId)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        c = 255 if isDarkTheme() else 0
        if self._selected or self._hover:
            painter.setBrush(QColor(c, c, c, 15 if self._selected else 8))
            painter.drawRoundedRect(QRectF(self.rect()), 6, 6)
        if self._selected:
            painter.setBrush(brand(is_evernight()))
            painter.drawRoundedRect(QRectF(0, self.height() / 2 - 9, 3, 18), 1.5, 1.5)


class GroupHeader(QWidget):
    clicked = Signal()

    def __init__(self, title, parent=None, *, collapsible=False):
        super().__init__(parent)
        self.titleLabel = secondary(CaptionLabel(title, self))
        self.countLabel = secondary(CaptionLabel(self))
        self.chevron = Chevron(self) if collapsible else None
        row = QHBoxLayout(self)
        row.setContentsMargins(12, 10, 12, 2)
        row.setSpacing(6)
        row.addWidget(self.titleLabel)
        row.addStretch(1)
        row.addWidget(self.countLabel)
        if self.chevron is not None:
            row.addWidget(self.chevron)
            self.setCursor(Qt.CursorShape.PointingHandCursor)

    def mouseReleaseEvent(self, event):
        if self.chevron is not None and event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()


class SpecialListPanel(SimpleCardWidget):
    """按状态分组：进行中在上；已领完和已结束的收在最下面，默认收起，没有进行中的任务时自动展开。"""
    currentChanged = Signal(str)

    def __init__(self, model, parent=None):
        super().__init__(parent)
        self.model = model
        self.setBorderRadius(8)
        self.rows = {}
        self._current = None
        self._expanded = False
        self._order = []
        self._active = self._finished = ()
        self.filterBox = SearchLineEdit(self)
        self.filterBox.setPlaceholderText(tr("筛选"))
        self.filterBox.textChanged.connect(self._applyVisibility)
        self.scroll = PageScrollArea(self)
        self.scroll.setWidgetResizable(True)
        self.scroll.enableTransparentBackground()
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.view = QWidget()
        self.view.setObjectName("view")
        self.scroll.setWidget(self.view)
        self.view.setStyleSheet("#view{background: transparent}")
        self.lines = QVBoxLayout(self.view)
        self.lines.setContentsMargins(0, 0, 4, 0)
        self.lines.setSpacing(2)
        self.activeHeader = GroupHeader(tr("进行中"), self.view)
        self.finishedHeader = GroupHeader(tr("已领完 · 已结束"), self.view, collapsible=True)
        self.finishedHeader.clicked.connect(self.toggleFinished)
        for task in model.tasks():
            row = SpecialRow(task, self.view)
            row.clicked.connect(self.setCurrentEmit)
            self.rows[task.id] = row
        self.lines.addStretch(1)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 12, 6, 10)
        layout.setSpacing(6)
        filterRow = QHBoxLayout()
        filterRow.setContentsMargins(0, 0, 4, 0)
        filterRow.addWidget(self.filterBox)
        layout.addLayout(filterRow)
        layout.addWidget(self.scroll, 1)
        self.refresh()

    def refresh(self):
        states = {}
        for task in self.model.tasks():
            try:
                states[task.id] = self.model.state(task.id)
            except Exception:
                continue
        self._active = tuple(t for t in states if states[t].kind not in ("done", "ended"))
        self._finished = tuple(t for t in states if states[t].kind in ("done", "ended"))
        order = [self.activeHeader, *(self.rows[t] for t in self._active),
                 self.finishedHeader, *(self.rows[t] for t in self._finished)]
        if order != self._order:
            for widget in self._order:
                self.lines.removeWidget(widget)
            for index, widget in enumerate(order):
                self.lines.insertWidget(index, widget)
            self._order = order
        for task_id, state in states.items():
            self.rows[task_id].setState(state)
        self.activeHeader.countLabel.setText(tr("{count} 项").format(count=len(self._active)))
        self.finishedHeader.countLabel.setText(tr("{count} 项").format(count=len(self._finished)))
        self._applyVisibility()

    def _matches(self, task_id):
        query = normalize(self.filterBox.text())
        row = self.rows[task_id]
        haystack = normalize(" ".join((tr(row.task.name), row.task.name, row.statusLabel.fullText())))
        return not query or all(term in haystack for term in query.split())

    def _applyVisibility(self, *_):
        filtering = bool(self.filterBox.text().strip())
        shown = 0
        for task_id in self._active:
            visible = self._matches(task_id)
            self.rows[task_id].setVisible(visible)
            shown += visible
        self.activeHeader.setVisible(bool(shown))
        expanded = self.isFinishedExpanded()
        matched = 0
        for task_id in self._finished:
            match = self._matches(task_id)
            self.rows[task_id].setVisible(expanded and match)
            matched += match
        self.finishedHeader.setVisible(not filtering or bool(matched))
        self.finishedHeader.chevron.setUp(expanded)

    def isFinishedExpanded(self):
        # 没有进行中的任务，或者正在筛选时，不用再点一下才看得到。
        return self._expanded or not self._active or bool(self.filterBox.text().strip())

    def toggleFinished(self):
        self._expanded = not self.isFinishedExpanded()
        self._applyVisibility()

    def firstActive(self):
        return self._active[0] if self._active else None

    def setCurrentEmit(self, task_id):
        if task_id != self._current:
            self.setCurrent(task_id)
            self.currentChanged.emit(task_id)

    def setCurrent(self, task_id):
        self._current = task_id
        if task_id in self._finished and not self.isFinishedExpanded():
            self._expanded = True
            self._applyVisibility()
        for key, row in self.rows.items():
            row.setSelected(key == task_id)
        if task_id in self.rows:
            self.scroll.ensureWidgetVisible(self.rows[task_id], 0, 24)

    def current(self):
        return self._current


class SpecialHeader(SideActions, SimpleCardWidget):
    """页头：没有「加入完整运行」开关，换成活动时间、上次运行和「标为已领完」。"""

    def __init__(self, task, model, window, parent=None):
        super().__init__(parent)
        self.task, self.model, self.window_ = task, model, window
        self._lastRun = None
        self.setBorderRadius(8)
        self.tile = IconTile(self, size=52, icon_size=26)
        self.titleLabel = SubtitleLabel(tr(task.name), self)
        self.typePill = Pill(self, height=22)
        self.statusPill = Pill(self, dot=True, height=22)
        self.descriptionLabel = secondary(BodyLabel(tr(task.description), self))
        self.descriptionLabel.setWordWrap(True)
        self.lastCaption = secondary(CaptionLabel(tr("上次运行"), self))
        self.lastLabel = ElidedLabel(self, size=12)
        self.recordButton = LinkButton(tr("查看记录"), self, size=12)
        self.recordButton.clicked.connect(self._openRecord)
        self.markButton = PushButton(FluentIcon.ACCEPT, tr("标为已领完"), self)
        self.markButton.clicked.connect(self._toggleDone)
        self.runMenu = None
        if len(task.menu) > 1:
            self.runButton = PrimarySplitPushButton(FluentIcon.PLAY, tr("立即运行"), self)
            self.runMenu = RoundMenu(parent=self)
            self.menuActions = {}
            for action, label in task.menu:
                item = Action(tr(label), triggered=lambda _=False, a=action: self._run(a))
                self.menuActions[action] = item
                self.runMenu.addAction(item)
            self.runButton.setFlyout(self.runMenu)
        else:
            self.runButton = PrimaryPushButton(FluentIcon.PLAY, tr("立即运行"), self)
            self.menuActions = {}
        self.runButton.clicked.connect(lambda: self._run(None))
        # 两个胶囊放在一个容器里：标题加胶囊一行放不下时（英文标题长），整体挪到标题下面一行，见 _placePills。
        self.pills = QWidget(self)
        pillRow = QHBoxLayout(self.pills)
        pillRow.setContentsMargins(0, 0, 0, 0)
        pillRow.setSpacing(10)
        pillRow.addWidget(self.typePill, 0, Qt.AlignmentFlag.AlignVCenter)
        pillRow.addWidget(self.statusPill, 0, Qt.AlignmentFlag.AlignVCenter)
        self.titleRow = QHBoxLayout()
        self.titleRow.setSpacing(10)
        self.titleRow.addWidget(self.titleLabel)
        self.titleRow.addWidget(self.pills, 0, Qt.AlignmentFlag.AlignVCenter)
        self.titleRow.addStretch(1)
        self.textColumn = QVBoxLayout()
        self.textColumn.setSpacing(4)
        self.textColumn.addLayout(self.titleRow)
        self.textColumn.addWidget(self.descriptionLabel)
        # 开关和按钮放在一个容器里：宽时在右侧，窄时挪到说明下面，避免页面被撑出视口。
        self.actions = QWidget(self)
        actionRow = QHBoxLayout(self.actions)
        actionRow.setContentsMargins(0, 0, 0, 0)
        actionRow.setSpacing(10)
        for widget in (self.markButton, self.runButton):
            widget.setParent(self.actions)
            actionRow.addWidget(widget)
        self.top = QHBoxLayout()
        self.top.setSpacing(16)
        self.top.addWidget(self.tile, 0, Qt.AlignmentFlag.AlignTop)
        self.top.addLayout(self.textColumn, 1)
        self.top.addWidget(self.actions, 0, Qt.AlignmentFlag.AlignTop)
        # 上次运行单独占一行，和说明文字左对齐，一直延伸到卡片右边，长一点的原因也放得下。
        last = QHBoxLayout()
        last.setContentsMargins(52 + 16, 0, 0, 0)
        last.setSpacing(8)
        last.addWidget(self.lastCaption)
        last.addWidget(self.lastLabel)
        last.addWidget(self.recordButton)
        last.addStretch(1)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 16, 20, 14)
        layout.setSpacing(8)
        layout.addLayout(self.top)
        layout.addLayout(last)
        self._narrow = False
        self._pillsBelow = False
        elide_label(self.titleLabel)  # 标题单独一行也放不下时省略，全文在提示里
        self.restyle()

    def _wideWidth(self):
        title = self.titleLabel.sizeHint().width() + 10 + self.pills.sizeHint().width()
        column = max(title, column_width(self.textColumn, skip=self.actions), 220)
        return 40 + 52 + 16 + column + 16 + self.actions.sizeHint().width()

    def fitWidth(self, width=None):
        super().fitWidth(width)
        self._placePills()

    def _placePills(self):
        # 窄版时标题加胶囊一行放不下，把胶囊挪到标题下面一行；宽版的界线已经算上了这一行。
        if self._room is None:
            return
        row = self.titleLabel.sizeHint().width() + 10 + self.pills.sizeHint().width()
        below = self._narrow and row > self._room - (40 + 52 + 16)
        if below == self._pillsBelow:
            return
        self._pillsBelow = below
        if below:
            self.titleRow.removeWidget(self.pills)
            self.textColumn.insertWidget(1, self.pills, 0, Qt.AlignmentFlag.AlignLeft)
        else:
            self.textColumn.removeWidget(self.pills)
            self.titleRow.insertWidget(1, self.pills, 0, Qt.AlignmentFlag.AlignVCenter)

    def _placeActions(self, narrow):
        if narrow:
            self.top.removeWidget(self.actions)
            self.textColumn.addWidget(self.actions, 0, Qt.AlignmentFlag.AlignLeft)
        else:
            self.textColumn.removeWidget(self.actions)
            self.top.addWidget(self.actions, 0, Qt.AlignmentFlag.AlignTop)

    def restyle(self):
        evernight = is_evernight()
        self.tile.setIcon(icon_of(self.task.icon), "accent", evernight=evernight)
        style_primary(self.runButton, evernight)
        self.recordButton.setEvernight(evernight)

    def refresh(self):
        evernight = is_evernight()
        state = self.model.state(self.task.id)
        if self.task.ends is not None:
            self.typePill.setPill(tr("限时 · {date} 截止").format(date=self.task.deadline), "accent",
                                  evernight=evernight)
        else:
            self.typePill.setPill(tr("常驻"), "neutral", evernight=evernight)
        self.statusPill.setPill(state.text, state.tone, mark=state.mark, evernight=evernight)
        self._lastRun = self.model.last_run(self.task.id)
        self.lastLabel.setFullText(self._lastRun.text if self._lastRun else tr("还没运行过"))
        self.recordButton.setVisible(self._lastRun is not None)
        done = state.kind == "done"
        self.markButton.setText(tr("恢复到进行中") if done else tr("标为已领完"))
        self.markButton.setIcon(FluentIcon.RETURN if done else FluentIcon.ACCEPT)
        self.runButton.setEnabled(self.model.can_run(self.task.id))
        for action, item in self.menuActions.items():
            item.setEnabled(self.model.can_run(self.task.id, action))
        self.fitWidth()  # 状态胶囊的文字变了，宽版需要的宽度也跟着变

    def _toggleDone(self):
        done = self.model.done_at(self.task.id) is not None
        if self.model.set_done(self.task.id, not done) and not done:
            InfoBar.success(tr("已标为已领完"), tr("它收到了列表最下面，想再运行时点开就行"), duration=2500,
                            parent=self.window_)
        self.refresh()

    def _run(self, action):
        if not self.model.run(self.task.id, action):
            show_notice(NoticeLevel.WARNING, tr("当前运行方式不支持这项任务，或者已有任务正在运行"),
                        title=tr("现在无法运行"), duration=3000, parent=self.window_)

    def _openRecord(self):
        if self._lastRun is not None:
            from app.navigation import navigate
            navigate(self.window_, "run:" + self._lastRun.run_id)


class EmptyDone(QWidget):
    """没有进行中的专项任务时的右侧：抱礼盒的小人。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.card = SimpleCardWidget(self)
        self.card.setBorderRadius(12)
        self.card.setMaximumWidth(760)
        self.card.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        self.mascot = QLabel(self.card)
        self.mascot.setFixedSize(QSize(176, 206))
        self.mascot.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.titleLabel = StrongBodyLabel(tr("奖励都领完了"), self.card)
        setFont(self.titleLabel, 22, QFont.Weight.DemiBold)
        self.subtitleLabel = secondary(BodyLabel(tr("新的专项任务上线后会出现在这里；已领完的在左边，随时能再跑一次。"),
                                                 self.card))
        self.subtitleLabel.setWordWrap(True)
        column = QVBoxLayout()
        column.setSpacing(10)
        column.addStretch(1)
        column.addWidget(self.titleLabel)
        column.addWidget(self.subtitleLabel)
        column.addStretch(1)
        row = QHBoxLayout(self.card)
        row.setContentsMargins(36, 24, 40, 18)
        row.setSpacing(28)
        row.addWidget(self.mascot, 0, Qt.AlignmentFlag.AlignBottom)
        row.addLayout(column, 1)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 12, 24)
        outer.addWidget(self.card)
        outer.addStretch(1)
        self.refresh()

    def refresh(self):
        self.mascot.setPixmap(load_mascot(Mascot.GIFT, 200, self.devicePixelRatioF(), evernight=is_evernight()))
