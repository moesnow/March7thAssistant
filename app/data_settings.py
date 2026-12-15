"""Data and backup controls for the existing desktop settings page."""
from pathlib import Path

from PySide6.QtCore import QObject, QThreadPool, Qt, QUrl, Signal, Slot
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QFileDialog
from qfluentwidgets import (FluentIcon as FIF, InfoBar, InfoBarPosition, MessageBox, PushButton,
                            PushSettingCard)

from app.common.mascot import Mascot
from app.common.notice import NoticeEvent
from app.components.mascot_dialog import add_mascot
from app.components.notice_bar import show_notice
from module.localization import tr
from utils import data_backup, data_migration, paths


def open_data(parent):
    folder = Path(paths.data_dir())
    try:
        folder.mkdir(parents=True, exist_ok=True)
        if QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder))):
            return
        reason = str(folder)
    except OSError as exc:
        reason = str(exc)
    show_notice(NoticeEvent.FAILED.level, reason, title=tr("无法打开数据文件夹"), parent=parent)


def show_migration(window, result):
    status = result["status"]
    options = dict(parent=window, position=InfoBarPosition.TOP, duration=-1, orient=Qt.Vertical)
    if status == "success":
        bar = show_notice(NoticeEvent.COMPLETED.level,
                          tr("设置、账号、流程编排和记录现在都保存在这个文件夹里，迁移前的副本在 userdata\\backup。"),
                          title=tr("数据已移到 userdata 文件夹"), **options)
        button = PushButton(tr("打开文件夹"), bar)
        button.clicked.connect(lambda: open_data(window))
        bar.addWidget(button)
        bar.adjustSize()
    elif status == "pending":
        labels = {paths.LOGS: tr("日志"), paths.SCREENSHOTS: tr("截图"), "browser": tr("云游戏浏览器数据")}
        items = "、".join(labels.get(s, s) for s in result["pending"])
        bar = show_notice(NoticeEvent.RETRYING.level, tr("{items}暂时沿用原位置，下次启动会再试。").format(items=items),
                          title=tr("部分数据还在原来的位置"), **options)
    elif status == "recovery_pending":
        bar = show_notice(NoticeEvent.UNSAFE_TO_CONTINUE.level, result["reason"] + "\n" + result["backup_dir"],
                          title=tr(data_migration.recovery_instruction()), **options)
    elif status == "attention":
        event = NoticeEvent.PARTIAL if result.get("migrated") else NoticeEvent.FAILED
        bar = show_notice(event.level, paths.data_dir() + "\n" + result["reason"],
                          title=tr("数据操作没有完成"), **options)
    elif status in ("failed", "deferred"):
        reason = result["reason"]
        if reason in data_migration.REASONS.values():
            reason = tr(reason)
        bar = show_notice(NoticeEvent.RETRYING.level,
                          tr("这次继续使用原来的位置，下次启动会再试。原因：{reason}").format(reason=reason),
                          title=tr("数据迁移没有完成"), **options)
    else:
        return
    data_migration.acknowledge()
    return bar


def build_data_cards(owner, parent):
    owner.folderCard = PushSettingCard(tr("打开文件夹"), FIF.FOLDER, tr("数据文件夹"), paths.data_dir())
    owner.backupCard = PushSettingCard(tr("备份到文件"), FIF.SAVE, tr("备份数据"),
        tr("把设置、账号、流程编排和各种记录打包成一个 zip 文件，不含日志和云游戏浏览器数据"))
    owner.restoreCard = PushSettingCard(tr("选择备份文件"), FIF.HISTORY, tr("从备份恢复"),
        tr("恢复前会自动备份当前数据，恢复后需要重启小助手"))
    owner.importCard = PushSettingCard(tr("选择文件夹"), FIF.FOLDER_ADD, tr("从旧版文件夹导入"),
        tr("选择以前的小助手文件夹，把其中的设置、账号、流程编排和记录复制过来，导入前会自动备份当前数据"))
    owner.diagnosticCard = PushSettingCard(tr("导出"), FIF.DOCUMENT, tr("导出排查包"),
        tr("导出脱敏设置、最近运行和最近失败的日志、失败记录与截图，以及崩溃、配置和桌面分身日志。分享前请检查截图。"))
    for card in (owner.folderCard, owner.backupCard, owner.restoreCard, owner.importCard, owner.diagnosticCard):
        card.hBoxLayout.setStretch(2, 1)
        card.hBoxLayout.setStretch(4, 0)
        card.vBoxLayout.setAlignment(card.contentLabel, Qt.AlignmentFlag(0))
        card.contentLabel.setWordWrap(True)
        card.setParent(parent)
    owner.folderCard.contentLabel.setToolTip(paths.data_dir())
    owner.folderCard.clicked.connect(lambda: open_data(parent.window()))
    owner.backupCard.clicked.connect(lambda: save_data(parent))
    export = _DiagnosticExport(owner.diagnosticCard)
    owner.diagnosticCard.clicked.connect(export.start)
    owner.restoreCard.clicked.connect(lambda: restore_data(parent, False))
    owner.importCard.clicked.connect(lambda: restore_data(parent, True))


def show_diagnostic_result(window, path, error="", skipped=0):
    """反馈对话框和设置页共用同一份排查包结果提示。"""
    from app.components.update_notice import show_update_notice as show_notice

    if error:
        show_notice(NoticeEvent.FAILED.level, error, title=tr("文件保存失败"), parent=window)
    elif not path:
        show_notice(NoticeEvent.USER_STOPPED.level, tr("已取消导出排查包"), parent=window)
    elif skipped:
        show_notice(NoticeEvent.PARTIAL.level, path, title=tr("排查包已保存，部分截图未能导出"),
                    duration=-1, parent=window)
    else:
        show_notice(NoticeEvent.COMPLETED.level, path, title=tr("文件已保存"), parent=window)


class _DiagnosticExport(QObject):
    """截图识别和日志脱敏放到工作线程，页面销毁时自动断开结果通知。"""

    class Signals(QObject):
        done = Signal(str, str, int)

    @Slot()
    def start(self):
        card = self.parent()
        if not card.isEnabled():
            return
        path, _ = QFileDialog.getSaveFileName(card, tr("导出排查包"), "March7th-diagnostics.zip", "ZIP (*.zip)")
        if not path:
            show_diagnostic_result(card.window(), path)
            return
        card.setEnabled(False)
        card.button.setText(tr("正在导出…"))
        signals = self.Signals()
        signals.done.connect(self._finished)

        def work():
            try:
                skipped = data_backup.diagnostics(path)
            except Exception as exc:
                signals.done.emit(path, str(exc) or type(exc).__name__, 0)
            else:
                signals.done.emit(path, "", skipped)

        QThreadPool.globalInstance().start(work)

    @Slot(str, str, int)
    def _finished(self, path, error, skipped):
        card = self.parent()
        card.setEnabled(True)
        card.button.setText(tr("导出"))
        show_diagnostic_result(card.window(), path, error, skipped)


def save_data(parent):
    path, _ = QFileDialog.getSaveFileName(parent, tr("备份数据"), "March7th-backup.zip", "ZIP (*.zip)")
    if path:
        try:
            data_backup.backup(path)
        except Exception as exc:
            show_notice(NoticeEvent.FAILED.level, str(exc), title=tr("文件保存失败"), parent=parent.window())
        else:
            show_notice(NoticeEvent.COMPLETED.level, path, title=tr("文件已保存"), parent=parent.window())


def restore_data(parent, importing):
    window = parent.window()
    running = getattr(window, "runController", None)
    if running and running.isTaskRunning():
        show_notice(NoticeEvent.UNSAFE_TO_CONTINUE.level, "", title=tr("请先停止正在运行的任务"), parent=window)
        return
    if importing:
        path = QFileDialog.getExistingDirectory(parent, tr("从旧版文件夹导入"))
    else:
        path, _ = QFileDialog.getOpenFileName(parent, tr("选择备份文件"), "", "ZIP (*.zip)")
    if not path:
        return
    try:
        (data_backup.import_folder if importing else data_backup.restore)(path)
    except data_backup.RecoveryPendingError as exc:
        from module.config import cfg
        cfg.writes_suspended = True
        show_notice(NoticeEvent.UNSAFE_TO_CONTINUE.level, str(exc),
                    title=tr(data_migration.recovery_instruction()), duration=-1, parent=window)
    except data_backup.TaskRunningError:
        show_notice(NoticeEvent.UNSAFE_TO_CONTINUE.level, "", title=tr("请先停止正在运行的任务"), parent=window)
    except Exception as exc:
        show_notice(NoticeEvent.FAILED.level, str(exc), title=tr("数据操作没有完成"), duration=-1, parent=window)
    else:
        from module.config import cfg
        # Prevent the old in-memory settings/window geometry from overwriting restored bytes on exit.
        cfg.writes_suspended = True
        message = MessageBox(tr("数据已导入") if importing else tr("数据已恢复"),
                             tr("请重新启动小助手以使用这份数据。"), window)
        message.yesButton.setText(tr("关闭小助手"))
        message.cancelButton.hide()
        add_mascot(message, Mascot.STAMP, level=NoticeEvent.COMPLETED.level)
        message.exec()
        window.quitApp()
