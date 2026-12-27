"""任务：左侧按每天、每周、按月分组的任务列表，右侧是所选任务的页头、估算和设置卡。

卡片由 app.content 按任务建造，状态和操作来自 app.content.task_model.TaskModel。
"""
from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtWidgets import QHBoxLayout, QStackedWidget, QVBoxLayout, QWidget
from qfluentwidgets import BodyLabel, ExpandSettingCard, TitleLabel, qconfig

from app.common.scroll_area import PageScrollArea
from app.content import PageHost, build_page
from app.content.base import card_for
from app.content.visibility import setting_visible
from app.content.task_model import TaskModel
from module.localization import tr
from module.logger import log
from app.content.account_model import AccountModel
from .accounts.editing import EditingAccount
from .pages.common import LazyPageMap, NoticeStrip, SectionView, elide_label, is_evernight, secondary, shared
from .pages.decorations import CardDecorations
from .pages.power_order import PowerOrderView
from .pages.tasks import ChecksCard, TaskHeader, TaskListPanel


class TaskPage(PageScrollArea):
    def __init__(self, interface, task, parent=None):
        super().__init__(parent or interface)
        self.interface, self.task = interface, task
        window, model = interface.window_, interface.model
        self.setWidgetResizable(True)
        self.enableTransparentBackground()
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.view = QWidget()
        self.view.setObjectName("view")
        self.setWidget(self.view)
        self.view.setStyleSheet("#view{background: transparent}")
        self.vBoxLayout = QVBoxLayout(self.view)
        self.vBoxLayout.setContentsMargins(0, 0, 12, 24)
        self.vBoxLayout.setSpacing(14)
        self.header = TaskHeader(task, model, window, self.view)
        self.vBoxLayout.addWidget(self.header)
        self.notice = NoticeStrip(self.view, kind="warning")
        self.notice.setAction(tr("更新策略"))
        self.notice.actionClicked.connect(model.update_strategy)
        self.notice.hide()
        self.vBoxLayout.addWidget(self.notice)
        self.strategyNotice = NoticeStrip(self.view, kind="warning")
        self.strategyNotice.setAction(tr("查看快捷配置"))
        self.strategyNotice.actionClicked.connect(self.openPresets)
        self.strategyNotice.hide()
        self.vBoxLayout.addWidget(self.strategyNotice)
        self.estimate = NoticeStrip(self.view, kind="info")
        self.estimate.hide()
        self.vBoxLayout.addWidget(self.estimate)
        self.host = PageHost(window, self.view)
        self.host.open_presets = self.openPresets
        self.views = {}
        self.checks = self.order = None
        for section in build_page(task.id, self.host):
            if section.id == "header" and not section.cards:
                continue
            if (task.id, section.id) == ("power", "instances"):
                view = self.order = PowerOrderView(section, model.config, self.view)
            else:
                view = SectionView(section, self.view)
            if section.checks:
                self.checks = ChecksCard(model, view)
                view.addExtra(self.checks)
            self.views[section.id] = view
            self.vBoxLayout.addWidget(view)
        self.vBoxLayout.addStretch(1)
        self.decorations = CardDecorations(self.host, window)
        self.host.visibilityChanged.connect(self.refreshSections)
        self.refreshSections()
        self.refresh()

    def refreshSections(self):
        for view in self.views.values():
            view.refresh()

    def resizeEvent(self, event):
        # 视口变了（含竖向滚动条出现或消失）就重新给页头排版，见 SideActions。
        super().resizeEvent(event)
        margins = self.vBoxLayout.contentsMargins()
        self.header.fitWidth(self.viewport().width() - margins.left() - margins.right())

    def openPresets(self):
        preset = self.header.presetButton
        if preset is None or not preset.isEnabled():
            return False
        self.view.layout().activate()
        self.verticalScrollBar().setValue(0)
        self.ensureWidgetVisible(preset, 0, 24)
        from app.navigation import highlight
        highlight(preset)
        return self.header.openPresetMenu()

    def refresh(self):
        model = self.interface.model
        task_id = self.task.id
        try:
            self.header.refresh()
            notice = model.notice(task_id)
            self.notice.setKind("warning", is_evernight())
            self.notice.setText(notice)
            self.notice.setVisible(bool(notice))
            guidance = model.strategy_guidance_notice(task_id)
            self.strategyNotice.setKind("warning", is_evernight())
            self.strategyNotice.setText(guidance)
            self.strategyNotice.setAction(tr("查看快捷配置") if model.can_apply_preset(task_id) else "")
            self.strategyNotice.setVisible(bool(guidance))
            estimate = model.estimate(task_id)
            self.estimate.setKind("info", is_evernight())
            self.estimate.setVisible(estimate is not None)
            if estimate is not None:
                self.estimate.setText(estimate.text)
                self.estimate.setRatio(estimate.ratio)
            if self.checks is not None:
                self.checks.refresh()
            if self.order is not None:
                self.order.refreshOrder()
        except Exception as exc:
            log.warning(f"刷新任务页失败：{task_id} {type(exc).__name__}: {exc}")


class TaskInterface(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("taskInterface")
        self.window_ = parent
        self.model = shared(parent, "taskModel", lambda: TaskModel(parent))
        self.titleLabel = TitleLabel(tr("任务"), self)
        self.subtitleLabel = secondary(BodyLabel(tr("打开开关的任务会加入「完整运行」，每项也可以单独立即运行"), self))
        elide_label(self.subtitleLabel)  # 窄窗口下英文副标题放不下时省略，不在窗口边上被截断
        self.accountModel = shared(parent, "accountModel", lambda: AccountModel(parent))
        self.editing = EditingAccount(self.accountModel, parent, self)
        title = QHBoxLayout()
        title.setContentsMargins(0, 0, 12, 0)
        title.setSpacing(16)
        title.addWidget(self.titleLabel)
        title.addWidget(self.subtitleLabel, 1, Qt.AlignmentFlag.AlignBottom)
        title.addWidget(self.editing, 0, Qt.AlignmentFlag.AlignVCenter)
        self.body = QHBoxLayout()
        self.body.setSpacing(16)
        self.vBoxLayout = QVBoxLayout(self)
        self.vBoxLayout.setContentsMargins(20, 14, 12, 0)
        self.vBoxLayout.setSpacing(14)
        self.vBoxLayout.addLayout(title)
        self.vBoxLayout.addLayout(self.body, 1)
        self.listPanel = None
        self.stack = None
        self.pages = {}
        self._pending_state = {}
        self._build()
        self.model.changed.connect(self.refresh)
        qconfig.themeChanged.connect(self._restyle)
        qconfig.themeColorChanged.connect(self._restyle)

    def _build(self, *, initial=None):
        stack = QStackedWidget(self)
        pages = None
        try:
            # 十个任务页全建约 0.8 秒，但只有当前选中的那个会显示，
            # 所以其余任务页在第一次点开时再构造。
            tasks = {task.id: task for task in self.model.tasks()}
            pages = LazyPageMap(tasks, lambda task: self._create_page(task, stack))
            panel = TaskListPanel(self.model, self)
            first = initial if initial in pages else next(iter(pages), None)
            if first:
                pages[first]  # 默认或当前显示的任务页立即构造
        except Exception:
            stack.deleteLater()
            raise
        for old in (self.listPanel, self.stack):
            if old is not None:
                self.body.removeWidget(old)
                old.hide()
                old.deleteLater()
        self.listPanel, self.stack, self.pages = panel, stack, pages
        panel.setFixedWidth(256)
        panel.currentChanged.connect(self.showTask)
        self.body.addWidget(self.listPanel)
        self.body.addWidget(self.stack, 1)
        if first:
            self.showTask(first)

    def _create_page(self, task, stack=None):
        target = stack if stack is not None else self.stack
        page = TaskPage(self, task, target)
        target.addWidget(page)
        self._apply_page_state(task.id, page)
        return page

    @staticmethod
    def _pack_pending_state(state):
        pending = {}
        scrolls = state.get("scroll", {})
        sections = state.get("sections", {})
        cards = state.get("cards", {})
        for task_id in set(scrolls) | set(sections) | set(cards):
            entry = {}
            if task_id in scrolls:
                entry["scroll"] = scrolls[task_id]
            if task_id in sections:
                entry["sections"] = dict(sections[task_id])
            if task_id in cards:
                entry["cards"] = dict(cards[task_id])
            if entry:
                pending[task_id] = entry
        return pending

    def _apply_page_state(self, task_id, page):
        saved = self._pending_state.pop(task_id, None)
        if not saved:
            return
        for key, expanded in saved.get("sections", {}).items():
            if key in page.views and page.views[key].header is not None:
                page.views[key].setExpanded(expanded)
        if "cards" in saved:
            try:
                page.host.restore_card_state(saved["cards"])
            except Exception:
                pass
        scroll = saved.get("scroll", 0)
        if scroll:
            def apply_scroll():
                try:
                    page.view.layout().activate()
                    page.verticalScrollBar().setValue(scroll)
                except RuntimeError:
                    pass
            QTimer.singleShot(0, page, apply_scroll)

    def rebuild(self, *, account_changed=False):
        """切换语言或账号后重建列表和当前任务页，其余子页延迟恢复并交由空闲预热。"""
        state = self.captureViewState()
        if account_changed:
            state.pop("cards", None)
        self._pending_state = {}
        self.titleLabel.setText(tr("任务"))
        self.subtitleLabel.setText(tr("打开开关的任务会加入「完整运行」，每项也可以单独立即运行"))
        self.editing.refresh()
        self._build(initial=state.get("task"))
        self.restoreViewState(state)

    def retranslateUi(self):
        self.rebuild()

    def refresh(self):
        self.listPanel.refresh()
        for page in self.pages.built().values():
            page.refresh()

    def _restyle(self, *_):
        for page in self.pages.built().values():
            page.header.restyle()
            page.refresh()
        self.update()

    def currentTask(self):
        return self.listPanel.current() if self.listPanel else None

    def ensurePage(self, task_id):
        """构建指定任务的页面（已构建则直接返回），没有该任务时返回 None。"""
        if task_id not in self.pages:
            return None
        return self.pages[task_id]

    def showTask(self, task_id):
        # 先建页面再切换：列表的 currentChanged 会回调本方法。
        page = self.ensurePage(task_id)
        if page is None:
            return False
        self.listPanel.setCurrent(task_id)
        self.stack.setCurrentWidget(page)
        return True

    def _target(self, page, setting):
        widget = card_for(setting, page.host)
        if widget is not None:
            return widget
        if setting.role == "check" and page.checks is not None:
            return page.checks.boxes.get(setting.id, page.checks)
        if setting.id == "currencywarsStrategyCard":
            return page.notice
        if setting.id in ("currencywarsPresetCard", "fightPresetCard"):
            return page.header.presetButton
        if setting.role in ("header", "state"):
            return page.header
        view = page.views.get(setting.section)
        return view if view is not None else page.header

    def locate(self, setting):
        if not setting_visible(setting):
            return False
        page = self.ensurePage(setting.page)
        if page is None or not self.showTask(setting.page):
            return False
        widget = self._target(page, setting)
        if widget is None or widget.isHidden():
            return False
        parent = widget.parentWidget()
        while parent is not None and parent is not page.view:
            if isinstance(parent, ExpandSettingCard) and not parent.isExpand:
                parent.setExpand(True)
                parent.expandAni.setCurrentTime(parent.expandAni.duration())
            if isinstance(parent, SectionView):
                if parent.isHidden():
                    return False
                if not parent.isExpanded():
                    parent.setExpanded(True)
            parent = parent.parentWidget()
        QTimer.singleShot(0, widget, lambda: self._scrollTo(page, widget))
        return True

    @staticmethod
    def _scrollTo(page, widget):
        from app.navigation import highlight
        try:
            page.view.layout().activate()
            target = getattr(widget, "card", widget) if isinstance(widget, ExpandSettingCard) else widget
            top = target.mapTo(page.view, QPoint(0, 0)).y()
            viewport = page.viewport().height()
            page.verticalScrollBar().setValue(max(0, top - max(0, (viewport - target.height()) // 2)))
            highlight(target)
        except RuntimeError:
            pass

    def captureViewState(self):
        state = {"task": self.currentTask(), "scroll": {}, "sections": {}, "cards": {}}
        for task_id, saved in self._pending_state.items():
            if "scroll" in saved:
                state["scroll"][task_id] = saved["scroll"]
            if "sections" in saved:
                state["sections"][task_id] = dict(saved["sections"])
            if "cards" in saved:
                state["cards"][task_id] = dict(saved["cards"])
        for task_id, page in self.pages.built().items():
            state["scroll"][task_id] = page.verticalScrollBar().value()
            state["sections"][task_id] = {key: view.isExpanded() for key, view in page.views.items()}
            try:
                state["cards"][task_id] = page.host.capture_card_state()
            except Exception:
                pass
        return state

    def restoreViewState(self, state):
        # 只立即恢复当前任务页，其余子页暂存状态，待点开或空闲预热构造时按需恢复。
        self._pending_state = self._pack_pending_state(state)
        target = state.get("task")
        if target in self.pages:
            self.showTask(target)
        for task_id, page in self.pages.built().items():
            self._apply_page_state(task_id, page)
