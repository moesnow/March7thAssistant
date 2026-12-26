"""桌面分身子会话的极轻量保活外壳（仅使用标准库，不启动 explorer.exe）。"""

import atexit
import ctypes
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

SHELL_ARG = "--desktop-twin-shell"
POLICIES_SYSTEM_KEY = r"Software\Microsoft\Windows\CurrentVersion\Policies\System"
SHELL_VALUE_NAME = "Shell"
_WAIT_OBJECT_0 = 0
_WAIT_TIMEOUT = 0x00000102
_WAIT_INTERVAL_MS = 5000
_HOST_CONFIRM_TIMEOUT_MS = 10000
_HOST_CONFIRM_POLL_MS = 250
_EVENT_MODIFY_STATE = 0x0002
_SYNCHRONIZE = 0x00100000
_SW_HIDE = 0
_WTS_CLIENT_PROTOCOL_TYPE = 16
_WTS_PROTOCOL_TYPE_RDP = 2
_TEST_BYPASS_ENV = "MARCH7TH_DESKTOP_TWIN_SHELL_TEST"
_CONNECTION_MUTEX_NAME = r"Global\March7thAssistant_DesktopTwin"
_CTRL_STOP_EVENTS = frozenset((0, 2, 5, 6))  # CTRL_C / CTRL_CLOSE / CTRL_LOGOFF / CTRL_SHUTDOWN


def shell_local_event_name(session_id: int) -> str:
    """子会话内非提权进程可直接创建的 Local 命名事件名。"""
    return f"Local\\March7thAssistant_DesktopTwinShell_{int(session_id)}"


def shell_session_event_name(session_id: int) -> str:
    """主会话跨会话打开目标子会话事件时使用的 Session\\<id> 路径。"""
    sid = int(session_id)
    return f"Session\\{sid}\\March7thAssistant_DesktopTwinShell_{sid}"


def shell_local_ack_event_name(session_id: int) -> str:
    """子会话等待宿主确认归属的 Local 命名事件名。"""
    return f"Local\\March7thAssistant_DesktopTwinShellAck_{int(session_id)}"


def shell_session_ack_event_name(session_id: int) -> str:
    """主会话向确认归属的子会话发送确认信号的 Session\\<id> 路径。"""
    sid = int(session_id)
    return f"Session\\{sid}\\March7thAssistant_DesktopTwinShellAck_{sid}"


def shell_event_name(session_id: int) -> str:
    return shell_local_event_name(session_id)


def host_connection_pending() -> bool:
    """检查当前是否有桌面分身宿主正在持有连接互斥体。"""
    if sys.platform != "win32":
        return False
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenMutexW.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR)
    kernel32.OpenMutexW.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel32.CloseHandle.restype = wintypes.BOOL
    handle = kernel32.OpenMutexW(_SYNCHRONIZE, False, _CONNECTION_MUTEX_NAME)
    if handle:
        kernel32.CloseHandle(handle)
        return True
    return ctypes.get_last_error() == 5  # ERROR_ACCESS_DENIED：另一账户/提权上下文正在持有


def confirm_shell_host(session_id: int) -> bool:
    """宿主核对子会话归属后，通知外壳确认本次会话属于桌面分身。"""
    if sys.platform != "win32":
        return False
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenEventW.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR)
    kernel32.OpenEventW.restype = wintypes.HANDLE
    kernel32.SetEvent.argtypes = (wintypes.HANDLE,)
    kernel32.SetEvent.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel32.CloseHandle.restype = wintypes.BOOL
    handle = kernel32.OpenEventW(_EVENT_MODIFY_STATE, False, shell_session_ack_event_name(session_id))
    if not handle:
        return False
    try:
        return bool(kernel32.SetEvent(handle))
    finally:
        kernel32.CloseHandle(handle)


def current_session_id() -> int:
    from ctypes import wintypes

    sid = wintypes.DWORD(0)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.ProcessIdToSessionId.argtypes = (wintypes.DWORD, ctypes.POINTER(wintypes.DWORD))
    kernel32.ProcessIdToSessionId.restype = wintypes.BOOL
    if not kernel32.ProcessIdToSessionId(os.getpid(), ctypes.byref(sid)):
        raise ctypes.WinError(ctypes.get_last_error())
    return int(sid.value)


def active_console_session_id() -> int:
    if sys.platform != "win32":
        return 0
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.WTSGetActiveConsoleSessionId.argtypes = ()
    kernel32.WTSGetActiveConsoleSessionId.restype = wintypes.DWORD
    return int(kernel32.WTSGetActiveConsoleSessionId())


def session_protocol_type(session_id: int) -> int:
    if sys.platform != "win32":
        return 0
    from ctypes import wintypes

    wtsapi32 = ctypes.WinDLL("wtsapi32", use_last_error=True)
    wtsapi32.WTSQuerySessionInformationW.argtypes = (
        wintypes.HANDLE, wintypes.DWORD, ctypes.c_int,
        ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(wintypes.DWORD),
    )
    wtsapi32.WTSQuerySessionInformationW.restype = wintypes.BOOL
    wtsapi32.WTSFreeMemory.argtypes = (ctypes.c_void_p,)
    wtsapi32.WTSFreeMemory.restype = None

    buf = ctypes.c_void_p()
    byte_count = wintypes.DWORD(0)
    ok = wtsapi32.WTSQuerySessionInformationW(
        None, int(session_id), _WTS_CLIENT_PROTOCOL_TYPE,
        ctypes.byref(buf), ctypes.byref(byte_count),
    )
    if not ok or not buf:
        return 0
    try:
        if byte_count.value < ctypes.sizeof(ctypes.c_ushort):
            return 0
        return int(ctypes.cast(buf, ctypes.POINTER(ctypes.c_ushort)).contents.value)
    finally:
        wtsapi32.WTSFreeMemory(buf)


def is_rdp_child_session(session_id: int | None = None) -> bool:
    sid = current_session_id() if session_id is None else int(session_id)
    return (
        sid != 0
        and sid != active_console_session_id()
        and session_protocol_type(sid) == _WTS_PROTOCOL_TYPE_RDP
    )


def shell_host_ready(session_id: int) -> bool:
    """检查目标子会话中的保活外壳是否已创建握手事件。"""
    if sys.platform != "win32":
        return False
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenEventW.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR)
    kernel32.OpenEventW.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel32.CloseHandle.restype = wintypes.BOOL
    handle = kernel32.OpenEventW(_SYNCHRONIZE, False, shell_session_event_name(session_id))
    if not handle:
        return False
    kernel32.CloseHandle(handle)
    return True


def _taskbar_exists() -> bool:
    if sys.platform != "win32":
        return False
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.FindWindowW.argtypes = (wintypes.LPCWSTR, wintypes.LPCWSTR)
    user32.FindWindowW.restype = wintypes.HWND
    return bool(user32.FindWindowW("Shell_TrayWnd", None))


def _launch_fallback_explorer() -> None:
    explorer = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "explorer.exe")
    subprocess.Popen([explorer], close_fds=True)


def default_shell_override_record_path() -> Path:
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    return Path(base) / "March7thAssistant" / "desktop-twin-shell-override.json"


class CustomShellOverride:
    """在创建新子会话的瞬间临时接管 HKCU Policies\\System\\Shell，并保留恢复记录。"""

    def __init__(self, record_path=None):
        self.record_path = (
            Path(record_path) if record_path is not None else default_shell_override_record_path()
        )
        self._active = False
        self._atexit_registered = False

    @property
    def active(self) -> bool:
        return self._active

    def _atomic_write_record(self, payload: dict) -> None:
        self.record_path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(
            prefix=".shell-override-", suffix=".tmp", dir=str(self.record_path.parent)
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(payload, fh, ensure_ascii=False)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp_name, self.record_path)
        except Exception:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise

    def _read_record(self):
        try:
            data = json.loads(self.record_path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None, False
        except (OSError, ValueError):
            return None, True
        if not isinstance(data, dict) or data.get("version") != 1:
            return None, True
        return data, False

    def activate(self, command: str) -> bool:
        if sys.platform != "win32":
            return False
        import winreg

        with winreg.CreateKeyEx(
            winreg.HKEY_CURRENT_USER,
            POLICIES_SYSTEM_KEY,
            0,
            winreg.KEY_QUERY_VALUE | winreg.KEY_SET_VALUE | winreg.KEY_WOW64_64KEY,
        ) as key:
            prior, corrupt = self._read_record()
            if corrupt:
                prior = None
            had_prior = prior is not None
            if prior is not None:
                existed = bool(prior.get("existed"))
                original = prior.get("original")
                original_type = prior.get("original_type")
            else:
                try:
                    original, original_type = winreg.QueryValueEx(key, SHELL_VALUE_NAME)
                    existed = True
                except FileNotFoundError:
                    original, original_type = None, None
                    existed = False
            payload = {
                "version": 1,
                "existed": existed,
                "original": original,
                "original_type": original_type,
                "command": command,
            }
            self._atomic_write_record(payload)
            try:
                winreg.SetValueEx(key, SHELL_VALUE_NAME, 0, winreg.REG_SZ, command)
            except OSError:
                if not had_prior:
                    try:
                        self.record_path.unlink(missing_ok=True)
                    except OSError:
                        pass
                raise
        self._active = True
        if not self._atexit_registered:
            atexit.register(self._atexit_restore)
            self._atexit_registered = True
        return True

    def _atexit_restore(self) -> None:
        try:
            self.restore()
        except OSError:
            pass

    def restore(self) -> bool:
        try:
            record, corrupt = self._read_record()
            if corrupt:
                try:
                    self.record_path.unlink(missing_ok=True)
                except OSError:
                    pass
                return False
            if record is None:
                return False
            if sys.platform != "win32":
                try:
                    self.record_path.unlink(missing_ok=True)
                except OSError:
                    pass
                return False
            import winreg

            try:
                with winreg.OpenKey(
                    winreg.HKEY_CURRENT_USER,
                    POLICIES_SYSTEM_KEY,
                    0,
                    winreg.KEY_QUERY_VALUE | winreg.KEY_SET_VALUE | winreg.KEY_WOW64_64KEY,
                ) as key:
                    try:
                        current_val, _ = winreg.QueryValueEx(key, SHELL_VALUE_NAME)
                    except FileNotFoundError:
                        if record.get("existed"):
                            winreg.SetValueEx(
                                key,
                                SHELL_VALUE_NAME,
                                0,
                                record.get("original_type") or winreg.REG_SZ,
                                record.get("original"),
                            )
                    else:
                        if current_val == record.get("command"):
                            if record.get("existed"):
                                winreg.SetValueEx(
                                    key,
                                    SHELL_VALUE_NAME,
                                    0,
                                    record.get("original_type") or winreg.REG_SZ,
                                    record.get("original"),
                                )
                            else:
                                try:
                                    winreg.DeleteValue(key, SHELL_VALUE_NAME)
                                except FileNotFoundError:
                                    pass
            except FileNotFoundError:
                pass
            self.record_path.unlink(missing_ok=True)
            return True
        finally:
            self._active = False


def recover_stale_shell_override(record_path=None) -> bool:
    try:
        return CustomShellOverride(record_path).restore()
    except OSError:
        return False


def signal_shell_exit(session_id: int) -> bool:
    """尽力通知目标子会话中的保活外壳正常退出，加速会话注销。"""
    if sys.platform != "win32":
        return False
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenEventW.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR)
    kernel32.OpenEventW.restype = wintypes.HANDLE
    kernel32.SetEvent.argtypes = (wintypes.HANDLE,)
    kernel32.SetEvent.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel32.CloseHandle.restype = wintypes.BOOL
    handle = kernel32.OpenEventW(_EVENT_MODIFY_STATE, False, shell_session_event_name(session_id))
    if not handle:
        return False
    try:
        return bool(kernel32.SetEvent(handle))
    finally:
        kernel32.CloseHandle(handle)


def _hide_console_window() -> None:
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GetConsoleWindow.argtypes = ()
    kernel32.GetConsoleWindow.restype = wintypes.HWND
    hwnd = kernel32.GetConsoleWindow()
    if hwnd:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.ShowWindow.argtypes = (wintypes.HWND, ctypes.c_int)
        user32.ShowWindow.restype = wintypes.BOOL
        user32.ShowWindow(hwnd, _SW_HIDE)


def run_shell_host() -> int:
    """在子会话内静默驻留，直至收到退出事件或系统注销信号。"""
    if sys.platform != "win32":
        return 1
    import time
    from ctypes import wintypes

    _hide_console_window()
    recover_stale_shell_override()
    sid = current_session_id()
    bypass = os.environ.get(_TEST_BYPASS_ENV) == "1"
    if not bypass and (not is_rdp_child_session(sid) or not host_connection_pending()):
        if not _taskbar_exists():
            _launch_fallback_explorer()
        return 0

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateEventW.argtypes = (ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR)
    kernel32.CreateEventW.restype = wintypes.HANDLE
    kernel32.SetEvent.argtypes = (wintypes.HANDLE,)
    kernel32.SetEvent.restype = wintypes.BOOL
    kernel32.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    kernel32.WaitForSingleObject.restype = wintypes.DWORD
    kernel32.WaitForMultipleObjects.argtypes = (
        wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE), wintypes.BOOL, wintypes.DWORD,
    )
    kernel32.WaitForMultipleObjects.restype = wintypes.DWORD
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel32.CloseHandle.restype = wintypes.BOOL

    event = kernel32.CreateEventW(None, True, False, shell_local_event_name(sid))
    if not event:
        # 命名事件不可用时回退到匿名事件，避免非提权外壳启动失败导致会话立刻注销。
        event = kernel32.CreateEventW(None, True, False, None)
    if not event:
        raise ctypes.WinError(ctypes.get_last_error())
    ack_event = kernel32.CreateEventW(None, True, False, shell_local_ack_event_name(sid))
    if not ack_event:
        ack_event = kernel32.CreateEventW(None, True, False, None)

    handler_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.DWORD)

    @handler_type
    def _on_ctrl(ctrl_type):
        if ctrl_type in _CTRL_STOP_EVENTS:
            kernel32.SetEvent(event)
            return True
        return False

    kernel32.SetConsoleCtrlHandler.argtypes = (handler_type, wintypes.BOOL)
    kernel32.SetConsoleCtrlHandler.restype = wintypes.BOOL
    registered = bool(kernel32.SetConsoleCtrlHandler(_on_ctrl, True))
    try:
        if not bypass:
            # 必须等宿主核对子会话归属并发出 ack_event 才进入保活驻留，
            # 否则普通远程桌面（崩溃残留外壳触发）会立刻恢复启动 Explorer。
            confirmed = False
            deadline = time.monotonic() + (_HOST_CONFIRM_TIMEOUT_MS / 1000.0)
            wait_handles = (wintypes.HANDLE * 2)(event, ack_event) if ack_event else None
            while time.monotonic() < deadline:
                if wait_handles is not None:
                    result = kernel32.WaitForMultipleObjects(2, wait_handles, False, _HOST_CONFIRM_POLL_MS)
                    if result == _WAIT_OBJECT_0:
                        return 0
                    if result == _WAIT_OBJECT_0 + 1:
                        confirmed = True
                        break
                    if result != _WAIT_TIMEOUT:
                        break
                else:
                    result = kernel32.WaitForSingleObject(event, _HOST_CONFIRM_POLL_MS)
                    if result == _WAIT_OBJECT_0:
                        return 0
                if not host_connection_pending():
                    break
            if not confirmed:
                recover_stale_shell_override()
                if not _taskbar_exists():
                    _launch_fallback_explorer()
                return 0
        while kernel32.WaitForSingleObject(event, _WAIT_INTERVAL_MS) != _WAIT_OBJECT_0:
            pass
    finally:
        if registered:
            kernel32.SetConsoleCtrlHandler(_on_ctrl, False)
        if ack_event:
            kernel32.CloseHandle(ack_event)
        kernel32.CloseHandle(event)
    return 0
