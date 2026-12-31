"""设置页与首次配置向导共用的网易登录准备、登录态迁移控件。"""
from threading import Event

from PySide6.QtCore import QThread, QTimer, Qt, Signal
from PySide6.QtWidgets import QApplication, QDialog, QFileDialog, QHBoxLayout, QPushButton, QVBoxLayout
from qfluentwidgets import BodyLabel, FluentIcon as FIF, SettingCard, SubtitleLabel

from app.components.notice_bar import InfoBar
from module.config import cfg
from module.game import netease_session as session
from module.localization import tr


class _LoginWorker(QThread):
    progress = Signal(str)
    failed = Signal(str)

    def __init__(self, parent):
        super().__init__(parent)
        self.cancel = Event()

    def run(self):
        # 惰性导入 Selenium，打开设置页本身不加载或启动浏览器。
        from module.game.netease_cloud import NeteaseCloudController, NeteaseCloudError
        try:
            NeteaseCloudController(cfg).prepare_login(self.cancel, self.progress.emit)
        except NeteaseCloudError as error:
            self.failed.emit(str(error))
        except Exception:
            self.failed.emit(tr("登录准备失败，请检查 Chrome / Chromium、驱动和网络后重试"))

    def cancelAndWait(self):
        self.cancel.set()
        self.wait()


class NeteaseLoginDialog(QDialog):
    """浏览器操作放后台线程；取消后等保存及关闭完成再销毁窗口。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("网易云游戏登录准备"))
        self.setMinimumWidth(520)
        self._closing = False
        title = SubtitleLabel(tr("在浏览器中完成登录"), self)
        self.statusLabel = BodyLabel(tr("正在打开浏览器…"), self)
        self.statusLabel.setWordWrap(True)
        note = BodyLabel(tr("准备过程会进入普通区并使用免费时长。请先登录网易账号，再手动登录游戏。"
                            "\n输入手机号后选择“密码登录”；小助手不会输入密码或发送验证码。"), self)
        note.setWordWrap(True)
        self.closeButton = QPushButton(tr("完成并关闭浏览器"), self)
        self.closeButton.clicked.connect(self.accept)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(self.closeButton)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 24, 24, 20)
        layout.setSpacing(16)
        layout.addWidget(title)
        layout.addWidget(note)
        layout.addWidget(self.statusLabel)
        layout.addLayout(row)
        self.worker = _LoginWorker(self)
        self.worker.progress.connect(self.statusLabel.setText)
        self.worker.failed.connect(self._failed)
        self.worker.finished.connect(self._finished)
        QApplication.instance().aboutToQuit.connect(self.worker.cancelAndWait)
        QTimer.singleShot(0, self.worker.start)

    def _failed(self, message):
        self.statusLabel.setText(message)
        self.closeButton.setText(tr("关闭"))

    def _finished(self):
        if self._closing:
            super().done(QDialog.DialogCode.Accepted)
        else:
            self.closeButton.setText(tr("关闭"))

    def done(self, result):
        if self.worker.isRunning():
            self._closing = True
            self.worker.cancel.set()
            self.statusLabel.setText(tr("正在保存登录态并关闭浏览器…"))
            self.closeButton.setEnabled(False)
            return
        super().done(result)


def _wrap_description(card):
    # 向导不提供横向滚动，优先给操作按钮留出空间，让登录提示和安全说明换行。
    card.hBoxLayout.setStretch(2, 1)
    card.hBoxLayout.setStretch(4, 0)
    card.hBoxLayout.setAlignment(Qt.AlignmentFlag(0))
    card.vBoxLayout.setAlignment(card.contentLabel, Qt.AlignmentFlag(0))
    card.contentLabel.setWordWrap(True)
    card.setMaximumHeight(16777215)
    card.setMinimumHeight(70)


class NeteaseLoginCard(SettingCard):
    def __init__(self, parent=None, *, blocker=None):
        super().__init__(FIF.CLOUD, tr("登录准备"), "", parent)
        self._blocker = blocker
        self.button = QPushButton(tr("打开浏览器准备登录"), self)
        self.hBoxLayout.addWidget(self.button, 0, Qt.AlignmentFlag.AlignRight)
        self.hBoxLayout.addSpacing(16)
        self.button.clicked.connect(self.start)
        self.refresh()
        _wrap_description(self)

    def refresh(self):
        self.setContent(tr("已保存登录态；启动时会检查是否有效") if session.state_path().is_file()
                        else tr("首次使用请手动登录网易和游戏账号，完成后自动保存在本机"))

    def start(self):
        if self._blocker is not None and self._blocker():
            return
        dialog = NeteaseLoginDialog(self.window())
        dialog.exec()
        dialog.deleteLater()
        self.refresh()


class NeteaseStateCard(SettingCard):
    stateChanged = Signal()

    def __init__(self, parent=None, *, blocker=None):
        super().__init__(FIF.FOLDER, tr("登录态迁移"),
                         tr("仅在自己的设备间导入、导出；此文件可以登录账号，请勿分享或上传 GitHub"), parent)
        self._blocker = blocker
        self.importButton = QPushButton(tr("导入"), self)
        self.exportButton = QPushButton(tr("导出"), self)
        for button in (self.importButton, self.exportButton):
            self.hBoxLayout.addWidget(button, 0, Qt.AlignmentFlag.AlignRight)
            self.hBoxLayout.addSpacing(12)
        self.importButton.clicked.connect(self.importState)
        self.exportButton.clicked.connect(self.exportState)
        _wrap_description(self)

    def setConfigValue(self, _value):
        # 路径不是凭据本身，文件内容永远不进入控件或通知。
        pass

    def importState(self):
        if self._blocker is not None and self._blocker():
            return
        source, _ = QFileDialog.getOpenFileName(self.window(), tr("导入网易登录态"), "", "JSON (*.json)")
        if not source:
            return
        try:
            session.import_state(source)
            cfg.set_value("netease_cloud_state_path", None)
        except OSError:
            InfoBar.error(tr("导入失败"), tr("无法保存登录态，请检查数据目录的写入权限"), parent=self.window())
        except ValueError as error:
            InfoBar.error(tr("导入失败"), str(error), parent=self.window())
        else:
            self.stateChanged.emit()
            InfoBar.success(tr("导入完成"), tr("已保存到当前数据目录，下次启动生效"), parent=self.window())

    def exportState(self):
        target, _ = QFileDialog.getSaveFileName(self.window(), tr("导出网易登录态"), "netease-state.json", "JSON (*.json)")
        if not target:
            return
        source = session.state_path()
        if not source.is_file():
            source = cfg.get_value("netease_cloud_state_path") or source
        try:
            session.export_state(target, source)
        except OSError:
            InfoBar.error(tr("导出失败"), tr("无法写入登录态文件，请选择其他位置"), parent=self.window())
        except ValueError as error:
            InfoBar.error(tr("导出失败"), str(error), parent=self.window())
        else:
            InfoBar.success(tr("导出完成"), tr("请妥善保管登录态文件"), parent=self.window())
