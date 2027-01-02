"""Android 触屏 720p 的游戏内切号适配。

画面分类、登录记录比对和安全规则复用 login_records.LoginSwitch；
这里只把 1280×720 虚拟屏的截图、OCR 和点击换算到 LoginSwitch 的 1920×1080 设计坐标。
"""

import time

import numpy as np

from module.automation import auto
from module.logger import log
from module.ocr import ocr
from .login_records import (
    BILI_SCROLL_PATH,
    BILI_TRIANGLE_X,
    LoginSwitch,
    Line,
    with_zoomed,
    zoom_areas,
)

DESIGN_WIDTH = 1920
DESIGN_HEIGHT = 1080
ZOOM = 2  # 号码区域放大到设计分辨率的两倍再认，和电脑版一致
YELLOW_RATIO = 0.08  # 选中单选框的实心黄点占比
# 手机版 4.8 登录框的下拉三角比电脑版更靠右（实测虚拟屏 x≈865 → 设计坐标 1298），
# 电脑版 TRIANGLE_X=1198 在手机版只会点到账号行空白处，下拉栏打不开。
MOBILE_TRIANGLE_X = 1298
# 手机版下拉记录列表位于登录框中部，起点避开最底边的「登录其他账号」，终点落在账号行附近。
MOBILE_SCROLL_PATH = (960, 660, 960, 450)
SCREENS = {
    "title": "标题页",
    "return_login": "返回登录页确认弹窗",
    "confirm_switch": "确认切换账号弹窗",
    "logout_dialog": "登出弹窗",
    "record_box": "登录框",
    "record_list": "登录记录列表",
    "scroll": "登录记录列表下滑",
    "welcome": "欢迎横幅",
    "logged_out": "未登录的标题页",
    "credentials": "账号密码或验证码登录页",
    "verification": "安全验证",
    "bilibili": "B 服登录",
    "other": "其他画面",
    "boot": "启动画面",
    # 官服游戏内切换入口（不杀进程）
    "cn_phone": "官服游戏内-点手机图标",
    "cn_exit": "官服游戏内-点退出",
    "cn_confirm": "官服游戏内-点确认",
    "cn_logout": "官服游戏内-点登出展开登录框",
    # B 服切换流程的每一步
    "bili_phone": "B服-点手机图标",
    "bili_exit": "B服-退出账号",
    "bili_confirm": "B服-确认",
    "bili_agree": "B服-同意",
    "bili_select": "B服-选择账号入口",
    "bili_account": "B服-选择目标账号",
    "bili_login": "B服-登录",
}


def _scale(auto_state):
    """返回截图相对设计坐标的比例，以及截图自身的缩放系数。"""
    factor = auto_state.screenshot_scale_factor or 1
    width = (auto_state.screenshot_pos[2] if auto_state.screenshot_pos else DESIGN_WIDTH) / factor
    height = (auto_state.screenshot_pos[3] if auto_state.screenshot_pos else DESIGN_HEIGHT) / factor
    return width / DESIGN_WIDTH, height / DESIGN_HEIGHT, factor


def lines_from_ocr(auto_state, *, ocr_engine=ocr, hint=None):
    """把这一帧的 OCR 结果换算成设计坐标的 Line 列表，并放大重认账号区域。"""
    auto_state.perform_ocr(raise_on_error=True)
    kx, ky, factor = _scale(auto_state)
    lines = []
    for box, (text, _confidence) in auto_state.ocr_result or []:
        (x1, y1), (x2, y2) = auto_state.calculate_text_position(box, True)
        lines.append(Line(text, x1 / kx, y1 / ky, (x2 - x1) / kx, (y2 - y1) / ky))
    for area in zoom_areas(lines, hint):
        lines = with_zoomed(lines, area, _read_zoomed(auto_state, area, kx, ky, factor, ocr_engine), hint=hint)
    return lines


def _read_zoomed(auto_state, area, kx, ky, factor, ocr_engine):
    scale = kx * factor
    left, top, width, height = (round(value * scale) for value in area)
    image = auto_state.screenshot.crop((left, top, left + width, top + height))
    image = image.resize((area[2] * ZOOM, area[3] * ZOOM))
    found = []
    for box, (text, _confidence) in ocr_engine.recognize_multi_lines(np.array(image)) or []:
        (x1, y1), (x2, y2) = box[0], box[2]
        found.append(Line(text, area[0] + x1 / ZOOM, area[1] + y1 / ZOOM,
                          (x2 - x1) / ZOOM, (y2 - y1) / ZOOM))
    return found


def click_design(auto_state, inputs, x, y):
    """设计坐标换算成虚拟屏逻辑坐标后点按，返回是否派发成功。"""
    kx, ky, _factor = _scale(auto_state)
    return inputs.mouse_click(round(x * kx), round(y * ky))


def swipe_design(auto_state, inputs, x1, y1, x2, y2):
    """设计坐标换算成虚拟屏逻辑坐标后滑动记录列表。"""
    kx, ky, _factor = _scale(auto_state)
    return inputs.mouse_drag(round(x1 * kx), round(y1 * ky), round(x2 * kx), round(y2 * ky), duration=0.4)


def checked_radios(auto_state, keep, clear):
    """登出弹窗里「保留」「清除」两个单选框是否选中，判定方式与电脑版一致。"""
    kx, ky, factor = _scale(auto_state)
    scale = kx * factor
    image = np.asarray(auto_state.screenshot.convert("RGB")).astype(int)
    left = min(keep.x, clear.x)

    def selected(line):
        x0, x1 = round((left - 30) * scale), round((left + 26) * scale)
        y0, y1 = round((line.cy - 14) * scale), round((line.cy + 14) * scale)
        region = image[max(y0, 0):y1, max(x0, 0):x1]
        if not region.size:
            return False
        red, green, blue = region[..., 0], region[..., 1], region[..., 2]
        return float(((red > 220) & (green > 160) & (blue < 150)).mean()) >= YELLOW_RATIO

    return selected(keep), selected(clear)


class AndroidAccountSwitch:
    """在 Android 虚拟屏的游戏登录界面里切到目标账号。

    step() 返回 "acted"（本帧已由切号处理，原启动流程不要点击）、
    "done"（切号完成或不需要，交回原启动流程）或失败时抛出 AccountError。
    """

    def __init__(self, hint, *, inputs=None, ocr_engine=ocr, clock=None, timeout=None, bilibili=False,
                 in_game=False, main_screen=None, menu_screen=None, phone_click=None):
        self.hint = hint
        self.inputs = inputs
        self.in_game = in_game
        self.log_prefix = "游戏内切换账号" if in_game else "杀后台重启切号"
        self.ocr_engine = ocr_engine
        self._traced = None
        self._lines = []
        self._image = None
        # 手机端 OCR 单帧可能十几秒，整轮「退出→确认→登出→选号」留足 300 秒。
        switch_timeout = timeout if timeout is not None else 300
        self.switch = LoginSwitch(
            hint,
            logout=True,
            frame=self._frame,
            click=self._click,
            checked=self._checked,
            bilibili=bilibili,
            in_game=in_game,
            triangle_x=BILI_TRIANGLE_X if bilibili else MOBILE_TRIANGLE_X,
            swipe=self._swipe,
            scroll_path=BILI_SCROLL_PATH if bilibili else MOBILE_SCROLL_PATH,
            trace=self._trace,
            clock=clock or time.monotonic,
            timeout=switch_timeout,
            in_game_main=main_screen or (lambda: _screen_matches("main")),
            in_game_menu=menu_screen or (lambda: _screen_matches("menu")),
            # 直接复用主线 screen.click_screen('main')：按模板定位手机图标，点一次，不用固定坐标反复点。
            phone_click=phone_click or _click_phone,
            # 异常页面不盲滑、长时间无法识别就报 account_page_unknown，交回上层触发杀后台重启切号。
            page_error_after=min(60.0, switch_timeout / 5),
        )
        # 现有切号状态机本帧是否真的点按/处理了切号（首页「切换账号」阶段以此为准）。
        self.acted = False

    def _frame(self):
        self._lines = lines_from_ocr(auto, ocr_engine=self.ocr_engine, hint=self.hint)
        self._image = getattr(auto, "screenshot", None)
        return self._lines

    def _swipe(self, x1, y1, x2, y2):
        log.info(f"{self.log_prefix}：登录记录列表下滑 ({x1:.0f},{y1:.0f})→({x2:.0f},{y2:.0f})")
        if self.inputs is None or swipe_design(auto, self.inputs, x1, y1, x2, y2) is False:
            raise RuntimeError("滑动游戏登录界面失败")

    def _click(self, x, y):
        if self.inputs is None or click_design(auto, self.inputs, x, y) is False:
            raise RuntimeError("点击游戏登录界面失败")

    def _checked(self, keep, clear):
        return checked_radios(auto, keep, clear)

    def _trace(self, screen):
        if screen != self._traced:
            self._traced = screen
            if screen == "other":
                log.debug(f"{self.log_prefix}：未识别画面 " + " | ".join(
                    f"{line.text}@({line.x:.0f},{line.y:.0f})" for line in self._lines[:10]))
            label = SCREENS.get(screen, screen)
            log.info(f"{self.log_prefix}：{label}")

    def step(self):
        result = self.switch.step()
        # 首页阶段只认切号状态机的原始输出：真正点按时 acted 为 True，
        # waiting/idle 只是本帧不接管，不算已进入切号。
        self.acted = result == "acted"
        if result == "done":
            return "done"
        if result == "idle":
            # 局内入口还没到游戏主界面：本帧不处理，让原启动流程继续点标题进入/等待加载。
            return "idle"
        return "acted"


def _click_phone():
    """复用主线 main → menu 的 screen.click_screen('main')：模板匹配定位手机图标并点一次。

    返回是否成功点按；匹配不到就返回 False，不用固定坐标在同一位置盲点。
    """
    try:
        from module.screen import screen as screen_manager

        return bool(screen_manager.click_screen("main"))
    except Exception as error:
        log.debug(f"切号点手机图标失败：{error}")
        return False


def _screen_matches(name):
    """按主线 wait_for_screen_change 的顺序核对：先判手机菜单，再判主界面，二者互斥。

    手机菜单页左上角同一位置也有图标，单独 check_screen('main') 会把菜单误判成主界面，
    导致重复点手机图标、多点导致点错。
    """
    try:
        from module.screen import screen as screen_manager

        if name == "main" and screen_manager.check_screen("menu", take_screenshot=False):
            return False
        return bool(screen_manager.check_screen(name, take_screenshot=False))
    except Exception as error:
        log.debug(f"切号界面核对 {name} 失败：{error}")
        return False
