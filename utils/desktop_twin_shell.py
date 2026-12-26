"""桌面分身子会话的极轻量保活外壳（仅使用标准库，不启动 explorer.exe）。"""

import ctypes
import os
import sys

SHELL_ARG = "--desktop-twin-shell"
_WAIT_OBJECT_0 = 0
_WAIT_INTERVAL_MS = 5000
_EVENT_MODIFY_STATE = 0x0002
_SW_HIDE = 0
_CTRL_STOP_EVENTS = frozenset((0, 2, 5, 6))  # CTRL_C / CTRL_CLOSE / CTRL_LOGOFF / CTRL_SHUTDOWN


def shell_local_event_name(session_id: int) -> str:
    """子会话内非提权进程可直接创建的 Local 命名事件名。"""
    return f"Local\\March7thAssistant_DesktopTwinShell_{int(session_id)}"


def shell_session_event_name(session_id: int) -> str:
    """主会话跨会话打开目标子会话事件时使用的 Session\\<id> 路径。"""
    sid = int(session_id)
    return f"Session\\{sid}\\March7thAssistant_DesktopTwinShell_{sid}"


def shell_event_name(session_id: int) -> str:
    return shell_local_event_name(session_id)


def current_session_id() -> int:
    from ctypes import wintypes

    sid = wintypes.DWORD(0)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.ProcessIdToSessionId.argtypes = (wintypes.DWORD, ctypes.POINTER(wintypes.DWORD))
    kernel32.ProcessIdToSessionId.restype = wintypes.BOOL
    if not kernel32.ProcessIdToSessionId(os.getpid(), ctypes.byref(sid)):
        raise ctypes.WinError(ctypes.get_last_error())
    return int(sid.value)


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
    from ctypes import wintypes

    _hide_console_window()
    sid = current_session_id()
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateEventW.argtypes = (ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR)
    kernel32.CreateEventW.restype = wintypes.HANDLE
    kernel32.SetEvent.argtypes = (wintypes.HANDLE,)
    kernel32.SetEvent.restype = wintypes.BOOL
    kernel32.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    kernel32.WaitForSingleObject.restype = wintypes.DWORD
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel32.CloseHandle.restype = wintypes.BOOL

    event = kernel32.CreateEventW(None, True, False, shell_local_event_name(sid))
    if not event:
        # 命名事件不可用时回退到匿名事件，避免非提权外壳启动失败导致会话立刻注销。
        event = kernel32.CreateEventW(None, True, False, None)
    if not event:
        raise ctypes.WinError(ctypes.get_last_error())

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
        while kernel32.WaitForSingleObject(event, _WAIT_INTERVAL_MS) != _WAIT_OBJECT_0:
            pass
    finally:
        if registered:
            kernel32.SetConsoleCtrlHandler(_on_ctrl, False)
        kernel32.CloseHandle(event)
    return 0
