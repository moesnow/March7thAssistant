"""Windows 启动器（Qt5 + CEF）后台驱动：UIA 控件读取、PrintWindow 后台截图与子窗口消息点击。

纯 ctypes 调用系统内置 UIAutomationCore.dll / oleacc.dll / user32.dll，无额外第三方依赖。
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes
from dataclasses import dataclass
import sys
import time
from typing import Iterable, Optional, Sequence

from PIL import Image

from utils.pause import pause_ctl

# COM / UIA 常量（与 UIAutomationCore.dll TypeLib 一致）
_COINIT_MULTITHREADED = 0x0
_RPC_E_CHANGED_MODE = -2147417850  # 0x80010106
_CLSCTX_INPROC_SERVER = 0x1

_TREESCOPE_SUBTREE = 0x7
_UIA_LEGACY_IACCESSIBLE_PATTERN_ID = 10018
_OBJID_CLIENT = 0xFFFFFFFC  # (DWORD)(-4)

# Win32 消息常量
_WM_MOUSEMOVE = 0x0200
_WM_LBUTTONDOWN = 0x0201
_WM_LBUTTONUP = 0x0202
_MK_LBUTTON = 0x0001
_PW_CLIENTONLY_RENDERFULLCONTENT = 3
_ERROR_ACCESS_DENIED = 5
_ERROR_INVALID_WINDOW_HANDLE = 1400

_CEF_RENDER_CLASS = "Chrome_RenderWidgetHostHWND"
_DIALOG_CLOSE_NAME = "el.dialog.close"

_CONTROL_TYPE_NAMES = {
    50000: "Button",
    50002: "CheckBox",
    50004: "Edit",
    50005: "Hyperlink",
    50006: "Image",
    50007: "ListItem",
    50009: "Menu",
    50011: "MenuItem",
    50013: "RadioButton",
    50018: "Tab",
    50019: "TabItem",
    50020: "Text",
    50025: "Custom",
    50026: "Group",
    50030: "Document",
    50032: "Window",
    50033: "Pane",
}

_INTERACTIVE_CONTROL_TYPES = frozenset({"Button", "MenuItem", "Hyperlink", "TabItem", "CheckBox", "RadioButton"})
_DIRECT_DEFAULT_ACTIONS = frozenset({"press", "click", "open", "check", "uncheck", "jump"})


@dataclass(frozen=True)
class LauncherElement:
    """单个 UIA 节点的纯 Python 快照（不持有 COM 指针）。"""

    control_type: str
    name: str
    rect: tuple[int, int, int, int]
    is_enabled: bool = True
    is_offscreen: bool = False
    aria_role: str = ""
    default_action: str = ""
    action_rect: Optional[tuple[int, int, int, int]] = None
    has_direct_action: bool = False

    @property
    def click_rect(self) -> tuple[int, int, int, int]:
        rect = self.action_rect or self.rect
        return rect

    @property
    def coordinates(self) -> tuple[tuple[int, int], tuple[int, int]]:
        left, top, right, bottom = self.click_rect
        return (left, top), (right, bottom)


@dataclass(frozen=True)
class LauncherUiaMatch:
    """一次 UIA 文本查找的命中结果。"""

    element: LauncherElement
    matched_text: str
    top_hwnd: int
    target_hwnd: int
    client_origin: tuple[int, int]
    client_size: tuple[int, int]

    @property
    def coordinates(self) -> tuple[tuple[int, int], tuple[int, int]]:
        return self.element.coordinates


def normalize_targets(target: str | Sequence[str]) -> tuple[str, ...]:
    if isinstance(target, str):
        return (target,)
    return tuple(str(item) for item in target if item)


def match_element_text(text: str, targets: Sequence[str], *, include: bool = False) -> Optional[str]:
    """按精确或包含规则匹配控件文案（自动忽略首尾空白）。"""
    cleaned = (text or "").strip()
    if not cleaned:
        return None
    if include:
        for candidate in targets:
            if candidate and candidate in cleaned:
                return candidate
        return None
    for candidate in targets:
        if cleaned == candidate:
            return candidate
    return None


def rect_in_crop(
    rect: tuple[int, int, int, int],
    client_origin: tuple[int, int],
    client_size: tuple[int, int],
    crop: tuple[float, float, float, float],
) -> bool:
    """判断屏幕坐标包围框中心是否落在指定相对客户区裁剪框内（兼容最小化时的 -32000 偏移）。"""
    left, top, right, bottom = rect
    width, height = client_size
    if right <= left or bottom <= top or width <= 0 or height <= 0:
        return False
    cx = (left + right) / 2.0 - client_origin[0]
    cy = (top + bottom) / 2.0 - client_origin[1]
    rx = cx / width
    ry = cy / height
    crop_x, crop_y, crop_w, crop_h = crop
    return crop_x <= rx <= crop_x + crop_w and crop_y <= ry <= crop_y + crop_h


def screen_to_client_point(
    point: tuple[int, int],
    client_origin: tuple[int, int],
    client_size: tuple[int, int],
) -> Optional[tuple[int, int]]:
    """将屏幕坐标换算为目标窗口客户区坐标，越界返回 None。"""
    width, height = client_size
    if width <= 0 or height <= 0:
        return None
    cx = int(round(point[0] - client_origin[0]))
    cy = int(round(point[1] - client_origin[1]))
    if 0 <= cx < width and 0 <= cy < height:
        return cx, cy
    return None


def _element_priority(element: LauncherElement, index: int) -> tuple[int, int, int, int]:
    """同文案多节点并存时，优先选择可交互控件、带直接动作、面积紧凑且位于 DOM 后方（上层）的节点。"""
    is_interactive = 1 if element.control_type in _INTERACTIVE_CONTROL_TYPES else 0
    has_action = 1 if element.has_direct_action else 0
    left, top, right, bottom = element.click_rect
    area = max(1, (right - left) * (bottom - top))
    # 排序键越大越优先：交互控件 > 直接动作 > 面积较小（避免整页容器）> DOM 后出现的上层节点
    return (is_interactive, has_action, -area, index)


def select_best_match(
    elements: Sequence[LauncherElement],
    targets: Sequence[str],
    *,
    include: bool = False,
    crop: tuple[float, float, float, float] = (0, 0, 1, 1),
    client_origin: tuple[int, int],
    client_size: tuple[int, int],
    top_hwnd: int,
    target_hwnd: int,
) -> Optional[LauncherUiaMatch]:
    """从 UIA 节点快照中选出最佳匹配目标。"""
    candidates: list[tuple[tuple[int, int, int, int], LauncherElement, str]] = []
    for index, element in enumerate(elements):
        if not element.is_enabled:
            continue
        matched = match_element_text(element.name, targets, include=include)
        if matched is None:
            continue
        if not rect_in_crop(element.click_rect, client_origin, client_size, crop):
            continue
        candidates.append((_element_priority(element, index), element, matched))
    if not candidates:
        return None
    candidates.sort(key=lambda item: item[0], reverse=True)
    _, best, matched_text = candidates[0]
    return LauncherUiaMatch(
        element=best,
        matched_text=matched_text,
        top_hwnd=top_hwnd,
        target_hwnd=target_hwnd,
        client_origin=client_origin,
        client_size=client_size,
    )


def has_dialog_element(elements: Sequence[LauncherElement]) -> bool:
    """检测启动器 CEF 页面内是否正显示 Element Plus 对话框。"""
    for element in elements:
        if not element.is_enabled:
            continue
        if element.control_type == "Button" and element.name == _DIALOG_CLOSE_NAME:
            return True
    return False


def _make_lparam(x: int, y: int) -> int:
    return (int(x) & 0xFFFF) | ((int(y) & 0xFFFF) << 16)


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]

    @classmethod
    def from_string(cls, text: str) -> "_GUID":
        guid = cls()
        ctypes.OleDLL("ole32").IIDFromString(ctypes.c_wchar_p(text), ctypes.byref(guid))
        return guid


def _vtable_call(ptr: ctypes.c_void_p, slot: int, restype, argtypes, *args):
    vtable = ctypes.cast(ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    fn = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)(vtable[slot])
    return fn(ptr, *args)


def _com_release(ptr: Optional[ctypes.c_void_p]) -> None:
    if ptr and ptr.value:
        try:
            _vtable_call(ptr, 2, wintypes.ULONG, ())
        except Exception:
            pass


class _ComScope:
    """线程安全的 COM 作用域：兼容调用线程已是 STA（如 Qt 主线程）的情况。"""

    def __init__(self):
        self._should_uninit = False

    def __enter__(self):
        ole32 = ctypes.windll.ole32
        ole32.CoInitializeEx.argtypes = (ctypes.c_void_p, wintypes.DWORD)
        ole32.CoInitializeEx.restype = ctypes.c_long
        hr = ole32.CoInitializeEx(None, _COINIT_MULTITHREADED)
        if hr in (0, 1):
            self._should_uninit = True
        elif hr != _RPC_E_CHANGED_MODE:
            raise OSError(f"CoInitializeEx 失败：0x{hr & 0xFFFFFFFF:08x}")
        return self

    def __exit__(self, exc_type, exc, tb):
        if self._should_uninit:
            try:
                ctypes.windll.ole32.CoUninitialize()
            except Exception:
                pass


class Win32LauncherApi:
    """启动器 Win32 底层操作边界（子窗口定位、后台 PrintWindow 截图、PostMessage 点击）。"""

    def __init__(self, logger=None):
        self.logger = logger
        self._user32 = None
        self._gui = None
        self._ui = None
        self._psutil = None
        self._process = None

    def _ensure_win32(self):
        if sys.platform != "win32":
            raise RuntimeError("启动器后台操作仅支持 Windows 平台")
        if self._gui is None:
            import psutil
            import win32gui
            import win32process
            import win32ui

            self._gui = win32gui
            self._ui = win32ui
            self._psutil = psutil
            self._process = win32process
            user32 = ctypes.WinDLL("user32", use_last_error=True)
            user32.PostMessageW.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
            user32.PostMessageW.restype = wintypes.BOOL
            user32.PrintWindow.argtypes = (wintypes.HWND, wintypes.HDC, wintypes.UINT)
            user32.PrintWindow.restype = wintypes.BOOL
            self._user32 = user32

    def is_valid_window(self, hwnd: int) -> bool:
        self._ensure_win32()
        return bool(hwnd and self._gui.IsWindow(hwnd) and self._gui.IsWindowVisible(hwnd))

    def is_minimized(self, hwnd: int) -> bool:
        self._ensure_win32()
        return bool(hwnd and self._gui.IsWindow(hwnd) and self._gui.IsIconic(hwnd))

    def find_window(self, title: str, process_name: Optional[str] = None) -> Optional[int]:
        """按窗口标题（及可选进程名）查找可见顶层窗口。"""
        self._ensure_win32()
        from pathlib import Path

        expected_stem = Path(process_name).stem.casefold() if process_name else ""
        matches: list[int] = []

        def callback(hwnd, _):
            if not self._gui.IsWindowVisible(hwnd):
                return
            if self._gui.GetWindowText(hwnd) != title:
                return
            if expected_stem:
                try:
                    _, pid = self._process.GetWindowThreadProcessId(hwnd)
                    pname = Path(self._psutil.Process(pid).name()).stem.casefold()
                except Exception:
                    return
                if pname != expected_stem:
                    return
            matches.append(hwnd)

        self._gui.EnumWindows(callback, None)
        return matches[0] if matches else None

    def find_render_hwnd(self, top_hwnd: int) -> Optional[int]:
        """查找启动器内嵌 CEF 的 Chrome_RenderWidgetHostHWND 子窗口。"""
        self._ensure_win32()
        if not top_hwnd or not self._gui.IsWindow(top_hwnd):
            return None
        found: list[int] = []

        def callback(hwnd, _):
            try:
                if self._gui.GetClassName(hwnd) == _CEF_RENDER_CLASS:
                    found.append(hwnd)
            except Exception:
                pass

        try:
            self._gui.EnumChildWindows(top_hwnd, callback, None)
        except Exception:
            return None
        return found[0] if found else None

    def get_client_geometry(self, hwnd: int) -> Optional[tuple[tuple[int, int], tuple[int, int]]]:
        """返回目标窗口的 ((client_origin_x, client_origin_y), (width, height))。"""
        self._ensure_win32()
        if not hwnd or not self._gui.IsWindow(hwnd):
            return None
        try:
            left, top, right, bottom = self._gui.GetClientRect(hwnd)
            origin = self._gui.ClientToScreen(hwnd, (left, top))
        except Exception:
            return None
        width, height = right - left, bottom - top
        if width <= 0 or height <= 0:
            return None
        return (int(origin[0]), int(origin[1])), (int(width), int(height))

    def capture_window(
        self,
        hwnd: int,
        crop: tuple[float, float, float, float] = (0, 0, 1, 1),
    ) -> Optional[tuple[Image.Image, tuple[int, int, int, int], float]]:
        """使用 PrintWindow(PW_CLIENTONLY | PW_RENDERFULLCONTENT) 后台截取启动器窗口。

        绝不回退到桌面截屏；窗口最小化或无效时返回 None。
        """
        self._ensure_win32()
        if not hwnd or not self._gui.IsWindow(hwnd) or self._gui.IsIconic(hwnd):
            return None
        geometry = self.get_client_geometry(hwnd)
        if geometry is None:
            return None
        (origin_x, origin_y), (width, height) = geometry

        hwnd_dc = None
        mfc_dc = None
        save_dc = None
        bitmap = None
        try:
            hwnd_dc = self._gui.GetWindowDC(hwnd)
            if not hwnd_dc:
                return None
            mfc_dc = self._ui.CreateDCFromHandle(hwnd_dc)
            save_dc = mfc_dc.CreateCompatibleDC()
            bitmap = self._ui.CreateBitmap()
            bitmap.CreateCompatibleBitmap(mfc_dc, width, height)
            save_dc.SelectObject(bitmap)
            result = self._user32.PrintWindow(hwnd, save_dc.GetSafeHdc(), _PW_CLIENTONLY_RENDERFULLCONTENT)
            if result != 1:
                return None
            bmp_info = bitmap.GetInfo()
            bmp_bytes = bitmap.GetBitmapBits(True)
            img = Image.frombuffer(
                "RGB",
                (bmp_info["bmWidth"], bmp_info["bmHeight"]),
                bmp_bytes,
                "raw",
                "BGRX",
                0,
                1,
            )
        except Exception as error:
            if self.logger:
                self.logger.debug(f"启动器后台截图失败：{error}")
            return None
        finally:
            if bitmap is not None:
                try:
                    self._gui.DeleteObject(bitmap.GetHandle())
                except Exception:
                    pass
            if save_dc is not None:
                try:
                    save_dc.DeleteDC()
                except Exception:
                    pass
            if mfc_dc is not None:
                try:
                    mfc_dc.DeleteDC()
                except Exception:
                    pass
            if hwnd_dc:
                try:
                    self._gui.ReleaseDC(hwnd, hwnd_dc)
                except Exception:
                    pass

        crop_left = max(0, min(width, int(width * crop[0])))
        crop_top = max(0, min(height, int(height * crop[1])))
        crop_w = max(0, min(width - crop_left, int(width * crop[2])))
        crop_h = max(0, min(height - crop_top, int(height * crop[3])))
        if crop_w <= 0 or crop_h <= 0:
            return None
        cropped = img.crop((crop_left, crop_top, crop_left + crop_w, crop_top + crop_h))
        screenshot_pos = (origin_x + crop_left, origin_y + crop_top, crop_w, crop_h)
        return cropped, screenshot_pos, 1.0

    def _post(self, hwnd: int, msg: int, wparam: int, lparam: int) -> bool:
        ctypes.set_last_error(0)
        ok = bool(self._user32.PostMessageW(hwnd, msg, wparam, lparam))
        if not ok:
            error = ctypes.get_last_error()
            if self.logger:
                if error == _ERROR_ACCESS_DENIED:
                    self.logger.error("向启动器窗口发送后台点击被系统拒绝（UIPI 权限不足，请以管理员身份运行）")
                elif error == _ERROR_INVALID_WINDOW_HANDLE:
                    self.logger.debug("启动器窗口句柄已失效，取消本次点击")
                else:
                    self.logger.error(f"向启动器窗口发送消息失败：WinError {error}")
        return ok

    def post_click_client(self, target_hwnd: int, client_x: int, client_y: int) -> bool:
        """向目标窗口（Chrome_RenderWidgetHostHWND）投递后台鼠标点击，不抢焦点、不动真实光标。"""
        self._ensure_win32()
        pause_ctl.check_stop()
        if not target_hwnd or not self._gui.IsWindow(target_hwnd):
            return False
        lparam = _make_lparam(client_x, client_y)
        if not self._post(target_hwnd, _WM_MOUSEMOVE, 0, lparam):
            return False
        time.sleep(0.05)
        pause_ctl.check_stop()
        if not self._post(target_hwnd, _WM_LBUTTONDOWN, _MK_LBUTTON, lparam):
            return False
        time.sleep(0.06)
        if not self._post(target_hwnd, _WM_LBUTTONUP, 0, lparam):
            return False
        if self.logger:
            self.logger.debug(f"启动器后台点击 hwnd={target_hwnd} client=({client_x}, {client_y})")
        return True

    def post_click_screen(self, top_hwnd: int, screen_x: int, screen_y: int) -> bool:
        """将屏幕坐标换算至启动器渲染子窗口客户区后执行后台点击。"""
        target_hwnd = self.find_render_hwnd(top_hwnd) or top_hwnd
        geometry = self.get_client_geometry(target_hwnd)
        if geometry is None:
            return False
        client_origin, client_size = geometry
        client_point = screen_to_client_point((screen_x, screen_y), client_origin, client_size)
        if client_point is None:
            if self.logger:
                self.logger.debug(
                    f"启动器点击坐标超出客户区：screen=({screen_x}, {screen_y}), origin={client_origin}, size={client_size}"
                )
            return False
        return self.post_click_client(target_hwnd, client_point[0], client_point[1])


class Win32UiaClient:
    """Windows 原生 UIA 客户端：唤醒 CEF 无障碍树、读取 DOM 节点快照并支持 LegacyIAccessible 触发。"""

    def __init__(self, logger=None):
        self.logger = logger
        self._woken_hwnds: set[int] = set()
        self._guids = None
        self._ole32 = None
        self._oleaut32 = None
        self._oleacc = None

    def _ensure_com_libs(self):
        if sys.platform != "win32":
            raise RuntimeError("UIA 仅支持 Windows 平台")
        if self._guids is not None:
            return
        self._ole32 = ctypes.OleDLL("ole32")
        self._oleaut32 = ctypes.OleDLL("oleaut32")
        self._oleaut32.SysFreeString.argtypes = (ctypes.c_void_p,)
        self._oleaut32.SysFreeString.restype = None
        self._oleacc = ctypes.OleDLL("oleacc")
        self._oleacc.AccessibleObjectFromWindow.argtypes = (
            wintypes.HWND,
            wintypes.DWORD,
            ctypes.POINTER(_GUID),
            ctypes.POINTER(ctypes.c_void_p),
        )
        self._oleacc.AccessibleObjectFromWindow.restype = ctypes.c_long
        self._guids = {
            "clsid_uia": _GUID.from_string("{FF48DBA4-60EF-4201-AA87-54103EEF594E}"),
            "iid_uia": _GUID.from_string("{30CBE57D-D9D0-452A-AB13-7AC5AC4825EE}"),
            "iid_legacy": _GUID.from_string("{828055AD-355B-4435-86D5-3B51C14A9B1B}"),
            "iid_iaccessible": _GUID.from_string("{618736E0-3C3D-11CF-810C-00AA00389B71}"),
        }

    def _get_bstr(self, ptr: ctypes.c_void_p, slot: int) -> str:
        bstr = ctypes.c_void_p()
        hr = _vtable_call(ptr, slot, ctypes.c_long, (ctypes.POINTER(ctypes.c_void_p),), ctypes.byref(bstr))
        if hr != 0 or not bstr.value:
            return ""
        try:
            return ctypes.wstring_at(bstr.value)
        finally:
            self._oleaut32.SysFreeString(bstr)

    def wake_accessibility(self, hwnd: int) -> bool:
        """通过 AccessibleObjectFromWindow(OBJID_CLIENT) 触发 WM_GETOBJECT 唤醒 Chromium 无障碍树。"""
        self._ensure_com_libs()
        acc = ctypes.c_void_p()
        try:
            hr = self._oleacc.AccessibleObjectFromWindow(
                wintypes.HWND(hwnd),
                wintypes.DWORD(_OBJID_CLIENT),
                ctypes.byref(self._guids["iid_iaccessible"]),
                ctypes.byref(acc),
            )
            return hr == 0
        except Exception as error:
            if self.logger:
                self.logger.debug(f"唤醒启动器无障碍树失败：{error}")
            return False
        finally:
            _com_release(acc)

    def _create_uia(self) -> ctypes.c_void_p:
        uia = ctypes.c_void_p()
        hr = self._ole32.CoCreateInstance(
            ctypes.byref(self._guids["clsid_uia"]),
            None,
            _CLSCTX_INPROC_SERVER,
            ctypes.byref(self._guids["iid_uia"]),
            ctypes.byref(uia),
        )
        if hr != 0 or not uia.value:
            raise OSError(f"创建 CUIAutomation 失败：0x{hr & 0xFFFFFFFF:08x}")
        return uia

    def _element_from_handle(self, uia: ctypes.c_void_p, hwnd: int) -> Optional[ctypes.c_void_p]:
        elem = ctypes.c_void_p()
        hr = _vtable_call(
            uia,
            6,
            ctypes.c_long,
            (wintypes.HWND, ctypes.POINTER(ctypes.c_void_p)),
            wintypes.HWND(hwnd),
            ctypes.byref(elem),
        )
        return elem if hr == 0 and elem.value else None

    def _get_control_walker(self, uia: ctypes.c_void_p) -> Optional[ctypes.c_void_p]:
        walker = ctypes.c_void_p()
        hr = _vtable_call(uia, 14, ctypes.c_long, (ctypes.POINTER(ctypes.c_void_p),), ctypes.byref(walker))
        return walker if hr == 0 and walker.value else None

    def _get_raw_walker(self, uia: ctypes.c_void_p) -> Optional[ctypes.c_void_p]:
        walker = ctypes.c_void_p()
        hr = _vtable_call(uia, 16, ctypes.c_long, (ctypes.POINTER(ctypes.c_void_p),), ctypes.byref(walker))
        return walker if hr == 0 and walker.value else None

    def _walk_to_wake_chromium(self, uia: ctypes.c_void_p, top_hwnd: int, max_nodes: int = 40) -> None:
        """从顶层 Qt 窗口向下遍历到 Chrome_WidgetWin_0 / Chrome_RenderWidgetHostHWND，触发 Chromium UIA Provider 初始化。"""
        root = self._element_from_handle(uia, top_hwnd)
        if not root:
            return
        walker = self._get_control_walker(uia)
        if not walker:
            _com_release(root)
            return
        visited = 0

        def visit(elem: ctypes.c_void_p, depth: int):
            nonlocal visited
            if visited >= max_nodes or depth > 8:
                return
            visited += 1
            child = ctypes.c_void_p()
            hr = _vtable_call(
                walker,
                4,
                ctypes.c_long,
                (ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)),
                elem,
                ctypes.byref(child),
            )
            while hr == 0 and child.value and visited < max_nodes:
                visit(child, depth + 1)
                nxt = ctypes.c_void_p()
                hr = _vtable_call(
                    walker,
                    6,
                    ctypes.c_long,
                    (ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)),
                    child,
                    ctypes.byref(nxt),
                )
                _com_release(child)
                child = nxt
            if child.value:
                _com_release(child)

        try:
            visit(root, 0)
        finally:
            _com_release(walker)
            _com_release(root)

    def _find_all(self, uia: ctypes.c_void_p, root: ctypes.c_void_p) -> list[ctypes.c_void_p]:
        cond = ctypes.c_void_p()
        hr = _vtable_call(uia, 21, ctypes.c_long, (ctypes.POINTER(ctypes.c_void_p),), ctypes.byref(cond))
        if hr != 0 or not cond.value:
            return []
        arr = ctypes.c_void_p()
        try:
            hr = _vtable_call(
                root,
                6,
                ctypes.c_long,
                (ctypes.c_int, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)),
                _TREESCOPE_SUBTREE,
                cond,
                ctypes.byref(arr),
            )
        finally:
            _com_release(cond)
        if hr != 0 or not arr.value:
            return []
        result: list[ctypes.c_void_p] = []
        try:
            length = ctypes.c_int()
            _vtable_call(arr, 3, ctypes.c_long, (ctypes.POINTER(ctypes.c_int),), ctypes.byref(length))
            for idx in range(length.value):
                ep = ctypes.c_void_p()
                if (
                    _vtable_call(
                        arr,
                        4,
                        ctypes.c_long,
                        (ctypes.c_int, ctypes.POINTER(ctypes.c_void_p)),
                        idx,
                        ctypes.byref(ep),
                    )
                    == 0
                    and ep.value
                ):
                    result.append(ep)
        finally:
            _com_release(arr)
        return result

    def _read_rect(self, elem: ctypes.c_void_p) -> tuple[int, int, int, int]:
        rect = wintypes.RECT()
        hr = _vtable_call(elem, 43, ctypes.c_long, (ctypes.POINTER(wintypes.RECT),), ctypes.byref(rect))
        if hr != 0:
            return (0, 0, 0, 0)
        return (int(rect.left), int(rect.top), int(rect.right), int(rect.bottom))

    def _read_default_action(self, elem: ctypes.c_void_p) -> str:
        pat = ctypes.c_void_p()
        hr = _vtable_call(
            elem,
            14,
            ctypes.c_long,
            (ctypes.c_int, ctypes.POINTER(_GUID), ctypes.POINTER(ctypes.c_void_p)),
            _UIA_LEGACY_IACCESSIBLE_PATTERN_ID,
            ctypes.byref(self._guids["iid_legacy"]),
            ctypes.byref(pat),
        )
        if hr != 0 or not pat.value:
            return ""
        try:
            return self._get_bstr(pat, 15).strip().lower()
        finally:
            _com_release(pat)

    def _do_legacy_default_action(self, elem: ctypes.c_void_p) -> bool:
        pat = ctypes.c_void_p()
        hr = _vtable_call(
            elem,
            14,
            ctypes.c_long,
            (ctypes.c_int, ctypes.POINTER(_GUID), ctypes.POINTER(ctypes.c_void_p)),
            _UIA_LEGACY_IACCESSIBLE_PATTERN_ID,
            ctypes.byref(self._guids["iid_legacy"]),
            ctypes.byref(pat),
        )
        if hr != 0 or not pat.value:
            return False
        try:
            return _vtable_call(pat, 4, ctypes.c_long, ()) == 0
        finally:
            _com_release(pat)

    def _find_tight_clickable_parent(
        self,
        walker: Optional[ctypes.c_void_p],
        elem: ctypes.c_void_p,
        max_area: int,
    ) -> Optional[tuple[ctypes.c_void_p, tuple[int, int, int, int], str]]:
        """沿 RawView 向上最多找 2 层，定位紧邻且非整页容器的可点击父节点（如 Vue <div @click>）。"""
        if not walker:
            return None
        cur = elem
        owned: list[ctypes.c_void_p] = []
        try:
            for _ in range(2):
                parent = ctypes.c_void_p()
                hr = _vtable_call(
                    walker,
                    3,
                    ctypes.c_long,
                    (ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)),
                    cur,
                    ctypes.byref(parent),
                )
                if hr != 0 or not parent.value:
                    break
                owned.append(parent)
                action = self._read_default_action(parent)
                rect = self._read_rect(parent)
                area = max(0, rect[2] - rect[0]) * max(0, rect[3] - rect[1])
                if action in _DIRECT_DEFAULT_ACTIONS and 0 < area <= max_area:
                    owned.remove(parent)
                    return parent, rect, action
                cur = parent
            return None
        finally:
            for item in owned:
                _com_release(item)

    def _snapshot_elem(
        self,
        elem: ctypes.c_void_p,
        walker: Optional[ctypes.c_void_p],
        max_parent_area: int,
    ) -> LauncherElement:
        ct_val = ctypes.c_int()
        _vtable_call(elem, 21, ctypes.c_long, (ctypes.POINTER(ctypes.c_int),), ctypes.byref(ct_val))
        control_type = _CONTROL_TYPE_NAMES.get(ct_val.value, f"Unknown({ct_val.value})")
        name = self._get_bstr(elem, 23)
        en_val = wintypes.BOOL()
        en_hr = _vtable_call(elem, 28, ctypes.c_long, (ctypes.POINTER(wintypes.BOOL),), ctypes.byref(en_val))
        is_enabled = bool(en_val.value) if en_hr == 0 else True
        off_val = wintypes.BOOL()
        off_hr = _vtable_call(elem, 38, ctypes.c_long, (ctypes.POINTER(wintypes.BOOL),), ctypes.byref(off_val))
        is_offscreen = bool(off_val.value) if off_hr == 0 else False
        aria_role = self._get_bstr(elem, 45)
        rect = self._read_rect(elem)
        default_action = self._read_default_action(elem)
        has_direct = default_action in _DIRECT_DEFAULT_ACTIONS
        action_rect = None
        if not has_direct and control_type == "Text" and name.strip():
            found_parent = self._find_tight_clickable_parent(walker, elem, max_parent_area)
            if found_parent is not None:
                parent_ptr, parent_rect, _parent_action = found_parent
                _com_release(parent_ptr)
                action_rect = parent_rect
                has_direct = True
        return LauncherElement(
            control_type=control_type,
            name=name,
            rect=rect,
            is_enabled=is_enabled,
            is_offscreen=is_offscreen,
            aria_role=aria_role,
            default_action=default_action,
            action_rect=action_rect,
            has_direct_action=has_direct,
        )

    def snapshot_elements(
        self,
        target_hwnd: int,
        *,
        top_hwnd: Optional[int] = None,
        client_size: tuple[int, int] = (1280, 720),
        wake_wait: float = 0.35,
    ) -> list[LauncherElement]:
        """读取目标窗口（Chrome_RenderWidgetHostHWND 或顶层窗口）当前 UIA 节点快照。"""
        self._ensure_com_libs()
        if not target_hwnd:
            return []
        max_parent_area = max(1, int(client_size[0] * client_size[1] * 0.4))
        try:
            with _ComScope():
                uia = self._create_uia()
                try:
                    elems = self._query_snapshot_once(uia, target_hwnd, max_parent_area)
                    # 若仅返回未激活的 Chrome Legacy Window / 空 Document，需要从顶层窗口自顶向下走一次 UIA 握手并唤醒。
                    if len(elems) <= 1:
                        if top_hwnd and top_hwnd != target_hwnd:
                            self._walk_to_wake_chromium(uia, top_hwnd)
                        self.wake_accessibility(target_hwnd)
                        self._woken_hwnds.add(target_hwnd)
                        if wake_wait > 0:
                            time.sleep(wake_wait)
                        elems = self._query_snapshot_once(uia, target_hwnd, max_parent_area)
                    return elems
                finally:
                    _com_release(uia)
        except Exception as error:
            if self.logger:
                self.logger.debug(f"读取启动器 UIA 树失败：{error}")
            return []

    def _query_snapshot_once(
        self,
        uia: ctypes.c_void_p,
        target_hwnd: int,
        max_parent_area: int,
    ) -> list[LauncherElement]:
        root = self._element_from_handle(uia, target_hwnd)
        if not root:
            return []
        walker = self._get_raw_walker(uia)
        raw_elems: list[ctypes.c_void_p] = []
        try:
            raw_elems = self._find_all(uia, root)
            return [self._snapshot_elem(ep, walker, max_parent_area) for ep in raw_elems]
        finally:
            for ep in raw_elems:
                _com_release(ep)
            _com_release(walker)
            _com_release(root)

    def do_default_action_for_match(self, match: LauncherUiaMatch) -> bool:
        """通过 LegacyIAccessible.DoDefaultAction() 静默触发匹配节点（不抢前台、不改 Z 序、不动鼠标）。"""
        self._ensure_com_libs()
        pause_ctl.check_stop()
        max_parent_area = max(1, int(match.client_size[0] * match.client_size[1] * 0.4))
        expected_name = (match.element.name or "").strip()
        try:
            with _ComScope():
                uia = self._create_uia()
                root = None
                walker = None
                raw_elems: list[ctypes.c_void_p] = []
                try:
                    root = self._element_from_handle(uia, match.target_hwnd)
                    if not root:
                        return False
                    walker = self._get_raw_walker(uia)
                    raw_elems = self._find_all(uia, root)
                    candidates: list[tuple[tuple[int, int, int, int], ctypes.c_void_p, LauncherElement]] = []
                    for idx, ep in enumerate(raw_elems):
                        snap = self._snapshot_elem(ep, walker, max_parent_area)
                        if not snap.is_enabled:
                            continue
                        if (snap.name or "").strip() != expected_name:
                            continue
                        if snap.rect == match.element.rect or snap.click_rect == match.element.click_rect:
                            candidates.append((_element_priority(snap, idx), ep, snap))
                    if not candidates:
                        return False
                    candidates.sort(key=lambda item: item[0], reverse=True)
                    _, target_ep, snap = candidates[0]
                    if snap.default_action in _DIRECT_DEFAULT_ACTIONS:
                        return self._do_legacy_default_action(target_ep)
                    found_parent = self._find_tight_clickable_parent(walker, target_ep, max_parent_area)
                    if found_parent is not None:
                        parent_ptr, _, _ = found_parent
                        try:
                            return self._do_legacy_default_action(parent_ptr)
                        finally:
                            _com_release(parent_ptr)
                    return False
                finally:
                    for ep in raw_elems:
                        _com_release(ep)
                    _com_release(walker)
                    _com_release(root)
                    _com_release(uia)
        except Exception as error:
            if self.logger:
                self.logger.debug(f"启动器 UIA DoDefaultAction 失败：{error}")
            return False


def iter_matched_texts(elements: Iterable[LauncherElement]) -> list[str]:
    return [el.name.strip() for el in elements if el.name and el.name.strip()]
