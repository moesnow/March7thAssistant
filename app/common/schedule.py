from copy import deepcopy
from datetime import datetime, timedelta
import ctypes
import re
import shlex
import subprocess
import sys

from PySide6.QtCore import QDateTime, QTime

from module.overview.schedule import (find_scheduled_task, following_tasks, next_occurrence,
                                      schedule_time, task_trigger_mode, task_weekdays,
                                      schedule_weekday_labels, format_task_weekdays)


def parse_schedule_time(value) -> QTime | None:
    clock = schedule_time(value)
    return QTime(clock.hour, clock.minute, clock.second, clock.microsecond // 1000) if clock else None


def milliseconds_to_next_minute(now: QDateTime) -> int:
    current_time = now.time()
    return 60000 - current_time.second() * 1000 - current_time.msec()


def supports_polling(program, task_id):
    from module.accounts.runtime import ROTATABLE

    return program == 'self' and isinstance(task_id, str) and task_id in ROTATABLE


def poll_hours(task):
    hours = task.get('poll_hours')
    if not isinstance(hours, int) or isinstance(hours, bool) or not 1 <= hours <= 23:
        return 0
    if task_trigger_mode(task) == 'time' and supports_polling(task.get('program', 'self'), task.get('args') or 'main'):
        return hours
    return 0


def poll_window(task, now):
    """返回最近一次计划时间和检查点。启动或唤醒时只补最近一轮，不回放错过的检查点。"""
    hours = poll_hours(task)
    clock = schedule_time(task.get('time'))
    if not hours or not clock or not task.get('enabled', True):
        return None
    due = datetime.combine(now.date(), clock)
    if due > now:
        due -= timedelta(days=1)
    days = task_weekdays(task)
    if due.isoweekday() not in days or now.isoweekday() not in days:
        return None
    enabled_at = task.get('poll_from', 0)
    if not isinstance(enabled_at, (int, float)) or due.timestamp() < enabled_at:
        return None
    interval = timedelta(hours=hours)
    return due, due + ((now - due) // interval) * interval


def poll_already_ran(task_id, account, due, now, refresh_hour, rotation_uids=()):
    """同一账号范围内，从计划所属游戏日开始，手动或自动启动过同一任务就跳过。"""
    from module.overview.history import game_day, record_uid
    from utils import runs

    start = datetime.combine(game_day(due, refresh_hour), datetime.min.time()).replace(hour=refresh_hour)
    since, current = start.timestamp(), now.timestamp()
    # 编号按本地开始时间排序。多看一天，覆盖跨日结束的任务。
    earliest = (start - timedelta(days=1)).strftime('%Y%m%d')
    for run_id in reversed(runs.list_run_ids()):
        if run_id[:8] < earliest:
            break
        record = runs.load_run(run_id)
        if not record or record.get('task') != task_id or record.get('retry_step') or record.get('page_task'):
            continue
        rotation = record.get('rotation')
        if account == 'all':
            rows = rotation.get('accounts') if isinstance(rotation, dict) else None
            if not isinstance(rows, list) or not rows or not all(isinstance(a, dict) for a in rows):
                continue
            if {a.get('uid') for a in rows} != set(rotation_uids):
                continue
        elif rotation or record_uid(record, None) != account:
            continue
        # 启动即计入本轮，失败、停止、异常退出或重启小助手都不再自动重试。
        try:
            started = datetime.fromisoformat(record['started_at']).timestamp()
            if since <= started <= current:
                return True
            # 刷新前启动、刷新后成功的任务仍可覆盖新游戏日。
            if record.get('status') == runs.STATUS_SUCCESS:
                ended = datetime.fromisoformat(record['ended_at']).timestamp()
                if since <= ended <= current:
                    return True
        except (KeyError, TypeError, ValueError, OverflowError, OSError):
            continue
    return False


def scheduled_task_slot(task, now: QDateTime) -> int | None:
    """只匹配当前分钟内已经到达的计划点，不回看前一分钟。"""
    if now.date().dayOfWeek() not in task_weekdays(task):
        return None
    scheduled_time = parse_schedule_time(task.get('time', '00:00'))
    if scheduled_time is None:
        return None
    current_time = now.time()
    if (scheduled_time.hour(), scheduled_time.minute()) != (current_time.hour(), current_time.minute()):
        return None
    scheduled_at = QDateTime(now)
    scheduled_at.setTime(scheduled_time)
    if scheduled_at <= now:
        return scheduled_at.toSecsSinceEpoch()
    return None


def next_scheduled_datetime(task, now: QDateTime) -> QDateTime | None:
    def candidate(offset, clock):
        day = now.date().addDays(offset)
        at = QDateTime(now)
        at.setDate(day)
        at.setTime(QTime(clock.hour, clock.minute, clock.second, clock.microsecond // 1000))
        return day.dayOfWeek(), at if at.isValid() else None

    return next_occurrence(task, now, candidate)


def task_timeout_seconds(task) -> int:
    try:
        return int(task.get('timeout', 0) or 0)
    except (TypeError, ValueError, OverflowError):
        return 0


def scheduled_task_payload(task) -> dict:
    payload = {
        'program': task.get('program', 'self'),
        'args': task.get('args', ''),
        'timeout': task_timeout_seconds(task),
        'name': task.get('name', ''),
        'notify': bool(task.get('notify', False)),
        'post_action': task.get('post_action', 'None'),
        'id': task.get('id'),
        'trigger_mode': task_trigger_mode(task),
    }
    if str(payload['program']).strip().lower() == 'self':
        payload['account'] = task.get('account') or 'all'
    if str(payload['program']).strip().lower() == 'workflow':
        payload['workflow_name'] = task.get('workflow_name', '')
        if task.get('workflow_step_path') not in (None, ''):
            payload['workflow_step_path'] = task.get('workflow_step_path')
    return payload


def task_launch_block_reason(command_or_task, config, *, check_saved_config=False) -> str | None:
    """内置任务和流程共用 CLI 的支持范围，外部程序自行决定能否运行。"""
    from module.config.platform import InvalidGameConnection, get_control_backend, get_ui_profile, read_game_connection_config
    from module.localization import tr
    from utils.tasks import TASK_NAMES, UNSUPPORTED_TASK, task_is_supported

    if isinstance(command_or_task, dict):
        program = str(command_or_task.get('program', '')).strip().lower()
        if program == 'self':
            task_id = str(command_or_task.get('args', '') or '')
            name = command_or_task.get('name') or tr(TASK_NAMES.get(task_id, task_id))
        elif program == 'workflow':
            task_id = 'workflow'
            name = command_or_task.get('name') or command_or_task.get('workflow_name') or command_or_task.get('args')
        else:
            return None
    else:
        task_id = str(command_or_task)
        name = tr(TASK_NAMES.get(task_id, task_id))

    name = name or tr('未命名')
    try:
        if check_saved_config:
            config = read_game_connection_config(config)
        get_control_backend(config)
        get_ui_profile(config)
        if task_is_supported(task_id, config):
            return None
    except InvalidGameConnection as error:
        return f"{tr('未执行')}（{name}）：{error}"
    return f"{tr(UNSUPPORTED_TASK)}（{name}）"


def scheduled_task_chain(task, tasks) -> list:
    return [(deepcopy(candidate), scheduled_task_payload(candidate)) for candidate in following_tasks(task, tasks)]


def split_task_arguments(arguments: str, *, posix=False) -> list[str]:
    if not arguments:
        return []
    if posix or sys.platform != 'win32':
        return shlex.split(arguments)
    from ctypes import wintypes

    def normalize_quotes(match):
        return subprocess.list2cmdline([match.group(1)]) if match.group(1) is not None else match.group(0)

    arguments = re.sub(r'"(?:\\.|[^"\\])*"|\'([^\']*)\'', normalize_quotes, arguments)
    parse_command = ctypes.WinDLL('shell32', use_last_error=True).CommandLineToArgvW
    parse_command.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_int)]
    parse_command.restype = ctypes.POINTER(wintypes.LPWSTR)
    free_arguments = ctypes.WinDLL('kernel32', use_last_error=True).LocalFree
    free_arguments.argtypes = [wintypes.HLOCAL]
    free_arguments.restype = wintypes.HLOCAL
    argument_count = ctypes.c_int()
    argument_values = parse_command('scheduled-task ' + arguments, ctypes.byref(argument_count))
    if not argument_values:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return [argument_values[index] for index in range(1, argument_count.value)]
    finally:
        free_arguments(ctypes.cast(argument_values, wintypes.HLOCAL))
