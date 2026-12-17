from __future__ import annotations

import os
import subprocess
import traceback
from datetime import datetime

from PySide6.QtCore import QThread, QTimer, QUrl, Qt, Signal
from PySide6.QtGui import QCloseEvent, QDesktopServices
from PySide6.QtWidgets import QHBoxLayout
from qfluentwidgets import BodyLabel, IndeterminateProgressBar, MessageBoxBase, PlainTextEdit, PrimaryPushButton, ProgressBar, PushButton, StateToolTip, SubtitleLabel

from app.common.icon import NoticeIcon
from app.common.notice import NoticeEvent, NoticeLevel
from app.components.update_notice import UpdateNoticeStrip
from module.localization import tr
from module.logger import log
from utils import paths
from utils.desktop_twin import in_desktop_twin
from module.update.downloader import DownloadRecovery, format_size as _format_size
from module.update.version_check import (
    OFFICIAL_DOWNLOAD_URL,
    is_macos_bundle_update_supported,
    supports_in_app_update,
)
from module.update.update_engine import (
    UpdateCancelledError,
    UpdateEngine,
    UpdateError,
    UpdateProgress,
    UpdateStage,
    build_independent_process_env,
)


class ClickableStateToolTip(StateToolTip):
    clicked = Signal()

    def __init__(self, title, content, parent):
        super().__init__(title, content, parent)
        self.notice_icon = NoticeIcon(UpdateNoticeStrip.ICONS["info"], self)
        self.notice_icon.move(11, 10)
        self.notice_icon.hide()

    def setNotice(self, level: NoticeLevel, title: str, content: str):
        self.setTitle(title)
        self.setContent(content)
        self.setFixedWidth(max(self.titleLabel.width(), self.contentLabel.width()) + 56)
        self.move(self.parent().width() - self.width() - 24, self.y())
        if level == NoticeLevel.INFO:
            self.notice_icon.hide()
            if not self.rotateTimer.isActive():
                self.rotateTimer.start()
        else:
            # setState(True) 会自动关闭提示，准备就绪后仍需保留点击安装的入口。
            self.rotateTimer.stop()
            text_color = self.titleLabel.palette().color(self.titleLabel.foregroundRole())
            self.notice_icon.setIcon(UpdateNoticeStrip.tooltip_icon(level, text_color))
            self.notice_icon.show()
        self.update()

    def paintEvent(self, event):
        if self.notice_icon.isHidden():
            super().paintEvent(event)

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        if event.button() == Qt.LeftButton:
            self.clicked.emit()


class UpdatePrepareWorker(QThread):
    progressChanged = Signal(object)
    recoveryStarted = Signal(object)
    logWritten = Signal(str, str)
    prepared = Signal(str, str)
    cancelled = Signal()
    failed = Signal(str)
    noUpdate = Signal(str)

    def __init__(
        self,
        download_url: str | None,
        file_name: str | None,
        sha256: str | None = None,
        parent=None,
        *,
        expected_version: str | None = None,
    ):
        super().__init__(parent)
        self.download_url = download_url
        self.file_name = file_name
        self.sha256 = sha256
        self.expected_version = expected_version
        self.engine = None
        self._cancel_requested = False
        self._prepared_session_lease = None

    def take_session_lease(self):
        lease = self._prepared_session_lease
        self._prepared_session_lease = None
        return lease

    def release_session_lease(self):
        lease = self._prepared_session_lease
        self._prepared_session_lease = None
        if lease is not None:
            lease.release()

    def _on_progress(self, progress: UpdateProgress):
        self.progressChanged.emit(progress)

    def _on_log(self, level: str, message: str):
        self.logWritten.emit(level, message)

    def cancel(self):
        self._cancel_requested = True
        if self.engine is not None:
            self.engine.request_cancel()

    def run(self):
        try:
            if is_macos_bundle_update_supported():
                from module.update.macos_updater import MacOSUpdateEngine

                engine = MacOSUpdateEngine(
                    progress_callback=self._on_progress,
                    recovery_callback=self.recoveryStarted.emit,
                    log_callback=self._on_log,
                    expected_version=self.expected_version,
                    interactive=True,
                )
            else:
                engine = UpdateEngine(
                    progress_callback=self._on_progress,
                    recovery_callback=self.recoveryStarted.emit,
                    log_callback=self._on_log,
                    checksum_in_subprocess=True,
                )
            self.engine = engine
            if self.download_url and self.file_name:
                engine.set_package(self.download_url, self.file_name, self.sha256)

            if self._cancel_requested:
                engine.request_cancel()

            if not engine.prepare_update():
                if hasattr(engine, "release_session_lease"):
                    engine.release_session_lease()
                if self._cancel_requested:
                    self.cancelled.emit()
                    return
                self.noUpdate.emit(tr("当前已是最新版本"))
                return

            if self._cancel_requested:
                if hasattr(engine, "_cleanup_current_session"):
                    engine._cleanup_current_session()
                elif hasattr(engine, "release_session_lease"):
                    engine.release_session_lease()
                self.cancelled.emit()
                return

            if hasattr(engine, "take_session_lease"):
                self._prepared_session_lease = engine.take_session_lease()
            self.prepared.emit(engine.file_name or "", engine.extract_folder_path or "")
        except UpdateCancelledError:
            self.cancelled.emit()
        except UpdateError as e:
            message = str(e) or tr("更新失败")
            self.failed.emit(message)
        except Exception as e:
            self.logWritten.emit("error", traceback.format_exc())
            self.failed.emit(str(e) or tr("更新失败"))
        finally:
            if self.engine is not None and hasattr(self.engine, "release_session_lease"):
                self.engine.release_session_lease()
            self.engine = None


class UpdaterWindow(MessageBoxBase):
    def __init__(
        self,
        main_window,
        download_url: str | None,
        file_name: str | None,
        sha256: str | None = None,
        *,
        expected_version: str | None = None,
    ):
        super().__init__(parent=main_window)
        self.main_window = main_window
        self.download_url = download_url
        self.file_name = file_name
        self.sha256 = sha256
        self.expected_version = expected_version
        self.worker: UpdatePrepareWorker | None = None
        self.background_tooltip: ClickableStateToolTip | None = None
        self.is_running = False
        self._cancel_requested = False
        self._is_in_background = False
        self._awaiting_install = False
        self._prepared_file_name: str | None = None
        self._prepared_extract_folder_path: str | None = None
        self._session_lease = None
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self.setWindowModality(Qt.NonModal)
        self._init_ui()
        self._start_update()

    def _init_ui(self):
        self.widget.setFixedSize(720, 500)

        # 隐藏 MessageBoxBase 默认按钮区域，使用自定义按钮
        self.buttonGroup.hide()

        self.viewLayout.setContentsMargins(20, 20, 20, 20)
        self.viewLayout.setSpacing(12)

        self.title_label = SubtitleLabel(tr("正在准备更新"), self.widget)

        self.status = UpdateNoticeStrip(self.widget)
        self._set_status(NoticeEvent.IN_PROGRESS, tr("即将开始下载和安装新版本"))

        self.indeterminate_bar = IndeterminateProgressBar(self.widget)

        self.progress_bar = ProgressBar(self.widget)
        self.progress_bar.setTextVisible(True)
        self.progress_bar.setVisible(False)

        self.detail_label = BodyLabel("", self.widget)
        self.detail_label.setWordWrap(True)

        self.log_edit = PlainTextEdit(self.widget)
        self.log_edit.setReadOnly(True)
        self.log_edit.setPlaceholderText(tr("更新日志会显示在这里"))

        self.button_layout = QHBoxLayout()
        self.button_layout.addStretch(1)

        self.install_button = PrimaryPushButton(tr("开始安装"), self.widget)
        self.install_button.setVisible(False)
        self.install_button.clicked.connect(self._start_install)

        self.retry_button = PrimaryPushButton(tr("重试"), self.widget)
        self.retry_button.setVisible(False)
        self.retry_button.clicked.connect(self._start_update)

        self.background_button = PushButton(tr("后台更新"), self.widget)
        self.background_button.clicked.connect(self._send_to_background)

        self.close_button = PushButton(tr("关闭"), self.widget)
        self.close_button.clicked.connect(self._handle_close_clicked)

        self.button_layout.addWidget(self.install_button)
        self.button_layout.addWidget(self.retry_button)
        self.button_layout.addWidget(self.background_button)
        self.button_layout.addWidget(self.close_button)

        self.viewLayout.addWidget(self.title_label)
        self.viewLayout.addWidget(self.status)
        self.viewLayout.addWidget(self.indeterminate_bar)
        self.viewLayout.addWidget(self.progress_bar)
        self.viewLayout.addWidget(self.detail_label)
        self.viewLayout.addWidget(self.log_edit, 1)
        self.viewLayout.addLayout(self.button_layout)

        self.install_button.setMinimumWidth(96)
        self.retry_button.setMinimumWidth(96)
        self.background_button.setMinimumWidth(96)
        self.close_button.setMinimumWidth(96)

    def _set_status(self, event: NoticeEvent, text: str, *, background_text: str = ""):
        self._status_level = event.level
        self.status.setKind(event.level.value)
        self.status.setText(text)
        if self.background_tooltip is not None:
            title = self.title_label.text() if self._awaiting_install else tr("后台更新中")
            self.background_tooltip.setNotice(event.level, title, background_text or text)

    def _set_indeterminate(self, indeterminate: bool):
        self.indeterminate_bar.setVisible(indeterminate)
        self.progress_bar.setVisible(not indeterminate)
        if indeterminate:
            self.indeterminate_bar.start()
        else:
            self.indeterminate_bar.stop()

    def _append_log(self, level: str, message: str):
        timestamp = datetime.now().strftime("%H:%M:%S")
        prefix = level.upper()
        self.log_edit.appendPlainText(f"[{timestamp}] {prefix} {message}")
        scrollbar = self.log_edit.verticalScrollBar()
        scrollbar.setValue(scrollbar.maximum())

    def _set_running_state(self, running: bool):
        self.is_running = running
        self.install_button.setVisible(self._awaiting_install)
        self.install_button.setEnabled(self._awaiting_install)
        self.retry_button.setVisible(not running and not self._awaiting_install)
        self.retry_button.setEnabled(not running and not self._awaiting_install)
        self.background_button.setVisible(running)
        self.background_button.setEnabled(running)
        self.close_button.setEnabled(True)
        self.close_button.setText(tr("取消") if running else tr("关闭"))

    def _format_progress_detail(self, progress: UpdateProgress) -> str:
        if progress.indeterminate or not progress.total:
            return progress.message

        current = max(0, progress.current or 0)
        total = max(1, progress.total)
        if progress.stage == UpdateStage.COVER:
            percent = min(100, int(current * 100 / total))
            return f"{progress.message} {percent}%"

        return f"{progress.message} {_format_size(current)} / {_format_size(total)}"

    def _build_background_tooltip_content(self, base_text: str) -> str:
        hint = tr("点击此处可重新打开更新窗口")
        return base_text if base_text else hint

    def _close_background_tooltip(self):
        if self.background_tooltip is None:
            return

        self.background_tooltip.close()
        self.background_tooltip.deleteLater()
        self.background_tooltip = None

    def _show_background_tooltip(self):
        parent = self.main_window if self.main_window is not None else self.window()
        tooltip_content = self._build_background_tooltip_content(self.status.textLabel.text())

        if self.background_tooltip is None:
            self.background_tooltip = ClickableStateToolTip(
                tr("后台更新中"),
                tooltip_content,
                parent,
            )
            self.background_tooltip.closeButton.setVisible(False)
            self.background_tooltip.clicked.connect(self.restore_from_background)
            self.background_tooltip.setCursor(Qt.PointingHandCursor)
            self.background_tooltip.move(self.background_tooltip.getSuitablePos())
        self.background_tooltip.setNotice(self._status_level, tr("后台更新中"), tooltip_content)
        self.background_tooltip.show()

    def restore_from_background(self):
        self._is_in_background = False
        self._close_background_tooltip()
        self.showNormal()
        self.show()
        self.raise_()
        self.activateWindow()

    def _handle_close_clicked(self):
        if self.is_running:
            self._request_cancel()
            return

        self.close()

    def _send_to_background(self):
        if not self.is_running:
            return

        self._is_in_background = True
        self._show_background_tooltip()
        self.hide()

    def _request_cancel(self):
        if not self.is_running or self._cancel_requested:
            return

        self._cancel_requested = True
        self.title_label.setText(tr("正在更新 March7th Assistant"))
        self._set_status(NoticeEvent.IN_PROGRESS, tr("已请求取消更新，正在等待当前步骤结束"))
        self.detail_label.setText("")
        self._set_indeterminate(True)
        self._append_log("warning", "已请求取消更新，正在等待当前步骤结束")

        if self.worker is not None:
            self.worker.cancel()

    def _release_session_lease(self, *, include_worker: bool = True):
        lease = getattr(self, "_session_lease", None)
        self._session_lease = None
        if lease is not None:
            lease.release()
        worker = getattr(self, "worker", None)
        if include_worker and worker is not None and hasattr(worker, "release_session_lease"):
            worker.release_session_lease()

    def _start_update(self):
        if self.worker is not None and self.worker.isRunning():
            return

        self._release_session_lease()
        self._cancel_requested = False
        self._is_in_background = False
        self._awaiting_install = False
        self._prepared_file_name = None
        self._prepared_extract_folder_path = None
        self._close_background_tooltip()
        self.showNormal()
        self.show()
        self.raise_()
        self.activateWindow()
        self._set_running_state(True)
        self.title_label.setText(tr("正在更新 March7th Assistant"))
        self._set_status(NoticeEvent.IN_PROGRESS, tr("请勿关闭此窗口，更新完成后会自动启动新版本"))
        self.detail_label.setText("")
        self._set_indeterminate(True)
        self.log_edit.clear()
        self._append_log("info", "更新任务已启动")

        self.worker = UpdatePrepareWorker(
            self.download_url,
            self.file_name,
            self.sha256,
            self,
            expected_version=self.expected_version,
        )
        self.worker.progressChanged.connect(self._on_progress_changed)
        self.worker.recoveryStarted.connect(self._on_download_recovery)
        self.worker.logWritten.connect(self._append_log)
        self.worker.prepared.connect(self._on_prepared)
        self.worker.cancelled.connect(self._on_cancelled)
        self.worker.failed.connect(self._on_failed)
        self.worker.noUpdate.connect(self._on_no_update)
        self.worker.start()

    def _on_download_recovery(self, recovery: DownloadRecovery):
        if self._cancel_requested:
            return
        event = NoticeEvent.RETRYING if recovery is DownloadRecovery.RETRY else NoticeEvent.DEGRADED
        self._set_status(event, recovery.message)
        self.detail_label.clear()
        self._set_indeterminate(True)

    def _on_progress_changed(self, progress: UpdateProgress):
        if self._cancel_requested:
            return

        detail = self._format_progress_detail(progress)
        self.title_label.setText(tr("正在更新 March7th Assistant"))
        self._set_status(NoticeEvent.IN_PROGRESS, progress.message, background_text=detail)

        if progress.indeterminate or not progress.total:
            self._set_indeterminate(True)
            self.detail_label.setText("")
            return

        self._set_indeterminate(False)
        self.progress_bar.setRange(0, 1000)
        current = max(0, progress.current or 0)
        total = max(1, progress.total)
        value = min(1000, int(current * 1000 / total))
        self.progress_bar.setValue(value)
        if progress.stage == UpdateStage.COVER:
            self.detail_label.setText(detail.rsplit(" ", 1)[-1])
        else:
            self.detail_label.setText(f"{_format_size(current)} / {_format_size(total)}")

    def _launch_helper(self, file_name: str, extract_folder_path: str):
        if not supports_in_app_update():
            raise RuntimeError(f"当前平台暂不支持自动更新，请前往官网 {OFFICIAL_DOWNLOAD_URL} 下载最新版本")

        start_minimized = bool(self.main_window is not None and self.main_window.is_minimized_to_tray())
        if is_macos_bundle_update_supported():
            from module.update.macos_updater import launch_macos_finalize_helper

            if not extract_folder_path:
                raise FileNotFoundError(tr("未找到已暂存的新版本应用包"))
            self._append_log("info", f"启动 macOS 更新安装器 (PID={os.getpid()})")
            launch_macos_finalize_helper(
                extract_folder_path,
                wait_pid=os.getpid(),
                start_minimized_to_tray=start_minimized,
                interactive=True,
                relaunch_app=True,
            )
            return

        source_file = paths.runtime_path(os.path.abspath("./March7th Updater.exe"))
        if not os.path.exists(source_file):
            raise FileNotFoundError(tr("未找到更新程序"))

        creationflags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        command = [source_file, "--mode", "finalize", "--wait-pid", str(os.getpid())]
        if start_minimized:
            command.append("--start-minimized-to-tray")
        command.extend(["--file-name", file_name])
        if extract_folder_path:
            command.extend(["--extract-folder-path", extract_folder_path])
        self._append_log("info", f"启动更新器: {' '.join(command)} (PID={os.getpid()})")
        subprocess.Popen(
            command,
            creationflags=creationflags,
            env=build_independent_process_env(),
            close_fds=True,
        )

    def _on_prepared(self, file_name: str, extract_folder_path: str):
        self._release_session_lease(include_worker=False)
        worker = getattr(self, "worker", None)
        if worker is not None and hasattr(worker, "take_session_lease"):
            self._session_lease = worker.take_session_lease()
        if self._cancel_requested:
            self._on_cancelled()
            return

        self._prepared_file_name = file_name
        self._prepared_extract_folder_path = extract_folder_path

        if not self._is_in_background:
            self._awaiting_install = True
            self._set_running_state(False)
            self._start_install()
            return

        self._awaiting_install = True
        self._set_running_state(False)
        self._set_indeterminate(False)
        self.progress_bar.setRange(0, 1)
        self.progress_bar.setValue(1)
        self.title_label.setText(tr("更新已准备完成"))
        self._set_status(
            NoticeEvent.COMPLETED, tr("更新包已下载并解压完成，点击“开始安装”后将关闭主程序并安装新版本"),
            background_text=tr("更新已准备完成，等待开始安装"),
        )
        self.detail_label.setText("")
        self._append_log("info", "更新已准备完成，等待开始安装")

    def _start_install(self):
        if not self._awaiting_install or not self._prepared_file_name:
            return

        twin_active = getattr(getattr(self.main_window, "toolsInterface", None), "desktopTwinActive", None)
        if in_desktop_twin() or (twin_active and twin_active()):
            self.title_label.setText(tr("更新已准备完成"))
            self._set_status(NoticeEvent.DEGRADED, tr("请先关闭桌面分身再安装更新"))
            self._set_indeterminate(False)
            self.progress_bar.setRange(0, 1)
            self.progress_bar.setValue(1)
            self.detail_label.clear()
            return
        try:
            self._launch_helper(
                self._prepared_file_name,
                self._prepared_extract_folder_path or "",
            )
        except Exception as e:
            self._on_failed(str(e) or tr("启动更新器失败"))
            return

        self.install_button.setEnabled(False)
        self.retry_button.setEnabled(False)
        self.background_button.setEnabled(False)
        self.close_button.setEnabled(False)
        self._append_log("info", "开始安装")
        self._append_log("info", "200ms 后退出主程序（退出时会保存窗口状态并写配置，注意与更新器的并发窗口）")
        self.title_label.setText(tr("开始安装"))
        self._set_status(NoticeEvent.IN_PROGRESS, tr("请勿关闭此窗口，更新完成后会自动启动新版本"))
        self.detail_label.setText("")

        if self.main_window is not None and hasattr(self.main_window, "quitApp"):
            QTimer.singleShot(200, self.main_window.quitApp)
        else:
            QTimer.singleShot(200, self.close)

    def _on_cancelled(self):
        self._release_session_lease()
        self.restore_from_background()
        self._awaiting_install = False
        self._set_running_state(False)
        self._set_indeterminate(False)
        self.progress_bar.setRange(0, 1)
        self.progress_bar.setValue(0)
        self.title_label.setText(tr("取消"))
        self._set_status(NoticeEvent.USER_STOPPED, tr("更新已取消"))
        self.detail_label.setText("")
        self._append_log("info", "更新已取消")

    def _on_failed(self, message: str):
        self._release_session_lease()
        self.restore_from_background()
        self._awaiting_install = False
        self._set_running_state(False)
        self._set_indeterminate(False)
        self.progress_bar.setRange(0, 1)
        self.progress_bar.setValue(0)
        self.title_label.setText(tr("更新失败"))
        self._set_status(NoticeEvent.FAILED, message)
        self.detail_label.setText(tr("请检查日志后重试"))
        self._append_log("error", message)

    def _on_no_update(self, message: str):
        self._release_session_lease()
        self.restore_from_background()
        self._awaiting_install = False
        self._set_running_state(False)
        self._set_indeterminate(False)
        self.progress_bar.setRange(0, 1)
        self.progress_bar.setValue(1)
        self.title_label.setText(tr("无需更新"))
        self._set_status(NoticeEvent.COMPLETED, message)
        self.detail_label.setText("")
        self._append_log("info", message)

    def closeEvent(self, event: QCloseEvent):
        if self.is_running:
            self._request_cancel()
            event.ignore()
            return

        self._release_session_lease()
        self._close_background_tooltip()
        if self.main_window is not None and getattr(self.main_window, "gui_update_window", None) is self:
            self.main_window.gui_update_window = None
        event.accept()


def show_update_window(
    main_window,
    download_url: str | None,
    file_name: str | None,
    sha256: str | None = None,
    *,
    expected_version: str | None = None,
):
    if not supports_in_app_update():
        log.warning(f"当前平台暂不支持应用内自动更新，已改为打开官网下载页: {OFFICIAL_DOWNLOAD_URL}")
        QDesktopServices.openUrl(QUrl(OFFICIAL_DOWNLOAD_URL))
        return None

    existing = getattr(main_window, "gui_update_window", None)
    if existing is not None:
        existing.restore_from_background()
        return existing

    window = UpdaterWindow(
        main_window,
        download_url,
        file_name,
        sha256,
        expected_version=expected_version,
    )
    main_window.gui_update_window = window
    window.show()
    window.raise_()
    window.activateWindow()
    return window
