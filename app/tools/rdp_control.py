"""在 Qt 窗口中承载系统 RDP ActiveX 控件。仅由 Windows 工具箱加载。"""

import ctypes
from ctypes import wintypes
from functools import cache
from uuid import UUID

import pythoncom
import pywintypes
import win32api
import win32con
import win32gui
from win32com.client.connect import SimpleConnection
from win32com.client.dynamic import Dispatch
from win32com.server.util import wrap
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QWidget

from app.tools.desktop_twin_credentials import apply_saved_credential


_RDP_CLSID = "{A0C63C30-F08D-4AB4-907C-34905D770C7D}"  # MsRdpClient10NotSafeForScripting
_EXTENDED_SETTINGS = UUID("302d8188-0052-4807-806a-362b628f9ac5").bytes_le
_NON_SCRIPTABLE = UUID("2f079c4c-87b2-4afd-97ab-20cdb43038ae").bytes_le  # IMsRdpClientNonScriptable
DESKTOP_SIZE = (1920, 1080)
# 隐藏时把控件窗口停到屏幕外（相对父控件客户区，保持在 Win32 16 位子窗口坐标范围内，与系统最小化一致）。
_PARK_ORIGIN = -32000
_EXTENDED_SCAN_CODE = 0x0100
_MAX_SEND_KEYS = 20
_SCAN_LEFT_CTRL = 0x1D
_SCAN_LEFT_ALT = 0x38
_SCAN_TAB = 0x0F
_SCAN_LEFT_WIN = 0x5B
_SCAN_D = 0x20
_VK_D = 0x44
_MAPVK_VK_TO_VSC = 0


class _VariantValue(ctypes.Union):
    _fields_ = [("boolean", ctypes.c_short), ("record", ctypes.c_void_p * 2)]


class _Variant(ctypes.Structure):
    _fields_ = [("type", wintypes.WORD), ("reserved", wintypes.WORD * 3), ("value", _VariantValue)]


def _com_method(pointer, index, result_type, *arg_types):
    vtable = ctypes.cast(pointer, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
    return ctypes.WINFUNCTYPE(result_type, ctypes.c_void_p, *arg_types)(vtable[index])


def _check_hresult(hr):
    if hr < 0:
        raise ctypes.WinError(hr)


def _set_child_session_property(control):
    # IMsRdpExtendedSettings 继承 IUnknown，不能通过 IDispatch 或 Qt 动态属性设置。
    extended = ctypes.c_void_p()
    query_interface = _com_method(control, 0, ctypes.c_long, ctypes.c_char_p, ctypes.POINTER(ctypes.c_void_p))
    _check_hresult(query_interface(control, _EXTENDED_SETTINGS, ctypes.byref(extended)))
    try:
        ole = ctypes.WinDLL("oleaut32")
        ole.SysAllocString.argtypes = (ctypes.c_wchar_p,)
        ole.SysAllocString.restype = ctypes.c_void_p
        ole.SysFreeString.argtypes = (ctypes.c_void_p,)
        ole.SysFreeString.restype = None
        name = ole.SysAllocString("ConnectToChildSession")
        if not name:
            raise MemoryError("ConnectToChildSession")
        try:
            value = _Variant(11)  # VT_BOOL
            value.value.boolean = -1  # VARIANT_TRUE
            put_property = _com_method(extended, 3, ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(_Variant))
            _check_hresult(put_property(extended, name, ctypes.byref(value)))
        finally:
            ole.SysFreeString(name)
    finally:
        _com_method(extended, 2, ctypes.c_ulong)(extended)  # IUnknown::Release


def _vk_to_scan_code(vk, fallback):
    code = ctypes.windll.user32.MapVirtualKeyW(vk, _MAPVK_VK_TO_VSC)
    return int(code) if code else fallback


def _chord(*keys):
    """按顺序按下所有键，再逆序松开，避免修饰键粘滞。"""
    return [(code, extended, False) for code, extended in keys] + [
        (code, extended, True) for code, extended in reversed(keys)
    ]


def _find_input_hwnd(host_hwnd):
    """查找 RDP ActiveX 内部的输入捕获窗口（IHWindowClass）。"""
    if not host_hwnd or not win32gui.IsWindow(host_hwnd):
        return None
    by_class = None
    by_title = None

    def visit(hwnd, _):
        nonlocal by_class, by_title
        if by_class is None and win32gui.GetClassName(hwnd) == "IHWindowClass":
            by_class = hwnd
        elif by_title is None and win32gui.GetWindowText(hwnd) == "Input Capture Window":
            by_title = hwnd
        return True

    try:
        win32gui.EnumChildWindows(host_hwnd, visit, None)
    except pywintypes.error:
        pass
    return by_class or by_title or host_hwnd


def _send_keys_to_control(control, strokes):
    """通过 IMsRdpClientNonScriptable::SendKeys 向远端会话发送扫描码序列。"""
    if not 1 <= len(strokes) <= _MAX_SEND_KEYS:
        raise ValueError(f"单次最多发送 {_MAX_SEND_KEYS} 个按键事件")
    non_scriptable = ctypes.c_void_p()
    query_interface = _com_method(control, 0, ctypes.c_long, ctypes.c_char_p, ctypes.POINTER(ctypes.c_void_p))
    _check_hresult(query_interface(control, _NON_SCRIPTABLE, ctypes.byref(non_scriptable)))
    try:
        count = len(strokes)
        key_up = (ctypes.c_short * count)(*((-1 if up else 0) for _, _, up in strokes))
        key_data = (ctypes.c_long * count)(*(
            (scan_code | (_EXTENDED_SCAN_CODE if extended else 0))
            for scan_code, extended, _ in strokes
        ))
        send_keys = _com_method(
            non_scriptable, 14, ctypes.c_long,
            ctypes.c_long, ctypes.POINTER(ctypes.c_short), ctypes.POINTER(ctypes.c_long),
        )
        _check_hresult(send_keys(non_scriptable, count, key_up, key_data))
    finally:
        _com_method(non_scriptable, 2, ctypes.c_ulong)(non_scriptable)  # IUnknown::Release


@cache
def _atl():
    atl = ctypes.WinDLL("atl")
    if not atl.AtlAxWinInit():
        raise RuntimeError("无法初始化 RDP ActiveX 宿主")
    atl.AtlAxGetControl.argtypes = (wintypes.HWND, ctypes.POINTER(ctypes.c_void_p))
    atl.AtlAxGetControl.restype = ctypes.c_long
    return atl


class _RdpEvents:
    CLSID = pywintypes.IID("{336D5562-EFA8-482E-8CB3-C5C0FC7A7DB6}")  # IMsTscAxEvents
    _public_methods_ = []
    _dispid_to_func_ = {3: "OnLoginComplete", 4: "OnDisconnected", 10: "OnFatalError"}

    def __init__(self):
        self.logged_on = False
        self.error = None
        self.disconnect_reason = None
        self.fatal_error = None

    def _query_interface_(self, iid):
        if iid == self.CLSID:
            return wrap(self)

    def OnLoginComplete(self):
        self.logged_on = True

    def OnDisconnected(self, reason):
        self.disconnect_reason = reason
        self.error = reason

    def OnFatalError(self, error):
        self.fatal_error = error
        self.error = error


class RdpControl(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._hwnd = None
        self._client = None
        self._connection = None
        self._events = _RdpEvents()
        self._parked = False
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    @property
    def logged_on(self):
        return self._events.logged_on

    @property
    def error(self):
        return self._events.error

    @property
    def disconnect_reason(self):
        return self._events.disconnect_reason

    def error_details(self):
        """在释放控件前取断开说明。致命错误和断开原因使用不同的编号。"""
        fields = [f"RDP {self.error}", f"logged_on={self.logged_on}"]
        if self._events.fatal_error is not None:
            fields.append(f"OnFatalError={self._events.fatal_error}")
        reason = self._events.disconnect_reason
        if reason is None:
            return " | ".join(fields)
        fields.append(f"OnDisconnected={reason}")
        try:
            extended = int(self._client.ExtendedDisconnectReason)
            fields.append(f"ExtendedDisconnectReason={extended}")
        except Exception:
            extended = 0
            fields.append("ExtendedDisconnectReason=未知")
        try:
            description = self._client.GetErrorDescription(reason, extended)
            if description:
                # 系统说明可能包含“密码”等词，单独一行脱敏，不影响主错误码。
                return " | ".join(fields) + "\n    Windows: " + " ".join(description.split())[:1024]
        except Exception:
            fields.append("无法读取 Windows 断开说明")
        return " | ".join(fields)

    def prepare(self, *, start_program=None, work_dir=None):
        atl = _atl()
        self._events = _RdpEvents()
        self._parked = False
        style = win32con.WS_CHILD | win32con.WS_VISIBLE | win32con.WS_TABSTOP
        self._hwnd = win32gui.CreateWindowEx(
            0, "AtlAxWin", _RDP_CLSID, style, 0, 0, 1, 1,
            int(self.winId()), 0, win32api.GetModuleHandle(None), None,
        )
        try:
            control = ctypes.c_void_p()
            _check_hresult(atl.AtlAxGetControl(self._hwnd, ctypes.byref(control)))
            try:
                _set_child_session_property(control)
                unknown = pythoncom.ObjectFromAddress(control.value, pythoncom.IID_IUnknown)
                self._client = Dispatch(unknown.QueryInterface(pythoncom.IID_IDispatch))
            finally:
                _com_method(control, 2, ctypes.c_ulong)(control)
            self._connection = SimpleConnection(self._client, self._events)
            self._client.Server = "localhost"
            self._client.DesktopWidth, self._client.DesktopHeight = DESKTOP_SIZE
            self._client.ColorDepth = 32
            settings = self._client.AdvancedSettings8
            settings.SmartSizing = True
            settings.EnableCredSspSupport = True
            settings.EnableWindowsKey = 1
            settings.EnableAutoReconnect = False
            settings.RedirectClipboard = False
            settings.RedirectDrives = False
            settings.RedirectPrinters = False
            settings.RedirectPorts = False
            settings.RedirectSmartCards = False
            if start_program:
                secured = getattr(self._client, "SecuredSettings2", None)
                if secured is None:
                    secured = self._client.SecuredSettings
                secured.StartProgram = start_program
                if work_dir:
                    secured.WorkDir = work_dir
            self._resize_control()
        except Exception:
            self.dispose()
            raise

    def connect_child(self):
        apply_saved_credential(self._client)
        self._client.Connect()

    def focus_input(self):
        target = _find_input_hwnd(self._hwnd)
        if not target:
            return False
        try:
            win32gui.SetFocus(target)
        except pywintypes.error:
            return False
        return win32gui.GetFocus() == target

    def send_keys(self, strokes):
        """将焦点切到分身画面并向远端会话发送按键序列。"""
        if not self._hwnd or self._client is None or int(self._client.Connected) != 1:
            raise RuntimeError("桌面分身尚未连接")
        if not self.focus_input():
            raise RuntimeError("无法将键盘焦点切换到桌面分身")
        atl = _atl()
        control = ctypes.c_void_p()
        _check_hresult(atl.AtlAxGetControl(self._hwnd, ctypes.byref(control)))
        try:
            _send_keys_to_control(control, strokes)
        finally:
            _com_method(control, 2, ctypes.c_ulong)(control)

    def send_window_switch(self):
        """发送 Ctrl+Alt+Tab，在分身中打开并保持 Alt+Tab 窗口切换浮层。"""
        self.send_keys(_chord(
            (_SCAN_LEFT_CTRL, False),
            (_SCAN_LEFT_ALT, False),
            (_SCAN_TAB, False),
        ))

    def send_show_desktop(self):
        """发送 Win+D，在分身中显示或恢复桌面。"""
        self.send_keys(_chord(
            (_SCAN_LEFT_WIN, True),
            (_vk_to_scan_code(_VK_D, _SCAN_D), False),
        ))

    def dispose(self):
        try:
            if self._connection is not None:
                self._connection.Disconnect()
            if self._client is not None and self._client.Connected:
                self._client.Disconnect()
        finally:
            self._connection = None
            self._client = None
            if self._hwnd and win32gui.IsWindow(self._hwnd):
                win32gui.DestroyWindow(self._hwnd)
            self._hwnd = None
            self._parked = False

    def park(self):
        """隐藏期间把控件窗口停到屏幕外，保持客户区尺寸。

        RDP 客户端收到子会话光标更新时会按控件窗口把主桌面当前光标换算为客户区坐标，
        窗口留在原位时仅隐藏不会阻止该判定；移到屏幕外后客户端会跳过 SetCursorPos。
        """
        if not self._hwnd or not win32gui.IsWindow(self._hwnd):
            return
        self._parked = True
        self._resize_control()

    def unpark(self):
        """显示时把控件窗口搬回客户区。

        窗口隐藏期间 Qt 不会补发 resizeEvent，必须在这里显式恢复，
        否则控件会留在屏幕外，画面错位。
        """
        self._parked = False
        self._resize_control()

    def _resize_control(self):
        if self._hwnd and win32gui.IsWindow(self._hwnd):
            _, _, width, height = win32gui.GetClientRect(int(self.winId()))
            x, y = (_PARK_ORIGIN, _PARK_ORIGIN) if self._parked else (0, 0)
            win32gui.MoveWindow(self._hwnd, x, y, width, height, True)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._resize_control()

    def focusInEvent(self, event):
        super().focusInEvent(event)
        if self._hwnd:
            target = _find_input_hwnd(self._hwnd)
            if target:
                try:
                    win32gui.SetFocus(target)
                except pywintypes.error:
                    pass
