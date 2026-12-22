"""兼容只有整次结果的旧运行记录。时间统一转换为本地时间。"""
from dataclasses import dataclass
from datetime import datetime, timedelta
import logging
from math import isfinite

from module.accounts.reasons import reason_text
from module.localization import tr
from utils import runs
from utils.tasks import TASK_NAMES, PAUSABLE_TASKS
from .plan import PAGE_RETRY_STEPS, STEP_NAMES, STEPS
from .types import LiveRun, RunInfo, StepResult


def game_day(value, hour=4):
    return (value - timedelta(hours=hour)).date()


def _local(value):
    dt = datetime.fromisoformat(value)
    return dt.astimezone().replace(tzinfo=None) if dt.tzinfo else dt


def result_status(record):
    """保留进程原始状态，展示时区分相同停止指令背后的原因。"""
    status = runs.effective_status(record)
    cause = record.get("stop_reason")
    if status in ("stopped", "aborted") or (status == "failed" and record.get("task") == "external"):
        if cause == "timeout":
            return "timeout"
        if record.get("reason") == "forced_stop":
            return "aborted"
        if cause == "skipped" and status == "stopped":
            return "skipped"
    if status == "failed" and not record.get("reason") and _partial_steps(record):
        return "partial"
    return status


def _partial_steps(record):
    # 旧记录没有收尾标记，仍按成功和失败步骤共存判断，明确的异常截图除外。
    finished = record.get("steps_finished")
    if finished is None:
        finished = not any(isinstance(frame, dict) and frame.get("kind") in ("exception", "recovery")
                           for frame in record.get("frames") or ())
    items = record.get("steps")
    if finished is not True or not isinstance(items, list):
        return False
    states = {item.get("status") for item in items if isinstance(item, dict)
              and isinstance(item.get("id"), str) and (item["id"] in STEP_NAMES or item["id"] in TASK_NAMES)
              and isinstance(item.get("status"), str)}
    return {"success", "failed"} <= states and not states.intersection(("interrupted", "running", "aborted"))


def step_status(status, run_status):
    if status == "pending" and run_status != "running":
        return "not_run"
    if status in ("running", "interrupted") and run_status in ("timeout", "skipped"):
        return run_status
    if status in ("running", "interrupted") and run_status in ("failed", "aborted"):
        return "aborted"
    if status == "running" and run_status != "running":
        return "interrupted"
    return status


def page_task_for(record):
    """兼容仅在启动参数里保存页面的旧记录。"""
    if record.get("task", "routine") != "routine":
        return None
    page = record.get("page_task")
    args = record.get("args")
    if not page and isinstance(args, list) and "--page-task" in args:
        index = args.index("--page-task") + 1
        if index < len(args):
            page = args[index]
    return page if isinstance(page, str) and page else None


def retry_step_for(info):
    """从实际步骤定位中止或失败项，已有单项重试不因准备步骤中断而更换目标。"""
    if info.task not in ("main", "routine"):
        return None
    if info.retry_step:
        return info.retry_step
    if info.status not in ("failed", "partial", "aborted", "timeout"):
        return None
    allowed = PAGE_RETRY_STEPS.get(info.page_task, ()) if info.page_task else STEPS
    key = next((s.id for s in info.steps if s.status in ("timeout", "aborted")), None)
    if key is None and info.status in ("failed", "partial"):
        key = next((s.id for s in info.steps if s.status == "failed" and s.id in allowed and s.id != "prepare"), None)
    return key if key in allowed and key != "prepare" else None


def _step_result(item, run_status):
    if not isinstance(item, dict) or not isinstance(item.get("id"), str):
        return None
    key = item["id"]
    name = STEP_NAMES.get(key) or TASK_NAMES.get(key)
    if name is None:
        return None
    status = item.get("status")
    if status not in ("success", "failed", "skipped", "interrupted", "running"):
        return None
    status = step_status(status, run_status)
    seconds = item.get("seconds")
    if not isinstance(seconds, (float, int)) or not isfinite(seconds) or seconds < 0:
        seconds = None
    try:
        ended = _local(item["ended_at"]) if item.get("ended_at") else None
    except (ValueError, TypeError, OverflowError):
        ended = None
    return StepResult(key, tr(name), status, seconds, ended)


def read_record(run_id, record):
    started = _local(record["started_at"])
    end = record.get("ended_at")
    ended = _local(end) if end else None
    task = record.get("task") or "workflow"
    if not isinstance(task, str):
        raise ValueError("运行记录任务编号无效")
    page = page_task_for(record)
    retry = record.get("retry_step")
    retry = retry if isinstance(retry, str) and retry in STEP_NAMES and retry != "prepare" else None
    display_name = record.get("display_name") or record.get("workflow")
    if isinstance(display_name, str) and display_name:
        name = display_name
    elif page:
        from module.task_catalog import BY_ID
        name = tr(BY_ID[page].name if page in BY_ID else TASK_NAMES.get(task, task))
    else:
        name = tr(STEP_NAMES[retry] if retry else TASK_NAMES.get(task, task))
    status = result_status(record)
    if status not in ("running", "success", "failed", "partial", "blocked", "stopped", "interrupted", "aborted", "timeout", "skipped"):
        raise ValueError("运行记录状态无效")
    items = record.get("steps")
    steps = tuple(step for item in items if (step := _step_result(item, status))) if isinstance(items, list) else ()
    trigger = record.get("trigger") or record.get("invoker") or "unknown"
    if not isinstance(trigger, str):
        trigger = "unknown"
    error = record.get("error")
    if status == "blocked" and not error:
        error = reason_text(record.get("reason"))
    elif status == "timeout":
        error = tr("运行超时，请查看日志或调整超时时间。")
    elif status == "aborted" and not error and not record.get("reason"):
        error = tr("运行进程已退出")
    elif status == "partial" and not error:
        error = tr("已完成 {done} 项，{failed} 项失败。").format(
            done=sum(s.status == "success" for s in steps), failed=sum(s.status == "failed" for s in steps))
    return RunInfo(run_id, task, name, started, ended,
                   max(0, (ended - started).total_seconds()) if ended else None,
                   trigger, status, steps, error if isinstance(error, str) else None, f"run:{run_id}",
                   retry, record.get("login_required") if record.get("login_required") in ("local", "cloud") else None,
                   page)


@dataclass(frozen=True)
class History:
    last: RunInfo | None = None
    full: RunInfo | None = None
    live: LiveRun | None = None
    unreadable: bool = False
    completed_steps: frozenset[str] = frozenset()


def completed_steps_today(info, now, hour):
    today = game_day(now, hour)
    finished = info.ended_at or now
    # 旧记录没有步骤完成时间。仅当整轮都在当前游戏日内时才能归属到今天。
    same_day = game_day(info.started_at, hour) == today == game_day(finished, hour)
    if not info.steps and same_day and info.status == "success" and info.task in STEP_NAMES:
        return {info.task}
    return {step.id for step in info.steps if step.status == "success"
            and (game_day(step.ended_at, hour) == today if step.ended_at else same_day)}


def record_uid(record, inherited):
    if "account" not in record:
        return inherited
    account = record.get("account")
    return account.get("uid") if isinstance(account, dict) else None


def read_history(now, config=None):
    if config is None:
        import sys
        config = getattr(sys.modules.get("module.config"), "cfg", None)
    uid = getattr(config, "bound_account", None)
    inherited = getattr(config, "account_inherited", None)
    hour = getattr(config, "refresh_hour", 4)
    last = full = live = None
    completed = set()
    unreadable = False
    holder = runs.read_active_run() or {}
    active_id = holder.get("run_id")
    ids = list(reversed(runs.list_run_ids()))
    if active_id in ids:
        ids.remove(active_id)
        ids.insert(0, active_id)
    for run_id in ids:
        try:
            record = runs.load_run(run_id)
            if not record:
                raise ValueError("记录缺失或损坏")
            rotation = record.get("rotation")
            if isinstance(rotation, dict):
                rows = rotation.get("accounts") or []
                index = rotation.get("index")
                if runs.effective_status(record) == "running" and type(index) is int and 0 <= index < len(rows):
                    from utils.pause import read_state
                    row = rows[index]
                    child = runs.load_run(row.get("run_id")) or {}
                    info = read_record(run_id, record)
                    control = record.get("control_file")
                    live = LiveRun(info.task, info.name, child.get("phase") or "prepare", child.get("current_step"),
                                   True, True, bool(control and read_state(control) == "paused"), run_id, info.started_at,
                                   index + 1, len(rows), row.get("name"))
                continue
            info = read_record(run_id, record)
            account = record_uid(record, inherited)
            if account == uid:
                completed.update(completed_steps_today(info, now, hour))
            if info.status == "running":
                if live is None:
                    from utils.pause import read_state
                    control = record.get("control_file")
                    supported = bool(control and (info.task in PAUSABLE_TASKS or info.task == "workflow"))
                    state = read_state(control) if supported else None
                    phase = record.get("phase")
                    step = record.get("current_step")
                    live = LiveRun(info.task, info.name, phase if isinstance(phase, str) else "execute",
                                   step if isinstance(step, str) else None,
                                   supported, supported, state == "paused", run_id, info.started_at,
                                   account_name=(record.get("account") or {}).get("name"))
                continue
            if isinstance(uid, str) and account != uid:
                continue
            # 运行锁允许部分任务并存；较早启动的长任务可能最后才结束。
            finished = info.ended_at or info.started_at
            if last is None or finished > (last.ended_at or last.started_at):
                last = info
            if (info.task == "main" and info.status == "success" and game_day(finished, hour) == game_day(now, hour)
                    and (full is None or finished > (full.ended_at or full.started_at))):
                full = info
        except (TypeError, ValueError, KeyError, OverflowError, OSError) as exc:
            unreadable = True
            logging.getLogger("March7thAssistant").warning("跳过无效的运行记录 %s：%s", run_id, exc)
    return History(last, full, live, unreadable and last is None, frozenset(completed))
