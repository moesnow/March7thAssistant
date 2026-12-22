"""一次游戏任务持有的系统防自动睡眠请求（Windows PowerRequest / macOS caffeinate）。"""
import ctypes
from ctypes import wintypes
from functools import cache
import os
import subprocess
import sys


_CONTEXT_VERSION = 0
_SIMPLE_STRING = 1
_SYSTEM_REQUIRED = 1
_INVALID_HANDLE = ctypes.c_void_p(-1).value
_CAFFEINATE = "/usr/bin/caffeinate"
_CAFFEINATE_WAIT_TIMEOUT = 2


class _DetailedReason(ctypes.Structure):
    _fields_ = [
        ("module", wintypes.HMODULE),
        ("id", wintypes.ULONG),
        ("count", wintypes.ULONG),
        ("strings", ctypes.POINTER(wintypes.LPWSTR)),
    ]


class _Reason(ctypes.Union):
    _fields_ = [("simple", wintypes.LPWSTR), ("detailed", _DetailedReason)]


class _ReasonContext(ctypes.Structure):
    _fields_ = [("version", wintypes.ULONG), ("flags", wintypes.DWORD), ("reason", _Reason)]


@cache
def _kernel32():
    api = ctypes.WinDLL("kernel32", use_last_error=True)
    api.PowerCreateRequest.argtypes = (ctypes.POINTER(_ReasonContext),)
    api.PowerCreateRequest.restype = wintypes.HANDLE
    api.PowerSetRequest.argtypes = api.PowerClearRequest.argtypes = (wintypes.HANDLE, ctypes.c_int)
    api.PowerSetRequest.restype = api.PowerClearRequest.restype = wintypes.BOOL
    api.CloseHandle.argtypes = (wintypes.HANDLE,)
    api.CloseHandle.restype = wintypes.BOOL
    return api


class WindowsSystemPowerRequest:
    def __init__(self):
        self._request = None

    def acquire(self, log):
        if sys.platform == "win32":
            if self._request is not None:
                return
            self._acquire_windows(log)
        elif sys.platform == "darwin":
            if self._request is not None:
                kind, proc = self._request
                if kind == "darwin" and proc.poll() is None:
                    return
                self._request = None
            self._acquire_macos(log)

    def _acquire_windows(self, log):
        try:
            api = _kernel32()
            context = _ReasonContext(_CONTEXT_VERSION, _SIMPLE_STRING, _Reason(simple="三月七助手正在执行游戏任务"))
            handle = api.PowerCreateRequest(ctypes.byref(context))
            if handle in (None, _INVALID_HANDLE):
                raise ctypes.WinError(ctypes.get_last_error())
            try:
                if not api.PowerSetRequest(handle, _SYSTEM_REQUIRED):
                    raise ctypes.WinError(ctypes.get_last_error())
                self._request = ("win32", (api, handle))
            except BaseException:
                api.CloseHandle(handle)
                raise
        except (AttributeError, OSError) as error:
            log.warning(f"未能申请 Windows 防自动睡眠：{error}")
        else:
            log.debug("已申请 Windows 防自动睡眠")

    def _acquire_macos(self, log):
        try:
            proc = subprocess.Popen(
                [_CAFFEINATE, "-i", "-w", str(os.getpid())],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            self._request = ("darwin", proc)
        except OSError as error:
            log.warning(f"未能申请 macOS 防自动睡眠：{error}")
        else:
            log.debug("已申请 macOS 防自动睡眠")

    def release(self, log):
        request, self._request = self._request, None
        if request is None:
            return
        kind, payload = request
        if kind == "win32":
            self._release_windows(payload, log)
        elif kind == "darwin":
            self._release_macos(payload, log)

    @staticmethod
    def _release_windows(payload, log):
        api, handle = payload
        try:
            if not api.PowerClearRequest(handle, _SYSTEM_REQUIRED):
                log.warning(f"未能清除 Windows 电源请求：{ctypes.WinError(ctypes.get_last_error())}")
        finally:
            if api.CloseHandle(handle):
                log.debug("已释放 Windows 电源请求")
            else:
                log.warning(f"未能关闭 Windows 电源请求句柄：{ctypes.WinError(ctypes.get_last_error())}")

    @staticmethod
    def _release_macos(proc, log):
        try:
            if proc.poll() is None:
                try:
                    proc.terminate()
                except ProcessLookupError:
                    pass
                try:
                    proc.wait(timeout=_CAFFEINATE_WAIT_TIMEOUT)
                except subprocess.TimeoutExpired:
                    try:
                        proc.kill()
                    except ProcessLookupError:
                        pass
                    proc.wait(timeout=_CAFFEINATE_WAIT_TIMEOUT)
        except (OSError, subprocess.TimeoutExpired) as error:
            log.warning(f"未能释放 macOS 防自动睡眠：{error}")
        else:
            log.debug("已释放 macOS 防自动睡眠")


# GUI 启动的任务也在独立的 CLI 进程执行，每轮最多持有一份请求。
task_power_request = WindowsSystemPowerRequest()
