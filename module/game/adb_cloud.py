"""国服云·星穹铁道 Android App 的大厅入口；游戏内沿用触屏启动流程。"""
from collections import defaultdict
from dataclasses import dataclass
import math
import re
import time

from module.automation.input_base import input_deadline, limit_input_deadline, observe_input_dispatch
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


# 队列框右上角的关闭按钮。返回键在这一页没用，只能点这个叉。
# 1280×720、240dpi 下，弹窗约 290×258dp、居中，叉在右上角往里约 18dp。
_CLOSE_BUTTON = _Text("关闭", 812, 175, 848, 211)


@dataclass(frozen=True)
class _Node:
    """节点选择页的一行：节点名、延迟和占用状态。"""

    name: str
    latency: int
    status: str
    point: tuple[float, float]

    @property
    def text(self):
        return self.name


# 节点行的三块文字：节点名、延迟、占用状态。状态文案改过几次（空闲/少量/拥挤/爆满），
# 这里不去认具体词，只分「空闲」和「非空闲」；点哪儿一律按节点名那一块的坐标算。
_NODE_NAME = re.compile(r"节点\s*\d+")
_NODE_LATENCY = re.compile(r"(\d+)\s*ms", re.IGNORECASE)
# 节点行右边可能出现的非状态标签。
_NODE_STATUS_SKIP = ("推荐", "上次", "当前", "新")
# 节点选择页的标题，两种写法都见过。
_NODE_PAGE_TITLES = ("节点选择", "选择节点")
# 节点列表最多往下翻几页，翻到这个数还没到底就当到底了。
_NODE_SCROLL_LIMIT = 6
# 节点页底下「进入游戏(Ns)」会自己倒计时点掉，剩这么多秒就别再量了，直接选。
_NODE_PICK_MIN_SECONDS = 4
# 云 App 界面的普通识别间隔，和原来一样两秒一帧（免费时长标签和数值差约三秒出来，
# 改快了三次读不到就报 cloud_time_unreadable）。选服期间另用 _NODE_PICK_INTERVAL。
_CLOUD_READ_INTERVAL = 2
# 节点页只停几秒，选服期间不按普通节奏走，这一小段要连帧读。
_NODE_PICK_INTERVAL = 0.2
# 队列框里的预计等待，两种写法都见过：预计等待 5 分钟 / 预估排队时间 30~40 分钟。
_QUEUE_WAIT = re.compile(r"(?:预计等待|预估排队时间)\s*([<>]?)\s*(\d+)\s*(?:[~～\-—–]\s*(\d+)\s*)?(秒|分钟)")
# 节点页底部的倒计时按钮。
_ENTRY_COUNTDOWN = re.compile(r"进入游戏\s*[（(]\s*(\d+)\s*[sS秒]")
# 点完节点先停一下再点「进入游戏」，选中动画没走完就点容易被吞。
_NODE_ENTER_DELAY = 0.1
# 点了「进入游戏」之后等画面反应的时间，过了还没走就在原地再点一次。
_NODE_ENTER_REACTION = 2.0
# 同一种输入（翻页、点进入游戏、点节点）连续没送达多少次就收手，别把启动时间耗光。
_INPUT_FAIL_LIMIT = 3


def _entry_countdown(rows):
    """节点页「进入游戏(Ns)」还剩几秒；读不到返回 None。"""
    for row in rows:
        match = _ENTRY_COUNTDOWN.search(row.text)
        if match is not None:
            return int(match[1])
    return None


def _enter_button(rows):
    """节点页底部的「进入游戏」按钮。

    只认纯四个字：带 (Ns) 的那种还在倒计时，点了不生效，等它自己走完就行。
    """
    return next((row for row in rows if row.text == "进入游戏"
                 and 160 < row.point[0] < 1120 and 150 < row.point[1] < 720), None)


def _node_status_level(status):
    """只分两档：0 空闲、1 非空闲。

    必须整词比较：OCR 漏字时补的缺省值是「非空闲」，里面也含「空闲」两个字，
    用 in 判定会把缺状态的节点当成空闲，扫描提前收手，反手挑了个要排队的。
    """
    return 0 if status == "空闲" else 1


def _status_in(text):
    """延迟右边那一小段中文就是状态（空闲/少量/拥挤/爆满……），认不出返回空串。

    不比对词表，云星铁以后换文案也不会瞎。
    """
    if 1 <= len(text) <= 4 and text not in _NODE_STATUS_SKIP \
            and all("\u4e00" <= char <= "\u9fff" for char in text):
        return text
    return ""


def _node_rows(rows):
    """把同一横排的「节点N」「xxms」「状态」拼成一条记录。

    节点名和延迟是硬条件，状态块可有可无（OCR 漏了也算非空闲），这样文案怎么改都能点。
    """
    found = []
    for name in rows:
        if not _NODE_NAME.fullmatch(name.text):
            continue
        latency, status = None, ""
        for row in rows:
            if row is name or abs(row.point[1] - name.point[1]) > 16 or row.point[0] < name.point[0]:
                continue
            value = _NODE_LATENCY.fullmatch(row.text)
            if value is not None:
                if latency is None:
                    latency = int(value[1])
            elif not status:
                status = _status_in(row.text)
        if latency is None:
            continue
        found.append(_Node(name.text, latency, status or "非空闲", name.point))
    return found


def _top_node_name(rows):
    """原始 OCR 里最靠上的节点名，不看延迟读没读出来。

    默认节点要按这个核对：首行漏了延迟时 _node_rows 会把下一行顶上来，拿它当默认节点
    就会把上面那个节点的排队时间记到别人头上。
    """
    names = [row for row in rows if _NODE_NAME.fullmatch(row.text)]
    if not names:
        return None
    first = min(names, key=lambda row: row.point[1])
    # 同一行可能又冒出个别的，取最靠左那个。
    same_line = [row for row in names if abs(row.point[1] - first.point[1]) <= 16]
    return min(same_line, key=lambda row: row.point[0]).text


class _QueueWait(float):
    """排队等待秒数（参与排序）和原始识别到的区间文案（只用于日志）。

    「<15 秒」和「>30 分钟」在内部都带半秒偏移参与排序，光看数字分不出方向，
    所以把识别到的区间文案单独记下来，别让日志把上限写成下限。
    """

    def __new__(cls, value, text):
        obj = super().__new__(cls, value)
        obj.text = text
        return obj


def _format_wait(value):
    """等待时长转成给人看的文字。"""
    text = getattr(value, "text", None)
    if text is not None:
        return text
    whole = int(value)
    if value == whole:
        return str(whole)
    return f">{whole}" if value > whole else f"<{math.ceil(value)}"


def _queue_wait(rows, label="普通队列"):
    """队列框里「普通队列」那一项的预计等待，单位秒；读不到返回 None。

    框里上面是星云币快速通道、下面是普通队列，两边都写「预计等待」，所以只认普通队列
    同行右侧或紧贴它下面那几行，避免把快速通道的时间算进来。
    """
    def seconds(match):
        # 写成区间时按上限算，避免把「30~40 分钟」当成 30 分钟而选错节点。
        low = int(match[2])
        high = int(match[3]) if match[3] else low
        unit = 60 if match[4] == "分钟" else 1
        if match[1] in (">", "＞"):
            # 「>30 分钟」是没有上界的，比「20~30 分钟」严格更久，用半秒把它排在 30 分钟之后。
            return _QueueWait(high * unit + 0.5, f">{high * unit}")
        if match[1] in ("<", "＜"):
            return _QueueWait(max(0.0, low * unit - 0.5), f"<{low * unit}")
        return _QueueWait(high * unit, str(high * unit))

    head = next((row for row in rows if row.text == label), None)
    if head is None:
        # OCR 有时把名称和时间读成一整块，直接在这块里取。
        for row in rows:
            if row.text.startswith(label):
                match = _QUEUE_WAIT.search(row.text)
                if match is not None:
                    return seconds(match)
        return None
    best = None
    for row in rows:
        match = _QUEUE_WAIT.search(row.text)
        if match is None:
            continue
        same_line = abs(row.point[1] - head.point[1]) <= 16 and row.point[0] > head.point[0]
        below = head.top < row.top <= head.bottom + 160
        if not (same_line or below):
            continue
        value = seconds(match)
        best = value if best is None else min(best, value)
    return best


# 普通队列不到一分钟时，云 App 写成「预计等待<15秒」。
_QUEUE_SHORT = re.compile(r"预计等待\s*[<＜]")


def _queue_short(rows, label="普通队列"):
    """普通队列那一块有没有小于号（不到一分钟）。

    上面快速通道永远写「预计等待<15秒」，那个是付费队列，不能算；只认普通队列
    那一行右侧或者紧贴它下面几行。读不到普通队列就当不短，宁可多量一轮也别走错。
    """
    head = next((row for row in rows if row.text == label), None)
    if head is None:
        return False
    for row in rows:
        if _QUEUE_SHORT.search(row.text) is None:
            continue
        same_line = abs(row.point[1] - head.point[1]) <= 16 and row.point[0] > head.point[0]
        below = head.top < row.top <= head.bottom + 160
        if same_line or below:
            return True
    return False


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
    def __init__(self, config, timeout, deadline, notify=None, rebuild_lobby=None):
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
        # 「重新测速」「好的」这类会反复出现的按钮，每次换名字点，避开同一个按钮的点击冷却。
        self.repeat_seq = 0
        self.retry_at = defaultdict(float)
        self.wallet_misses = 0
        self.layout_anomalies = 0
        self.layout_rebuilt = False
        self.paid_time = None
        self.pass_active = False
        self.state = None
        # 节点页连续几帧读不到节点延迟的计数；够多了就放弃优选，交回默认入口。
        self.node_unread = 0
        # 「排队最少」选服进行到哪一步，None 表示没在选。
        self.node_plan = None
        # 已放弃本轮优选：钉住到离开节点页为止，免得退回默认流程只生效一帧又重开一遍。
        self.node_pick_off = False
        # 上一次 _click 是否根本没尝试派发（冷却中或过了截止），这类帧不该算失败。
        self.click_blocked = False
        self.progress = CloudQueueProgress(on_progress=lambda progress: self._notify("queue", progress))

    @property
    def use_paid(self):
        return getattr(self.config, "cloud_game_use_paid_time", False) is True

    @property
    def use_mobile_data(self):
        return getattr(self.config, "cloud_game_use_mobile_data", False) is True

    @property
    def server_mode(self):
        """服务器选择方式：default 走原来的流程，shortest_queue 自动挑排队最少的节点。"""
        return getattr(self.config, "cloud_game_server_mode", "default")

    @property
    def fast_queue(self):
        """走快速通道：畅玩卡有效，或者开了付费时长且还有星云币时长。

        快速通道本来就不用排队，量节点的排队时间毫无意义，这时候随便进一个节点就行。
        """
        return self.pass_active or (self.use_paid and (self.paid_time or 0) > 0)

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

    def _abandon_pick(self):
        """放弃本轮优选：清掉计划并钉住，直到离开节点页都不再重开。

        只清 node_plan 的话，退回默认流程只生效一帧，下一帧还是同一个节点页
        又会从头开始挑，默认流程的点击反被抢掉。
        """
        self.node_plan = None
        self.node_pick_off = True
        return False

    def _click(self, action, row, inputs):
        """点一下；返回是否真的点出去了，没点出去时调用方不该推进状态机。"""
        pause_ctl.check_stop()
        self.click_blocked = False
        now = time.monotonic()
        if now >= self.deadline or now < self.retry_at[action]:
            # 冷却中或过了截止：根本没去点，调用方不该把它当成一次失败。
            self.click_blocked = True
            return False
        if self.attempts[action] >= 3:
            raise AdbError("cloud_app_input_unconfirmed", tr("云 App 页面持续未响应，已停止本次启动，请检查设备上的云游戏提示"))

        def sent(sent_at):
            self.attempts[action] += 1
            self.retry_at[action] = sent_at + 5

        with observe_input_dispatch(sent, deadline=self.deadline):
            delivered = inputs.mouse_click(*row.point)
        if delivered:
            log.info(f"ADB 云 App 已点按{row.text}")
        return delivered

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

    def _swipe(self, inputs, forward):
        """翻节点列表。forward 为真时手指往上划，看下面的节点；否则往回划。"""
        start, end = (600, 220) if forward else (220, 600)
        try:
            with limit_input_deadline(self.deadline):
                if time.monotonic() >= self.deadline:
                    return False
                return inputs.mouse_drag(640, start, 640, end, duration=0.4)
        except RunStopRequested:
            raise
        except AdbError as error:
            if not error.frame_only and error.code not in _TRANSIENT_FRAME_ERRORS:
                raise
            log.debug(f"ADB 云 App 节点列表翻不动：{error}")
            return False
        except Exception as error:
            log.debug(f"ADB 云 App 节点列表翻不动：{error}")
            return False

    def _decide_target(self, plan, rows=None, inputs=None):
        """节点全看完：有空闲挑最上面的，排队最短的优先，都一样慢就挑延迟最低的。"""
        idle = [node for node in plan["nodes"] if _node_status_level(node.status) == 0]
        if idle:
            # 列表顺序第一个空闲就是最上面那个，直接点它。
            target = idle[0]
            log.info(f"ADB 云 App 选最上面的空闲节点 {target.name}（{target.latency}ms）")
        elif plan["waits"]:
            shortest = min(plan["waits"].values())
            tied = [name for name, wait in plan["waits"].items() if wait == shortest]
            if len(tied) == 1:
                name = tied[0]
                target = next(node for node in plan["nodes"] if node.name == name)
                log.info(f"ADB 云 App 排队最少的是 {name}，预计 {_format_wait(plan['waits'][name])} 秒")
            else:
                # 高峰期整个列表都是 >30 分钟，时间分不出高低，就按延迟挑。
                candidates = [node for node in plan["nodes"] if node.name in tied]
                target = min(candidates, key=lambda node: node.latency)
                log.info(f"ADB 云 App {len(tied)} 个节点排队都是 {_format_wait(shortest)} 秒，"
                         f"挑延迟最低的 {target.name}（{target.latency}ms）")
        elif plan["nodes"]:
            # 倒计时不够，一个都没量到，就按状态轻重和延迟估一个。
            target = min(plan["nodes"], key=lambda node: (_node_status_level(node.status), node.latency))
            log.info(f"ADB 云 App 来不及量排队，按状态挑 {target.name}（{target.status} {target.latency}ms）")
        else:
            log.warning("ADB 云 App 一个节点都没量到，改回默认选服")
            return self._abandon_pick()
        plan["target"] = target
        # 目标就在这一屏的话直接点掉，不用等下一帧再滑回去找。
        hit = next((node for node in _node_rows(rows) if node.name == target.name), None) if rows else None
        if hit is not None and inputs is not None:
            if self._click("node_select", hit, inputs):
                plan["stage"] = "enter"
                plan["clicked"] = True
                plan["clicked_at"] = time.monotonic()
                plan["select_fail"] = 0
                log.info(f"ADB 云 App 目标就在当前屏，直接点 {target.name}")
                return True
            # 没送达就别装成点上了。这一次也得记进「点选失败」，
            # 否则 _click 的 3 次派发上限会比选服预算先用完，直接抛错中止启动。
            if self._count_input_failure(plan, "select_fail"):
                log.warning(f"ADB 云 App 点不动目标节点 {target.name}，改回默认选服")
                return self._abandon_pick()
            # 回到 locate 重新找这一行再点。
            plan["stage"] = "locate"
            plan["up"] = 0
            plan["finds"] = 0
            return True
        plan["stage"] = "locate"
        plan["up"] = 0
        plan["finds"] = 0
        return True

    def _tap_repeat(self, action, row, inputs):
        """反复出现的按钮：每次换一个 action 名，看到就点，不受冷却和次数限制。"""
        self.repeat_seq += 1
        self._click(f"{action}_{self.repeat_seq}", row, inputs)

    def _tap_enter(self, plan, row, inputs):
        """点「进入游戏」。每次换一个 action 名，否则同一个按钮 5 秒内只能点一次。"""
        plan["enter_seq"] += 1
        return self._click(f"node_enter_{plan['enter_seq']}", row, inputs)

    def _close_dialog(self, plan, inputs):
        """点队列框右上角的叉。同样每次换名字，量几个节点就要关几次框。返回是否送达。"""
        plan["close_seq"] += 1
        return self._click(f"close_queue_{plan['close_seq']}", _CLOSE_BUTTON, inputs)

    def _count_input_failure(self, plan, key):
        """同一种输入连续没送达就记一笔，到上限返回 True。送达一次就清零。

        按钮冷却中、过了截止时间这些根本没尝试派发的帧不算失败，否则 5 秒冷却会把预算耗光。
        """
        if getattr(self, "click_blocked", False):
            self.click_blocked = False
            return False
        plan[key] = plan.get(key, 0) + 1
        return plan[key] >= _INPUT_FAIL_LIMIT

    def _remember_nodes(self, plan, page):
        """把这一屏的节点记进计划：新节点追加，见过的按名字用新 OCR 结果刷新（顺序不变）。

        首帧漏读状态的节点会先按非空闲算，之后刷成空闲时必须能翻过来，不能一直留在旧缓存里。
        """
        for node in page:
            if node.name in plan["names"]:
                for index, old in enumerate(plan["nodes"]):
                    if old.name == node.name:
                        plan["nodes"][index] = node
                        break
                if _node_status_level(node.status) == 0:
                    plan["waits"].pop(node.name, None)
            else:
                plan["names"].add(node.name)
                plan["nodes"].append(node)


    def _enter_short_queue(self, rows, inputs):
        """普通队列不到一分钟：别再挑节点了，直接点普通队列进游戏，选服到此为止。"""
        normal = _find(rows, ("普通队列",), (160, 120, 1120, 690))
        if normal is None:
            return False
        self._click("short_queue", normal, inputs)
        self.node_plan = None
        return True

    def _close_queue_dialog(self, plan, rows, inputs):
        """点右上角的叉关掉队列框；返回键这一页不管用，连点三次还在就作罢。"""
        plan["back_tries"] += 1
        if plan["back_tries"] < 3:
            self._close_dialog(plan, inputs)
            return True
        log.info("ADB 云 App 的队列框一直关不掉，本次选服作罢")
        return self._abandon_pick()

    def _scan_nodes(self, plan, rows, inputs):
        """逐页扫节点：当前屏没处理的先量，量完再往下翻，翻到头就挑目标。"""
        dialog = any(row.text == "请选择排队队列" for row in rows)
        page = _node_rows(rows)
        on_node_page = (bool(page) or any(row.text in _NODE_PAGE_TITLES for row in rows)
                        or _enter_button(rows) is not None or _entry_countdown(rows) is not None)

        if not dialog and on_node_page:
            # 只有真回到节点页才算框关好了；空 OCR 帧不能把「待关闭」冲掉，
            # 否则下一帧队列框还在时会被当成途中弹框，把计划交回普通流程。
            plan["closing"] = False

        if plan["arming"]:
            name = plan["arming"]
            if dialog:
                if _queue_short(rows):
                    log.info(f"ADB 云 App {name} 的普通队列不到一分钟，直接进")
                    return self._enter_short_queue(rows, inputs) or True
                wait = _queue_wait(rows)
                if wait is not None:
                    plan["waits"][name] = wait
                log.info(f"ADB 云 App 量 {name} 普通队列：" + ("读不到" if wait is None else f"{_format_wait(wait)} 秒"))
                plan["arming"] = None
                plan["read"] = True
                plan["back_tries"] = 0
                plan["closing"] = True
                self._close_dialog(plan, inputs)
                return True
            if not plan["entered"]:
                # 点节点只是选中，队列框要点一次「进入游戏」才弹；中间停 0.1 秒别抢。
                if time.monotonic() - plan["clicked_at"] < _NODE_ENTER_DELAY:
                    return True
                enter = _enter_button(rows)
                if enter is not None:
                    if self._tap_enter(plan, enter, inputs):
                        log.info(f"ADB 云 App 点开 {name}，再点一次进入游戏")
                        plan["entered"] = True
                        plan["entered_at"] = time.monotonic()
                        plan["enter_fail"] = 0
                    elif self._count_input_failure(plan, "enter_fail"):
                        # 进入游戏一直点不出去（设备失焦、触摸被拦），别在这个节点上耗死，跳过它。
                        log.info(f"ADB 云 App 点不动 {name} 的进入游戏按钮，跳过这个节点")
                        plan["arming"] = None
                        plan["enter_fail"] = 0
                    return True
                if time.monotonic() - plan["clicked_at"] < 6:
                    # 按钮还带着倒计时，等它变成纯文字再说。
                    return True
                log.info(f"ADB 云 App 点开 {name} 后找不到进入游戏按钮，跳过")
                plan["arming"] = None
                return True
            if time.monotonic() - plan["entered_at"] < 8:
                return True
            if any(row.text in _NODE_PAGE_TITLES for row in rows):
                log.info(f"ADB 云 App 点开 {name} 没等到队列框，跳过")
                plan["arming"] = None
                return True
            # 秒进：没弹框直接进游戏了，这时候挑节点已经没意义。
            log.info(f"ADB 云 App 点开 {name} 直接进游戏了，不用再挑节点")
            self.node_plan = None
            return False

        if dialog:
            return self._close_queue_dialog(plan, rows, inputs)

        if plan["read"]:
            # 队列框已经关掉，回来继续扫这一页。
            plan["read"] = False
            plan["back_tries"] = 0
            return True

        if not on_node_page:
            # 已经不在节点页了：空帧就等下一帧，有字的画面（比如网络失败弹窗）交还原流程。
            if not rows:
                return True
            log.info("ADB 云 App 节点页不见了，把画面交回原流程")
            return False
        self._remember_nodes(plan, page)

        # 滑了一屏回来还是同一批节点，说明列表到底了，别再空翻六次。
        if plan.get("page_sig"):
            if tuple(sorted(node.name for node in page)) == plan["page_sig"]:
                log.info("ADB 云 App 节点列表已经没有更多了")
                plan["at_end"] = True
            plan["page_sig"] = ()

        # 看到空闲节点就收手：空闲本来就不用排队，延迟差几十毫秒不值得多等两帧。
        if any(_node_status_level(node.status) == 0 for node in plan["nodes"]):
            return self._decide_target(plan, rows, inputs)

        # 底下的「进入游戏」快倒计时完了，没时间继续量，用手上这些先选。
        left = _entry_countdown(rows)
        if left is not None and left <= _NODE_PICK_MIN_SECONDS:
            log.info(f"ADB 云 App 节点页还剩 {left} 秒，不再量排队，直接选")
            return self._decide_target(plan, rows, inputs)

        # 这一页还有没处理的节点就先处理；空闲的不用点开，直接留着当候选。
        todo = [node for node in page if node.name not in plan["done"]]
        if todo:
            node = todo[0]
            plan["done"].add(node.name)
            if _node_status_level(node.status) == 0:
                log.info(f"ADB 云 App {node.name} 空闲，不用排队")
                return True
            if not self._click(f"node_measure_{node.name}", node, inputs):
                # 点按没送达（唤醒后要刷新画面、设备暂时失焦等），把这个节点放回去，下帧重试。
                plan["done"].discard(node.name)
                if self._count_input_failure(plan, "node_fail"):
                    log.warning("ADB 云 App 节点一直点不动，不再继续量排队")
                    if plan["waits"] or any(_node_status_level(item.status) == 0 for item in plan["nodes"]):
                        return self._decide_target(plan, rows, inputs)
                    return self._abandon_pick()
                return True
            plan["node_fail"] = 0
            plan["arming"] = node.name
            plan["entered"] = False
            plan["clicked_at"] = time.monotonic()
            return True

        if not plan.get("at_end") and plan["scrolls"] < _NODE_SCROLL_LIMIT:
            log.debug(f"ADB 云 App 往下翻节点列表（{plan['scrolls'] + 1}/{_NODE_SCROLL_LIMIT}）")
            if not self._swipe(inputs, forward=True):
                # 翻不动不能一直原地重试：失败有自己的上限，到了就用手上量到的结果选。
                if self._count_input_failure(plan, "swipe_fail"):
                    log.info("ADB 云 App 节点列表一直翻不动，不再往下找，用已量到的结果选")
                    return self._decide_target(plan, rows, inputs)
                return True
            plan["swipe_fail"] = 0
            plan["scrolls"] += 1
            plan["page_sig"] = tuple(sorted(node.name for node in page))
            return True

        return self._decide_target(plan, rows, inputs)

    def _locate_target(self, plan, rows, inputs):
        """先划回列表顶部，再一页页往下找目标节点。"""
        target = plan["target"]
        page = _node_rows(rows)
        if not page and not any(row.text in _NODE_PAGE_TITLES for row in rows):
            if not rows:
                return True
            if _enter_button(rows) is not None or _entry_countdown(rows) is not None:
                # 只认出底部「进入游戏」的残缺帧：这时候点它进去的还是刚量过的那个节点，
                # 不是回找的目标。保留定位状态，限次等下一帧把标题和节点行补齐。
                if self._count_input_failure(plan, "locate_fail"):
                    log.warning(f"ADB 云 App 节点页一直认不全，没找到 {target.name}，改回默认选服")
                    return self._abandon_pick()
                return True
            # 回找时要先确认还在节点页，别在别的弹窗上盲滑。
            log.info("ADB 云 App 节点页不见了，把画面交回原流程")
            return False
        plan["locate_fail"] = 0
        hit = next((node for node in page if node.name == target.name), None)
        if hit is not None:
            if self._click("node_select", hit, inputs):
                plan["stage"] = "enter"
                plan["clicked"] = True
                plan["clicked_at"] = time.monotonic()
                plan["select_fail"] = 0
            elif self._count_input_failure(plan, "select_fail"):
                log.warning(f"ADB 云 App 点不动目标节点 {target.name}，改回默认选服")
                return self._abandon_pick()
            return True
        if plan["up"] < _NODE_SCROLL_LIMIT:
            if self._swipe(inputs, forward=False):
                plan["up"] += 1
                plan["swipe_fail"] = 0
            elif self._count_input_failure(plan, "swipe_fail"):
                log.warning(f"ADB 云 App 节点列表一直翻不动，没找到 {target.name}，改回默认选服")
                return self._abandon_pick()
            return True
        if plan["finds"] < _NODE_SCROLL_LIMIT + 2:
            if self._swipe(inputs, forward=True):
                plan["finds"] += 1
                plan["swipe_fail"] = 0
            elif self._count_input_failure(plan, "swipe_fail"):
                log.warning(f"ADB 云 App 节点列表一直翻不动，没找到 {target.name}，改回默认选服")
                return self._abandon_pick()
            return True
        log.warning(f"ADB 云 App 翻遍列表也没看到 {target.name}，改回默认选服")
        return self._abandon_pick()

    def _pick_server(self, rows, inputs):
        """排队最少：翻完节点列表，挑空闲且延迟最低的，或者排队最短的。

        看到节点页的那一帧就开始读，不额外空转一帧；目标就在当前屏时直接点掉。
        """
        plan = self.node_plan
        self.click_blocked = False
        if plan is None:
            on_node_page = any(row.text in _NODE_PAGE_TITLES for row in rows) or bool(_node_rows(rows))
            if getattr(self, "node_pick_off", False):
                # 本轮已经放弃优选：还停在节点页（或空帧）就不重开，真的离开节点页才解锁。
                if rows and not on_node_page:
                    self.node_pick_off = False
                return False
            if not any(row.text in _NODE_PAGE_TITLES for row in rows):
                self.node_unread = 0
                return False
            if not _node_rows(rows):
                self.node_unread += 1
                log.debug(f"ADB 云 App 没认出节点列表：{_ocr_summary(rows)}")
                if self.node_unread >= 3:
                    log.info("ADB 云 App 连续读不到节点延迟，放弃优选，按默认流程进")
                    self.node_unread = 0
                    self.node_pick_off = True
                    return False
                return True
            self.node_unread = 0
            plan = {
                "stage": "bootstrap", "nodes": [], "names": set(), "waits": {}, "done": set(),
                "scrolls": 0, "target": None, "clicked": False, "clicked_at": 0.0, "default": None,
                "arming": None, "read": False, "back_tries": 0, "up": 0, "finds": 0,
                "entered_at": 0.0, "entry_retries": 0, "entered": False,
                "enter_seq": 0, "close_seq": 0, "at_end": False, "page_sig": (),
                "swipe_fail": 0, "enter_fail": 0, "closing": False,
            }
            self.node_plan = plan
            log.info("ADB 云 App 开始挑排队最少的节点")

        if plan["stage"] == "bootstrap":
            page = _node_rows(rows)
            self._remember_nodes(plan, page)
            if plan["default"] is None:
                # 默认节点按原始 OCR 最上面那个节点名认，不拿过滤掉漏读行之后的「第一行」顶替。
                plan["default"] = _top_node_name(rows)
            if _entry_countdown(rows) is not None:
                # 倒计时期间点按钮不生效，等它自己把默认节点送进队列，弹框了再量。
                log.info(f"ADB 云 App 等倒计时把最上面的节点 {plan['default']} 送进队列")
                plan["stage"] = "bootstrap_queue"
                plan["clicked_at"] = time.monotonic()
                return True
            enter = _enter_button(rows)
            if enter is not None and plan["default"] in plan["names"]:
                # 没有倒计时就自己点一次，把最上面那个节点的排队时间量下来。
                log.info(f"ADB 云 App 先点进最上面的节点 {plan['default']} 看一眼排队")
                self._tap_enter(plan, enter, inputs)
                plan["stage"] = "bootstrap_queue"
                plan["clicked_at"] = time.monotonic()
                return True
            if plan["default"] is not None and plan["default"] not in plan["names"]:
                # 最上面那个节点的延迟没读出来，归不到它头上，干脆不量这一下。
                log.info(f"ADB 云 App 最上面的节点 {plan['default']} 没读出延迟，直接开始扫节点")
            plan["stage"] = "scan"

        if plan["stage"] == "bootstrap_queue":
            if any(row.text == "请选择排队队列" for row in rows):
                if _queue_short(rows):
                    log.info("ADB 云 App 普通队列不到一分钟，直接进，不再挑节点")
                    return self._enter_short_queue(rows, inputs) or True
                wait = _queue_wait(rows)
                name = plan["default"]
                if wait is not None and name and name in plan["names"]:
                    plan["waits"][name] = wait
                    plan["done"].add(name)
                    log.info(f"ADB 云 App 最上面的节点 {name} 排队 {_format_wait(wait)} 秒，先记下，然后关掉队列框")
                else:
                    log.info("ADB 云 App 读不到最上面节点的排队时间，直接关掉队列框")
                plan["closing"] = True
                self._close_dialog(plan, inputs)
                plan["stage"] = "scan"
                plan["read"] = True
                return True
            if any(row.text in _NODE_PAGE_TITLES for row in rows):
                # 倒计时还在走就继续等它自己进队列，别在半路开始选服。
                if _entry_countdown(rows) is not None:
                    plan["clicked_at"] = time.monotonic()
                    return True
                # 倒计时刚走完、画面还没切的时候也是节点页，给它三秒缓冲。
                if time.monotonic() - plan["clicked_at"] < 3:
                    return True
                log.info("ADB 云 App 没等到队列框，直接开始扫节点")
                plan["stage"] = "scan"
                return True
            if time.monotonic() - plan["clicked_at"] < 4:
                return True
            # 少量也可能秒进：繁忙度文本不实时，点进去刚好有空位，就不弹队列框了。
            log.info("ADB 云 App 点进去没弹队列框，直接进游戏了，不用挑节点")
            self.node_plan = None
            return False

        # 选服中途自己弹到队列框（比如倒计时走完自动进了队列）：把计划清掉，
        # 让 handle 里的原队列处理接手，否则「进入游戏」找不到就一直卡在选服态。
        # 刚读完等待时间、框还没关掉（叉没点到或画面还没切）的不算，先把框关完。
        dialog_now = any(row.text == "请选择排队队列" for row in rows)
        if dialog_now and not plan.get("arming"):
            if plan.get("closing"):
                if self._close_queue_dialog(plan, rows, inputs):
                    return True
                return False
            log.info("ADB 云 App 选服途中出现排队框，交回原队列流程")
            return self._abandon_pick()

        if plan["stage"] == "scan":
            return self._scan_nodes(plan, rows, inputs)
        if plan["stage"] == "locate":
            return self._locate_target(plan, rows, inputs)

        # enter：先点目标节点，停一下，再点底部那个「进入游戏」。按钮带倒计时时不能整串匹配。
        if plan["stage"] == "enter":
            target = plan["target"]
            if not plan["clicked"]:
                if self._click("node_select", target, inputs):
                    plan["clicked"] = True
                    plan["clicked_at"] = time.monotonic()
                    log.info(f"ADB 云 App 已点选 {target.name}")
                elif self._count_input_failure(plan, "select_fail"):
                    log.warning(f"ADB 云 App 点不动目标节点 {target.name}，改回默认选服")
                    return self._abandon_pick()
                return True
            # 选完节点要自己点「进入游戏」，中间停 0.1 秒，别让选中动画把点击吞掉。
            if time.monotonic() - plan["clicked_at"] < _NODE_ENTER_DELAY:
                return True
            enter = _enter_button(rows)
            if enter is None and time.monotonic() - plan["clicked_at"] > 8:
                # 兜底：实在只有带秒数的那个，也认。
                enter = next((row for row in rows if row.text.startswith("进入游戏")
                              and 160 < row.point[0] < 1120 and 150 < row.point[1] < 720), None)
            if enter is not None:
                if self._tap_enter(plan, enter, inputs):
                    plan["stage"] = "launch"
                    plan["entered_at"] = time.monotonic()
                    log.info("ADB 云 App 已点按进入游戏")
                elif self._count_input_failure(plan, "enter_fail"):
                    # 进入游戏一直点不出去，别耗到启动总超时，把画面交回原流程。
                    log.warning("ADB 云 App 进入游戏按钮一直点不出去，改回默认选服")
                    return self._abandon_pick()
                return True
            if time.monotonic() - plan["clicked_at"] > 12:
                log.warning("ADB 云 App 点完目标节点一直找不到进入游戏按钮，改回默认选服")
                return self._abandon_pick()
            return True

        # launch：等画面离开节点页；点了没反应就原地再点，最多三次。
        if plan["stage"] == "launch":
            if not any(row.text in _NODE_PAGE_TITLES for row in rows):
                self.node_plan = None
                return True
            if time.monotonic() - plan["entered_at"] < _NODE_ENTER_REACTION:
                return True
            enter = _enter_button(rows)
            if enter is not None and plan["entry_retries"] < 2:
                plan["entry_retries"] += 1
                if self._tap_enter(plan, enter, inputs):
                    plan["entered_at"] = time.monotonic()
                    log.info("ADB 云 App 进入游戏没反应，再点一次")
                elif self._count_input_failure(plan, "enter_fail"):
                    log.warning("ADB 云 App 进入游戏按钮一直点不出去，改回默认选服")
                    return self._abandon_pick()
                return True
            log.warning("ADB 云 App 点了进入游戏还停在节点页，改回默认选服")
            return self._abandon_pick()

        return self._abandon_pick()

    def handle(self, image, inputs):
        if time.monotonic() < self.next_read:
            return True
        self.next_read = time.monotonic() + _CLOUD_READ_INTERVAL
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
        if "重新测速" in text:
            retest = _find(rows, ("重新测速",), (160, 120, 1120, 690))
            if retest:
                self._tap_repeat("retest", retest, inputs)
            return True
        if "网络不给力" in text:
            ok = _find(rows, ("好的", "确定"), (160, 120, 1120, 690))
            if ok:
                self._tap_repeat("net_error_ok", ok, inputs)
            return True
        if "连接中断" in text:
            leave = _find(rows, ("退出游戏",), (160, 180, 1120, 680))
            if leave:
                self._click("disconnect_exit", leave, inputs)
            return True

        # 「排队最少」选服：节点页和量排队时弹出的队列框都在这里处理，抢在原来的队列选择前面。
        # 走快速通道的时候不用挑节点：快速通道不排队，随便进一个节点就行。
        if self.fast_queue and self.node_plan is not None:
            log.info("ADB 云 App 这轮走快速通道，不挑节点了")
            self.node_plan = None
        if (self.server_mode == "shortest_queue" and not self.fast_queue
                and self._pick_server(rows, inputs)):
            # 节点页会自己倒计时进游戏，选服这段不按两秒一帧的节奏，读得越快越好。
            self.next_read = time.monotonic() + _NODE_PICK_INTERVAL
            return True

        normal = _find(rows, ("普通队列",), (160, 120, 1120, 690))
        priority = _find(rows, ("星云币时长快速通道队列", "畅玩卡快速通道队列"), (160, 120, 1120, 690))
        if "请选择排队队列" in text or (normal and priority):
            # 快速通道只消耗星云币，不能使用免费时长；余额不足时仍走普通队列。
            prior = self.fast_queue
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
        if start and "免费时长" in text:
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
