import math
import time
from typing import Callable, Optional

import cv2
import numpy as np

from .input_base import InputBase
from .launcher_uia import (
    LauncherUiaMatch,
    Win32LauncherApi,
    Win32UiaClient,
    has_dialog_element,
    normalize_targets,
    select_best_match,
)
from module.ocr import ocr
from utils.image_utils import ImageUtils
from utils.logger.logger import Logger
from utils.pause import pause_ctl, pause_guard


class LauncherBackgroundInput(InputBase):
    """启动器专用后台输入：直接向 CEF 的 Chrome_RenderWidgetHostHWND 投递鼠标消息。

    不激活窗口、不抢占焦点、不移动物理光标，也不借用游戏窗口句柄；窗口被遮挡或最小化时均可工作。
    """

    is_background = True

    def __init__(self, resolve_hwnd: Callable[[], Optional[int]], win32_api: Win32LauncherApi, logger: Optional[Logger] = None):
        self._resolve_hwnd = resolve_hwnd
        self._win32 = win32_api
        self.logger = logger

    def mouse_click(self, x, y):
        top_hwnd = self._resolve_hwnd()
        if not top_hwnd:
            if self.logger:
                self.logger.debug("启动器后台点击取消：未找到启动器窗口")
            return False
        return self._win32.post_click_screen(top_hwnd, int(x), int(y))

    def mouse_down(self, x, y):
        return self.mouse_click(x, y)

    def mouse_up(self):
        return True

    def mouse_move(self, x, y):
        top_hwnd = self._resolve_hwnd()
        if not top_hwnd:
            return False
        target_hwnd = self._win32.find_render_hwnd(top_hwnd) or top_hwnd
        geometry = self._win32.get_client_geometry(target_hwnd)
        if geometry is None:
            return False
        origin, size = geometry
        cx = int(round(x - origin[0]))
        cy = int(round(y - origin[1]))
        if not (0 <= cx < size[0] and 0 <= cy < size[1]):
            return False
        self._win32._ensure_win32()
        return self._win32._post(target_hwnd, 0x0200, 0, (cx & 0xFFFF) | ((cy & 0xFFFF) << 16))

    def mouse_drag(self, start_x, start_y, end_x, end_y, duration=0.5, end_pause=0.0, repeats=1):
        raise NotImplementedError("启动器后台输入不支持鼠标拖动")

    def mouse_scroll(self, count, direction=-1, pause=True):
        raise NotImplementedError("启动器后台输入不支持鼠标滚轮")

    def press_key(self, key, wait_time=0.2):
        raise NotImplementedError("启动器后台输入不支持键盘按键")

    def press_key_down(self, key):
        raise NotImplementedError("启动器后台输入不支持键盘按键")

    def press_key_up(self, key):
        raise NotImplementedError("启动器后台输入不支持键盘按键")

    def secretly_press_key(self, key, wait_time=0.2):
        raise NotImplementedError("启动器后台输入不支持键盘按键")

    def press_mouse(self, wait_time=0.2):
        raise NotImplementedError("启动器后台输入不支持无坐标点击")

    def secretly_write(self, text, interval=0.1):
        raise NotImplementedError("启动器后台输入不支持文本输入")


class LauncherAutomation:
    """启动器自动化管理类：优先使用 Windows UIA 读取 CEF DOM 并后台点击，失败时回退 PrintWindow 后台截图 + OCR。"""

    def __init__(
        self,
        window_title,
        logger: Optional[Logger] = None,
        *,
        hwnd_resolver: Optional[Callable[[], Optional[int]]] = None,
        process_name: Optional[str] = None,
        win32_api: Optional[Win32LauncherApi] = None,
        uia_client: Optional[Win32UiaClient] = None,
    ):
        """
        :param window_title: 启动器窗口的标题。
        :param logger: 用于记录日志的 Logger 对象，可选参数。
        :param hwnd_resolver: 可选的窗口句柄定位回调（例如 LauncherController.get_window_handle）。
        :param process_name: 可选的进程名过滤（例如 "HYP"），在未传入 hwnd_resolver 时避免误匹配同名窗口。
        """
        self.window_title = window_title
        self.logger = logger
        self.process_name = process_name
        self._hwnd_resolver = hwnd_resolver
        self._win32 = win32_api or Win32LauncherApi(logger)
        self._uia = uia_client or Win32UiaClient(logger)
        self.screenshot = None
        self.screenshot_pos = (0, 0, 0, 0)
        self.screenshot_scale_factor = 1.0
        self.ocr_result = []
        self.matched_text = None
        self._last_uia_match: Optional[LauncherUiaMatch] = None
        self._last_uia_ready: bool = False
        self._init_input()
        self.img_cache = {}

    def resolve_hwnd(self) -> Optional[int]:
        """定位当前启动器顶层窗口句柄。"""
        resolver = getattr(self, "_hwnd_resolver", None)
        if resolver is not None:
            return resolver()
        win32_api = getattr(self, "_win32", None)
        if win32_api is None:
            win32_api = Win32LauncherApi(getattr(self, "logger", None))
            self._win32 = win32_api
        return win32_api.find_window(getattr(self, "window_title", ""), getattr(self, "process_name", None))

    def resolve_target_hwnd(self, top_hwnd: Optional[int] = None) -> Optional[int]:
        """定位启动器用于接收消息与读取 UIA 的渲染子窗口（无 CEF 子窗口时回退顶层窗口）。"""
        top = self.resolve_hwnd() if top_hwnd is None else top_hwnd
        if not top:
            return None
        return self._win32.find_render_hwnd(top) or top

    def _init_input(self):
        """初始化输入处理器，绑定 pause_guard 暂停卡点。

        米哈游启动器 / HoYoPlay 始终是本地 Windows 桌面窗口，独立于游戏的本地/云游戏/ADB 后端，
        统一使用面向 CEF 子窗口的专用后台输入，不借用游戏控制器。
        """
        win32_api = getattr(self, "_win32", None)
        if win32_api is None:
            win32_api = Win32LauncherApi(getattr(self, "logger", None))
            self._win32 = win32_api
        resolver = getattr(self, "resolve_hwnd", None)
        if resolver is None:
            resolver = lambda: None
        self.input_handler = LauncherBackgroundInput(resolver, win32_api, getattr(self, "logger", None))
        self.mouse_click = pause_guard(self.input_handler.mouse_click)
        self.mouse_down = pause_guard(self.input_handler.mouse_down)
        self.mouse_up = pause_guard(self.input_handler.mouse_up)
        self.mouse_move = pause_guard(self.input_handler.mouse_move)
        self.mouse_scroll = pause_guard(self.input_handler.mouse_scroll)
        self.press_key = pause_guard(self.input_handler.press_key)
        self.press_key_down = pause_guard(self.input_handler.press_key_down)
        self.press_key_up = pause_guard(self.input_handler.press_key_up)
        self.secretly_press_key = pause_guard(self.input_handler.secretly_press_key)
        self.press_mouse = pause_guard(self.input_handler.press_mouse)
        self.secretly_write = pause_guard(self.input_handler.secretly_write)

    def take_screenshot(self, crop=(0, 0, 1, 1)):
        """仅使用 PrintWindow 后台捕获启动器窗口客户区，绝不回退桌面截屏。"""
        top_hwnd = self.resolve_hwnd()
        if not top_hwnd:
            return None
        result = self._win32.capture_window(top_hwnd, crop=crop)
        if not result:
            return None
        self.screenshot, self.screenshot_pos, self.screenshot_scale_factor = result
        return result

    def capture_notification_screenshot(self):
        """为通知获取一张干净的启动器后台截图；窗口最小化或不可用时返回 None，避免泄露桌面画面。"""
        result = self.take_screenshot((0, 0, 1, 1))
        return result[0] if result else None

    def find_text_uia(self, target, *, include=False, crop=(0, 0, 1, 1)) -> Optional[LauncherUiaMatch]:
        """优先通过 Windows UIA 读取启动器 CEF DOM 节点，兼容被遮挡与最小化状态。"""
        self._last_uia_ready = False
        top_hwnd = self.resolve_hwnd()
        if not top_hwnd:
            return None
        target_hwnd = self._win32.find_render_hwnd(top_hwnd) or top_hwnd
        geometry = self._win32.get_client_geometry(target_hwnd)
        if geometry is None:
            return None
        client_origin, client_size = geometry
        elements = self._uia.snapshot_elements(target_hwnd, top_hwnd=top_hwnd, client_size=client_size)
        if not elements:
            return None
        # 仅当 UIA 返回有效多节点 DOM 树（排除未激活时的单节点 Chrome Legacy Window）时才视为健康可用。
        self._last_uia_ready = len(elements) > 1
        return select_best_match(
            elements,
            normalize_targets(target),
            include=bool(include),
            crop=crop,
            client_origin=client_origin,
            client_size=client_size,
            top_hwnd=top_hwnd,
            target_hwnd=target_hwnd,
        )

    def has_dialog(self) -> bool:
        """检查启动器内当前是否打开了前端模态对话框（如更新弹窗、预下载确认框）。"""
        top_hwnd = self.resolve_hwnd()
        if not top_hwnd:
            return False
        target_hwnd = self._win32.find_render_hwnd(top_hwnd) or top_hwnd
        geometry = self._win32.get_client_geometry(target_hwnd)
        if geometry is None:
            return False
        _, client_size = geometry
        elements = self._uia.snapshot_elements(target_hwnd, top_hwnd=top_hwnd, client_size=client_size)
        return has_dialog_element(elements)

    def wait_for_ready(self, targets, timeout: float = 20.0, poll_interval: float = 0.5, *, crop=(0, 0, 1, 1), include=False) -> bool:
        """等待启动器前端页面加载出任意预期文案（暂停期间不计入超时）。"""
        deadline = time.monotonic() + max(0.0, float(timeout))
        while True:
            before_pause = time.monotonic()
            pause_ctl.checkpoint()
            deadline += time.monotonic() - before_pause
            if self.find_element(targets, "text", crop=crop, include=include):
                return True
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            time.sleep(min(poll_interval, remaining))

    def calculate_positions(self, template, max_loc, relative):
        try:
            channels, width, height = template.shape[::-1]
        except Exception:
            width, height = template.shape[::-1]

        scale_factor = self.screenshot_scale_factor if not relative else 1
        top_left = (int(max_loc[0] / scale_factor) + self.screenshot_pos[0] * (not relative),
                    int(max_loc[1] / scale_factor) + self.screenshot_pos[1] * (not relative))
        bottom_right = (top_left[0] + int(width / scale_factor), top_left[1] + int(height / scale_factor))
        return top_left, bottom_right

    def find_image_element(self, target, threshold, scale_range, relative=False, cacheable=True):
        try:
            if cacheable and target in self.img_cache:
                mask = self.img_cache[target]['mask']
                template = self.img_cache[target]['template']
            else:
                mask = ImageUtils.read_template_with_mask(target)
                template = ImageUtils.read_image(target)
                if template is None:
                    raise ValueError(f"读取图片失败：{target}")
                if cacheable:
                    self.img_cache[target] = {'mask': mask, 'template': template}
            screenshot = cv2.cvtColor(np.array(self.screenshot), cv2.COLOR_BGR2RGB)
            if mask is not None:
                matchVal, matchLoc = ImageUtils.scale_and_match_template(screenshot, template, threshold, scale_range, mask)
            else:
                matchVal, matchLoc = ImageUtils.scale_and_match_template(screenshot, template, threshold, scale_range)

            if self.logger:
                self.logger.debug(f"目标图片：{target.replace('./assets/images/', '')} 相似度：{matchVal:.2f} 匹配阈值：{threshold}")

            if mask is not None:
                if not math.isinf(matchVal) and (threshold is None or matchVal <= threshold):
                    top_left, bottom_right = self.calculate_positions(template, matchLoc, relative)
                    return top_left, bottom_right, matchVal
            else:
                if not math.isinf(matchVal) and (threshold is None or matchVal >= threshold):
                    top_left, bottom_right = self.calculate_positions(template, matchLoc, relative)
                    return top_left, bottom_right, matchVal
        except Exception as e:
            if self.logger:
                self.logger.error(f"寻找图片出错：{e}")
        return None, None, None

    def generate_black_white_map(self, pixel_bgr):
        screenshot = cv2.cvtColor(np.array(self.screenshot), cv2.COLOR_BGR2RGB)
        bw_map = np.zeros(screenshot.shape[:2], dtype=np.uint8)
        bw_map[np.sum((screenshot - pixel_bgr) ** 2, axis=-1) <= 800] = 255
        return bw_map

    def find_image_and_count(self, target, threshold, pixel_bgr):
        try:
            template = ImageUtils.read_image(target, cv2.IMREAD_GRAYSCALE)
            if template is None:
                raise ValueError(f"读取图片失败：{target}")
            bw_map = self.generate_black_white_map(pixel_bgr)
            return ImageUtils.count_template_matches(bw_map, template, threshold)
        except Exception as e:
            if self.logger:
                self.logger.error(f"寻找图片并计数出错：{e}")
            return None

    def find_image_with_multiple_targets(self, target, threshold, scale_range, relative=False):
        try:
            template = ImageUtils.read_image(target, cv2.IMREAD_GRAYSCALE)
            if template is None:
                raise ValueError(f"读取图片失败：{target}")
            screenshot = cv2.cvtColor(np.array(self.screenshot), cv2.COLOR_BGR2GRAY)
            matches = ImageUtils.scale_and_match_template_with_multiple_targets(screenshot, template, threshold, scale_range)
            if len(matches) == 0:
                return []
            new_matches = []
            for match in matches:
                top_left, bottom_right = self.calculate_positions(template, match, relative)
                new_matches.append((top_left, bottom_right))
            return new_matches
        except Exception as e:
            if self.logger:
                self.logger.error(f"寻找图片出错：{e}")
            return []

    def calculate_text_position(self, box, relative):
        top_left_relative = (int(box[0][0] / self.screenshot_scale_factor), int(box[0][1] / self.screenshot_scale_factor))
        bottom_right_relative = (int(box[2][0] / self.screenshot_scale_factor), int(box[2][1] / self.screenshot_scale_factor))

        if not relative:
            top_left = (top_left_relative[0] + self.screenshot_pos[0], top_left_relative[1] + self.screenshot_pos[1])
            bottom_right = (bottom_right_relative[0] + self.screenshot_pos[0], bottom_right_relative[1] + self.screenshot_pos[1])
        else:
            top_left = top_left_relative
            bottom_right = bottom_right_relative

        return top_left, bottom_right

    def is_text_match(self, text, targets, include):
        cleaned = (text or "").strip()
        if include:
            for target in targets:
                if target in cleaned:
                    return True, target
            return False, None
        else:
            return (cleaned in targets, cleaned if cleaned in targets else None)

    def search_text_in_ocr_results(self, targets, include, relative):
        for box, (text, confidence) in self.ocr_result:
            match, matched_text = self.is_text_match(text, targets, include)
            if match:
                self.matched_text = matched_text
                if self.logger:
                    self.logger.debug(f"目标文字：{matched_text} 相似度：{confidence:.2f}")
                return self.calculate_text_position(box, relative)
        if self.logger:
            self.logger.debug(f"目标文字：{', '.join(targets)} 未找到匹配文字")
        return None, None

    def perform_ocr(self):
        try:
            self.ocr_result = ocr.recognize_multi_lines(np.array(self.screenshot))
            if not self.ocr_result:
                if self.logger:
                    self.logger.debug("未识别出任何文字")
                self.ocr_result = []
        except Exception as e:
            if self.logger:
                self.logger.error(f"OCR识别失败：{e}")
            self.ocr_result = []

    def find_text_element(self, target, include, need_ocr=True, relative=False):
        target_texts = [target] if isinstance(target, str) else list(target)
        if need_ocr:
            self.perform_ocr()
        return self.search_text_in_ocr_results(target_texts, include, relative)

    def calculate_text_position2(self, pos):
        top_left = (int(pos[0][0] / self.screenshot_scale_factor) + self.screenshot_pos[0],
                    int(pos[0][1] / self.screenshot_scale_factor) + self.screenshot_pos[1])
        bottom_right = (int(pos[2][0] / self.screenshot_scale_factor) + self.screenshot_pos[0],
                        int(pos[2][1] / self.screenshot_scale_factor) + self.screenshot_pos[1])
        return top_left, bottom_right

    def is_position_matched(self, target_pos, source_pos, position):
        dx = target_pos[0][0] - source_pos[0]
        dy = target_pos[0][1] - source_pos[1]
        if position == 'bottom_right':
            return dx > 0 and dy > 0
        elif position == 'top_left':
            return dx < 0 and dy < 0
        elif position == 'bottom_left':
            return dx < 0 and dy > 0
        elif position == 'top_right':
            return dx > 0 and dy < 0
        return False

    def find_target_near_source(self, target, include, source_pos, position):
        target_texts = [target] if isinstance(target, str) else list(target)
        min_distance = float('inf')
        target_pos = None
        for box in self.ocr_result:
            text, _ = box[1]
            match, matched_text = self.is_text_match(text, target_texts, include)
            if match:
                pos = box[0]
                if self.is_position_matched(pos, source_pos, position):
                    distance = math.sqrt((pos[0][0] - source_pos[0]) ** 2 + (pos[0][1] - source_pos[1]) ** 2)
                    if self.logger:
                        self.logger.debug(f"目标文字：{matched_text} 距离：{distance}")
                    if distance < min_distance:
                        self.matched_text = matched_text
                        min_distance = distance
                        target_pos = pos
        if target_pos is None:
            if self.logger:
                self.logger.debug(f"目标文字：{', '.join(target_texts)} 未找到匹配文字")
            return None, None
        return self.calculate_text_position2(target_pos)

    def find_source_position(self, source, source_type, include):
        if source_type == 'text':
            for box in self.ocr_result:
                text, confidence = box[1]
                match, _ = self.is_text_match(text, [source], include)
                if match:
                    if self.logger:
                        self.logger.debug(f"目标文字：{source} 相似度：{confidence:.2f}")
                    return box[0][0]
        elif source_type == 'image':
            top_left, _, _ = self.find_image_element(source, 0.7, None, True)
            return top_left
        return None

    def find_min_distance_text_element(self, target, source, source_type, include, need_ocr=True, position='bottom_right'):
        if need_ocr:
            self.perform_ocr()
        source_pos = self.find_source_position(source, source_type, include)
        if source_pos is None:
            if self.logger:
                self.logger.debug(f"目标内容：{source.replace('./assets/images/', '')} 未找到")
            return None, None
        return self.find_target_near_source(target, include, source_pos, position)

    def calculate_click_position(self, coordinates, offset=(0, 0)):
        (left, top), (right, bottom) = coordinates
        x = (left + right) // 2 + offset[0]
        y = (top + bottom) // 2 + offset[1]
        return x, y

    def find_element(
        self,
        target,
        find_type,
        threshold=None,
        max_retries=1,
        crop=(0, 0, 1, 1),
        take_screenshot=True,
        relative=False,
        scale_range=None,
        include=None,
        need_ocr=True,
        source=None,
        source_type=None,
        pixel_bgr=None,
        position="bottom_right",
        retry_delay: float = 1.0,
        use_uia: bool = True,
    ):
        self._last_uia_match = None
        take_screenshot = take_screenshot and need_ocr
        max_retries = 1 if not take_screenshot else max_retries
        for i in range(max_retries):
            pause_ctl.checkpoint()
            if find_type == 'text' and take_screenshot and use_uia and not relative:
                uia_match = self.find_text_uia(target, include=bool(include), crop=crop)
                if uia_match is not None:
                    self._last_uia_match = uia_match
                    self.matched_text = uia_match.matched_text
                    if self.logger:
                        self.logger.debug(
                            f"启动器 UIA 命中：{uia_match.matched_text} 控件={uia_match.element.control_type} "
                            f"区域={uia_match.coordinates}"
                        )
                    return uia_match.coordinates
                if self._last_uia_ready:
                    if self.logger:
                        self.logger.debug(f"启动器 UIA 未找到目标文字：{', '.join(normalize_targets(target))}（DOM 已就绪，跳过冗余 OCR）")
                    if i < max_retries - 1:
                        time.sleep(retry_delay)
                    continue

            if take_screenshot:
                screenshot_result = self.take_screenshot(crop)
                if not screenshot_result:
                    if i < max_retries - 1:
                        time.sleep(retry_delay)
                    continue
            if find_type in ['image', 'image_threshold', 'text', 'min_distance_text', 'crop']:
                if find_type in ['image', 'image_threshold']:
                    top_left, bottom_right, image_threshold = self.find_image_element(target, threshold, scale_range, relative)
                elif find_type == 'text':
                    top_left, bottom_right = self.find_text_element(target, include, need_ocr, relative)
                elif find_type == 'min_distance_text':
                    top_left, bottom_right = self.find_min_distance_text_element(target, source, source_type, include, need_ocr, position)
                elif find_type == 'crop':
                    top_left = (int(target[0] * self.screenshot.width) + self.screenshot_pos[0], int(target[1] * self.screenshot.height) + self.screenshot_pos[1])
                    bottom_right = (int((target[0] + target[2]) * self.screenshot.width) + self.screenshot_pos[0], int((target[1] + target[3]) * self.screenshot.height) + self.screenshot_pos[1])
                if top_left and bottom_right:
                    if find_type == 'image_threshold':
                        return image_threshold
                    return top_left, bottom_right
            elif find_type in ['image_count']:
                return self.find_image_and_count(target, threshold, pixel_bgr)
            elif find_type in ['image_with_multiple_targets']:
                return self.find_image_with_multiple_targets(target, threshold, scale_range, relative)
            else:
                raise ValueError("错误的类型")

            if i < max_retries - 1:
                time.sleep(retry_delay)
        return None

    def click_element_with_pos(self, coordinates, offset=(0, 0), action="click", cnt=1):
        x, y = self.calculate_click_position(coordinates, offset)
        action_map = {
            "click": self.mouse_click,
            "down": self.mouse_down,
            "move": self.mouse_move,
        }

        if action not in action_map:
            raise ValueError(f"未知的动作类型： {action}")

        succeeded = True
        for _ in range(cnt):
            result = action_map[action](x, y)
            if result is False:
                succeeded = False
        return succeeded

    def click_match(self, coordinates, offset=(0, 0), action="click", cnt=1) -> bool:
        """执行后台点击；若坐标投递失败且该坐标来自最近一次 UIA 命中，则回退 LegacyIAccessible.DoDefaultAction()。"""
        clicked = self.click_element_with_pos(coordinates, offset, action, cnt)
        if clicked:
            return True
        if (
            self._last_uia_match is not None
            and action == "click"
            and offset == (0, 0)
            and cnt == 1
            and self._last_uia_match.coordinates == coordinates
        ):
            pause_ctl.checkpoint()
            return self._uia.do_default_action_for_match(self._last_uia_match)
        return False

    def click_element(
        self,
        target,
        find_type,
        threshold=None,
        max_retries=1,
        crop=(0, 0, 1, 1),
        take_screenshot=True,
        relative=False,
        scale_range=None,
        include=None,
        need_ocr=True,
        source=None,
        source_type=None,
        pixel_bgr=None,
        position="bottom_right",
        offset=(0, 0),
        action="click",
        retry_delay: float = 1.0,
        use_uia: bool = True,
    ):
        coordinates = self.find_element(
            target, find_type, threshold, max_retries, crop, take_screenshot, relative,
            scale_range, include, need_ocr, source, source_type, pixel_bgr, position, retry_delay,
            use_uia=use_uia,
        )
        if not coordinates:
            return False
        return self.click_match(coordinates, offset, action)

    def get_single_line_text(self, crop=(0, 0, 1, 1), blacklist=None, max_retries=3, retry_delay=0.0):
        for i in range(max_retries):
            if not self.take_screenshot(crop):
                if retry_delay > 0 and i < max_retries - 1:
                    time.sleep(retry_delay)
                continue
            ocr_result = ocr.recognize_single_line(np.array(self.screenshot), blacklist)
            if ocr_result:
                return ocr_result[0]
            if retry_delay > 0 and i < max_retries - 1:
                time.sleep(retry_delay)
        if self.logger:
            self.logger.debug("OCR未识别到任何文字")
        return None
