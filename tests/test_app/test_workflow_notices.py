from unittest.mock import Mock

import pytest
from qfluentwidgets import InfoBarIcon, InfoBarPosition

from app import workflow_interface as workflow
from app.common.icon import NoticeIcon
from app.components.notice_bar import InfoBar
from module.localization import tr


@pytest.fixture
def workflow_editor(qtbot, monkeypatch):
    monkeypatch.setattr(workflow, "load_workflows", lambda: [{"name": "测试", "steps": []}])
    monkeypatch.setattr(workflow, "get_current_workflow_name", lambda: "测试")
    monkeypatch.setattr(workflow, "set_current_workflow_name", Mock())
    editor = workflow.WorkflowInterface()
    qtbot.addWidget(editor)
    return editor


def _notice(parent, icon, duration):
    bar, = parent.findChildren(InfoBar)
    assert bar.icon == icon
    assert bar.position == InfoBarPosition.TOP and bar.isClosable
    assert bar.duration == duration
    if icon in (InfoBarIcon.INFORMATION, InfoBarIcon.WARNING):
        assert isinstance(bar.iconWidget, NoticeIcon)
    return bar


@pytest.mark.parametrize("operation", ["no_selection", "leaf", "last_workflow"])
def test_workflow_editor_warnings(workflow_editor, monkeypatch, operation):
    if operation == "last_workflow":
        workflow_editor._delete_workflow()
        assert len(workflow_editor.workflows) == 1
    else:
        if operation == "leaf":
            monkeypatch.setattr(workflow_editor, "_selected_path", lambda: [0])
            monkeypatch.setattr(workflow_editor, "_step_for_path", lambda _: {"type": "wait"})
        assert not workflow_editor._can_add_child_to_selected_step(show_message=True)
    _notice(workflow_editor, InfoBarIcon.WARNING, 3000)


def test_missing_step_input_keeps_the_same_editor_open(workflow_editor):
    dialog = workflow.StepEditDialog(step={"type": "click_text"}, parent=workflow_editor)
    dialog.show()
    dialog.textEdit.clear()
    dialog.okButton.click()
    assert dialog.isVisible() and not dialog.result()
    assert _notice(dialog, InfoBarIcon.WARNING, 3000).content == tr("请输入目标文字")
    dialog.textEdit.setText("target")
    dialog.okButton.click()
    assert dialog.result() == dialog.DialogCode.Accepted


def test_workflow_export_reports_saved_path(workflow_editor, monkeypatch, tmp_path):
    path = str(tmp_path / "sample.zip")
    monkeypatch.setattr(workflow.QFileDialog, "getSaveFileName", lambda *_: (path, ""))
    export = Mock()
    monkeypatch.setattr(workflow, "export_workflow_to_zip", export)
    workflow_editor.exportWorkflowButton.click()
    export.assert_called_once_with(workflow_editor._current_workflow(), path)
    assert _notice(workflow_editor, InfoBarIcon.SUCCESS, 4000).content == path


@pytest.mark.parametrize(("running", "focused", "icon"), [
    (False, False, InfoBarIcon.WARNING),
    (True, False, InfoBarIcon.ERROR),
    (True, True, InfoBarIcon.INFORMATION),
])
def test_workflow_capture_reports_progress_only_when_started(workflow_editor, monkeypatch, running, focused, icon):
    game = Mock()
    game.is_game_running.return_value = running
    game.switch_to_game.return_value = focused
    monkeypatch.setattr(workflow, "get_game_controller", lambda: game)
    capture = Mock()
    monkeypatch.setattr(workflow.tool, "start_workflow_capture", capture)
    workflow_editor.captureTemplateButton.click()
    assert game.switch_to_game.called == running
    bar = _notice(workflow_editor, icon, 2500 if focused else 5000)
    if focused:
        capture.assert_called_once_with("template", "测试")
        assert bar.content == tr("截图窗口打开后，请框选并保存为流程素材")
    else:
        capture.assert_not_called()


@pytest.fixture
def capture_manager(workflow_editor, monkeypatch):
    application = Mock()
    application.activeWindow.return_value = workflow_editor
    monkeypatch.setattr(workflow.tool, "QApplication", application)
    manager = workflow.tool.ToolManager()
    monkeypatch.setattr(workflow.tool, "_tool_manager", manager)
    return manager


def test_workflow_capture_error_uses_notice(workflow_editor, capture_manager, qtbot, monkeypatch):
    capture_manager.screenshot_data = object()  # 上次截图仍在内存中
    monkeypatch.setattr(workflow.tool, "get_control_backend", lambda _: "cloud")
    monkeypatch.setattr(workflow.tool.Screenshot, "take_screenshot", Mock(return_value=None))
    show = Mock()
    capture_manager.signals.show_window.connect(show)
    with qtbot.waitSignal(capture_manager.signals.show_error):
        workflow.tool.start_workflow_capture("template", "测试")
    show.assert_not_called()
    assert _notice(workflow_editor, InfoBarIcon.ERROR, 5000).content == capture_manager.screenshot_error_message


def test_capture_window_creation_failure_is_reported(workflow_editor, capture_manager, monkeypatch):
    monkeypatch.setattr(workflow.tool, "ScreenshotApp", Mock(side_effect=RuntimeError("window")))
    capture_manager.screenshot_data = object()
    capture_manager.show_screenshot_window()
    assert _notice(workflow_editor, InfoBarIcon.ERROR, 5000).content == tr("无法打开截图窗口，请重试")
