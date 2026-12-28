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
    assert f'"{tmp_path / "main.py"}" --desktop-twin-shell' in cmd
    assert len(cmd) < 255

    monkeypatch.setattr(desktop_twin.sys, "frozen", True, raising=False)
    (tmp_path / "m7a.exe").touch()
    work_dir_frozen, cmd_frozen = desktop_twin.shell_start_command()
    assert work_dir_frozen == str(tmp_path)
    assert cmd_frozen == f'"{tmp_path / "m7a.exe"}" --desktop-twin-shell'
    assert len(cmd_frozen) < 255


def _make_fake_winreg(store):
    class FakeKey:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

    fake = SimpleNamespace(
        HKEY_CURRENT_USER="HKCU",
        KEY_QUERY_VALUE=1,
        KEY_SET_VALUE=2,
        KEY_WOW64_64KEY=0x0100,
        REG_SZ=1,
        REG_EXPAND_SZ=2,
    )

    def create_key(hive, subkey, reserved, access):
        store.setdefault((hive, subkey), {})
        return FakeKey()

    def open_key(hive, subkey, reserved, access):
        if (hive, subkey) not in store:
            raise FileNotFoundError(subkey)
        return FakeKey()

    def query_value(key, name):
        values = store[("HKCU", r"Software\Microsoft\Windows\CurrentVersion\Policies\System")]
        if name not in values:
            raise FileNotFoundError(name)
        return values[name]

    def set_value(key, name, reserved, kind, value):
        values = store.setdefault(("HKCU", r"Software\Microsoft\Windows\CurrentVersion\Policies\System"), {})
        values[name] = (value, kind)

    def delete_value(key, name):
        values = store[("HKCU", r"Software\Microsoft\Windows\CurrentVersion\Policies\System")]
        if name not in values:
            raise FileNotFoundError(name)
        del values[name]

    fake.CreateKeyEx = create_key
    fake.OpenKey = open_key
    fake.QueryValueEx = query_value
    fake.SetValueEx = set_value
    fake.DeleteValue = delete_value
    return fake


def test_custom_shell_override_lifecycle(monkeypatch, tmp_path):
    from utils import desktop_twin_shell as dts

    monkeypatch.setattr(dts.sys, "platform", "win32")
    registered = []
    monkeypatch.setattr(dts.atexit, "register", registered.append)
    store = {}
    fake_winreg = _make_fake_winreg(store)
    monkeypatch.setitem(sys.modules, "winreg", fake_winreg)
    record = tmp_path / "override.json"
    key_id = ("HKCU", dts.POLICIES_SYSTEM_KEY)

    try:
        # 1. 原先不存在 Shell 时，activate 写入，restore 删除并清理记录。
        ov = dts.CustomShellOverride(record)
        assert ov.activate('"C:\\app\\m7a.exe" --desktop-twin-shell') is True
        assert ov.active is True
        assert len(registered) == 1
        assert store[key_id]["Shell"] == ('"C:\\app\\m7a.exe" --desktop-twin-shell', fake_winreg.REG_SZ)
        assert record.is_file()
        assert ov.restore() is True
        assert ov.active is False
        assert "Shell" not in store[key_id]
        assert not record.exists()

        # 2. 原先存在 Shell（含类型）时，双次 activate 仍保留最原始值，restore 精确还原。
        store[key_id]["Shell"] = ("%SystemRoot%\\custom.exe", fake_winreg.REG_EXPAND_SZ)
        assert ov.activate("cmd1") is True
        assert ov.activate("cmd2") is True
        assert store[key_id]["Shell"] == ("cmd2", fake_winreg.REG_SZ)
        assert ov.restore() is True
        assert store[key_id]["Shell"] == ("%SystemRoot%\\custom.exe", fake_winreg.REG_EXPAND_SZ)
        assert not record.exists()

        # 3. 外部已修改 Shell 时，restore 不覆盖外部值。
        assert ov.activate("cmd3") is True
        store[key_id]["Shell"] = ("external.exe", fake_winreg.REG_SZ)
        assert ov.restore() is True
        assert store[key_id]["Shell"] == ("external.exe", fake_winreg.REG_SZ)
        assert not record.exists()

        # 4. recover_stale_shell_override 遇 PermissionError 静默返回 False。
        assert ov.activate("cmd4") is True
        def deny(*args, **kwargs):
            raise PermissionError("access denied")
        monkeypatch.setattr(fake_winreg, "OpenKey", deny)
        assert dts.recover_stale_shell_override(record) is False
    finally:
        record.unlink(missing_ok=True)


def test_run_shell_host_console_failsafe(monkeypatch):
    from utils import desktop_twin_shell as dts

    monkeypatch.setattr(dts.sys, "platform", "win32")
    monkeypatch.delenv(dts._TEST_BYPASS_ENV, raising=False)
    monkeypatch.setattr(dts, "_hide_console_window", lambda: None)
    monkeypatch.setattr(dts, "recover_stale_shell_override", lambda: False)
    monkeypatch.setattr(dts, "current_session_id", lambda: 1)
    monkeypatch.setattr(dts, "is_rdp_child_session", lambda sid=None: False)
    monkeypatch.setattr(dts, "host_connection_pending", lambda: False)

    launched = []
    monkeypatch.setattr(dts, "_launch_fallback_explorer", lambda: launched.append(True))

    monkeypatch.setattr(dts, "_taskbar_exists", lambda: False)
    assert dts.run_shell_host() == 0
    assert launched == [True]

    launched.clear()
    monkeypatch.setattr(dts, "_taskbar_exists", lambda: True)
    assert dts.run_shell_host() == 0
    assert launched == []

    # 普通 RDP 会话（无宿主持有连接互斥体）也应立即恢复 Explorer。
    launched.clear()
    monkeypatch.setattr(dts, "current_session_id", lambda: 2)
    monkeypatch.setattr(dts, "is_rdp_child_session", lambda sid=None: True)
    monkeypatch.setattr(dts, "_taskbar_exists", lambda: False)
    assert dts.run_shell_host() == 0
    assert launched == [True]


@pytest.mark.skipif(sys.platform != "win32", reason="Windows 注册表显示设置")
def test_prepare_fullscreen_game_settings_uses_utils_game_options(monkeypatch, tmp_path):
    import utils.game_options as game_options
    import utils.registry.game_auto_hdr as auto_hdr
    import utils.registry.star_rail_setting as srs

    monkeypatch.setattr(srs, "get_registry_key_path", lambda game_path: "")
    monkeypatch.setattr(auto_hdr, "get_game_auto_hdr", lambda game_path: "disable")
    called = []
    monkeypatch.setattr(
        game_options,
        "game_option_enabled",
        lambda config, name: (called.append(name), False)[1],
    )
    logger = Mock()
    desktop_twin._prepare_fullscreen_game_settings(str(tmp_path / "StarRail.exe"), Mock(), logger=logger)
    assert called == ["auto_battle_detect_enable"]
    logger.warning.assert_not_called()


def test_managed_gui_has_distinct_local_instance_keys():
    main = desktop_twin.launcher_server_key()
    assert desktop_twin.launcher_server_key(7) == f"{main}_7"
    assert desktop_twin.launcher_server_key(9) == f"{main}_9"


@pytest.mark.skipif(sys.platform != "win32", reason="Windows 进程会话")
def test_launch_game_in_session_reuses_running_or_starts_fullscreen(monkeypatch, tmp_path):
    import os
    from types import SimpleNamespace

    game_exe = tmp_path / "StarRail.exe"
    other_exe = tmp_path / "other" / "StarRail.exe"
    game_exe.write_bytes(b"")
    other_exe.parent.mkdir()
    other_exe.write_bytes(b"")
    config = SimpleNamespace(get_value=lambda key, default=None: str(game_exe) if key == "game_path" else default)
    identity = SessionIdentity(7, 200)
    monkeypatch.setattr(desktop_twin, "check_game_config", Mock())
    monkeypatch.setattr(
        desktop_twin, "running_game_paths_in_session",
        Mock(return_value=[os.path.normcase(os.path.abspath(str(game_exe)))]),
    )
    launch_mock = Mock()
    monkeypatch.setattr(desktop_twin, "ScheduledLauncher", lambda: launch_mock)
    assert desktop_twin.launch_game_in_session(identity, config, logger=Mock()) is False
    launch_mock.start_program.assert_not_called()

    # 不同路径的同名客户端不能被误复用。
    monkeypatch.setattr(
        desktop_twin, "running_game_paths_in_session",
        Mock(return_value=[os.path.normcase(os.path.abspath(str(other_exe)))]),
    )
    with pytest.raises(desktop_twin.DesktopTwinError, match="其他路径"):
        desktop_twin.launch_game_in_session(identity, config, logger=Mock())
    launch_mock.start_program.assert_not_called()

    monkeypatch.setattr(desktop_twin, "running_game_paths_in_session", Mock(return_value=[]))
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


@pytest.mark.skipif(sys.platform != "win32", reason="Windows child session cleanup")
def test_cleanup_stray_apps_in_session_protects_system_game_and_descendants(monkeypatch):
    import getpass
    import os
    from pathlib import Path
    from types import SimpleNamespace
    import psutil
    import utils.desktop_twin as dt
    import utils.desktop_twin_shell as dts
    from utils.windows_session import SessionIdentity

    terminated = []
    current_user = getpass.getuser()
    win_dir = os.environ.get("SystemRoot") or r"C:\Windows"
    prog_files = os.environ.get("ProgramFiles") or r"C:\Program Files"
    home = str(Path.home())

    class FakeProc:
        def __init__(self, pid, ppid, name, username, exe, *, sid=2, access_denied=False):
            self.info = {"pid": pid, "ppid": ppid, "name": name, "username": username}
            self._exe = exe
            self._sid = sid
            self._access_denied = access_denied

        def exe(self):
            if self._access_denied:
                raise psutil.AccessDenied(self.info["pid"])
            return self._exe

        def terminate(self):
            terminated.append(self.info["name"])

    procs = [
        # 应清理：子会话内当前用户的无关自启应用
        FakeProc(101, 50, "Weixin.exe", f"PC\\{current_user}", r"C:\Program Files\Tencent\Weixin\Weixin.exe"),
        FakeProc(102, 101, "WeChatAppEx.exe", f"PC\\{current_user}", r"C:\Users\u\AppData\Roaming\Tencent\WeChatAppEx.exe"),
        FakeProc(103, 50, "WinMemoryCleaner.exe", f"PC\\{current_user}", os.path.join(home, "Downloads", "WinMemoryCleaner.exe")),
        # 不应清理：主会话/控制台会话进程
        FakeProc(201, 50, "QQ.exe", f"PC\\{current_user}", r"C:\Program Files\Tencent\QQNT\QQ.exe", sid=1),
        # 不应清理：SYSTEM 进程
        FakeProc(202, 4, "svchost.exe", "NT AUTHORITY\\SYSTEM", os.path.join(win_dir, "System32", "svchost.exe")),
        # 不应清理：Windows 系统目录与驱动组件
        FakeProc(203, 50, "sihost.exe", f"PC\\{current_user}", os.path.join(win_dir, "System32", "sihost.exe")),
        FakeProc(204, 50, "rdpclip.exe", f"PC\\{current_user}", os.path.join(win_dir, "System32", "rdpclip.exe")),
        FakeProc(205, 50, "LenovoIS.exe", f"PC\\{current_user}", os.path.join(win_dir, "System32", "DriverStore", "LenovoIS.exe")),
        # 不应清理：Windows 内置应用
        FakeProc(206, 50, "ShellHost.exe", f"PC\\{current_user}", os.path.join(prog_files, "WindowsApps", "Microsoft.Shell_1.0", "ShellHost.exe")),
        # 不应清理：无法读取路径的进程
        FakeProc(207, 50, "Protected.exe", f"PC\\{current_user}", "", access_denied=True),
        # 不应清理：小助手、游戏、游戏浏览器以及游戏后代进程
        FakeProc(301, 50, "m7a.exe", f"PC\\{current_user}", r"D:\Apps\M7A\m7a.exe"),
        FakeProc(302, 50, "StarRail.exe", f"PC\\{current_user}", r"D:\Games\Star Rail\StarRail.exe"),
        FakeProc(303, 302, "ZFGameBrowser.exe", f"PC\\{current_user}", r"D:\Games\Star Rail\ZFGameBrowser.exe"),
        FakeProc(304, 302, "GameHelper.exe", f"PC\\{current_user}", r"C:\Temp\GameHelper.exe"),
    ]
    sid_map = {p.info["pid"]: p._sid for p in procs}

    monkeypatch.setattr(dt, "process_session_id", lambda pid=None: 1 if pid is None else sid_map.get(pid, 1))
    monkeypatch.setattr(dts, "active_console_session_id", lambda: 1)
    monkeypatch.setattr(dt, "owned_session_info", lambda ident: SimpleNamespace(active=True, identity=ident))
    monkeypatch.setattr(psutil, "process_iter", lambda attrs: list(procs))

    identity = SessionIdentity(2, 1000)
    # 即使误传用户主目录与盘符根目录，也必须被拒绝，不得放行 Downloads 里的无关程序。
    cleaned = dt.cleanup_stray_apps_in_session(
        identity,
        allowed_roots=[home, "C:\\", r"D:\Apps\M7A", r"D:\Games\Star Rail"],
    )
    assert cleaned == ["Weixin.exe", "WeChatAppEx.exe", "WinMemoryCleaner.exe"]
    assert terminated == ["Weixin.exe", "WeChatAppEx.exe", "WinMemoryCleaner.exe"]

    # 安全边界：主会话/控制台会话/未归属/非活动会话一律不清理。
    terminated.clear()
    assert dt.cleanup_stray_apps_in_session(SessionIdentity(1, 1000)) == []
    monkeypatch.setattr(dt, "owned_session_info", lambda ident: None)
    assert dt.cleanup_stray_apps_in_session(identity) == []
    assert terminated == []


@pytest.mark.skipif(sys.platform != "win32", reason="Windows Task Scheduler COM")
def test_launcher_task_uses_runex_for_gui_entry(monkeypatch, tmp_path):
    import win32com.client
    from utils import uac_free

    monkeypatch.chdir(tmp_path)
    snapshot = desktop_twin.paths.select(tmp_path, tmp_path / "custom").serialize()
    monkeypatch.setenv(desktop_twin.paths.SESSION_ENV, snapshot)
    entry = tmp_path / "app.py"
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
    launcher.start(SessionIdentity(7, 200))

    assert definition.Principal.RunLevel == 1
    assert action.Path == sys.executable
    assert action.WorkingDirectory == str(tmp_path)
    assert action.Arguments == list2cmdline([
        str(entry), "--desktop-twin-session", "7", "200", str(os.getpid()), "100.0", "--data-session", snapshot,
    ])
    registered.RunEx.assert_called_once_with(None, 4, 7, "")
    root.DeleteTask.assert_not_called()
    task_name = root.RegisterTaskDefinition.call_args.args[0]
    launcher.remove_registration()
    root.DeleteTask.assert_called_once_with(task_name, 0)


def test_normalize_desktop_twin_mode():
    assert desktop_twin.normalize_desktop_twin_mode("game_only") == desktop_twin.DESKTOP_TWIN_MODE_GAME_ONLY
    assert desktop_twin.normalize_desktop_twin_mode("desktop") == desktop_twin.DESKTOP_TWIN_MODE_DESKTOP
    assert desktop_twin.normalize_desktop_twin_mode(None) == desktop_twin.DESKTOP_TWIN_MODE_DESKTOP
    assert desktop_twin.normalize_desktop_twin_mode("unknown") == desktop_twin.DESKTOP_TWIN_MODE_DESKTOP
