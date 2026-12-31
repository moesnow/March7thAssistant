import os
import sys
import time
from time import monotonic as _real_monotonic
import json
import threading
from collections import deque
from functools import cached_property

import cv2
import numpy as np

from utils.color import green
from utils.singleton import SingletonMeta
from utils.image_utils import ImageUtils
from utils.logger.logger import Logger
from typing import Optional
from module.automation import auto
from module.automation.automation import _STALE_CLICK_SCREENSHOT_AGE, screenshot_retry_timeout
from module.automation.input_base import input_deadline, limit_input_deadline, observe_input_dispatch
from module.game.adb_cloud import (
    dismiss_exit_confirm_on_screen, handle_unknown_cloud_screen, raise_if_cloud_floating_ball,
)
from module.game.adb_transport import AdbError
from module.game.cloud_errors import WebCloudError
from module.automation.background_input import GameWindowLost, InputInterrupted
from module.config import cfg
from module.config.platform import (
    ProfileAssetNotFoundError, TouchProfileInputError, get_control_backend, get_ui_profile, is_touch_device,
)
from module.localization import get_raw_instance_names, tr
from module.ocr import ocr
from utils.pause import pause_ctl


_FATAL_SCREEN_ERRORS = (AdbError, WebCloudError, InputInterrupted, GameWindowLost, ProfileAssetNotFoundError)

_CHARACTER_CLAIM_POPUP_TITLE = "交错的旋律"
_CHARACTER_CLAIM_POPUP_HINT = "领取角色"
_CHARACTER_CLAIM_REVEAL_HINTS = ("耀嘉音", "同谐")
_CHARACTER_CLAIM_FAST_SCREENS = ("main", "monthly_card", "menu")
_CHARACTER_CLAIM_FOLLOWUP_TIMEOUT = 18.0
_CHARACTER_CLAIM_MAX_CLAIM_CLICKS = 3
_CHARACTER_CLAIM_MAX_DISMISS_ACTIONS = 4
_CHARACTER_CLAIM_CLAIM_COOLDOWN = 2.0
_CHARACTER_CLAIM_DISMISS_COOLDOWN = 1.5
_CHARACTER_CLAIM_MAX_FOLLOWUP_LOOPS = 24


def _ocr_box_center_ratio(box, width, height):
    if not box or width <= 0 or height <= 0:
        return None
    try:
        xs = [point[0] for point in box]
        ys = [point[1] for point in box]
    except (TypeError, IndexError):
        return None
    if not xs or not ys:
        return None
    return (min(xs) + max(xs)) / 2.0 / width, (min(ys) + max(ys)) / 2.0 / height


TOUCH_POPUPS = {
    "item_reward": {
        "point": (960 / 1920, 854 / 1080, 0, 0), "timeout": 12,
        "max_attempts": 3, "cooldown": 2, "label": "获得物品弹窗",
    },
    "lightcone_reward": {
        "point": (1080 / 1280, 360 / 720, 0, 0), "timeout": 15,
        "max_attempts": 4, "cooldown": 2, "label": "光锥展示",
    },
}


class Screen(metaclass=SingletonMeta):
    """
    界面管理类
    """

    SCREEN_MATCH_THRESHOLD = 0.88

    def __init__(self, config_path=None, logger: Optional[Logger] = None):
        """
        初始化界面管理器。
        :param config_path: 界面图路径，省略时使用所选 UI 形态的界面图。
        :param logger: 日志管理器实例，用于记录日志。
        """
        self.logger = logger
        self.current_screen = None  # 当前显示的界面
        self.current_screen_threshold = 0  # 当前界面的阈值
        self.config_path = config_path
        self.wait_screen_change_time = 0.5
        self.lock = threading.Lock()  # 创建一个锁，用于线程同步

    @cached_property
    def screen_map(self):
        # 首次使用时才加载界面图，允许未准备触屏素材时导入模块。
        config_path = self.config_path if self.config_path is not None else get_ui_profile(cfg).screens_path
        return self._load_screens_from_config(config_path)

    def _load_screens_from_config(self, config_path):
        """
        从配置文件加载界面配置信息。
        :param config_path: 配置文件路径。
        """
        try:
            with open(config_path, 'r', encoding='utf-8') as file:
                configs = json.load(file)
            return {
                config["id"]: {
                    "name": config["name"],
                    "image_path": config["image_path"],
                    "image_crop": config.get("image_crop"),
                    "image_mask": config.get("image_mask"),
                    "actions": config["actions"],
                    "text_fallback": config.get("text_fallback"),
                }
                for config in configs
            }
        except FileNotFoundError as e:
            raise ProfileAssetNotFoundError(tr("界面图文件不存在：{path}").format(path=config_path)) from e
        except Exception as e:
            self.logger.error(f"配置文件解析失败：{e}")
            raise

    def _reset_screen_state(self):
        """
        重置当前界面状态。
        """
        self.current_screen = None
        self.current_screen_threshold = 0

    def reload_profile(self):
        self.__dict__.pop("screen_map", None)
        self._reset_screen_state()

    def _detect_overlay_monitor_text(self):
        """
        通过 OCR 检测是否存在常见帧率/硬件监控悬浮窗文字。
        :return: 命中的关键词标签列表。
        """
        keyword_map = {
            "FPS": ["fps", "帧率", "framerate", "frame"],
            "CPU": ["cpu", "处理器", "占用", "usage"],
            "GPU": ["gpu", "显卡", "vram", "温度", "显存"],
            "RTSS": ["rtss", "rivatuner", "afterburner", "msi"],
        }

        try:
            auto.take_screenshot()
            auto.perform_ocr()
            ocr_result = getattr(auto, "ocr_result", []) or []
            if not ocr_result:
                return []

            matched = set()
            for box, (text, confidence) in ocr_result:
                if not text:
                    continue
                normalized_text = text.lower().replace(" ", "")
                for label, keywords in keyword_map.items():
                    if any(keyword in normalized_text for keyword in keywords):
                        matched.add(label)

            return sorted(matched)
        except _FATAL_SCREEN_ERRORS:
            raise
        except Exception as e:
            self.logger.debug(f"检测监控悬浮窗文本失败：{e}")
            return []

    def _warn_overlay_monitor_text_if_needed(self):
        """
        若检测到常见监控悬浮窗关键词，则给出针对性提示。
        """
        matched_labels = self._detect_overlay_monitor_text()
        if matched_labels:
            self.logger.warning(
                f"检测到疑似监控悬浮窗文字：{', '.join(matched_labels)}，这可能导致界面识别失败"
            )
            self.logger.warning(
                "建议关闭帧率/硬件监控悬浮窗（如 FPS、CPU、GPU、RTSS、Afterburner 等）后重试"
            )

    def dismiss_story_recap(self, *, take_screenshot=True):
        """仅在识别到「稍后再看」时关闭前情提要。"""
        point = auto.find_element("稍后再看", "text", take_screenshot=take_screenshot)
        if not point or not auto.click_element_with_pos(point):
            return False
        self.logger.info("检测到开拓任务前情提要弹窗，已点击稍后再看")
        return True

    def dismiss_challenge_exit(self, *, take_screenshot=True):
        """仅在深渊战斗暂停/结算界面识别到返回入口时安全退出，避免后续无人值守任务卡死。"""
        point = auto.find_element(
            ("返回忘却之庭", "返回虚构叙事", "返回末日幻影"),
            "text",
            crop=(0.25, 0.78, 0.55, 0.20),
            include=True,
            take_screenshot=take_screenshot,
        )
        if not point or not auto.click_element_with_pos(point):
            return False
        self.logger.info("检测到深渊暂停或结算返回按钮，已尝试退出当前挑战")
        time.sleep(1.5)
        if auto.find_element(
            ("退出", "放弃", "终止", "挑战"),
            "text",
            crop=(0.25, 0.30, 0.50, 0.30),
            max_retries=1,
            include=True,
        ):
            auto.click_element("确认", "text", crop=(0.45, 0.55, 0.35, 0.25), max_retries=2, include=True)
        return True

    def _find_character_claim_button(self, ocr_result):
        """识别 4.8「交错的旋律」首次登录赠角色弹窗，返回「领取」按钮坐标。"""
        frame = getattr(auto, "screenshot", None)
        size = getattr(frame, "size", None)
        if not isinstance(size, tuple) or len(size) != 2:
            return None
        width, height = size
        if width <= 0 or height <= 0 or not isinstance(ocr_result, (list, tuple)):
            return None

        has_title = False
        has_hint = False
        claim_box = None
        for entry in ocr_result:
            try:
                box, (text, _confidence) = entry
            except (TypeError, ValueError):
                continue
            if not text:
                continue
            compact = "".join(str(text).split())
            center = _ocr_box_center_ratio(box, width, height)
            if center is None:
                continue
            cx, cy = center
            if cx >= 0.65 and 0.30 <= cy <= 0.65 and _CHARACTER_CLAIM_POPUP_TITLE in compact:
                has_title = True
            elif cx >= 0.65 and 0.70 <= cy <= 0.89 and _CHARACTER_CLAIM_POPUP_HINT in compact:
                has_hint = True
            elif (
                cx >= 0.68
                and 0.83 <= cy <= 0.97
                and (
                    compact == "领取"
                    or (
                        len(compact) <= 3
                        and compact.endswith("领取")
                        and "已" not in compact
                        and "未" not in compact
                    )
                )
            ):
                claim_box = box

        if not (has_title and has_hint and claim_box is not None):
            return None
        return auto.calculate_text_position(claim_box, False)

    def _is_character_claim_reveal(self, ocr_result):
        """判断当前是否处于领取「耀嘉音」后的角色获取展示界面。"""
        frame = getattr(auto, "screenshot", None)
        size = getattr(frame, "size", None)
        if not isinstance(size, tuple) or len(size) != 2:
            return False
        width, height = size
        if width <= 0 or height <= 0 or not isinstance(ocr_result, (list, tuple)):
            return False

        has_role_badge = False
        has_character_hint = False
        for entry in ocr_result:
            try:
                box, (text, _confidence) = entry
            except (TypeError, ValueError):
                continue
            if not text:
                continue
            compact = "".join(str(text).split())
            center = _ocr_box_center_ratio(box, width, height)
            if center is None:
                continue
            cx, cy = center
            if cx <= 0.45 and 0.35 <= cy <= 0.58 and compact == "角色":
                has_role_badge = True
            elif cx <= 0.45 and 0.45 <= cy <= 0.70 and any(hint in compact for hint in _CHARACTER_CLAIM_REVEAL_HINTS):
                has_character_hint = True
        return has_role_badge and has_character_hint

    def _inspect_item_reward_popup(self, ocr_result):
        """识别领奖后的「获得物品」弹窗，返回 (是否命中标题, 点击空白处关闭坐标)。"""
        frame = getattr(auto, "screenshot", None)
        size = getattr(frame, "size", None)
        if not isinstance(size, tuple) or len(size) != 2:
            return False, None
        width, height = size
        if width <= 0 or height <= 0 or not isinstance(ocr_result, (list, tuple)):
            return False, None

        has_title = False
        close_box = None
        for entry in ocr_result:
            try:
                box, (text, _confidence) = entry
            except (TypeError, ValueError):
                continue
            if not text:
                continue
            compact = "".join(str(text).split())
            center = _ocr_box_center_ratio(box, width, height)
            if center is None:
                continue
            cx, cy = center
            if 0.35 <= cx <= 0.65 and 0.08 <= cy <= 0.28 and "获得物品" in compact:
                has_title = True
            elif 0.30 <= cx <= 0.70 and 0.65 <= cy <= 0.95 and "点击空白处关闭" in compact:
                close_box = box
        close_pos = auto.calculate_text_position(close_box, False) if close_box is not None else None
        return has_title, close_pos

    def _match_known_screen_on_frame(self, candidate_screens=None):
        """在当前完整帧上只读检测是否已回到已知界面（不做 OCR 回退，不触发自动恢复）。"""
        frame = getattr(auto, "screenshot", None)
        if frame is None or getattr(frame, "size", None) != get_ui_profile(cfg).resolution:
            return False
        screen_map = self.screen_map
        if candidate_screens is not None:
            names = [name for name in candidate_screens if name in screen_map]
        else:
            names = list(screen_map)
        for screen_name in names:
            pause_ctl.checkpoint()
            try:
                score = self._find_screen_image(
                    screen_map[screen_name],
                    "image_threshold",
                    self.SCREEN_MATCH_THRESHOLD,
                    take_screenshot=False,
                )
            except _FATAL_SCREEN_ERRORS:
                raise
            except Exception as error:
                self.logger.debug(f"收尾核对界面 {screen_name} 出错：{error}")
                continue
            if score:
                self.current_screen = screen_name
                self.current_screen_threshold = score
                return True
        self._reset_screen_state()
        return False

    def _sleep_with_checkpoint(self, seconds, deadline):
        now_fn = getattr(time, "monotonic", _real_monotonic)
        remaining = min(max(0.0, float(seconds)), max(0.0, deadline - now_fn()))
        end_at = now_fn() + remaining
        while True:
            pause_ctl.checkpoint()
            before = now_fn()
            left = end_at - before
            if left <= 0:
                return
            time.sleep(min(0.5, left))
            if now_fn() <= before:
                return

    def _finish_character_claim_popup(self):
        """领完角色后在有界时限内关闭角色展示与获得物品弹窗，直到回到可识别界面。"""
        now_fn = getattr(time, "monotonic", _real_monotonic)
        touch = get_ui_profile(cfg).name == "touch_720"
        started_at = now_fn()
        deadline = started_at + _CHARACTER_CLAIM_FOLLOWUP_TIMEOUT
        active_deadline = input_deadline.get()
        if active_deadline is not None:
            deadline = min(deadline, active_deadline)

        claim_clicks = 1
        reveal_dismisses = 0
        reward_dismisses = 0
        reward_without_prompt = 0
        next_claim_at = started_at + _CHARACTER_CLAIM_CLAIM_COOLDOWN
        next_dismiss_at = started_at

        self._sleep_with_checkpoint(2.0, deadline)
        for _ in range(_CHARACTER_CLAIM_MAX_FOLLOWUP_LOOPS):
            pause_ctl.checkpoint()
            if now_fn() >= deadline:
                break
            try:
                auto.take_screenshot()
                if self._match_known_screen_on_frame(_CHARACTER_CLAIM_FAST_SCREENS):
                    self.logger.info(
                        f"角色领取弹窗已处理完成，当前界面：{green(self.get_name(self.current_screen))}"
                    )
                    return True
                auto.perform_ocr()
            except _FATAL_SCREEN_ERRORS:
                raise
            except TouchProfileInputError:
                raise
            except Exception as error:
                self.logger.debug(f"角色领取弹窗收尾读取画面暂未就绪：{error}")
                self._sleep_with_checkpoint(0.8, deadline)
                continue

            ocr_result = getattr(auto, "ocr_result", None)
            now = now_fn()
            if now >= deadline:
                break

            claim_point = self._find_character_claim_button(ocr_result)
            if claim_point:
                reward_without_prompt = 0
                if claim_clicks >= _CHARACTER_CLAIM_MAX_CLAIM_CLICKS:
                    break
                if now >= next_claim_at:
                    if auto.click_element_with_pos(claim_point):
                        claim_clicks += 1
                        next_claim_at = now_fn() + _CHARACTER_CLAIM_CLAIM_COOLDOWN
                        self.logger.info(
                            f"角色领取弹窗仍在显示，再次点击领取（{claim_clicks}/{_CHARACTER_CLAIM_MAX_CLAIM_CLICKS}）"
                        )
                    self._sleep_with_checkpoint(1.5, deadline)
                    continue
                self._sleep_with_checkpoint(0.5, deadline)
                continue

            has_reward_title, close_pos = self._inspect_item_reward_popup(ocr_result)
            if has_reward_title or close_pos is not None:
                if reward_dismisses >= _CHARACTER_CLAIM_MAX_DISMISS_ACTIONS and now >= next_dismiss_at:
                    break
                if close_pos is not None and reward_dismisses < 2:
                    reward_without_prompt = 0
                    if now >= next_dismiss_at:
                        if auto.click_element_with_pos(close_pos):
                            reward_dismisses += 1
                            next_dismiss_at = now_fn() + _CHARACTER_CLAIM_DISMISS_COOLDOWN
                            self.logger.info("检测到角色养成补给获得物品弹窗，已点击空白处关闭")
                        self._sleep_with_checkpoint(1.0, deadline)
                        continue
                else:
                    if close_pos is None:
                        reward_without_prompt += 1
                    fallback_ready = close_pos is not None or reward_without_prompt >= 2
                    if fallback_ready and reward_dismisses < _CHARACTER_CLAIM_MAX_DISMISS_ACTIONS and now >= next_dismiss_at:
                        if touch:
                            sent = auto.click_element((960 / 1920, 854 / 1080, 0, 0), "crop", take_screenshot=False)
                        else:
                            sent = auto.press_key("esc") is not False
                        if sent:
                            reward_dismisses += 1
                            next_dismiss_at = now_fn() + _CHARACTER_CLAIM_DISMISS_COOLDOWN
                            self.logger.info("检测到角色养成补给获得物品弹窗，已尝试关闭")
                        self._sleep_with_checkpoint(1.0, deadline)
                        continue
                self._sleep_with_checkpoint(0.8, deadline)
                continue

            reward_without_prompt = 0
            if self._is_character_claim_reveal(ocr_result):
                if reveal_dismisses >= _CHARACTER_CLAIM_MAX_DISMISS_ACTIONS and now >= next_dismiss_at:
                    break
                if reveal_dismisses < _CHARACTER_CLAIM_MAX_DISMISS_ACTIONS and now >= next_dismiss_at:
                    if touch:
                        sent = auto.click_element((1080 / 1280, 360 / 720, 0, 0), "crop", take_screenshot=False)
                    else:
                        sent = auto.press_key("esc") is not False
                    if sent:
                        reveal_dismisses += 1
                        next_dismiss_at = now_fn() + _CHARACTER_CLAIM_DISMISS_COOLDOWN
                        self.logger.info("检测到角色获取展示界面，已尝试关闭")
                    self._sleep_with_checkpoint(1.2, deadline)
                    continue
                self._sleep_with_checkpoint(0.6, deadline)
                continue

            other_screens = [name for name in self.screen_map if name not in _CHARACTER_CLAIM_FAST_SCREENS]
            if other_screens and self._match_known_screen_on_frame(other_screens):
                self.logger.info(
                    f"角色领取弹窗已处理完成，当前界面：{green(self.get_name(self.current_screen))}"
                )
                return True

            self._sleep_with_checkpoint(0.8, deadline)

        self.logger.debug("角色领取弹窗收尾已达到本轮上限，交还外层界面识别继续检查")
        return False

    def dismiss_character_claim_popup(self, *, take_screenshot=True, need_ocr=True):
        """识别并领取 4.8「交错的旋律」首次登录赠角色弹窗，并收尾后续界面。"""
        pause_ctl.checkpoint()
        deadline = input_deadline.get()
        if deadline is not None and getattr(time, "monotonic", _real_monotonic)() >= deadline:
            return False
        if take_screenshot:
            auto.take_screenshot()
        if need_ocr:
            auto.perform_ocr()
        if deadline is not None and getattr(time, "monotonic", _real_monotonic)() >= deadline:
            return False
        ocr_result = getattr(auto, "ocr_result", None)
        point = self._find_character_claim_button(ocr_result)
        if not point or not auto.click_element_with_pos(point):
            return False
        self.logger.info("检测到「交错的旋律」角色领取弹窗，已点击领取")
        self._finish_character_claim_popup()
        return True

    def dismiss_startup_popup(self, *, take_screenshot=True):
        """识别并关闭无法通过 ESC 恢复的已知启动弹窗（前情提要、版本首次登录赠角色等）。"""
        deadline = input_deadline.get()
        if deadline is not None and getattr(time, "monotonic", _real_monotonic)() >= deadline:
            return False
        if take_screenshot:
            auto.take_screenshot()
        if self.dismiss_story_recap(take_screenshot=False):
            return True
        return self.dismiss_character_claim_popup(take_screenshot=False, need_ocr=False)

    def recover_current_screen(self):
        """
        处理自动重试逻辑，包括按ESC键和处理特定的异常情况。
        """
        self._warn_overlay_monitor_text_if_needed()
        if not self.dismiss_startup_popup(take_screenshot=False) and not self.dismiss_challenge_exit(take_screenshot=True):
            auto.press_key("esc")
            self.logger.warning("未识别出任何界面，请确保游戏画面干净，按ESC后重试")
        time.sleep(2)  # 等待屏幕变化

        auto.take_screenshot()
        # 处理与服务器断开连接的异常情况
        if auto.find_element("./assets/images/zh_CN/exception/relogin.png", "image", 0.9, take_screenshot=False):
            auto.click_element("./assets/images/zh_CN/base/confirm.png", "image", 0.9, take_screenshot=False)
            time.sleep(20)

        # 处理登录异常情况
        if auto.find_element("./assets/images/zh_CN/exception/retry.png", "image", 0.9, take_screenshot=False):
            auto.click_element("./assets/images/zh_CN/base/confirm.png", "image", 0.9, take_screenshot=False)
            time.sleep(20)

    def get_current_screen(
        self,
        autotry=True,
        max_retries=10,
        *,
        take_screenshot=True,
        allow_text_fallback=True,
        candidate_screens=None,
    ):
        """
        通过多次尝试来识别并获取当前界面。
        :param autotry: 未识别时是否重试；桌面模式同时尝试按ESC键恢复。
        :param max_retries: 最多识别次数，触屏模式每次重新截图。
        :param take_screenshot: False 时只识别调用方提供的完整帧，不额外截图或恢复。
        :param allow_text_fallback: False 时跳过本轮文字回退 OCR，仅做模板匹配。
        :param candidate_screens: 可选的候选界面 ID 集合；提供时仅扫描这部分界面，用于启动期轻量热路径。
        :return: 如果成功识别到界面则返回True，否则返回False。
        """
        from concurrent.futures import ThreadPoolExecutor, as_completed

        touch = get_ui_profile(cfg).name == "touch_720"
        if not take_screenshot:
            pause_ctl.checkpoint()
            autotry, max_retries = False, 1
            frame = getattr(auto, "screenshot", None)
            if frame is None or frame.size != get_ui_profile(cfg).resolution:
                self._reset_screen_state()
                return False
        auto_recover = autotry and not touch
        screen_map = self.screen_map
        if candidate_screens is not None:
            candidate_set = set(candidate_screens)
            target_map = {name: definition for name, definition in screen_map.items() if name in candidate_set}
        else:
            target_map = screen_map
        found_event = threading.Event()

        def recognition_allowed():
            pause_ctl.checkpoint()
            deadline = input_deadline.get() if touch else None
            return deadline is None or time.monotonic() < deadline

        # 定义内部函数用于在线程中识别界面
        def find_screen(screen_name, screen):
            if found_event.is_set():
                return None
            try:
                result = self._find_screen_image(
                    screen,
                    "image_threshold",
                    self.SCREEN_MATCH_THRESHOLD,
                    take_screenshot=False,
                )
                if result and not found_event.is_set():
                    with self.lock:
                        if not self.current_screen or self.current_screen_threshold < result:
                            self.current_screen = screen_name
                            self.current_screen_threshold = result
                    found_event.set()
                    return screen_name
            except _FATAL_SCREEN_ERRORS:
                raise
            except Exception as e:
                self.logger.debug(f"识别界面出错：{e}")
            return None

        if not touch and self.current_screen is not None and self.current_screen in target_map and self._find_screen_image(
            target_map[self.current_screen],
            "image_threshold",
            self.SCREEN_MATCH_THRESHOLD,
            take_screenshot=take_screenshot,
        ):
            return True

        for i in range(max_retries):
            if not recognition_allowed():
                self._reset_screen_state()
                break
            if take_screenshot:
                auto.take_screenshot()
            if not recognition_allowed():
                self._reset_screen_state()
                break
            # 缓存页面也使用本轮截图，避免额外消耗一次触屏识别预算。
            if touch and self.current_screen is not None and self.current_screen in target_map and self._find_screen_image(
                target_map[self.current_screen],
                "image_threshold",
                self.SCREEN_MATCH_THRESHOLD,
                take_screenshot=False,
            ):
                if recognition_allowed():
                    return True
                self._reset_screen_state()
                break
            self._reset_screen_state()
            found_event.clear()

            import psutil
            mem = psutil.virtual_memory()
            if len(target_map) > 1 and mem.available > 2 * 1024**3:
                executor = ThreadPoolExecutor(max_workers=min(len(target_map), os.cpu_count() or 4, 8))
                try:
                    futures = [executor.submit(find_screen, name, screen) for name, screen in target_map.items()]
                    for future in as_completed(futures):
                        if future.result() is not None:
                            break
                finally:
                    # 后续导航会替换 auto.screenshot；等待已开始的识别结束，避免它们读到下一步的局部截图。
                    executor.shutdown(wait=True, cancel_futures=True)
            else:
                for name, screen in target_map.items():
                    find_screen(name, screen)
                    if self.current_screen:
                        break

            if not recognition_allowed():
                self._reset_screen_state()
                break
            if self.current_screen:
                return True

            if allow_text_fallback:
                # 图像匹配可能并发执行，OCR 回退统一在当前线程读取这一帧，并按区域复用同帧 OCR 结果。
                ocr_cache = {}
                for screen_name, definition in target_map.items():
                    if not recognition_allowed():
                        self._reset_screen_state()
                        return False
                    if self._matches_text_fallback(definition, ocr_cache=ocr_cache):
                        if not recognition_allowed():
                            self._reset_screen_state()
                            return False
                        self.current_screen = screen_name
                        return True

            if not recognition_allowed():
                self._reset_screen_state()
                break
            if auto_recover:
                self.recover_current_screen()
            else:
                self.logger.debug("未识别出任何界面，请确保游戏画面干净")
                if not autotry:
                    break
                if touch and i == 1:
                    # 退出确认弹窗盖住界面时同样识别不出任何页面：整屏只识别一次，
                    # 先试着点「继续游戏」，能取消就当这一轮白跑接着重新识别；
                    # 没这个弹窗再按悬浮球面板那条路判。
                    if handle_unknown_cloud_screen(cfg, auto, logger=self.logger):
                        self._reset_screen_state()
                        continue
                    if self.dismiss_startup_popup(take_screenshot=False):
                        self._reset_screen_state()
                        continue
                if i + 1 < max_retries:
                    delay = 0.5
                    if (deadline := input_deadline.get()) is not None:
                        delay = min(delay, max(0, deadline - time.monotonic()))
                    time.sleep(delay)

        # autotry=False 仅作只读探测（例如启动等待或恢复前检查），不应提前输出错误日志。
        if not autotry or is_touch_device(get_control_backend(cfg)):
            self.logger.debug("当前界面：未知")
        else:
            self.logger.error("当前界面：未知")
        return False

    def find_shortest_path(self, start, end):
        """
        使用宽度优先搜索（BFS）算法在界面图中查找从 start 到 end 的最短路径。
        :param start: 起始界面的ID。
        :param end: 目标界面的ID。
        :return: 最短路径列表，格式为界面的ID列表。如果不存在路径，则返回 None。
        """
        if start == end:
            # 如果起始界面和目标界面相同，直接返回目标界面
            return [end]

        visited = set()  # 用于记录已访问的界面
        queue = deque([(start, [])])  # 队列中存储的元素为(当前界面, 到达当前界面的路径列表)

        while queue:
            current_screen, path = queue.popleft()  # 取出队列中的第一个元素
            visited.add(current_screen)  # 标记当前界面为已访问

            for action in self.screen_map[current_screen]['actions']:
                next_screen = action["target_screen"]
                if next_screen not in visited:
                    new_path = path + [current_screen]  # 更新路径
                    if next_screen == end:
                        # 如果找到目标界面，返回包含目标界面的完整路径
                        return new_path + [end]
                    queue.append((next_screen, new_path))  # 将下一个界面及其路径加入队列

        # 如果遍历完所有可能的路径都没有找到目标界面，返回 None
        return None

    def can_change_from(self, start_screen, target_screen):
        """
        判断是否能从指定界面主动切换到目标界面。
        """
        if start_screen not in self.screen_map or target_screen not in self.screen_map:
            return False
        if start_screen in TOUCH_POPUPS and get_ui_profile(cfg).name == "touch_720":
            # 启动恢复也会查询可达性；弹窗由 change_to 关闭后按实际落点重新规划。
            return target_screen == start_screen or self.find_shortest_path("main", target_screen) is not None
        return self.find_shortest_path(start_screen, target_screen) is not None

    def get_switchable_screens(self, start_screen="main", include_start=True):
        """
        获取从指定界面可主动切换到的所有界面，按 BFS 顺序返回。
        :return: [(screen_id, screen_name), ...]
        """
        if start_screen not in self.screen_map:
            return []

        visited = {start_screen}
        queue = deque([start_screen])
        result = []

        if include_start:
            result.append((start_screen, self.get_name(start_screen)))

        while queue:
            current_screen = queue.popleft()
            for action in self.screen_map[current_screen]['actions']:
                next_screen = action.get("target_screen")
                if next_screen in visited or next_screen not in self.screen_map:
                    continue
                visited.add(next_screen)
                result.append((next_screen, self.get_name(next_screen)))
                queue.append(next_screen)

        return result

    def get_name(self, id):
        """
        根据界面ID获取界面名称。
        :param id: 界面的唯一标识。
        :return: 界面的名称。
        """
        return self.screen_map[id]["name"]

    def check_screen(self, target_screen, *, take_screenshot=True):
        """
        检查当前界面是否是指定的目标界面。

        :param target_screen: 目标界面的标识符。
        :param take_screenshot: 是否重新截图。
        :return: 如果当前界面是目标界面，则返回True；否则返回False。
        """
        pause_ctl.checkpoint()
        deadline = input_deadline.get() if get_ui_profile(cfg).name == "touch_720" else None
        if deadline is not None and time.monotonic() >= deadline:
            return False
        definition = self.screen_map[target_screen]
        if take_screenshot and definition.get("text_fallback"):
            auto.take_screenshot()
            take_screenshot = False
        matched = (self._find_screen_image(definition, "image", self.SCREEN_MATCH_THRESHOLD,
                                          take_screenshot=take_screenshot)
                   or self._matches_text_fallback(definition))
        pause_ctl.checkpoint()
        if deadline is not None and time.monotonic() >= deadline:
            return False
        if matched:
            self.current_screen = target_screen
            return True
        return False

    def _find_screen_image(self, definition, find_type, threshold=None, *, take_screenshot=True):
        region = definition.get("image_crop")
        if region is None:
            return self._find_image(definition["image_path"], find_type, threshold,
                                    take_screenshot=take_screenshot)

        # 导航栏里的选中态只在导航栏核对，避免命中行动摘要内容区的同形图标。
        # 对当前完整帧作局部副本，不改变并发识别和后续操作共用的截图。
        if take_screenshot:
            auto.take_screenshot()
        frame = auto.screenshot
        if frame is None or frame.size != get_ui_profile(cfg).resolution:
            return None
        path = get_ui_profile(cfg).resolve_image_path(definition["image_path"])
        template = ImageUtils.read_image(path)
        if template is None:
            raise ProfileAssetNotFoundError(tr("触屏素材文件不存在：{path}").format(path=path))
        pixels = np.asarray(frame.crop(tuple(region)).convert("RGB"))[:, :, ::-1].copy()
        score, location = ImageUtils.scale_and_match_template(pixels, template)
        self.logger.debug(f"目标图片：{path} 导航栏相似度：{score:.2f} 匹配阈值：{threshold}")
        if not np.isfinite(score) or (threshold is not None and score < threshold):
            mask_config = definition.get("image_mask")
            if not mask_config:
                return None
            # 手机图标的外圈会透出场景；云游戏画面偏糊或背景变亮时只比较图标内部。
            height, width = template.shape[:2]
            margin = mask_config["margin"]
            mask = np.zeros((height, width), np.uint8)
            mask[margin:height - margin, margin:width - margin] = 255
            result = cv2.matchTemplate(pixels, template, cv2.TM_CCOEFF_NORMED, mask=mask)
            result[~np.isfinite(result)] = -1
            _, score, _, location = cv2.minMaxLoc(result)
            self.logger.debug(f"目标图片：{path} 图标相似度：{score:.3f} 匹配阈值：{mask_config['threshold']}")
            if score < mask_config["threshold"]:
                return None
        if find_type == "image_position":
            height, width = template.shape[:2]
            return region[0] + location[0] + width // 2, region[1] + location[1] + height // 2
        return score if find_type == "image_threshold" else True

    def click_screen(self, target_screen):
        """用新画面核对界面图标，沿用同一匹配规则点按一次。"""
        pause_ctl.checkpoint()
        deadline = input_deadline.get()
        if deadline is not None and time.monotonic() >= deadline:
            return False
        definition = self.screen_map[target_screen]
        if definition.get("image_crop") is None:
            raise ValueError(f"界面图标缺少识别区域：{target_screen}")
        point = self._find_screen_image(definition, "image_position", self.SCREEN_MATCH_THRESHOLD)
        pause_ctl.checkpoint()
        if not point or (deadline is not None and time.monotonic() >= deadline):
            return False
        return auto.mouse_click(*point)

    def _matches_text_fallback(self, definition, *, ocr_cache=None):
        regions = definition.get("text_fallback")
        if not regions:
            return False
        frame = auto.screenshot
        if frame is None or frame.size != get_ui_profile(cfg).resolution:
            return False

        try:
            for region in regions:
                if "backend" in region and region["backend"] != get_control_backend(cfg):
                    return False
                crop_key = tuple(region["crop"])
                if ocr_cache is not None and crop_key in ocr_cache:
                    lines = ocr_cache[crop_key]
                else:
                    pixels = np.asarray(frame.crop(crop_key))
                    if pixels.size == 0 or int(pixels.max()) <= 16:
                        lines = ()
                    else:
                        lines = ocr.recognize_multi_lines(pixels) or ()
                        pause_ctl.check_stop()
                    if ocr_cache is not None:
                        ocr_cache[crop_key] = lines
                if "instance_types" in region:
                    # 与副本入口使用同一份名称目录；赤萼页面显示花蕾名，其他类型显示副本名。
                    from tasks.power.policy import normalize_instance_name

                    catalog = get_raw_instance_names()
                    targets = tuple(
                        normalize_instance_name(name.replace("2", ""))
                        for kind in region["instance_types"]
                        for name in (catalog[kind].values() if kind == "拟造花萼（赤）" else catalog[kind])
                        if name not in ("无", "跳过")
                    )
                    texts = (normalize_instance_name(text) for _, (text, _) in lines)
                else:
                    targets = (region["text"],)
                    texts = ("".join(text.split()) for _, (text, _) in lines)
                if not any(target in text if region.get("include") else text == target
                           for text in texts for target in targets):
                    return False
        except _FATAL_SCREEN_ERRORS:
            raise
        except Exception as error:
            self.logger.debug(f"识别{definition['name']}的界面文字失败：{error}")
            return False

        self.logger.debug(f"已通过界面文字识别：{definition['name']}")
        return True

    def _find_image(self, image_path, find_type, threshold=None, **kwargs):
        """
        支持 image_path 为字符串或字符串列表（或元组）。
        当 image_path 为列表时，对列表内的图片进行“或”匹配：
        - 对于 'image_threshold' 类型，返回最高的匹配阈值（float）或 None。
        - 对于其他类型，返回第一个被匹配到的结果（与 auto.find_element 的返回值一致）或 None。
        其他参数会透传给 auto.find_element。
        """
        try:
            if isinstance(image_path, (list, tuple)):
                best = None
                for p in image_path:
                    try:
                        r = auto.find_element(p, find_type, threshold, **kwargs)
                    except _FATAL_SCREEN_ERRORS:
                        raise
                    except Exception as e:
                        self.logger.debug(f"查找图片 {p} 出错: {e}")
                        r = None
                    if r:
                        if find_type == 'image_threshold':
                            if best is None or r > best:
                                best = r
                        else:
                            return r
                return best
            else:
                return auto.find_element(image_path, find_type, threshold, **kwargs)
        except _FATAL_SCREEN_ERRORS:
            # 窗口不可用或素材缺失应向上报告，不能当作未匹配反复重试。
            raise
        except Exception as e:
            self.logger.debug(f"_find_image 出错: {e}")
            return None

    def log_and_raise(self, log_message, error_message):
        """
        记录错误日志并抛出异常
        """
        raise_if_cloud_floating_ball(cfg, auto, logger=self.logger, take_screenshot=True)
        self.logger.error(log_message)
        backend = get_control_backend(cfg)
        if backend == "local":
            self.logger.error("请关闭帧率监控HUD、微星小飞机、游戏加加、HDR或N卡游戏滤镜等等任何可能影响游戏画面的软件")
            self.logger.error("你可以通过 工具箱-游戏截图 判断当前游戏画面是否被正确获取")
        elif backend == "cloud":
            self.logger.error("使用云·星穹铁道请确保网络正常，浏览器能正常加载游戏画面")
        raise RuntimeError(error_message)

    def close_item_reward(self):
        """有界关闭触屏奖励弹窗，识别实际返回的页面后再交还导航。"""
        return self._close_touch_popup("item_reward")

    def close_lightcone_reward(self):
        """关闭光锥展示；多张光锥沿用同一时限与点按预算。"""
        return self._close_touch_popup("lightcone_reward")

    def _close_touch_popup(self, popup):
        config = TOUCH_POPUPS[popup]
        label, max_attempts = config["label"], config["max_attempts"]
        attempts, retry_after = 0, 0.0
        sent = False

        def dispatched(sent_at):
            nonlocal attempts, retry_after, sent
            if sent:
                return
            sent = True
            attempts += 1
            retry_after = sent_at + config["cooldown"]

        with limit_input_deadline(time.monotonic() + config["timeout"]), screenshot_retry_timeout(2):
            deadline = input_deadline.get()
            while True:
                pause_ctl.checkpoint()
                if time.monotonic() >= deadline:
                    break
                try:
                    if self.check_screen(popup):
                        if attempts < max_attempts and time.monotonic() >= retry_after:
                            pause_ctl.checkpoint()
                            if time.monotonic() >= deadline:
                                break
                            age = getattr(auto, "screenshot_age", None)
                            if isinstance(age, (int, float)) and age >= _STALE_CLICK_SCREENSHOT_AGE:
                                self.logger.debug(f"{label}画面已过期，等待新画面确认后关闭")
                            else:
                                sent = False
                                with observe_input_dispatch(dispatched):
                                    if getattr(getattr(auto, "input_handler", None), "reports_dispatch", False) is not True:
                                        dispatched(time.monotonic())
                                    delivered = auto.click_element(config["point"], "crop", take_screenshot=False)
                                self.logger.debug(f"关闭{label} {attempts}/{max_attempts}：点按回执={delivered}")
                    elif self.get_current_screen(autotry=False, max_retries=1, take_screenshot=False):
                        pause_ctl.checkpoint()
                        if self.current_screen != popup and time.monotonic() < deadline:
                            self.logger.info(f"当前界面：{green(self.get_name(self.current_screen))}")
                            return True
                except Exception as error:
                    if isinstance(error, (AdbError, WebCloudError, GameWindowLost, InputInterrupted,
                                          ProfileAssetNotFoundError, TouchProfileInputError)) and not (
                        getattr(error, "frame_only", False)
                        or getattr(error, "code", None) in ("frame_timeout", "frame_clock_unavailable")
                    ):
                        raise
                    self.logger.debug(f"{label}关闭暂未确认：{error}")
                time.sleep(min(0.3, max(0, deadline - time.monotonic())))
        self.logger.warning(f"{label}未能确认关闭，已停止本次收尾")
        return False

    def ensure_current_screen_is_clean(self, *, autotry=True):
        """
        确保当前游戏界面可以被正确识别
        """
        if not self.get_current_screen(autotry=autotry):
            self.log_and_raise("无法识别当前游戏界面", "无法识别当前游戏界面")

    def get_operations(self, current_screen, next_screen):
        """
        获取从当前界面到下一个界面的操作序列
        """
        return [action["actions_list"] for action in self.screen_map[current_screen]['actions'] if action["target_screen"] == next_screen][0]

    def get_timeout_operations(self, current_screen, next_screen):
        """
        获取从当前界面切换到下一个界面超时后的操作序列（可选）
        """
        for action in self.screen_map[current_screen]['actions']:
            if action["target_screen"] == next_screen:
                return action.get("actions_list_on_timeout", [])
        return []

    def perform_operations(self, operations):
        """
        执行一系列操作，每个操作是一个可执行的函数调用字符串
        :param operations: 包含可执行函数调用的字符串列表
        :return: 有失败回执时为 False，无明确回执时为 None，否则为 True
        """
        succeeded = True
        for index, operation_str in enumerate(operations, 1):
            try:
                # 使用eval执行字符串表示的函数调用，提供配置变量的访问
                result = eval(
                    operation_str,
                    {
                        "__builtins__": __builtins__,
                        "auto": auto,
                        "screen": self,
                        "time": time,
                        "cfg": cfg,
                    },
                )
                result = bool(result) if result is not None else None
                self.logger.debug(
                    f"导航操作 {index}：result={result} last_click_status={getattr(auto, 'last_click_status', None)}"
                )
                if result is False:
                    succeeded = False
                elif result is None and succeeded is True:
                    succeeded = None
            except (AdbError, WebCloudError, GameWindowLost, InputInterrupted, TouchProfileInputError, ProfileAssetNotFoundError):
                # 用户需处理的输入中断、云游戏断线、触屏不支持的操作和缺少素材都直接报告。
                raise
            except Exception as e:
                succeeded = False
                self.logger.debug(
                    f"导航操作 {index}：result=False last_click_status={getattr(auto, 'last_click_status', None)} 未知的操作: {e}"
                )
        return succeeded

    def wait_for_screen_change(self, next_screen, max_recursion=2, timeout_operations=None, *,
                               autotry=True, on_timeout=None, current_screen=None, operations=None,
                               operations_succeeded=None):
        """
        等待界面切换，如果未成功则根据重试次数决定是否重试
        :param timeout_operations: 超时后执行的可选操作列表，执行后会再次检测界面
        :param on_timeout: 超时操作和重试均未到达目标时调用，恢复到目标后返回 True
        :param current_screen: 本跳原界面；触屏新帧确认仍在原页时，允许补发一次 operations
        """
        def check_deadline():
            deadline = input_deadline.get()
            if deadline is not None and getattr(time, "monotonic", _real_monotonic)() >= deadline:
                self.log_and_raise(f"切换到 {self.get_name(next_screen)} 等待超时", "无法切换到指定游戏界面")

        can_resend = (get_ui_profile(cfg).name == "touch_720" and current_screen is not None and bool(operations))
        for attempt in range(20):
            self.logger.debug(f"等待：{self.get_name(next_screen)}")
            if self.check_screen(next_screen):
                self.logger.info(f"切换到：{green(self.get_name(next_screen))}")
                time.sleep(self.wait_screen_change_time)
                break
            check_deadline()
            if attempt in (2, 8):
                # 退出确认弹窗会把整块画面盖住，任何界面都识别不出来。按几秒一帧的节奏试着
                # 点掉它，不占别的重试额度；万一真是别的弹窗就照原样继续等。
                if dismiss_exit_confirm_on_screen(cfg, auto, logger=self.logger):
                    check_deadline()
                    continue
            if can_resend and attempt < 19 and (operations_succeeded is False or attempt >= 5):
                # 复用刚检测目标时取得的新帧；未知界面或转场期间不能重发旧坐标。
                on_origin = self.check_screen(current_screen, take_screenshot=False)
                check_deadline()
                if on_origin is True:
                    pause_ctl.checkpoint()
                    check_deadline()
                    can_resend = False
                    self.logger.debug(f"仍在 {self.get_name(current_screen)}，补发一次切换到 {self.get_name(next_screen)} 的操作")
                    self.perform_operations(operations)
                    check_deadline()
            time.sleep(0.5)
        else:
            check_deadline()
            if timeout_operations:
                self.logger.warning(f"切换到 {self.get_name(next_screen)} 超时，执行超时操作后重新检测")
                self.perform_operations(timeout_operations)
                for _ in range(20):
                    self.logger.debug(f"等待：{self.get_name(next_screen)}")
                    if self.check_screen(next_screen):
                        self.logger.info(f"切换到：{green(self.get_name(next_screen))}")
                        time.sleep(self.wait_screen_change_time)
                        return
                    check_deadline()
                    time.sleep(0.5)
            check_deadline()
            self.wait_screen_change_time = 1
            if max_recursion > 0:
                self.logger.warning(f"切换到 {self.get_name(next_screen)} 超时，准备重试")
                self.change_to(next_screen, max_recursion=max_recursion - 1, autotry=autotry,
                               on_timeout=on_timeout)
            elif on_timeout is not None and on_timeout():
                if self.current_screen != next_screen:
                    self.current_screen = next_screen
                    self.logger.info(f"切换到：{green(self.get_name(next_screen))}")
                    time.sleep(self.wait_screen_change_time)
            else:
                self.log_and_raise(f"无法切换到 {self.get_name(next_screen)}", "无法切换到指定游戏界面")

    def _switch_screen(self, current_screen, next_screen, max_recursion, *, autotry, on_timeout):
        """
        执行从当前界面到下一个界面的切换操作，并处理重试逻辑
        """
        operations = self.get_operations(current_screen, next_screen)
        timeout_operations = self.get_timeout_operations(current_screen, next_screen)
        succeeded = self.perform_operations(operations)
        self.wait_for_screen_change(next_screen, max_recursion, timeout_operations or None,
                                    autotry=autotry, on_timeout=on_timeout, current_screen=current_screen,
                                    operations=operations, operations_succeeded=succeeded)

    def _navigate_through_path(self, path, max_recursion, *, autotry, on_timeout):
        """
        沿着找到的路径导航，执行切换操作
        """
        count = len(path) - 1
        if count:
            self.logger.info(f"当前界面：{green(self.get_name(self.current_screen))}")
            for i in range(count):
                self._switch_screen(path[i], path[i + 1], max_recursion, autotry=autotry,
                                    on_timeout=on_timeout if i == count - 1 else None)

    def change_to(self, target_screen, max_recursion=2, *, autotry=True, on_timeout=None):
        """
        切换到目标界面，如果失败则退出进程
        :param target_screen: 目标界面
        :param max_recursion: 重试次数
        :param autotry: 未识别界面时是否执行自动恢复动作
        :param on_timeout: 仅在等待最终目标超时时尝试恢复
        """

        self.ensure_current_screen_is_clean(autotry=autotry)

        if get_ui_profile(cfg).name == "touch_720":
            for _ in range(4):
                popup = self.current_screen
                if popup == target_screen:
                    return
                if popup not in TOUCH_POPUPS:
                    break
                close = self.close_item_reward if popup == "item_reward" else self.close_lightcone_reward
                if not close():
                    label = TOUCH_POPUPS[popup]["label"]
                    self.log_and_raise(f"{label}未能关闭，无法继续导航", f"无法关闭{label}")
            if self.current_screen == target_screen:
                return
            if self.current_screen in TOUCH_POPUPS:
                label = TOUCH_POPUPS[self.current_screen]["label"]
                self.log_and_raise(f"{label}未能关闭，无法继续导航", f"无法关闭{label}")

        path = self.find_shortest_path(self.current_screen, target_screen)
        if not path:
            self.log_and_raise(f"无法从 {self.get_name(self.current_screen)} 切换到 {self.get_name(target_screen)}", "无法切换到指定游戏界面")

        self._navigate_through_path(path, max_recursion, autotry=autotry, on_timeout=on_timeout)
        self.current_screen = target_screen
