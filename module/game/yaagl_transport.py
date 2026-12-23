"""YaaGL 后端的 macOS 传输层：窗口查询、Quartz 截图、应用激活与进程管理。

与 playcover_transport 相同的约定：只用 ctypes 调系统框架（CoreGraphics /
CoreFoundation / ImageIO / libobjc），不引入 pyobjc 依赖。键鼠注入复用
pyautogui（底层同为 CGEvent），相对视角移动单独走 CGEventSetIntegerValue。
"""
import ctypes
import ctypes.util
import os
import platform
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass

from module.game.adb_transport import AdbError
from module.localization import tr

GAME_PROCESS_HINTS = ("starrail", "wine64-preloader")
TITLE_HINTS = ("崩坏：星穹铁道", "Honkai: Star Rail", "StarRail", "星穹铁道")
LAUNCHER_APP_NAME = "YAAGL"
LAUNCHER_APP_DIRS = ("/Applications", os.path.expanduser("~/Applications"))

_INF = float("inf")

# 游戏画面 16:9 贴在窗口底部，上方多出的部分是 macOS 标题栏；比例明显不是 16:9 时不按标题栏处理。
_TITLE_BAR_MAX_RATIO = 0.05
_TITLE_BAR_MIN_PIXELS = 48


def title_bar_pixels(width, height, resolution=(1920, 1080)):
    """窗口截图顶部属于 macOS 标题栏的像素数；判断不出比例时返回 0，由调用方按原画面处理。"""
    if width <= 0 or height <= 0:
        return 0
    content_height = round(width * resolution[1] / resolution[0])
    top = height - content_height
    if 0 < top <= max(_TITLE_BAR_MIN_PIXELS, round(width * _TITLE_BAR_MAX_RATIO)):
        return top
    return 0


class YaaGLError(AdbError):
    """YaaGL 运行失败。沿用 AdbError 的 code 约定，由任务层统一处理。"""


def supported_platform():
    return sys.platform == "darwin"


def ensure_supported_platform():
    if not supported_platform():
        raise YaaGLError("platform_unsupported", tr("YaaGL 运行方式仅支持 macOS"))


# --------------------------------------------------------------------------- #
# CoreFoundation / CoreGraphics 绑定
# --------------------------------------------------------------------------- #

class _CGPoint(ctypes.Structure):
    _fields_ = [("x", ctypes.c_double), ("y", ctypes.c_double)]


class _CGSize(ctypes.Structure):
    _fields_ = [("width", ctypes.c_double), ("height", ctypes.c_double)]


class _CGRect(ctypes.Structure):
    _fields_ = [("origin", _CGPoint), ("size", _CGSize)]


class _CoreGraphics:
    """ctypes 封装。CGWindowListCreateImage 在较新 macOS 上已废弃但仍是
    无需辅助功能权限抓取指定窗口的唯一公开接口，黑屏时由全屏区域截图兜底。"""

    _UTF8 = 0x08000100
    _VP = ctypes.c_void_p

    def __init__(self):
        self.cf = ctypes.CDLL(ctypes.util.find_library("CoreFoundation"))
        self.cg = ctypes.CDLL(ctypes.util.find_library("CoreGraphics"))
        self.io = ctypes.CDLL(ctypes.util.find_library("ImageIO"))
        vp = self._VP
        c_long = ctypes.c_long
        c_uint32 = ctypes.c_uint32
        c_bool = ctypes.c_bool
        c_char_p = ctypes.c_char_p

        self.cf.CFArrayGetCount.restype = c_long
        self.cf.CFArrayGetCount.argtypes = [vp]
        self.cf.CFArrayGetValueAtIndex.restype = vp
        self.cf.CFArrayGetValueAtIndex.argtypes = [vp, c_long]
        self.cf.CFDictionaryGetValue.restype = vp
        self.cf.CFDictionaryGetValue.argtypes = [vp, vp]
        self.cf.CFStringCreateWithCString.restype = vp
        self.cf.CFStringCreateWithCString.argtypes = [vp, c_char_p, c_uint32]
        self.cf.CFStringGetLength.restype = c_long
        self.cf.CFStringGetLength.argtypes = [vp]
        self.cf.CFStringGetCString.restype = c_bool
        self.cf.CFStringGetCString.argtypes = [vp, c_char_p, c_long, c_uint32]
        self.cf.CFNumberGetValue.restype = c_bool
        self.cf.CFNumberGetValue.argtypes = [vp, ctypes.c_int, vp]
        self.cf.CFRelease.argtypes = [vp]
        self.cf.CFURLCreateFromFileSystemRepresentation.restype = vp
        self.cf.CFURLCreateFromFileSystemRepresentation.argtypes = [vp, c_char_p, ctypes.c_long, c_bool]

        self.cg.CGMainDisplayID.restype = ctypes.c_uint32
        self.cg.CGDisplayPixelsWide.restype = ctypes.c_size_t
        self.cg.CGDisplayPixelsHigh.restype = ctypes.c_size_t
        self.cg.CGDisplayBounds.restype = _CGRect
        self.cg.CGDisplayBounds.argtypes = [ctypes.c_uint32]
        self.cg.CGWindowListCopyWindowInfo.restype = vp
        self.cg.CGWindowListCopyWindowInfo.argtypes = [c_uint32, ctypes.c_uint32]
        self.cg.CGWindowListCreateImage.restype = vp
        self.cg.CGWindowListCreateImage.argtypes = [_CGRect, c_uint32, ctypes.c_uint32, c_uint32]
        self.cg.CGDisplayCreateImage.restype = vp
        self.cg.CGDisplayCreateImage.argtypes = [ctypes.c_uint32]
        self.cg.CGImageCreateWithImageInRect.restype = vp
        self.cg.CGImageCreateWithImageInRect.argtypes = [vp, _CGRect]
        self.cg.CGImageGetWidth.restype = ctypes.c_size_t
        self.cg.CGImageGetWidth.argtypes = [vp]
        self.cg.CGImageGetHeight.restype = ctypes.c_size_t
        self.cg.CGImageGetHeight.argtypes = [vp]
        self.cg.CGImageRelease.argtypes = [vp]
        # 屏幕录制预检在 macOS 10.15 才有，老系统上保持 None 让调用方退回实际截图判断。
        self._screen_preflight = getattr(self.cg, "CGPreflightScreenCaptureAccess", None)
        if self._screen_preflight is not None:
            self._screen_preflight.restype = c_bool
            self._screen_preflight.argtypes = []

        self.io.CGImageDestinationCreateWithURL.restype = vp
        self.io.CGImageDestinationCreateWithURL.argtypes = [vp, vp, ctypes.c_size_t, vp]
        self.io.CGImageDestinationAddImage.restype = c_bool
        self.io.CGImageDestinationAddImage.argtypes = [vp, vp, vp]
        self.io.CGImageDestinationFinalize.restype = c_bool
        self.io.CGImageDestinationFinalize.argtypes = [vp]

        def key(name):
            return self.cf.CFStringCreateWithCString(None, name.encode("utf-8"), self._UTF8)

        self._keys = {name: key(f"kCGWindow{name}") for name in
                      ("Number", "OwnerPID", "Layer", "OwnerName", "Name", "Bounds")}
        # kCGWindowBounds 是含 X/Y/Width/Height 四个键的嵌套字典，不是 CGRect。
        self._bounds_keys = {name: key(name) for name in ("X", "Y", "Width", "Height")}

    def number(self, value):
        result = ctypes.c_int64()
        if not value or not self.cf.CFNumberGetValue(value, 4, ctypes.byref(result)):
            return None
        return result.value

    def string(self, value):
        if not value:
            return ""
        length = self.cf.CFStringGetLength(value)
        size = length * 4 + 1
        buffer = ctypes.create_string_buffer(size)
        if self.cf.CFStringGetCString(value, buffer, size, self._UTF8):
            return buffer.value.decode("utf-8", "replace")
        return ""

    def onscreen_windows(self):
        """返回屏幕上普通层窗口的信息列表（不移动、不聚焦任何窗口）。"""
        options = 1 | 16  # onScreenOnly | excludeDesktopElements
        info_array = self.cg.CGWindowListCopyWindowInfo(options, 0)
        if not info_array:
            return []
        windows = []
        try:
            for index in range(self.cf.CFArrayGetCount(info_array)):
                info = self.cf.CFArrayGetValueAtIndex(info_array, index)
                bounds = self.cf.CFDictionaryGetValue(info, self._keys["Bounds"])
                if not bounds:
                    continue
                rect = {}
                for name, bounds_key in self._bounds_keys.items():
                    rect[name] = self.number(self.cf.CFDictionaryGetValue(bounds, bounds_key)) or 0.0
                windows.append({
                    "num": self.number(self.cf.CFDictionaryGetValue(info, self._keys["Number"])),
                    "pid": self.number(self.cf.CFDictionaryGetValue(info, self._keys["OwnerPID"])),
                    "layer": self.number(self.cf.CFDictionaryGetValue(info, self._keys["Layer"])),
                    "owner": self.string(self.cf.CFDictionaryGetValue(info, self._keys["OwnerName"])),
                    "title": self.string(self.cf.CFDictionaryGetValue(info, self._keys["Name"])),
                    "bounds": (rect["X"], rect["Y"], rect["Width"], rect["Height"]),
                })
        finally:
            self.cf.CFRelease(info_array)
        return windows

    def rect_null(self):
        # CGRectNull：origin=(inf, inf)，size=(0, 0)。用 CGWindowListCreateImage 抓窗口时不要传无限大尺寸。
        return _CGRect(_CGPoint(_INF, _INF), _CGSize(0.0, 0.0))

    def image_to_png_bytes(self, image):
        if not image:
            return b""
        fd, path = tempfile.mkstemp(suffix=".png")
        os.close(fd)
        url = type_str = destination = None
        try:
            raw = path.encode("utf-8")
            url = self.cf.CFURLCreateFromFileSystemRepresentation(None, raw, len(raw), False)
            type_str = self.cf.CFStringCreateWithCString(None, b"public.png", self._UTF8)
            destination = self.io.CGImageDestinationCreateWithURL(url, type_str, 1, None)
            if not destination or not self.io.CGImageDestinationAddImage(destination, image, None) \
                    or not self.io.CGImageDestinationFinalize(destination):
                return b""
            with open(path, "rb") as stream:
                return stream.read()
        finally:
            for value in (url, type_str, destination):
                if value:
                    self.cf.CFRelease(value)
            if image:
                self.cg.CGImageRelease(image)
            try:
                os.unlink(path)
            except OSError:
                pass

    def capture_window_png(self, window_id):
        # kCGWindowListOptionIncludingWindow = 1 << 3。传错成其它位（如 1 << 15）时系统会忽略窗口编号，
        # 返回整块屏幕的合成画面（Retina 下还会是数倍尺寸），OCR 永远识别不到游戏界面。
        image = self.cg.CGWindowListCreateImage(self.rect_null(), 1 << 3, window_id, 1)
        return self.image_to_png_bytes(image)

    def capture_region_png(self, region):
        """按全局点坐标区域截取主显示器。region=(x, y, w, h)，先换算成物理像素。"""
        display = self.cg.CGMainDisplayID()
        image = self.cg.CGDisplayCreateImage(display)
        if not image:
            return b""
        scale = self.backing_scale()
        rect = _CGRect(_CGPoint(region[0] * scale), _CGSize(region[2] * scale, region[3] * scale))
        cropped = self.cg.CGImageCreateWithImageInRect(image, rect)
        self.cg.CGImageRelease(image)
        return self.image_to_png_bytes(cropped)

    def backing_scale(self):
        display = self.cg.CGMainDisplayID()
        width = self.cg.CGDisplayBounds(display).size.width
        pixels = self.cg.CGDisplayPixelsWide(display)
        if not width:
            return 1.0
        scale = pixels / width
        return scale if scale > 0.5 else 1.0

    def window_onscreen(self, window_id):
        return any(w["num"] == window_id for w in self.onscreen_windows())

    def preflight_screen_capture(self):
        """True/False 表示是否已授予屏幕录制权限，None 表示系统没有这个预检接口。"""
        return bool(self._screen_preflight()) if self._screen_preflight is not None else None

    def frontmost_number(self, windows):
        """窗口列表里最靠前的普通层窗口编号；CGWindowList 按从前到后排序。"""
        for window in windows:
            if window["layer"] == 0:
                return window["num"]
        return 0


_core = None
_core_failed = False


def core():
    global _core, _core_failed
    if _core_failed:
        raise YaaGLError("graphics_unavailable", tr("当前环境无法调用 macOS 图形接口（CoreGraphics）"))
    if _core is None:
        try:
            _core = _CoreGraphics()
        except OSError as error:
            _core_failed = True
            raise YaaGLError("graphics_unavailable", tr(
                "加载 macOS 图形接口失败：{error}").format(error=error)) from error
    return _core


# --------------------------------------------------------------------------- #
# 应用激活（libobjc 调 NSRunningApplication，不要求辅助功能权限）
# --------------------------------------------------------------------------- #

class _ObjCRuntime:
    def __init__(self):
        self.objc = ctypes.CDLL(ctypes.util.find_library("objc"))
        # NSRunningApplication 属于 AppKit，未加载时 objc_getClass 返回空。
        ctypes.CDLL(ctypes.util.find_library("AppKit"))
        vp = self._VP = ctypes.c_void_p
        self.objc.objc_getClass.restype = vp
        self.objc.objc_getClass.argtypes = [ctypes.c_char_p]
        self.objc.sel_registerName.restype = vp
        self.objc.sel_registerName.argtypes = [ctypes.c_char_p]
        # CFUNCTYPE 只接受整数地址；直接把 CFuncPtr 传进去会得到错误指针导致段错误。
        self._msg = ctypes.cast(self.objc.objc_msgSend, vp).value

    def activate(self, pid):
        vp = self._VP
        cls = self.objc.objc_getClass(b"NSRunningApplication")
        if not cls:
            return False
        selector = self.objc.sel_registerName(b"runningApplicationWithProcessIdentifier:")
        application = ctypes.CFUNCTYPE(vp, vp, vp, ctypes.c_int)(self._msg)(
            cls, selector, int(pid))
        if not application:
            return False
        # NSApplicationActivateAllWindows | NSApplicationActivateIgnoringOtherApps
        selector = self.objc.sel_registerName(b"activateWithOptions:")
        activate = ctypes.CFUNCTYPE(ctypes.c_bool, vp, vp, ctypes.c_ulong)(self._msg)
        for _ in range(3):
            if activate(application, selector, 3):
                return True
            time.sleep(0.15)
        return False


_objc = None


def activate_app(pid):
    global _objc
    if not pid:
        return False
    try:
        if _objc is None:
            _objc = _ObjCRuntime()
        return _objc.activate(pid)
    except OSError:
        return False


class _AccessibilityRuntime:
    """通过 AXUIElement 把指定窗口抬到最前。

    Wine 进程不是常规 .app，NSRunningApplication.activateWithOptions 会返回 True 但窗口不动，
    只能靠辅助功能权限下的 AXRaise + AXFrontmost（与键鼠注入需要的权限相同）。
    """

    _UTF8 = 0x08000100
    _VP = ctypes.c_void_p

    def __init__(self):
        vp = self._VP
        self.lib = ctypes.CDLL(ctypes.util.find_library("ApplicationServices"))
        self.cf = ctypes.CDLL(ctypes.util.find_library("CoreFoundation"))
        self.lib.AXIsProcessTrusted.restype = ctypes.c_bool
        self.lib.AXUIElementCreateApplication.restype = vp
        self.lib.AXUIElementCreateApplication.argtypes = [ctypes.c_int]
        self.lib.AXUIElementCopyAttributeValue.restype = ctypes.c_int32
        self.lib.AXUIElementCopyAttributeValue.argtypes = [vp, vp, ctypes.POINTER(vp)]
        self.lib.AXUIElementSetAttributeValue.restype = ctypes.c_int32
        self.lib.AXUIElementSetAttributeValue.argtypes = [vp, vp, vp]
        self.lib.AXUIElementPerformAction.restype = ctypes.c_int32
        self.lib.AXUIElementPerformAction.argtypes = [vp, vp]
        self._get_window = getattr(self.lib, "_AXUIElementGetWindow", None)
        if self._get_window is not None:
            self._get_window.restype = ctypes.c_int32
            self._get_window.argtypes = [vp, ctypes.POINTER(ctypes.c_uint32)]
        self.cf.CFArrayGetCount.restype = ctypes.c_long
        self.cf.CFArrayGetCount.argtypes = [vp]
        self.cf.CFArrayGetValueAtIndex.restype = vp
        self.cf.CFArrayGetValueAtIndex.argtypes = [vp, ctypes.c_long]
        self.cf.CFRelease.argtypes = [vp]
        self.cf.CFStringCreateWithCString.restype = vp
        self.cf.CFStringCreateWithCString.argtypes = [vp, ctypes.c_char_p, ctypes.c_uint32]
        self._true = ctypes.c_void_p.in_dll(self.cf, "kCFBooleanTrue").value
        self._windows_attr = self._string("AXWindows")
        self._frontmost_attr = self._string("AXFrontmost")
        self._raise_action = self._string("AXRaise")

    def _string(self, text):
        return self.cf.CFStringCreateWithCString(None, text.encode("utf-8"), self._UTF8)

    def raise_window(self, pid, window_id):
        app = self.lib.AXUIElementCreateApplication(int(pid))
        if not app:
            return False
        try:
            windows = self._VP()
            if self.lib.AXUIElementCopyAttributeValue(app, self._windows_attr, ctypes.byref(windows)) != 0:
                return False
            if not windows.value:
                return False
            try:
                target = None
                fallback = None
                for index in range(self.cf.CFArrayGetCount(windows)):
                    element = self.cf.CFArrayGetValueAtIndex(windows, index)
                    if fallback is None:
                        fallback = element
                    if self._get_window is None:
                        continue
                    number = ctypes.c_uint32(0)
                    if self._get_window(element, ctypes.byref(number)) == 0 and number.value == int(window_id):
                        target = element
                        break
                if target is None:
                    target = fallback
                if target is None:
                    return False
                self.lib.AXUIElementPerformAction(target, self._raise_action)
                self.lib.AXUIElementSetAttributeValue(app, self._frontmost_attr, self._true)
                return True
            finally:
                self.cf.CFRelease(windows)
        finally:
            self.cf.CFRelease(app)


_a11y = None
_a11y_failed = False


def _accessibility():
    global _a11y, _a11y_failed
    if _a11y_failed:
        return None
    if _a11y is None:
        try:
            _a11y = _AccessibilityRuntime()
        except (OSError, AttributeError, ValueError):
            _a11y_failed = True
            return None
    return _a11y


def _window_is_front(window):
    try:
        graphics = core()
        return graphics.frontmost_number(graphics.onscreen_windows()) == window.number
    except YaaGLError:
        return False


def focus_game_window(window, *, verify_timeout=0.8):
    """把 YaaGL 游戏窗口抬到最前并确认生效。没有辅助功能权限时返回 False。"""
    if window is None:
        return False
    if _window_is_front(window):
        return True
    raised = False
    if accessibility_allowed():
        runtime = _accessibility()
        if runtime is not None:
            try:
                raised = runtime.raise_window(window.pid, window.number)
            except (OSError, AttributeError, ValueError):
                raised = False
    if not raised:
        try:
            activate_app(window.pid)
        except OSError:
            pass
    deadline = time.monotonic() + max(0.0, float(verify_timeout))
    while True:
        if _window_is_front(window):
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.08)


# --------------------------------------------------------------------------- #
# 进程与启动
# --------------------------------------------------------------------------- #

def find_game_pids():
    """查找 YaaGL 里正在运行的星铁进程。

    YaaGL 的 Wine 进程名统一是 "wine"、exe 是 wine 二进制，StarRail.exe 只出现在命令行里
    （如 Z:\\...\\Star_Rail\\StarRail.exe）；旧版 wine64-preloader / StarRail.exe 进程名也继续兼容。
    """
    import psutil

    pids = []
    for process in psutil.process_iter(["pid", "name", "exe", "cmdline"]):
        try:
            info = process.info
            name = (info.get("name") or "").lower()
            exe = (info.get("exe") or "").lower()
            cmdline = " ".join(info.get("cmdline") or []).lower()
        except (psutil.Error, OSError):
            continue
        if (any(hint in name for hint in GAME_PROCESS_HINTS)
                or "starrail.exe" in exe or "starrail.exe" in cmdline):
            pids.append(info.get("pid") or process.pid)
    return pids


# --------------------------------------------------------------------------- #
# 系统权限（屏幕录制 / 辅助功能）
# --------------------------------------------------------------------------- #

_services = None
_services_failed = False


def _application_services():
    """ApplicationServices 提供 AXIsProcessTrusted，用于判断辅助功能权限。"""
    global _services, _services_failed
    if _services_failed:
        return None
    if _services is None:
        try:
            library = ctypes.CDLL(ctypes.util.find_library("ApplicationServices"))
            library.AXIsProcessTrusted.restype = ctypes.c_bool
        except (OSError, AttributeError):
            _services_failed = True
            return None
        _services = library
    return _services


def screen_recording_allowed():
    """True/False 表示屏幕录制权限，None 表示系统太旧无法预检。缺权限时截图是全黑。"""
    try:
        return core().preflight_screen_capture()
    except YaaGLError:
        return None


def accessibility_allowed():
    """没有辅助功能权限时 CGEventPost 的键鼠事件会被系统丢弃，游戏收不到任何操作。"""
    services = _application_services()
    return bool(services.AXIsProcessTrusted()) if services is not None else None


def launcher_running():
    import psutil

    for process in psutil.process_iter(["name"]):
        try:
            if "yaagl" in (process.info.get("name") or "").lower():
                return True
        except (psutil.Error, OSError):
            continue
    return False


def launcher_app_path(app_path=None):
    """返回已安装的 YaaGL.app 路径，没找到返回空字符串。

    留空时按 yaagl 前缀扫默认安装位置，兼容 "YaaGL.app" 与 "Yaagl HSR.app" 这类名字。
    """
    if app_path:
        return app_path if os.path.isdir(app_path) else ""
    for directory in LAUNCHER_APP_DIRS:
        try:
            names = sorted(os.listdir(directory), key=str.lower)
        except OSError:
            continue
        for name in names:
            lowered = name.lower()
            if lowered.startswith("yaagl") and lowered.endswith(".app"):
                return os.path.join(directory, name)
    return ""


def launch_yaagl(app_path=None):
    """启动 YaaGL。没填路径时先找默认安装位置，再退回按应用名 `open -a YAAGL`。"""
    target = app_path or launcher_app_path() or LAUNCHER_APP_NAME
    command = ["open", target] if target.endswith(".app") else ["open", "-a", target]
    try:
        result = subprocess.run(command, capture_output=True, text=True,
                                encoding="utf-8", errors="replace", timeout=15)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise YaaGLError("launch_failed", tr("启动 YaaGL 失败：{error}").format(error=error)) from error
    if result.returncode != 0:
        raise YaaGLError("launcher_not_found", tr(
            "未找到 YaaGL（{target}）。请先安装 YaaGL，或在设置中填写它的 App 路径"
        ).format(target=target))


def terminate_process_tree(pid, *, timeout=10):
    """结束游戏进程及其子进程（wine 会带出多个进程）。"""
    import psutil

    try:
        parent = psutil.Process(pid)
    except psutil.NoSuchProcess:
        return True
    except psutil.AccessDenied as error:
        raise YaaGLError("terminate_denied", tr("结束游戏进程失败，权限不足：{error}").format(error=error)) from error
    targets = parent.children(recursive=True) + [parent]
    for process in targets:
        try:
            process.terminate()
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    gone, alive = psutil.wait_procs(targets, timeout=timeout)
    for process in alive:
        try:
            process.kill()
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass
    return True


# --------------------------------------------------------------------------- #
# 游戏窗口定位
# --------------------------------------------------------------------------- #

@dataclass(frozen=True)
class GameWindow:
    number: int
    pid: int
    owner: str
    title: str
    x: float
    y: float
    width: float
    height: float

    @property
    def bounds(self):
        return (self.x, self.y, self.width, self.height)


def _matches_window(window, game_pids):
    if window["layer"] != 0:
        return False
    if window["pid"] in game_pids:
        return True
    title = window["title"]
    owner = window["owner"].lower()
    return any(hint in title for hint in TITLE_HINTS) or owner in ("wine64-preloader", "starrail.exe")


def find_game_window():
    """定位 YaaGL 的星铁窗口。找不到返回 None。优先选面积最大的候选窗口。"""
    graphics = core()
    game_pids = set(find_game_pids())
    candidates = [window for window in graphics.onscreen_windows() if _matches_window(window, game_pids)]
    if not candidates:
        return None
    candidates.sort(key=lambda window: window["bounds"][2] * window["bounds"][3], reverse=True)
    window = candidates[0]
    x, y, width, height = window["bounds"]
    return GameWindow(window["num"], window["pid"], window["owner"], window["title"], x, y, width, height)
