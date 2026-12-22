import sys
from unittest.mock import patch

import pytest

from app.common.notice import NoticeLevel


pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows-only")


def test_unlock_fps_shows_actual_error_and_logs_traceback():
    from app.tools_interface import ToolsInterface

    with patch("utils.registry.star_rail_setting.get_game_fps", side_effect=PermissionError("Access denied")), \
            patch("app.tools_interface.show_notice") as notice, \
            patch("app.tools_interface.log.error") as mock_log:
        ToolsInterface._ToolsInterface__onUnlockfpsCardClicked(object())

    assert notice.call_args.args == (NoticeLevel.ERROR, "PermissionError: Access denied（详情见日志）")
    assert notice.call_args.kwargs["duration"] == 5000
    assert "Traceback" in mock_log.call_args.args[0]
    assert "PermissionError: Access denied" in mock_log.call_args.args[0]


def test_unlock_fps_bounds_multiline_error():
    from app.tools_interface import ToolsInterface

    message = "first line\n" + "long details " * 100
    with patch("utils.registry.star_rail_setting.get_game_fps", side_effect=OSError(message)), \
            patch("app.tools_interface.show_notice") as notice, \
            patch("app.tools_interface.log.error") as log:
        ToolsInterface._ToolsInterface__onUnlockfpsCardClicked(object())
    level, content = notice.call_args.args
    assert level is NoticeLevel.ERROR
    assert len(content) < 100
    assert "\n" not in content
    assert "…" in content
    assert message in log.call_args.args[0]


@pytest.mark.parametrize("value", [None, b'{"Quality": 3}\x00'])
def test_unlock_fps_missing_setting_explains_custom_quality(value):
    from app.tools_interface import ToolsInterface

    with patch("utils.registry.star_rail_setting.read_registry_value", return_value=value), \
            patch("utils.registry.star_rail_setting.write_registry_value") as write, \
            patch("app.tools_interface.show_notice") as notice:
        ToolsInterface._ToolsInterface__onUnlockfpsCardClicked(object())
    assert notice.call_args.args == (NoticeLevel.ERROR, "请将游戏图像质量修改为自定义后重试")
    write.assert_not_called()


@pytest.mark.parametrize("current,target", [(60, 120), (120, 60)])
def test_fps_button_toggles_registered_value(qtbot, current, target):
    from app.tools_interface import ToolsInterface

    with patch("utils.registry.star_rail_setting.get_game_fps", return_value=current), \
            patch("utils.registry.star_rail_setting.set_game_fps") as write, \
            patch("app.tools_interface.show_notice") as notice:
        page = ToolsInterface()
        qtbot.addWidget(page)
        page.unlockfpsCard.button.click()
    write.assert_called_once_with(target)
    assert notice.call_args.args == (NoticeLevel.SUCCESS, "")
    assert str(target) in notice.call_args.kwargs["title"]
