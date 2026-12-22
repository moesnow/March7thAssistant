"""安卓系统 WebView 云游戏 PC 键鼠输入后端（经 Chaquopy 调用 Kotlin WebCloudHost）。"""

from __future__ import annotations

import json
import math
import time

from module.automation.input_base import InputBase, begin_input_dispatch, input_deadline_reached
from module.game.cloud_errors import WebCloudError
from utils.pause import RunStopRequested, pause_ctl


LOGICAL_WIDTH = 1920.0
LOGICAL_HEIGHT = 1080.0
MAX_RELATIVE_STEP = 2000.0
MIN_TAP_HOLD_MS = 30
MAX_TAP_HOLD_MS = 2000
NATIVE_HOLD_REFRESH_SECONDS = 3.5

FATAL_INPUT_ERROR_CODES = frozenset({
    "webview_render_gone",
    "webview_disconnected",
    "webview_bridge_mismatch",
    "webview_page_not_ready",
    "webview_input_unresponsive",
})

MAX_CONSECUTIVE_DISPATCH_FAILURES = 3
NON_FATAL_DISPATCH_CODES = frozenset({
    "invalid_argument",
    "cursor_not_locked",
    "game_menu_open",
})


class AndroidWebCloudInput(InputBase):
    """通过 Kotlin WebCloudHost 向官方云游戏网页派发 PC 键鼠与相对视角输入。"""

    reports_dispatch = True

    KEY_ALIAS_MAP = {
        "escape": "esc",
        "return": "enter",
        "control": "ctrl",
        "option": "alt",
        "left shift": "shiftleft",
        "right shift": "shiftright",
        "lshift": "shiftleft",
        "rshift": "shiftright",
        "left ctrl": "controlleft",
        "right ctrl": "controlright",
        "left control": "controlleft",
        "right control": "controlright",
        "ctrlleft": "controlleft",
        "ctrlright": "controlright",
        "lctrl": "controlleft",
        "rctrl": "controlright",
        "left alt": "altleft",
        "right alt": "altright",
        "lalt": "altleft",
        "ralt": "altright",
        "up": "arrowup",
        "down": "arrowdown",
        "left": "arrowleft",
        "right": "arrowright",
        " ": "space",
    }

    _WRITABLE_PUNCTUATION = frozenset({"`", "-", "=", "[", "]", ",", ".", "/", " "})

    def __init__(self, controller, logger=None):
        self._controller = controller
        self.logger = logger if logger is not None else getattr(controller, "logger", None)
        self.last_x = LOGICAL_WIDTH / 2.0
        self.last_y = LOGICAL_HEIGHT / 2.0
        self._consecutive_dispatch_failures = 0
        pause_ctl.register_input(self)

    def _log_debug(self, message: str) -> None:
        if self.logger is not None:
            self.logger.debug(message)

    def _log_warning(self, message: str) -> None:
        if self.logger is not None:
            self.logger.warning(message)

    def _log_error(self, message: str) -> None:
        if self.logger is not None:
            self.logger.error(message)

    def _web_host(self):
        return getattr(self._controller, "web_host", None)

    def _is_cancelled(self) -> bool:
        if pause_ctl.stop_requested:
            return True
        checker = getattr(self._controller, "is_cancelled", None)
        if callable(checker):
            try:
                return bool(checker())
            except Exception:
                return False
        bridge = getattr(self._controller, "bridge", None)
        if bridge is not None and callable(getattr(bridge, "isCancelled", None)):
            try:
                return bool(bridge.isCancelled())
            except Exception:
                return False
        return False

    def _check_stop(self) -> None:
        pause_ctl.check_stop()
        if self._is_cancelled():
            raise RunStopRequested()

    def _begin_dispatch(self) -> bool:
        self._check_stop()
        if self._web_host() is None:
            return False
        return begin_input_dispatch(time.monotonic())

    @staticmethod
    def _clamp_point(x, y) -> tuple[float, float]:
        fx = float(x)
        fy = float(y)
        if not math.isfinite(fx) or not math.isfinite(fy):
            raise ValueError(f"无效的鼠标坐标：({x!r}, {y!r})")
        fx = max(0.0, min(LOGICAL_WIDTH, fx))
        fy = max(0.0, min(LOGICAL_HEIGHT, fy))
        return fx, fy

    def _normalize_key(self, key) -> str:
        raw = str("" if key is None else key)
        if raw == " ":
            return "space"
        normalized = raw.strip().lower()
        return self.KEY_ALIAS_MAP.get(normalized, normalized)

    def _sleep_stop_aware(self, seconds: float) -> None:
        remaining = max(0.0, float(seconds))
        deadline = time.monotonic() + remaining
        while True:
            self._check_stop()
            left = deadline - time.monotonic()
            if left <= 0:
                return
            time.sleep(min(0.05, left))

    def _record_dispatch_failure(self, *, code: str, message: str, action_desc: str, secret: bool) -> bool:
        if secret:
            self._log_warning(f"私密输入操作失败（{code or 'unknown'}）")
        else:
            self._log_warning(f"{action_desc}失败（{code or 'unknown'}）：{message}")
        if code in NON_FATAL_DISPATCH_CODES:
            return False
        self._consecutive_dispatch_failures += 1
        if self._consecutive_dispatch_failures >= MAX_CONSECUTIVE_DISPATCH_FAILURES:
            count = self._consecutive_dispatch_failures
            self._consecutive_dispatch_failures = 0
            raise WebCloudError(
                "webview_input_unresponsive",
                f"连续 {count} 次网页输入未收到成功回执",
                detail=code or "dispatch_failed",
            )
        return False

    def _parse_host_response(self, raw, *, action_desc: str, secret: bool = False) -> bool:
        if isinstance(raw, dict):
            data = raw
        elif isinstance(raw, (str, bytes)):
            try:
                data = json.loads(raw)
            except Exception as exc:
                self._log_error(f"{action_desc}解析宿主响应失败：{exc}")
                return self._record_dispatch_failure(
                    code="invalid_json",
                    message=str(exc),
                    action_desc=action_desc,
                    secret=secret,
                )
        else:
            self._log_error(f"{action_desc}收到未知宿主响应类型：{type(raw).__name__}")
            return self._record_dispatch_failure(
                code="invalid_response_type",
                message=type(raw).__name__,
                action_desc=action_desc,
                secret=secret,
            )

        if not isinstance(data, dict):
            self._log_error(f"{action_desc}收到非对象宿主响应")
            return self._record_dispatch_failure(
                code="non_object_response",
                message="non-object response",
                action_desc=action_desc,
                secret=secret,
            )

        if data.get("ok") is True:
            self._consecutive_dispatch_failures = 0
            return True

        code = str(data.get("code") or data.get("errorCode") or "")
        message = str(data.get("message") or data.get("error") or f"{action_desc}失败")
        detail = data.get("detail")

        if code == "webview_call_cancelled":
            if self._is_cancelled():
                raise RunStopRequested()
            self._log_debug(f"{action_desc}被宿主取消（暂停或页面切换）")
            return False

        if code in FATAL_INPUT_ERROR_CODES:
            raise WebCloudError(code, message, detail=detail)

        return self._record_dispatch_failure(
            code=code,
            message=message,
            action_desc=action_desc,
            secret=secret,
        )

    # ---------------- Mouse ----------------

    def mouse_move(self, x, y):
        """移动界面指针至逻辑 1920x1080 坐标。"""
        self._check_stop()
        host = self._web_host()
        if host is None:
            return False
        fx, fy = self._clamp_point(x, y)
        self.last_x, self.last_y = fx, fy
        raw = host.sendMouse("move", fx, fy, fx, fy, 0, 0.0, "dom", 3000)
        ok = self._parse_host_response(raw, action_desc=f"鼠标移动 ({fx:.0f}, {fy:.0f})")
        if ok:
            self._log_debug(f"鼠标移动 ({fx:.0f}, {fy:.0f})")
        return ok

    def mouse_park(self, x, y):
        return self.mouse_move(x, y)

    def mouse_down(self, x, y):
        if not self._begin_dispatch():
            return False
        host = self._web_host()
        if host is None:
            return False
        fx, fy = self._clamp_point(x, y)
        self.last_x, self.last_y = fx, fy
        raw = host.sendMouse("down", fx, fy, fx, fy, 0, 0.0, "dom", 3000)
        ok = self._parse_host_response(raw, action_desc=f"鼠标按下 ({fx:.0f}, {fy:.0f})")
        if ok:
            self._log_debug(f"鼠标按下 ({fx:.0f}, {fy:.0f})")
        return ok

    def mouse_up(self):
        host = self._web_host()
        if host is None:
            return False
        raw = host.sendMouse("up", self.last_x, self.last_y, self.last_x, self.last_y, 0, 0.0, "dom", 3000)
        ok = self._parse_host_response(raw, action_desc=f"鼠标释放 ({self.last_x:.0f}, {self.last_y:.0f})")
        if ok:
            self._log_debug(f"鼠标释放 ({self.last_x:.0f}, {self.last_y:.0f})")
        return ok

    def mouse_click(self, x, y):
        if not self._begin_dispatch():
            return False
        host = self._web_host()
        if host is None:
            return False
        fx, fy = self._clamp_point(x, y)
        self.last_x, self.last_y = fx, fy
        raw = host.sendMouse("click", fx, fy, fx, fy, 0, 0.0, "dom", 3000)
        ok = self._parse_host_response(raw, action_desc=f"鼠标点击 ({fx:.0f}, {fy:.0f})")
        if ok:
            self._log_debug(f"鼠标点击 ({fx:.0f}, {fy:.0f})")
        return ok

    def press_mouse(self, wait_time=0.2):
        wait_s = max(0.0, float(wait_time or 0.0))
        if not self.mouse_down(self.last_x, self.last_y):
            return False
        try:
            if wait_s > 0:
                self._sleep_stop_aware(wait_s)
        finally:
            self.mouse_up()
        return True

    def mouse_scroll(self, count, direction=-1, pause=True):
        """滚轮滚动：direction=-1 向下滚（deltaY > 0），direction=1 向上滚（deltaY < 0）。"""
        steps = int(count)
        if steps <= 0 or direction == 0:
            return True
        host = self._web_host()
        if host is None:
            return False
        delta_y = -10.0 * (1.0 if direction > 0 else -1.0)
        for _ in range(steps):
            if not self._begin_dispatch():
                return False
            raw = host.sendMouse("wheel", self.last_x, self.last_y, self.last_x, self.last_y, 0, delta_y, "dom", 3000)
            if not self._parse_host_response(raw, action_desc="鼠标滚轮"):
                return False
        self._log_debug(f"滚轮滚动 count={steps} direction={direction}")
        return True

    def mouse_drag(self, start_x, start_y, end_x, end_y, duration=0.5, end_pause=0.0, repeats=1):
        """按住左键从起点拖动到终点；end_pause > 0 时松手前停顿以抑制惯性。"""
        duration_s = max(0.0, float(duration or 0.0))
        end_pause_s = max(0.0, float(end_pause or 0.0))
        repeat_count = int(repeats)
        if not math.isfinite(duration_s) or not math.isfinite(end_pause_s) or repeat_count < 1:
            raise ValueError("无效的拖动参数")
        sx, sy = self._clamp_point(start_x, start_y)
        ex, ey = self._clamp_point(end_x, end_y)
        host = self._web_host()
        if host is None:
            return False

        for index in range(repeat_count):
            if not self._begin_dispatch():
                return False
            hold_end = end_pause_s if index == repeat_count - 1 else 0.0
            if hold_end <= 0.0 and duration_s <= 2.0:
                duration_ms = max(100, min(2000, int(round(duration_s * 1000))))
                timeout_ms = duration_ms + 3000
                raw = host.sendMouse("drag", sx, sy, ex, ey, duration_ms, 0.0, "dom", timeout_ms)
                self.last_x, self.last_y = ex, ey
                if not self._parse_host_response(raw, action_desc="鼠标拖动"):
                    return False
            else:
                if not self.mouse_down(sx, sy):
                    return False
                try:
                    steps = max(4, min(30, int(round(duration_s / 0.05)))) if duration_s > 0 else 4
                    step_delay = duration_s / steps if duration_s > 0 else 0.0
                    for step in range(1, steps + 1):
                        if step_delay > 0:
                            self._sleep_stop_aware(step_delay)
                        else:
                            self._check_stop()
                        progress = step / steps
                        cx = sx + (ex - sx) * progress
                        cy = sy + (ey - sy) * progress
                        if not self.mouse_move(cx, cy):
                            return False
                    if hold_end > 0:
                        self._sleep_stop_aware(hold_end)
                finally:
                    self.mouse_up()
            self._check_stop()
        return True

    def drag(self, start_x, start_y, end_x, end_y, duration=0.5, end_pause=0.0, repeats=1):
        """mouse_drag 的兼容别名。"""
        return self.mouse_drag(start_x, start_y, end_x, end_y, duration=duration, end_pause=end_pause, repeats=repeats)

    def mouse_move_relative(self, dx, dy=0):
        """向云游戏发送视角相对位移，超出单次 2000 像素限制时自动分片发送。"""
        fdx = float(dx)
        fdy = float(dy)
        if not math.isfinite(fdx) or not math.isfinite(fdy):
            raise ValueError("相对鼠标位移必须为有限数值")
        self._check_stop()
        host = self._web_host()
        if host is None or input_deadline_reached(time.monotonic()):
            return False

        max_axis = max(abs(fdx), abs(fdy))
        chunks = max(1, int(math.ceil(max_axis / MAX_RELATIVE_STEP))) if max_axis > MAX_RELATIVE_STEP else 1
        step_x = fdx / chunks
        step_y = fdy / chunks
        for _ in range(chunks):
            if not self._begin_dispatch():
                return False
            raw = host.sendRelativeMove(step_x, step_y, 3000)
            if not self._parse_host_response(raw, action_desc="相对视角移动"):
                return False
        self._log_debug(f"相对视角移动 dx={fdx:.1f}, dy={fdy:.1f}")
        return True

    # ---------------- Keyboard ----------------

    def _send_key_tap_or_hold(self, key, wait_time: float, *, secret: bool = False) -> bool:
        norm = self._normalize_key(key)
        if not norm:
            self._log_error("未知按键" if secret else f"未知按键：{key}")
            return False
        if not self._begin_dispatch():
            return False
        host = self._web_host()
        if host is None:
            return False

        wait_s = max(0.0, float(wait_time or 0.0))
        desc = "按键" if secret else f"按键 {norm}"
        if wait_s <= MAX_TAP_HOLD_MS / 1000.0:
            hold_ms = max(MIN_TAP_HOLD_MS, min(MAX_TAP_HOLD_MS, int(round(wait_s * 1000))))
            timeout_ms = hold_ms + 3000
            raw = host.sendKey(norm, "tap", hold_ms, "native", timeout_ms)
            ok = self._parse_host_response(raw, action_desc=desc, secret=secret)
            if ok:
                self._log_debug(f"按键按下，持续 {wait_s}s" if secret else f"按键按下：{norm}, 持续 {wait_s}s")
            return ok

        # 超过 2 秒的长按（如饰品提取按住 w 跑图 3 秒）走 down + 周期续期 + up，避免被 tap 2000ms 上限截断。
        raw_down = host.sendKey(norm, "down", 0, "native", 3000)
        if not self._parse_host_response(raw_down, action_desc=desc, secret=secret):
            return False
        try:
            deadline = time.monotonic() + wait_s
            next_refresh = time.monotonic() + NATIVE_HOLD_REFRESH_SECONDS
            while True:
                self._check_stop()
                now = time.monotonic()
                left = deadline - now
                if left <= 0:
                    break
                if now >= next_refresh:
                    raw_refresh = host.sendKey(norm, "down", 0, "native", 3000)
                    if not self._parse_host_response(raw_refresh, action_desc=desc, secret=secret):
                        return False
                    next_refresh = time.monotonic() + NATIVE_HOLD_REFRESH_SECONDS
                time.sleep(min(0.1, left))
        finally:
            try:
                host.sendKey(norm, "up", 0, "native", 3000)
            except Exception as exc:
                self._log_warning(f"长按结束释放按键失败：{exc}" if not secret else "长按结束释放按键失败")
        self._log_debug(f"按键长按结束，持续 {wait_s}s" if secret else f"按键长按：{norm}, 持续 {wait_s}s")
        return True

    def press_key(self, key, wait_time=0.2):
        return self._send_key_tap_or_hold(key, wait_time, secret=False)

    def press_key_for_a_while(self, key, during=0.2):
        """press_key 的兼容别名。"""
        return self.press_key(key, wait_time=during)

    def press_key_down(self, key):
        norm = self._normalize_key(key)
        if not norm:
            self._log_error(f"未知按键：{key}")
            return False
        if not self._begin_dispatch():
            return False
        host = self._web_host()
        if host is None:
            return False
        raw = host.sendKey(norm, "down", 0, "native", 3000)
        ok = self._parse_host_response(raw, action_desc=f"按键按下 {norm}")
        if ok:
            self._log_debug(f"按键按下：{norm}")
        return ok

    def press_key_up(self, key):
        norm = self._normalize_key(key)
        if not norm:
            self._log_error(f"未知按键：{key}")
            return False
        host = self._web_host()
        if host is None:
            return False
        raw = host.sendKey(norm, "up", 0, "native", 3000)
        ok = self._parse_host_response(raw, action_desc=f"按键释放 {norm}")
        if ok:
            self._log_debug(f"按键释放：{norm}")
        return ok

    def secretly_press_key(self, key, wait_time=0.2):
        return self._send_key_tap_or_hold(key, wait_time, secret=True)

    def secretly_write(self, text, interval=0.1):
        self._check_stop()
        host = self._web_host()
        if host is None or input_deadline_reached(time.monotonic()):
            return False
        interval_s = max(0.0, float(interval or 0.0))
        for ch in str(text):
            self._check_stop()
            lower = ch.lower()
            need_shift = "A" <= ch <= "Z"
            if ("a" <= lower <= "z") or ("0" <= ch <= "9") or ch in self._WRITABLE_PUNCTUATION:
                key_name = "space" if ch == " " else lower
                if not self._begin_dispatch():
                    return False
                shift_held = False
                try:
                    if need_shift:
                        raw_shift = host.sendKey("shiftleft", "down", 0, "native", 3000)
                        if not self._parse_host_response(raw_shift, action_desc="私密输入", secret=True):
                            return False
                        shift_held = True
                    raw = host.sendKey(key_name, "tap", 50, "native", 3050)
                    if not self._parse_host_response(raw, action_desc="私密输入", secret=True):
                        return False
                finally:
                    if shift_held:
                        try:
                            host.sendKey("shiftleft", "up", 0, "native", 3000)
                        except Exception:
                            pass
            else:
                self._log_error("网页云游戏不支持自动输入此字符，已停止填写")
                return False
            if interval_s > 0:
                self._sleep_stop_aware(interval_s)
        self._log_debug("键盘输入 ***")
        return True

    # ---------------- Lifecycle ----------------

    def release_all(self):
        host = self._web_host()
        if host is None:
            return
        try:
            raw = host.releaseAllInputs()
            if isinstance(raw, str):
                data = json.loads(raw)
                if isinstance(data, dict) and data.get("ok") is False:
                    self._log_warning(f"释放网页云游戏输入未确认：{data.get('message') or data.get('code')}")
        except Exception as exc:
            self._log_warning(f"释放网页云游戏输入异常：{exc}")

    def close(self):
        try:
            self.release_all()
        finally:
            pause_ctl.unregister_input(self)
