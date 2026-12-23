"""YaaGL 后端输入：YaaGL 运行的是 PC 版客户端，键鼠语义与 Windows 本地端一致，
因此复用 LocalInput 的 pyautogui 实现（macOS 底层同样是 CGEvent），
只补充 macOS 缺失的相对视角移动（按光标位置换算）与按住键释放。"""
import ctypes
import ctypes.util
import time

from module.automation.local_input import LocalInput
from utils.pause import pause_ctl


MOVED_EVENT = 5


class _QuartzMouse:
    """ctypes 版相对鼠标。新版 macOS 不再导出 CGEventSetIntegerValue（pyobjc 同样不可见），
    改为读取当前光标真实位置后投递「位置+增量」的移动事件；Wine 会把绝对位移换算成
    视角增量，且每次以真实光标为准，不受游戏拉回光标影响。"""

    def __init__(self):
        self.cg = ctypes.CDLL(ctypes.util.find_library("CoreGraphics"))
        vp = ctypes.c_void_p
        self.cg.CGEventCreate.restype = vp
        self.cg.CGEventCreate.argtypes = [vp]
        self.cg.CGEventGetLocation.restype = _CGPointish
        self.cg.CGEventGetLocation.argtypes = [vp]
        self.cg.CGEventCreateMouseEvent.restype = vp
        self.cg.CGEventCreateMouseEvent.argtypes = [vp, ctypes.c_uint32, _CGPointish, ctypes.c_uint32]
        self.cg.CGEventPost.argtypes = [ctypes.c_uint32, vp]
        self.cg.CFRelease.argtypes = [vp]

    def _cursor(self):
        event = self.cg.CGEventCreate(None)
        if not event:
            return _CGPointish(0.0, 0.0)
        try:
            return self.cg.CGEventGetLocation(event)
        finally:
            self.cg.CFRelease(event)

    def move_relative(self, dx, dy):
        point = self._cursor()
        target = _CGPointish(point.x + dx, point.y + dy)
        event = self.cg.CGEventCreateMouseEvent(None, MOVED_EVENT, target, 0)
        if not event:
            return False
        try:
            self.cg.CGEventPost(0, event)  # kCGHIDEventTap
        finally:
            self.cg.CFRelease(event)
        return True


class _CGPointish(ctypes.Structure):
    _fields_ = [("x", ctypes.c_double), ("y", ctypes.c_double)]


class YaaglInput(LocalInput):
    """PC 键鼠逻辑 + macOS 相对鼠标。按住键与按住鼠标键记录在案，release_all 统一释放。"""

    is_background = False

    def __init__(self, logger):
        super().__init__(logger)
        self._held_keys = set()
        self._button_down = False
        self._quartz = None
        self._quartz_failed = False

    def _get_quartz(self):
        if self._quartz_failed:
            return None
        if self._quartz is None:
            try:
                self._quartz = _QuartzMouse()
            except OSError:
                self._quartz_failed = True
                return None
        return self._quartz

    def mouse_move_relative(self, dx, dy=0):
        quartz = self._get_quartz()
        if quartz is None:
            # 没有相对输入能力时退回绝对拖动语义，由调用方决定坐标。
            raise NotImplementedError("CoreGraphics 不可用，无法相对移动鼠标")
        pause_ctl.check_stop()
        return quartz.move_relative(dx, dy)

    def press_key_down(self, key):
        super().press_key_down(key)
        self._held_keys.add(key)

    def press_key_up(self, key):
        super().press_key_up(key)
        self._held_keys.discard(key)

    def press_key(self, key, wait_time=0.2):
        try:
            return super().press_key(key, wait_time)
        finally:
            self._held_keys.discard(key)

    def mouse_down(self, x, y):
        result = super().mouse_down(x, y)
        self._button_down = True
        return result

    def mouse_up(self):
        self._button_down = False
        return super().mouse_up()

    def release_all(self):
        if self._held_keys:
            keys, self._held_keys = self._held_keys, set()
            for key in keys:
                try:
                    import pyautogui
                    pyautogui.keyUp(key)
                except Exception as error:
                    self.logger.error(f"释放按键 {key} 失败：{error}")
        if self._button_down:
            self._button_down = False
            try:
                import pyautogui
                pyautogui.mouseUp()
            except Exception as error:
                self.logger.error(f"释放鼠标按键失败：{error}")
        time.sleep(0.02)
