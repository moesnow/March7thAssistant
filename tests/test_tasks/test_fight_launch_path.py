import os
import sys
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from tasks.daily import fight


@pytest.mark.skipif(sys.platform != "win32", reason="Windows extended paths")
@pytest.mark.parametrize("mode", ["exe", "source"])
@pytest.mark.parametrize("entry", ["start", "gui"])
@pytest.mark.parametrize("path_kind", ["relative", "extended"])
def test_fight_launch_strips_extended_working_directory(tmp_path, monkeypatch, mode, entry, path_kind):
    tool = tmp_path / "星铁" / "Fhoe-Rail"
    tool.mkdir(parents=True)
    monkeypatch.chdir("\\\\?\\" + str(tmp_path))
    path = os.path.join("星铁", "Fhoe-Rail") if path_kind == "relative" else "\\\\?\\" + str(tool)
    config = SimpleNamespace(fight_path=path, fight_operation_mode=mode, fight_team_enable=False,
                             python_exe_path="python.exe", env={}, fight_timeout=1,
                             notify_template={"FightCompleted": "done"}, save_timestamp=Mock())
    monkeypatch.setattr(fight, "cfg", config)
    monkeypatch.setattr(fight.Fight, "before_start", lambda: True)
    monkeypatch.setattr(fight, "tool_settings", lambda *args, **kwargs: nullcontext())
    monkeypatch.setattr(fight.fhoe_config, "auto_config", lambda: None)
    monkeypatch.setattr(fight.screen, "change_to", lambda *args: None)
    monkeypatch.setattr(fight.Base, "send_notification_with_screenshot", lambda *args: None)
    launch = Mock(return_value=True)
    if entry == "start":
        monkeypatch.setattr(fight, "subprocess_with_timeout", launch)
    else:
        monkeypatch.setattr(fight.subprocess, "run", launch)

    assert getattr(fight.Fight, entry)() is True
    if entry == "start":
        command, _, cwd, _ = launch.call_args.args
        assert command == ([str(tool / "Fhoe-Rail.exe")] if mode == "exe" else ["python.exe", "fhoe.py"])
    else:
        cwd = launch.call_args.kwargs["cwd"]
    assert cwd == str(tool)
