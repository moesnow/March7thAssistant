"""上报问题：把一次运行的日志、电脑信息和出错画面发给开发者，换回一个诊断编号。

整理、遮挡和上传都在 utils.issue_report 里做，这里只管界面：对话框、后台线程和结果提示。
关掉对话框不会打断上传，传完在主窗口提示编号。
"""
from datetime import timedelta

from PySide6.QtCore import QObject, QRectF, Qt, QThreadPool, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QFont, QGuiApplication, QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import QFileDialog, QHBoxLayout, QLabel, QVBoxLayout, QWidget
from qfluentwidgets import (BodyLabel, CaptionLabel, FluentIcon as FIF, IconWidget, IndeterminateProgressRing,
                            MessageBoxBase, PlainTextEdit, PushButton, SubtitleLabel)

from app.common.icon import NoticeIcon
from app.common.mascot import Mascot, load_mascot
from app.common.notice import NoticeEvent, NoticeLevel
from app.common.run_result import RUN_TONES
from app.components.update_notice import UpdateNoticeStrip as NoticeStrip, show_update_notice as show_notice
from app.data_settings import show_diagnostic_result
from app.overview.style import format_duration
from app.overview.widgets import ElidedLabel, Pill
from app.pages import style
from app.pages.common import bare_switch, is_evernight, secondary, shared, style_primary
from module.localization import tr
from module.logger import log
from .cards import StatusDot, run_text

NOTE_LIMIT = 300
DIALOG_WIDTH = 860
FRAMES_WIDTH = 296


class _Failure:
    """utils.issue_report 以外的异常也按「其他原因」显示，具体类型写进日志。"""

    def __init__(self, error):
        self.kind, self.retry_after, self.detail = "other", None, type(error).__name__


def _problem(error):
    if getattr(error, "kind", None):
        return error
    log.warning(f"上报问题出错：{type(error).__name__}: {error}")
    return _Failure(error)


def wait_text(seconds):
    if not seconds:
        return ""
    minutes = max(1, -(-int(seconds) // 60))
    return tr("约 {count} 分钟").format(count=minutes) if minutes < 60 else \
        tr("约 {count} 小时").format(count=-(-minutes // 60))


def problem_text(problem, *, preparing=False):
    """失败原因说给用户听；不提配额数字、抽样这些服务端规则。"""
    kind, detail = problem.kind, getattr(problem, "detail", "") or ""
    if kind == "running":
        return tr("这次运行还没结束，结束后再上报。")
    if kind == "missing":
        return tr("找不到这次运行的记录，可能已经被清理了。")
    if kind == "busy" and detail == "local":
        return tr("正在整理或上传另一份报告，等它完成后再试。")
    if preparing:
        return tr("整理日志和截图时出错（{reason}），可以先导出排查包，上传到 GitHub Issues。").format(reason=detail or kind)
    if kind == "network":
        return tr("没连上服务器，检查网络后再试。也可以先导出排查包，上传到 GitHub Issues。")
    if kind == "limit":
        wait = wait_text(getattr(problem, "retry_after", None))
        return (tr("上报次数到上限了，{wait}后再试。也可以先导出排查包，上传到 GitHub Issues。").format(wait=wait) if wait else
                tr("上报次数到上限了，晚点再试。也可以先导出排查包，上传到 GitHub Issues。"))
    if kind == "busy":
        return tr("点得太快了，过一分钟再试。")
    if kind == "clock":
        return tr("电脑时间不准，打开系统设置里的「自动设置时间」后再试。")
    if kind == "closed":
        return tr("上报通道暂时关闭了，请先导出排查包，上传到 GitHub Issues。")
    if kind == "identity":
        return tr("上报身份校验没通过，请先导出排查包，上传到 GitHub Issues。")
    return tr("上报失败（{reason}），稍后再试。也可以先导出排查包，上传到 GitHub Issues。").format(reason=detail or kind)


def environment_text(environment):
    """「Windows 11 26100 · 2560×1440 150% · 本地客户端 · 官服 · 小助手 2026.12.9」"""
    environment = environment or {}
    system, display = environment.get("system") or {}, environment.get("display") or {}
    game, app = environment.get("game") or {}, environment.get("app") or {}
    parts = [" ".join(str(value) for value in (system.get("os"), system.get("build")) if value)]
    if display.get("screen"):
        scale = display.get("scale_percent")
        parts.append(str(display["screen"]).replace("x", "×") + (f" {scale}%" if scale else ""))
    mode = game.get("run_mode")
    modes = {"local": tr("本地客户端"), "cloud": tr("云·星穹铁道"), "adb": tr("安卓设备"), "playcover": tr("PlayCover")}
    clients = {"cn": tr("官服"), "global": tr("国际服"), "bilibili": tr("B 服"), "cloud": tr("云·星穹铁道")}
    if mode in modes:
        parts.append(modes[mode])
    if game.get("client") in clients and mode != "cloud":
        parts.append(clients[game["client"]])
    if app.get("version"):
        parts.append(tr("小助手 {version}").format(version=app["version"]))
    return " · ".join(part for part in parts if part) or tr("读不到电脑信息")


def copy_code(parent, code):
    try:
        clipboard = QGuiApplication.clipboard()
        clipboard.setText(code)
        copied = clipboard.text() == code
    except RuntimeError:
        copied = False
    event = NoticeEvent.COMPLETED if copied else NoticeEvent.FAILED
    show_notice(event.level, code, title=tr("编号已复制") if copied else tr("复制失败"),
                duration=2000 if copied else -1, parent=parent.window())


def _sent_title(again):
    return tr("这次运行已经上报过") if again else tr("已上报")


def _skipped_text():
    return tr("这次只需要日志和电脑信息，截图没有上传。")


def report_controller(window):
    return shared(window, "reportController", lambda: ReportController(window))


class _Sending:
    """后台上传期间重开对话框时，沿用点击上报时的选择。"""

    def __init__(self, draft, include_frames, note):
        self.draft = draft
        self.include_frames = include_frames
        self.note = note


class ReportController(QObject):
    """主窗口上共享一份。整理和上传都在后台线程，关掉对话框也会传完，结果在主窗口提示。"""
    prepared = Signal(str, object)
    prepareFailed = Signal(str, object)
    progress = Signal(str, int, int)
    submitted = Signal(str, object)
    submitFailed = Signal(str, object)
    historyChanged = Signal()

    def __init__(self, window):
        super().__init__(window)
        self.window_ = window
        self.sending = None       # 正在上传的草稿和选项
        self.dialog = None        # 正在显示的对话框
        self.lastProgress = (0, 0)
        self._codes = None
        self._preparing = set()
        self.prepared.connect(self._prepareDone)
        self.prepareFailed.connect(self._prepareDone)
        self.progress.connect(self._progress)
        self.submitted.connect(self._submitted)
        self.submitFailed.connect(self._submitFailed)

    def sent_code(self, run_id):
        if self._codes is None:
            try:
                from utils import issue_report
                self._codes = {entry.run_id: entry.code for entry in issue_report.history()}
            except Exception as error:
                log.warning(f"读不到上报记录：{type(error).__name__}: {error}")
                self._codes = {}
        return self._codes.get(run_id)

    def prepare(self, run_id):
        # 同一次运行只整理一份；对话框关了又开时等着这一份的结果。
        if run_id in self._preparing:
            return
        self._preparing.add(run_id)

        def work():
            try:
                from utils import issue_report
                draft = issue_report.prepare(run_id)
            except Exception as error:
                self.prepareFailed.emit(run_id, _problem(error))
            else:
                self.prepared.emit(run_id, draft)

        QThreadPool.globalInstance().start(work)

    def submit(self, draft, include_frames, note):
        if self.sending is not None:
            return False
        self.sending, self.lastProgress = _Sending(draft, include_frames, note), (0, 0)

        def work():
            try:
                from utils import issue_report
                result = issue_report.submit(draft, include_frames=include_frames, note=note,
                                             progress=lambda done, total: self.progress.emit(draft.run_id, done, total))
            except Exception as error:
                self.submitFailed.emit(draft.run_id, _problem(error))
            else:
                self.submitted.emit(draft.run_id, result)

        QThreadPool.globalInstance().start(work)
        return True

    def _prepareDone(self, run_id, _value):
        self._preparing.discard(run_id)

    def _shown(self, run_id):
        return self.dialog is not None and self.dialog.run_id == run_id

    def _progress(self, run_id, done, total):
        self.lastProgress = (done, total)

    def _submitted(self, run_id, result):
        self.sending = None
        self._codes = None
        self.historyChanged.emit()
        if self._shown(run_id):
            return
        text = tr("诊断编号 {code}").format(code=result.code)
        bar = show_notice(NoticeEvent.COMPLETED.level, text, title=_sent_title(result.already),
                          duration=-1, parent=self.window_)
        button = PushButton(FIF.COPY, tr("复制编号"), bar)
        button.clicked.connect(lambda: copy_code(self.window_, result.code))
        bar.addWidget(button)
        bar.adjustSize()
        if result.frames_skipped:
            show_notice(NoticeEvent.PARTIAL.level, _skipped_text(), duration=-1, parent=self.window_)

    def _submitFailed(self, run_id, problem):
        self.sending = None
        if not self._shown(run_id):
            show_notice(NoticeEvent.FAILED.level, problem_text(problem), title=tr("上报没有完成"),
                        duration=-1, parent=self.window_)


def open_report(window, run_id=None):
    """对着某次运行打开「上报问题」；不指定时报最近一次已结束的运行。"""
    from app.content.run_models import RunHistory
    history = shared(window, "runHistory", lambda: RunHistory(window))
    if run_id is None:
        last = history.last()
        run_id = last.id if last is not None else None
    if run_id is None:
        show_notice(NoticeLevel.INFO, tr("运行过一次任务后，就能把出错的那次发给开发者。"),
                    title=tr("还没有运行记录"), parent=window)
        return None
    dialog = ReportDialog(window, report_controller(window), run_id, history.entry(run_id))
    dialog.exec()
    return dialog


def _section(text, parent):
    label = secondary(CaptionLabel(text, parent))
    label.setFont(style.strong(12))
    return label


def _notice_line(label, level):
    """紧凑的图标和说明行，沿用页内提示条的图标和主题。"""
    row = QHBoxLayout()
    row.setSpacing(6)
    alignment = Qt.AlignmentFlag.AlignTop if label.wordWrap() else Qt.AlignmentFlag.AlignVCenter
    row.addWidget(NoticeIcon(NoticeStrip.ICONS[level.value], label.parentWidget()), 0, alignment)
    row.addWidget(label, 1)
    return row


class _ContentRow(QWidget):
    """会发送的一项：图标、名称和一行说明。"""

    def __init__(self, icon, title, summary, parent=None):
        super().__init__(parent)
        self.icon = IconWidget(icon, self)
        self.icon.setFixedSize(16, 16)
        self.titleLabel = BodyLabel(title, self)
        self.summaryLabel = secondary(CaptionLabel(summary, self))
        self.summaryLabel.setWordWrap(True)
        text = QVBoxLayout()
        text.setContentsMargins(0, 0, 0, 0)
        text.setSpacing(1)
        text.addWidget(self.titleLabel)
        text.addWidget(self.summaryLabel)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(10)
        row.addWidget(self.icon, 0, Qt.AlignmentFlag.AlignTop)
        row.addLayout(text, 1)

    def setSummary(self, text):
        self.summaryLabel.setText(text)


class _Thumb(QWidget):
    """遮挡后的出错画面；点开用系统看图软件放大。"""
    clicked = Signal(str)

    def __init__(self, width, parent=None):
        super().__init__(parent)
        self.setFixedSize(width, round(width * 9 / 16))
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._path, self._badge, self._dimmed = "", "", False
        self._pixmap, self._scaled = QPixmap(), QPixmap()

    def setFrame(self, path, badge=""):
        self._path, self._badge = path, badge
        self._pixmap, self._scaled = QPixmap(path), QPixmap()
        self.setToolTip(tr("点开放大查看"))
        self.setAccessibleName(tr("出错时的游戏画面"))
        self.update()

    def setDimmed(self, dimmed):
        self._dimmed = dimmed
        self.update()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self._path:
            self.clicked.emit(self._path)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform |
                               QPainter.RenderHint.TextAntialiasing)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        clip = QPainterPath()
        clip.addRoundedRect(rect, 6, 6)
        painter.fillPath(clip, style.inset_fill())
        if not self._pixmap.isNull():
            ratio = self.devicePixelRatioF()
            if self._scaled.isNull() or self._scaled.devicePixelRatio() != ratio:
                self._scaled = self._pixmap.scaled(self.size() * ratio, Qt.AspectRatioMode.KeepAspectRatio,
                                                   Qt.TransformationMode.SmoothTransformation)
                self._scaled.setDevicePixelRatio(ratio)
            size = self._scaled.deviceIndependentSize()
            painter.save()
            painter.setClipPath(clip)
            painter.setOpacity(0.35 if self._dimmed else 1)
            painter.drawPixmap(QRectF((self.width() - size.width()) / 2, (self.height() - size.height()) / 2,
                                      size.width(), size.height()), self._scaled, QRectF(self._scaled.rect()))
            painter.restore()
        if self._badge and not self._dimmed:
            painter.setFont(style.font(11))
            width = painter.fontMetrics().horizontalAdvance(self._badge) + 12
            badge = QRectF(6, self.height() - 26, width, 20)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(Qt.GlobalColor.black)
            painter.setOpacity(0.62)
            painter.drawRoundedRect(badge, 4, 4)
            painter.setOpacity(1)
            painter.setPen(Qt.GlobalColor.white)
            painter.drawText(badge, Qt.AlignmentFlag.AlignCenter, self._badge)
        painter.setPen(style.stroke(style.rule(), 1))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(rect, 6, 6)


class _FramesPanel(QWidget):
    """右栏：出错画面的开关、缩略图和说明。"""
    toggled = Signal(bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedWidth(FRAMES_WIDTH)
        self.titleLabel = BodyLabel(self)
        self.switch = bare_switch(self)
        self.switch.setChecked(True)
        self.switch.checkedChanged.connect(self._toggled)
        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        head.addWidget(self.titleLabel, 1)
        head.addWidget(self.switch)
        self.big = _Thumb(FRAMES_WIDTH, self)
        self.small = [_Thumb((FRAMES_WIDTH - 8) // 2, self) for _ in range(2)]
        for thumb in (self.big, *self.small):
            thumb.clicked.connect(lambda path: QDesktopServices.openUrl(QUrl.fromLocalFile(path)))
        smallRow = QHBoxLayout()
        smallRow.setContentsMargins(0, 0, 0, 0)
        smallRow.setSpacing(8)
        for thumb in self.small:
            smallRow.addWidget(thumb)
        smallRow.addStretch(1)
        self.placeholder = QWidget(self)
        self.placeholder.setFixedSize(FRAMES_WIDTH, round(FRAMES_WIDTH * 9 / 16))
        self.ring = IndeterminateProgressRing(self.placeholder)
        self.ring.setFixedSize(28, 28)
        self.placeholderLabel = secondary(CaptionLabel(self.placeholder))
        self.placeholderIcon = NoticeIcon(NoticeStrip.ICONS[NoticeLevel.INFO.value], self.placeholder)
        self.placeholderLabel.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.placeholderLabel.setWordWrap(True)
        box = QVBoxLayout(self.placeholder)
        box.addStretch(1)
        box.addWidget(self.ring, 0, Qt.AlignmentFlag.AlignHCenter)
        box.addWidget(self.placeholderIcon, 0, Qt.AlignmentFlag.AlignHCenter)
        box.addWidget(self.placeholderLabel)
        box.addStretch(1)
        self.captionLabel = secondary(CaptionLabel(self))
        self.captionLabel.setWordWrap(True)
        self._caption = ""
        self._captionWarning = False
        self.captionIcon = NoticeIcon(NoticeStrip.ICONS[NoticeEvent.DEGRADED.level.value], self)
        self.captionIcon.hide()
        caption = QHBoxLayout()
        caption.setSpacing(6)
        caption.addWidget(self.captionIcon, 0, Qt.AlignmentFlag.AlignTop)
        caption.addWidget(self.captionLabel, 1)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        layout.addLayout(head)
        layout.addWidget(self.placeholder)
        layout.addWidget(self.big)
        layout.addLayout(smallRow)
        layout.addLayout(caption)
        layout.addStretch(1)
        self.setLoading()

    def paintEvent(self, event):
        if not self.placeholder.isVisible():
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.placeholder.geometry()).adjusted(0.5, 0.5, -0.5, -0.5)
        painter.setPen(style.stroke(style.rule(), 1))
        painter.setBrush(style.inset_fill())
        painter.drawRoundedRect(rect, 6, 6)

    def _showThumbs(self, frames):
        self.placeholder.hide()
        self.big.setVisible(bool(frames))
        for index, thumb in enumerate((self.big, *self.small)):
            if index < len(frames):
                frame = frames[index]
                thumb.setFrame(frame.path, tr("整张打码") if frame.status == "pixelated" else "")
            thumb.setVisible(index < len(frames))

    def setLoading(self):
        self.titleLabel.setText(tr("出错时的游戏画面"))
        self.switch.hide()
        for thumb in (self.big, *self.small):
            thumb.hide()
        self.placeholder.show()
        self.placeholderIcon.hide()
        self.ring.show()
        self.ring.start()
        self.placeholderLabel.setText(tr("正在遮挡截图里的 UID…"))
        self.captionLabel.setText("")
        self.update()

    def setFrames(self, frames, *, checked=True, locked=False, unavailable=False):
        self.ring.stop()
        self.ring.hide()
        self.captionIcon.hide()
        if not frames:
            self.titleLabel.setText(tr("出错时的游戏画面"))
            self.switch.hide()
            for thumb in (self.big, *self.small):
                thumb.hide()
            self.placeholder.show()
            level = NoticeEvent.DEGRADED.level if unavailable else NoticeLevel.INFO
            self.placeholderIcon.setIcon(NoticeStrip.ICONS[level.value])
            self.placeholderIcon.show()
            if unavailable:
                self.placeholderLabel.setText(tr("截图不可用"))
            elif locked and not checked:
                self.placeholderLabel.setText(tr("这份报告未附带截图。"))
            else:
                self.placeholderLabel.setText(tr("这次运行没有保存游戏画面"))
            self.captionLabel.setText("")
            self.update()
            return
        self.titleLabel.setText(tr("出错时的游戏画面（{count} 张）").format(count=len(frames)))
        self.switch.show()
        self.switch.blockSignals(True)
        self.switch.setChecked(checked)
        self.switch.blockSignals(False)
        self.switch.setEnabled(not locked)
        self.switch.setAccessibleName(tr("附带出错时的游戏画面"))
        self._showThumbs(frames)
        pixelated = sum(frame.status == "pixelated" for frame in frames)
        caption = (tr("UID 和个人资料已遮挡，点图可以放大检查。有 {count} 张和登录有关或没能识别文字，整张打了码。").format(count=pixelated)
                   if pixelated else tr("UID 和个人资料已遮挡，点图可以放大检查。"))
        if unavailable:
            caption = tr("部分截图不可用，只能附带预览中的画面。") + "\n" + caption
        self._caption = caption
        self._captionWarning = bool(pixelated or unavailable)
        self._toggled(checked)
        self.update()

    def _toggled(self, checked):
        for thumb in (self.big, *self.small):
            thumb.setDimmed(not checked)
        self.captionIcon.setVisible(checked and self._captionWarning)
        self.captionLabel.setText(self._caption if checked else tr("这份报告未附带截图。"))
        self.toggled.emit(checked)

    def checked(self):
        return self.switch.isVisible() and self.switch.isChecked()


class _RunSummary(QWidget):
    """左上：这次运行是什么、什么时候、结果和原因。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.dot = StatusDot(self)
        self.titleLabel = ElidedLabel(self, size=15)
        self.titleLabel.setFont(style.strong(15))
        self.pill = Pill(self, height=22)
        self.metaLabel = secondary(ElidedLabel(self, size=12))
        self.reasonLabel = ElidedLabel(self, size=12)
        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(8)
        head.addWidget(self.dot)
        head.addWidget(self.titleLabel, 1)
        head.addWidget(self.pill)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        layout.addLayout(head)
        layout.addWidget(self.metaLabel)
        layout.addWidget(self.reasonLabel)

    def setRun(self, entry):
        if entry is None:
            self.titleLabel.setFullText(tr("这次运行"))
            self.dot.setStatus("waiting")
            self.pill.hide()
            self.metaLabel.setFullText("")
            self.reasonLabel.hide()
            return
        self.titleLabel.setFullText(entry.title)
        self.dot.setStatus(entry.status)
        tone = RUN_TONES.get(entry.status, "neutral")
        self.pill.setPill(run_text(entry.status), tone, evernight=is_evernight())
        self.pill.setVisible(bool(run_text(entry.status)))
        ended = entry.started_at + timedelta(seconds=entry.seconds) if entry.seconds is not None else None
        span = entry.started_at.strftime("%m-%d %H:%M") + (f" – {ended:%H:%M}" if ended else "")
        duration = tr("用时 {time}").format(time=format_duration(entry.seconds)) if entry.seconds else ""
        self.metaLabel.setFullText(" · ".join(filter(None, (span, duration, entry.trigger_text))))
        self.reasonLabel.setFullText(entry.reason or "")
        color = style.status_line(tone if tone in ("error", "warning") else "neutral")
        self.reasonLabel.setTextColor(color, color)
        self.reasonLabel.setVisible(bool(entry.reason))


class _SuccessPanel(QWidget):
    """报完以后：编号、复制和下一步该做什么。"""
    copyClicked = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.mascot = QLabel(self)
        self.titleLabel = SubtitleLabel(self)
        self.codeCaption = secondary(CaptionLabel(tr("诊断编号"), self))
        self.codeLabel = QLabel(self)
        self.codeLabel.setFont(style.mono(26, QFont.Weight.DemiBold))
        self.codeLabel.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.copyButton = PushButton(FIF.COPY, tr("复制编号"), self)
        self.copyButton.clicked.connect(self.copyClicked)
        self.hintLabel = BodyLabel(tr("如需反馈，带上这个编号，我们就能找到这次的记录。"), self)
        self.hintLabel.setWordWrap(True)
        self.skippedLabel = NoticeStrip(self, kind=NoticeEvent.PARTIAL.level.value)
        self.skippedLabel.setText(_skipped_text())
        code = QHBoxLayout()
        code.setContentsMargins(0, 0, 0, 0)
        code.setSpacing(14)
        code.addWidget(self.codeLabel)
        code.addWidget(self.copyButton, 0, Qt.AlignmentFlag.AlignVCenter)
        code.addStretch(1)
        text = QVBoxLayout()
        text.setContentsMargins(0, 0, 0, 0)
        text.setSpacing(6)
        text.addLayout(_notice_line(self.titleLabel, NoticeEvent.COMPLETED.level))
        text.addSpacing(4)
        text.addWidget(self.codeCaption)
        text.addLayout(code)
        text.addSpacing(4)
        text.addWidget(self.hintLabel)
        text.addWidget(self.skippedLabel)
        text.addSpacing(24)
        text.addStretch(1)
        # 小人站在按钮栏上沿，和其他提示对话框一样。
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(24)
        row.addLayout(text, 1)
        row.addWidget(self.mascot, 0, Qt.AlignmentFlag.AlignBottom)

    def setResult(self, code, *, again=False, skipped=False):
        ratio = self.devicePixelRatioF() or 1.0
        self.mascot.setPixmap(load_mascot(Mascot.OK, 132, ratio, evernight=is_evernight()))
        self.titleLabel.setText(_sent_title(again))
        self.codeLabel.setText(code)
        self.codeLabel.setAccessibleName(tr("诊断编号 {code}").format(code=code))
        self.skippedLabel.setVisible(skipped)


class ReportDialog(MessageBoxBase):
    """对着一次运行：先在后台整理和遮挡，用户看过内容后点「一键上报」。"""

    def __init__(self, window, controller, run_id, entry=None):
        super().__init__(window)
        self.controller, self.run_id, self.draft = controller, run_id, None
        self.state = None
        self._exporting = False
        self._attempted = False   # 点过一次「一键上报」后包已打好，重试时内容不能再改
        self.widget.setFixedWidth(min(DIALOG_WIDTH, max(560, window.width() - 48)))
        self.titleLabel = SubtitleLabel(tr("上报问题"), self.widget)
        self.introLabel = secondary(BodyLabel(
            tr("把这次运行的日志、电脑信息和出错时的游戏画面发给开发者，不用再截图日志。"), self.widget))
        self.introLabel.setWordWrap(True)

        self.runSummary = _RunSummary(self.widget)
        self.runSummary.setRun(entry)
        self.contentsLabel = _section(tr("会发送这些内容"), self.widget)
        self.logRow = _ContentRow(FIF.DOCUMENT, tr("运行日志"), tr("这次运行的全部记录和诊断详情"), self.widget)
        self.envRow = _ContentRow(FIF.APPLICATION, tr("电脑和小助手信息"), tr("正在读取…"), self.widget)
        self.noteLabel = _section(tr("补充说明（选填）"), self.widget)
        self.countLabel = secondary(CaptionLabel(f"0/{NOTE_LIMIT}", self.widget))
        self.noteEdit = PlainTextEdit(self.widget)
        self.noteEdit.setPlaceholderText(tr("比如卡在了哪个界面、以前能不能正常用。不要填 QQ 号或手机号。"))
        self.noteEdit.setFixedHeight(68)
        self.noteEdit.textChanged.connect(self._noteChanged)
        noteHead = QHBoxLayout()
        noteHead.setContentsMargins(0, 0, 0, 0)
        noteHead.addWidget(self.noteLabel)
        noteHead.addStretch(1)
        noteHead.addWidget(self.countLabel)
        self.privacyLabel = secondary(CaptionLabel(
            tr("不包含账号密码和手机号，账号名、文件路径会换成星号；游戏画面遮了 UID 和个人资料，介意的话可以不附带。"
               "上报的内容只有开发者能看到，日志和截图一般保存 30 天。"), self.widget))
        self.privacyLabel.setWordWrap(True)
        left = QVBoxLayout()
        left.setContentsMargins(0, 0, 0, 0)
        left.setSpacing(6)
        left.addWidget(self.runSummary)
        left.addSpacing(6)
        left.addWidget(self.contentsLabel)
        left.addWidget(self.logRow)
        left.addSpacing(2)
        left.addWidget(self.envRow)
        left.addSpacing(6)
        left.addLayout(noteHead)
        left.addWidget(self.noteEdit)
        left.addSpacing(2)
        left.addLayout(_notice_line(self.privacyLabel, NoticeLevel.INFO))
        left.addStretch(1)
        self.frames = _FramesPanel(self.widget)
        self.body = QWidget(self.widget)
        columns = QHBoxLayout(self.body)
        columns.setContentsMargins(0, 0, 0, 0)
        columns.setSpacing(24)
        columns.addLayout(left, 1)
        columns.addWidget(self.frames)
        self.notice = NoticeStrip(self.widget)
        self.notice.hide()
        self.success = _SuccessPanel(self.widget)
        self.success.copyClicked.connect(lambda: copy_code(self, self.success.codeLabel.text()))
        self.success.hide()
        for widget in (self.titleLabel, self.introLabel, self.notice, self.body, self.success):
            self.viewLayout.addWidget(widget)

        self.exportButton = PushButton(tr("导出排查包"), self.buttonGroup)
        self.exportButton.clicked.connect(self._export)
        self.buttonLayout.insertWidget(0, self.exportButton, 1, Qt.AlignmentFlag.AlignVCenter)
        style_primary(self.yesButton, is_evernight())
        self.cancelButton.setText(tr("取消"))

        controller.dialog = self
        for signal, slot in self._connections():
            signal.connect(slot)
        sending = controller.sending
        if sending is not None and sending.draft.run_id == run_id:
            self._attempted = True
            self._showDraft(sending.draft, sending)
            self._setState("sending")
            self._progress(run_id, *controller.lastProgress)
        else:
            self._setState("loading")
            controller.prepare(run_id)

    def _connections(self):
        c = self.controller
        return ((c.prepared, self._prepared), (c.prepareFailed, self._prepareFailed), (c.progress, self._progress),
                (c.submitted, self._submitted), (c.submitFailed, self._submitFailed))

    def done(self, code):
        if self.controller.dialog is self:
            self.controller.dialog = None
            for signal, slot in self._connections():
                signal.disconnect(slot)
        super().done(code)

    # 状态 ---------------------------------------------------------------

    def _setState(self, state):
        self.state = state
        finished = state in ("done", "sent")
        for widget in (self.titleLabel, self.introLabel, self.body):
            widget.setVisible(not finished)
        self.success.setVisible(finished)
        self.viewLayout.setContentsMargins(24, 24, 24, 0 if finished else 24)
        self.exportButton.setVisible(not finished)
        self.cancelButton.setVisible(not finished)
        self.cancelButton.setText(tr("关闭") if state == "sending" else tr("取消"))
        locked = state == "sending" or self._attempted or (self.draft is not None and self.draft.pending is not None)
        self.noteEdit.setEnabled(not locked and state not in ("loading", "unavailable"))
        self.frames.switch.setEnabled(not locked)
        self.yesButton.setEnabled(state in ("ready", "failed", "done", "sent"))
        self.yesButton.setText({"done": tr("完成"), "sent": tr("完成"), "failed": tr("重试"),
                                "sending": tr("正在上报…")}.get(state, tr("一键上报")))
        if state == "sending":
            self._notice(tr("关掉窗口也会接着上报，传完会提示编号。"), NoticeEvent.IN_PROGRESS.level)
        elif state == "ready" and self.draft.pending is not None:
            # 只恢复了待发包，用户点击上报后才会重新发送。
            self._notice(tr("上次上报未完成。点击「{action}」继续发送同一份报告。").format(action=self.yesButton.text()),
                         NoticeEvent.FAILED.level)
        elif state not in ("failed", "unavailable"):
            self.notice.hide()
            self.introLabel.setVisible(not finished)

    def _notice(self, text, level):
        # 提示条顶替开头那句说明，免得对话框比最小窗口还高。
        self.notice.setKind(level.value, is_evernight())
        self.notice.setText(text)
        self.notice.show()
        self.introLabel.hide()

    def _showDraft(self, draft, sending=None):
        self.draft = draft
        self.envRow.setSummary(environment_text(draft.environment))
        options = draft.pending or sending
        if options is not None:
            self.noteEdit.setPlainText(getattr(options, "note", "") or "")
        self.frames.setFrames(draft.frames, checked=options.include_frames if options is not None else True,
                              locked=options is not None, unavailable=draft.frames_unavailable)

    # 后台结果 ------------------------------------------------------------

    def _prepared(self, run_id, draft):
        if run_id != self.run_id or self.state != "loading":
            return
        self._showDraft(draft)
        if draft.sent is not None:
            self.success.setResult(draft.sent.code, again=True, skipped=bool(draft.sent.frames_skipped))
            self._setState("sent")
        else:
            self._setState("ready")

    def _prepareFailed(self, run_id, problem):
        if run_id != self.run_id:
            return
        self.envRow.setSummary(tr("读不到电脑信息"))
        self.frames.setFrames(())
        self.frames.placeholder.hide()
        self._setState("unavailable")
        self._notice(problem_text(problem, preparing=True), NoticeEvent.FAILED.level)

    def _progress(self, run_id, done, total):
        if run_id == self.run_id and self.state == "sending" and total:
            self.yesButton.setText(tr("正在上报（{done}/{total}）").format(done=done, total=total))

    def _submitted(self, run_id, result):
        if run_id != self.run_id:
            return
        self.success.setResult(result.code, again=bool(result.already), skipped=bool(result.frames_skipped))
        self._setState("done")

    def _submitFailed(self, run_id, problem):
        if run_id != self.run_id:
            return
        self._setState("failed")
        self._notice(problem_text(problem), NoticeEvent.FAILED.level)

    # 操作 ---------------------------------------------------------------

    def validate(self):
        if self.state in ("done", "sent"):
            return True
        if self.state in ("ready", "failed") and self.draft is not None:
            note = self.noteEdit.toPlainText().strip()[:NOTE_LIMIT]
            if self.controller.submit(self.draft, self.frames.checked(), note):
                self._attempted = True
                self._setState("sending")
        return False

    def _noteChanged(self):
        text = self.noteEdit.toPlainText()
        if len(text) > NOTE_LIMIT:
            cursor = self.noteEdit.textCursor()
            self.noteEdit.setPlainText(text[:NOTE_LIMIT])
            cursor.setPosition(min(cursor.position(), NOTE_LIMIT))
            self.noteEdit.setTextCursor(cursor)
            return
        self.countLabel.setText(f"{len(text)}/{NOTE_LIMIT}")

    def _export(self):
        if self._exporting:
            return
        path, _ = QFileDialog.getSaveFileName(self, tr("导出排查包"), "March7th-diagnostics.zip", "ZIP (*.zip)")
        if not path:
            show_diagnostic_result(self.window(), path)
            return
        self._exporting = True
        self.exportButton.setEnabled(False)
        self.exportButton.setText(tr("正在导出…"))
        signals = _ExportSignals()
        signals.done.connect(self._exported)

        def work():
            try:
                from utils import data_backup
                skipped = data_backup.diagnostics(path)
            except Exception as error:
                signals.done.emit(path, str(error) or type(error).__name__, 0)
            else:
                signals.done.emit(path, "", skipped)

        self._exportSignals = signals
        QThreadPool.globalInstance().start(work)

    def _exported(self, path, error, skipped):
        self._exporting = False
        self.exportButton.setEnabled(True)
        self.exportButton.setText(tr("导出排查包"))
        show_diagnostic_result(self.window(), path, error, skipped)


class _ExportSignals(QObject):
    done = Signal(str, str, int)
