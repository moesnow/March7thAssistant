"""从大世界的 F1 活动札记进入欢闹厨房，支持首次提前解锁。"""
from __future__ import annotations

import re
import sys
import time
from collections import Counter
from dataclasses import dataclass
from functools import cache
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

from tools.kitchen import (
    _send_checked,
    _work_clock,
    GameNotForeground,
    _crop,
    _read_label,
    _save_sample,
    _wait_for_game,
    capture_game,
)


JOURNAL = (.052, .035, .105, .060)
EVENTS = (.050, .061, .115, .093)
SIDEBAR = (.026, .094, .145, .895)
DETAIL_TITLE = (.630, .181, .971, .248)
DETAIL_BUTTON = (.823, .892, .910, .931)
EARLY_AVAILABLE = (.724, .836, .793, .866)
MAP_TITLE = (.72, .10, .98, .18)
MAP_TRACK = (.73, .885, .835, .945)
MAP_TELEPORT = (.84, .885, .965, .95)
# 终局后的地图页：标题变成「神的甜品店」，传送按钮加宽到整行。
THEME_MAP_TELEPORT = (.765, .875, .955, .925)
# 大世界里靠近可交互对象时，角色右侧出现的「F + 名称」提示。
WORLD_PROMPT = (.59, .545, .86, .595)
NEAR_TITLE = (.04, .25, .28, .31)
# 任务追踪栏第一行目标，例如终局后的「和幻太子聊聊」。
QUEST_OBJECTIVE = (.04, .29, .22, .33)
# 任务目标标记（◇ 加「N米」）可能出现的范围：避开左侧任务栏、右侧队伍栏和底部按钮。
MARKER_AREA = (.16, .12, .84, .75)
NEAR_OBJECTIVE = (.04, .33, .22, .39)
CHAT_TITLE = (.03, .02, .12, .08)
CHAT_CONTACT = (.04, .88, .20, .95)
CHAT_CLOSE = (.95, .035, .99, .10)
DIALOG_TITLE = (.387, .290, .466, .339)
DIALOG_CANCEL = (.387, .670, .420, .705)
DIALOG_CANCEL_POINT = (.404, .688)
DIALOG_CONFIRM = (.604, .670, .640, .705)
LEFT_HIGH = (.082, .468)
LEFT_LOW = (.082, .730)
ENTRY_NAMES = {
    'world': '大世界', 'events': '活动札记', 'kitchen-card': '欢闹厨房活动卡片',
    'locked': '欢闹厨房（可提前解锁）', 'participate': '欢闹厨房（前往参与）',
    'teleport': '欢闹厨房地图传送', 'near-kitchen': '欢闹厨房门前',
    'chat-dialog': '游戏聊天窗口', 'confirm': '提前解锁确认框',
    'theme-teleport': '神的甜品店地图传送', 'talk-prince': '幻太子对话提示',
    'start-business': '神的甜品店开始营业提示',
    'find-prince': '走向幻太子',
}


@dataclass(frozen=True)
class EntryView:
    kind: str
    point: tuple[float, float] | None = None
    rows: tuple[tuple[str, float], ...] = ()


@cache
def _world_template():
    # 打包版的 assets 与 exe 同级，模块的 __file__ 则位于 libraries 下。
    if getattr(sys, 'frozen', False):
        root = Path(sys.executable).resolve().parent
    else:
        root = Path(__file__).resolve().parents[1]
    path = root / 'assets/images/screen/main.png'
    with Image.open(path) as image:
        return np.asarray(image.convert('L'))


def _is_world(image):
    # 使用已有的手机图标，在左上角寻找，忽略红点、地点和角色阵容。
    patch = _crop(image, (0, 0, .068, .118)).convert('L').resize((131, 127), Image.Resampling.BILINEAR)
    scores = cv2.matchTemplate(np.asarray(patch), _world_template(), cv2.TM_CCOEFF_NORMED)
    return cv2.minMaxLoc(scores)[1] >= .88


def _event_rows(image):
    from module.ocr import ocr

    left, top, _, _ = SIDEBAR
    entries = []
    for box, (text, score) in ocr.recognize_multi_lines(_crop(image, SIDEBAR)) or ():
        name = ''.join(text.split())
        if len(name) < 2 or score < .70:
            continue
        x = (int(image.width * left) + sum(p[0] for p in box) / len(box)) / image.width
        y = (int(image.height * top) + sum(p[1] for p in box) / len(box)) / image.height
        entries.append((name, (x, y)))
    return sorted(entries, key=lambda row: row[1][1])


def inspect_entry(image: Image.Image) -> EntryView:
    """只看这一帧。通用解锁弹窗的归属由调用方从上一动作核实。"""
    if '聊天对话' in _read_label(image, CHAT_TITLE) and '发起聊天' in _read_label(image, CHAT_CONTACT):
        return EntryView('chat-dialog', (.972, .067))
    world = _is_world(image)
    if world:
        # 交互提示优先：终局任务「和幻太子聊聊」时左上角仍显示欢闹厨房，但此时应该先按 F 对话。
        prompt = _read_label(image, WORLD_PROMPT)
        if '幻太子' in prompt:
            return EntryView('talk-prince')
        if '开始营业' in prompt:
            return EntryView('start-business')
        # 终局剧情结束后人物正对幻太子，但还没进入交互范围：顺着任务标记走过去。
        if '幻太子' in _read_label(image, QUEST_OBJECTIVE):
            return EntryView('find-prince')
    if ('欢闹厨房' in _read_label(image, NEAR_TITLE)
            and '前往任务目标' in _read_label(image, NEAR_OBJECTIVE)):
        return EntryView('near-kitchen')
    if world:
        return EntryView('world')
    if _read_label(image, JOURNAL) == '旅情事记' and _read_label(image, EVENTS) == '活动札记':
        if '欢闹厨房' in _read_label(image, DETAIL_TITLE):
            button = _read_label(image, DETAIL_BUTTON)
            if button == '立即解锁' and '可提前解锁' in _read_label(image, EARLY_AVAILABLE):
                return EntryView('locked', (.865, .912))
            if button == '前往参与':
                return EntryView('participate', (.865, .912))
            return EntryView('kitchen-card')
        rows = _event_rows(image)
        point = next((point for name, point in rows if '欢闹厨房' in name), None)
        return EntryView('events', point, tuple((name, point[1]) for name, point in rows))
    if (_read_label(image, DIALOG_TITLE) == '提前解锁' and _read_label(image, DIALOG_CANCEL) == '取消'
            and _read_label(image, DIALOG_CONFIRM) == '解锁'):
        return EntryView('confirm', (.612, .688))
    if '神的甜品店' in _read_label(image, MAP_TITLE) and '传送' in _read_label(image, THEME_MAP_TELEPORT):
        return EntryView('theme-teleport', (.86, .9))
    if ('欢闹厨房' in _read_label(image, MAP_TITLE) and '停止追踪' in _read_label(image, MAP_TRACK)
            and '传送' in _read_label(image, MAP_TELEPORT)):
        return EntryView('teleport', (.91, .918))
    return EntryView('other')


def _has_kitchen_prologue(image: Image.Image) -> bool:
    from module.ocr import ocr

    lines = ocr.recognize_multi_lines(_crop(image, (.14, .67, .86, .975))) or ()
    subtitles = ''.join(''.join(text.split()) for _, (text, score) in lines if score >= .78)
    return any(a in subtitles and b in subtitles for a, b in (
        ('狸狸报社门前', '虚掩的门缝'), ('仰望星空的摩天轮', '奶油蛋糕'), ('小浣熊你回来啦', '我们去开店吧'),
    ))


def _same_list(first, second):
    # 只使用左栏卡名和纵坐标。右侧演示、背景动画与卡片的“新”标记都会持续变化。
    old = dict(first)
    current = dict(second)
    common = old.keys() & current.keys()
    stable = sum(abs(old[name] - current[name]) < .012 for name in common)
    return stable >= 2 and stable >= .69 * max(len(old), len(current))


class _CardSearch:
    def __init__(self):
        self.reverse = False
        self.pages = []
        self.still = 0

    def drag(self, rows):
        if len(rows) < 2:
            return None  # 先等列表显示清楚，本帧不能断言到达底部。
        if self.pages and _same_list(self.pages[-1], rows):
            self.still += 1
        else:
            self.still = 0
        cycled = self.still == 0 and any(_same_list(previous, rows) for previous in self.pages[:-1])
        if self.still >= 2 or cycled or len(self.pages) >= 14:
            if self.reverse:
                raise RuntimeError('已在活动列表向下和向上查找，仍未找到欢闹厨房卡片')
            self.reverse = True
            self.pages.clear()
            self.still = 0
        self.pages.append(rows)
        return (LEFT_HIGH, LEFT_LOW) if self.reverse else (LEFT_LOW, LEFT_HIGH)


def _open_journal(snapshot):
    import win32gui
    from tools.kitchen_flow import _hold_for_pause

    _hold_for_pause()

    def foreground():
        if win32gui.GetForegroundWindow() != snapshot[0]:
            raise GameNotForeground('打开活动列表前游戏窗口失焦')

    if _send_checked(foreground, 'press_key', 'f1', wait_time=.09) is False:
        from tools.kitchen_flow import _PageActionUnconfirmed
        raise _PageActionUnconfirmed('未发送打开活动列表的 F1 按键')


def _interact_key() -> str:
    """游戏里设置的交互键（默认 F）。

    输入后端只按字面发送按键，用户在游戏里改了交互键时必须按改后的键，
    否则走到门口或幻太子身边也无法交互。读不到配置时退回 F。
    """
    try:
        from module.config import cfg

        return cfg.get_game_hotkey("hotkey_interact", "f") or "f"
    except Exception:
        return "f"


def _approach_kitchen(snapshot):
    import win32gui
    from tools.kitchen_flow import _hold_for_pause

    _hold_for_pause()

    def foreground(when):
        def check():
            if win32gui.GetForegroundWindow() != snapshot[0]:
                raise GameNotForeground(f'走近厨房{when}游戏窗口失焦')
        return check

    if _send_checked(foreground('前'), 'press_key', 'w', wait_time=.55) is False:
        from tools.kitchen_flow import _PageActionUnconfirmed
        raise _PageActionUnconfirmed('未发送走近厨房的 W 按键')
    time.sleep(.25)
    _hold_for_pause()
    key = _interact_key()
    if _send_checked(foreground('后'), 'press_key', key, wait_time=.08) is False:
        from tools.kitchen_flow import _PageActionUnconfirmed
        raise _PageActionUnconfirmed(f'未发送进入厨房的 {key.upper()} 按键')


def _press(snapshot, key, seconds, what):
    import win32gui
    from tools.kitchen_flow import _hold_for_pause

    _hold_for_pause()

    def foreground():
        if win32gui.GetForegroundWindow() != snapshot[0]:
            raise GameNotForeground(f'{what}前游戏窗口失焦')

    if _send_checked(foreground, 'press_key', key, wait_time=seconds) is False:
        from tools.kitchen_flow import _PageActionUnconfirmed
        raise _PageActionUnconfirmed(f'未发送{what}的 {key.upper()} 按键')


# 任务目标标记 ◇ 的青色部分：1920×1080 画面下 36×36，取自实机截图，按位压缩。
_MARKER_SHAPE = (
    'AAAAAAAAAAAAAAAAAAAAAAAAAAAwAAAABwAAAAD4AAAAD8AAAAH+AAAAP+AAAAffAAAAfPgAAA+PwAAB+H4AAH8T8AAP4R/AA/h4/gB/H8P4'
    'B+D8H4A/B4fwAfx4/gAP4R+AAD8B4AAB+H4AAA+HwAAAfPgAAAPfAAAAH+AAAAH8AAAAD8AAAAB4AAAABwAAAAAQAAAAAAAAAAAAAAAAAAAA'
)
# 找 ◇ 时不看的界面：左上小地图、左侧任务栏（它的图标也是 ◇）。
_MARKER_IGNORE = ((0, 0, .15, .25), (0, .24, .22, .40))


class PrinceUnreachable(RuntimeError):
    """走不到幻太子身边：由调用方改用活动札记传送。"""


@cache
def _marker_template():
    import base64

    bits = np.unpackbits(np.frombuffer(base64.b64decode(_MARKER_SHAPE), np.uint8))[:36 * 36]
    return (bits.reshape(36, 36) * 255).astype(np.uint8)


def _marker_icon(image: Image.Image):
    """找任务标记 ◇（包括被挤到屏幕边缘、没有米数的情况），返回屏幕比例坐标。

    只认孤立的 ◇：周围也是一大片青色（例如换人时的光柱）的不算。
    """
    rgb = np.asarray(image.convert('RGB').resize((1920, 1080), Image.Resampling.BILINEAR))
    mask = cv2.inRange(cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV), (80, 90, 120), (100, 255, 255))
    for left, top, right, bottom in _MARKER_IGNORE:
        mask[int(top * 1080):int(bottom * 1080), int(left * 1920):int(right * 1920)] = 0
    best = None
    for scale in (.9, 1.0, 1.12):
        shape = cv2.resize(_marker_template(), None, fx=scale, fy=scale, interpolation=cv2.INTER_NEAREST)
        height, width = shape.shape
        scores = cv2.matchTemplate(mask, shape, cv2.TM_CCOEFF_NORMED)
        for y, x in zip(*np.nonzero(scores >= .78)):
            cx, cy = x + width // 2, y + height // 2
            around = mask[max(0, cy - height):cy + height, max(0, cx - width):cx + width]
            if (around > 0).sum() <= 1.6 * (shape > 0).sum():
                if best is None or scores[y, x] > best[0]:
                    best = (scores[y, x], cx / 1920, cy / 1080)
    return (float(best[1]), float(best[2])) if best else None


def _quest_marker(image: Image.Image):
    """找任务目标标记下方的「N米」，返回 (横坐标, 纵坐标, 米数)，屏幕比例坐标。"""
    from module.ocr import ocr

    left, top, right, bottom = MARKER_AREA
    found = []
    for box, (text, score) in ocr.recognize_multi_lines(_crop(image, MARKER_AREA)) or ():
        match = re.fullmatch(r'(\d{1,3})米', ''.join(text.split()))
        if match is None or score < .6:
            continue
        x = left + sum(p[0] for p in box) / len(box) / image.width
        y = top + sum(p[1] for p in box) / len(box) / image.height
        found.append((x, y, int(match.group(1))))
    # 同屏有多个标记时取最近的一个。
    return min(found, key=lambda marker: marker[2]) if found else None


def _approach_prince(snapshot, log, directory: Path, max_steps=18):
    """顺着任务标记走到幻太子身边，直到右侧出现「F 幻太子」的交互提示。

    终局剧情结束后人物一般正对幻太子，往前走几步即可。每一步重新截图：标记偏左右先横移对准，
    再按距离向前走一段。下列情况抛出 PrinceUnreachable，由调用方改用活动札记传送：
    标记在身后或侧面（屏幕边缘只有 ◇ 没有米数）、连续 3 次读不到米数、距离连续 5 步不缩短、
    走满 max_steps 步。不在大世界时立即交回调用方。
    """
    best = None
    stalled = unseen = 0
    for step in range(1, max_steps + 1):
        image = snapshot[1][0]
        if not _is_world(image) or '幻太子' in _read_label(image, WORLD_PROMPT):
            return snapshot
        marker = _quest_marker(image)
        if marker is None:
            icon = _marker_icon(image)
            if icon is not None and (icon[1] > .62 or icon[0] < .2 or icon[0] > .8):
                _save_sample(image, directory / 'prince-marker-behind.jpg')
                raise PrinceUnreachable('幻太子的任务标记在身后或侧面')
            unseen += 1
            if unseen >= 3:
                _save_sample(image, directory / 'prince-marker-missing.jpg')
                raise PrinceUnreachable('连续 3 次读不到幻太子的任务标记距离')
            log(f'走向幻太子：暂时看不到任务标记距离，向前走一小步（第 {step} 步）')
            _press(snapshot, 'w', .3, '走向幻太子')
        else:
            unseen = 0
            x, _, meters = marker
            if best is None or meters < best:
                best, stalled = meters, 0
            else:
                stalled += 1
                if stalled >= 5:
                    _save_sample(image, directory / 'prince-approach-stalled.jpg')
                    raise PrinceUnreachable(f'走向幻太子连续 5 步距离没有缩短（约 {meters} 米）')
            offset = x - .5
            if abs(offset) > .08:
                # 镜头不会跟着横移转向，往标记那一侧横移就能把它拉回中间。
                _press(snapshot, 'a' if offset < 0 else 'd', min(.45, .12 + abs(offset)), '对准幻太子')
                time.sleep(.15)
            walk = .8 if meters >= 5 else .45 if meters >= 3 else .25
            log(f'走向幻太子：距离约 {meters} 米（第 {step} 步）')
            _press(snapshot, 'w', walk, '走向幻太子')
        time.sleep(.35)
        snapshot = capture_game()
    _save_sample(snapshot[1][0], directory / 'prince-approach-stalled.jpg')
    raise PrinceUnreachable(f'走向幻太子 {max_steps} 步仍没有出现交互提示')


def _talk_to_prince(snapshot, log, max_seconds=90, recover=None):
    """按 F 和幻太子对话，一直点对白（有选项时点较靠前的一项）直到回到大世界。

    对话开始后，暂停或短暂失焦都留在这里处理：恢复后重新截图继续推进，这段时间不计入对话时限。
    不能交回入口，否则入口认不出这段对白属于厨房，会当成无法确认的剧情报错。
    recover 接收 GameNotForeground，等游戏回到前台后返回新截图；超出等待预算时由它抛出错误。
    """
    from tools.kitchen_flow import _PageActionUnconfirmed, _PausedAction, _click

    _press(snapshot, _interact_key(), .08, '和幻太子对话')
    deadline = time.monotonic() + max_seconds
    time.sleep(1.5)
    while time.monotonic() < deadline:
        interrupted_at = time.monotonic()
        try:
            snapshot = capture_game()
            if _is_world(snapshot[1][0]):
                log('幻太子对话结束')
                return snapshot
            # 对白和选项共用这个位置：有选项时选中较靠前的一项，没有选项时推进对白。
            _click(snapshot, (.75, .625))
        except _PausedAction:
            deadline += time.monotonic() - interrupted_at
            continue
        except _PageActionUnconfirmed:
            # 一次对白点击没送达（例如后台投递被打断）：留在对话里重新截图重试，在对话时限内有限重试。
            time.sleep(.3)
            continue
        except GameNotForeground as error:
            if recover is None:
                raise
            log('幻太子对话中游戏失焦，等待恢复后继续对话')
            recover(error)
            deadline += time.monotonic() - interrupted_at
            continue
        time.sleep(1.2)
    raise RuntimeError('幻太子对话超过 90 秒仍未结束，已停止操作')


def enter_kitchen(directory: Path, *, wait_for_game=30, log=None, max_seconds=110, resume_story=False, echo=None):
    """从大世界、活动札记或已打开的厨房接管，返回已确认的厨房页面。

    不传 log 时写 entry.log；echo 接收给用户看的进度（主程序传入日志模块），不传则带秒数直接打印。
    """
    from tools.kitchen_flow import (
        FOREGROUND_STABLE_SECONDS, _PageActionUnconfirmed, _PausedAction, _click, _current_page, _drag,
        _wait_out_pause, paused_seconds,
    )

    directory.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    deadline = started + max_seconds
    # 暂停基准在首次等待游戏前就记下：首次等待窗口时的暂停也要加回入口时限。
    pause_mark = paused_seconds()
    if log is None:
        def log(message):
            line = f'{time.monotonic() - started:.1f}s {message}'
            with (directory / 'entry.log').open('a', encoding='utf-8') as output:
                output.write(line + '\n')
            if echo is None:
                print(line, flush=True)
            else:
                echo(message)

    snapshot = _wait_for_game(wait_for_game)
    window = snapshot[0]
    foreground_lost_since = None
    recovery_budget = max(1, min(wait_for_game, 60, max_seconds))

    recovered_at = None

    def recover_game(error):
        nonlocal foreground_lost_since, recovered_at
        # 连续失焦预算按不含暂停的时钟计算，失焦期间暂停多久都不算进去。
        now = _work_clock()
        # 只限制连续失焦：恢复后在前台正常运行一阵再失焦，按新的一次计时。
        if foreground_lost_since is None or (
            recovered_at is not None and now - recovered_at >= FOREGROUND_STABLE_SECONDS
        ):
            foreground_lost_since = now
        remaining = recovery_budget - (now - foreground_lost_since)
        if remaining <= 0:
            raise RuntimeError(
                f'游戏窗口连续 {recovery_budget} 秒失焦或被其他窗口遮挡，已停止输入；请关闭弹窗后重新运行'
            ) from error
        point = getattr(error, 'screen_point', None)
        try:
            # 入口剩余时限按当前已扣除的暂停时长换算。
            entry_left = base_deadline + paused_seconds() - pause_mark - time.monotonic()
            snapshot = _wait_for_game(
                min(remaining, max(0, entry_left)),
                required_points=(point,) if point is not None else (),
            )
            recovered_at = _work_clock()
            return snapshot
        except GameNotForeground as wait_error:
            raise RuntimeError(
                f'游戏窗口连续 {recovery_budget} 秒失焦或被其他窗口遮挡，已停止输入；请关闭弹窗后重新运行'
            ) from wait_error

    search = _CardSearch()
    attempts = Counter()
    last_input = {}
    unlock_until = None
    entered = False
    theme_arrived = False
    theme_steps = 0
    # 走不到幻太子身边时改走「F1 活动札记 → 前往参与 → 传送到神的甜品店」，落地就在幻太子旁边。
    prince_teleport = False
    sequence = 0
    unseen_since = None
    def fresh_snapshot():
        # 暂停恢复后窗口和画面都可能变了，重新截图再识别。
        try:
            return capture_game()
        except GameNotForeground as error:
            log('游戏失焦或被其他窗口遮挡，等待恢复')
            return recover_game(error)

    base_deadline = deadline
    while True:
        # 暂停时长一律不计入入口时限：不论停在循环顶部，还是停在某个点击、按键或幻太子对话里。
        deadline = base_deadline + paused_seconds() - pause_mark
        if time.monotonic() >= deadline:
            break
        if _wait_out_pause():
            unseen_since = None
            snapshot = fresh_snapshot()
            continue
        if snapshot[0] != window:
            raise GameNotForeground('游戏窗口发生变化，已停止活动入口操作')
        image = snapshot[1][0]
        view = inspect_entry(image)
        if view.kind == 'find-prince' and prince_teleport and not theme_arrived:
            view = EntryView('world')
        if theme_arrived and view.kind == 'near-kitchen':
            # 传送到神的甜品店后统一用「向前走直到出现提示」，不受「走近厨房」两次上限影响。
            view = EntryView('world')
        now = time.monotonic()
        action = None
        gesture = None
        if view.kind != 'other':
            resume_story = False
        if view.kind == 'other':
            page = _current_page(image)
            if page.name != '未识别画面' and (
                page.action != 'story' or entered or resume_story or _has_kitchen_prologue(image)
            ):
                log(f'已进入{page.description()}，交给厨房流程')
                return page
        elif view.kind == 'confirm':
            # 弹窗有效期按实际经过的时间算，暂停的时长不计入。
            if unlock_until is None or now > unlock_until[0] + paused_seconds() - unlock_until[1]:
                # 无法确认弹窗来自厨房（例如点「立即解锁」后失焦，或接管时就开着）：不点「解锁」也不直接退出，
                # 先点「取消」关掉弹窗（对任何活动都无害），回到活动卡片后重新点「立即解锁」，弹窗来源就能确认。
                # 连续两次取消仍回不到可确认的流程时，由通用的两次上限停下并保留截图。
                _save_sample(image, directory / 'unverified-unlock.jpg')
                action = '取消未确认的解锁弹窗'
                view = EntryView('confirm', DIALOG_CANCEL_POINT)
            else:
                action = '确认解锁'
        elif view.kind == 'world':
            unlock_until = None
            if theme_arrived:
                # 终局后传送到「神的甜品店」门口：往前走，直到出现幻太子或「开始营业吧」的提示。
                if theme_steps >= 12:
                    _save_sample(image, directory / 'theme-walk-stalled.jpg')
                    raise RuntimeError('传送到神的甜品店后往前走了 12 步仍没有出现交互提示，已保留截图')
                theme_steps += 1
                log(f'神的甜品店：向前走（第 {theme_steps} 步）')
                try:
                    _press(snapshot, 'w', .45, '向前走')
                except GameNotForeground as error:
                    snapshot = recover_game(error)
                    continue
                except _PausedAction:
                    theme_steps -= 1
                    snapshot = fresh_snapshot()
                    continue
                except _PageActionUnconfirmed as error:
                    log(f'{error}，重新识别页面')
                    snapshot = fresh_snapshot()
                    continue
                time.sleep(.3)
            elif not entered:
                action = '打开活动札记'
        elif view.kind == 'talk-prince':
            sequence += 1
            _save_sample(image, directory / f'entry-{sequence:02}.jpg')
            log('活动入口：和幻太子对话')
            try:
                snapshot = _talk_to_prince(snapshot, log, recover=recover_game)
            except GameNotForeground as error:
                snapshot = recover_game(error)
            except _PausedAction:
                snapshot = fresh_snapshot()
            except _PageActionUnconfirmed as error:
                # 开始对话的交互键没送达：重新识别后再按，由入口时限兜底。
                log(f'{error}，重新识别页面')
                snapshot = fresh_snapshot()
            theme_steps = 0
            continue
        elif view.kind == 'find-prince':
            sequence += 1
            _save_sample(image, directory / f'entry-{sequence:02}.jpg')
            try:
                snapshot = _approach_prince(snapshot, log, directory)
            except GameNotForeground as error:
                snapshot = recover_game(error)
            except _PausedAction:
                snapshot = fresh_snapshot()
            except _PageActionUnconfirmed as error:
                log(f'{error}，重新识别页面')
                snapshot = fresh_snapshot()
            except PrinceUnreachable as error:
                if prince_teleport or theme_arrived:
                    raise RuntimeError(f'{error}，传送到神的甜品店后仍走不到幻太子身边，已保留截图') from None
                log(f'{error}，改用活动札记传送到幻太子身边')
                prince_teleport = True
                entered = False
            continue
        elif view.kind == 'start-business':
            action = '开始营业'
        elif view.kind == 'theme-teleport':
            entered = True
            theme_arrived = True
            action = '传送到神的甜品店'
        elif view.kind == 'events':
            unlock_until = None
            entered = False
            if view.point:
                action = '选中欢闹厨房卡片'
            else:
                try:
                    gesture = search.drag(view.rows)
                except RuntimeError:
                    _save_sample(image, directory / 'event-list-not-found.jpg')
                    raise
        elif view.kind == 'locked':
            action = '立即解锁'
        elif view.kind == 'participate':
            action = '前往参与'
        elif view.kind == 'teleport':
            entered = True
            action = '确认传送'
        elif view.kind == 'near-kitchen':
            action = '走近厨房'
        elif view.kind == 'chat-dialog':
            action = '关闭聊天窗口'
        if gesture:
            direction = '向上查找' if search.reverse else '向下查找'
            log(f'活动左栏{direction}')
            try:
                _drag(snapshot, *gesture, duration=.65)
            except _PausedAction:
                snapshot = fresh_snapshot()
                continue
            except (GameNotForeground, _PageActionUnconfirmed) as error:
                log(f'{error}，重新读取活动列表')
                if isinstance(error, GameNotForeground):
                    snapshot = recover_game(error)
                    continue
            else:
                foreground_lost_since = None
            time.sleep(.65)
            unseen_since = None
        elif action:
            unseen_since = None
            if now - last_input.get(action, -1e9) >= 3.0:
                if attempts[action] >= 2:
                    _save_sample(image, directory / 'entry-stalled.jpg')
                    raise RuntimeError(f'活动入口两次{action}后画面未推进，已保留截图')
                attempts[action] += 1
                sequence += 1
                _save_sample(image, directory / f'entry-{sequence:02}.jpg')
                log(f'活动入口：{action}')
                try:
                    if action == '打开活动札记':
                        _open_journal(snapshot)
                    elif action == '走近厨房':
                        _approach_kitchen(snapshot)
                    elif action == '开始营业':
                        _press(snapshot, _interact_key(), .08, '开始营业')
                    else:
                        _click(snapshot, view.point)
                except GameNotForeground as error:
                    entered = resume_story = False
                    unlock_until = None
                    attempts[action] -= 1
                    log(f'{error}，回到前台后重新确认活动入口')
                    snapshot = recover_game(error)
                    continue
                except _PausedAction:
                    # 暂停不是操作失败，不占用这一步的两次机会。
                    attempts[action] -= 1
                    snapshot = fresh_snapshot()
                    continue
                except _PageActionUnconfirmed as error:
                    log(f'{error}，重新识别页面')
                else:
                    foreground_lost_since = None
                    if action == '立即解锁':
                        unlock_until = (time.monotonic() + 14, paused_seconds())
                    elif action in ('确认解锁', '前往参与', '确认传送', '走近厨房', '传送到神的甜品店', '开始营业'):
                        entered = True
                last_input[action] = time.monotonic()
                time.sleep(.65)
        else:
            if unseen_since is None:
                unseen_since = now
            # 确认解锁后可能先播放动画，等下一张可识别的剧情或活动画面再操作。
            if now - unseen_since >= (32 if entered else 12):
                _save_sample(image, directory / 'entry-unrecognized.jpg')
                if view.kind == 'other' and page.action == 'story':
                    raise RuntimeError('当前剧情未能确认属于欢闹厨房。如已确认，可用 --resume-kitchen-story 接回剧情')
                raise RuntimeError('活动入口未能确认下一步，已保存当前画面')
        time.sleep(.20)
        try:
            snapshot = capture_game()
        except GameNotForeground as error:
            log('游戏失焦或被其他窗口遮挡，等待恢复')
            unlock_until = None
            entered = resume_story = False
            snapshot = recover_game(error)
    _save_sample(snapshot[1][0], directory / 'entry-timeout.jpg')
    raise RuntimeError('欢闹厨房入口查找达到时限，已保存当前画面')
