"""国服云·星穹铁道 Android App 的大厅入口；游戏内沿用触屏启动流程。"""
from collections import defaultdict
from dataclasses import dataclass
import math
import re
import time

from module.automation.input_base import input_deadline, observe_input_dispatch
from module.config.platform import get_control_backend, get_ui_profile
from module.game.adb_cloud_progress import CloudQueueProgress
from module.game.adb_transport import AdbError
from module.localization import tr
from module.logger import log
from module.ocr import ocr
from utils.pause import RunStopRequested, pause_ctl


CLOUD_FLOATING_BALL_ERROR_CODE = "cloud_floating_ball"
_CLOUD_FLOATING_BALL_EXCLUSIONS = (
    "开始游戏", "云星穹铁道", "云·星穹铁道", "计费提示", "是否使用星云币时长",
    "正在排队", "排队中", "退出排队", "请选择排队队列", "确认退出游戏",
)
_CLOUD_FLOATING_BALL_STRONG_WORDS = ("返回登录页面", "时长消耗中", "畅玩卡生效中", "畅玩卡无限畅玩中")
_CLOUD_FLOATING_BALL_BILLING_WORDS = ("畅玩卡", "星云币时长", "免费时长")
_CLOUD_SESSION_DURATION = re.compile(r"本次游戏[:：]?\d+(?:小时|分钟)")
_CLOUD_NODE_LABEL = re.compile(r"节点\d+")
_TRANSIENT_FRAME_ERRORS = frozenset({"frame_timeout", "frame_clock_unavailable"})


def is_adb_cloud_mode(config):
    """仅在 ADB / 安卓云·星穹铁道模式下返回 True。"""
    try:
        return get_control_backend(config) == "adb" and getattr(config, "adb_game_client", None) == "cloud"
    except ValueError:
        return False


def cloud_floating_ball_error():
    return AdbError(
        CLOUD_FLOATING_BALL_ERROR_CODE,
        tr("检测到云·星穹铁道悬浮球被触发并遮挡游戏界面，本次任务已中断。"
           "请先在云·星穹铁道中手动将悬浮球移动到不遮挡任何按钮的位置后再重试"),
    )


def has_cloud_floating_ball_panel(rows):
    """根据整屏 OCR 文本判断是否展开了云·星穹铁道悬浮球侧边栏。"""
    if not rows:
        return False
    text = "\n".join(row.text if hasattr(row, "text") else re.sub(r"\s+", "", str(row)) for row in rows)
    if not text or any(word in text for word in _CLOUD_FLOATING_BALL_EXCLUSIONS):
        return False
    if _CLOUD_SESSION_DURATION.search(text) or any(word in text for word in _CLOUD_FLOATING_BALL_STRONG_WORDS):
        return True
    billing_hits = sum(word in text for word in _CLOUD_FLOATING_BALL_BILLING_WORDS)
    if billing_hits >= 2:
        return True
    return bool(_CLOUD_NODE_LABEL.search(text) and (billing_hits >= 1 or "通行证ID" in text))


def is_cloud_floating_ball_open(image):
    return has_cloud_floating_ball_panel(_read_text(image))


def _cloud_screen_rows(config, auto_instance, *, take_screenshot=False):
    """取整屏画面并 OCR 一次，返回识别出来的文字行；取不到画面或识别失败时返回 None。

    画面已是整屏且尺寸正确时直接复用，不额外截图。触摸被拒等不可恢复的错误原样抛出，
    只有取帧类的临时失败才当成没看到。
    """
    resolution = get_ui_profile(config).resolution
    frame = getattr(auto_instance, "screenshot", None)
    need_capture = take_screenshot or frame is None or getattr(frame, "size", None) != resolution
    if need_capture:
        deadline = input_deadline.get()
        if deadline is None or time.monotonic() < deadline:
            try:
                captured = auto_instance.take_screenshot()
            except RunStopRequested:
                raise
            except AdbError as error:
                if not error.frame_only and error.code not in _TRANSIENT_FRAME_ERRORS:
                    raise
                log.debug(f"ADB 云 App 界面取帧失败：{error}")
                captured = False
            except Exception as error:
                log.debug(f"ADB 云 App 界面取帧失败：{error}")
                captured = False
            if captured:
                frame = getattr(auto_instance, "screenshot", None)
    if frame is None or getattr(frame, "size", None) != resolution:
        return None
    try:
        return _read_text(frame)
    except RunStopRequested:
        raise
    except Exception as error:
        log.debug(f"ADB 云 App 界面文字识别失败：{error}")
        return None


def raise_if_cloud_floating_ball(config, auto_instance, *, logger=None, take_screenshot=False):
    """在 ADB / 安卓云·星穹铁道模式下，若检测到悬浮球面板展开则记日志并立即中断。"""
    if not is_adb_cloud_mode(config) or auto_instance is None:
        return
    pause_ctl.check_stop()
    rows = _cloud_screen_rows(config, auto_instance, take_screenshot=take_screenshot)
    if rows is None:
        return
    if has_cloud_floating_ball_panel(rows):
        error = cloud_floating_ball_error()
        (logger or log).error(str(error))
        raise error


# 云 App 的退出确认弹窗：标题几种写法都见过，按钮固定是「继续游戏」和「退出游戏」。
_EXIT_CONFIRM_TITLES = ("确认退出游戏", "是否确认退出游戏", "是否退出游戏")
_EXIT_CONFIRM_STAY = ("继续游戏", "取消")
# 右边那个按钮必须明写着「退出」，不能拿普通确认框的「确定」「确认」顶替。
_EXIT_CONFIRM_LEAVE = ("退出游戏", "退出")


def exit_confirm_continue_point(rows):
    """整屏 OCR 里若出现退出确认弹窗，返回「继续游戏」这一行；没有则返回 None。

    三块文字必须同属一个面板：标题在上、左边是留下的按钮、右边是明写的「退出游戏」，
    标题的横向位置还要夹在两个按钮之间。普通确认框的左按钮不点，标题和按钮挤在同一行、
    或者两个按钮都跑到标题左边的也不算。
    """
    for title in rows:
        if title.text.strip("？?！!。") not in _EXIT_CONFIRM_TITLES:
            continue
        for stay in rows:
            if stay.text not in _EXIT_CONFIRM_STAY:
                continue
            # 按钮整块要在标题下方，标题和按钮同高、按钮在标题上面都不算同一个面板。
            if not (0 <= stay.top - title.bottom <= 220):
                continue
            if not any(leave.text in _EXIT_CONFIRM_LEAVE
                       and abs(leave.point[1] - stay.point[1]) <= 40
                       and leave.point[0] - stay.point[0] > 0
                       and abs(leave.point[0] - stay.point[0]) <= 500
                       and stay.point[0] < title.point[0] < leave.point[0]
                       for leave in rows):
                continue
            return stay
    return None


def _click_exit_confirm(row, auto_instance, logger=None):
    """点「继续游戏」。点按失败按已知临时错误降级成 False，不可恢复的输入错误照旧抛出。"""
    click = getattr(auto_instance, "mouse_click", None)
    if not callable(click):
        return False
    was_paused = pause_ctl.is_paused()
    paused_before = pause_ctl.paused_seconds
    pause_ctl.checkpoint()
    if was_paused or pause_ctl.paused_seconds != paused_before:
        return False
    deadline = input_deadline.get()
    if deadline is not None and time.monotonic() >= deadline:
        return False
    try:
        delivered = click(*row.point)
    except RunStopRequested:
        raise
    except AdbError as error:
        # 触摸被系统拒绝这类错误不能吞：吞了以后任务只会拿一句切屏超时收场。
        if not error.frame_only and error.code not in _TRANSIENT_FRAME_ERRORS:
            raise
        log.debug(f"ADB 云 App 退出确认弹窗点按失败：{error}")
        return False
    except Exception as error:
        log.debug(f"ADB 云 App 退出确认弹窗点按失败：{error}")
        return False
    if not delivered:
        log.debug("ADB 云 App 退出确认弹窗的点按没有送达")
        return False
    (logger or log).info("检测到云 App 的退出确认弹窗，已点「继续游戏」继续任务")
    return True


def dismiss_exit_confirm_on_screen(config, auto_instance, *, logger=None, take_screenshot=False):
    """任务阶段兜底：拿当前整屏画面看一眼，有退出确认弹窗就点继续游戏。

    画面不是整屏或还没有画面时可以补一次截图；取帧失败一律当没看到，不影响主流程。
    """
    if not is_adb_cloud_mode(config) or auto_instance is None:
        return False
    pause_ctl.check_stop()
    rows = _cloud_screen_rows(config, auto_instance, take_screenshot=take_screenshot)
    if rows is None:
        return False
    point = exit_confirm_continue_point(rows)
    if point is None:
        return False
    return _click_exit_confirm(point, auto_instance, logger=logger)


def handle_unknown_cloud_screen(config, auto_instance, *, logger=None):
    """识别不出界面时兜底：整屏只识别一次，先看退出确认弹窗，再看悬浮球面板。

    弹窗能点掉就返回 True；悬浮球面板展开则照原样抛错；都不是返回 False。
    """
    if not is_adb_cloud_mode(config) or auto_instance is None:
        return False
    pause_ctl.check_stop()
    rows = _cloud_screen_rows(config, auto_instance)
    if rows is None:
        return False
    point = exit_confirm_continue_point(rows)
    if point is not None:
        return _click_exit_confirm(point, auto_instance, logger=logger)
    if has_cloud_floating_ball_panel(rows):
        error = cloud_floating_ball_error()
        (logger or log).error(str(error))
        raise error
    return False


@dataclass(frozen=True)
class _Text:
    text: str
    left: float
    top: float
    right: float
    bottom: float

    @property
    def point(self):
        return (self.left + self.right) / 2, (self.top + self.bottom) / 2


def _read_text(image):
    rows = ocr.recognize_multi_lines(image) or ()
    return [_Text(re.sub(r"\s+", "", text), min(x for x, _ in box), min(y for _, y in box),
                  max(x for x, _ in box), max(y for _, y in box))
            for box, (text, score) in rows if score >= 0.65]


def _find(rows, names, region=(0, 0, 1280, 720)):
    left, top, right, bottom = region
    return next((row for row in rows if row.text in names
                 and left <= row.point[0] <= right and top <= row.point[1] <= bottom), None)


def _minutes(rows, label):
    for row in rows:
        if match := re.fullmatch(re.escape(label) + r"(\d+)分钟.*", row.text):
            return int(match[1])
    title = _find(rows, (label,), (40, 350, 650, 700))
    if title is not None:
        for row in rows:
            if (abs(row.left - title.left) < 30 and title.bottom <= row.top < title.bottom + 45
                    and (match := re.search(r"(\d+)分钟", row.text))):
                return int(match[1])
    return None


def _has_active_pass(rows):
    # tvRemindTime 只显示“42 天”“5 小时”等剩余时间，不能依赖“已激活”之类的标签。
    return any(50 <= row.left < 400 and 400 <= row.top < 700
               and (match := re.fullmatch(r"(?:剩余)?(\d+)(?:天|小时|分钟)", row.text))
               and int(match[1]) > 0 for row in rows)


_CLOUD_LOBBY_ANCHOR_WORDS = (
    "开通畅玩卡", "星云币时长", "购买即赠畅玩卡", "畅玩卡", "通行证ID", "行证ID", "立享快速进入游戏",
)
_CLOUD_START_NORMAL_ROI = (900, 590, 1250, 705)
_CLOUD_START_WIDE_ROI = (420, 320, 1270, 715)


def _ocr_summary(rows, limit=120):
    """生成脱敏后的精简 OCR 文本摘要，供云队列选择与异常回退排查记录。"""
    from utils.privacy import scrub_text

    if not rows:
        return ""
    joined = " | ".join(row.text for row in rows if getattr(row, "text", None))
    cleaned = scrub_text(joined)
    return cleaned[:limit]


def _is_abnormal_lobby_layout(rows, text):
    """识别跨密度迁屏导致控件放大/遮挡「免费时长」的异常云游戏大厅布局。"""
    wide_start = _find(rows, ("开始游戏",), _CLOUD_START_WIDE_ROI)
    if wide_start is None:
        return False
    if not any(word in text for word in _CLOUD_LOBBY_ANCHOR_WORDS):
        return False
    normal_start = _find(rows, ("开始游戏",), _CLOUD_START_NORMAL_ROI)
    return normal_start is None or "免费时长" not in text


class CloudAppStartup:
    def __init__(self, config, timeout, deadline, notify=None, rebuild_lobby=None, account=None):
        self.config = config
        # notify(state, progress)：大厅、排队、进入游戏时通知控制器，安卓 App 首页据此显示进度。
        self.notify = notify
        self.rebuild_lobby = rebuild_lobby
        self.timeout = timeout
        self.deadline = deadline
        self.queue_deadline = None
        self.queue_finished = False
        self.next_read = 0.0
        self.next_queue_check = 0.0
        self.attempts = defaultdict(int)
        self.retry_at = defaultdict(float)
        self.wallet_misses = 0
        self.layout_anomalies = 0
        self.layout_rebuilt = False
        self.paid_time = None
        self.pass_active = False
        self.state = None
        self.progress = CloudQueueProgress(on_progress=lambda progress: self._notify("queue", progress))
        self.switcher = None
        if account and str(account.get("login_hint") or ""):
            from module.accounts.cloud_switch import CloudAccountSwitch

            self.switcher = CloudAccountSwitch(
                str(account["login_hint"]),
                uid=str(account.get("uid") or ""),
                clock=time.monotonic,
                on_start=account.get("on_start"),
            )

    @property
    def use_paid(self):
        return getattr(self.config, "cloud_game_use_paid_time", False) is True

    @property
    def use_mobile_data(self):
        return getattr(self.config, "cloud_game_use_mobile_data", False) is True

    def _state(self, state, message):
        if self.state != state:
            log.info(message)
            self.state = state
            self._notify(state)

    def _notify(self, state, progress=None):
        if self.notify is None:
            return
        try:
            self.notify(state, progress)
        except RunStopRequested:
            raise
        except Exception as error:
            log.debug(f"ADB 云 App 状态未能交给界面：{error}")

    def _click(self, action, row, inputs):
        pause_ctl.check_stop()
        now = time.monotonic()
        if now >= self.deadline or now < self.retry_at[action]:
            return
        if self.attempts[action] >= 3:
            raise AdbError("cloud_app_input_unconfirmed", tr("云 App 页面持续未响应，已停止本次启动，请检查设备上的云游戏提示"))

        def sent(sent_at):
            self.attempts[action] += 1
            self.retry_at[action] = sent_at + 5

        with observe_input_dispatch(sent, deadline=self.deadline):
            if inputs.mouse_click(*row.point):
                log.info(f"ADB 云 App 已点按{row.text}")

    def game_frame_seen(self):
        if self.queue_deadline is not None and not self.queue_finished:
            self.queue_finished = True
            self.deadline = time.monotonic() + self.timeout
            self._state("game", "ADB 云 App 排队结束，等待游戏进入主界面")

    def check_queue_exit(self, controller):
        if self.queue_deadline is not None and not self.queue_finished and time.monotonic() >= self.next_queue_check:
            self.progress.heartbeat()
            self.next_queue_check = time.monotonic() + 1
            try:
                streaming = controller.is_cloud_streaming(self.deadline)
            except AdbError as error:
                if error.code != "timeout":
                    raise
                log.debug(f"ADB 云 App 队列状态暂时不可用，等待复核：{error}")
                return
            if streaming:
                self.game_frame_seen()

    def handle(self, image, inputs):
        if time.monotonic() < self.next_read:
            return True
        self.next_read = time.monotonic() + 2
        try:
            rows = _read_text(image)
        except RunStopRequested:
            raise
        except Exception as error:
            log.debug(f"ADB 云 App 文字暂时不可用，等待新画面：{error}")
            return True
        pause_ctl.check_stop()
        if time.monotonic() >= self.deadline:
            return True
        text = "\n".join(row.text for row in rows)

        # 云游戏先在大厅切换账号，再进入游戏；切换流程接管期间不再处理其它大厅按钮。
        if self.switcher is not None and self.switcher.begun and not self.switcher.done:
            result = self.switcher.step(image, rows, inputs)
            if result != "done":
                return True
            self.switcher = None
            return True

        # 退出确认弹窗不属于启动流程的任何一页。万一它压在大厅或队列上，先点「继续游戏」再说，
        # 否则后面的倒计时、排队判断全被挡住，最后只能超时。
        # 走统一的 _click：受启动截止时间、点击冷却和次数限制约束，触摸被拒也会原样报出来。
        stay = exit_confirm_continue_point(rows)
        if stay is not None:
            self._click("exit_confirm", stay, inputs)
            return True

        if any(word in text for word in ("账号密码", "短信验证码", "安全验证")):
            raise AdbError("manual_action_required", tr("云 App 需要登录或安全验证，本次任务已中断，请先在设备上完成登录"),
                           manual_action="login")
        if "是否使用星云币时长进入游戏" in text:
            if not self.use_paid:
                cancel = _find(rows, ("暂不使用",), (160, 180, 1120, 680))
                if cancel:
                    self._click("paid_decline", cancel, inputs)
                    return True
                raise AdbError("cloud_paid_time_disabled", tr("云 App 要求使用星云币时长，当前未允许付费时长，本次任务已中断"))
            confirm = _find(rows, ("确认使用", "确认", "确定"), (160, 180, 1120, 680))
            if confirm:
                self._click("paid_confirm", confirm, inputs)
            return True
        if any(word in text for word in ("时长不足", "星云币不足", "时长已用尽", "免费时长已耗尽", "游戏时间已耗尽")):
            raise AdbError("cloud_time_exhausted", tr("云 App 可用时长不足，本次任务已中断，请在云·星穹铁道 App 中检查剩余时长"))

        if "计费提示" in text and "本次游戏将使用畅玩卡无限畅玩" in text:
            enter = next((row for row in rows if re.fullmatch(r"进入游戏(?:[（(]\d+[sS秒][）)])?", row.text)
                          and 160 < row.point[0] < 1120 and 180 < row.point[1] < 680), None)
            if enter:
                self._click("pass_confirm", enter, inputs)
            return True
        if "网络提示" in text or "移动网络" in text:
            # 启动前的提示按钮是「使用流量开始游戏」「返回主界面」，游戏中是「使用流量进行游戏」「退出游戏」。
            proceed = _find(rows, ("使用流量进行游戏", "使用流量开始游戏"), (160, 180, 1120, 680))
            leave = _find(rows, ("退出游戏", "返回主界面"), (160, 180, 1120, 680))
            if self.use_mobile_data:
                if proceed:
                    self._click("mobile_network", proceed, inputs)
                return True
            if proceed or leave:
                if leave:
                    self._click("mobile_network_leave", leave, inputs)
                raise AdbError("cloud_mobile_data_disabled", tr(
                    "云 App 提示正在使用移动数据，当前设置不允许用流量玩云游戏，本次任务已中断。"
                    "连上 Wi-Fi 后重试，或在设置里打开「允许使用移动数据」"))
            return True
        if "连接中断" in text:
            leave = _find(rows, ("退出游戏",), (160, 180, 1120, 680))
            if leave:
                self._click("disconnect_exit", leave, inputs)
            return True

        normal = _find(rows, ("普通队列",), (160, 120, 1120, 690))
        priority = _find(rows, ("星云币时长快速通道队列", "畅玩卡快速通道队列"), (160, 120, 1120, 690))
        if "请选择排队队列" in text or (normal and priority):
            # 快速通道只消耗星云币，不能使用免费时长；余额不足时仍走普通队列。
            prior = self.pass_active or (self.use_paid and (self.paid_time or 0) > 0)
            queue = priority if prior else normal
            if queue:
                log.debug(
                    f"ADB 云 App 队列选择：target={queue.text} pass={self.pass_active} "
                    f"use_paid={self.use_paid} paid_time={self.paid_time} summary={_ocr_summary(rows)}"
                )
                self._click("select_queue", queue, inputs)
            return True
        if any(word in text for word in ("正在排队", "排队中", "前方还有", "预计等待", "退出排队")):
            if self.queue_deadline is None:
                try:
                    raw = getattr(self.config, "cloud_game_max_queue_time", 0)
                    if isinstance(raw, bool):
                        raise ValueError
                    minutes = float(raw)
                    seconds = minutes * 60
                    if not math.isfinite(seconds) or minutes < 0:
                        raise ValueError
                except (TypeError, ValueError, OverflowError) as error:
                    raise AdbError("cloud_queue_time_config", tr("cloud_game_max_queue_time 必须是有限的非负分钟数")) from error
                self.queue_deadline = math.inf if minutes == 0 else time.monotonic() + seconds
                self.deadline = self.queue_deadline
            if not self.queue_finished:
                # 已进入排队，之前的点击已生效；重回大厅后使用新的重试额度，排队总时限沿用。
                self.attempts.clear()
                self.retry_at.clear()
                self._state("queue", "ADB 云 App 正在排队，等待进入游戏")
                self.progress.observe(rows)
            return True

        if any(word in text for word in ("网络连接失败", "网络错误", "连接已断开", "连接超时")):
            retry = _find(rows, ("重试", "重新连接", "确认"), (240, 180, 1040, 680))
            if retry:
                self._click("reconnect", retry, inputs)
            return True
        claim = _find(rows, ("领取", "立即领取"), (240, 180, 1040, 680))
        if claim and "免费时长" in text and any(word in text for word in ("每日", "赠送")):
            self._click("claim", claim, inputs)
            return True
        reward_close = _find(rows, ("点击空白区域关闭",), (0, 400, 1280, 720))
        if reward_close and "免费时长" in text:
            self._click("reward_close", reward_close, inputs)
            return True
        # 加载遮罩、排队框会透出大厅按钮，先处理前景，避免再次点按背景的开始游戏。
        if any(row.text.startswith("游戏加载中") or row.text in ("加载中", "加载中...", "加载中…") for row in rows):
            return True
        if "计费提示" in text:
            return True
        entry = _find(rows, ("点击任意处开始游戏", "点击任意地方登录", "进入游戏"), (160, 150, 1120, 710))
        if entry:
            self._click("login_entry", entry, inputs)
            return True
        start = _find(rows, ("开始游戏",), _CLOUD_START_NORMAL_ROI)
        lobby_page = start is not None and "免费时长" in text
        if lobby_page:
            self.layout_anomalies = 0
            if self.state == "queue":
                log.warning(
                    f"ADB 云 App 从排队界面回退到大厅（attempts={dict(self.attempts)}，summary={_ocr_summary(rows)}）"
                )
            self._state("lobby", "ADB 云 App 已登录，准备进入游戏")
            free, paid = _minutes(rows, "免费时长"), _minutes(rows, "星云币时长")
            self.paid_time = paid
            self.pass_active = _has_active_pass(rows)
            if not self.pass_active and not self.use_paid and free is None:
                self.wallet_misses += 1
                if self.wallet_misses >= 3:
                    raise AdbError("cloud_time_unreadable", tr("暂时无法确认云 App 的免费时长，本次启动已中断，请检查云游戏大厅"))
                return True
            if not self.pass_active and free == 0:
                if not self.use_paid:
                    raise AdbError("cloud_time_exhausted", tr("云 App 的免费时长已用完。要用星云币时长继续，请在设置里打开「使用付费时长」"))
                if paid == 0:
                    raise AdbError("cloud_time_exhausted", tr("云 App 的免费时长和星云币时长均已用完，本次任务已中断"))
            if self.switcher is not None and not self.switcher.done:
                # 复用现有大厅页面判断：已进入云游戏大厅（开始游戏 + 免费时长）后再切号，启动过渡页不点右上角登出按钮。
                result = self.switcher.start_in_lobby(image, rows, inputs)
                if result != "done":
                    return True
                self.switcher = None
            self._click("start", start, inputs)
            return True
        if _is_abnormal_lobby_layout(rows, text):
            # 严禁在缺少免费时长信息或控件错位时盲点开始游戏，优先尝试一次受控冷重建。
            self.layout_anomalies += 1
            if self.layout_anomalies >= 2:
                if not self.layout_rebuilt and callable(self.rebuild_lobby):
                    self.layout_rebuilt = True
                    self.layout_anomalies = 0
                    self.attempts.clear()
                    self.retry_at.clear()
                    self.wallet_misses = 0
                    rebuilt = self.rebuild_lobby(self.deadline)
                    if rebuilt:
                        self.next_read = time.monotonic() + 4
                        return True
                if self.layout_rebuilt or self.layout_anomalies >= 3:
                    raise AdbError(
                        "cloud_time_unreadable",
                        tr("检测到云游戏大厅排版异常，无法确认免费时长，本次启动已中断，请彻底关闭云·星穹铁道后重试"),
                    )
            return True
        self.layout_anomalies = 0
        return False

    def timeout_error(self):
        if self.queue_deadline is not None and not self.queue_finished:
            return AdbError("cloud_queue_timeout", tr("云 App 排队超时，本次任务已中断"))
        return AdbError("cloud_app_start_timeout", tr("云 App 启动超时，本次任务已中断，请在设备上检查登录、网络或云游戏提示"))


_LEAVE_STATUS_SECONDS = 4
_LEAVE_PROMPT_SECONDS = 5
_LEAVE_LOBBY_SECONDS = 10


def leave_cloud_game(controller):
    """任务结束时在串流页按返回键并确认「退出游戏」，让云端会话正常结束。

    只在确认正在串流时操作。任何一步没有成功都只记日志，由调用方接着强行停止 App。
    返回是否已确认回到大厅。
    """
    try:
        if not controller.is_cloud_streaming(time.monotonic() + _LEAVE_STATUS_SECONDS):
            return False
        if not controller.send_input("key", keycode="BACK"):
            log.info("ADB 云 App 暂时无法发送返回键，改为直接关闭云 App")
            return False
        inputs = controller.get_input_handler()
        deadline = time.monotonic() + _LEAVE_PROMPT_SECONDS
        confirmed = False
        while not confirmed and time.monotonic() < deadline:
            frame = controller.capture_frame(fresh=True)
            if frame:
                rows = _read_text(frame[0])
                if any("确认退出游戏" in row.text for row in rows):
                    # 弹窗左边是「继续游戏」，只点右边的「退出游戏」。
                    button = _find(rows, ("退出游戏",), (620, 360, 1000, 480))
                    confirmed = button is not None and inputs.mouse_click(*button.point)
            if not confirmed:
                time.sleep(0.3)
        if not confirmed:
            log.info("ADB 云 App 没有出现退出确认，改为直接关闭云 App")
            return False
        deadline = time.monotonic() + _LEAVE_LOBBY_SECONDS
        while time.monotonic() < deadline:
            if not controller.is_cloud_streaming(deadline):
                log.info("ADB 云 App 已退出云游戏")
                return True
            time.sleep(0.5)
        log.info("ADB 云 App 退出后没有回到大厅，改为直接关闭云 App")
    except RunStopRequested:
        log.info("收到停止指令，直接关闭云 App")
    except Exception as error:
        log.info(f"ADB 云 App 没能正常退出云游戏，改为直接关闭云 App：{error}")
    return False
