"""共用的 Android 冷启动检查，复用触屏 720p 素材。"""
from pathlib import Path
import time

import cv2
import numpy as np

from module.automation import auto
from module.automation.input_base import limit_input_deadline, observe_input_dispatch
from module.game.adb_transport import AdbError
from module.localization import tr
from module.logger import log
from module.screen import screen
from utils.image_utils import ImageUtils
from utils.pause import RunStopRequested, pause_ctl


_TEMPLATES = {
    "click_enter": (540, 620, 740, 705),
    "start_game": (540, 480, 740, 550),
    "monthly_card_claim": (671, 307, 794, 508),
    "monthly_card_reward": (587, 298, 693, 417),
    "monthly_card_prompt": (548, 663, 733, 710),
}
_MONTHLY_CARD_RETRY_DELAY = 4.0
_MONTHLY_CARD_MAX_TAPS = 2
# 标题页「点击进入」连续多次点按后仍未离开画面时的预警与提前中止阈值。
_ENTER_UNRESPONSIVE_WARN_TAPS = 6
_ENTER_UNRESPONSIVE_WARN_SECONDS = 25.0
_ENTER_UNRESPONSIVE_FAIL_TAPS = 15
_ENTER_UNRESPONSIVE_FAIL_SECONDS = 90.0
_ENTER_ABSENCE_RESET_FRAMES = 3


def _load_template(name):
    path = Path("assets/touch_720/images/screen") / f"{name}.png"
    template = ImageUtils.read_image(path)
    if template is None:
        raise AdbError("template_missing", tr("无法读取 ADB 启动所需的触屏素材：{path}").format(path=path))
    return template


def _match(image, name, template):
    x, y, right, bottom = _TEMPLATES[name]
    crop = cv2.cvtColor(np.asarray(image.crop((x, y, right, bottom))), cv2.COLOR_RGB2BGR)
    score, (left, top) = ImageUtils.scale_and_match_template(crop, template)
    log.debug(f"ADB 启动模板 {name} 区域={_TEMPLATES[name]} 相似度={score:.3f} 阈值=0.90")
    if score < 0.90:
        return None
    height, width = template.shape[:2]
    return x + left + width // 2, y + top + height // 2


class _MonthlyCard:
    def __init__(self):
        self.seen = False
        self.stage = "monthly_card_claim"
        self.taps = 0
        self.retry_at = 0.0

    def _input_sent(self, sent_at):
        self.taps += 1
        self.retry_at = sent_at + _MONTHLY_CARD_RETRY_DELAY

    def handle(self, image, templates, controller, inputs, deadline):
        if not screen.check_screen("monthly_card", take_screenshot=False):
            return False
        self.seen = True

        # 领奖动画和结果页共用底部提示，看到星琼卡片后才关闭。
        if self.stage == "monthly_card_claim" and _match(image, "monthly_card_reward", templates["monthly_card_reward"]):
            self.stage = "monthly_card_reward"
            self.taps = 0
            self.retry_at = 0.0
        elif not _match(image, self.stage, templates[self.stage]):
            return True

        if self.taps < _MONTHLY_CARD_MAX_TAPS and time.monotonic() >= self.retry_at:
            point = _match(image, "monthly_card_prompt", templates["monthly_card_prompt"])
            pause_ctl.check_stop()
            if point and time.monotonic() < deadline:
                with observe_input_dispatch(self._input_sent, deadline=deadline):
                    if inputs.mouse_click(*point):
                        action = "领取" if self.stage == "monthly_card_claim" else "关闭"
                        controller.log_info(f"ADB 已点按{action}列车补给")
        return True


class _EnterTapWatch:
    """监测标题页「点击进入」连续点按后是否始终无响应，避免无休止干等超时。"""

    def __init__(self):
        self.taps = 0
        self.first_tap_at = None
        self.absent_frames = 0
        self.warned = False
        self.last_matched = False

    def reset(self):
        self.taps = 0
        self.first_tap_at = None
        self.absent_frames = 0
        self.last_matched = False

    def observe_frame(self, matched):
        self.last_matched = matched
        if matched:
            self.absent_frames = 0
            return
        self.absent_frames += 1
        if self.absent_frames >= _ENTER_ABSENCE_RESET_FRAMES:
            self.reset()

    def record_tap(self, now, controller):
        if self.taps == 0:
            self.first_tap_at = now
        self.taps += 1
        self.absent_frames = 0
        self.last_matched = True
        elapsed = now - self.first_tap_at
        if not self.warned and self.taps >= _ENTER_UNRESPONSIVE_WARN_TAPS and elapsed >= _ENTER_UNRESPONSIVE_WARN_SECONDS:
            self.warned = True
            log.warning(
                f"已连续点按标题进入界面 {self.taps} 次（约 {int(elapsed)} 秒）仍未进入游戏，"
                "可能是系统拦截了模拟点按或游戏弹出提示"
            )
            notify = getattr(controller, "report_startup_input_unresponsive", None)
            if notify is not None:
                try:
                    notify(self.taps, elapsed)
                except RunStopRequested:
                    raise
                except Exception as error:
                    log.debug(f"ADB 标题点按无响应提示未能交给界面：{error}")

    def should_fail(self, now):
        return (
            self.first_tap_at is not None
            and self.taps >= _ENTER_UNRESPONSIVE_FAIL_TAPS
            and (now - self.first_tap_at) >= _ENTER_UNRESPONSIVE_FAIL_SECONDS
        )

    def timed_out_unresponsive(self):
        return self.taps >= _ENTER_UNRESPONSIVE_WARN_TAPS and self.last_matched

    @staticmethod
    def log_evidence(controller, deadline):
        collector = getattr(controller, "log_startup_evidence", None)
        if collector is None:
            return
        try:
            collector(deadline)
        except RunStopRequested:
            raise
        except Exception as error:
            log.debug(f"ADB 点按无响应系统诊断不可用：{error}")

    @staticmethod
    def error():
        return AdbError(
            "touch_unresponsive",
            tr("已连续多次点按标题界面仍无响应，请检查游戏是否有弹窗挡住画面，"
               "或检查设备是否拦截了模拟点按（如 OPPO / 一加 / 真我「禁止权限监控」、小米「USB 调试（安全设置）」）"),
        )


def wait_for_game(controller, timeout, *, recover=None, recover_without_frame=None):
    """点按标题进入，处理列车补给弹窗，等待游戏可操作。"""
    deadline = time.monotonic() + timeout
    cloud = None
    if getattr(getattr(controller, "game_client", None), "cloud", False) is True:
        from module.game.adb_cloud import CloudAppStartup
        cloud = CloudAppStartup(controller.cfg, timeout, deadline, notify=getattr(controller, "report_cloud_state", None))
    templates = {name: _load_template(name) for name in _TEMPLATES}
    inputs = controller.get_input_handler()
    monthly_card = _MonthlyCard()
    enter_watch = _EnterTapWatch()
    next_enter = 0.0
    next_recovery = 0.0
    while time.monotonic() < (cloud.deadline if cloud else deadline):
        if cloud:
            deadline = cloud.deadline
        pause_ctl.checkpoint()
        try:
            frame = controller.capture_frame(fresh=monthly_card.seen, health_deadline=deadline)
        except AdbError as error:
            if not cloud or not error.frame_only:
                raise
            log.debug(f"ADB 云 App 取帧暂时不可用，等待新画面：{error}")
            frame = False
        pause_ctl.check_stop()
        if cloud:
            cloud.check_queue_exit(controller)
            deadline = cloud.deadline
        if time.monotonic() >= deadline:
            break
        if frame:
            image = frame[0]
            auto.screenshot, auto.screenshot_pos, auto.screenshot_scale_factor = frame
            if monthly_card.handle(image, templates, controller, inputs, deadline):
                enter_watch.reset()
                time.sleep(0.35)
                continue
            with limit_input_deadline(deadline):
                if screen.get_current_screen(autotry=False, max_retries=1, take_screenshot=False):
                    return screen.current_screen
            point = None
            if time.monotonic() >= next_enter:
                point = _match(image, "click_enter", templates["click_enter"])
                if point is None:
                    point = _match(image, "start_game", templates["start_game"])
                enter_watch.observe_frame(point is not None)
            if point is not None:
                if cloud:
                    cloud.game_frame_seen()
                    deadline = cloud.deadline
                with limit_input_deadline(deadline):
                    if time.monotonic() < deadline and inputs.mouse_click(*point):
                        controller.log_info("ADB 已点按标题进入")
                        now = time.monotonic()
                        next_enter = now + 4
                        enter_watch.record_tap(now, controller)
                        if enter_watch.should_fail(now):
                            enter_watch.log_evidence(controller, deadline)
                            raise enter_watch.error()
            elif cloud and cloud.handle(image, inputs):
                time.sleep(0.35)
                continue
            elif recover is not None and max(next_enter, next_recovery) <= time.monotonic() < deadline:
                with limit_input_deadline(deadline):
                    recover()
                next_recovery = time.monotonic() + 4
        else:
            if getattr(controller, "_sdk_window", False):
                enter_watch.reset()
            else:
                enter_watch.observe_frame(False)
            if recover_without_frame is not None:
                recover_without_frame(deadline)
        time.sleep(0.35)
    if monthly_card.seen:
        raise AdbError("game_start_timeout", tr("等待列车补给弹窗关闭并返回主界面超时，请在游戏中检查领取状态"))
    if enter_watch.timed_out_unresponsive():
        raise enter_watch.error()
    if cloud:
        raise cloud.timeout_error()
    raise AdbError("game_start_timeout", tr("ADB 启动超时，请在安卓设备上检查是否需要登录或更新游戏"))
