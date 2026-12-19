"""用合成图像和隔离的剪贴板验证截图工具的结果弹窗。"""
from unittest.mock import Mock

import pytest
from PIL import Image
from PySide6.QtCore import Qt
from qfluentwidgets import InfoBarIcon

from app.common.icon import NoticeIcon
from module.localization import tr
from tasks.tool import screenshot


@pytest.fixture
def tool(qtbot, monkeypatch):
    # 不启动真实的 OCR、置顶计时器或系统剪贴板。
    monkeypatch.setattr(screenshot, "ocr", Mock())
    monkeypatch.setattr(screenshot.ScreenshotApp, "setup_ui", lambda self: None)
    monkeypatch.setattr(screenshot.clipboard, "copy", Mock())
    window = screenshot.ScreenshotApp(Image.new("RGB", (320, 200)))
    qtbot.addWidget(window)
    window.resize(900, 650)
    window.dpi_scale = 1
    window.get_selection_info = Mock(return_value=(1, 2, 3, 4))
    window.update_canvas = Mock()
    monkeypatch.setattr(screenshot.MessageBox, "exec", lambda box: box.show())
    return window


def result(tool, icon):
    box, = tool.findChildren(screenshot.MessageBox)
    symbol, = box.findChildren(NoticeIcon)
    assert symbol._icon == icon
    assert box.contentLabel.textInteractionFlags() & Qt.TextInteractionFlag.TextSelectableByMouse
    assert box.cancelButton.isHidden()
    return box.contentLabel.text()


def test_missing_region_warns_before_copying(tool):
    tool.get_selection_info.return_value = None
    tool.copy_coordinate_result_to_clipboard()
    assert tr("还没有选择区域呢") in result(tool, InfoBarIcon.WARNING)
    screenshot.clipboard.copy.assert_not_called()


@pytest.mark.parametrize("copied", [True, False])
def test_coordinate_copy_is_a_separate_operation(tool, copied):
    if not copied:
        screenshot.clipboard.copy.side_effect = screenshot.clipboard.ClipboardError()
    tool.copy_coordinate_result_to_clipboard()
    message = result(tool, InfoBarIcon.SUCCESS if copied else InfoBarIcon.ERROR)
    assert screenshot.clipboard.copy.call_args.args[0] in message
    assert (tr("复制到剪贴板成功") if copied else tr("复制失败")) in message


@pytest.mark.parametrize("kind", ["template", "ocr"])
@pytest.mark.parametrize("copied", [True, False])
def test_saved_capture_remains_usable_after_copy_failure(tool, tmp_path, monkeypatch, kind, copied):
    target = tmp_path / "capture.png"
    monkeypatch.setattr(screenshot, "generate_capture_path", lambda *_: str(target))
    monkeypatch.setattr(screenshot, "to_workflow_relative_path", lambda *_: target.name)
    if not copied:
        screenshot.clipboard.copy.side_effect = screenshot.clipboard.ClipboardError()
    tool._save_workflow_capture(kind)
    with Image.open(target) as crop:
        assert crop.size == (3, 4)
    message = result(tool, InfoBarIcon.SUCCESS if copied else InfoBarIcon.WARNING)
    expression = screenshot.build_crop_expression(1, 2, 3, 4, 320, 200)
    screenshot.clipboard.copy.assert_called_once_with(target.name if kind == "template" else expression)
    assert target.name in message and expression in message
    assert (tr("已复制到剪贴板") if copied else tr("复制失败")) in message


def test_failed_capture_write_does_not_copy(tool, monkeypatch):
    monkeypatch.setattr(screenshot, "generate_capture_path", Mock(side_effect=OSError("disk full")))
    tool.save_workflow_template()
    assert "disk full" in result(tool, InfoBarIcon.ERROR)
    screenshot.clipboard.copy.assert_not_called()


@pytest.mark.parametrize("found, copied, icon", [
    (False, False, InfoBarIcon.INFORMATION),
    (True, False, InfoBarIcon.WARNING),
    (True, True, InfoBarIcon.SUCCESS),
])
def test_ocr_result_and_copy_are_distinct(tool, found, copied, icon):
    screenshot.ocr.recognize_multi_lines.return_value = [(None, ("sample", 1.0))] if found else []
    if not copied:
        screenshot.clipboard.copy.side_effect = screenshot.clipboard.ClipboardError()
    tool.show_ocr_selection()
    message = result(tool, icon)
    if found:
        assert "sample" in message
        assert (tr("复制到剪贴板成功") if copied else tr("复制失败")) in message
    else:
        screenshot.clipboard.copy.assert_not_called()


@pytest.mark.parametrize("size, icon", [
    (None, InfoBarIcon.ERROR), ((321, 200), InfoBarIcon.WARNING), ((16, 16), InfoBarIcon.SUCCESS),
])
def test_template_result_depends_on_file_and_size(tool, tmp_path, monkeypatch, size, icon):
    path = tmp_path / "template.png"
    if size:
        Image.new("RGB", size).save(path)
    else:
        path.touch()
    monkeypatch.setattr(screenshot.QFileDialog, "getOpenFileName", lambda *_: (str(path), ""))
    tool.match_template()
    assert result(tool, icon)
    assert tool.update_canvas.called == (icon == InfoBarIcon.SUCCESS)
