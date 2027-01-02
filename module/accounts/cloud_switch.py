"""云游戏 App 大厅里的账号切换：先切账号，再进入游戏。

流程复用官服登录记录：大厅右上角切换账号图标 -> 「确认切换账号？」弹窗点确认 ->
「点击任意地方登录」-> 官服登录记录框按账号比对并进入游戏。
坐标按 1280×720 虚拟屏直接测量；登录记录部分复用 LoginSwitch 的 1920×1080 设计坐标并换算。
"""

import re
import time

import numpy as np

from module.ocr import ocr
from .login_records import (
    SWITCH_TIMEOUT,
    Line,
    LoginSwitch,
    classify,
    with_zoomed,
    zoom_areas,
)

DESIGN_WIDTH = 1920
DESIGN_HEIGHT = 1080
ZOOM = 2  # 账号区域放大到设计分辨率的两倍再认，和官服一致
MOBILE_TRIANGLE_X = 1298
MOBILE_SCROLL_PATH = (960, 660, 960, 450)

# 云 App 大厅右上角的「退出/切换账号」图标，按反馈包 1280×720 虚拟屏原图测量。
CLOUD_SWITCH_BUTTON = (1198, 47)
# 弹窗 OCR 认不出按钮时按实机比例换算的兜底坐标（1280×720）。
CLOUD_CONFIRM_FALLBACK = (770, 400)
# 「点击任意地方登录」整屏可点，兜底点屏幕中央。
CLOUD_LOGIN_GATE_FALLBACK = (640, 360)
CLOUD_GATE_WORDS = ("点击任意地方登录", "点击任意处登录", "点击任意地方开始游戏", "点击任意处开始游戏")
CLOUD_CONFIRM_TITLE = "确认切换账号"


def lines_from_cloud(image, rows, *, ocr_engine=ocr, hint=None):
    """把 1280×720 虚拟屏 OCR 行换算成 LoginSwitch 用的 1920×1080 设计坐标，并放大重认账号区域。"""
    scale_x = DESIGN_WIDTH / image.width
    scale_y = DESIGN_HEIGHT / image.height
    lines = [
        Line(row.text, row.left * scale_x, row.top * scale_y,
             (row.right - row.left) * scale_x, (row.bottom - row.top) * scale_y)
        for row in rows
    ]
    for area in zoom_areas(lines, hint):
        lines = with_zoomed(lines, area, _read_zoomed(image, area, scale_x, scale_y, ocr_engine), hint=hint)
    return lines


def _read_zoomed(image, area, scale_x, scale_y, ocr_engine):
    left, top, width, height = area
    box = (round(left / scale_x), round(top / scale_y),
           round((left + width) / scale_x), round((top + height) / scale_y))
    crop = image.crop(box).resize((max(1, round(width * ZOOM)), max(1, round(height * ZOOM))))
    found = []
    for box, (text, _confidence) in ocr_engine.recognize_multi_lines(np.array(crop)) or []:
        (x1, y1), (x2, y2) = box[0], box[2]
        found.append(Line(text, area[0] + min(x1, x2) / ZOOM, area[1] + min(y1, y2) / ZOOM,
                          abs(x2 - x1) / ZOOM, abs(y2 - y1) / ZOOM))
    return found


def _plain(text):
    return re.sub(r"\s+", "", str(text or ""))


def _confirm_dialog_point(rows):
    """识别「确认切换账号？」弹窗，返回右侧「确认」按钮中心；没有弹窗返回 None。"""
    title = next((row for row in rows if CLOUD_CONFIRM_TITLE in _plain(row.text)), None)
    if title is None:
        return None
    cancel = next((row for row in rows if _plain(row.text) == "取消"), None)
    confirm = next((row for row in rows
                    if _plain(row.text).rstrip("？?！!。") in ("确认", "确定")
                    and "切换" not in _plain(row.text)), None)
    if confirm is not None and (cancel is None or confirm.point[0] >= cancel.point[0]):
        return confirm.point
    if cancel is not None:
        return CLOUD_CONFIRM_FALLBACK
    return None


def _gate_row(rows):
    for row in rows:
        text = _plain(row.text)
        if any(word in text for word in CLOUD_GATE_WORDS):
            return row
    return None


def _is_lobby_rows(rows):
    text = "".join(_plain(row.text) for row in rows)
    return "开始游戏" in text and "免费时长" in text


class CloudAccountSwitch:
    """在云 App 大厅先切到目标账号，再交回 CloudAppStartup 点「开始游戏」。"""

    def __init__(self, hint, *, uid="", ocr_engine=ocr, clock=None, timeout=None, on_start=None):
        self.hint = hint or ""
        self.uid = str(uid or "").strip()
        self.ocr_engine = ocr_engine
        self._on_start = on_start
        self._clock = clock or time.monotonic
        self.timeout = timeout if timeout is not None else SWITCH_TIMEOUT
        self.begun = False
        self.done = False
        self.phase = "lobby"
        self._phase_at = 0.0
        self._deadline = None
        self._last = {}
        self._tries = {}
        self._inputs = None
        self._image = None
        self._rows = None
        self._lines = None
        self._kx = self._ky = 1.0
        self._traced = None
        self._warned_missing_hint = False
        self._login = LoginSwitch(
            self.hint,
            logout=False,
            frame=self._frame,
            click=self._click,
            checked=lambda *_: (True, False),
            triangle_x=MOBILE_TRIANGLE_X,
            swipe=self._swipe,
            scroll_path=MOBILE_SCROLL_PATH,
            trace=self._trace,
            clock=self._clock,
            timeout=self.timeout,
        )

    def _bind(self, image, rows, inputs):
        self._image = image
        self._rows = rows
        self._inputs = inputs
        if image is not None:
            self._kx = image.width / DESIGN_WIDTH
            self._ky = image.height / DESIGN_HEIGHT
        self._lines = None

    def _current_lines(self):
        if self._lines is None:
            self._lines = lines_from_cloud(self._image, self._rows, ocr_engine=self.ocr_engine, hint=self.hint)
        return self._lines

    def _frame(self):
        return self._current_lines()

    def _click(self, x, y):
        vx, vy = round(x * self._kx), round(y * self._ky)
        if self._inputs is None or self._inputs.mouse_click(vx, vy) is False:
            raise RuntimeError("点击游戏登录界面失败")

    def _swipe(self, x1, y1, x2, y2):
        if self._inputs is None or self._inputs.mouse_drag(
            round(x1 * self._kx), round(y1 * self._ky),
            round(x2 * self._kx), round(y2 * self._ky), duration=0.4,
        ) is False:
            raise RuntimeError("滑动游戏登录界面失败")

    def _tap(self, key, x, y, *, limit=3, cooldown=2.0, caption=""):
        now = self._clock()
        if now - self._last.get(key, float("-inf")) < cooldown:
            return "waiting"
        if self._tries.get(key, 0) >= limit:
            from .errors import AccountError

            raise AccountError("account_switch_failed", "云游戏切换账号时，同一步重复多次没有反应，已保留游戏现场")
        self._tries[key] = self._tries.get(key, 0) + 1
        self._last[key] = now
        if self._inputs is None or self._inputs.mouse_click(round(x), round(y)) is False:
            raise RuntimeError("点击云游戏界面失败")
        return "acted"

    def _trace(self, screen):
        if screen != self._traced:
            self._traced = screen
            labels = {
                "record_box": "登录记录框",
                "record_list": "登录记录列表",
                "welcome": "欢迎横幅",
                "credentials": "账号密码或验证码登录页",
                "verification": "安全验证",
                "other": "其他画面",
            }
            label = labels.get(screen, screen)
            from module.logger import log

            log.info(f"云游戏切换账号：{label}")

    def _restore_deadline(self, now):
        if self._deadline is None:
            self._deadline = now + self.timeout

    def needs_switch(self, rows):
        """大厅有通行证ID且与账号里填写的 UID 一致时无需切换；未填 UID 或读不到时都切换。"""
        if not self.uid:
            return True
        texts = [_plain(row.text) for row in rows]
        for text in texts:
            match = re.search(r"(?:通行证ID|通行證ID)[：:]?(\d{5,})", text, re.I)
            if match:
                return match.group(1) != self.uid
        # OCR 偶尔把标题和数字拆成两行。
        for index, text in enumerate(texts):
            if re.search(r"通行证ID|通行證ID", text, re.I):
                match = re.search(r"(\d{5,})", text)
                if match is None and index + 1 < len(texts):
                    match = re.search(r"(\d{5,})", texts[index + 1])
                if match:
                    return match.group(1) != self.uid
        return True

    def start_in_lobby(self, image, rows, inputs):
        """由 CloudAppStartup 在大厅页面调用：判断是否需要切换并开始步骤。"""
        self._bind(image, rows, inputs)
        now = self._clock()
        if not self.needs_switch(rows):
            self.done = True
            from module.logger import log

            log.info("云游戏当前已是目标账号，无需切换")
            return "done"
        self.begun = True
        if self._on_start is not None:
            self._on_start()
        self.phase = "lobby"
        self._phase_at = now
        self._restore_deadline(now)
        from module.logger import log

        log.info("云游戏先切换账号，再进入游戏")
        return self.step(image, rows, inputs)

    def step(self, image, rows, inputs):
        self._bind(image, rows, inputs)
        now = self._clock()
        self._restore_deadline(now)
        if now > self._deadline:
            from .errors import AccountError

            raise AccountError("account_switch_failed", "云游戏切换账号超时，已保留游戏现场")

    def _looks_like_login(self, rows):
        text = "".join(_plain(row.text) for row in rows)
        return any(word in text for word in (
            "进入游戏", "登录记录", "登录其他账号", "欢迎进入游戏", "安全验证", "账号密码", "短信验证码",
        ))

    def _step_login(self, image, rows, inputs):
        gate = _gate_row(rows)
        if gate is not None:
            result = self._tap("cloud_gate", *gate.point, limit=4, cooldown=3.0,
                               caption="云游戏切换-点击任意地方登录")
            if result == "acted":
                self._phase_at = self._clock()
            return result
        if self._login.entered and _is_lobby_rows(rows):
            self.done = True
            from module.logger import log

            log.info("云游戏账号切换完成，继续进入游戏")
            return "done"
        lines = self._current_lines()
        screen = classify(lines)
        if self._login.entered:
            # 已经点过「进入游戏」：只等回到大厅或欢迎横幅，避免把大厅文字当账号行再次点击。
            if screen in ("other", "title"):
                return "waiting"
            result = self._login.step()
            if result == "done":
                self.done = True
                from module.logger import log

                log.info("云游戏账号切换完成，继续进入游戏")
                return "done"
            return result
        if screen in ("other", "title") and not self._login.saw_records:
            return "waiting"
        result = self._login.step()
        if result == "done":
            if self._login.saw_records or screen == "welcome":
                self.done = True
                from module.logger import log

                log.info("云游戏账号切换完成，继续进入游戏")
                return "done"
            return "waiting"
        return result

    def step(self, image, rows, inputs):
        self._bind(image, rows, inputs)
        now = self._clock()
        self._restore_deadline(now)
        if now > self._deadline:
            from .errors import AccountError

            raise AccountError("account_switch_failed", "云游戏切换账号超时，已保留游戏现场")

        if self.phase == "lobby":
            result = self._tap("cloud_switch", *CLOUD_SWITCH_BUTTON, limit=3, cooldown=3.0,
                               caption="云游戏切换-点击右上角切换账号")
            if result == "acted":
                self.phase = "confirm"
                self._phase_at = now
            return result
        if self.phase == "confirm":
            point = _confirm_dialog_point(rows)
            if point is not None:
                result = self._tap("cloud_confirm", *point, limit=3, cooldown=2.0,
                                   caption="云游戏切换-确认切换账号")
                if result == "acted":
                    self.phase = "gate"
                    self._phase_at = now
                return result
            gate = _gate_row(rows)
            if gate is not None:
                self.phase = "gate"
                self._phase_at = now
            elif _is_lobby_rows(rows) and now - self._phase_at >= 4:
                self.phase = "lobby"
                self._phase_at = now
            return "waiting"
        if self.phase == "gate":
            gate = _gate_row(rows)
            if gate is not None:
                result = self._tap("cloud_gate", *gate.point, limit=4, cooldown=3.0,
                                   caption="云游戏切换-点击任意地方登录")
                if result == "acted":
                    self.phase = "login"
                    self._phase_at = now
                return result
            if self._looks_like_login(rows):
                self.phase = "login"
                self._phase_at = now
            elif _is_lobby_rows(rows) and now - self._phase_at >= 4:
                self.phase = "lobby"
                self._phase_at = now
                return "waiting"
            elif now - self._phase_at >= 5:
                return self._tap("cloud_gate_fallback", *CLOUD_LOGIN_GATE_FALLBACK, limit=3, cooldown=8.0,
                                 caption="云游戏切换-点任意地方登录（兜底）")
            else:
                return "waiting"
        return self._step_login(image, rows, inputs)
