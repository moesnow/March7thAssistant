# coding:utf-8
"""设置页的 ADB 卡片：设备后端、设备面板、环境检查、运行状态和高级设置。"""
import os
import sys

from PySide6.QtCore import QCoreApplication, QRectF, QSignalBlocker, Qt, QThread, QTimer, Signal, Slot
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import QButtonGroup, QFileDialog, QHBoxLayout, QPushButton, QVBoxLayout, QWidget
from qfluentwidgets import (BodyLabel, CaptionLabel, ComboBox, ExpandSettingCard, FluentIcon as FIF,
                            InfoBarIcon, LineEdit, PushButton, RadioButton, SettingCard, qconfig)
from qfluentwidgets.components.settings.expand_setting_card import GroupSeparator

from app.common.accent import is_evernight
from app.common.signal_bus import signalBus
from app.common.icon import NoticeIcon, UiIcon
from app.common.notice import NoticeEvent, NoticeLevel
from app.components.ascii_spin_box import AsciiSpinBox
from app.overview.style import hint_gradient
from app.tools import adb_service
from module.config import cfg
from module.game.adb_status import AdbRunStatus, read_adb_run_status
from module.game_clients import DEFAULT_GAME_CLIENT, GAME_CLIENTS, find_game_client
from module.game.adb_transport import AdbError
from module.localization import tr
from .messagebox_custom import MessageBoxEdit


_CHECK_LEVELS = {
    adb_service.PASS: NoticeLevel.SUCCESS,
    adb_service.WARN: NoticeLevel.WARNING,
    adb_service.FAIL: NoticeLevel.ERROR,
}
_STATUS_ICONS = {
    NoticeLevel.INFO: InfoBarIcon.INFORMATION,
    NoticeLevel.SUCCESS: InfoBarIcon.SUCCESS,
    NoticeLevel.WARNING: InfoBarIcon.WARNING,
    NoticeLevel.ERROR: InfoBarIcon.ERROR,
}


class AdbWorker(QThread):
    """在后台线程执行一次 ADB 调用。函数收到的参数是进度回调。"""

    progress = Signal(object)
    succeeded = Signal(object)
    failed = Signal(str, str)

    def __init__(self, function, parent=None):
        super().__init__(parent)
        self._function = function

    def run(self):
        try:
            result = self._function(self.progress.emit)
        except AdbError as error:
            self.failed.emit(error.code, str(error))
        except Exception as error:
            self.failed.emit("unknown", str(error))
        else:
            if not self.isInterruptionRequested():
                self.succeeded.emit(result)

    @Slot()
    def cancelAndWait(self):
        self.requestInterruption()
        self.wait()


def _caption(text="", parent=None):
    label = CaptionLabel(text, parent)
    label.setWordWrap(True)
    label.setTextColor("#606060", "#d2d2d2")
    return label


class _PanelCard(ExpandSettingCard):
    """内容会变化的可展开卡片。内容区高度按当前宽度计算，变化后通知设置页重算高度。"""

    expandStateChanged = Signal(bool)

    def __init__(self, icon, title, content=None, parent=None):
        super().__init__(icon, title, content, parent)
        self.viewLayout.setContentsMargins(0, 0, 0, 0)
        self.viewLayout.setSpacing(0)
        self.body = QWidget(self.view)
        self.bodyLayout = QVBoxLayout(self.body)
        self.bodyLayout.setContentsMargins(0, 0, 0, 0)
        self.bodyLayout.setSpacing(0)
        self.viewLayout.addWidget(self.body)
        self._rows = []
        self.expandAni.finished.connect(self._onExpandFinished)

    def setContent(self, content):
        self.card.setContent(content)

    def _addRow(self, row):
        if self._rows:
            separator = GroupSeparator(self.body)
            self.bodyLayout.addWidget(separator)
            separator.show()
            row._separator = separator
        self.bodyLayout.addWidget(row)
        # 页面显示之后新建的控件要等事件循环才会显示，隐藏的控件在布局里不占高度。
        row.show()
        self._rows.append(row)
        return row

    def _clearRows(self):
        for row in self._rows:
            for widget in (getattr(row, "_separator", None), row):
                if widget is not None:
                    self.bodyLayout.removeWidget(widget)
                    widget.hide()
                    widget.deleteLater()
        self._rows = []

    def _setRowVisible(self, row, visible):
        row.setVisible(visible)
        separator = getattr(row, "_separator", None)
        if separator is not None:
            separator.setVisible(visible)

    def syncHeight(self):
        """内容变化后调用。"""
        width = self.width() if self.width() > 0 else 800
        before = self.height()
        self.bodyLayout.activate()
        if self.bodyLayout.hasHeightForWidth():
            height = self.bodyLayout.heightForWidth(width)
        else:
            height = self.bodyLayout.sizeHint().height()
        if height != self.body.height() or self.body.minimumHeight() != height:
            self.body.setFixedHeight(height)
        self.viewLayout.activate()
        self._adjustViewSize()
        if self.isExpand and self.expandAni.state() != self.expandAni.State.Running:
            self.setFixedHeight(self.card.height() + self.viewLayout.sizeHint().height())
            # 不在当前分页时不打扰设置页：切回本页时它会重新计算高度。
            if self.height() != before and self.isVisible():
                self.expandStateChanged.emit(False)

    def setExpand(self, isExpand):
        if self.isExpand == isExpand:
            return
        if isExpand:
            self.syncHeight()
            self.expandStateChanged.emit(True)
        super().setExpand(isExpand)

    def _onExpandFinished(self):
        if not self.isExpand:
            self.verticalScrollBar().setValue(self.verticalScrollBar().maximum())
            self.setFixedHeight(self.card.height())
        self.expandStateChanged.emit(False)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if event.size().width() != event.oldSize().width():
            QTimer.singleShot(0, self._syncAfterResize)

    def _syncAfterResize(self):
        try:
            self.syncHeight()
        except RuntimeError:
            pass  # 设置页重建后旧卡片已销毁


class _Row(QWidget):
    """卡片内容区的一行：左侧可选控件，中间标题和说明，右侧可选控件。"""

    def __init__(self, parent=None, leading=None):
        super().__init__(parent)
        self.hBoxLayout = QHBoxLayout(self)
        self.hBoxLayout.setContentsMargins(48, 10, 24, 10)
        self.hBoxLayout.setSpacing(12)
        if leading is not None:
            self.hBoxLayout.addWidget(leading, 0, Qt.AlignmentFlag.AlignTop)
        self.textLayout = QVBoxLayout()
        self.textLayout.setContentsMargins(0, 0, 0, 0)
        self.textLayout.setSpacing(2)
        self.hBoxLayout.addLayout(self.textLayout, 1)

    def addText(self, label):
        self.textLayout.addWidget(label)
        return label


class _StatusRow(_Row):
    def __init__(self, parent=None):
        icon = NoticeIcon(InfoBarIcon.INFORMATION, parent)
        super().__init__(parent, leading=icon)
        self.icon = icon
        self.setStatus(None)
        qconfig.themeColorChanged.connect(self._refreshColor)

    def setStatus(self, status):
        level = status if isinstance(status, NoticeLevel) else _CHECK_LEVELS.get(status, NoticeLevel.INFO)
        self._symbol = _STATUS_ICONS[level]
        self.icon.setIcon(self._symbol)
        self._refreshColor()

    def _refreshColor(self):
        self.update()
        self.icon.update()

    def paintEvent(self, event):
        super().paintEvent(event)
        if self._symbol == InfoBarIcon.INFORMATION and is_evernight():
            rect = QRectF(self.rect())
            painter = QPainter(self)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(hint_gradient(rect, True))
            painter.drawRoundedRect(rect, 6, 6)


def device_type_text(device_type):
    return {"physical": tr("实体机"), "emulator": tr("模拟器")}.get(device_type, "")


def device_state_text(state):
    return {
        "unauthorized": tr("未授权 USB 调试"),
        "offline": tr("离线"),
        "authorizing": tr("等待授权"),
        "no permissions": tr("没有访问权限"),
    }.get(state, state)


def device_summary(device):
    """设备行的说明文字：序列号、系统版本、设备类型和需要处理的状态。"""
    parts = [tr("序列号 {serial}").format(serial=device.serial)]
    if device.android_version:
        parts.append(f"Android {device.android_version}")
    if device.device_type:
        parts.append(device_type_text(device.device_type))
    if device.state != "device":
        parts.append(device_state_text(device.state))
    return " · ".join(parts)


class AdbDeviceCard(_PanelCard):
    """列出 ADB 设备，支持下载 adb 和手动连接。"""

    serialChanged = Signal(object)

    def __init__(self, parent=None, *, list_devices=None, connect_device=None):
        super().__init__(UiIcon.PHONE, tr("Android 设备"), tr("自动选择"), parent)
        self._list_devices = list_devices or adb_service.list_devices
        self._connect_device = connect_device or adb_service.connect_device
        self._devices = []
        self._message = (NoticeLevel.INFO, tr("点“刷新”查找已连接的设备"), "")
        self._showDownload = False
        self._worker = None
        self._loaded = False
        self._listAvailable = False
        self._group = QButtonGroup(self)
        self._group.buttonClicked.connect(self._onDeviceClicked)

        self.refreshButton = QPushButton(tr("刷新"), self)
        self.refreshButton.setObjectName("pushButton")
        self.card.addWidget(self.refreshButton)
        self.refreshButton.clicked.connect(self.refresh)

        # 手动连接放在列表之外，刷新列表时保留输入内容。
        self.connectRow = _Row(self.body)
        self.addressEdit = LineEdit(self.connectRow)
        self.addressEdit.setPlaceholderText(tr("模拟器地址，例如 {address}").format(address=adb_service.MUMU_ADDRESS))
        self.addressEdit.setClearButtonEnabled(True)
        self.addressEdit.setMinimumWidth(260)
        self.connectButton = PushButton(tr("连接"), self.connectRow)
        self.connectRow.addText(BodyLabel(tr("手动连接"), self.connectRow))
        self.connectRow.addText(_caption(tr("模拟器和无线调试需要输入地址。MuMu 默认是 127.0.0.1:16384"), self.connectRow))
        self.connectRow.hBoxLayout.addWidget(self.addressEdit, 0, Qt.AlignmentFlag.AlignVCenter)
        self.connectRow.hBoxLayout.addWidget(self.connectButton, 0, Qt.AlignmentFlag.AlignVCenter)
        self.connectButton.clicked.connect(self._onConnectClicked)
        self.addressEdit.returnPressed.connect(self._onConnectClicked)

        self._rebuild()
        self.setExpand(True)
        self.expandAni.setCurrentTime(self.expandAni.duration())

    def showEvent(self, event):
        super().showEvent(event)
        # 已在使用 ADB 后端时，第一次打开页面自动查找设备。
        if not self._loaded and adb_service.current_backend() == "adb":
            QTimer.singleShot(0, self.refreshIfNeeded)

    # ---- 状态 ----
    def selectedSerial(self):
        serial = cfg.get_value("adb_serial")
        return str(serial).strip() if serial else None

    def isBusy(self):
        return self._worker is not None

    def refreshIfNeeded(self):
        if not self._loaded and not self.isBusy():
            self.refresh()

    # ---- 刷新 ----
    def refresh(self):
        if self.isBusy():
            return
        self._setBusy(True)
        self._start(lambda _progress: self._list_devices(), self._onDevicesListed, self._onListFailed)

    def _start(self, function, on_success, on_failure):
        worker = AdbWorker(function, self)
        worker.succeeded.connect(on_success)
        worker.failed.connect(on_failure)
        worker.finished.connect(self._onWorkerFinished)
        worker.finished.connect(worker.deleteLater)
        QCoreApplication.instance().aboutToQuit.connect(worker.cancelAndWait)
        self._worker = worker
        worker.start()

    def _onWorkerFinished(self):
        self._worker = None
        self._setBusy(False)

    def _setBusy(self, busy, *, downloading=False):
        self.refreshButton.setEnabled(not busy)
        self.connectButton.setEnabled(not busy)
        self.refreshButton.setText(tr("正在刷新…") if busy and not downloading else tr("刷新"))
        if button := getattr(self.messageRow, "downloadButton", None):
            button.setText(tr("正在下载 adb…") if downloading else tr("下载 adb"))
            button.setEnabled(not busy)

    def _onDevicesListed(self, devices):
        self._loaded = True
        self._listAvailable = True
        self._devices = list(devices)
        signalBus.adbDevicesChanged.emit(tuple(self._devices))
        self._showDownload = False
        if self._devices:
            self._message = None
        else:
            self._message = (NoticeLevel.WARNING, tr("没有发现设备"), adb_service.error_guide("device_not_found"))
        self._rebuild()

    def _onListFailed(self, code, message):
        self._loaded = True
        self._listAvailable = False
        self._devices = []
        signalBus.adbDevicesChanged.emit(())
        self._onDeviceError(code, message)

    def _onDownloadClicked(self):
        if self.isBusy() or not self._showDownload:
            return
        adb_path = cfg.get_value("adb_path")

        def download(_progress):
            cancelled = QThread.currentThread().isInterruptionRequested
            if adb_service.download_adb(adb_path, cancelled=cancelled) is not None and not cancelled():
                return self._list_devices()
            return None

        self._setBusy(True, downloading=True)
        self._start(download, self._onDevicesListed, self._onListFailed)

    # ---- 手动连接 ----
    def _onConnectClicked(self):
        if self.isBusy():
            return
        address = adb_service.normalize_address(self.addressEdit.text())
        if address is None:
            self._showDownload = False
            self._message = (NoticeLevel.WARNING, tr("地址格式不对"), tr("请输入“IP:端口”，例如 {address}").format(
                address=adb_service.MUMU_ADDRESS))
            self._rebuild()
            return
        self._setBusy(True)
        self._start(lambda _progress: (self._connect_device(address), self._list_devices()),
                    self._onConnected, self._onDeviceError)

    def _onConnected(self, result):
        device, devices = result
        self.addressEdit.clear()
        self._select(device.serial)
        self._onDevicesListed(devices)

    def _onDeviceError(self, code, message):
        self._showDownload = adb_service.supports_adb_download() and code in {
            "adb_not_found", "adb_download_failed", "adb_install_failed",
        }
        level = NoticeLevel.WARNING if code == "adb_not_found" else NoticeEvent.FAILED.level
        self._message = (level, message, adb_service.error_guide(code))
        self._rebuild()

    # ---- 选择 ----
    def _select(self, serial):
        if serial != self.selectedSerial():
            cfg.set_value("adb_serial", serial)
            self.serialChanged.emit(serial)

    def _onDeviceClicked(self, button):
        self._select(button.property("serial"))
        self._updateSummary()

    def setSelectedSerial(self, _serial=None):
        """序列号在高级设置里被修改后，按配置重新标出选中的设备。"""
        self._rebuild()

    def _updateSummary(self):
        serial = self.selectedSerial()
        if not serial:
            ready = [device for device in self._devices if device.ready]
            if len(ready) == 1 and len(self._devices) == 1:
                text = tr("自动选择：{name}").format(name=ready[0].model or ready[0].serial)
            else:
                text = tr("自动选择（只连接了一台设备时可用）")
        else:
            device = next((item for item in self._devices if item.serial == serial), None)
            if device is None:
                text = tr("{serial}（未连接）").format(serial=serial) if self._listAvailable else serial
            else:
                text = tr("{name}（{serial}）").format(name=device.model or serial, serial=serial)
        self.setContent(text)

    def _deviceRow(self, serial, title, summary, guide=""):
        radio = RadioButton(title, self.body)
        radio.setProperty("serial", serial)
        self._group.addButton(radio)
        row = _Row(self.body)
        row.radio = radio
        row.addText(radio)
        row.summary = row.addText(_caption(summary, row))
        row.summary.setContentsMargins(28, 0, 0, 0)
        if guide:
            row.guide = row.addText(_caption(guide, row))
            row.guide.setContentsMargins(28, 0, 0, 0)
        return row

    def _rebuild(self):
        self.bodyLayout.removeWidget(self.connectRow)
        separator = getattr(self.connectRow, "_separator", None)
        if separator is not None:
            self.bodyLayout.removeWidget(separator)
            separator.deleteLater()
            self.connectRow._separator = None
        for button in self._group.buttons():
            self._group.removeButton(button)
        self._clearRows()

        selected = self.selectedSerial()
        auto = self._addRow(self._deviceRow(None, tr("自动选择"), tr("只连接了一台设备时直接使用它")))
        auto.radio.setChecked(selected is None)
        known = False
        for device in self._devices:
            guide = ""
            if device.error:
                guide = device.error
            elif device.state not in ("device", "authorizing"):
                guide = adb_service.error_guide("device_not_ready", device.state)
            row = self._addRow(self._deviceRow(device.serial, device.model or device.serial,
                                               device_summary(device), guide))
            if device.ready:
                level = NoticeEvent.COMPLETED.level
            elif device.error_code and device.error_code not in ("android_version", "game_client", "device_type", "adb_not_found"):
                # 列表已读到设备，但进一步查询设备信息失败。
                level = NoticeEvent.FAILED.level
            elif device.state == "authorizing":
                level = NoticeEvent.IN_PROGRESS.level
            else:
                level = NoticeLevel.WARNING
            row.hBoxLayout.addWidget(NoticeIcon(_STATUS_ICONS[level], row))
            row.radio.setChecked(device.serial == selected)
            known = known or device.serial == selected
        if selected and not known:
            summary = tr("当前没有连接这台设备") if self._listAvailable else tr("序列号 {serial}").format(serial=selected)
            row = self._addRow(self._deviceRow(selected, selected, summary))
            # 只有成功列出设备后，才能确认保存的设备不在列表里。
            if self._listAvailable:
                row.hBoxLayout.addWidget(NoticeIcon(_STATUS_ICONS[NoticeLevel.WARNING], row))
            row.radio.setChecked(True)
        if self._message:
            level, message, guide = self._message
            row = _StatusRow(self.body)
            row.setStatus(level)
            row.message = row.addText(BodyLabel(message, row))
            row.message.setWordWrap(True)
            if guide:
                row.guide = row.addText(_caption(guide, row))
            if self._showDownload:
                row.downloadButton = PushButton(tr("下载 adb"), row)
                row.downloadButton.setEnabled(not self.isBusy())
                row.downloadButton.clicked.connect(self._onDownloadClicked)
                row.hBoxLayout.addWidget(row.downloadButton, 0, Qt.AlignmentFlag.AlignVCenter)
            self._addRow(row)
            self.messageRow = row
        else:
            self.messageRow = None

        separator = GroupSeparator(self.body)
        self.bodyLayout.addWidget(separator)
        separator.show()
        self.connectRow._separator = separator
        self.bodyLayout.addWidget(self.connectRow)
        self._updateSummary()
        self.syncHeight()

    def deviceRows(self):
        return [row for row in self._rows if hasattr(row, "radio")]


class AdbGameClientCard(SettingCard):
    """设备上的游戏客户端。暂不支持的客户端显示为灰色，不能选。"""

    def __init__(self, parent=None):
        super().__init__(FIF.GAME, tr("游戏客户端"),
                         tr("选设备上安装的那一个。云·星穹铁道不用下载游戏，但可能要排队，会用掉云游戏时长"), parent)
        self.comboBox = ComboBox(self)
        for client in GAME_CLIENTS:
            text = tr(client.label) if client.available else tr("{name}（暂不支持）").format(name=tr(client.label))
            self.comboBox.addItem(text, userData=client.id)
            if not client.available:
                self.comboBox.setItemEnabled(self.comboBox.count() - 1, False)
        self.comboBox.setMinimumWidth(180)
        self.setConfigValue(cfg.get_value("adb_game_client"))
        self.hBoxLayout.addWidget(self.comboBox, 0, Qt.AlignmentFlag.AlignRight)
        self.hBoxLayout.addSpacing(16)
        self.comboBox.currentIndexChanged.connect(self._onIndexChanged)

    def setConfigValue(self, value):
        """按配置选中客户端。值无效或暂不支持时显示官服，等用户重新选择。"""
        client = find_game_client(value or DEFAULT_GAME_CLIENT)
        name = client.id if client is not None and client.available else DEFAULT_GAME_CLIENT
        with QSignalBlocker(self.comboBox):
            self.comboBox.setCurrentIndex(max(self.comboBox.findData(name), 0))

    def _onIndexChanged(self, index):
        client = find_game_client(self.comboBox.itemData(index))
        if client is None or not client.available:
            self.setConfigValue(cfg.get_value("adb_game_client"))
            return
        cfg.set_value("adb_game_client", client.id)


class EnvironmentCheckCard(_PanelCard):
    """一键环境检查，逐项显示结果和下一步做法。`optional` 中的项拿到结果后才显示。"""

    checkFinished = Signal(bool)

    def __init__(self, content, titles, run_checks, parent=None, *, blocker=None, optional=()):
        super().__init__(UiIcon.CLIPBOARD_TASK, tr("环境检查"), content, parent)
        self._run_checks = run_checks
        self._blocker = blocker
        self._optional = frozenset(optional)
        self._worker = None
        self.results = {}
        self.checkError = NoticeIcon(InfoBarIcon.ERROR, self.card)
        self.card.addWidget(self.checkError)
        self.checkError.hide()
        self.checkButton = QPushButton(tr("开始检查"), self)
        self.checkButton.setObjectName("primaryButton")
        self.card.addWidget(self.checkButton)
        self.checkButton.clicked.connect(self.start)

        self.rows = {}
        for key, title in titles.items():
            row = _StatusRow(self.body)
            row.title = row.addText(BodyLabel(title, row))
            row.detail = row.addText(_caption(tr("还没有检查"), row))
            row.guide = row.addText(BodyLabel("", row))
            row.guide.setWordWrap(True)
            row.guide.hide()
            self.rows[key] = self._addRow(row)
        self._hideOptional()
        self.syncHeight()

    def _hideOptional(self):
        for key in self._optional:
            self._setRowVisible(self.rows[key], False)

    def isBusy(self):
        return self._worker is not None and self._worker.isRunning()

    def start(self):
        if self.isBusy() or (self._blocker is not None and self._blocker()):
            return
        self.results = {}
        self.checkError.hide()
        for key, row in self.rows.items():
            row.setStatus(None)
            row.detail.setText(tr("正在检查…"))
            row.guide.hide()
        self._hideOptional()
        self.checkButton.setEnabled(False)
        self.checkButton.setText(tr("正在检查…"))
        self.setContent(tr("正在检查，通常几秒钟就能完成"))
        self.syncHeight()
        self.setExpand(True)

        worker = AdbWorker(lambda progress: self._run_checks(progress), self)
        worker.progress.connect(self._onResult)
        worker.succeeded.connect(lambda _result: self._onFinished(None))
        worker.failed.connect(lambda _code, message: self._onFinished(message))
        worker.finished.connect(worker.deleteLater)
        self._worker = worker
        worker.start()

    def _onResult(self, result):
        row = self.rows.get(result.key)
        if row is None:
            return
        self.results[result.key] = result
        row.setStatus(result.status)
        row.detail.setText(result.detail)
        row.guide.setText(result.guide)
        row.guide.setVisible(bool(result.guide))
        if result.key in self._optional:
            self._setRowVisible(row, True)
        self.syncHeight()

    def _onFinished(self, error):
        self._worker = None
        self.checkButton.setEnabled(True)
        self.checkButton.setText(tr("重新检查"))
        # 检查中断时不能从未返回的项目推断哪一项失败。
        self.checkError.setVisible(bool(error))
        for key, row in self.rows.items():
            if key not in self.results and key not in self._optional:
                row.detail.setText(tr("这一项没有检查"))
        failed = sum(result.status == adb_service.FAIL for result in self.results.values())
        skipped = sum(result.status == adb_service.SKIP for result in self.results.values())
        warned = sum(result.status == adb_service.WARN for result in self.results.values())
        if error:
            self.setContent(tr("检查中断：{error}").format(error=error))
        elif failed:
            self.setContent(tr("有 {count} 项没有通过，请按提示处理后重新检查").format(count=failed + skipped))
        elif warned:
            self.setContent(tr("可以运行，有 {count} 项需要留意").format(count=warned))
        else:
            self.setContent(tr("全部通过，可以运行任务"))
        self.syncHeight()
        self.checkFinished.emit(not error and not failed)


class AdbEnvironmentCard(EnvironmentCheckCard):
    def __init__(self, parent=None, *, run_checks=None, blocker=None):
        # 分辨率只对模拟器有意义，拿到结果后才显示。
        super().__init__(tr("逐项检查电脑和设备能不能运行，不会启动游戏"), adb_service.check_titles(),
                         run_checks or adb_service.run_environment_checks, parent,
                         blocker=blocker, optional=("resolution",))


def describe_status(data: AdbRunStatus | None, backend, *, read_failed=False):
    """把运行快照整理成界面上的六行文字。返回 (摘要, {行: (级别, 文字, 说明)})。"""
    idle = NoticeLevel.INFO
    rows = {key: (idle, "—", "") for key in ("device", "service", "display", "game", "fps", "error")}
    if data is not None and data.runtime.status_unavailable == "disabled":
        summary = tr("本次任务无法显示实时设备状态")
        rows["error"] = (NoticeEvent.DEGRADED.level, summary, tr("不影响任务运行，可在运行页查看进度。"))
        return summary, rows
    if read_failed or (data is not None and data.runtime.status_unavailable):
        # 定时器在下次刷新时会再读；暂时没有快照不能断定设备已断开。
        rows["error"] = (NoticeEvent.RETRYING.level, tr("暂时读不到运行状态"), tr("稍后会自动重试。"))
        return tr("暂时读不到运行状态"), rows
    rows["error"] = (idle, tr("没有错误"), "")
    if not data:
        summary = tr("运行任务后，这里会显示设备的状态") if backend == "adb" else tr("没有使用 Android 设备后端")
        rows["device"] = (idle, tr("未连接"), "")
        rows["service"] = (idle, tr("未启动"), "")
        rows["display"] = (idle, tr("未建立"), "")
        rows["game"] = (idle, tr("游戏未运行"), "")
        return summary, rows

    runtime = data.runtime
    running = data.running
    connected = runtime.connected
    display_id = runtime.display_id
    game_display = runtime.game_display_id
    code = runtime.error_code
    problem = runtime.error_message or code
    progress = NoticeEvent.IN_PROGRESS.level
    success = NoticeEvent.COMPLETED.level

    if connected:
        rows["device"] = (success, tr("已连接 {serial}").format(serial=runtime.serial or ""), "")
        rows["service"] = (success, tr("运行中，版本 {version}").format(
            version=runtime.service_version or "?"), "")
    elif running and not problem:
        rows["device"] = (progress, tr("正在连接…"), "")
        rows["service"] = (progress, tr("正在启动…"), "")
    else:
        disconnected = code in ("disconnected", "invalid_response", "adb_server_restarted",
                                "device_not_found", "device_not_ready")
        rows["device"] = (NoticeEvent.FAILED.level if disconnected else idle, tr("未连接"), "")
        rows["service"] = (NoticeEvent.FAILED.level if code == "service_start" else idle, tr("未启动"), "")

    if not connected or display_id is None:
        rows["display"] = (idle, tr("未建立"), "")
    elif display_id == 0:
        rows["display"] = (success, tr("不使用虚拟屏，直接用模拟器画面"), "")
    else:
        rows["display"] = (success, tr("1280×720，display {display}").format(display=display_id), "")

    # 发生故障后控制器不再轮询游戏进程，game_running 此时可能只是默认值。
    if code == "manual_action_required":
        # 原始错误保留给日志。旧记录和未识别的窗口不能据日志文案猜测原因。
        if runtime.manual_action == "exit_dialog":
            problem = tr("游戏退出确认未能自动取消")
        elif runtime.manual_action == "login":
            problem = tr("需要登录或安全验证")
        else:
            problem = tr("游戏窗口需要手动处理")
        rows["game"] = (NoticeEvent.FAILED.level, problem, "")
    elif code in ("move_back_failed", "game_stuck_off_display"):
        rows["game"] = (NoticeEvent.FAILED.level, tr("游戏未能回到目标 Android 屏幕，请结束游戏后重试"), "")
    elif running and not problem and runtime.move_back_retrying:
        rows["game"] = (NoticeEvent.RETRYING.level, tr("游戏未能移回目标屏幕，正在重试"), "")
        rows["error"] = (idle, "—", "")
    elif running and not problem and runtime.login_network_retrying:
        rows["game"] = (NoticeEvent.RETRYING.level, tr("游戏登录时网络异常，正在自动重试，请稍候。"), "")
        rows["error"] = (idle, "—", "")
    elif not connected or not runtime.game_running:
        rows["game"] = (idle, tr("游戏未运行"), "")
    elif runtime.sdk_window or (game_display is not None and display_id is not None and game_display != display_id):
        if display_id == 0:
            rows["game"] = (progress, tr("在模拟器的其他窗口，正在移回"), "")
        else:
            rows["game"] = (progress, tr("被登录界面带回了实体屏"), tr(
                "游戏启动时，登录界面会把游戏短暂带回手机屏幕，登录完成后小助手会自动把它移回虚拟屏。"
                "这段时间手机上出现游戏画面是正常现象，不需要操作。"))
    elif display_id == 0:
        rows["game"] = (success, tr("模拟器画面"), "")
    else:
        rows["game"] = (success, tr("虚拟屏，手机屏幕可以照常使用"), "")

    fps = runtime.capture_fps
    if connected and fps > 0:
        rows["fps"] = (success, tr("{fps:.1f} 帧/秒").format(fps=fps), "")
    elif connected:
        rows["fps"] = (idle, tr("暂时没有取帧"), "")

    if problem:
        event = (NoticeEvent.RETRIES_EXHAUSTED if code in ("login_network_error", "touch_unresponsive", "move_back_failed")
                 else NoticeEvent.FAILED)
        rows["error"] = (event.level, problem, adb_service.error_guide(code, manual_action=runtime.manual_action))

    phase = data.phase
    if running:
        summary = tr("任务正在运行") if connected else tr("任务正在启动")
        if problem:
            summary = tr("任务遇到问题，请看“最近一次错误”")
    elif phase == "failed" or problem:
        summary = tr("上次运行出错，请看“最近一次错误”")
    elif phase == "stopped":
        summary = tr("上次运行已被停止")
    elif phase == "aborted":
        summary = tr("上次运行的进程已退出")
    else:
        summary = tr("上次运行正常结束")
    return summary, rows


class AdbStatusCard(_PanelCard):
    """通过 A1 的运行状态接口显示当前任务。"""

    def __init__(self, parent=None, *, reader=None, backend=None):
        super().__init__(UiIcon.GAUGE, tr("运行状态"), "", parent)
        self._reader = reader or read_adb_run_status
        self._backend = backend or adb_service.current_backend
        self._last = object()
        self.rows = {}
        titles = {
            "device": tr("设备连接"),
            "service": tr("设备端服务"),
            "display": tr("虚拟屏"),
            "game": tr("游戏所在的显示器"),
            "fps": tr("取帧速率"),
            "error": tr("最近一次错误"),
        }
        for key, title in titles.items():
            row = _StatusRow(self.body)
            name = BodyLabel(title, row)
            name.setFixedWidth(150)
            row.hBoxLayout.insertWidget(1, name, 0, Qt.AlignmentFlag.AlignTop)
            row.value = row.addText(BodyLabel("—", row))
            row.value.setWordWrap(True)
            row.hint = row.addText(_caption("", row))
            row.hint.hide()
            self.rows[key] = self._addRow(row)

        self._timer = QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self.refresh)
        self.refresh()
        self.setExpand(True)
        self.expandAni.setCurrentTime(self.expandAni.duration())

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh()
        self._timer.start()

    def hideEvent(self, event):
        super().hideEvent(event)
        self._timer.stop()

    def refresh(self):
        try:
            data = self._reader()
            read_failed = False
        except Exception:
            data = None
            read_failed = True
        backend = self._backend()
        key = (backend, data, read_failed)
        if key == self._last:
            return
        self._last = key
        summary, rows = describe_status(data, backend, read_failed=read_failed)
        self.setContent(summary)
        for name, (level, text, hint) in rows.items():
            row = self.rows[name]
            row.setStatus(level)
            row.value.setText(text)
            row.hint.setText(hint)
            row.hint.setVisible(bool(hint))
        self.syncHeight()


class AdbAdvancedCard(ExpandSettingCard):
    """默认收起的 ADB 高级设置。"""

    expandStateChanged = Signal(bool)
    serialChanged = Signal(object)

    def __init__(self, parent=None):
        super().__init__(UiIcon.OPTIONS, tr("高级设置"), tr("adb 路径、设备序列号、设备类型和点按时长，一般不需要修改"), parent)
        self.viewLayout.setContentsMargins(0, 0, 0, 0)
        self.viewLayout.setSpacing(0)

        self.pathCard = SettingCard(FIF.COMMAND_PROMPT, tr("adb 路径"), self._pathText(), self.view)
        self.pathButton = QPushButton(tr("选择"), self.pathCard)
        self.pathResetButton = QPushButton(tr("自动查找"), self.pathCard)
        self._appendButtons(self.pathCard, self.pathButton, self.pathResetButton)
        self.pathButton.clicked.connect(self._choosePath)
        self.pathResetButton.clicked.connect(lambda: self._setPath(None))

        self.serialCard = SettingCard(FIF.TAG, tr("设备序列号"), self._serialText(), self.view)
        self.serialButton = QPushButton(tr("修改"), self.serialCard)
        self._appendButtons(self.serialCard, self.serialButton)
        self.serialButton.clicked.connect(self._editSerial)

        self.typeCard = SettingCard(UiIcon.PHONE, tr("设备类型"),
                                    tr("自动判断适合绝大多数设备。实体机使用独立的虚拟屏，模拟器直接使用模拟器画面（需要 Android 14）"),
                                    self.view)
        self.typeComboBox = ComboBox(self.typeCard)
        for text, value in ((tr("自动判断"), "auto"), (tr("实体机"), "physical"), (tr("模拟器"), "emulator")):
            self.typeComboBox.addItem(text, userData=value)
        index = self.typeComboBox.findData(cfg.get_value("adb_device_type") or "auto")
        self.typeComboBox.setCurrentIndex(max(index, 0))
        self.typeCard.hBoxLayout.addWidget(self.typeComboBox, 0, Qt.AlignmentFlag.AlignRight)
        self.typeCard.hBoxLayout.addSpacing(16)
        self.typeComboBox.currentIndexChanged.connect(
            lambda index: cfg.set_value("adb_device_type", self.typeComboBox.itemData(index)))

        self.tapCard = SettingCard(UiIcon.TAP, tr("点按时长（毫秒）"),
                                   tr("每次点击按住屏幕的时间，默认 50。点击经常没有反应时可以适当调大"), self.view)
        self.tapSpinBox = AsciiSpinBox(self.tapCard)
        self.tapSpinBox.setRange(1, 10000)
        self.tapSpinBox.setMinimumWidth(150)
        tap = cfg.get_value("adb_tap_ms")
        self.tapSpinBox.setValue(tap if type(tap) is int and 1 <= tap <= 10000 else 50)
        self.tapCard.hBoxLayout.addWidget(self.tapSpinBox, 0, Qt.AlignmentFlag.AlignRight)
        self.tapCard.hBoxLayout.addSpacing(16)
        self.tapSpinBox.valueChanged.connect(lambda value: cfg.set_value("adb_tap_ms", int(value)))

        for card in (self.pathCard, self.serialCard, self.typeCard, self.tapCard):
            self.viewLayout.addWidget(card)
        self._adjustViewSize()

    @staticmethod
    def _appendButtons(card, *buttons):
        for index, button in enumerate(buttons):
            button.setObjectName("pushButton")
            if index:
                card.hBoxLayout.addSpacing(10)
            card.hBoxLayout.addWidget(button, 0, Qt.AlignmentFlag.AlignRight)
        card.hBoxLayout.addSpacing(16)

    def _pathText(self):
        return cfg.get_value("adb_path") or tr("自动查找")

    def _serialText(self):
        return cfg.get_value("adb_serial") or tr("自动选择")

    def _setPath(self, path):
        cfg.set_value("adb_path", path)
        self.pathCard.setContent(self._pathText())

    def _choosePath(self):
        current = cfg.get_value("adb_path")
        path, _ = QFileDialog.getOpenFileName(
            self.window(), tr("选择 adb"), os.path.dirname(current) if current else "")
        if path:
            self._setPath(os.path.normpath(path))

    def _editSerial(self):
        box = MessageBoxEdit(tr("设备序列号"), cfg.get_value("adb_serial") or "", self.window())
        box.lineEdit.setPlaceholderText(tr("留空表示自动选择"))
        if box.exec():
            serial = box.getText().strip() or None
            cfg.set_value("adb_serial", serial)
            self.refreshSerial()
            self.serialChanged.emit(serial)

    def refreshSerial(self):
        self.serialCard.setContent(self._serialText())

    def setExpand(self, isExpand):
        if self.isExpand == isExpand:
            return
        if isExpand:
            self.expandStateChanged.emit(True)
        super().setExpand(isExpand)
        if not isExpand:
            self.expandAni.finished.connect(self._onCollapseFinished)

    def _onCollapseFinished(self):
        try:
            self.expandAni.finished.disconnect(self._onCollapseFinished)
        except (RuntimeError, TypeError):
            pass
        self.expandStateChanged.emit(False)
