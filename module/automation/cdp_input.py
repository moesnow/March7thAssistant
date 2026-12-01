from module.automation.input_base import InputBase, begin_input_dispatch, input_deadline, input_deadline_reached
from utils.pause import pause_ctl
import json
import math
import time


_RELATIVE_MOUSE_SCRIPT = """
async (dx, dy, expires) => {
    const expired = () => expires !== null && Date.now() >= expires;
    const player = document.querySelector('.game-player');
    const layer = player?.querySelector('.game-player__event-layer');
    if (expired() || !player || !layer || !layer.getClientRects().length
            || getComputedStyle(layer).visibility === 'hidden') return false;

    // 仅转向时启用网页内的锁定；有窗口和无窗口模式均不占用系统光标。
    const key = Symbol.for('March7thAssistant.relativeMouse');
    if (!window[key]) {
        const request = Object.getOwnPropertyDescriptor(Element.prototype, 'requestPointerLock');
        const pointer = Object.getOwnPropertyDescriptor(document, 'pointerLockElement');
        const exit = Object.getOwnPropertyDescriptor(document, 'exitPointerLock');
        const nativePointer = Object.getOwnPropertyDescriptor(Document.prototype, 'pointerLockElement');
        const nativeExit = document.exitPointerLock;
        const nativeElement = document.pointerLockElement;
        if (nativeElement && !player.contains(nativeElement)) return false;
        const state = window[key] = {element: nativeElement, restore() {
            Object.defineProperty(Element.prototype, 'requestPointerLock', request);
            if (pointer) Object.defineProperty(document, 'pointerLockElement', pointer);
            else delete document.pointerLockElement;
            if (exit) Object.defineProperty(document, 'exitPointerLock', exit);
            else delete document.exitPointerLock;
            delete window[key];
        }};
        Object.defineProperty(document, 'pointerLockElement', {configurable:true, get() {
            return state.element?.isConnected ? state.element : nativePointer?.get.call(document);
        }});
        Object.defineProperty(Element.prototype, 'requestPointerLock', {configurable:true, writable:true,
            value:function(...args) {
                if (!this.closest('.game-player')) return request.value.apply(this, args);
                state.element = this;
                document.dispatchEvent(new Event('pointerlockchange'));
                return Promise.resolve();
            }});
        Object.defineProperty(document, 'exitPointerLock', {configurable:true, writable:true, value:function() {
            if (!state.element) return nativeExit.call(document);
            state.element = null;
            document.dispatchEvent(new Event('pointerlockchange'));
        }});
        // 先保留网页的锁定回执，再释放真实锁定，避免游戏误收到解锁而打开暂停页。
        if (nativeElement) nativeExit.call(document);
    }
    // 鼠标离开浏览器后，网页会暂停接收游戏输入。
    // 用正常的进入事件恢复画面内状态，让网页自己同步锁定与光标状态。
    layer.dispatchEvent(new MouseEvent('mouseenter', {view:window}));
    const mouse = document.querySelector('#app')?.__vue_app__?.config.globalProperties.$pinia?._s.get('gameMouse');
    if (mouse && typeof mouse.setCursorStatus === 'function') {
        await mouse.setCursorStatus();
        if (mouse.isOutside || !mouse.isCursorStatusSynced) return false;
    } else if (!document.pointerLockElement) {
        await layer.requestPointerLock();
    }
    const target = document.pointerLockElement;
    if (expired() || !target || !player.contains(target)) return false;
    const rect = layer.getBoundingClientRect();
    target.dispatchEvent(new MouseEvent('mousemove', {bubbles:true, cancelable:true, view:window,
        clientX:rect.x+rect.width/2, clientY:rect.y+rect.height/2, movementX:dx, movementY:dy}));
    return true;
}
"""


class CdpInput(InputBase):
    reports_dispatch = True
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
    }

    SPECIAL_KEY_MAP = {
        "esc": {"key": "Escape", "code": "Escape", "vk": 27},
        "enter": {"key": "Enter", "code": "Enter", "vk": 13},
        "space": {"key": " ", "code": "Space", "vk": 32},
        "tab": {"key": "Tab", "code": "Tab", "vk": 9},
        "backspace": {"key": "Backspace", "code": "Backspace", "vk": 8},
        "delete": {"key": "Delete", "code": "Delete", "vk": 46},
        "shift": {"key": "Shift", "code": "ShiftLeft", "vk": 16, "modifier": 8, "location": 1},
        "shiftleft": {"key": "Shift", "code": "ShiftLeft", "vk": 16, "modifier": 8, "location": 1},
        "shiftright": {"key": "Shift", "code": "ShiftRight", "vk": 16, "modifier": 8, "location": 2},
        "ctrl": {"key": "Control", "code": "ControlLeft", "vk": 17, "modifier": 2, "location": 1},
        "ctrlleft": {"key": "Control", "code": "ControlLeft", "vk": 17, "modifier": 2, "location": 1},
        "ctrlright": {"key": "Control", "code": "ControlRight", "vk": 17, "modifier": 2, "location": 2},
        "alt": {"key": "Alt", "code": "AltLeft", "vk": 18, "modifier": 1, "location": 1},
        "altleft": {"key": "Alt", "code": "AltLeft", "vk": 18, "modifier": 1, "location": 1},
        "altright": {"key": "Alt", "code": "AltRight", "vk": 18, "modifier": 1, "location": 2},
        "windows": {"key": "Meta", "code": "MetaLeft", "vk": 91, "modifier": 4, "location": 1},
        "windowsleft": {"key": "Meta", "code": "MetaLeft", "vk": 91, "modifier": 4, "location": 1},
        "windowsright": {"key": "Meta", "code": "MetaRight", "vk": 92, "modifier": 4, "location": 2},
        "arrowup": {"key": "ArrowUp", "code": "ArrowUp", "vk": 38},
        "arrowdown": {"key": "ArrowDown", "code": "ArrowDown", "vk": 40},
        "arrowleft": {"key": "ArrowLeft", "code": "ArrowLeft", "vk": 37},
        "arrowright": {"key": "ArrowRight", "code": "ArrowRight", "vk": 39},
    }

    for i in range(1, 13):
        SPECIAL_KEY_MAP[f"f{i}"] = {
            "key": f"F{i}",
            "code": f"F{i}",
            "vk": 111 + i
        }

    CHAR_KEY_MAP = {
        # a-z
        **{chr(i): {
            "key": chr(i).upper(),
            "code": f"Key{chr(i).upper()}",
            "vk": ord(chr(i).upper())
        } for i in range(97, 123)},
        # 0-9
        **{str(i): {
            "key": str(i),
            "code": f"Digit{str(i)}",
            "vk": 48 + i
        } for i in range(0, 10)},
    }

    def __init__(self, cloud_game, logger):
        """
        cloud_game: CloudGameController，这里传入 driver 的话会导致游戏重启后出现 NPE
        """
        self.cloud_game = cloud_game
        self.logger = logger
        self.last_x = 0
        self.last_y = 0
        self.active_modifiers = 0

    def _has_driver(self):
        return getattr(self.cloud_game, "driver", True) is not None

    def _begin_dispatch(self):
        pause_ctl.check_stop()
        return self._has_driver() and begin_input_dispatch(time.monotonic())

    def focus(self):
        """当鼠标移浏览器时，失去焦点时，键盘输入命令可能失效，这时候需要让浏览器判定鼠标还留在云游戏内"""
        try:
            if getattr(self.cloud_game, "_relative_mouse_active", False) is True:
                # 转向期间只更新网页内的指针位置，避免聚焦用的绝对坐标带动游戏视角。
                result = self.cloud_game.execute_cdp_cmd("Runtime.evaluate", {
                    "expression": """((x,y) => {
                        const state = window[Symbol.for('March7thAssistant.relativeMouse')];
                        if (!state) return false;
                        document.querySelector('.game-player__event-layer')?.dispatchEvent(
                            new MouseEvent('mouseenter', {view:window}));
                        const target = state.element?.isConnected ? state.element : document.elementFromPoint(x,y);
                        if (!target) return false;
                        target.dispatchEvent(new MouseEvent('mousemove', {bubbles:true, cancelable:true,
                            view:window, clientX:x, clientY:y, movementX:0, movementY:0}));
                        return true;
                    })(...""" + json.dumps([self.last_x, self.last_y]) + ")",
                    "returnByValue": True,
                })
                if result.get("result", {}).get("value") is True:
                    return
                self.cloud_game._relative_mouse_active = False
            self.cloud_game.execute_cdp_cmd("Input.dispatchMouseEvent", {
                "type": "mouseMoved",
                "x": self.last_x, "y": self.last_y,
                "pointerType": "mouse"
            })
        except Exception as e:
            self.logger.error(f"获取焦点出错：{e}")

    # ---------------- Mouse ----------------
    def mouse_move(self, x, y):
        """移动界面指针；游戏视角使用 mouse_move_relative。"""
        self.last_x, self.last_y = x, y
        try:
            self.cloud_game.execute_cdp_cmd("Input.dispatchMouseEvent", {
                "type": "mouseMoved",
                "x": x, "y": y,
                "pointerType": "mouse"
            })
            self.logger.debug(f"鼠标移动 ({x}, {y})")
        except Exception as e:
            self.logger.error(f"鼠标移动出错：{e}")

    def mouse_move_relative(self, dx, dy=0):
        """向云游戏发送相对位移，不改变界面指针坐标，也不切换桌面焦点。"""
        dx, dy = float(dx), float(dy)
        if not math.isfinite(dx) or not math.isfinite(dy):
            raise ValueError("相对鼠标位移必须为有限数值")
        pause_ctl.check_stop()
        if not self._has_driver() or input_deadline_reached(time.monotonic()):
            return False
        now = time.monotonic()
        deadline = input_deadline.get()
        client = getattr(getattr(getattr(self.cloud_game, "driver", None), "command_executor", None),
                         "_client_config", None)
        previous_timeout = client.timeout if client is not None else None
        remaining = 3 if deadline is None else max(0, deadline-now)
        budget = min(value for value in (3, remaining, previous_timeout) if value is not None)
        expires = time.time()*1000 + budget*1000
        dispatch_until = now + budget
        arguments = json.dumps([dx, dy, expires], allow_nan=False)
        try:
            if time.monotonic() >= dispatch_until or not self._begin_dispatch():
                return False
            if client is not None:
                client.timeout = max(.001, dispatch_until-time.monotonic())
            self.cloud_game._relative_mouse_active = True
            result = self.cloud_game.execute_cdp_cmd("Runtime.evaluate", {
                "expression": f"({_RELATIVE_MOUSE_SCRIPT})(...{arguments})",
                "awaitPromise": True, "returnByValue": True,
            })
            pause_ctl.check_stop()
            return result.get("result", {}).get("value") is True
        except Exception as error:
            self.logger.error(f"云游戏视角转动失败：{error}")
            return False
        finally:
            if client is not None:
                client.timeout = previous_timeout

    def mouse_drag(self, start_x, start_y, end_x, end_y, duration=0.5, end_pause=0.0, repeats=1):
        '''按住鼠标左键从起点拖动到终点'''
        duration = max(0.0, float(duration or 0.0))
        self.last_x, self.last_y = start_x, start_y

        def dispatch(event_type, buttons):
            self.cloud_game.execute_cdp_cmd("Input.dispatchMouseEvent", {
                "type": event_type,
                "button": "left" if buttons or event_type == "mouseReleased" else "none",
                "buttons": buttons,
                "x": self.last_x, "y": self.last_y,
                "modifiers": self.active_modifiers,
                "clickCount": 1 if event_type != "mouseMoved" else 0,
                "pointerType": "mouse",
            })

        for index in range(repeats):
            pause_ctl.check_stop()
            if not self._has_driver() or input_deadline_reached(time.monotonic()):
                return False
            self.last_x, self.last_y = start_x, start_y
            dispatch("mouseMoved", 0)
            if not self._begin_dispatch():
                return False
            try:
                dispatch("mousePressed", 1)
                started = time.monotonic()
                while True:
                    pause_ctl.check_stop()
                    elapsed = time.monotonic() - started
                    if elapsed < duration:
                        time.sleep(min(1 / 60, duration - elapsed))
                        pause_ctl.check_stop()
                    progress = min(1.0, (time.monotonic() - started) / duration) if duration else 1.0
                    x = round(start_x + (end_x - start_x) * progress)
                    y = round(start_y + (end_y - start_y) * progress)
                    self.last_x, self.last_y = x, y
                    dispatch("mouseMoved", 1)
                    if progress >= 1:
                        break
                if end_pause and index == repeats - 1:
                    pause_ctl.check_stop()
                    time.sleep(end_pause)
            except Exception as e:
                self.logger.error(f"鼠标拖动出错：{e}")
                raise
            finally:
                try:
                    dispatch("mouseReleased", 0)
                except Exception as error:
                    self.logger.error(f"鼠标拖动结束时释放失败：{error}")
                    pause_ctl.check_stop()
                    raise
            pause_ctl.check_stop()
        return True

    def mouse_down(self, x, y):
        if not self._begin_dispatch():
            return False
        return self._send_mouse_down(x, y)

    def _send_mouse_down(self, x, y):
        self.last_x, self.last_y = x, y
        try:
            self.cloud_game.execute_cdp_cmd("Input.dispatchMouseEvent", {
                "type": "mousePressed",
                "button": "left",
                "buttons": 1,
                "x": x, "y": y,
                "clickCount": 1,
                "pointerType": "mouse"
            })
            self.logger.debug(f"鼠标按下 ({x}, {y})")
            return True
        except Exception as e:
            self.logger.error(f"鼠标按下出错：{e}")
            # 请求可能已在浏览器内执行。调用方收到 False 后不会再释放。
            self.mouse_up()
            return False

    def mouse_up(self):
        try:
            self.cloud_game.execute_cdp_cmd("Input.dispatchMouseEvent", {
                "type": "mouseReleased",
                "button": "left",
                "buttons": 1,
                "x": self.last_x, "y": self.last_y,
                "clickCount": 1,
                "pointerType": "mouse"
            })
            self.logger.debug(f"鼠标释放 ({self.last_x}, {self.last_y})")
            return True
        except Exception as e:
            self.logger.error(f"鼠标释放出错：{e}")
            return False

    def mouse_click(self, x, y):
        if not self._begin_dispatch():
            return False
        if self._send_mouse_down(x, y):
            self.mouse_up()
        # 短点击已尝试派发，沿用 None 返回值。待核对的操作由调用方读取画面确认。
        self.logger.debug(f"鼠标点击 ({x}, {y})")

    def mouse_scroll(self, count, direction=-1, pause=True):
        """
        count 次数，一次大概 10 像素
        direction -1 为向下滚，1 为向上滚
        """
        deltaY = -10 * direction / abs(direction)
        try:
            for i in range(count):
                self.cloud_game.execute_cdp_cmd("Input.dispatchMouseEvent", {
                    "type": "mouseWheel",
                    "x": self.last_x, "y": self.last_y,
                    "deltaX": 0,
                    "deltaY": deltaY,
                    "pointerType": "mouse"
                })
            self.logger.debug(f"滚轮滚动 count={count} direction={direction}")
        except Exception as e:
            self.logger.error(f"鼠标滚轮出错：{e}")

    # ---------------- Keyboard ----------------
    def _normalize_key_name(self, key):
        normalized = str(key or "").strip().lower()
        return self.KEY_ALIAS_MAP.get(normalized, normalized)

    def _get_key_payload(self, key, event_type=None):
        k = self._normalize_key_name(key)
        if k in self.SPECIAL_KEY_MAP:
            info = self.SPECIAL_KEY_MAP[k]
        elif k in self.CHAR_KEY_MAP:
            info = self.CHAR_KEY_MAP[k]
        else:
            return None

        modifier_bit = info.get("modifier", 0)
        modifiers = self.active_modifiers
        if event_type == "keyDown":
            modifiers |= modifier_bit
        elif event_type == "keyUp":
            modifiers &= ~modifier_bit

        payload = {
            "key": info["key"],
            "code": info["code"],
            "windowsVirtualKeyCode": info["vk"],
            "nativeVirtualKeyCode": info["vk"],
            "modifiers": modifiers,
            "text": ""
        }
        if "location" in info:
            payload["location"] = info["location"]
        return payload

    def _dispatch_key_event(self, key, event_type):
        normalized_key = self._normalize_key_name(key)
        payload = self._get_key_payload(normalized_key, event_type)
        if payload is None:
            return False

        if event_type == "keyDown" and not self._begin_dispatch():
            return False
        self.cloud_game.execute_cdp_cmd("Input.dispatchKeyEvent", {"type": event_type, **payload})
        if event_type == "keyDown":
            self.active_modifiers = payload["modifiers"]
        elif event_type == "keyUp":
            self.active_modifiers = payload["modifiers"]
        return True

    def press_key(self, key, wait_time=0.2):
        if not self._has_driver() or input_deadline_reached(time.monotonic()):
            return False
        self.focus()
        pause_ctl.check_stop()
        if self._get_key_payload(key) is None:
            self.logger.error(f"未知按键：{key}")
            return False

        try:
            if not self._dispatch_key_event(key, "keyDown"):
                return False
            time.sleep(wait_time)
            if not self._dispatch_key_event(key, "keyUp"):
                return False
            self.logger.debug(f"按键按下：{key}, 持续 {wait_time}s")
            return True
        except Exception as e:
            self.logger.error(f"按键 {key} 出错：{e}")
            return False

    def press_key_down(self, key):
        self.focus()
        if self._get_key_payload(key) is None:
            self.logger.error(f"未知按键：{key}")
            return

        try:
            if self._dispatch_key_event(key, "keyDown"):
                self.logger.debug(f"按键按下：{key}")
        except Exception as e:
            self.logger.error(f"按键按下 {key} 出错：{e}")

    def press_key_up(self, key):
        self.focus()
        if self._get_key_payload(key) is None:
            self.logger.error(f"未知按键：{key}")
            return

        try:
            self._dispatch_key_event(key, "keyUp")
            self.logger.debug(f"按键释放：{key}")
        except Exception as e:
            self.logger.error(f"按键释放 {key} 出错：{e}")

    def secretly_press_key(self, key, wait_time=0.2):
        self.focus()
        if self._get_key_payload(key) is None:
            self.logger.error(f"未知按键")
            return

        try:
            self._dispatch_key_event(key, "keyDown")
            time.sleep(wait_time)
            self._dispatch_key_event(key, "keyUp")
            self.logger.debug(f"按键按下, 持续 {wait_time}s")
        except Exception as e:
            self.logger.error(f"按键出错：{e}")

    def press_mouse(self, wait_time=0.2):
        try:
            self.cloud_game.execute_cdp_cmd("Input.dispatchMouseEvent", {
                "type": "mousePressed",
                "button": "left",
                "buttons": 1,
                "x": self.last_x, "y": self.last_y,
                "clickCount": 1,
                "pointerType": "mouse"
            })
            time.sleep(wait_time)
            self.cloud_game.execute_cdp_cmd("Input.dispatchMouseEvent", {
                "type": "mouseReleased",
                "button": "left",
                "buttons": 1,
                "x": self.last_x, "y": self.last_y,
                "clickCount": 1,
                "pointerType": "mouse"
            })
            self.logger.debug(f"按下鼠标左键 ({self.last_x}, {self.last_y})")
        except Exception as e:
            self.logger.error(f"按下鼠标左键出错：{e}")

    def secretly_write(self, text, interval=0.1):
        pause_ctl.check_stop()
        if not self._has_driver() or input_deadline_reached(time.monotonic()):
            return False
        try:
            self.focus()
            for ch in text:
                pause_ctl.check_stop()
                if ch.lower() in self.CHAR_KEY_MAP:
                    info = self.CHAR_KEY_MAP[ch.lower()]
                    modifiers = self.active_modifiers | (8 if ch.isupper() else 0)
                    payload = {
                        "key": ch,
                        "code": info["code"],
                        "windowsVirtualKeyCode": info["vk"],
                        "nativeVirtualKeyCode": info["vk"],
                        "modifiers": modifiers,
                        "text": ""
                    }
                    release_shift = False
                    try:
                        # 云端游戏按物理键位处理大小写，需要实际的 Shift 事件，不能只修改 key 字段。
                        if ch.isupper() and not self.active_modifiers & 8:
                            if not self._begin_dispatch():
                                return False
                            release_shift = True  # 回执异常时按键仍可能已送达，收尾必须释放。
                            self.cloud_game.execute_cdp_cmd("Input.dispatchKeyEvent", {
                                "type": "keyDown", **self._get_key_payload("shift", "keyDown"),
                            })
                        if not self._begin_dispatch():
                            return False
                        try:
                            self.cloud_game.execute_cdp_cmd("Input.dispatchKeyEvent", {"type": "keyDown", **payload})
                        finally:
                            self.cloud_game.execute_cdp_cmd("Input.dispatchKeyEvent", {"type": "keyUp", **payload})
                    finally:
                        if release_shift:
                            self.cloud_game.execute_cdp_cmd("Input.dispatchKeyEvent", {
                                "type": "keyUp", **self._get_key_payload("shift", "keyUp"),
                            })
                else:
                    self.logger.error("云游戏不支持自动输入此字符，已停止填写")
                    return False
                time.sleep(interval)
            pause_ctl.check_stop()
            self.logger.debug("键盘输入 ***")
            return True
        except Exception:
            pause_ctl.check_stop()
            self.logger.error("键盘输入 *** 出错")
            return False
