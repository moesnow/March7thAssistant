"""二相乐园游梦记的截图、输入、暂停卡点与自动剧情跳过适配。

复用项目现有 `module.automation`、`module.ocr`、`utils.pause.pause_ctl`
和 `utils.autoplot_detector.SceneDetector`，同时兼容本地前/后台模式与云游戏（pc_1080）。
安卓网页版也是云游戏的电脑界面，只有取帧和识别计时不同。
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import re
import sys
import time
from typing import Callable

import numpy as np
from PIL import Image

from tools.dreamland.vision import (
    CANONICAL_HEIGHT,
    CANONICAL_WIDTH,
    in_battle,
    norm_xy,
    to_canonical_bgr,
)


class GameUnavailable(RuntimeError):
    """游戏窗口或云游戏截图暂时不可用。"""


class EpilogueWalkRequired(RuntimeError):
    """主线 10 关已完成，到达尾声「『嗯呢』乐园交响·回旋」跑图节点，需用户手动跑图后再次运行。"""

    reason = "dreamland_epilogue_walk"


class PrerequisiteRequired(RuntimeError):
    """活动前置任务「『嗯呢』乐园交响·序奏」自动推进失败，需用户手动完成并解锁「深潜探索-二维市区」后再运行。"""

    reason = "dreamland_prerequisite_failed"


@dataclass(frozen=True)
class OcrLine:
    text: str
    score: float
    cx: float  # 1920x1080 像素中心 X
    cy: float  # 1920x1080 像素中心 Y
    box: tuple[float, float, float, float]  # x1, y1, x2, y2 (1920x1080)


@dataclass(frozen=True)
class Frame:
    image: Image.Image
    bgr: np.ndarray
    region: tuple[int, int, int, int]
    scale: float


_paused_total = 0.0
# 手机识别一次整屏要几秒，超出这个秒数的部分不计入各步时限。
ANDROID_OCR_BUDGET = 0.6


def _global_paused_seconds() -> float:
    from utils.pause import pause_ctl

    return float(getattr(pause_ctl, "paused_seconds", 0.0) or 0.0)


def paused_seconds() -> float:
    return _paused_total + _global_paused_seconds()


def work_clock() -> float:
    """不含暂停时长的单调时钟，避免用户暂停后触发超时。"""
    return time.monotonic() - paused_seconds()


def wait_out_pause() -> bool:
    """响应全局暂停与停止信号，返回本次是否经历过暂停。"""
    from utils.pause import pause_ctl

    pause_ctl.check_stop()
    if not pause_ctl.is_paused():
        return False
    pause_ctl.checkpoint()
    return True


def sleep_work(seconds: float) -> None:
    """可随时响应暂停/停止的短等待。"""
    deadline = work_clock() + max(0.0, float(seconds))
    while True:
        wait_out_pause()
        remaining = deadline - work_clock()
        if remaining <= 0:
            return
        time.sleep(min(0.1, remaining))


def _credit_passive_wait(elapsed: float) -> None:
    global _paused_total
    if elapsed > 0:
        _paused_total += elapsed


def sleep_passive_story(seconds: float) -> None:
    """不跳过剧情时的静默等待：照常响应暂停/停止，且不计入任务超时时钟 `work_clock()`。"""
    target_end = time.monotonic() + max(0.0, float(seconds))
    while True:
        wait_out_pause()
        remaining = target_end - time.monotonic()
        if remaining <= 0:
            return
        t0 = time.monotonic()
        time.sleep(min(0.1, remaining))
        _credit_passive_wait(time.monotonic() - t0)


def should_skip_story() -> bool:
    """读取二相乐园游梦记专属开关「跳过剧情」（默认 False，不跳过剧情）。"""
    from module.config import cfg

    return bool(cfg.get_value("dreamland_skip_story", False))


def is_story_dialogue_active() -> bool:
    """只读检测当前是否处于剧情对话/过场画面（绝不触发点击，供不跳过剧情模式判断）。"""
    from module.automation import auto
    from utils.autoplot_config import Crop, Img, Threshold
    from utils.autoplot_detector import SceneDetector

    if SceneDetector.is_dialog_scene() or SceneDetector.has_dialog_options():
        return True
    try:
        return bool(
            auto.find_element(
                Img.SKIP_MODEL,
                "yolo",
                Threshold.SKIP_YOLO,
                crop=Crop.SKIP_BUTTON,
            )
        )
    except Exception:
        return False


def control_backend() -> str:
    from module.config import cfg
    from module.config.platform import get_control_backend, get_ui_profile

    backend = get_control_backend(cfg)
    if backend not in {"local", "cloud"} or get_ui_profile(cfg).name != "pc_1080":
        raise ValueError("二相乐园游梦记目前支持本地和云游戏的电脑界面")
    if backend == "local" and sys.platform != "win32":
        raise ValueError("本地游戏仅支持 Windows，其他平台请使用云游戏")
    return backend


def prepare_game() -> None:
    """源码调试入口连接已在运行的游戏，不重启客户端。"""
    backend = control_backend()
    from module.game import get_game_controller
    from tasks import game

    game.prepare_game_connection(backend, "pc_1080")
    if backend == "cloud":
        if not game.connect_to_running_cloud_game():
            raise GameUnavailable("无法连接正在运行的云游戏，请先进入云游戏后重新运行")
    else:
        get_game_controller(backend).switch_to_game()


@contextmanager
def fast_input():
    """任务期间临时关闭 pyautogui 默认 0.1s 停顿，加速拖拽放卡。"""
    if control_backend() == "cloud":
        yield
        return
    import pyautogui

    previous = pyautogui.PAUSE
    pyautogui.PAUSE = 0
    try:
        yield
    finally:
        pyautogui.PAUSE = previous


def _is_cloud_session_active(controller) -> bool:
    """判断云游戏控制器当前是否持有活跃会话（兼容 Selenium 与 macOS WebKit）。"""
    is_active = getattr(controller, "is_session_active", None)
    if callable(is_active):
        return bool(is_active())
    return getattr(controller, "driver", None) is not None


def capture_frame() -> Frame:
    """抓取当前游戏画面并同步到 `auto.screenshot*`，返回带 1920x1080 BGR 的 Frame。"""
    from module.automation import auto
    from module.automation.input_base import background_enabled
    from module.automation.screenshot import Screenshot
    from module.config import cfg

    wait_out_pause()
    backend = control_backend()
    if backend == "cloud" and sys.platform == "android":
        # 网页版的控制器自己重试取帧和重连，失败时抛出带错误码的 WebCloudError，由任务入口处理。
        result = Screenshot.take_screenshot(cfg.game_title_name)
    elif backend == "cloud":
        from http.client import HTTPException
        from module.game import get_game_controller
        from selenium.common.exceptions import WebDriverException

        controller = get_game_controller(backend)
        if not _is_cloud_session_active(controller):
            raise GameUnavailable("云游戏尚未连接，请先进入云游戏")
        try:
            result = Screenshot.take_screenshot(cfg.game_title_name)
        except (OSError, HTTPException, WebDriverException) as error:
            raise GameUnavailable(f"云游戏截图暂时不可用：{error}") from error
    else:
        from utils.dpi import configure_dpi_awareness

        configure_dpi_awareness()
        window = Screenshot.get_window(cfg.game_title_name)
        if not window:
            raise GameUnavailable("没有找到星穹铁道窗口，请打开游戏")
        result = Screenshot.take_screenshot(cfg.game_title_name, require_background=background_enabled(cfg))
    if not result:
        raise GameUnavailable("无法截取游戏画面，请确认游戏窗口或云游戏会话可用")
    image, region, scale = result
    auto.screenshot, auto.screenshot_pos, auto.screenshot_scale_factor = image, region, scale
    bgr = to_canonical_bgr(image)
    return Frame(image=image, bgr=bgr, region=region, scale=scale)


def wait_for_frame(timeout: float = 45.0) -> Frame:
    deadline = work_clock() + max(1.0, float(timeout))
    last_error: Exception | None = None
    while True:
        wait_out_pause()
        try:
            return capture_frame()
        except GameUnavailable as error:
            last_error = error
            if work_clock() >= deadline:
                raise GameUnavailable(str(last_error)) from last_error
            sleep_work(0.8)


def ocr_frame(frame: Frame, *, min_score: float = 0.65) -> list[OcrLine]:
    """对整帧执行 OCR，并把坐标归一化到 1920x1080 基准空间。"""
    from module.ocr import ocr

    wait_out_pause()
    started = time.monotonic()
    raw = ocr.recognize_multi_lines(frame.image) or ()
    if sys.platform == "android":
        _credit_passive_wait(time.monotonic() - started - ANDROID_OCR_BUDGET)
    width, height = frame.image.size
    sx = CANONICAL_WIDTH / max(1, width)
    sy = CANONICAL_HEIGHT / max(1, height)
    lines: list[OcrLine] = []
    for box, (text, score) in raw:
        if score < min_score or not text:
            continue
        xs = [p[0] * sx for p in box]
        ys = [p[1] * sy for p in box]
        lines.append(
            OcrLine(
                text=str(text).strip(),
                score=float(score),
                cx=sum(xs) / len(xs),
                cy=sum(ys) / len(ys),
                box=(min(xs), min(ys), max(xs), max(ys)),
            )
        )
    return lines


def joined_text(lines: list[OcrLine]) -> str:
    return " | ".join(line.text for line in lines)


def find_line(
    lines: list[OcrLine],
    *keywords: str,
    exact: bool = False,
    y_range: tuple[float, float] | None = None,
    x_range: tuple[float, float] | None = None,
) -> OcrLine | None:
    for line in lines:
        if y_range and not (y_range[0] <= line.cy <= y_range[1]):
            continue
        if x_range and not (x_range[0] <= line.cx <= x_range[1]):
            continue
        for kw in keywords:
            if (line.text == kw) if exact else (kw in line.text):
                return line
    return None


def _to_screen_points(frame: Frame, *norm_points: tuple[float, float]):
    from module.automation import auto

    auto.screenshot, auto.screenshot_pos, auto.screenshot_scale_factor = (
        frame.image,
        frame.region,
        frame.scale,
    )
    return auto._window_points(*norm_points)


def click_xy(frame: Frame, x: float, y: float) -> bool:
    """点击 1920x1080 坐标（经过暂停卡点并适配当前窗口分辨率与前/后台/云后端）。"""
    from module.automation import auto
    from utils.pause import pause_ctl

    wait_out_pause()
    pause_ctl.check_stop()
    (pt,) = _to_screen_points(frame, norm_xy(x, y))
    # 前台关闭 pyautogui.PAUSE 时先移光标等待 2 帧，避免 Unity 引导遮罩按旧光标位置吞掉点击。
    if not getattr(auto.input_handler, "is_background", False):
        auto.input_handler.mouse_move(*pt)
        time.sleep(0.03)
    if auto.input_handler.mouse_down(*pt) is False:
        return False
    try:
        time.sleep(0.05)
    finally:
        auto.input_handler.mouse_up()
    return True


def drag_xy(
    frame: Frame,
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    *,
    duration: float = 0.22,
    end_pause: float = 0.05,
) -> bool:
    """从 (x1, y1) 拖到 (x2, y2)（1920x1080 坐标）。"""
    from module.automation import auto
    from utils.pause import pause_ctl

    wait_out_pause()
    pause_ctl.check_stop()
    p1, p2 = _to_screen_points(frame, norm_xy(x1, y1), norm_xy(x2, y2))
    # 前台关闭 pyautogui.PAUSE 时先移光标等待 2 帧，让 Unity 引导遮罩与棋盘单位先命中源格再按下拖动。
    if not getattr(auto.input_handler, "is_background", False):
        auto.input_handler.mouse_move(*p1)
        time.sleep(0.035)
    return bool(auto.input_handler.mouse_drag(*p1, *p2, duration=duration, end_pause=end_pause))


def press_key(key: str, *, hold: float = 0.2) -> bool:
    from module.automation import auto
    from utils.pause import pause_ctl

    wait_out_pause()
    pause_ctl.check_stop()
    return bool(auto.input_handler.press_key(key, hold))


def scroll_at(frame: Frame, x: float, y: float, clicks: int) -> bool:
    """在指定 1920x1080 坐标处滚轮滚动（负值向下）。"""
    from module.automation import auto
    from utils.pause import pause_ctl

    wait_out_pause()
    pause_ctl.check_stop()
    (pt,) = _to_screen_points(frame, norm_xy(x, y))
    auto.input_handler.mouse_move(*pt)
    time.sleep(0.05)
    direction = -1 if clicks < 0 else 1
    auto.input_handler.mouse_scroll(abs(int(clicks)), direction)
    return True


def interact_hotkey() -> str:
    from module.config import cfg

    return cfg.get_game_hotkey("hotkey_interact", "f")


def message_hotkey() -> str:
    from module.config import cfg

    return cfg.get_game_hotkey("hotkey_message", "p")


def has_overworld_hud(lines: list[OcrLine]) -> bool:
    """判断当前是否为大世界探索界面（兼容本地右上角延迟与无 XXms 的网页云游戏大世界 HUD）。"""
    for ln in lines:
        if ln.cx >= 1750 and ln.cy <= 170 and re.fullmatch(r"\d+\s*ms", ln.text.lower()):
            return True
    text = joined_text(lines)
    if any(k in text for k in ("异容所", "状态效果", "前往任务目标")):
        return True
    # 排除已知的非大世界菜单/活动/弹窗界面，避免误判手机菜单、任务页或活动页。
    if any(
        k in text
        for k in (
            "旅情事记",
            "活动札记",
            "全部任务",
            "深潜探索",
            "选择作战邦布",
            "敌人详情",
            "挑战成功",
            "挑战失败",
            "新消息通知",
            "请选择联系人",
            "限时奖励",
            "危机悬赏",
            "狸狸情报网",
            "信号追踪",
            "是否传送",
        )
    ):
        return False
    # 序奏前置阶段大世界左侧任务追踪文案。
    if "导航" not in text and any(
        k in text
        for k in ("查看三月七的短信", "为三月七拍照留念", "调查奇怪的电视", "调查神秘的电脑")
    ):
        return True
    # 左侧跨星球/常规任务追踪文案（网页云游戏无 XXms 时常见）。
    for ln in lines:
        if ln.cx <= 560 and 160 <= ln.cy <= 560 and any(k in ln.text for k in ("请前往", "前往目标", "前往指定")):
            return True
    # 左下角聊天快捷键 Enter 搭配左上地图名 / 左侧追踪 / 右侧编队栏 / 大世界常见地标。
    has_enter = any(
        ln.text.strip().lower() == "enter" and ln.cx <= 280 and ln.cy >= 900
        for ln in lines
    )
    if has_enter:
        has_top_left_zone = any(ln.cx <= 420 and ln.cy <= 120 and len(ln.text.strip()) >= 2 for ln in lines)
        has_right_party = any(ln.cx >= 1580 and 220 <= ln.cy <= 720 for ln in lines)
        has_world_token = any(
            k in text
            for k in ("信使", "开拓等级", "观景车厢", "公馆", "空间站", "行政区", "广场", "二维市")
        )
        if has_top_left_zone or has_right_party or has_world_token:
            return True
    return False


def game_screen_ready() -> bool:
    """供 `game.start(screen_ready=...)` 使用，启动游戏后若已在活动界面内直接放行。"""
    try:
        frame = capture_frame()
    except GameUnavailable:
        return False
    if in_battle(frame.bgr):
        return True
    lines = ocr_frame(frame)
    if has_overworld_hud(lines):
        return True
    text = joined_text(lines)
    return any(
        token in text
        for token in (
            "乐园交响",
            "乐园游梦记",
            "深潜探索",
            "信号追踪",
            "狸狸情报网",
            "选择作战邦布",
            "开始战斗",
            "开始深潜",
            "活动札记",
        )
    )


def skip_story(
    *,
    max_seconds: float = 100.0,
    echo: Callable[[str], None] | None = None,
    allow_fmv_wait: bool = True,
    skip: bool | None = None,
) -> str:
    """处理剧情对话与播片：开启「跳过剧情」时复用 `SceneDetector` 自动跳过；默认关闭时静默等待用户看完后自动接续。

    返回值：'event' | 'battle' | 'overworld' | 'sms' | 'epilogue_walk' | 'timeout'
    """
    from utils.autoplot_detector import SceneDetector

    log = echo or (lambda _msg: None)
    do_skip = should_skip_story() if skip is None else bool(skip)
    started = work_clock()
    idle = 0
    world_streak = 0
    last_fmv_tap = 0.0
    notified_wait = False
    passive_fmv_seconds = 0.0

    while work_clock() - started < max_seconds:
        loop_work_start = work_clock()
        frame = wait_for_frame(30.0)
        if in_battle(frame.bgr):
            return "battle"
        lines = ocr_frame(frame)
        text = joined_text(lines)

        # 确认跳过弹窗（「是否跳过」「确认」「取消」），仅开启跳过剧情时自动点确认。
        if do_skip and ("是否跳过" in text or ("确认" in text and "取消" in text)):
            confirm_line = find_line(lines, "确认", exact=True)
            if confirm_line is not None:
                click_xy(frame, confirm_line.cx, confirm_line.cy)
            elif not SceneDetector.click_confirm(max_retries=2, retry_delay=0.1):
                click_xy(frame, 1187, 671)
            log("确认跳过剧情")
            idle = world_streak = 0
            sleep_work(1.2)
            continue

        # 尾声短信、序奏三月七短信与尾声跑图检测（新消息通知校验发信人，避免互相误判）。
        if "查看艾莲的短信" in text or ("新消息通知" in text and "艾莲" in text):
            return "sms"
        if "查看三月七的短信" in text or ("新消息通知" in text and "三月七" in text and "艾莲" not in text):
            return "march_sms"
        if "应邀找到艾莲" in text or ("回旋" in text and "前往任务目标" in text):
            return "epilogue_walk"

        # 明确非剧情的结算/选人/教学战开战界面直接交还上层。
        if any(k in text for k in ("选择作战邦布", "敌人详情", "挑战成功", "挑战失败")):
            return "event"
        if find_line(lines, "开始战斗", exact=True) is not None:
            return "event"

        # 退出关卡结算按钮。
        exit_btn = find_line(lines, "退出关卡", exact=True)
        if exit_btn is not None:
            click_xy(frame, exit_btn.cx, exit_btn.cy)
            idle = world_streak = 0
            sleep_work(1.2)
            continue

        # 未开启跳过剧情时，先只读检查是否正处于剧情画面，防止角色台词提到「深潜探索/狸狸情报网」导致误退。
        in_story = (
            is_story_dialogue_active() or find_line(lines, "开始拍摄") is not None
            if not do_skip
            else False
        )

        if not in_story:
            # 活动内关键落地页面，直接交还上层状态机。
            if any(
                k in text
                for k in (
                    "深潜探索",
                    "信号追踪",
                    "开始深潜",
                    "开始战斗",
                    "狸狸情报网",
                    "愿力危机特刊",
                )
            ):
                return "event"

            # 狸狸情报网关键剧情帖弹窗（章节推进时自动弹出，底部有蓝色/亮色回复按钮）。
            if "查看" in text and "▲" in text:
                return "event"

            # 回归队伍 / 获得物品 / 教学弹窗。
            close_btn = find_line(lines, "点击空白处关闭", "关闭", exact=True)
            if close_btn is not None:
                click_xy(frame, close_btn.cx, close_btn.cy)
                log(f"关闭弹窗：{close_btn.text}")
                idle = world_streak = 0
                sleep_work(0.8)
                continue
            if "回归队伍" in text:
                click_xy(frame, 960, 820)
                idle = world_streak = 0
                sleep_work(0.8)
                continue

            # 大世界判定（需要连续帧确认，避免转场瞬帧误判）。
            if has_overworld_hud(lines) or any(
                k in text for k in ("神秘的电脑", "电视机", "调查奇怪的电视", "调查神秘的电脑", "为三月七拍照留念")
            ):
                world_streak += 1
                if world_streak >= 3:
                    return "overworld"
                sleep_work(0.5)
                continue

        if do_skip:
            # 复用自动对话检测器：跳过按钮 -> 对话选项 -> 序奏「开始拍摄」兜底 -> 继续对话。
            if SceneDetector.detect_skip_button():
                log("点击剧情跳过按钮")
                idle = world_streak = 0
                sleep_work(0.5)
                continue
            if SceneDetector.has_dialog_options():
                if SceneDetector.click_dialog_option():
                    idle = world_streak = 0
                    sleep_work(0.45)
                    continue
            shoot_opt = find_line(lines, "开始拍摄")
            if shoot_opt is not None:
                click_xy(frame, shoot_opt.cx, shoot_opt.cy)
                log(f"点击序奏对话选项：{shoot_opt.text}")
                idle = world_streak = 0
                sleep_work(0.6)
                continue
            if SceneDetector.is_dialog_scene():
                if not SceneDetector.click_continue():
                    click_xy(frame, 960, 990)
                idle = world_streak = 0
                sleep_work(0.35)
                continue

            # 纯黑转场或播片动画（FMV）：定期轻点画面唤出跳过键或等播片结束。
            idle += 1
            now = work_clock()
            if allow_fmv_wait and idle >= 6 and now - last_fmv_tap >= 3.5:
                click_xy(frame, 960, 540)
                last_fmv_tap = now
            if idle >= (45 if allow_fmv_wait else 14):
                return "timeout"
            sleep_work(0.5)
            continue

        # 未开启跳过剧情：若正处于对话/过场（或允许等待无 UI 播片），完全不发键鼠并从超时时钟扣除等待时长。
        if in_story or (allow_fmv_wait and passive_fmv_seconds < 180.0):
            if not notified_wait:
                log("检测到剧情画面（未开启跳过剧情），等待剧情结束后自动继续...")
                notified_wait = True
            idle = world_streak = 0
            if in_story:
                passive_fmv_seconds = 0.0
            else:
                passive_fmv_seconds += 0.8
            _credit_passive_wait(work_clock() - loop_work_start)
            sleep_passive_story(0.8)
            continue

        idle += 1
        if idle >= 14:
            return "timeout"
        sleep_work(0.5)

    return "timeout"
