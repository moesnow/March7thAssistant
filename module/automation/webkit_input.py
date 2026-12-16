"""macOS WKWebView 云游戏输入适配层（实现 InputBase 契约）。"""

from __future__ import annotations

import json
import math
import time
from typing import Any

from module.automation.input_base import (
    InputBase,
    begin_input_dispatch,
    input_deadline_reached,
)
from utils.pause import RunStopRequested, pause_ctl


class WebKitCloudInput(InputBase):
    """通过本地 macOS WKWebView 宿主桥接派发鼠标、键盘与 3D 相对视角移动。"""

    reports_dispatch = True
    handles_pause = False
    is_background = False

    KEY_ALIAS_MAP = {
        "escape": "esc",
        "return": "enter",
        "control": "ctrl",
        "option": "alt",
        "win": "windows",
        "command": "windows",
        "left shift": "shiftleft",
        "right shift": "shiftright",
        "left ctrl": "ctrlleft",
        "right ctrl": "ctrlright",
        "left control": "ctrlleft",
        "right control": "ctrlright",
        "left alt": "altleft",
        "right alt": "altright",
        "left win": "windowsleft",
        "right win": "windowsright",
        "left windows": "windowsleft",
        "right windows": "windowsright",
        "up": "arrowup",
        "down": "arrowdown",
        "left": "arrowleft",
        "right": "arrowright",
        " ": "space",
    }

    SUPPORTED_SPECIAL_KEYS = frozenset({
        "esc", "enter", "space", "tab", "backspace", "delete",
        "shift", "shiftleft", "shiftright",
        "ctrl", "ctrlleft", "ctrlright",
        "alt", "altleft", "altright",
        "windows", "windowsleft", "windowsright",
        "arrowup", "arrowdown", "arrowleft", "arrowright",
        *(f"f{i}" for i in range(1, 13)),
        "-", "=", "[", "]", "\\", ";", "'", ",", ".", "/", "`",
    })

    SHIFTED_CHAR_MAP = {
        "!": "1", "@": "2", "#": "3", "$": "4", "%": "5",
        "^": "6", "&": "7", "*": "8", "(": "9", ")": "0",
        "_": "-", "+": "=", "{": "[", "}": "]", "|": "\\",
        ":": ";", '"': "'", "<": ",", ">": ".", "?": "/", "~": "`",
    }

    def __init__(self, cloud_game: Any, logger: Any = None, *, key_mode: str = "dom"):
        self.cloud_game = cloud_game
        self.logger = logger
        self.key_mode = key_mode
        self.last_x = 960.0
        self.last_y = 540.0

    def _log_debug(self, msg: str) -> None:
        if self.logger is not None:
            self.logger.debug(msg)

    def _log_warning(self, msg: str) -> None:
        if self.logger is not None:
            self.logger.warning(msg)

    def _log_error(self, msg: str) -> None:
        if self.logger is not None:
            self.logger.error(msg)

    def _session(self):
        getter = getattr(self.cloud_game, "_get_active_webkit_session", None)
        if callable(getter):
            return getter()
        return getattr(self.cloud_game, "_webkit_session", None)

    def _has_session(self) -> bool:
        session = self._session()
        return bool(session is not None and session.is_connected())

    def _begin_dispatch(self) -> bool:
        pause_ctl.check_stop()
        return self._has_session() and begin_input_dispatch(time.monotonic())

    def _sleep_cancellable(self, seconds: float) -> None:
        if seconds <= 0:
            return
        deadline = time.monotonic() + seconds
        while True:
            pause_ctl.check_stop()
            rem = deadline - time.monotonic()
            if rem <= 0:
                break
            time.sleep(min(0.05, rem))

    def _normalize_key(self, key: Any) -> str | None:
        raw = str(key or "")
        if raw == " ":
            return "space"
        k = raw.strip().lower()
        k = self.KEY_ALIAS_MAP.get(k, k)
        if k in self.SUPPORTED_SPECIAL_KEYS:
            return k
        if len(k) == 1 and ("a" <= k <= "z" or "0" <= k <= "9"):
            return k
        return None

    def _call_bridge(self, method: str, payload: dict[str, Any] | None = None, *, timeout: float = 6.0, is_async: bool = True) -> dict[str, Any]:
        session = self._session()
        if session is None or not session.is_connected():
            return {"ok": False, "error": "webkit_session_not_connected"}
        args_json = json.dumps(payload or {}, ensure_ascii=False)
        if is_async:
            script = (
                f"if (!window.__m7aWebKitBridge || typeof window.__m7aWebKitBridge.{method} !== 'function') "
                f"return JSON.stringify({{ok:false,error:'bridge_missing'}});"
                f"return JSON.stringify(await window.__m7aWebKitBridge.{method}({args_json}));"
            )
            res = session.eval_async_js(script, timeout=timeout)
        else:
            script = (
                f"JSON.stringify((window.__m7aWebKitBridge && typeof window.__m7aWebKitBridge.{method} === 'function') "
                f"? window.__m7aWebKitBridge.{method}({args_json}) : {{ok:false,error:'bridge_missing'}})"
            )
            res = session.eval_js(script, timeout=timeout)
        return res if isinstance(res, dict) else {"ok": False, "error": f"invalid_response:{res!r}"}

    def release_all(self) -> None:
        session = self._session()
        if session is None or not session.is_connected():
            return
        try:
            session.eval_js(
                "JSON.stringify(window.__m7aWebKitBridge ? window.__m7aWebKitBridge.releaseAll() : {ok:false})",
                timeout=3.0,
            )
        except Exception as exc:
            self._log_debug(f"WebKit 释放输入失败：{exc}")

    def close(self) -> None:
        self.release_all()

    # ---------------- Mouse ----------------

    def mouse_move(self, x, y):
        pause_ctl.check_stop()
        fx, fy = float(x), float(y)
        self.last_x, self.last_y = fx, fy
        try:
            res = self._call_bridge("mouseAction", {"action": "move", "x": fx, "y": fy}, timeout=5.0)
            if not res.get("ok", False):
                self._log_warning(f"鼠标移动返回异常 ({fx:.1f}, {fy:.1f}): {res}")
                return False
            self._log_debug(f"鼠标移动 ({fx:.1f}, {fy:.1f})")
            return True
        except RunStopRequested:
            raise
        except Exception as exc:
            self._log_error(f"鼠标移动出错：{exc}")
            return False

    def mouse_down(self, x, y):
        if not self._begin_dispatch():
            return False
        fx, fy = float(x), float(y)
        self.last_x, self.last_y = fx, fy
        try:
            res = self._call_bridge("mouseAction", {"action": "down", "x": fx, "y": fy}, timeout=5.0)
            if not res.get("ok", False):
                self._log_error(f"鼠标按下失败 ({fx:.1f}, {fy:.1f}): {res}")
                self.mouse_up()
                return False
            self._log_debug(f"鼠标按下 ({fx:.1f}, {fy:.1f})")
            return True
        except RunStopRequested:
            self.release_all()
            raise
        except Exception as exc:
            self._log_error(f"鼠标按下出错：{exc}")
            self.mouse_up()
            return False

    def mouse_up(self):
        try:
            res = self._call_bridge("mouseAction", {"action": "up", "x": self.last_x, "y": self.last_y}, timeout=5.0)
            self._log_debug(f"鼠标释放 ({self.last_x:.1f}, {self.last_y:.1f})")
            return bool(res.get("ok", False))
        except Exception as exc:
            self._log_error(f"鼠标释放出错：{exc}")
            return False

    def mouse_click(self, x, y):
        if not self._begin_dispatch():
            return False
        fx, fy = float(x), float(y)
        self.last_x, self.last_y = fx, fy
        try:
            res = self._call_bridge(
                "mouseAction",
                {"action": "click", "x": fx, "y": fy, "durationMs": 55},
                timeout=6.0,
            )
            if not res.get("ok", False):
                self._log_warning(f"鼠标点击返回异常 ({fx:.1f}, {fy:.1f}): {res}")
            else:
                self._log_debug(f"鼠标点击 ({fx:.1f}, {fy:.1f})")
        except RunStopRequested:
            self.release_all()
            raise
        except Exception as exc:
            self._log_error(f"鼠标点击出错：{exc}")

    def press_mouse(self, wait_time=0.2):
        if not self._begin_dispatch():
            return False
        wait_s = max(0.02, float(wait_time or 0.02))
        try:
            if wait_s <= 0.6:
                res = self._call_bridge(
                    "mouseAction",
                    {"action": "hold", "x": self.last_x, "y": self.last_y, "durationMs": int(round(wait_s * 1000))},
                    timeout=max(6.0, wait_s + 4.0),
                )
                ok = bool(res.get("ok", False))
            else:
                if not self.mouse_down(self.last_x, self.last_y):
                    return False
                try:
                    self._sleep_cancellable(wait_s)
                finally:
                    self.mouse_up()
                ok = True
            self._log_debug(f"按下鼠标左键 ({self.last_x:.1f}, {self.last_y:.1f}), 持续 {wait_s:.2f}s")
            return ok
        except RunStopRequested:
            self.release_all()
            raise
        except Exception as exc:
            self._log_error(f"按下鼠标左键出错：{exc}")
            return False

    def mouse_move_relative(self, dx, dy=0):
        dx_f, dy_f = float(dx), float(dy)
        if not math.isfinite(dx_f) or not math.isfinite(dy_f):
            raise ValueError("相对鼠标位移必须为有限数值")
        pause_ctl.check_stop()
        if not self._has_session() or input_deadline_reached(time.monotonic()) or not self._begin_dispatch():
            return False
        try:
            res = self._call_bridge("relativeMove", {"dx": dx_f, "dy": dy_f, "mode": "shim"}, timeout=5.0)
            if res.get("ok", False):
                return True
            fallback = self._call_bridge("relativeMove", {"dx": dx_f, "dy": dy_f, "mode": "sdk"}, timeout=5.0)
            ok = bool(fallback.get("ok", False))
            if not ok:
                self._log_warning(f"云游戏视角转动返回异常 ({dx_f}, {dy_f}): shim={res}, sdk={fallback}")
            return ok
        except RunStopRequested:
            self.release_all()
            raise
        except Exception as exc:
            self._log_error(f"云游戏视角转动失败：{exc}")
            return False

    def mouse_drag(self, start_x, start_y, end_x, end_y, duration=0.5, end_pause=0.0, repeats=1):
        duration_s = max(0.05, float(duration or 0.05))
        end_pause_s = max(0.0, float(end_pause or 0.0))
        sx, sy, ex, ey = float(start_x), float(start_y), float(end_x), float(end_y)

        for idx in range(max(1, int(repeats))):
            pause_ctl.check_stop()
            if not self._has_session() or input_deadline_reached(time.monotonic()) or not self._begin_dispatch():
                return False
            self.last_x, self.last_y = sx, sy
            dur_ms = int(round(duration_s * 1000))
            steps = max(4, min(30, int(round(duration_s * 30))))
            pause_ms = int(round(end_pause_s * 1000)) if (end_pause_s > 0 and idx == repeats - 1) else 0
            timeout_s = max(6.0, duration_s + end_pause_s + 4.0)
            try:
                res = self._call_bridge(
                    "mouseAction",
                    {
                        "action": "drag",
                        "x": sx,
                        "y": sy,
                        "toX": ex,
                        "toY": ey,
                        "durationMs": dur_ms,
                        "steps": steps,
                        "endPauseMs": pause_ms,
                    },
                    timeout=timeout_s,
                )
                self.last_x, self.last_y = ex, ey
                if not res.get("ok", False):
                    self._log_error(f"鼠标拖动返回异常：{res}")
                    return False
            except RunStopRequested:
                self.release_all()
                raise
            except Exception as exc:
                self.release_all()
                self._log_error(f"鼠标拖动出错：{exc}")
                raise
        return True

    def mouse_scroll(self, count, direction=-1, pause=True):
        pause_ctl.check_stop()
        if not self._has_session():
            return
        cnt = max(1, int(count))
        sign = -1 if direction < 0 else 1
        delta_y = -40 * sign
        timeout_s = max(6.0, cnt * 0.04 + 4.0)
        try:
            res = self._call_bridge(
                "mouseAction",
                {
                    "action": "wheel",
                    "x": self.last_x,
                    "y": self.last_y,
                    "deltaX": 0,
                    "deltaY": delta_y,
                    "repeats": cnt,
                    "stepDelayMs": 25 if pause else 10,
                },
                timeout=timeout_s,
            )
            if not res.get("ok", False):
                self._log_warning(f"鼠标滚轮异常：{res}")
            else:
                self._log_debug(f"滚轮滚动 count={cnt} direction={direction}")
        except RunStopRequested:
            raise
        except Exception as exc:
            self._log_error(f"鼠标滚轮出错：{exc}")

    # ---------------- Keyboard ----------------

    def press_key(self, key, wait_time=0.2):
        pause_ctl.check_stop()
        if not self._has_session() or input_deadline_reached(time.monotonic()):
            return False
        k = self._normalize_key(key)
        if k is None:
            self._log_error(f"未知按键：{key}")
            return False
        if not self._begin_dispatch():
            return False

        wait_s = max(0.03, float(wait_time or 0.03))
        try:
            if wait_s <= 0.45:
                dur_ms = int(round(wait_s * 1000))
                res = self._call_bridge(
                    "keyAction",
                    {"key": k, "action": "tap", "durationMs": dur_ms, "mode": self.key_mode},
                    timeout=6.0,
                )
                ok = bool(res.get("ok", False))
            else:
                dur_ms = int(round(wait_s * 1000))
                res_down = self._call_bridge(
                    "keyAction",
                    {"key": k, "action": "down", "durationMs": dur_ms, "mode": self.key_mode},
                    timeout=5.0,
                )
                if not res_down.get("ok", False):
                    self._log_warning(f"按键 {key} 按下返回异常：{res_down}")
                    return False
                try:
                    self._sleep_cancellable(wait_s)
                finally:
                    self._call_bridge("keyAction", {"key": k, "action": "up", "mode": self.key_mode}, timeout=5.0)
                ok = True
            if ok:
                self._log_debug(f"按键按下：{key}, 持续 {wait_s:.2f}s")
            else:
                self._log_warning(f"按键 {key} 返回异常：{res}")
            return ok
        except RunStopRequested:
            self.release_all()
            raise
        except Exception as exc:
            self.release_all()
            self._log_error(f"按键 {key} 出错：{exc}")
            return False

    def press_key_down(self, key):
        k = self._normalize_key(key)
        if k is None:
            self._log_error(f"未知按键：{key}")
            return False
        if not self._begin_dispatch():
            return False
        try:
            res = self._call_bridge(
                "keyAction",
                {"key": k, "action": "down", "durationMs": 15000, "mode": self.key_mode},
                timeout=5.0,
            )
            if res.get("ok", False):
                self._log_debug(f"按键按下：{key}")
                return True
            return False
        except RunStopRequested:
            self.release_all()
            raise
        except Exception as exc:
            self._log_error(f"按键按下 {key} 出错：{exc}")
            return False

    def press_key_up(self, key):
        k = self._normalize_key(key)
        if k is None:
            self._log_error(f"未知按键：{key}")
            return False
        try:
            res = self._call_bridge("keyAction", {"key": k, "action": "up", "mode": self.key_mode}, timeout=5.0)
            self._log_debug(f"按键释放：{key}")
            return bool(res.get("ok", False))
        except Exception as exc:
            self._log_error(f"按键释放 {key} 出错：{exc}")
            return False

    def secretly_press_key(self, key, wait_time=0.2):
        k = self._normalize_key(key)
        if k is None:
            self._log_error("未知按键")
            return False
        if not self._begin_dispatch():
            return False
        wait_s = max(0.03, float(wait_time or 0.03))
        try:
            res = self._call_bridge(
                "keyAction",
                {"key": k, "action": "tap", "durationMs": int(round(wait_s * 1000)), "mode": self.key_mode},
                timeout=max(6.0, wait_s + 4.0),
            )
            self._log_debug(f"按键按下, 持续 {wait_s:.2f}s")
            return bool(res.get("ok", False))
        except RunStopRequested:
            self.release_all()
            raise
        except Exception as exc:
            self._log_error(f"按键出错：{exc}")
            return False

    def secretly_write(self, text, interval=0.1):
        pause_ctl.check_stop()
        if not self._has_session() or input_deadline_reached(time.monotonic()):
            return False
        try:
            for ch in str(text or ""):
                pause_ctl.check_stop()
                need_shift = False
                if ch in self.SHIFTED_CHAR_MAP:
                    k = self.SHIFTED_CHAR_MAP[ch]
                    need_shift = True
                else:
                    k = self._normalize_key(ch)
                    need_shift = ch.isupper()
                if k is None:
                    self._log_error("云游戏不支持自动输入此字符，已停止填写")
                    return False

                if need_shift:
                    self._call_bridge(
                        "keyAction",
                        {"key": "shift", "action": "down", "durationMs": 2000, "mode": self.key_mode},
                        timeout=4.0,
                    )
                try:
                    if not self._begin_dispatch():
                        return False
                    res = self._call_bridge(
                        "keyAction",
                        {"key": k, "action": "tap", "durationMs": 50, "mode": self.key_mode},
                        timeout=4.0,
                    )
                    if not res.get("ok", False):
                        self._log_error("云游戏键盘输入返回异常，已停止填写")
                        return False
                finally:
                    if need_shift:
                        self._call_bridge(
                            "keyAction",
                            {"key": "shift", "action": "up", "mode": self.key_mode},
                            timeout=4.0,
                        )
                self._sleep_cancellable(float(interval or 0.05))
            self._log_debug("键盘输入 ***")
            return True
        except RunStopRequested:
            self.release_all()
            raise
        except Exception:
            pause_ctl.check_stop()
            self.release_all()
            self._log_error("键盘输入 *** 出错")
            return False
