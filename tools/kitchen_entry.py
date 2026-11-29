"""从大世界的 F1 活动札记进入欢闹厨房，支持首次提前解锁。"""
from __future__ import annotations

import time
from collections import Counter
from dataclasses import dataclass
from functools import cache
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

from tools.kitchen import (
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
NEAR_OBJECTIVE = (.04, .33, .22, .39)
CHAT_TITLE = (.03, .02, .12, .08)
CHAT_CONTACT = (.04, .88, .20, .95)
CHAT_CLOSE = (.95, .035, .99, .10)
DIALOG_TITLE = (.387, .290, .466, .339)
DIALOG_CANCEL = (.387, .670, .420, .705)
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
}


@dataclass(frozen=True)
class EntryView:
    kind: str
    point: tuple[float, float] | None = None
    rows: tuple[tuple[str, float], ...] = ()


@cache
def _world_template():
    path = Path(__file__).resolve().parents[1] / 'assets/images/screen/main.png'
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
    from module.automation import auto

    if win32gui.GetForegroundWindow() != snapshot[0]:
        raise GameNotForeground('打开活动列表前游戏窗口失焦')
    if auto.press_key('f1', wait_time=.09) is False:
        from tools.kitchen_flow import _PageActionUnconfirmed
        raise _PageActionUnconfirmed('未发送打开活动列表的 F1 按键')


def _approach_kitchen(snapshot):
    import win32gui
    from module.automation import auto

    if win32gui.GetForegroundWindow() != snapshot[0]:
        raise GameNotForeground('走近厨房前游戏窗口失焦')
    if auto.press_key('w', wait_time=.55) is False:
        from tools.kitchen_flow import _PageActionUnconfirmed
        raise _PageActionUnconfirmed('未发送走近厨房的 W 按键')
    time.sleep(.25)
    if win32gui.GetForegroundWindow() != snapshot[0]:
        raise GameNotForeground('走近厨房后游戏窗口失焦')
    if auto.press_key('f', wait_time=.08) is False:
        from tools.kitchen_flow import _PageActionUnconfirmed
        raise _PageActionUnconfirmed('未发送进入厨房的 F 按键')


def _press(snapshot, key, seconds, what):
    import win32gui
    from module.automation import auto

    if win32gui.GetForegroundWindow() != snapshot[0]:
        raise GameNotForeground(f'{what}前游戏窗口失焦')
    if auto.press_key(key, wait_time=seconds) is False:
        from tools.kitchen_flow import _PageActionUnconfirmed
        raise _PageActionUnconfirmed(f'未发送{what}的 {key.upper()} 按键')


def _talk_to_prince(snapshot, log, max_seconds=90):
    """按 F 和幻太子对话，一直点对白（有选项时点较靠前的一项）直到回到大世界。"""
    from tools.kitchen_flow import _click

    _press(snapshot, 'f', .08, '和幻太子对话')
    deadline = time.monotonic() + max_seconds
    time.sleep(1.5)
    while time.monotonic() < deadline:
        snapshot = capture_game()
        if _is_world(snapshot[1][0]):
            log('幻太子对话结束')
            return snapshot
        # 对白和选项共用这个位置：有选项时选中较靠前的一项，没有选项时推进对白。
        _click(snapshot, (.75, .625))
        time.sleep(1.2)
    raise RuntimeError('幻太子对话超过 90 秒仍未结束，已停止操作')


def enter_kitchen(directory: Path, *, wait_for_game=30, log=None, max_seconds=110, resume_story=False):
    """从大世界、活动札记或已打开的厨房接管，返回已确认的厨房页面。"""
    from tools.kitchen_flow import _PageActionUnconfirmed, _click, _current_page, _drag

    directory.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    deadline = started + max_seconds
    if log is None:
        def log(message):
            line = f'{time.monotonic() - started:.1f}s {message}'
            with (directory / 'entry.log').open('a', encoding='utf-8') as output:
                output.write(line + '\n')
            print(line, flush=True)

    snapshot = _wait_for_game(wait_for_game)
    window = snapshot[0]
    foreground_lost_since = None
    recovery_budget = max(1, min(wait_for_game, 60, max_seconds))

    def recover_game(error):
        nonlocal foreground_lost_since
        now = time.monotonic()
        if foreground_lost_since is None:
            foreground_lost_since = now
        remaining = recovery_budget - (now - foreground_lost_since)
        if remaining <= 0:
            raise RuntimeError(
                f'游戏窗口连续 {recovery_budget} 秒失焦或被其他窗口遮挡，已停止输入；请关闭弹窗后重新运行'
            ) from error
        point = getattr(error, 'screen_point', None)
        try:
            return _wait_for_game(
                min(remaining, max(0, deadline - time.monotonic())),
                required_points=(point,) if point is not None else (),
            )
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
    sequence = 0
    unseen_since = None
    while time.monotonic() < deadline:
        if snapshot[0] != window:
            raise GameNotForeground('游戏窗口发生变化，已停止活动入口操作')
        image = snapshot[1][0]
        view = inspect_entry(image)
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
            if unlock_until is None or now > unlock_until:
                _save_sample(image, directory / 'unverified-unlock.jpg')
                raise RuntimeError('当前是通用提前解锁弹窗，未确认由厨房活动打开')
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
                time.sleep(.3)
            elif not entered:
                action = '打开活动札记'
        elif view.kind == 'talk-prince':
            sequence += 1
            _save_sample(image, directory / f'entry-{sequence:02}.jpg')
            log('活动入口：和幻太子对话')
            try:
                snapshot = _talk_to_prince(snapshot, log)
            except GameNotForeground as error:
                snapshot = recover_game(error)
            theme_steps = 0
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
                        _press(snapshot, 'f', .08, '开始营业')
                    else:
                        _click(snapshot, view.point)
                except GameNotForeground as error:
                    entered = resume_story = False
                    unlock_until = None
                    attempts[action] -= 1
                    log(f'{error}，回到前台后重新确认活动入口')
                    snapshot = recover_game(error)
                    continue
                except _PageActionUnconfirmed as error:
                    log(f'{error}，重新识别页面')
                else:
                    foreground_lost_since = None
                    if action == '立即解锁':
                        unlock_until = time.monotonic() + 14
                    elif action in ('确认解锁', '前往参与', '确认传送', '走近厨房', '传送到神的甜品店', '开始营业'):
                        entered = True
                last_input[action] = time.monotonic()
                time.sleep(.65)
        else:
            if unseen_since is None:
                unseen_since = now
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
