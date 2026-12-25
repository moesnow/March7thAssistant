"""专项任务页的数据：能不能运行、运行前须知、上次运行和「已领完」。"""
import sys
import time
from dataclasses import dataclass
from datetime import datetime

from PySide6.QtCore import QObject, Signal

from app.common.notice import NoticeLevel
from app.common.run_result import LEVEL_BADGES, RUN_BADGES
from app.tools.adb_service import display_connection
from module.localization import tr
from module.overview.labels import RESULTS
from module.search.setting_text import CHOICES
from module.special_catalog import BY_ID, SPECIAL_TASKS
from .settings_state import config_events

COLLECTION_TOTAL = 6  # 庸众集的关卡数，和 tasks.weekly.unknowable_ui.COLLECTION_LEVELS 一致
# 状态胶囊的文字和色调。
STATE_TEXT = {
    "running": "正在运行", "done": "已领完", "ended": "已结束", "unsupported": "当前不支持", "new": "未运行",
    "success": "上次完成", "stopped": "上次已停止", "failed": "上次没完成",
}
STATE_TONES = {
    "running": "accent", "done": "success", "ended": "neutral", "unsupported": "neutral", "new": "neutral",
}
# 没有上次运行可说时，列表第二行的文字。
ROW_TEXT = {"running": "正在运行", "ended": "已结束", "new": "还没运行过", "unsupported": "当前运行方式不支持"}
# 运行记录里的停止原因，换成说给用户听的话。
REASONS = {
    "unknowable_story_required": "要先在游戏里完成「混沌涟漪」",
    "unknowable_tomb_locked": "要先在游戏里解锁「谁人的陵寝」",
    "unknowable_timeout": "到了单局时限，对局已保留",
    "unknowable_review_required": "开发模式下已停住，对局已保留",
    "unknowable_unavailable": "没能继续，对局已保留",
    "dreamland_epilogue_walk": "主线 10 关已完成，请在游戏里手动跑完尾声「回旋」剧情后再次运行",
    "unsupported_backend": "当前运行方式不支持",
}
OUTCOMES = {"success": "已完成", "running": "正在运行", "stopped": "已停止", "interrupted": "已停止", "failed": "没有完成"}
# 这些原因停下时对局还保留着，下次能接着打，算「已停止」而不是「没完成」。
PAUSED = {
    "unknowable_story_required",
    "unknowable_tomb_locked",
    "unknowable_timeout",
    "unknowable_review_required",
    "dreamland_epilogue_walk",
}


@dataclass(frozen=True)
class Check:
    state: str  # ok：满足；fail：不满足；note：程序判断不了，只是提醒
    text: str


@dataclass(frozen=True)
class LastRun:
    run_id: str
    started: datetime | None
    status: str
    reason: str | None
    progress: str
    text: str


@dataclass(frozen=True)
class SpecialState:
    kind: str
    text: str
    tone: str
    row: str  # 左侧列表第二行
    mark: str | None = None


def _started(record):
    try:
        return datetime.fromisoformat(str(record.get("started_at"))).astimezone().replace(tzinfo=None)
    except (TypeError, ValueError):
        return None


def _progress(task_id, record):
    """运行记录里能说明进度的部分，例如「庸众集 4/6」「通关 1 次 · 难题 3」。"""
    if task_id != "unknowable":
        return ""
    done = record.get("unknowable_collection_done")
    if isinstance(done, list):
        return tr("庸众集 {done}/{total}").format(done=len(done), total=COLLECTION_TOTAL)
    parts = []
    completed = record.get("unknowable_completed")
    if type(completed) is int and completed > 0:
        parts.append(tr("通关 {count} 次").format(count=completed))
    difficulty = record.get("unknowable_difficulty")
    if type(difficulty) is int:
        parts.append(tr("难题 {level}").format(level=difficulty))
    return " · ".join(parts)


class SpecialModel(QObject):
    changed = Signal()

    def __init__(self, window, overview=None):
        super().__init__(window)
        self.window = window
        self.overview = overview if overview is not None else window.homeInterface.model
        self.config = self.overview.config
        self.overview.changed.connect(self._updated)
        config_events(self.config).changed.connect(self._updated)
        history = getattr(window, "runHistory", None)
        if history is not None:
            history.changed.connect(self._updated)

    def _updated(self, *_):
        self.changed.emit()

    def tasks(self):
        return SPECIAL_TASKS

    def done_at(self, task_id):
        value = self.config.get_value(BY_ID[task_id].done_key)
        try:
            return datetime.fromtimestamp(float(value)) if value else None
        except (TypeError, ValueError, OSError, OverflowError):
            return None

    def set_done(self, task_id, done):
        self.config.set_value(BY_ID[task_id].done_key, time.time() if done else 0)
        return True

    def running(self, task_id):
        controller = getattr(self.window, "runController", None)
        try:
            return bool(controller and controller.isTaskRunning()
                        and controller.current_task in BY_ID[task_id].actions)
        except RuntimeError:
            return False

    def supported(self, task_id):
        from module.config.platform import InvalidGameConnection
        from utils.tasks import task_is_supported
        if display_connection(self.config).error:
            return False
        try:
            return task_is_supported(BY_ID[task_id].action, self.config)
        except InvalidGameConnection:
            return False

    def checks(self, task_id):
        task = BY_ID[task_id]
        connection = display_connection(self.config)
        result = []
        if "local" in task.requires:
            backend = connection.control_backend
            if sys.platform != "win32":
                result.append(Check("fail", tr("只能在 Windows 上用本地客户端运行")))
            elif connection.error is None and backend == "local":
                result.append(Check("ok", tr("运行方式：本地客户端")))
            elif backend in CHOICES["control_backend"]:
                name = tr(CHOICES["control_backend"][backend])
                result.append(Check("fail", tr("运行方式：{name}，需要本地客户端").format(name=name)))
            else:
                result.append(Check("fail", tr("运行方式需要改成本地客户端")))
        if "pc" in task.requires:
            if connection.ui_profile == "touch_720":
                result.append(Check("fail", tr("游戏界面：触屏模式，需要电脑版界面")))
            else:
                result.append(Check("ok", tr("游戏界面：电脑版")))
        result.extend(Check("note", tr(note)) for note in task.notes)
        return tuple(result)

    def _account(self):
        model = getattr(self.window, "accountModel", None)
        try:
            return model.current() if model and model.active() else None
        except Exception:
            return None

    def last_run(self, task_id):
        """本账号最近一次运行这个专项任务的记录；运行记录只保留最近几百条，更早的就不显示了。"""
        from module.overview.history import result_status
        history = getattr(self.window, "runHistory", None)
        if history is None:
            return None
        actions = BY_ID[task_id].actions
        uid = self._account()
        latest = None
        for run_id, record in history.records():
            if not isinstance(record, dict) or record.get("task") not in actions:
                continue
            owner = record.get("account") if isinstance(record.get("account"), dict) else {}
            if uid and owner.get("uid") not in (None, uid):
                continue
            if latest is None or run_id > latest[0]:
                latest = (run_id, record)
        if latest is None:
            return None
        run_id, record = latest
        status = result_status(record)
        started = _started(record)
        progress = _progress(task_id, record)
        reason = record.get("reason") or record.get("interruption_reason")
        outcome = tr(REASONS[reason]) if reason in REASONS else tr(OUTCOMES.get(status) or RESULTS.get(status, OUTCOMES["failed"]))
        if status == "success" and progress:
            outcome = ""  # 进度已经说明了结果，右上角也会显示「上次完成」
        parts = [started.strftime("%m-%d %H:%M")] if started else []
        parts += [part for part in (progress, outcome) if part]
        return LastRun(run_id, started, status, reason, progress, " · ".join(parts))

    def state(self, task_id, at=None):
        task = BY_ID[task_id]
        done = self.done_at(task_id)
        last = self.last_run(task_id)
        result = None
        if self.running(task_id):
            kind = "running"
        elif done is not None:
            kind = "done"
        elif task.ended(at):
            kind = "ended"
        elif not self.supported(task_id):
            kind = "unsupported"
        elif last is None:
            kind = "new"
        else:
            kind = {"success": "success", "stopped": "stopped", "interrupted": "stopped"}.get(last.status, "failed")
            result = RUN_BADGES.get(last.status, RUN_BADGES["failed"])
            if last.status == "failed" and last.reason in PAUSED:
                kind = "stopped"
                result = LEVEL_BADGES[NoticeLevel.WARNING]
        text = STATE_TEXT[kind]
        if kind == "failed" and last.status in ("timeout", "skipped", "blocked", "partial"):
            text = RESULTS[last.status]
        tone, mark = result or (STATE_TONES[kind], None)
        if kind == "done":
            row = tr("已领完 · {date}").format(date=done.strftime("%m-%d"))
        elif kind in ROW_TEXT:
            row = tr(ROW_TEXT[kind])
        else:
            summary = last.progress or tr(text)
            row = summary + " · " + tr("上次 {date}").format(date=last.started.strftime("%m-%d")) if last.started else summary
        if task.ends is not None and kind not in ("done", "ended"):
            days = task.days_left(at)
            row = tr("还剩 {days} 天").format(days=days) + " · " + row if days > 0 else tr("今天结束") + " · " + row
        return SpecialState(kind, tr(text), tone, row, mark)

    def finished(self, task_id):
        """收进「已领完 · 已结束」分组。"""
        return self.state(task_id).kind in ("done", "ended")

    def can_run(self, task_id, action=None):
        from module.overview.shortcuts import available_actions
        task = BY_ID[task_id]
        action = action or task.action
        return action in task.actions and action in available_actions(self.config)

    def run(self, task_id, action=None):
        action = action or BY_ID[task_id].action
        if not self.can_run(task_id, action):
            return False
        return self.overview.launch_shortcut(action)
