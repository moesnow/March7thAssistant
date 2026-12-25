import sys
import threading
import time
import math
from contextlib import contextmanager
from contextvars import ContextVar
import cv2
import numpy as np
from PIL import Image

from .background_input import GameWindowLost
from .screenshot import Screenshot
from .debug_overlay import get_debug_overlay, DebugOverlay
from .input_base import input_deadline, input_deadline_reached
from utils.logger.logger import Logger
from typing import Optional
from utils.singleton import SingletonMeta
from utils.image_utils import ImageUtils
from utils.pause import pause_ctl, pause_guard
from module.game import get_game_controller
from module.game.adb_transport import AdbError
from module.game.cloud_errors import WebCloudError
from module.localization import tr
from module.ocr import ocr
from module.config import cfg
from module.config.platform import (
    InvalidGameConnection, TouchProfileInputError, get_control_backend, get_ui_profile, is_touch_device,
)


_screenshot_retry_timeout = ContextVar("screenshot_retry_timeout", default=60.0)
_STALE_CLICK_SCREENSHOT_AGE = 15.0
_FOCUS_RECOVERY_GRACE_SECONDS = 6.0
_TOUCH_UNSUPPORTED_INPUTS = (
    "press_key", "press_key_down", "press_key_up", "secretly_press_key", "press_mouse", "mouse_scroll",
)
_INPUT_METHODS = ("mouse_click", "mouse_down", "mouse_up", "mouse_move", "mouse_park", "mouse_drag",
                  "secretly_write") + _TOUCH_UNSUPPORTED_INPUTS


def _reject_touch_input(name):
    def reject(*args, **kwargs):
        raise TouchProfileInputError(name)

    return reject


def _mobile_adapter():
    """延迟加载 PlayCover PC-UI 适配模块；安卓精简包和未启用时返回 None。"""
    if sys.platform == "android" or hasattr(sys, "getandroidapilevel"):
        return None
    try:
        from module import mobile
    except ImportError:
        return None
    return mobile if mobile.is_mobile() else None


@contextmanager
def screenshot_retry_timeout(timeout: float):
    """临时调整当前执行上下文的截图重试时限，退出后恢复原值。"""
    token = _screenshot_retry_timeout.set(max(0.0, float(timeout)))
    try:
        yield
    finally:
        _screenshot_retry_timeout.reset(token)


class Automation(metaclass=SingletonMeta):
    """
    自动化管理类，用于管理与游戏窗口相关的自动化操作。
    """

    def __init__(self, window_title, logger: Optional[Logger] = None):
        """
        :param window_title: 游戏窗口的标题。
        :param logger: 用于记录日志的Logger对象，可选参数。
        """
        self.window_title = window_title
        self.logger = logger
        self.screenshot = None
        self._last_screenshot_at = None
        self._screenshot_seq = 0
        self.last_click_status = None
        self.input_handler = None
        self.connection = None
        try:
            self._init_input()
        except InvalidGameConnection:
            # 设置页可以先打开并修复配置，实际发出输入前仍须解析有效连接。
            pass
        self.img_cache = {}
        self._stats_lock = threading.Lock()
        self.template_match_time = 0.0
        self.template_match_count = 0
        self._debug_overlay = None
        self._debug_initialized = False

    def reset_match_stats(self):
        """重置模板匹配耗时与次数统计。"""
        lock = getattr(self, "_stats_lock", None)
        if lock is None:
            self.template_match_time = 0.0
            self.template_match_count = 0
            return
        with lock:
            self.template_match_time = 0.0
            self.template_match_count = 0

    def _record_template_match(self, elapsed: float):
        lock = getattr(self, "_stats_lock", None)
        if lock is None:
            self.template_match_time = getattr(self, "template_match_time", 0.0) + max(0.0, elapsed)
            self.template_match_count = getattr(self, "template_match_count", 0) + 1
            return
        with lock:
            self.template_match_time += max(0.0, elapsed)
            self.template_match_count += 1

    def __getattr__(self, name):
        if name in _INPUT_METHODS and self.__dict__.get("input_handler") is None:
            self._init_input()
            return self.__dict__[name]
        raise AttributeError(name)

    def _init_input(self):
        """
        初始化输入处理器，将输入操作如点击、移动等绑定至实例变量。

        支持的输入操作经过暂停卡点。不支持的操作立即报错。
        """
        profile = get_ui_profile(cfg).name
        backend = get_control_backend(cfg)
        previous = getattr(self, 'input_handler', None)
        if previous is not None and callable(getattr(previous, 'close', None)):
            previous.close()
        self.input_handler = get_game_controller().get_input_handler()

        for name in _INPUT_METHODS:
            if profile == "touch_720" and name in _TOUCH_UNSUPPORTED_INPUTS:
                method = _reject_touch_input(name)
            else:
                method = pause_guard(getattr(self.input_handler, name))
            setattr(self, name, method)
        self.connection = backend, profile

    def close_input(self):
        if self.input_handler is not None:
            self.input_handler.close()

    def reload_connection(self):
        self.shutdown_debug()
        self.window_title = cfg.get_value('game_title_name')
        self.screenshot = None
        self.ocr_result = []
        self._init_input()

    def _is_debug_enabled(self):
        """检查调试模式是否启用。"""
        if sys.platform != 'win32':
            return False
        if not bool(cfg.get_value('debug_mode_enable', False)):
            return False
        backend = get_control_backend(cfg)
        return backend == 'local' or (backend == 'cloud' and not cfg.get_value('browser_headless_enable', False))

    def _ensure_debug_overlay(self):
        """确保调试叠加层已初始化并显示。"""
        if not self._is_debug_enabled():
            return
        if not self._debug_initialized:
            self._debug_overlay = get_debug_overlay()
            self._debug_overlay.show_overlay()
            self._debug_initialized = True

    def _debug_clear(self):
        """清除调试叠加层上的所有矩形框。"""
        if not self._debug_initialized or self._debug_overlay is None:
            return
        self._debug_overlay.clear_rects()

    def _debug_draw_rect(self, top_left, bottom_right, color=None, label=None):
        """在调试叠加层上绘制一个矩形框。

        :param top_left: 左上角坐标 (x, y)。
        :param bottom_right: 右下角坐标 (x, y)。
        :param color: QColor 颜色，默认绿色。
        :param label: 可选标签文字。
        """
        if not self._debug_initialized or self._debug_overlay is None:
            return
        if top_left is None or bottom_right is None:
            return
        self._ensure_debug_overlay()
        # 如果标签是图片路径，只取文件名
        if label and isinstance(label, str) and ('/' in label or '\\' in label):
            import os
            label = os.path.basename(label)
        self._debug_overlay.add_rect(
            top_left[0], top_left[1],
            bottom_right[0], bottom_right[1],
            color=color,
            label=label,
        )

    def _debug_draw_crop_region(self, crop):
        """在调试叠加层上高亮显示截图裁剪区域。"""
        if not self._debug_initialized or self._debug_overlay is None:
            return
        if self.screenshot_pos is None:
            return
        # screenshot_pos 格式: (abs_left, abs_top, scaled_width, scaled_height)
        # 其中 scaled_width/height 已乘以 screenshot_scale_factor，高分辨率下被缩小
        # 绘制时需要还原为屏幕实际像素尺寸
        if self.screenshot_scale_factor and self.screenshot_scale_factor != 0:
            actual_w = int(self.screenshot_pos[2] / self.screenshot_scale_factor)
            actual_h = int(self.screenshot_pos[3] / self.screenshot_scale_factor)
        else:
            actual_w = self.screenshot_pos[2]
            actual_h = self.screenshot_pos[3]
        x1 = self.screenshot_pos[0]
        y1 = self.screenshot_pos[1]
        x2 = x1 + actual_w
        y2 = y1 + actual_h
        self._debug_draw_rect((x1, y1), (x2, y2), color=DebugOverlay.COLOR_CYAN, label='crop')

    def _get_debug_color(self, find_type):
        """根据查找类型返回对应的调试颜色。"""
        color_map = {
            'image': DebugOverlay.COLOR_GREEN,
            'image_threshold': DebugOverlay.COLOR_YELLOW,
            'text': DebugOverlay.COLOR_BLUE,
            'min_distance_text': DebugOverlay.COLOR_MAGENTA,
            'hsv': DebugOverlay.COLOR_ORANGE,
            'yolo': DebugOverlay.COLOR_RED,
            'image_with_multiple_targets': DebugOverlay.COLOR_GREEN,
            'yolo_with_multiple_targets': DebugOverlay.COLOR_RED,
        }
        return color_map.get(find_type, DebugOverlay.COLOR_GREEN)

    def calculate_crop_with_pos(self, left_top, size):
        """
        通过大小和左上角位置计算出 take_screenshot 所需的 crop 参数。
        :param left_top: 左上角坐标，格式为(x, y)。
        :param size: 截图的大小，格式为(width, height)。
        温馨提示: 下加上减，左减右加
        """
        left, top, width, height = Screenshot.get_window_region(
            Screenshot.get_window(self.window_title)
        )
        return (
            (left_top[0] - left) / width,
            (left_top[1] - top) / height,
            (size[0]) / width,
            (size[1]) / height,
        )

    @pause_guard
    def take_screenshot(self, crop=(0, 0, 1, 1), use_background_screenshot=None, prefer_frame_screenshot=True):
        """
        捕获游戏窗口的截图。
        :param crop: 截图的裁剪区域，格式为(x1, y1, x2, y2)，默认为全屏。
        :return: 成功时返回截图及其位置和缩放因子，失败时抛出异常。
        """
        start_time = time.monotonic()
        timeout = _screenshot_retry_timeout.get()
        deadline = start_time + timeout
        backend = get_control_backend(cfg)
        touch_device = is_touch_device(backend)
        controller = None
        recovery_epoch = None
        if touch_device and timeout > 0:
            try:
                controller = get_game_controller(backend)
            except Exception:
                controller = None
            epoch = getattr(controller, "focus_recovery_epoch", None)
            if type(epoch) is int:
                recovery_epoch = epoch
        recovery_grace_applied = False
        stale_retry_applied = False
        stale_retry_pending = False
        while True:
            if touch_device:
                pause_ctl.checkpoint()
            epoch = getattr(controller, "stale_frame_discard_epoch", None)
            attempt_stale_epoch = epoch if type(epoch) is int else None
            handler = getattr(self, 'input_handler', None)
            background = getattr(handler, 'is_background', False) is True
            if background:
                # 窗口暂时不可用（最小化、重建等）时等待恢复，与前台截图找不到窗口时的重试时限一致；
                # 游戏进程已退出或超时则抛出写明原因的异常。
                handler.wait_for_window(max(0.0, deadline - time.monotonic()))
            try:
                options = {"capture_deadline": deadline} if touch_device else {}
                result = Screenshot.take_screenshot(
                    self.window_title,
                    crop=crop,
                    use_background_screenshot=use_background_screenshot,
                    prefer_frame_screenshot=prefer_frame_screenshot,
                    require_background=background,
                    **options,
                )
                if result:
                    self.screenshot, self.screenshot_pos, self.screenshot_scale_factor = result
                    self.relative_shift = (
                        (self.screenshot_pos[0] - round(1920 * crop[0]),
                         self.screenshot_pos[1] - round(1080 * crop[1]))
                        if _mobile_adapter() is not None
                        else (0, 0)
                    )
                    self._last_screenshot_at = time.monotonic()
                    self._screenshot_seq = getattr(self, "_screenshot_seq", 0) + 1
                    # 调试模式：清除上一帧的矩形框，并显示裁剪区域
                    if self._is_debug_enabled():
                        self._ensure_debug_overlay()
                        self._debug_clear()
                        if crop != (0, 0, 1, 1):
                            self._debug_draw_crop_region(crop)
                    return result
                elif timeout > 0 and not touch_device:
                    self.logger.error("截图失败：未能获取游戏窗口画面" if background else "截图失败：没有找到游戏窗口")
            except (AdbError, GameWindowLost, WebCloudError):
                raise
            except Exception as e:
                if timeout <= 0:
                    raise RuntimeError(f"截图失败：{e}") from e
                self.logger.error(f"截图失败：{e}")
            now = time.monotonic()
            remaining = deadline - now
            if (not recovery_grace_applied and recovery_epoch is not None
                    and getattr(controller, "focus_recovery_epoch", None) != recovery_epoch):
                recovery_grace_applied = True
                grace_deadline = now + _FOCUS_RECOVERY_GRACE_SECONDS
                from .input_base import input_deadline
                op_deadline = input_deadline.get()
                if op_deadline is not None:
                    grace_deadline = min(grace_deadline, op_deadline)
                if grace_deadline > deadline:
                    deadline = grace_deadline
                    # 补采期间发生焦点恢复时，也保留完整的接帧窗口。
                    stale_retry_pending = False
                    continue
            if (remaining <= 0 and not stale_retry_applied and attempt_stale_epoch is not None
                    and getattr(controller, "stale_frame_discard_epoch", None) != attempt_stale_epoch):
                # 本轮冻结前的缓冲帧已被丢弃，只即时补采一次，再次失败便结束本次截图。
                stale_retry_applied = True
                stale_retry_pending = True
                deadline = now + min(timeout, 2.0)
                continue
            if stale_retry_pending or remaining <= 0:
                if backend == "playcover":
                    from module.game.playcover_transport import PlayCoverError
                    raise PlayCoverError("frame_timeout", tr("PlayCover 截图超时，未取得可用的游戏画面"))
                if touch_device:
                    raise AdbError("frame_timeout", tr("ADB 截图超时，未取得可用的游戏画面"))
                raise RuntimeError("截图超时")
            time.sleep(min(1, remaining))

    def calculate_positions(self, template, max_loc, relative):
        """
        计算匹配位置。
        :param template: 模板图片。
        :param max_loc: 最佳匹配位置。
        :param relative: 是否返回相对位置。
        :return: 匹配位置的顶点坐标和相似度。
        """
        try:
            channels, width, height = template.shape[::-1]
        except:
            width, height = template.shape[::-1]

        scale_factor = self.screenshot_scale_factor if not relative else 1
        top_left = (int(max_loc[0] / scale_factor) + self.screenshot_pos[0] * (not relative),
                    int(max_loc[1] / scale_factor) + self.screenshot_pos[1] * (not relative))
        bottom_right = (top_left[0] + int(width / scale_factor), top_left[1] + int(height / scale_factor))
        return top_left, bottom_right

    @pause_guard
    def find_image_element(self, target, threshold, scale_range, relative=False, cacheable=True, _alternative=False):
        """
        查找图像元素。
        :param target: 目标图像路径。
        :param threshold: 相似度阈值。
        :param scale_range: 缩放范围。
        :param relative: 是否返回相对位置。
        :return: 最佳匹配位置和相似度。
        """
        profile = get_ui_profile(cfg)
        target = profile.resolve_image_path(target)
        if profile.name == "touch_720":
            scale_range = None
        adapter = _mobile_adapter()
        if adapter is not None:
            badge = adapter.badge_config(target)
            if badge is not None:
                return self.find_mobile_badge_element(target, badge, relative)
            alternatives = [] if _alternative else adapter.template_alternatives(target)
            if alternatives:
                for candidate in [None, *alternatives]:
                    result = self.find_image_element(
                        target if candidate is None else candidate,
                        threshold,
                        scale_range,
                        relative,
                        cacheable,
                        _alternative=candidate is None,
                    )
                    if result[0] is not None:
                        return result
                return None, None, None
            try:
                screenshot = cv2.cvtColor(np.array(self.screenshot), cv2.COLOR_BGR2RGB)
                best = None
                input_threshold = threshold
                for mobile_scale in adapter.template_scales(target):
                    cache_key = target if mobile_scale == 1.0 else (target, mobile_scale)
                    if cacheable and cache_key in self.img_cache:
                        mask = self.img_cache[cache_key]['mask']
                        template = self.img_cache[cache_key]['template']
                    else:
                        mask = adapter.read_template_mask(target, mobile_scale)
                        template = adapter.read_template(target, scale=mobile_scale)
                        if template is None:
                            raise ValueError(f"读取图片失败：{target}")
                        if cacheable:
                            self.img_cache[cache_key] = {'mask': mask, 'template': template}
                    if template.shape[0] > screenshot.shape[0] or template.shape[1] > screenshot.shape[1]:
                        continue
                    scaled_threshold = adapter.template_threshold(target, input_threshold, mask is not None, mobile_scale)
                    match_started = time.monotonic()
                    if mask is not None:
                        matchVal, matchLoc = adapter.match_with_mask(screenshot, template, mask)
                        scaled_threshold = adapter.mask_threshold(target)
                        mask = None
                        better = best is None or matchVal > best[0]
                    else:
                        matchVal, matchLoc = ImageUtils.scale_and_match_template(screenshot, template, scaled_threshold, scale_range)
                        better = best is None or matchVal > best[0]
                    self._record_template_match(time.monotonic() - match_started)
                    if better:
                        best = (matchVal, matchLoc, mask, template, scaled_threshold, mobile_scale)
                    if mask is None and scaled_threshold is not None and matchVal >= scaled_threshold:
                        break
                if best is None:
                    return None, None, None
                matchVal, matchLoc, mask, template, threshold, mobile_scale = best
                if threshold is not None and threshold >= 0.6 and matchVal >= threshold:
                    adapter.learn_scale(target, mobile_scale)

                self.logger.debug(f"目标图片：{target.replace('./assets/images/', '')} 相似度：{matchVal:.2f} 匹配阈值：{threshold}")

                if mask is not None:
                    if not math.isinf(matchVal) and (threshold is None or matchVal <= threshold):
                        top_left, bottom_right = self.calculate_positions(template, matchLoc, relative)
                        return top_left, bottom_right, matchVal
                else:
                    if not math.isinf(matchVal) and (threshold is None or matchVal >= threshold):
                        if adapter.rejected_by_color(target, screenshot, self.calculate_positions(template, matchLoc, True)):
                            self.logger.debug(f"目标图片：{target.replace('./assets/images/', '')} 颜色不符 视为不匹配")
                            return None, None, None
                        top_left, bottom_right = self.calculate_positions(template, matchLoc, relative)
                        return top_left, bottom_right, matchVal
            except Exception as e:
                self.logger.error(f"寻找图片出错：{e}")
            return None, None, None

        try:
            if cacheable and target in self.img_cache:
                mask = self.img_cache[target]['mask']
                template = self.img_cache[target]['template']
            else:
                mask = ImageUtils.read_template_with_mask(target)  # 读取模板图片掩码
                template = ImageUtils.read_image(target)  # 读取模板图片
                if template is None:
                    raise ValueError(f"读取图片失败：{target}")
                if cacheable:
                    self.img_cache[target] = {'mask': mask, 'template': template}
            screenshot = cv2.cvtColor(np.array(self.screenshot), cv2.COLOR_BGR2RGB)  # 将截图转换为RGB
            match_started = time.monotonic()
            if mask is not None:
                matchVal, matchLoc = ImageUtils.scale_and_match_template(screenshot, template, threshold, scale_range, mask)  # 执行缩放并匹配模板
            else:
                matchVal, matchLoc = ImageUtils.scale_and_match_template(screenshot, template, threshold, scale_range)  # 执行缩放并匹配模板
            self._record_template_match(time.monotonic() - match_started)

            # 这里的相似度文本说明有问题，对于无mask匹配相似度越高越好。有mask匹配则是越低越好
            self.logger.debug(f"目标图片：{target.replace('./assets/images/', '')} 相似度：{matchVal:.2f} 匹配阈值：{threshold}")

            # # 获取模板图像的宽度和高度
            # template_width = template.shape[1]
            # template_height = template.shape[0]

            # # 在输入图像上绘制矩形框
            # top_left = matchLoc
            # bottom_right = (top_left[0] + template_width, top_left[1] + template_height)
            # cv2.rectangle(screenshot, top_left, bottom_right, (0, 255, 0), 2)

            # # 显示标记了匹配位置的图像
            # cv2.imshow('Matched Image', screenshot)
            # cv2.waitKey(0)
            # cv2.destroyAllWindows()

            if mask is not None:
                if not math.isinf(matchVal) and (threshold is None or matchVal <= threshold):
                    top_left, bottom_right = self.calculate_positions(template, matchLoc, relative)
                    return top_left, bottom_right, matchVal
            else:
                if not math.isinf(matchVal) and (threshold is None or matchVal >= threshold):
                    top_left, bottom_right = self.calculate_positions(template, matchLoc, relative)
                    return top_left, bottom_right, matchVal
        except Exception as e:
            self.logger.error(f"寻找图片出错：{e}")
        return None, None, None

    def find_mobile_badge_element(self, target, badge, relative=False):
        """移动端带红点的模板：先找图标 再检查图标右上方有没有红点"""
        adapter = _mobile_adapter()
        if adapter is None:
            return None, None, None
        icon, region = badge
        top_left, bottom_right, value = self.find_image_element(icon, adapter.mask_threshold(icon), None, relative=True)
        if top_left is None:
            self.logger.debug(f"目标图片：{target.replace('./assets/images/', '')} 未找到图标")
            return None, None, None
        screenshot = cv2.cvtColor(np.array(self.screenshot), cv2.COLOR_RGB2BGR)
        found = adapter.has_red_badge(screenshot, (top_left[0] + region[0], top_left[1] + region[1], region[2], region[3]))
        self.logger.debug(f"目标图片：{target.replace('./assets/images/', '')} 图标相似度：{value:.2f} 红点：{found}")
        if not found:
            return None, None, None
        if not relative:
            top_left = (top_left[0] + self.screenshot_pos[0], top_left[1] + self.screenshot_pos[1])
            bottom_right = (bottom_right[0] + self.screenshot_pos[0], bottom_right[1] + self.screenshot_pos[1])
        return top_left, bottom_right, value

    def generate_black_white_map(self, pixel_bgr):
        """生成黑白图，标记与目标像素相似的区域。

        参数:
        - pixel_bgr: 目标像素的BGR值。

        返回:
        - 黑白图数组。
        """
        screenshot = cv2.cvtColor(np.array(self.screenshot), cv2.COLOR_BGR2RGB)
        bw_map = np.zeros(screenshot.shape[:2], dtype=np.uint8)
        bw_map[np.sum((screenshot - pixel_bgr) ** 2, axis=-1) <= 800] = 255
        return bw_map

    def find_image_and_count(self, target, threshold, pixel_bgr):
        """在屏幕截图中查找与目标图片相似的图片，并计算匹配数量。

        参数:
        - target: 目标图片路径。
        - threshold: 匹配阈值。
        - pixel_bgr: 目标像素的BGR值，用于生成黑白图。

        返回:
        - 匹配的数量，或在出错时返回 None。
        """
        target = get_ui_profile(cfg).resolve_image_path(target)
        try:
            adapter = _mobile_adapter()
            template = (
                adapter.read_template(target, cv2.IMREAD_GRAYSCALE)
                if adapter is not None
                else ImageUtils.read_image(target, cv2.IMREAD_GRAYSCALE)
            )
            if template is None:
                raise ValueError(f"读取图片失败：{target}")
            bw_map = self.generate_black_white_map(pixel_bgr)
            match_started = time.monotonic()
            cnt = ImageUtils.count_template_matches(bw_map, template, threshold)
            self._record_template_match(time.monotonic() - match_started)
            self.logger.debug(f"目标图片：{target.replace('./assets/images/', '')} 匹配数量：{cnt} 匹配阈值：{threshold} 目标像素BGR：{pixel_bgr}")
            return cnt
        except Exception as e:
            self.logger.error(f"寻找图片并计数出错：{e}")
            return None

    @pause_guard
    def find_image_with_multiple_targets(self, target, threshold, scale_range, relative=False, mask_top_right_ratio=None):
        profile = get_ui_profile(cfg)
        target = profile.resolve_image_path(target)
        if profile.name == "touch_720":
            scale_range = None
        try:
            adapter = _mobile_adapter()
            if adapter is not None:
                template = adapter.read_template(target, cv2.IMREAD_GRAYSCALE)
                threshold = adapter.template_threshold(target, threshold, False)
            else:
                template = ImageUtils.read_image(target, cv2.IMREAD_GRAYSCALE)
            if template is None:
                raise ValueError(f"读取图片失败：{target}")
            screenshot = cv2.cvtColor(np.array(self.screenshot), cv2.COLOR_BGR2GRAY)
            match_started = time.monotonic()
            matches = ImageUtils.scale_and_match_template_with_multiple_targets(
                screenshot, template, threshold, scale_range, mask_top_right_ratio=mask_top_right_ratio
            )
            self._record_template_match(time.monotonic() - match_started)
            if len(matches) == 0:
                return []
            new_matches = []
            for match in matches:
                top_left, bottom_right = self.calculate_positions(template, match, relative)
                new_matches.append((top_left, bottom_right))
            return new_matches
        except Exception as e:
            self.logger.error(f"寻找图片出错：{e}")
            return []

    def calculate_text_position(self, box, relative):
        """
        计算文本的位置坐标。
        :param box: 文本的边界框。
        :param relative: 是否返回相对位置。
        :return: 文本的顶点和底点坐标。
        """
        # 先计算相对坐标
        top_left_relative = (int(box[0][0] / self.screenshot_scale_factor), int(box[0][1] / self.screenshot_scale_factor))
        bottom_right_relative = (int(box[2][0] / self.screenshot_scale_factor), int(box[2][1] / self.screenshot_scale_factor))

        if not relative:
            # 如果需要返回绝对位置，就加上偏移量
            top_left = (top_left_relative[0] + self.screenshot_pos[0], top_left_relative[1] + self.screenshot_pos[1])
            bottom_right = (bottom_right_relative[0] + self.screenshot_pos[0], bottom_right_relative[1] + self.screenshot_pos[1])
        else:
            # 否则直接返回相对坐标
            top_left = top_left_relative
            bottom_right = bottom_right_relative

        return top_left, bottom_right

    def is_text_match(self, text, targets, include):
        """
        判断文本是否符合搜索条件，并返回匹配的文本。
        :param text: OCR识别出的文本。
        :param targets: 目标文本列表。
        :param include: 是否包含目标字符串。
        :return: (是否匹配, 匹配的目标文本)
        """
        if include:
            for target in targets:
                if target in text:
                    return True, target  # 直接返回匹配成功及匹配的目标文本
            return False, None  # 如果没有匹配，返回False和None
        else:
            return (text in targets, text if text in targets else None)

    def search_text_in_ocr_results(self, targets, include, relative):
        """
        在OCR结果中搜索目标文本。
        :param targets: 目标文本列表。
        :param include: 是否包含目标字符串。
        :param relative: 是否返回相对位置。
        :return: 如果找到，返回文本的位置坐标。
        """
        for target in targets:
            for box, (text, confidence) in self.ocr_result:
                if include:
                    match = target in text
                else:
                    match = text == target
                if match:
                    self.matched_text = target
                    self.logger.debug(f"目标文字：{target} 相似度：{confidence:.2f}")
                    return self.calculate_text_position(box, relative)
        self.logger.debug(f"目标文字：{', '.join(targets)} 未找到匹配文字")
        return None, None

    def perform_ocr(self, *, raise_on_error=False):
        """刷新 OCR 结果。调用方需要重试时，可以接收识别异常。"""
        try:
            self.ocr_result = ocr.recognize_multi_lines(np.array(self.screenshot))
            if not self.ocr_result:
                self.logger.debug(f"未识别出任何文字")
                self.ocr_result = []
        except Exception as e:
            self.ocr_result = []  # 确保在异常情况下，ocr_result为列表类型
            if raise_on_error:
                raise
            self.logger.error(f"OCR识别失败：{e}")

    @pause_guard
    def find_text_element(self, target, include, need_ocr=True, relative=False):
        """
        查找文本元素。
        :param target: 目标文本或包含目标文本的元组。
        :param include: 如果为True，寻找包含目标字符串的文本；如果为False，寻找与目标字符串精确匹配的文本。
        :param need_ocr: 是否需要执行OCR识别来识别屏幕上的文本。
        :param relative: 如果为True，返回相对于截图的位置；如果为False，返回绝对位置。
        :return: 文本的位置坐标，如果找到的话。
        """
        target_texts = [target] if isinstance(target, str) else list(target)  # 确保目标文本是列表格式
        if need_ocr:
            self.perform_ocr()  # 执行OCR识别

        return self.search_text_in_ocr_results(target_texts, include, relative)

    def calculate_text_position2(self, pos):
        """计算文本的位置坐标。"""
        top_left = (int(pos[0][0] / self.screenshot_scale_factor) + self.screenshot_pos[0],
                    int(pos[0][1] / self.screenshot_scale_factor) + self.screenshot_pos[1])
        bottom_right = (int(pos[2][0] / self.screenshot_scale_factor) + self.screenshot_pos[0],
                        int(pos[2][1] / self.screenshot_scale_factor) + self.screenshot_pos[1])
        return top_left, bottom_right

    def is_position_matched(self, target_pos, source_pos, position):
        """根据方位判断目标位置是否符合条件。"""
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
        elif position == 'right':
            return dx > 0 and abs(dy) < 10  # 允许一定的垂直偏差
        elif position == 'left':
            return dx < 0 and abs(dy) < 10  # 允许一定的垂直偏差
        elif position == 'top':
            return dy < 0 and abs(dx) < 10  # 允许一定的水平偏差
        elif position == 'bottom':
            return dy > 0 and abs(dx) < 10  # 允许一定的水平偏差
        return False

    def find_target_near_source(self, target, include, source_pos, position):
        """在指定方位查找距离源最近的目标文本。"""
        target_texts = [target] if isinstance(target, str) else list(target)  # 确保目标文本是列表格式
        min_distance = float('inf')
        target_pos = None
        for box in self.ocr_result:
            text, _ = box[1]
            match, matched_text = self.is_text_match(text, target_texts, include)
            if match:
                pos = box[0]
                if self.is_position_matched(pos, source_pos, position):
                    distance = math.sqrt((pos[0][0] - source_pos[0]) ** 2 + (pos[0][1] - source_pos[1]) ** 2)
                    self.logger.debug(f"目标文字：{matched_text} 距离：{distance}")
                    if distance < min_distance:
                        self.matched_text = matched_text  # 更新匹配的文本变量
                        min_distance = distance
                        target_pos = pos
        if target_pos is None:
            self.logger.debug(f"目标文字：{', '.join(target_texts)} 未找到匹配文字")
            return None, None
        return self.calculate_text_position2(target_pos)

    def find_source_position(self, source, source_type, include):
        """根据源类型查找源位置。"""
        if source_type == 'text':
            for box in self.ocr_result:
                text, confidence = box[1]
                match, matched_text = self.is_text_match(text, [source], include)
                if match:
                    self.logger.debug(f"目标文字：{source} 相似度：{confidence:.2f}")
                    return box[0][0]  # 返回文本的起始位置
        elif source_type == 'image':
            top_left, _, _ = self.find_image_element(source, 0.7, None, True)
            return top_left
        return None

    @pause_guard
    def find_min_distance_text_element(self, target, source, source_type, include, need_ocr=True, position='bottom_right'):
        """
        查找距离特定源最近的文本元素。
        :param target: 目标文本或包含目标文本的元组。
        :param source: 源文本或图片路径。
        :param source_type: 源类型，'text'或'image'。
        :param include: 是否包含目标字符串。
        :param need_ocr: 是否需要执行OCR识别。
        :param position: 查找方位，'top_left', 'top_right', 'bottom_left', 或 'bottom_right'。
        :return: 最近的文本位置。
        """
        if need_ocr:
            self.perform_ocr()  # 执行OCR识别

        source_pos = self.find_source_position(source, source_type, include)

        if source_pos is None:
            self.logger.debug(f"目标内容：{source.replace('./assets/images/', '')} 未找到")
            return None, None

        return self.find_target_near_source(target, include, source_pos, position)

    def calculate_click_position(self, coordinates, offset=(0, 0)):
        """
        计算实际点击位置的坐标。

        参数:
        - coordinates: 元组，表示元素的坐标，格式为((left, top), (right, bottom))。
        - offset: 元组，表示相对于元素中心的偏移量，格式为(x_offset, y_offset)。

        返回:
        - (x, y): 元组，表示计算后的点击位置坐标。
        """
        (left, top), (right, bottom) = coordinates
        x = (left + right) // 2 + offset[0]
        y = (top + bottom) // 2 + offset[1]
        return x, y

    @pause_guard
    def find_hsv_element(self, target, relative=False):
        """
        通过HSV颜色范围查找最大连通区域的外接矩形。
        :param target: 元组 (lower, upper)，分别为HSV下界和上界的numpy数组。
        :param relative: 是否返回相对位置。
        :return: (top_left, bottom_right) 或 (None, None)。
        """
        lower, upper = target
        img = np.array(self.screenshot)
        img_bgr = cv2.cvtColor(img, cv2.COLOR_RGB2BGR)
        hsv = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2HSV)
        mask = cv2.inRange(hsv, lower, upper)

        kernel = np.ones((5, 5), np.uint8)
        mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, kernel)
        mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel)

        num_labels, labels, stats, centroids = cv2.connectedComponentsWithStats(mask)
        if num_labels <= 1:
            return None, None

        max_area = 0
        best_box = None
        for i in range(1, num_labels):
            x, y, bw, bh, area = stats[i]
            if area > max_area:
                max_area = area
                best_box = (x, y, bw, bh)

        x, y, bw, bh = best_box

        scale_factor = self.screenshot_scale_factor if not relative else 1
        top_left = (int(x / scale_factor) + self.screenshot_pos[0] * (not relative),
                    int(y / scale_factor) + self.screenshot_pos[1] * (not relative))
        bottom_right = (int((x + bw) / scale_factor) + self.screenshot_pos[0] * (not relative),
                        int((y + bh) / scale_factor) + self.screenshot_pos[1] * (not relative))
        return top_left, bottom_right

    def _get_yolo_session(self, model_path):
        """获取或创建YOLO ONNX推理会话（带缓存）。"""
        if not hasattr(self, '_yolo_sessions'):
            self._yolo_sessions = {}
        if model_path not in self._yolo_sessions:
            import onnxruntime as ort
            # providers = ort.get_available_providers()
            preferred = []
            # if "DmlExecutionProvider" in providers:
            #     preferred.append("DmlExecutionProvider")
            preferred.append("CPUExecutionProvider")
            kwargs = {"providers": preferred}
            if sys.platform == "android" or hasattr(sys, "getandroidapilevel"):
                sess_options = ort.SessionOptions()
                sess_options.intra_op_num_threads = 2
                sess_options.inter_op_num_threads = 1
                kwargs["sess_options"] = sess_options
            self._yolo_sessions[model_path] = ort.InferenceSession(model_path, **kwargs)
        return self._yolo_sessions[model_path]

    def clear_yolo_sessions(self):
        """释放已缓存的 YOLO ONNX 会话，避免安卓端任务结束后常驻内存。"""
        sessions = getattr(self, "_yolo_sessions", None)
        if isinstance(sessions, dict):
            sessions.clear()

    def _normalize_yolo_input_size(self, input_size):
        """将YOLO输入尺寸标准化为 (width, height)。"""
        if input_size is None:
            return None

        if isinstance(input_size, (list, tuple)):
            if len(input_size) != 2:
                raise ValueError("input_size 列表或元组必须包含两个值")
            input_w, input_h = (int(v) for v in input_size)
        else:
            normalized_input_size = int(input_size)
            input_w = normalized_input_size
            input_h = normalized_input_size

        if input_w <= 0 or input_h <= 0:
            raise ValueError("input_size 必须大于 0")

        return input_w, input_h

    def _get_yolo_model_input_size(self, session):
        """从ONNX模型输入中提取静态尺寸；动态尺寸则返回None。"""
        input_shape = session.get_inputs()[0].shape
        if len(input_shape) < 4:
            return None

        input_h = input_shape[2]
        input_w = input_shape[3]
        if not isinstance(input_h, (int, np.integer)) or not isinstance(input_w, (int, np.integer)):
            return None

        return int(input_w), int(input_h)

    def _resolve_yolo_input_size(self, session, input_size=None):
        """优先使用模型声明的静态输入尺寸，动态模型再回退到target配置。"""
        requested_input_size = self._normalize_yolo_input_size(input_size)
        model_input_size = self._get_yolo_model_input_size(session)

        if model_input_size is not None:
            if requested_input_size is not None and requested_input_size != model_input_size:
                self.logger.warning(
                    f"YOLO input_size={requested_input_size[0]}x{requested_input_size[1]} 与模型输入尺寸 "
                    f"{model_input_size[0]}x{model_input_size[1]} 不一致，已自动使用模型输入尺寸"
                )
            return model_input_size

        if requested_input_size is not None:
            return requested_input_size

        return 640, 640

    def _yolo_preprocess(self, img, input_size=640):
        """YOLO letterbox预处理。返回 (input_tensor, scale)。"""
        input_w, input_h = self._normalize_yolo_input_size(input_size)
        orig_h, orig_w = img.shape[:2]
        scale = min(input_w / orig_w, input_h / orig_h)
        new_w, new_h = int(orig_w * scale), int(orig_h * scale)
        resized = cv2.resize(img, (new_w, new_h))
        canvas = np.full((input_h, input_w, 3), 114, dtype=np.uint8)
        canvas[:new_h, :new_w] = resized
        input_img = canvas[:, :, ::-1].transpose(2, 0, 1).astype(np.float32) / 255.0
        return np.expand_dims(input_img, axis=0), scale

    def _get_yolo_target_config(self, target):
        """从target中提取YOLO推理配置。"""
        model_path = target["model_path"]
        names = target["names"]
        target_class = target.get("target_class")
        if isinstance(target_class, str):
            target_class = [target_class]

        input_size = target.get("input_size")

        return model_path, names, target_class, input_size

    def _yolo_postprocess(self, preds, scale, names, target_classes, threshold):
        """YOLO后处理，返回按置信度降序排列的检测结果列表 [(cls_name, score, x1, y1, x2, y2), ...]。"""
        results = []
        for det in preds:
            x1, y1, x2, y2, score, cls_id = det
            if score < threshold:
                continue
            cls_id = int(cls_id)
            if cls_id >= len(names):
                continue
            cls_name = names[cls_id]
            if target_classes is not None and cls_name not in target_classes:
                continue
            results.append((cls_name, float(score), x1 / scale, y1 / scale, x2 / scale, y2 / scale))
        results.sort(key=lambda r: r[1], reverse=True)
        return results

    def _yolo_box_to_pos(self, x1, y1, x2, y2, relative):
        """将YOLO检测框坐标转换为与其他find方法一致的 (top_left, bottom_right) 格式。"""
        scale_factor = self.screenshot_scale_factor if not relative else 1
        offset_x = self.screenshot_pos[0] * (not relative)
        offset_y = self.screenshot_pos[1] * (not relative)
        top_left = (int(x1 / scale_factor) + offset_x, int(y1 / scale_factor) + offset_y)
        bottom_right = (int(x2 / scale_factor) + offset_x, int(y2 / scale_factor) + offset_y)
        return top_left, bottom_right

    @pause_guard
    def find_yolo_element(self, target, threshold=0.25, relative=False):
        """
        使用YOLO模型查找置信度最高的目标对象。
        :param target: dict，包含 model_path（模型路径）, names（类别名列表）, target_class（目标类名，str或list，可选）, input_size（模型输入尺寸，可选，动态模型时生效）。
        :param threshold: 置信度阈值。
        :param relative: 是否返回相对位置。
        :return: (top_left, bottom_right) 或 (None, None)。
        """
        try:
            model_path, names, target_class, input_size = self._get_yolo_target_config(target)

            session = self._get_yolo_session(model_path)
            img = cv2.cvtColor(np.array(self.screenshot), cv2.COLOR_RGB2BGR)
            input_size = self._resolve_yolo_input_size(session, input_size)
            input_tensor, scale = self._yolo_preprocess(img, input_size)

            input_name = session.get_inputs()[0].name
            outputs = session.run(None, {input_name: input_tensor})
            preds = outputs[0][0]

            results = self._yolo_postprocess(preds, scale, names, target_class, threshold)
            if not results:
                target_desc = ', '.join(target_class) if target_class else 'any'
                self.logger.debug(f"YOLO未检测到目标：{target_desc} 阈值：{threshold}")
                return None, None

            cls_name, score, x1, y1, x2, y2 = results[0]
            self.logger.debug(f"YOLO检测：{cls_name} 置信度：{score:.5f}")
            return self._yolo_box_to_pos(x1, y1, x2, y2, relative)
        except Exception as e:
            self.logger.error(f"YOLO查找出错：{e}")
            return None, None

    @pause_guard
    def find_yolo_with_multiple_targets(self, target, threshold=0.25, relative=False):
        """
        使用YOLO模型查找所有匹配的目标对象。
        :param target: dict，包含 model_path（模型路径）, names（类别名列表）, target_class（目标类名，str或list，可选）, input_size（模型输入尺寸，可选，动态模型时生效）。
        :param threshold: 置信度阈值。
        :param relative: 是否返回相对位置。
        :return: [(top_left, bottom_right), ...] 列表。
        """
        try:
            model_path, names, target_class, input_size = self._get_yolo_target_config(target)

            session = self._get_yolo_session(model_path)
            img = cv2.cvtColor(np.array(self.screenshot), cv2.COLOR_RGB2BGR)
            input_size = self._resolve_yolo_input_size(session, input_size)
            input_tensor, scale = self._yolo_preprocess(img, input_size)

            input_name = session.get_inputs()[0].name
            outputs = session.run(None, {input_name: input_tensor})
            preds = outputs[0][0]

            results = self._yolo_postprocess(preds, scale, names, target_class, threshold)
            if not results:
                target_desc = ', '.join(target_class) if target_class else 'any'
                self.logger.debug(f"YOLO未检测到目标：{target_desc} 阈值：{threshold}")
                return []

            matches = []
            for cls_name, score, x1, y1, x2, y2 in results:
                self.logger.debug(f"YOLO检测：{cls_name} 置信度：{score:.5f}")
                matches.append(self._yolo_box_to_pos(x1, y1, x2, y2, relative))
            return matches
        except Exception as e:
            self.logger.error(f"YOLO查找出错：{e}")
            return []

    @pause_guard
    def find_element(self, target, find_type, threshold=None, max_retries=1, crop=(0, 0, 1, 1), take_screenshot=True, relative=False, scale_range=None, include=None, need_ocr=True, source=None, source_type=None, pixel_bgr=None, position="bottom_right", retry_delay: float = 1.0, use_background_screenshot=None, prefer_frame_screenshot=True, mask_top_right_ratio=None):
        """
        查找元素，并根据指定的查找类型执行不同的查找策略。
        :param target: 查找目标，可以是图像路径或文字。
        :param find_type: 查找类型，例如'image', 'text', 'hsv'等。
        :param threshold: 查找阈值，用于图像查找时的相似度匹配。
        :param max_retries: 最大重试次数。
        :param crop: 截图的裁剪区域，格式为（x坐标百分比，y坐标百分比，长百分比，宽百分比）。
        :param take_screenshot: 是否需要先截图。
        :param relative: 返回相对位置还是绝对位置。
        :param scale_range: 图像查找时的缩放范围。
        :param mask_top_right_ratio: 多目标图像匹配时忽略模板右上角的比例。
        :param include: 文字查找时是否包含目标字符串。
        :param need_ocr: 是否需要执行OCR识别。
        :param source: 查找参照物，用于距离最小化查找。
        :param source_type: 查找参照物的类型。
        :param pixel_bgr: 颜色查找时的BGR值。
        :param position: 查找方位，'top_left', 'top_right', 'bottom_left', 或 'bottom_right'。
        :param retry_delay: 每次重试之间的等待时间（秒），默认1.0秒。
        :param use_background_screenshot: 是否使用后台截图。为None时沿用配置文件设置。
        :return: 查找到的元素位置，或者在图像计数查找时返回计数。
        """
        take_screenshot = take_screenshot and need_ocr
        max_retries = 1 if not take_screenshot else max_retries
        # 调试模式：确保叠加层可见
        if self._is_debug_enabled():
            self._ensure_debug_overlay()
        for i in range(max_retries):
            if take_screenshot:
                screenshot_result = self.take_screenshot(crop, use_background_screenshot, prefer_frame_screenshot)
                if not screenshot_result:
                    continue  # 如果截图失败，则跳过本次循环
            if find_type in ['image', 'image_threshold', 'text', "min_distance_text", 'crop', 'hsv', 'yolo']:
                if find_type in ['image', 'image_threshold']:
                    top_left, bottom_right, image_threshold = self.find_image_element(target, threshold, scale_range, relative)
                elif find_type == 'text':
                    top_left, bottom_right = self.find_text_element(target, include, need_ocr, relative)
                elif find_type == 'min_distance_text':
                    top_left, bottom_right = self.find_min_distance_text_element(target, source, source_type, include, need_ocr, position)
                elif find_type == 'crop':
                    adapter = _mobile_adapter()
                    if adapter is not None:
                        target = adapter.map_crop(target)
                    scale_factor = self.screenshot_scale_factor if not relative else 1
                    offset_x = self.screenshot_pos[0] * (not relative)
                    offset_y = self.screenshot_pos[1] * (not relative)
                    top_left = (int(target[0] * self.screenshot.width / scale_factor) + offset_x,
                                int(target[1] * self.screenshot.height / scale_factor) + offset_y)
                    bottom_right = (int((target[0] + target[2]) * self.screenshot.width / scale_factor) + offset_x,
                                    int((target[1] + target[3]) * self.screenshot.height / scale_factor) + offset_y)
                elif find_type == 'hsv':
                    top_left, bottom_right = self.find_hsv_element(target, relative)
                elif find_type == 'yolo':
                    top_left, bottom_right = self.find_yolo_element(target, threshold or 0.25, relative)
                if top_left and bottom_right and relative and find_type != 'crop':
                    top_left, bottom_right = self._shift_relative(top_left), self._shift_relative(bottom_right)
                if top_left and bottom_right:
                    # 调试模式：绘制查找结果的矩形框
                    if self._is_debug_enabled():
                        color = self._get_debug_color(find_type)
                        label = target if isinstance(target, str) else str(target)
                        self._debug_draw_rect(top_left, bottom_right, color=color,
                                              label=f'{find_type}: {label}')
                    if find_type == 'image_threshold':
                        return image_threshold
                    return top_left, bottom_right
            elif find_type in ['image_count']:
                return self.find_image_and_count(target, threshold, pixel_bgr)
            elif find_type in ['image_with_multiple_targets']:
                matches = self.find_image_with_multiple_targets(
                    target, threshold, scale_range, relative, mask_top_right_ratio=mask_top_right_ratio
                )
                if relative and matches:
                    matches = [(self._shift_relative(a), self._shift_relative(b)) for a, b in matches]
                # 调试模式：绘制所有匹配结果
                if self._is_debug_enabled() and matches:
                    color = self._get_debug_color(find_type)
                    for i, match in enumerate(matches):
                        self._debug_draw_rect(match[0], match[1], color=color,
                                              label=f'{find_type}[{i}]: {target}')
                return matches
            elif find_type == 'yolo_with_multiple_targets':
                matches = self.find_yolo_with_multiple_targets(target, threshold or 0.25, relative)
                # 调试模式：绘制所有YOLO检测结果
                if self._is_debug_enabled() and matches:
                    color = self._get_debug_color(find_type)
                    for i, match in enumerate(matches):
                        self._debug_draw_rect(match[0], match[1], color=color,
                                              label=f'{find_type}[{i}]')
                return matches
            else:
                raise ValueError("错误的类型")

            if i < max_retries - 1:
                time.sleep(retry_delay)  # 在重试前等待一定时间
        return None

    def _shift_relative(self, point):
        """移动端裁剪区域被替换时 把相对实际裁剪区域的坐标换算成相对 PC 裁剪区域的坐标"""
        dx, dy = getattr(self, 'relative_shift', (0, 0))
        return (point[0] + dx, point[1] + dy)

    def shutdown_debug(self):
        """关闭调试叠加层。"""
        if self._debug_overlay is not None:
            self._debug_overlay.hide_overlay()
            self._debug_initialized = False

    def click_element_with_pos(self, coordinates, offset=(0, 0), action="click", cnt=1, press_duration: float = 0.0):
        """
        在指定坐标上执行点击操作。

        参数:
        - coordinates: 元素的坐标。
        - offset: 坐标的偏移量。
        - action: 执行的动作，包括'click', 'down', 'up', 'move'。

        返回:
        - 如果操作成功，则返回True；否则返回False。
        """
        x, y = self.calculate_click_position(coordinates, offset)
        if action not in {"click", "down", "up", "move"}:
            raise ValueError(f"未知的动作类型： {action}")

        normalized_press_duration = max(0.0, float(press_duration or 0.0))

        for _ in range(cnt):
            if action == "click":
                if normalized_press_duration > 0:
                    if self.mouse_down(x, y) is False:
                        return False
                    try:
                        time.sleep(normalized_press_duration)
                    finally:
                        # 已按下的按钮必须释放，即使这时收到暂停或停止。
                        result = self.input_handler.mouse_up()
                else:
                    result = self.mouse_click(x, y)
            elif action == "down":
                result = self.mouse_down(x, y)
                if result is False:
                    return False
                if normalized_press_duration > 0:
                    time.sleep(normalized_press_duration)
            elif action == "up":
                moved = self.mouse_move(x, y)
                result = self.mouse_up()
                if moved is False:
                    return False
            elif action == "move":
                result = self.mouse_move(x, y)
            if result is False:
                return False

        return True

    def drag_mouse(self, start, end, duration=0.5, end_pause=0.0, repeats=1, *, take_screenshot=True):
        """按归一化坐标连续拖动。调用方已核对画面时可复用它的截图定位。"""
        duration = float(duration)
        if not math.isfinite(duration) or not 0 <= duration <= 60:
            raise ValueError("滑动时长必须在 0 到 60 秒之间")
        end_pause = float(end_pause)
        if not math.isfinite(end_pause) or not 0 <= end_pause <= 1:
            raise ValueError("拖动末尾停留时长必须在 0 到 1 秒之间")
        if isinstance(repeats, bool) or not isinstance(repeats, int) or not 1 <= repeats <= 10:
            raise ValueError("连续拖动次数必须是 1 到 10 之间的整数")
        if any(not 0 <= value <= 1 for value in (*start, *end)):
            raise ValueError("坐标必须在 0 到 1 之间")
        if take_screenshot:
            self.take_screenshot()
        else:
            pause_ctl.checkpoint()
        start_xy, end_xy = self._window_points(start, end)

        if repeats != 1:
            return bool(self.mouse_drag(*start_xy, *end_xy, duration, end_pause, repeats))
        if end_pause:
            return bool(self.mouse_drag(*start_xy, *end_xy, duration, end_pause))
        return bool(self.mouse_drag(*start_xy, *end_xy, duration))

    def move_mouse(self, point, *, take_screenshot=False):
        """把指针移到归一化坐标处，不按下按键。调用方已核对画面时可复用它的截图定位。"""
        if any(not 0 <= value <= 1 for value in point):
            raise ValueError("坐标必须在 0 到 1 之间")
        if take_screenshot:
            self.take_screenshot()
        else:
            pause_ctl.checkpoint()
        (x, y), = self._window_points(point)
        return self.mouse_move(x, y) is not False

    def park_mouse(self, point):
        """把指针停到归一化坐标处并留在那里，避免指针悬停改变画面。后台模式只在用户光标原本落在游戏画面范围内时不归还光标。"""
        if any(not 0 <= value <= 1 for value in point):
            raise ValueError("坐标必须在 0 到 1 之间")
        pause_ctl.checkpoint()
        (x, y), = self._window_points(point)
        return self.mouse_park(x, y) is not False

    def _window_points(self, *points):
        """把归一化坐标换算成游戏窗口内的屏幕坐标。截图可能被缩放，按窗口实际宽高换算，端点保持在窗口内。"""
        if self.screenshot is None or self.screenshot_pos is None:
            raise RuntimeError("无法获取游戏窗口尺寸")
        scale_factor = self.screenshot_scale_factor or 1
        width = int(self.screenshot_pos[2] / scale_factor)
        height = int(self.screenshot_pos[3] / scale_factor)
        if width <= 0 or height <= 0:
            raise RuntimeError("无法获取游戏窗口尺寸")
        offset_x, offset_y = self.screenshot_pos[:2]
        return tuple((offset_x + min(int(x * width), width - 1), offset_y + min(int(y * height), height - 1))
                     for x, y in points)

    @property
    def screenshot_age(self):
        """当前识别帧的年龄；没有采图时间的调用方沿用原有行为。"""
        captured_at = getattr(self, "_last_screenshot_at", None)
        return None if captured_at is None else max(0.0, time.monotonic() - captured_at)

    def _recheck_stale_text_click(self, coordinates, crop, relative, use_background_screenshot, prefer_frame_screenshot):
        """仅比较新旧帧的像素，确认慢 OCR 的坐标仍在原处，不再运行 OCR。"""
        ocr_frame = getattr(self, "screenshot", None)
        ocr_pos = getattr(self, "screenshot_pos", None)
        ocr_scale = getattr(self, "screenshot_scale_factor", None)
        capture = getattr(self, "take_screenshot", None)
        if not isinstance(ocr_frame, Image.Image) or not callable(capture):
            return None
        try:
            if (len(crop) != 4 or not all(math.isfinite(value) and 0 <= value <= 1 for value in crop)
                    or crop[2] <= 0 or crop[3] <= 0 or crop[0] + crop[2] > 1 or crop[1] + crop[3] > 1
                    or len(ocr_pos) != 4 or not all(math.isfinite(value) for value in ocr_pos)
                    or not math.isfinite(ocr_scale) or ocr_scale <= 0):
                return None
            ocr_pos = tuple(ocr_pos)
            offset_x, offset_y = (0, 0) if relative else ocr_pos[:2]
            (left, top), (right, bottom) = coordinates
            left, right = (left - offset_x) * ocr_scale, (right - offset_x) * ocr_scale
            top, bottom = (top - offset_y) * ocr_scale, (bottom - offset_y) * ocr_scale
            width, height = ocr_frame.size
            if (not all(math.isfinite(value) for value in (left, top, right, bottom))
                    or right <= left or bottom <= top or right <= 0 or bottom <= 0
                    or left >= width or top >= height):
                return None
            region = (max(0, math.floor(left) - 3), max(0, math.floor(top) - 3),
                      min(width, math.ceil(right) + 3), min(height, math.ceil(bottom) + 3))
        except (TypeError, ValueError):
            return None
        if input_deadline_reached(time.monotonic()):
            return None
        ocr_frame = ocr_frame.copy()
        controller = getattr(getattr(self, "input_handler", None), "_controller", None)
        if controller is None and is_touch_device(backend := get_control_backend(cfg)):
            controller = get_game_controller(backend)
        state_fields = ("focus_recovery_epoch", "stale_frame_discard_epoch",
                        "_focus_recovery_epoch", "_stale_frame_discard_epoch", "_interactive")
        state = tuple(getattr(controller, field, None) for field in state_fields)
        if getattr(controller, "_interactive", None) is False:
            return None
        pause_ctl.checkpoint()
        if input_deadline_reached(time.monotonic()):
            return None
        remaining = 3.0
        if (deadline := input_deadline.get()) is not None:
            remaining = min(remaining, max(0.0, deadline - time.monotonic()))
        try:
            with screenshot_retry_timeout(remaining):
                result = capture(crop, use_background_screenshot, prefer_frame_screenshot)
        except AdbError as error:
            if error.code not in ("frame_clock_unavailable", "frame_timeout"):
                raise
            return None
        except (GameWindowLost, WebCloudError):
            raise
        except RuntimeError:
            return None
        pause_ctl.checkpoint()
        if (input_deadline_reached(time.monotonic()) or not isinstance(result, (tuple, list))
                or len(result) != 3):
            return None
        fresh_frame, fresh_pos, fresh_scale = result
        fresh_age = self.screenshot_age
        if (not isinstance(fresh_frame, Image.Image) or fresh_frame.size != ocr_frame.size
                or fresh_pos is None or tuple(fresh_pos) != ocr_pos or fresh_scale != ocr_scale
                or fresh_age is None or fresh_age >= _STALE_CLICK_SCREENSHOT_AGE
                or tuple(getattr(controller, field, None) for field in state_fields) != state):
            return None
        before = np.asarray(ocr_frame.convert("L"), dtype=np.int16)
        after = np.asarray(fresh_frame.convert("L"), dtype=np.int16)
        if after.size == 0 or after.max() <= 16:
            return None
        changed = np.abs(after - before) > 24
        changed_ratio = float(changed.mean())
        left, top, right, bottom = region
        local_ratio = float(changed[top:bottom, left:right].mean())
        pause_ctl.checkpoint()
        fresh_age = self.screenshot_age
        if (input_deadline_reached(time.monotonic()) or fresh_age is None
                or fresh_age >= _STALE_CLICK_SCREENSHOT_AGE
                or tuple(getattr(controller, field, None) for field in state_fields) != state
                or changed_ratio > 0.01 or local_ratio > 0.01):
            return None
        return changed_ratio, local_ratio

    def click_element(self, target, find_type, threshold=None, max_retries=1, crop=(0, 0, 1, 1), take_screenshot=True, relative=False, scale_range=None, include=None, need_ocr=True, source=None, source_type=None, pixel_bgr=None, position="bottom_right", offset=(0, 0), action="click", retry_delay: float = 1.0, use_background_screenshot=None, press_duration: float = 0.0, prefer_frame_screenshot=True):
        """
        查找并点击屏幕上的元素。

        参数:
        同 find_element 方法的参数，以及：
        offset: 点击坐标的偏移量。
        action: 执行的动作。
        retry_delay: 每次重试之间的等待时间（秒），默认1.0秒。
        use_background_screenshot: 是否使用后台截图。为None时沿用配置文件设置。

        返回:
        如果找到元素并点击成功，则返回True；否则返回False。
        """
        self.last_click_status = "not_found"
        prev_seq = getattr(self, "_screenshot_seq", 0)
        prev_screenshot_at = getattr(self, "_last_screenshot_at", None)
        coordinates = self.find_element(target, find_type, threshold, max_retries, crop, take_screenshot, relative, scale_range, include,
                                        need_ocr, source, source_type, pixel_bgr, position, retry_delay, use_background_screenshot, prefer_frame_screenshot)
        last_screenshot_at = getattr(self, "_last_screenshot_at", None)
        last_seq = getattr(self, "_screenshot_seq", 0)
        check_age = (take_screenshot and need_ocr and last_screenshot_at is not None
                     and (last_seq != prev_seq or last_screenshot_at != prev_screenshot_at))
        refreshes = min(max(max_retries - 1, 0), 2)
        recovering = False
        while True:
            pause_ctl.checkpoint()
            if input_deadline_reached(time.monotonic()):
                self.last_click_status = "deadline_reached"
                return False
            if coordinates:
                age = self.screenshot_age
                stale = check_age and age is not None and age >= _STALE_CLICK_SCREENSHOT_AGE
                if stale and find_type in ("text", "min_distance_text"):
                    ratios = self._recheck_stale_text_click(
                        coordinates, crop, relative if find_type == "text" else False,
                        use_background_screenshot, prefer_frame_screenshot,
                    )
                    if input_deadline_reached(time.monotonic()):
                        self.last_click_status = "deadline_reached"
                        return False
                    if ratios is not None:
                        stale = False
                        if getattr(self, "logger", None) is not None:
                            self.logger.info(
                                f"点击目标 {target}：慢识别后已通过新帧一致性复核，放行点击"
                                f"（旧帧年龄={age:.2f}s，整体变化率={ratios[0]:.4%}，局部变化率={ratios[1]:.4%}）"
                            )
                if stale:
                    self.last_click_status = "stale_screenshot"
                    if getattr(self, "logger", None) is not None:
                        self.logger.warning(
                            f"点击目标 {target} 时截图已过期（{age:.2f}s >= "
                            f"{_STALE_CLICK_SCREENSHOT_AGE:.0f}s），放弃本次点击等待重新识别"
                        )
                    recovering = True
                else:
                    self.last_click_status = "dispatch_failed"
                    delivered = self.click_element_with_pos(coordinates, offset, action, press_duration=press_duration)
                    self.last_click_status = ("clicked" if delivered else "deadline_reached"
                                              if input_deadline_reached(time.monotonic()) else "dispatch_failed")
                    return delivered
            else:
                self.last_click_status = "not_found"
                return False
            if not recovering or refreshes <= 0:
                return False
            delay = min(0.3, max(0.0, retry_delay))
            if (deadline := input_deadline.get()) is not None:
                delay = min(delay, max(0.0, deadline - time.monotonic()))
            time.sleep(delay)
            pause_ctl.checkpoint()
            if input_deadline_reached(time.monotonic()):
                self.last_click_status = "deadline_reached"
                return False
            prev_seq = getattr(self, "_screenshot_seq", 0)
            prev_screenshot_at = getattr(self, "_last_screenshot_at", None)
            coordinates = self.find_element(target, find_type, threshold, 1, crop, True, relative, scale_range, include,
                                            need_ocr, source, source_type, pixel_bgr, position, retry_delay,
                                            use_background_screenshot, prefer_frame_screenshot)
            refreshes -= 1
            last_screenshot_at = getattr(self, "_last_screenshot_at", None)
            last_seq = getattr(self, "_screenshot_seq", 0)
            check_age = (take_screenshot and need_ocr and last_screenshot_at is not None
                         and (last_seq != prev_seq or last_screenshot_at != prev_screenshot_at))

    @pause_guard
    def get_single_line_text(self, crop=(0, 0, 1, 1), blacklist=None, max_retries=3, retry_delay=0.0):
        """
        尝试多次获取屏幕截图中的单行文本。

        参数:
        crop: 裁剪区域，格式为(x1, y1, x2, y2)。
        blacklist: 需要过滤掉的字符列表。
        max_retries: 尝试识别的最大次数。
        retry_delay: 每次重试之间的等待时间（秒），默认0.0秒。

        返回:
        识别到的文本，如果多次尝试后仍未识别到，则返回None。
        """
        for i in range(max_retries):
            self.take_screenshot(crop)
            ocr_result = ocr.recognize_single_line(np.array(self.screenshot), blacklist)
            if ocr_result:
                return ocr_result[0]
            if retry_delay > 0 and i < max_retries - 1:
                time.sleep(retry_delay)
        self.logger.debug("OCR未识别到任何文字")
        return None

    @pause_guard
    def is_rgb_ratio_above_threshold(self, crop, rgb, threshold, tolerance=0.0, take_screenshot=True):
        """判断指定 crop 区域内目标 RGB 像素占比是否超过阈值。

        参数:
        - crop: 裁剪区域，格式为 (x, y, w, h)，使用相对比例(0~1)。
        - rgb: 目标颜色，格式为 (R, G, B)。
        - threshold: 占比阈值，支持 0~1 的比例值或 0~100 的百分比值。
        - tolerance: RGB 通道允许偏差，支持 0~1 的比例值或 0~100 的百分比值。
          例如 0.05 或 5 表示每个通道允许约 13 的偏差。

        返回:
        - 若目标 RGB 像素占比超过阈值则返回 True，否则返回 False。
        """
        if not isinstance(rgb, (list, tuple)) or len(rgb) != 3 or not all(isinstance(v, (int, float)) for v in rgb):
            raise ValueError("rgb 参数必须是 (R, G, B)")

        if not isinstance(threshold, (int, float)):
            raise ValueError("threshold 参数必须是数字")
        if not isinstance(tolerance, (int, float)):
            raise ValueError("tolerance 参数必须是数字")

        ratio_threshold = float(threshold)
        if ratio_threshold > 1:
            if ratio_threshold <= 100:
                ratio_threshold /= 100
            else:
                raise ValueError("threshold 参数必须在 0~1 或 0~100 范围内")
        if ratio_threshold < 0:
            raise ValueError("threshold 参数不能小于 0")

        ratio_tolerance = float(tolerance)
        if ratio_tolerance > 1:
            if ratio_tolerance <= 100:
                ratio_tolerance /= 100
            else:
                raise ValueError("tolerance 参数必须在 0~1 或 0~100 范围内")
        if ratio_tolerance < 0:
            raise ValueError("tolerance 参数不能小于 0")

        if take_screenshot:
            self.take_screenshot(crop)

        img_np = np.array(self.screenshot)
        if img_np.size == 0:
            self.logger.warning("截图为空，无法计算 RGB 占比")
            return False
        if img_np.ndim == 2:
            self.logger.warning("当前截图为灰度图，无法按 RGB 计算占比")
            return False

        rgb_tuple = tuple(int(v) for v in rgb)
        channel_tolerance = 255 * ratio_tolerance
        target_rgb = np.array(rgb_tuple, dtype=np.int16)
        rgb_img = img_np[:, :, :3].astype(np.int16)
        matched_pixels = np.count_nonzero(
            np.all(np.abs(rgb_img - target_rgb) <= channel_tolerance, axis=-1)
        )
        total_pixels = rgb_img.shape[0] * rgb_img.shape[1]
        ratio = matched_pixels / total_pixels if total_pixels else 0

        self.logger.debug(
            f"RGB占比判断：rgb={rgb_tuple} 容差={ratio_tolerance:.4f} 占比={ratio:.4f} 阈值={ratio_threshold:.4f}"
        )
        return ratio > ratio_threshold

    def fill_crop_with_color(self, crop, color, use_background_screenshot=None):
        """截图后将指定 crop 区域填充为给定颜色。

        参数:
        - crop: 裁剪区域。可传单个(x, y, w, h)或多个[(x, y, w, h), ...]，
          均使用相对比例(0~1)。
        - color: 颜色值。灰度图传 int；彩色图传 (R, G, B) 或 (R, G, B, A)。
        - use_background_screenshot: 是否使用后台截图。为None时沿用配置文件设置。

        返回:
        - 处理后的截图对象（PIL Image）。
        """
        self.take_screenshot((0, 0, 1, 1), use_background_screenshot)

        img_np = np.array(self.screenshot).copy()
        h, w = img_np.shape[:2]

        is_single_crop = (
            isinstance(crop, (list, tuple))
            and len(crop) == 4
            and all(isinstance(v, (int, float)) for v in crop)
        )
        if is_single_crop:
            crop_list = [crop]
        elif isinstance(crop, (list, tuple)):
            crop_list = list(crop)
        else:
            raise ValueError("crop 参数必须是 (x, y, w, h) 或其列表")

        if not crop_list:
            raise ValueError("crop 列表不能为空")

        if img_np.ndim == 2:
            fill_value = int(color)
        else:
            channel_count = img_np.shape[2]
            if isinstance(color, int):
                fill_value = [color] * channel_count
            else:
                fill_value = list(color)[:channel_count]
                if len(fill_value) < channel_count:
                    fill_value.extend([fill_value[-1]] * (channel_count - len(fill_value)))

        has_valid_crop = False
        for index, item in enumerate(crop_list):
            if not isinstance(item, (list, tuple)) or len(item) != 4 or not all(isinstance(v, (int, float)) for v in item):
                self.logger.warning(f"无效的 crop 格式，已跳过: index={index}, crop={item}")
                continue

            x1 = max(0, min(w, int(item[0] * w)))
            y1 = max(0, min(h, int(item[1] * h)))
            x2 = max(0, min(w, int((item[0] + item[2]) * w)))
            y2 = max(0, min(h, int((item[1] + item[3]) * h)))

            if x2 <= x1 or y2 <= y1:
                self.logger.warning(f"无效的 crop 区域，已跳过: index={index}, crop={item}")
                continue

            img_np[y1:y2, x1:x2] = fill_value
            has_valid_crop = True

        if not has_valid_crop:
            self.logger.warning("未找到有效的 crop 区域，截图未修改")

        self.screenshot = Image.fromarray(img_np)
        return self.screenshot
