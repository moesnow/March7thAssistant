import ctypes
import os
from pathlib import Path
import runpy
import sys
from subprocess import list2cmdline
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from utils import desktop_twin, runs, uac_free
from utils.windows_session import SessionIdentity


@pytest.mark.skipif(sys.platform != "win32", reason="Windows 分身入口")
def test_startup_failure_uses_host_logs_before_data_initialization(tmp_path, monkeypatch):
    from utils import console, data_migration, dpi, paths

    entry = Path(__file__).resolve().parents[2] / "main.py"
    layout = paths.select(tmp_path, tmp_path / "custom")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(paths, "init_process_paths", lambda *_: str(tmp_path))
    monkeypatch.setattr(console, "ensure_utf8_output", lambda: None)
    monkeypatch.setattr(dpi, "configure_dpi_awareness", lambda: None)
    monkeypatch.setattr(data_migration, "initialize", Mock(side_effect=AssertionError("不应提前迁移")))
    monkeypatch.setattr(sys, "argv", [str(entry), "--desktop-twin-session", "1", "2", "3", "4",
                                     "--data-session", layout.serialize()])
    monkeypatch.setenv(desktop_twin.SESSION_ENV, "")
    monkeypatch.setattr(desktop_twin.SessionContext, "check",
                        Mock(side_effect=ValueError("private-account")))
    monkeypatch.setattr(ctypes.windll.kernel32, "GetConsoleWindow", lambda: 0)
    with pytest.raises(SystemExit) as exited:
        runpy.run_path(str(entry))
    assert exited.value.code == 1
    text = (layout.root / "logs/desktop-twin.log").read_text(encoding="utf-8")
    assert "校验分身任务会话" in text and "private-account" not in text and str(tmp_path) not in text


def test_twin_diagnostics_rotates_and_respects_readonly_role(isolated_layout, monkeypatch):
    from utils import desktop_twin_diagnostics as diagnostics, paths

    path = isolated_layout.path(paths.LOGS) / diagnostics.LOG_NAME
    monkeypatch.setenv("MARCH7TH_CONFIG_READONLY", "1")
    diagnostics.record_error("只读")
    assert not path.exists()
    monkeypatch.delenv("MARCH7TH_CONFIG_READONLY")
    monkeypatch.setattr(diagnostics, "MAX_BYTES", 1)
    for stage in ("最早一次", "上一次", "最新一次"):
        diagnostics.record_error(stage)
    assert "最新一次" in path.read_text(encoding="utf-8")
    assert "上一次" in path.with_suffix(".1.log").read_text(encoding="utf-8")
    assert len(list(path.parent.glob("desktop-twin*.log"))) == 2


def test_only_new_child_session_can_be_claimed(monkeypatch):
    monkeypatch.setattr(desktop_twin, "process_session_id", lambda: 1)
    monkeypatch.setattr(desktop_twin, "child_session_id", lambda: 2)
    monkeypatch.setattr(desktop_twin, "_session_account", lambda session_id: "PC\\Player")
    info = SimpleNamespace(active=True, logon_time=100, identity=SessionIdentity(2, 100))
    monkeypatch.setattr(desktop_twin, "session_info", lambda session_id: info)

    with pytest.raises(desktop_twin.DesktopTwinError):
        desktop_twin.claim_child_session(101)
    assert desktop_twin.claim_child_session(99) == SessionIdentity(2, 100)


@pytest.mark.parametrize(("child_id", "disconnected", "logon_time", "sid", "eligible"), [
    (6, True, 200, "same", True),
    (6, False, 200, "same", False),
    (6, True, 0, "same", False),
    (6, True, 200, "different", False),
    (1, True, 200, "same", False),
])
def test_disconnected_child_must_be_current_accounts_logged_in_child(
    monkeypatch, child_id, disconnected, logon_time, sid, eligible,
):
    identity = SessionIdentity(child_id, logon_time)
    info = SimpleNamespace(disconnected=disconnected, logon_time=logon_time, identity=identity)
    monkeypatch.setattr(desktop_twin, "child_session_id", lambda: child_id)
    monkeypatch.setattr(desktop_twin, "process_session_id", lambda: 1)
    monkeypatch.setattr(desktop_twin, "session_info", lambda _: info)
    monkeypatch.setattr(uac_free, "current_user_sid", lambda: "same")
    monkeypatch.setattr(desktop_twin, "_session_sid", lambda session_id: "same" if session_id == 1 else sid)

    assert desktop_twin.disconnected_child_session() == (identity if eligible else None)


@pytest.mark.parametrize("outcome", ["same", "taken", "reused"])
def test_reserve_disconnected_child_rechecks_session_under_lock(monkeypatch, outcome):
    identity = SessionIdentity(6, 200)
    lease = Mock()
    reserve = Mock(return_value=lease)
    query = Mock(return_value=SessionIdentity(6, 202) if outcome == "reused" else identity)
    monkeypatch.setattr(desktop_twin, "reserve_connection", reserve)
    monkeypatch.setattr(desktop_twin, "connection_reserved", lambda _: outcome == "taken")
    monkeypatch.setattr(desktop_twin, "disconnected_child_session", query)

    if outcome == "same":
        assert desktop_twin.reserve_disconnected_child(identity) is lease
        lease.Close.assert_not_called()
    else:
        with pytest.raises(desktop_twin.DesktopTwinError):
            desktop_twin.reserve_disconnected_child(identity)
        lease.Close.assert_called_once_with()
    reserve.assert_called_once_with()


def test_logoff_refuses_reused_session_id(monkeypatch):
    logoff = Mock()
    monkeypatch.setitem(sys.modules, "win32ts", SimpleNamespace(WTSLogoffSession=logoff))
    monkeypatch.setattr(desktop_twin, "process_session_id", lambda: 1)
    monkeypatch.setattr(desktop_twin, "child_session_id", lambda: 2)
    monkeypatch.setattr(desktop_twin, "session_info", lambda _: SimpleNamespace(identity=SessionIdentity(2, 200)))

    assert not desktop_twin.logoff_owned_session(SessionIdentity(2, 100))
    logoff.assert_not_called()
    assert desktop_twin.logoff_owned_session(SessionIdentity(2, 200))
    logoff.assert_called_once_with(None, 2, False)


def test_signout_waits_for_session_removal_when_details_are_unavailable(monkeypatch):
    denied = OSError("会话正在注销")
    denied.winerror = 5
    removed = OSError("会话已移除")
    removed.winerror = 2
    monkeypatch.setattr(desktop_twin, "session_info", Mock(side_effect=[denied, removed]))
    sessions = Mock(side_effect=[[{"SessionId": 1}, {"SessionId": 2}], [{"SessionId": 1}]])
    monkeypatch.setitem(sys.modules, "win32ts", SimpleNamespace(WTSEnumerateSessions=sessions))

    identity = SessionIdentity(2, 200)
    assert desktop_twin.session_exists(identity)
    assert not desktop_twin.session_exists(identity)


def test_child_gui_refuses_to_run_on_parent_desktop(monkeypatch):
    monkeypatch.setattr(desktop_twin, "process_create_time", lambda _: 100.0)
    monkeypatch.setattr(desktop_twin, "process_session_id", lambda pid=None: 1)
    query = Mock()
    monkeypatch.setattr(desktop_twin, "session_info", query)
    context = desktop_twin.SessionContext(SessionIdentity(2, 200), 42, 100.0)

    with pytest.raises(desktop_twin.DesktopTwinError, match="未在指定"):
        context.check()
    query.assert_not_called()


def test_forced_normal_run_does_not_replace_desktop_twin_lock(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(runs.paths, '_layout', runs.paths.select(tmp_path))
    monkeypatch.setattr(runs, "is_process_alive", lambda pid, _: pid == 42)
    desktop = {"run_id": "desktop", "pid": 42, "invoker": runs.INVOKER_DESKTOP_TWIN}
    normal = {"run_id": "normal", "pid": 43, "invoker": "cli"}

    assert runs.acquire_run_lock(desktop) == (True, None)
    assert runs.acquire_run_lock(normal, force=True) == (False, desktop)
    assert runs.read_active_run() == desktop


@pytest.mark.skipif(sys.platform != "win32", reason="Windows Task Scheduler COM")
def test_launcher_task_uses_runex_for_cli_worker(monkeypatch, tmp_path):
    import win32com.client
    from utils import uac_free

    monkeypatch.chdir(tmp_path)
    snapshot = desktop_twin.paths.select(tmp_path, tmp_path / "custom").serialize()
    monkeypatch.setenv(desktop_twin.paths.SESSION_ENV, snapshot)
    entry = tmp_path / "main.py"
    entry.touch()
    scheduler = Mock()
    root = scheduler.GetFolder.return_value
    definition = scheduler.NewTask.return_value
    action = definition.Actions.Create.return_value
    registered = root.RegisterTaskDefinition.return_value
    monkeypatch.setattr(win32com.client, "Dispatch", lambda _: scheduler)
    monkeypatch.setattr(uac_free, "current_user_sid", lambda: "S-1-5-21-1234")
    monkeypatch.setattr(desktop_twin, "owned_session_info", lambda _: SimpleNamespace(active=True))
    monkeypatch.setattr(desktop_twin, "process_create_time", lambda _: 100.0)
    launcher = desktop_twin.ScheduledLauncher()
    launcher.start_worker(SessionIdentity(7, 200), ["daily", "--run-id", "20261226-000000-abcd"])

    assert definition.Principal.RunLevel == 1
    assert action.Path == sys.executable
    assert action.WorkingDirectory == str(tmp_path)
    assert action.Arguments == list2cmdline([
        str(entry), "daily", "--run-id", "20261226-000000-abcd",
        "--desktop-twin-session", "7", "200", str(os.getpid()), "100.0",
        "--non-interactive", "--data-session", snapshot,
    ])
    registered.RunEx.assert_called_once_with(None, 4, 7, "")
    root.DeleteTask.assert_not_called()
    task_name = root.RegisterTaskDefinition.call_args.args[0]
    launcher.remove_registration()
    root.DeleteTask.assert_called_once_with(task_name, 0)


def test_shell_start_command_and_event_names(monkeypatch, tmp_path):
    from utils import desktop_twin_shell

    assert desktop_twin_shell.shell_local_event_name(7) == r"Local\March7thAssistant_DesktopTwinShell_7"
    assert desktop_twin_shell.shell_session_event_name(7) == r"Session\7\March7thAssistant_DesktopTwinShell_7"
    monkeypatch.setattr(desktop_twin.paths, "executable_dir", lambda: tmp_path)
    (tmp_path / "main.py").touch()
    work_dir, cmd = desktop_twin.shell_start_command()
    assert work_dir == str(tmp_path)
    assert "main.py --desktop-twin-shell" in cmd
    assert len(cmd) < 255


def test_managed_gui_has_distinct_local_instance_keys():
    main = desktop_twin.launcher_server_key()
    assert desktop_twin.launcher_server_key(7) == f"{main}_7"
    assert desktop_twin.launcher_server_key(9) == f"{main}_9"


@pytest.mark.skipif(sys.platform != "win32", reason="Windows 进程会话")
def test_launch_game_in_session_reuses_running_or_starts_fullscreen(monkeypatch, tmp_path):
    from types import SimpleNamespace

    game_exe = tmp_path / "StarRail.exe"
    game_exe.write_bytes(b"")
    config = SimpleNamespace(get_value=lambda key, default=None: str(game_exe) if key == "game_path" else default)
    identity = SessionIdentity(7, 200)
    monkeypatch.setattr(desktop_twin, "check_game_config", Mock())
    monkeypatch.setattr(desktop_twin, "game_running_in_session", Mock(return_value=True))
    launch_mock = Mock()
    monkeypatch.setattr(desktop_twin, "ScheduledLauncher", lambda: launch_mock)
    assert desktop_twin.launch_game_in_session(identity, config, logger=Mock()) is False
    launch_mock.start_program.assert_not_called()

    monkeypatch.setattr(desktop_twin, "game_running_in_session", Mock(return_value=False))
    monkeypatch.setattr(desktop_twin, "_prepare_fullscreen_game_settings", Mock())
    import utils.temporary_graphics as tg
    monkeypatch.setattr(tg, "recover_temporary_graphics", Mock())
    assert desktop_twin.launch_game_in_session(identity, config, logger=Mock()) is True
    launch_mock.start_program.assert_called_once_with(identity, str(game_exe), working_dir=str(tmp_path))
    launch_mock.remove_registration.assert_called_once_with()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows 进程会话")
def test_game_cleanup_does_not_terminate_main_session_or_other_executable(monkeypatch, tmp_path):
    import getpass

    from module.game.local import LocalGameController
    from utils import windows_session

    game_path = str(tmp_path / "StarRail.exe")
    processes = [Mock(pid=pid, info={"name": "StarRail.exe", "username": "PC\\Player"}) for pid in (10, 11, 12)]
    for proc, path in zip(processes, (game_path, str(tmp_path / "other" / "StarRail.exe"), game_path)):
        proc.exe.return_value = path
    monkeypatch.setattr(getpass, "getuser", lambda: "Player")
    monkeypatch.setattr(desktop_twin.psutil, "process_iter", lambda attrs: processes)
    monkeypatch.setattr(windows_session, "process_session_id", lambda pid=None: 1 if pid == 10 else 2)

    assert LocalGameController.terminate_named_process("StarRail", executable=game_path)
    processes[0].terminate.assert_not_called()
    processes[1].terminate.assert_not_called()
    processes[2].terminate.assert_called_once()
