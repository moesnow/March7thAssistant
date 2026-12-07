"""「上报问题」的对话框和入口：用假的 utils.issue_report，不联网。"""
from dataclasses import dataclass, field
from datetime import datetime
import sys
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock

import pytest
from PIL import Image
from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QPushButton, QWidget
from qfluentwidgets import InfoBar

import utils
from app.run import report
from app.run.history import HistoryPage
from module.overview.samples import sample_snapshot

ENVIRONMENT = {"app": {"version": "2026.12.9"}, "system": {"os": "Windows 11", "build": 26100},
               "display": {"screen": "2560x1440", "scale_percent": 150}, "game": {"run_mode": "local", "client": "cn"}}
ENTRY = SimpleNamespace(id="run-1", title="完整运行", status="failed", started_at=datetime(2026, 12, 7, 14, 2),
                        seconds=600, trigger_text="", reason="每日实训没有完成", steps=(), account=None, accounts=(),
                        parent_id=None, screenshot=None)


@dataclass
class Draft:
    run_id: str
    record: dict = field(default_factory=dict)
    environment: dict = field(default_factory=dict)
    frames: list = field(default_factory=list)
    sent: object = None
    pending: object = None


class Problem(Exception):
    def __init__(self, kind, retry_after=None, detail=""):
        super().__init__(kind)
        self.kind, self.retry_after, self.detail = kind, retry_after, detail


@pytest.fixture
def backend(monkeypatch, tmp_path):
    fake = ModuleType("utils.issue_report")
    fake.sent, fake.calls, fake.error, fake.prepare_error = {}, [], None, None
    image = tmp_path / "error-1.png"
    Image.new("RGB", (1920, 1080), "white").save(image)
    frame = SimpleNamespace(path=str(image), status="masked", step="daily", time="2026-12-07T14:21:03",
                            error="每日实训未完成", size=(1920, 1080), scaled=False)
    fake.draft = Draft("run-1", environment=ENVIRONMENT, frames=[frame])

    def prepare(run_id):
        if fake.prepare_error:
            raise fake.prepare_error
        return fake.draft

    def submit(draft, *, include_frames, note, progress=None):
        fake.calls.append((draft.run_id, include_frames, note))
        if fake.error:
            raise fake.error
        if progress:
            progress(1, 2)
            progress(2, 2)
        fake.sent[draft.run_id] = "A7K3-F9QX"
        return SimpleNamespace(code="A7K3-F9QX", report_id="A7K3F9QX", frames_skipped=False, already=False)

    fake.prepare, fake.submit = prepare, submit
    fake.history = lambda limit=20: [SimpleNamespace(run_id=key, code=code) for key, code in fake.sent.items()]
    monkeypatch.setitem(sys.modules, "utils.issue_report", fake)
    monkeypatch.setattr(utils, "issue_report", fake, raising=False)
    return fake


@pytest.fixture
def window(qtbot):
    host = QWidget()
    qtbot.addWidget(host)
    host.resize(1280, 640)
    host.show()
    return host


def open_dialog(window, qtbot, state="ready"):
    dialog = report.ReportDialog(window, report.report_controller(window), "run-1", ENTRY)
    dialog.show()
    qtbot.waitUntil(lambda: dialog.state == state)
    return dialog


def bars(window):
    return [bar for bar in window.findChildren(InfoBar) if bar.isVisible()]


def test_dialog_shows_what_will_be_sent_and_reports(window, qtbot, backend):
    dialog = open_dialog(window, qtbot)
    assert dialog.envRow.summaryLabel.text() == "Windows 11 26100 · 2560×1440 150% · 本地客户端 · 官服 · 小助手 2026.12.9"
    assert dialog.frames.titleLabel.text() == "出错时的游戏画面（1 张）" and dialog.frames.checked()
    assert dialog.yesButton.text() == "一键上报" and dialog.yesButton.isEnabled()
    dialog.noteEdit.setPlainText("昨天还正常")
    qtbot.mouseClick(dialog.yesButton, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: dialog.state == "done")
    assert backend.calls == [("run-1", True, "昨天还正常")]
    assert dialog.success.codeLabel.text() == "A7K3-F9QX" and dialog.success.titleLabel.text() == "已上报"
    assert not dialog.titleLabel.isVisible() and dialog.yesButton.text() == "完成"
    assert [button for button in dialog.buttonGroup.findChildren(QPushButton) if button.isVisible()] == [dialog.yesButton]
    assert report.report_controller(window).sent_code("run-1") == "A7K3-F9QX"
    qtbot.mouseClick(dialog.success.copyButton, Qt.MouseButton.LeftButton)
    assert QGuiApplication.clipboard().text() == "A7K3-F9QX"


def test_frames_can_be_left_out(window, qtbot, backend):
    dialog = open_dialog(window, qtbot)
    dialog.frames.switch.setChecked(False)
    qtbot.mouseClick(dialog.yesButton, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: dialog.state == "done")
    assert backend.calls == [("run-1", False, "")]


def test_failure_explains_and_retries_the_same_package(window, qtbot, backend):
    backend.error = Problem("limit", retry_after=5400)
    dialog = open_dialog(window, qtbot)
    dialog.noteEdit.setPlainText("第一次")
    qtbot.mouseClick(dialog.yesButton, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: dialog.state == "failed")
    assert "约 2 小时" in dialog.notice.textLabel.text() and dialog.yesButton.text() == "重试"
    # 包已经打好，重试时补充说明和截图开关都不能再改。
    assert not dialog.noteEdit.isEnabled() and not dialog.frames.switch.isEnabled()
    backend.error = None
    qtbot.mouseClick(dialog.yesButton, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: dialog.state == "done")
    assert [call[2] for call in backend.calls] == ["第一次", "第一次"]


def test_closed_dialog_still_shows_the_code_in_the_window(window, qtbot, backend):
    dialog = open_dialog(window, qtbot)
    controller = dialog.controller
    dialog.done(0)
    controller.submitted.emit("run-1", SimpleNamespace(code="A7K3-F9QX", frames_skipped=False, already=False))
    qtbot.waitUntil(lambda: bool(bars(window)))
    assert "A7K3-F9QX" in bars(window)[0].content
    controller.submitFailed.emit("run-1", Problem("network"))
    qtbot.waitUntil(lambda: len(bars(window)) == 2)
    assert "没连上服务器" in bars(window)[1].content


def test_preparing_failure_disables_reporting(window, qtbot, backend):
    backend.prepare_error = Problem("running")
    dialog = open_dialog(window, qtbot, state="unavailable")
    assert dialog.notice.textLabel.text() == "这次运行还没结束，结束后再上报。"
    assert not dialog.yesButton.isEnabled() and dialog.exportButton.isEnabled()


def test_already_reported_run_shows_its_code(window, qtbot, backend):
    backend.draft.sent = SimpleNamespace(code="QP1X-HBX1", frames_skipped=True)
    dialog = open_dialog(window, qtbot, state="sent")
    assert dialog.success.titleLabel.text() == "这次运行已经上报过"
    assert dialog.success.codeLabel.text() == "QP1X-HBX1" and dialog.success.skippedLabel.isVisibleTo(dialog)


def test_note_is_capped(window, qtbot, backend):
    dialog = open_dialog(window, qtbot)
    dialog.noteEdit.setPlainText("字" * 400)
    assert len(dialog.noteEdit.toPlainText()) == report.NOTE_LIMIT
    assert dialog.countLabel.text() == f"{report.NOTE_LIMIT}/{report.NOTE_LIMIT}"


def test_problem_texts_never_mention_server_rules():
    texts = {kind: report.problem_text(Problem(kind, detail="HTTP 500"))
             for kind in ("network", "limit", "busy", "clock", "closed", "identity", "running", "missing", "other")}
    assert len(set(texts.values())) == len(texts)
    assert "HTTP 500" in texts["other"] and "晚点" in texts["limit"]
    local = report.problem_text(Problem("busy", detail="local"))
    assert local == report.problem_text(Problem("busy", detail="local"), preparing=True) != texts["busy"]
    assert "约 2 分钟" in report.problem_text(Problem("limit", retry_after=90))
    assert "约 5 小时" in report.problem_text(Problem("limit", retry_after=5 * 3600))
    assert not any(word in text for text in texts.values() for word in ("配额", "抽样", "300"))


def test_environment_line_skips_client_for_cloud_game():
    environment = {**ENVIRONMENT, "game": {"run_mode": "cloud", "client": "cloud"}}
    assert report.environment_text(environment) == "Windows 11 26100 · 2560×1440 150% · 云·星穹铁道 · 小助手 2026.12.9"
    assert report.environment_text({}) == "读不到电脑信息"


def test_open_report_without_runs_explains(window, backend):
    window.runHistory = Mock(last=Mock(return_value=None))
    assert report.open_report(window) is None
    assert bars(window)[0].title == "还没有运行记录"


def test_history_button_reports_then_copies_the_code(qtbot, backend, monkeypatch):
    model = Mock()
    model.entry.return_value = ENTRY
    model.log.return_value = []
    model.retry_text.return_value = ""
    model.days.return_value = []
    model.accounts.return_value = ()
    page = HistoryPage(model)
    qtbot.addWidget(page)
    page.show()
    opened = Mock()
    monkeypatch.setattr(report, "open_report", opened)
    page.show_("run-1")
    assert page.reportButton.isVisible() and page.reportButton.text() == "上报问题"
    qtbot.mouseClick(page.reportButton, Qt.MouseButton.LeftButton)
    opened.assert_called_once_with(page.window(), "run-1")
    backend.sent["run-1"] = "A7K3-F9QX"
    report.report_controller(page.window()).submitted.emit("run-1", SimpleNamespace(code="A7K3-F9QX"))
    qtbot.waitUntil(lambda: page.reportButton.text() == "已上报 · A7K3-F9QX")
    qtbot.mouseClick(page.reportButton, Qt.MouseButton.LeftButton)
    assert QGuiApplication.clipboard().text() == "A7K3-F9QX" and opened.call_count == 1


def test_running_run_has_no_report_button(qtbot, backend):
    model = Mock()
    model.entry.return_value = SimpleNamespace(**{**vars(ENTRY), "status": "running"})
    model.log.return_value = []
    model.retry_text.return_value = ""
    model.days.return_value = []
    model.accounts.return_value = ()
    page = HistoryPage(model)
    qtbot.addWidget(page)
    page.show()
    page.show_("run-1")
    assert not page.reportButton.isVisible()


def test_failed_greeting_offers_reporting_that_run():
    snapshot = sample_snapshot("failed")
    buttons = {button.id: button for button in snapshot.greeting.buttons}
    assert buttons["report_issue"].text == "上报问题"
    assert "run:" + buttons["report_issue"].target == buttons["view_reason"].link
