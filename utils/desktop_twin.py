"""桌面分身的会话归属检查和定向 GUI 启动。"""

import ctypes
import hashlib
import os
import sys
from ctypes import wintypes
from pathlib import Path
from subprocess import list2cmdline
from typing import NamedTuple
from uuid import uuid4

import psutil

from utils import paths
from utils.desktop_twin_shell import SHELL_ARG
from utils.runs import process_create_time
from utils.windows_session import SessionIdentity, child_session_id, process_session_id, session_info

SESSION_ARG = "--desktop-twin-session"
SESSION_ENV = "MARCH7TH_DESKTOP_TWIN"
DESKTOP_TWIN_MODE_DESKTOP = "desktop"
DESKTOP_TWIN_MODE_GAME_ONLY = "game_only"
_CONNECTION_MUTEX = r"Global\March7thAssistant_DesktopTwin"
_RDP_START_PROGRAM_MAX_LEN = 255
DESKTOP_RESOLUTION = (1920, 1080)


def normalize_desktop_twin_mode(value) -> str:
    return DESKTOP_TWIN_MODE_GAME_ONLY if value == DESKTOP_TWIN_MODE_GAME_ONLY else DESKTOP_TWIN_MODE_DESKTOP


class DesktopTwinError(RuntimeError):
    pass


def _mutex_name(session_id):
    return _CONNECTION_MUTEX if session_id is None else f"{_CONNECTION_MUTEX}_{session_id}"


def reserve_connection(session_id=None):
    """进程退出时由系统释放，防止两个小助手同时尝试认领子会话。"""
    import win32api
    import win32event

    handle = win32event.CreateMutex(None, False, _mutex_name(session_id))
    if win32api.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
        handle.Close()
        raise DesktopTwinError("另一个小助手正在使用桌面分身")
    return handle


def connection_reserved(session_id=None):
    api = ctypes.WinDLL("kernel32", use_last_error=True)
    api.OpenMutexW.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR)
    api.OpenMutexW.restype = wintypes.HANDLE
    api.CloseHandle.argtypes = (wintypes.HANDLE,)
    handle = api.OpenMutexW(0x00100000, False, _mutex_name(session_id))  # SYNCHRONIZE
    if handle:
        api.CloseHandle(handle)
        return True
    error = ctypes.get_last_error()
    if error == 2:  # ERROR_FILE_NOT_FOUND
        return False
    if error == 5:  # ERROR_ACCESS_DENIED：另一个账户已创建
        return True
    raise ctypes.WinError(error)


def in_desktop_twin():
    return bool(os.environ.get(SESSION_ENV))


def launcher_path():
    return os.path.abspath(sys.executable if getattr(sys, "frozen", False) else "app.py")


def launcher_server_key(session_id=None):
    """主 GUI 沿用安装路径的键，分身 GUI 追加 Windows 会话 ID。"""
    path_hash = hashlib.sha1(launcher_path().encode("utf-8")).hexdigest()
    if sys.platform == "win32":
        key = f"March7thAssistant_{path_hash}"
    else:
        # macOS / POSIX 的 Unix domain socket 路径上限为 104 字节（且含 $TMPDIR 前缀）；
        # 常规情况缩短键名，若 $TMPDIR 本身过长则回退到 /tmp 下的每用户绝对路径，确保 listen 永不超长。
        key = f"m7a_{path_hash[:16]}"
        suffix = "" if session_id is None else f"_{session_id}"
        tmp_dir = os.environ.get("TMPDIR") or "/tmp"
        if len(os.path.join(tmp_dir, key + suffix).encode("utf-8")) >= 100:
            uid = os.getuid() if hasattr(os, "getuid") else 0
            key = f"/tmp/m7a_{uid}_{path_hash[:16]}"
    return key if session_id is None else f"{key}_{session_id}"


def _session_account(session_id):
    import win32ts

    user = win32ts.WTSQuerySessionInformation(None, session_id, win32ts.WTSUserName)
    domain = win32ts.WTSQuerySessionInformation(None, session_id, win32ts.WTSDomainName)
    if not user or not domain:
        raise DesktopTwinError("无法确认桌面会话的 Windows 账户")
    return f"{domain}\\{user}"


def _session_sid(session_id):
    import win32security

    sid, _, _ = win32security.LookupAccountName(None, _session_account(session_id))
    return win32security.ConvertSidToStringSid(sid)


def check_parent_session():
    from utils.uac_free import current_user_sid

    if _session_sid(process_session_id()) != current_user_sid():
        raise DesktopTwinError("请用当前桌面的登录账户启动小助手")


def check_child_available():
    existing = child_session_id()
    if existing is not None:
        raise DesktopTwinError(f"会话 {existing} 已占用桌面分身。请先注销该会话后重试")


def disconnected_child_session():
    """查询当前账户已断开但仍保留登录状态的本地子会话。"""
    from utils.uac_free import current_user_sid

    session_id = child_session_id()
    parent_id = process_session_id()
    if not session_id or session_id == parent_id:
        return None
    info = session_info(session_id)
    if not info.disconnected or not info.logon_time:
        return None
    sid = current_user_sid()
    if _session_sid(parent_id) == sid == _session_sid(session_id):
        return info.identity
    return None


def reserve_disconnected_child(identity):
    """持有连接锁时，重新确认用户所选的仍是同一个已断开的子会话。"""
    lease = reserve_connection()
    try:
        if connection_reserved(identity.session_id):
            raise DesktopTwinError("另一个小助手正在使用桌面分身")
        if disconnected_child_session() != identity:
            raise DesktopTwinError("会话身份已变化，请在 Windows 中检查分身")
    except Exception:
        lease.Close()
        raise
    return lease


def claim_child_session(started_at):
    """在 RDP 登录完成后，只认领此次连接后登录的同账户子会话。"""
    session_id = child_session_id()
    parent_id = process_session_id()
    if not session_id or session_id == parent_id:
        raise DesktopTwinError("无法确认独立的子会话")
    info = session_info(session_id)
    if not info.active or info.logon_time < started_at or not info.logon_time:
        raise DesktopTwinError("无法确认子会话由本次连接创建")
    if _session_account(session_id).casefold() != _session_account(parent_id).casefold():
        raise DesktopTwinError("分身与主桌面的登录账户不同")
    return info.identity


def owned_session_info(identity):
    """返回本次子会话的信息。消失或 ID 已复用时返回 None。"""
    if not identity.session_id or identity.session_id == process_session_id():
        return None
    if child_session_id() != identity.session_id:
        return None
    info = session_info(identity.session_id)
    return info if info.identity == identity else None


def logoff_owned_session(identity):
    import win32ts

    if owned_session_info(identity) is None:
        return False
    win32ts.WTSLogoffSession(None, identity.session_id, False)
    return True


def session_exists(identity):
    try:
        return session_info(identity.session_id).identity == identity
    except OSError as error:
        if getattr(error, "winerror", None) not in (2, 5, 1168, 7022):
            raise
        # 注销过程中详情可能暂时拒绝访问，确认会话已从列表移除后再收尾。
        import win32ts

        return any(entry["SessionId"] == identity.session_id
                   for entry in win32ts.WTSEnumerateSessions(None, 1, 0))


def _is_missing_process_error(error):
    if isinstance(error, psutil.NoSuchProcess):
        return True
    code = getattr(error, "winerror", None)
    if code is None and getattr(error, "args", ()):
        code = error.args[0] if isinstance(error.args[0], int) else None
    return code == 87  # ERROR_INVALID_PARAMETER: PID 已退出


def _normalized_exe_names(process_name, executable=None):
    targets = set()
    name = (process_name or "").strip().casefold()
    if name:
        targets.add(name)
        if not name.endswith(".exe"):
            targets.add(f"{name}.exe")
    if executable:
        exe_name = Path(executable).name.casefold()
        if exe_name:
            targets.add(exe_name)
    return targets


def check_game_config(config, session_id, *, game_path=None):
    if config.get_value("game_launch_method", "direct") != "direct":
        raise DesktopTwinError("桌面分身需要直接启动本地游戏")
    raw_path = game_path if game_path is not None else (config.get_value("game_path") or "")
    path = Path(raw_path)
    if not path.is_absolute() or path.suffix.lower() != ".exe" or not path.is_file():
        raise DesktopTwinError("请先在设置中填写本地游戏路径")
    for proc in psutil.process_iter(["name"]):
        if (proc.info["name"] or "").casefold() == path.name.casefold():
            try:
                if proc.is_running() and process_session_id(proc.pid) != session_id:
                    raise DesktopTwinError("请先关闭其他桌面会话中的游戏")
            except DesktopTwinError:
                raise
            except Exception as error:
                if _is_missing_process_error(error):
                    continue
                raise DesktopTwinError("无法核对其他桌面会话中的游戏进程，请先关闭其他桌面中的游戏") from None


def check_launcher_not_running_elsewhere(process_name, session_id, *, executable=None):
    targets = _normalized_exe_names(process_name, executable=executable)
    if not targets:
        return
    expected_path = os.path.normcase(os.path.abspath(executable)) if executable else None
    expected_dir = os.path.normcase(os.path.dirname(expected_path)) if expected_path else None
    for proc in psutil.process_iter(["name"]):
        proc_name = (proc.info["name"] or "").casefold()
        if proc_name not in targets:
            continue
        try:
            if not proc.is_running():
                continue
            if proc_name == "launcher.exe" and expected_path:
                proc_exe = os.path.normcase(os.path.abspath(proc.exe()))
                if proc_exe != expected_path and os.path.normcase(os.path.dirname(proc_exe)) != expected_dir:
                    continue
            if process_session_id(proc.pid) != session_id:
                raise DesktopTwinError("请先关闭其他桌面会话中的启动器（如主桌面托盘中的米哈游启动器）")
        except DesktopTwinError:
            raise
        except Exception as error:
            if _is_missing_process_error(error):
                continue
            raise DesktopTwinError("无法核对其他桌面会话中的启动器进程，请先关闭其他桌面中的米哈游启动器") from None


class SessionContext(NamedTuple):
    session: SessionIdentity
    host_pid: int
    host_create_time: float

    @classmethod
    def from_args(cls, args):
        session_id, logon_time, pid, create_time = args
        return cls(SessionIdentity(int(session_id), int(logon_time)), int(pid), float(create_time))

    @classmethod
    def from_environment(cls):
        value = os.environ.get(SESSION_ENV)
        return cls.from_args(value.split()) if value else None

    def as_args(self):
        return [str(self.session.session_id), str(self.session.logon_time),
                str(self.host_pid), str(self.host_create_time)]

    def check(self, *, require_active=True):
        if (not self.host_create_time or process_create_time(self.host_pid) != self.host_create_time
                or process_session_id(self.host_pid) == self.session.session_id):
            raise DesktopTwinError("桌面分身的控制窗口已退出或会话不符")
        if process_session_id() != self.session.session_id:
            raise DesktopTwinError("小助手未在指定的桌面分身内启动")
        info = session_info(self.session.session_id)
        if info.identity != self.session or (require_active and not info.active):
            raise DesktopTwinError("桌面分身已断开或会话身份已变化")
        return info


def _short_path(path: str) -> str:
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GetShortPathNameW.argtypes = (wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD)
    kernel32.GetShortPathNameW.restype = wintypes.DWORD
    size = kernel32.GetShortPathNameW(path, None, 0)
    if not size:
        return path
    buffer = ctypes.create_unicode_buffer(size)
    if not kernel32.GetShortPathNameW(path, buffer, size):
        return path
    return buffer.value


def shell_start_command() -> tuple[str, str]:
    """返回传给自定义外壳及 RDP SecuredSettings2 的 (work_dir, start_program)。

    必须指向非提权可执行文件（userinit.exe 不支持触发 UAC，否则会导致会话立即注销），
    使用完整绝对路径（Policies\\System\\Shell 没有独立 WorkDir），
    并控制在 StartProgram 的 MAX_PATH - 1（255）字符限制内。
    """
    work_dir = str(paths.executable_dir())
    if getattr(sys, "frozen", False):
        shell_exe = Path(work_dir) / "m7a.exe"
        if not shell_exe.is_file():
            raise DesktopTwinError("找不到分身外壳入口 m7a.exe，请重新解压完整程序包")
        exe = str(shell_exe)
        command = f'"{exe}" {SHELL_ARG}'
        if "," in exe or len(command) >= _RDP_START_PROGRAM_MAX_LEN:
            exe = _short_path(exe)
            command = f'"{exe}" {SHELL_ARG}'
    else:
        entry = Path(work_dir) / "main.py"
        if not entry.is_file():
            raise DesktopTwinError("找不到分身外壳入口 main.py")
        pythonw = Path(sys.executable).with_name("pythonw.exe")
        exe = str(pythonw if pythonw.is_file() else Path(sys.executable))
        script = str(entry)
        command = f'"{exe}" "{script}" {SHELL_ARG}'
        if "," in exe or "," in script or len(command) >= _RDP_START_PROGRAM_MAX_LEN:
            exe = _short_path(exe)
            script = _short_path(script)
            command = f'"{exe}" "{script}" {SHELL_ARG}'
    if len(command) >= _RDP_START_PROGRAM_MAX_LEN:
        raise DesktopTwinError("分身外壳启动命令过长，请将小助手移至较短路径")
    return work_dir, command


def worker_executable_and_prefix() -> tuple[str, list[str], str]:
    """返回在子会话内按需运行的无窗口 CLI 执行器 (program, prefix_args, cwd)。"""
    if getattr(sys, "frozen", False):
        exe = paths.cli_executable_path()
        cwd = str(paths.resource_dir())
        if not Path(cwd).exists():
            cwd = os.path.dirname(exe) or os.getcwd()
        return exe, [], cwd
    main_script = os.path.abspath("main.py")
    cwd = os.path.dirname(main_script) or os.getcwd()
    return sys.executable, [main_script], cwd


class DesktopTwinConfigProxy:
    """只读视图：在桌面分身已连接时覆盖有效运行后端为本地 PC 1080p，不修改宿主配置。"""

    _OVERRIDES = {
        "control_backend": "local",
        "cloud_game_enable": False,
        "ui_profile": "pc_1080",
    }

    def __init__(self, config):
        self._config = config

    def get_value(self, key, default=None):
        if key in self._OVERRIDES:
            return self._OVERRIDES[key]
        return self._config.get_value(key, default)

    def shared_value(self, key, default=None):
        if key in self._OVERRIDES:
            return self._OVERRIDES[key]
        getter = getattr(self._config, "shared_value", self._config.get_value)
        return getter(key, default)

    def __getattr__(self, name):
        if name in self._OVERRIDES:
            return self._OVERRIDES[name]
        return getattr(self._config, name)


def desktop_twin_effective_config(config, *, active: bool):
    return DesktopTwinConfigProxy(config) if active else config


def desktop_twin_accounts_active(model, *, twin_active: bool) -> bool:
    if model is None:
        return False
    binding_blocked = getattr(model, "binding_blocked", None)
    if callable(binding_blocked) and binding_blocked():
        return False
    if model.active():
        return True
    if not twin_active or sys.platform != "win32":
        return False
    index = getattr(model, "_index", None)
    if not isinstance(index, dict) or not index.get("enabled"):
        return False
    return bool(model.accounts())


def desktop_twin_selected_account(model, *, twin_active: bool):
    if model is None:
        return None
    binding_blocked = getattr(model, "binding_blocked", None)
    if callable(binding_blocked) and binding_blocked():
        return None
    editing = getattr(model, "editing", None)
    account = editing() if callable(editing) else None
    if account is not None:
        return account
    if not desktop_twin_accounts_active(model, twin_active=twin_active):
        return None
    current_fn = getattr(model, "current", None)
    current_uid = current_fn() if callable(current_fn) else None
    if not current_uid:
        return None
    return next((a for a in model.accounts() if a.uid == current_uid), None)


def _process_running_in_session(targets, session_id, *, executable=None):
    if not targets:
        return False
    expected = os.path.normcase(os.path.abspath(executable)) if executable else None
    for proc in psutil.process_iter(["name"]):
        if (proc.info["name"] or "").casefold() not in targets:
            continue
        try:
            if not proc.is_running() or process_session_id(proc.pid) != session_id:
                continue
            if expected is not None:
                try:
                    proc_exe = os.path.normcase(os.path.abspath(proc.exe()))
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    continue
                if proc_exe != expected:
                    continue
            return True
        except Exception as error:
            if _is_missing_process_error(error):
                continue
            return False
    return False


def running_game_paths_in_session(process_name, session_id) -> list[str]:
    """返回指定会话中同名游戏进程的规范化可执行文件路径列表。"""
    targets = _normalized_exe_names(process_name)
    if not targets:
        return []
    found = []
    for proc in psutil.process_iter(["name"]):
        if (proc.info["name"] or "").casefold() not in targets:
            continue
        try:
            if not proc.is_running() or process_session_id(proc.pid) != session_id:
                continue
            proc_exe = os.path.normcase(os.path.abspath(proc.exe()))
            if proc_exe not in found:
                found.append(proc_exe)
        except Exception as error:
            if _is_missing_process_error(error):
                continue
            continue
    return found


def game_running_in_session(process_name, session_id, *, executable=None) -> bool:
    return _process_running_in_session(_normalized_exe_names(process_name), session_id, executable=executable)


def explorer_running_in_session(session_id) -> bool:
    return _process_running_in_session({"explorer.exe"}, session_id)


def terminate_game_in_session(process_name, session_id, *, executable=None, timeout=10) -> bool:
    """只终止当前用户在指定子会话中的游戏进程。"""
    import getpass

    targets = _normalized_exe_names(process_name)
    if not targets:
        return False
    expected_path = os.path.normcase(os.path.abspath(executable)) if executable else None
    current_user = getpass.getuser()
    terminated = False
    for proc in psutil.process_iter(["pid", "name", "username"]):
        try:
            name = (proc.info["name"] or "").casefold()
            if name not in targets:
                continue
            user = (proc.info["username"] or "").split("\\")[-1]
            if user != current_user:
                continue
            if process_session_id(proc.pid) != session_id:
                continue
            if expected_path and os.path.normcase(os.path.abspath(proc.exe())) != expected_path:
                continue
            proc.terminate()
            try:
                proc.wait(timeout=timeout)
            except psutil.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=3)
            terminated = True
        except Exception:
            continue
    return terminated


_DEFAULT_ALLOWED_SESSION_NAMES = frozenset({
    "starrail.exe",
    "unitycrashhandler64.exe",
    "zfgamebrowser.exe",
    "m7a.exe",
    "march7th assistant.exe",
    "march7th launcher.exe",
})


def _path_under_dir(path: str, root: str) -> bool:
    try:
        return os.path.commonpath([path, root]) == root
    except ValueError:
        return False


def _normalize_allowed_root(path) -> str | None:
    if not path:
        return None
    try:
        norm = os.path.normcase(os.path.abspath(str(path)))
        if len(Path(norm).parts) <= 1:
            return None
        home = os.path.normcase(os.path.abspath(str(Path.home())))
        if norm == home:
            return None
        return norm
    except (OSError, ValueError, TypeError):
        return None


def _is_protected_windows_app(exe_norm: str) -> bool:
    system_root = os.path.normcase(os.path.abspath(os.environ.get("SystemRoot") or r"C:\Windows"))
    if _path_under_dir(exe_norm, system_root):
        return True
    program_files = os.environ.get("ProgramFiles") or r"C:\Program Files"
    win_apps = os.path.normcase(os.path.abspath(os.path.join(program_files, "WindowsApps")))
    if _path_under_dir(exe_norm, win_apps):
        rel = os.path.relpath(exe_norm, win_apps)
        top = rel.split(os.sep, 1)[0].casefold()
        if top.startswith(("microsoft.", "windows.")):
            return True
    return False


def cleanup_stray_apps_in_session(identity, *, allowed_roots=(), allowed_names=(), logger=None) -> list[str]:
    """清理子会话中因计划任务或系统启动项自动拉起的无关用户进程。

    仅针对当前用户拥有、已确认归属且处于活动状态的非控制台子会话执行；
    绝不终止系统目录、Windows 内置商店应用、无法读取路径的进程、助手/游戏及其后代进程。
    """
    if sys.platform != "win32" or identity is None:
        return []
    import getpass
    from collections import deque
    from utils.desktop_twin_shell import active_console_session_id

    session_id = getattr(identity, "session_id", 0)
    if session_id <= 0:
        return []
    host_sid = process_session_id()
    console_sid = active_console_session_id()
    if session_id == host_sid or session_id == console_sid:
        return []
    info = owned_session_info(identity)
    if info is None or not info.active:
        return []

    caller_roots = [r for r in (_normalize_allowed_root(p) for p in allowed_roots) if r]
    allowed_name_set = _DEFAULT_ALLOWED_SESSION_NAMES | {str(n).casefold() for n in allowed_names if n}
    current_user = getpass.getuser().casefold()
    self_pid = os.getpid()

    snapshot = []
    children_map: dict[int, list[int]] = {}
    for proc in psutil.process_iter(["pid", "ppid", "name", "username"]):
        try:
            pid = int(proc.info["pid"])
            if pid <= 4 or pid == self_pid:
                continue
            if process_session_id(pid) != session_id:
                continue
            raw_user = proc.info.get("username") or ""
            user = raw_user.split("\\")[-1].casefold()
            if not user or user != current_user:
                continue
            ppid = int(proc.info.get("ppid") or 0)
            name = str(proc.info.get("name") or "")
            try:
                exe = proc.exe()
                exe_norm = os.path.normcase(os.path.abspath(exe)) if exe else None
            except (psutil.AccessDenied, psutil.NoSuchProcess, psutil.ZombieProcess, OSError):
                exe_norm = None
            snapshot.append((pid, ppid, name, exe_norm, proc))
            children_map.setdefault(ppid, []).append(pid)
        except Exception:
            continue

    seed_pids = [
        pid for pid, _ppid, name, exe_norm, _proc in snapshot
        if name.casefold() in allowed_name_set
        or (exe_norm is not None and any(_path_under_dir(exe_norm, r) for r in caller_roots))
    ]
    protected_pids = set(seed_pids)
    queue = deque(seed_pids)
    while queue:
        cur = queue.popleft()
        for child_pid in children_map.get(cur, ()):
            if child_pid not in protected_pids:
                protected_pids.add(child_pid)
                queue.append(child_pid)

    targets = [
        (name, proc) for pid, _ppid, name, exe_norm, proc in snapshot
        if exe_norm is not None
        and pid not in protected_pids
        and name.casefold() not in allowed_name_set
        and not _is_protected_windows_app(exe_norm)
        and not any(_path_under_dir(exe_norm, r) for r in caller_roots)
    ]
    if not targets:
        return []

    info = owned_session_info(identity)
    if info is None or not info.active:
        return []

    cleaned = []
    seen = set()
    for name, proc in targets:
        try:
            proc.terminate()
            key = name.casefold()
            if name and key not in seen:
                seen.add(key)
                cleaned.append(name)
        except psutil.Error:
            continue
    if cleaned and logger is not None:
        logger.info(f"桌面分身：已清理子会话中自动启动的无关进程：{', '.join(cleaned)}")
    return cleaned


class ScheduledLauncher:
    """独占一个无触发器的任务和 RunEx 返回的运行实例，在指定子会话内以最高权限启动程序。"""

    def __init__(self):
        self._task_name = f"M7A-DesktopTwin-{uuid4().hex}"
        self._root = None
        self._running = None

    def start_program(self, identity, program, arguments=(), *, working_dir=None):
        import win32com.client

        from utils.schedule import apply_task_settings
        from utils.uac_free import current_user_sid

        info = owned_session_info(identity)
        if info is None or not info.active:
            raise DesktopTwinError("桌面分身已断开或会话身份已变化")
        if not Path(program).is_file():
            raise DesktopTwinError("找不到要启动的程序")
        service = win32com.client.Dispatch("Schedule.Service")
        service.Connect()
        root = service.GetFolder("\\")
        definition = service.NewTask(0)
        apply_task_settings(definition)
        sid = current_user_sid()
        definition.Principal.UserId = sid
        definition.Principal.LogonType = 3  # TASK_LOGON_INTERACTIVE_TOKEN
        definition.Principal.RunLevel = 1  # TASK_RUNLEVEL_HIGHEST
        definition.Settings.AllowDemandStart = True
        action = definition.Actions.Create(0)  # TASK_ACTION_EXEC
        action.Path = str(program)
        if arguments:
            action.Arguments = list2cmdline([str(arg) for arg in arguments])
        action.WorkingDirectory = str(working_dir or os.path.dirname(str(program)) or os.getcwd())
        # TASK_CREATE：只创建本次任务，不覆盖任何同名任务。
        task = root.RegisterTaskDefinition(self._task_name, definition, 2, sid, None, 3, None)
        self._root = root
        info = owned_session_info(identity)
        if info is None or not info.active:
            raise DesktopTwinError("桌面分身已断开或会话身份已变化")
        self._running = task.RunEx(None, 4, identity.session_id, "")  # TASK_RUN_USE_SESSION_ID

    def start(self, identity):
        """在目标子会话内启动完整桌面分身的小助手 GUI。"""
        entry = launcher_path()
        if not Path(entry).is_file():
            raise DesktopTwinError("找不到小助手图形界面入口")
        pid = os.getpid()
        host_time = process_create_time(pid)
        if not host_time:
            raise DesktopTwinError("无法确认桌面分身的控制进程")
        context = SessionContext(identity, pid, host_time)
        program = sys.executable
        args = [] if getattr(sys, "frozen", False) else [entry]
        args += [SESSION_ARG, *context.as_args(), *paths.child_arguments()]
        self.start_program(identity, program, args, working_dir=os.getcwd())

    def start_worker(self, identity, arguments):
        """在目标子会话内启动无窗口 CLI 任务进程。"""
        program, prefix, cwd = worker_executable_and_prefix()
        pid = os.getpid()
        host_time = process_create_time(pid)
        if not host_time:
            raise DesktopTwinError("无法确认桌面分身的控制进程")
        context = SessionContext(identity, pid, host_time)
        full_args = [*prefix, *arguments]
        if SESSION_ARG not in full_args:
            full_args.extend([SESSION_ARG, *context.as_args()])
        if "--non-interactive" not in full_args:
            full_args.append("--non-interactive")
        child_args = paths.child_arguments()
        for index in range(0, len(child_args), 2):
            if child_args[index] not in full_args:
                full_args.extend(child_args[index:index + 2])
        self.start_program(identity, program, full_args, working_dir=cwd)

    def remove_registration(self):
        if self._root is not None:
            self._root.DeleteTask(self._task_name, 0)
            self._root = None

    def cancel_launch(self):
        if self._running is None:
            return
        import pywintypes

        try:
            self._running.Stop()
        except pywintypes.com_error as error:
            if (error.hresult & 0xFFFFFFFF) != 0x8004130B:  # SCHED_E_TASK_NOT_RUNNING
                raise

    def is_launch_running(self) -> bool:
        if self._running is None:
            return False
        import pywintypes

        try:
            self._running.Refresh()
            return int(getattr(self._running, "State", 4)) in (2, 4)  # TASK_STATE_QUEUED / TASK_STATE_RUNNING
        except pywintypes.com_error as error:
            if (error.hresult & 0xFFFFFFFF) == 0x8004130B:  # SCHED_E_TASK_NOT_RUNNING
                self._running = None
                return False
            return True
        except Exception:
            return True


def _prepare_fullscreen_game_settings(game_path, config, *, uid=None, logger=None):
    """为分身会话临时设置 1920x1080 全屏并关闭自动 HDR，按配置开启自动战斗和二倍速。"""
    from utils.registry.game_auto_hdr import get_game_auto_hdr, set_game_auto_hdr
    from utils.registry.star_rail_setting import (
        get_game_resolution, get_registry_key_path, set_game_resolution,
    )
    from utils.temporary_graphics import (
        begin_temporary_auto_hdr, begin_temporary_resolution, restore_temporary_display,
    )

    if logger is None:
        from module.logger import log as logger

    registry_path = get_registry_key_path(game_path)
    if isinstance(registry_path, str) and registry_path:
        try:
            current = get_game_resolution(registry_path=registry_path)
            target = (*DESKTOP_RESOLUTION, True)
            if current and current != target:
                if begin_temporary_resolution(registry_path, current, target, logger):
                    try:
                        set_game_resolution(*target, registry_path=registry_path)
                    except Exception:
                        restore_temporary_display(final=False, part="resolution")
                        raise
        except Exception as error:
            logger.warning(f"桌面分身：临时设置全屏分辨率失败：{error}")

    try:
        current_hdr = get_game_auto_hdr(game_path)
        if current_hdr != "disable":
            if begin_temporary_auto_hdr(game_path, current_hdr, "disable", logger):
                try:
                    set_game_auto_hdr(game_path, "disable")
                except Exception:
                    restore_temporary_display(final=False, part="auto_hdr")
                    raise
    except Exception as error:
        logger.warning(f"桌面分身：临时关闭自动 HDR 失败：{error}")

    try:
        from utils.game_options import game_option_enabled
        if game_option_enabled(config, "auto_battle_detect_enable"):
            from tasks.game.starrailcontroller import StarRailController
            controller = StarRailController(cfg=config, logger=logger)
            controller.game_path = os.path.normpath(game_path)
            controller.change_auto_battle(True, uid=uid)
    except Exception as error:
        logger.warning(f"桌面分身：同步自动战斗设置失败：{error}")


def launch_game_in_session(identity, config, *, game_path=None, uid=None, logger=None) -> bool:
    """在目标子会话中以 1920x1080 全屏启动本地游戏。已在运行则复用并返回 False。"""
    from utils.temporary_graphics import recover_temporary_graphics

    if logger is None:
        from module.logger import log as logger

    check_game_config(config, identity.session_id, game_path=game_path)
    raw_path = os.path.normpath(game_path if game_path is not None else (config.get_value("game_path") or ""))
    expected = os.path.normcase(os.path.abspath(raw_path))
    running = running_game_paths_in_session(Path(raw_path).name, identity.session_id)
    if expected in running:
        return False
    if running:
        raise DesktopTwinError("桌面分身中已运行其他路径的游戏客户端，请先关闭后再切换")
    recover_temporary_graphics(logger)
    _prepare_fullscreen_game_settings(raw_path, config, uid=uid, logger=logger)
    launcher = ScheduledLauncher()
    try:
        launcher.start_program(identity, raw_path, working_dir=str(Path(raw_path).parent))
    except Exception:
        try:
            from utils.temporary_graphics import restore_temporary_display
            restore_temporary_display(final=True)
        except Exception:
            pass
        raise
    finally:
        try:
            launcher.remove_registration()
        except Exception:
            pass
    return True
