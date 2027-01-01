# coding:utf-8
"""运行记录：为每次任务运行分配编号，落盘完整输出与结构化结果，并提供运行锁。

面向脚本、计划任务与 AI Agent——它们看不到提权后新开的控制台窗口，只能通过文件了解运行情况。
所有文件位于程序目录下的 ``logs/runs/``：

- ``<run_id>.log``：本次运行的完整控制台输出（已去除颜色代码）
- ``<run_id>.json``：运行记录（任务、起止时间、状态、退出码、错误、错误截图等）
- ``<run_id>.control``：暂停 / 继续 / 停止指令文件，协议与图形界面共用（见 utils/pause.py）
- ``active.json``：运行锁，记录当前正在操控游戏的运行；持有进程退出即视为失效

本模块只依赖标准库、psutil 与 utils.pause 的文件协议，不导入配置与日志模块，
可以在未提权的命令行入口中安全使用（不会触发配置写入或日志初始化）。
"""
import json
import logging
import os
import re
import secrets
import sys
import tempfile
import time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import NamedTuple, Optional

from utils import paths, log_retention
from utils.pause import CONTROL_FILE_ENV, STATE_FILE_SUFFIX, _atomic_write_json, _read_json, pause_ctl, reset_files

# ---------- 退出码约定（--help、AGENTS.md 与 Agent Skill 同步说明）----------
EXIT_OK = 0
EXIT_FAILED = 1                 # 任务失败 / 发生异常
EXIT_USAGE = 2                  # 参数错误（argparse 默认）
EXIT_FIRST_RUN_REQUIRED = 3     # 需要先在图形界面完成首次使用确认
EXIT_BUSY = 4                   # 已有任务在运行，本次未执行
EXIT_ELEVATION_FAILED = 5       # 未获得管理员权限（UAC 被取消或无法启动）
EXIT_STOPPED = 6                # 任务被停止指令（--control <运行编号> stop）中止

# ---------- 运行状态 ----------
STATUS_RUNNING = "running"
STATUS_SUCCESS = "success"
STATUS_FAILED = "failed"
STATUS_BLOCKED = "blocked"          # 未执行：需要首次确认 / 已有任务在运行
STATUS_STOPPED = "stopped"          # 收到停止指令后结束
STATUS_INTERRUPTED = "interrupted"  # Ctrl+C
STATUS_ABORTED = "aborted"          # 仅在读取时推断：记录仍为运行中，但进程已不在（窗口被关闭或进程被结束）

REASON_FIRST_RUN_REQUIRED = "first_run_required"
REASON_BUSY = "busy"

# ---------- 运行锁结果（写入运行记录的 lock 字段）----------
LOCK_ACQUIRED = "acquired"
LOCK_FORCED = "forced"              # 已有任务在运行，按 --force 越过
LOCK_BUSY = "busy"                  # 已有任务在运行（持有进程确认存活），本次不执行
LOCK_UNAVAILABLE = "unavailable"    # 锁文件无法读写，无法判断是否已有任务在运行
INVOKER_DESKTOP_TWIN = "desktop_twin"

# 锁文件读写失败时的重试（Windows 上另一进程正在替换 / 删除同一文件等瞬时占用）
_LOCK_ATTEMPTS = 5
_LOCK_RETRY_DELAY = 0.1

RUN_SCHEMA = 1
# 保留最近多少次运行的记录与输出
KEEP_RUNS = 100
LOG_CHECK_INTERVAL = 15 * 60
AFTER_FINISH_CHOICES = ("None", "Exit", "Loop", "Shutdown", "Sleep", "Hibernate", "Restart", "Logoff", "TurnOffDisplay", "RunScript")

_RUN_ID_RE = re.compile(r"^\d{8}-\d{6}-[0-9a-f]{4}$")
# 控制台颜色等 ANSI 控制序列（日志控制台输出带颜色，写入运行日志时去掉）
_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


def runs_dir() -> str:
    """运行记录目录（相对程序目录；入口脚本启动时已切换到程序所在目录）。"""
    return os.path.abspath(paths.runs_dir())


def new_run_id() -> str:
    """生成运行编号：时间在前，字典序即时间序。"""
    return f"{datetime.now():%Y%m%d-%H%M%S}-{secrets.token_hex(2)}"


def is_valid_run_id(run_id) -> bool:
    return isinstance(run_id, str) and bool(_RUN_ID_RE.match(run_id))


def run_file(run_id: str, suffix: str) -> str:
    """运行编号对应的文件路径，suffix 如 ".log" / ".json" / ".control"。"""
    return os.path.join(runs_dir(), f"{run_id}{suffix}")


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


# ---------- 进程身份 ----------

def process_create_time(pid):
    try:
        import psutil
        return psutil.Process(pid).create_time()
    except Exception:
        return None


def is_process_alive(pid, create_time=None) -> bool:
    """进程是否仍在运行；给出 create_time 时同时校验，避免 PID 被复用后误判。"""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    try:
        import psutil
        if not psutil.pid_exists(pid):
            return False
        if create_time is None:
            return True
        try:
            actual = psutil.Process(pid).create_time()
        except psutil.AccessDenied:
            return True
        return abs(actual - float(create_time)) < 1.0
    except Exception:
        return False


# ---------- 运行记录读取 ----------

def load_run(run_id):
    """读取运行记录，不存在或损坏时返回 None。"""
    if not is_valid_run_id(run_id):
        return None
    data = _read_json(run_file(run_id, ".json"))
    return data if isinstance(data, dict) else None


def effective_status(record) -> str:
    """运行记录的实际状态：记录为运行中但进程已不在时返回 aborted。"""
    status = record.get("status")
    if status == STATUS_RUNNING and not is_process_alive(record.get("pid"), record.get("pid_create_time")):
        return STATUS_ABORTED
    return status


def rotation_rows(record):
    rotation = record.get("rotation") if record else None
    rows = rotation.get("accounts") if isinstance(rotation, dict) else None
    return [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []


def failed_rotation_child(parent_id, parent, read_record):
    """按父记录的执行顺序选择失败子任务，并校验反向关联。"""
    for row in reversed(rotation_rows(parent)):
        outcome = row.get("status")
        if outcome not in ("failed", "partial", "timeout", "running"):
            continue
        child_id = row.get("run_id")
        child = read_record(child_id) if is_valid_run_id(child_id) else None
        if not child or child.get("parent_run_id") != parent_id:
            continue
        if outcome == "running" and child.get("status") != STATUS_FAILED:
            continue
        return child_id, child
    return None


def latest_failure_group(newest_first, read_record):
    for run_id in newest_first:
        record = read_record(run_id)
        if not record or record.get("status") != STATUS_FAILED:
            continue
        parent_id = record.get("parent_run_id")
        parent = read_record(parent_id) if is_valid_run_id(parent_id) else None
        row = next((row for row in rotation_rows(parent) if row.get("run_id") == run_id), None)
        if row is None:
            parent_id, parent = run_id, record
        elif row.get("status") in ("stopped", "skipped", "success"):
            continue
        # 编号的随机后缀无法区分同一秒启动的轮换任务，按父记录中的执行顺序选择。
        child_id, child = failed_rotation_child(parent_id, parent, read_record) or (run_id, record)
        return {parent_id: parent, child_id: child}
    return {}


def record_stop_reason(run_id, cause):
    """仅在子进程退出后补记停止来源。不能覆盖已完成、启动受阻或独立失败的结果。"""
    record = load_run(run_id)
    if not record or record.get("run_id") != run_id or effective_status(record) not in (STATUS_STOPPED, STATUS_ABORTED):
        return
    record["stop_reason"] = cause
    try:
        _atomic_write_json(run_file(run_id, ".json"), record)
    except (OSError, ValueError) as exc:
        logging.getLogger("March7thAssistant").warning("运行 %s 的停止原因未能写入：%s", run_id, exc)


def list_run_ids() -> list:
    """全部运行编号，按时间升序。"""
    try:
        names = os.listdir(runs_dir())
    except OSError:
        return []
    return sorted(name[:-5] for name in names if name.endswith(".json") and is_valid_run_id(name[:-5]))


def recent_runs(limit: int = 5) -> list:
    """最近的运行记录（新的在前），附带实际状态 effective_status。"""
    records = []
    for run_id in reversed(list_run_ids()):
        record = load_run(run_id)
        if record is None:
            continue
        record["effective_status"] = effective_status(record)
        records.append(record)
        if len(records) >= limit:
            break
    return records


def cleanup_old_runs(keep: int = KEEP_RUNS):
    """以最近的记录作保留线，父子记录作为一组一起回收。"""
    if paths.readonly_role() or log_retention.linked(Path(paths.logs_dir())) or log_retention.linked(Path(runs_dir())):
        return
    ids = list_run_ids()
    if len(ids) <= keep:
        return
    retained = set(ids[-keep:]) if keep else set()
    groups = {}
    history = {}
    last_failed_loop = None
    last_failed_kitchen = None
    for run_id in ids:
        record = load_run(run_id) or {}
        if record.get("run_id", run_id) == run_id:
            history[run_id] = record
        parent = record.get("parent_run_id")
        group = parent if is_valid_run_id(parent) else run_id
        groups.setdefault(group, set()).add(run_id)
        if record.get("status") == STATUS_FAILED and record.get("task") == "kitchen":
            last_failed_kitchen = run_id
        if record.get("last_failed_round"):
            last_failed_loop = run_id
        if record and effective_status(record) == STATUS_RUNNING:
            retained.add(run_id)
        rotation = record.get("rotation") or {}
        if isinstance(rotation, dict):
            for row in rotation.get("accounts") or []:
                child = row.get("run_id") if isinstance(row, dict) else None
                if is_valid_run_id(child):
                    groups[group].add(child)
    if keep:
        retained.update(latest_failure_group(reversed(history), history.get))
        retained.update(rid for rid in (last_failed_loop, last_failed_kitchen) if rid)
    for group, members in groups.items():
        if members & retained or group in retained:
            retained.update(members)
    for run_id in ids:
        if run_id in retained:
            continue
        for suffix in (".json", ".log", ".control", ".control" + STATE_FILE_SUFFIX, ".control.skip",
                       ".after-finish", ".cancel", ".notices"):
            try:
                os.remove(run_file(run_id, suffix))
            except OSError:
                pass


_screenshots_cleaned = False


def cleanup_old_screenshots():
    """每进程清理一次，只删除小助手生成且超过 14 天的诊断图和超过 7 天的厨房采样。"""
    global _screenshots_cleaned
    root = Path(paths.logs_dir())
    if _screenshots_cleaned or paths.readonly_role() or log_retention.linked(root):
        return
    _screenshots_cleaned = True
    now = time.time()

    def expired(files, days):
        cutoff = int((now - days * 86400) * 10**9)
        try:
            for file in files:
                try:
                    modified = file.stat().st_mtime_ns
                    if modified < cutoff:
                        yield file, modified
                except OSError:
                    continue
        except OSError:
            return

    kitchen = list(expired(log_retention.kitchen_samples(), 7))
    screenshots = list(expired(log_retention.screenshots(), 14))
    if kitchen or screenshots:
        protected = log_retention.protected_files(root, kitchen_files=kitchen)
        for file, modified in (*kitchen, *screenshots):
            try:
                if file not in protected and file.stat().st_mtime_ns == modified:
                    file.unlink()
            except OSError:
                continue


# ---------- 运行锁 ----------

def _lock_path() -> str:
    return os.path.join(runs_dir(), "active.json")


class RunLockUnavailable(Exception):
    """运行锁文件无法读写（瞬时占用已重试），因此无法判断是否已有任务在运行。"""


def _create_exclusive(path: str, data: dict) -> bool:
    """仅在文件不存在时创建（内容先写临时文件，再以不覆盖的方式放到目标位置，读者不会读到半截）。"""
    directory = os.path.dirname(path)
    os.makedirs(directory, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(prefix=".lock_", suffix=".tmp", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        try:
            if sys.platform == "win32":
                os.rename(tmp_path, path)  # Windows 下目标已存在时失败，不会覆盖
            else:
                _link_or_create(tmp_path, path, data)
            return True
        except FileExistsError:
            return False
    finally:
        try:
            os.remove(tmp_path)
        except OSError:
            pass


def _link_or_create(tmp_path: str, path: str, data: dict):
    """POSIX：rename 会覆盖已有文件，改用硬链接；文件系统不支持硬链接（部分网络盘、Docker 挂载目录）时改用 O_EXCL 独占创建。"""
    try:
        os.link(tmp_path, path)
    except FileExistsError:
        raise
    except OSError:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
        with os.fdopen(fd, "wb") as f:
            f.write(json.dumps(data, ensure_ascii=False).encode("utf-8"))


def read_active_run(lock_path=None):
    """当前持有运行锁且进程仍在的运行（锁信息字典），没有则返回 None。"""
    holder = _read_json(lock_path or _lock_path())
    if isinstance(holder, dict) and is_process_alive(holder.get("pid"), holder.get("pid_create_time")):
        return holder
    return None


def live_run_in(directory):
    """Also find forced/idle runs which do not currently own active.json."""
    if read_active_run(directory / "active.json"):
        return True
    for file in directory.glob("*.json"):
        if is_valid_run_id(file.stem):
            record = _read_json(file)
            if isinstance(record, dict) and effective_status(record) == STATUS_RUNNING:
                return True
    return False


def acquire_run_lock(info: dict, force: bool = False):
    """尝试取得运行锁。

    只有持有进程确认仍在运行才算「被占用」；读写锁文件出错（含陈旧锁删不掉）不会被当成被占用。

    :param info: 写入锁文件的信息，至少包含 run_id / pid / pid_create_time。
    :param force: 已有运行持有锁时仍然取得（覆盖锁文件）。
    :return: (是否取得, 持有者信息)：取得时为 None 或被 --force 越过的运行；未取得时为仍在运行的持有者。
    :raises RunLockUnavailable: 锁文件持续无法读写（瞬时占用会先重试）。
    """
    path = _lock_path()
    last_error = None
    for _ in range(_LOCK_ATTEMPTS):
        try:
            if _create_exclusive(path, info):
                return True, None
            holder = _read_json(path)
            alive = isinstance(holder, dict) and is_process_alive(holder.get("pid"), holder.get("pid_create_time"))
            if alive and holder.get("run_id") == info.get("run_id"):
                return True, None
            if alive:
                if not force or holder.get("rotation") or INVOKER_DESKTOP_TWIN in (info.get("invoker"), holder.get("invoker")):
                    return False, holder
                _atomic_write_json(path, info)
                return True, holder
            # 陈旧锁（持有进程已退出）：确认仍是同一份陈旧内容后再移除，避免误删别人刚取得的锁
            if _read_json(path) == holder:
                os.remove(path)
        except FileNotFoundError:
            # 锁恰好被释放：立即重试
            continue
        except OSError as e:
            last_error = e
            time.sleep(_LOCK_RETRY_DELAY)
    holder = _read_json(path)
    if isinstance(holder, dict) and is_process_alive(holder.get("pid"), holder.get("pid_create_time")):
        return False, holder
    detail = last_error or "多次尝试仍未能写入"
    if isinstance(last_error, PermissionError) and getattr(last_error, "winerror", None) not in (32, 33):
        detail = f"请检查目录写入权限或进程完整性级别（{last_error}）"
    raise RunLockUnavailable(f"{path}：{detail}") from last_error


def release_run_lock(run_id: str):
    """释放运行锁（只释放自己持有的）。"""
    path = _lock_path()
    # Windows 上并发读取可能短暂阻止删除。重试前重新确认持有者。
    for attempt in range(1, _LOCK_ATTEMPTS + 1):
        holder = _read_json(path)
        if not isinstance(holder, dict) or holder.get("run_id") != run_id:
            return
        try:
            os.remove(path)
            return
        except PermissionError:
            if attempt < _LOCK_ATTEMPTS:
                time.sleep(_LOCK_RETRY_DELAY)
        except OSError:
            return


# ---------- 输出捕获 ----------

class _TeeStream:
    """把写入原样转发给原输出流，同时（去掉颜色代码后）追加到运行日志。"""

    def __init__(self, stream, sink):
        self._stream = stream
        self._sink = sink

    def write(self, text):
        written = len(text)
        if self._stream is not None:
            try:
                written = self._stream.write(text)
            except UnicodeEncodeError:
                # 控制台编码放不下（英文 Windows 的 cp1252、任意非 UTF-8 代码页）：
                # 这一行只能在控制台侧丢掉，但绝不能连累下面的日志——捕获输出本就是来留底的
                written = len(text)
        try:
            self._sink.write(_ANSI_RE.sub("", text))
            if "\n" in text:
                self._sink.flush()
        except Exception:
            pass
        return written

    def flush(self):
        if self._stream is not None:
            self._stream.flush()
        try:
            self._sink.flush()
        except Exception:
            pass

    def isatty(self):
        return bool(self._stream is not None and self._stream.isatty())

    def __getattr__(self, name):
        return getattr(self._stream, name)


def capture_output(log_path: str):
    """把 sys.stdout / sys.stderr 同时写入 log_path。

    必须在导入日志模块之前调用：日志的控制台处理器在创建时就绑定了当时的 sys.stderr。
    """
    os.makedirs(os.path.dirname(log_path), exist_ok=True)
    # newline=""：按原样写入换行符，跟随输出时再由调用方终端按平台换行
    sink = open(log_path, "a", encoding="utf-8", errors="replace", newline="")
    sys.stdout = _TeeStream(sys.stdout, sink)
    sys.stderr = _TeeStream(sys.stderr, sink)
    return sink


# ---------- 运行会话 ----------

def _status_for_exit_code(exit_code: int):
    if exit_code == EXIT_OK:
        return STATUS_SUCCESS, None
    if exit_code == EXIT_FIRST_RUN_REQUIRED:
        return STATUS_BLOCKED, REASON_FIRST_RUN_REQUIRED
    if exit_code == EXIT_BUSY:
        return STATUS_BLOCKED, REASON_BUSY
    if exit_code == EXIT_STOPPED:
        return STATUS_STOPPED, None
    return STATUS_FAILED, None


def exit_code_of(exc: SystemExit) -> int:
    """SystemExit 对应的进程退出码（与解释器的处理一致）。"""
    code = exc.code
    if code is None:
        return EXIT_OK
    if isinstance(code, int):
        return code
    return EXIT_FAILED


_current_session = None
_failure_screenshot_count = 0


def publish_progress(**fields):
    """进度记录只供旁观界面使用，写入失败不改变自动化结果。"""
    if _current_session is not None:
        try:
            if "current_step" in fields and fields["current_step"] != _current_session.record.get("current_step"):
                fields.setdefault("detail", None)
            _current_session.update_record(**fields)
        except Exception:
            logging.getLogger("March7thAssistant").warning("本次运行进度未能保存", exc_info=True)


def failure_screenshot_marker():
    """步骤开始前记下截图，避免重复取帧；成功重试撤回图片后标记也随之恢复。"""
    if _current_session:
        return _current_session, _current_session.record.get("screenshot")
    return None, _failure_screenshot_count


def register_failure_screenshot(path, *, error=None, kind="task"):
    """截图保存成功后立即绑定所在运行和步骤，兼顾返回 False 而不抛异常的任务。"""
    if not path:
        return
    global _failure_screenshot_count
    _failure_screenshot_count += 1
    if _current_session:
        session = _current_session
        frames = list(session.record.get("frames", ()))
        step = session.record.get("current_step")
        frame = next((frame for frame in frames if frame["file"] == path), None)
        if frame is None:
            frame = {"file": path, "step": step, "time": _now_iso(),
                     "error": str(error if error is not None else session.last_error or "")[:300], "kind": kind}
            frames.append(frame)
        else:
            # 恢复异常沿用任务刚保存的同一张图，补充原因，不重复占用名额。
            step = frame["step"]
            frames[frames.index(frame)] = dict(frame, kind=kind,
                                               error=str(error if error is not None else frame["error"])[:300])
        if len(frames) > 3:
            frames = [frames[0], *frames[-2:]]
        publish_progress(screenshot=path, screenshot_step=step, frames=frames)


def note_run_error(error):
    """显式保存运行失败原因，优先于收尾时从日志提取的错误。"""
    if _current_session is not None:
        _current_session.note(error=error)


DETAIL_TEXT = {"instance": "{name} 第 {index} / {total} 次", "challenge": "第 {level} 层"}


def publish_detail(msgid, **args):
    publish_progress(detail={"msgid": msgid, "args": args})


def publish_full_plan(config, *, touch, backend, task="main"):
    if _current_session is None or _current_session._finished:
        return
    from module.overview.plan import planned_steps
    publish_progress(plan=planned_steps(config, task, touch=touch, backend=backend))


def set_after_finish(run_id, action):
    record = load_run(run_id)
    if action not in AFTER_FINISH_CHOICES or not record or effective_status(record) != STATUS_RUNNING:
        raise ValueError("运行已结束或完成后操作无效")
    target = record.get("parent_run_id") or run_id
    if not is_valid_run_id(target):
        raise ValueError("运行编号无效")
    _atomic_write_json(run_file(target, ".after-finish"), {"action": action})


def session_after_finish(action, *, invoker=None):
    """分身只允许退出本会话的游戏，主桌面的配置原值留在共享文件中。"""
    if (os.environ.get("MARCH7TH_DESKTOP_TWIN") or invoker == INVOKER_DESKTOP_TWIN) and action != "Exit":
        return "None"
    return action


def effective_after_finish(default, run_id=None):
    if run_id is None and _current_session:
        if _current_session.record.get("parent_run_id"):
            return "None"
        run_id = _current_session.run_id
    if is_valid_run_id(run_id):
        data = _read_json(run_file(run_id, ".after-finish")) or {}
        if data.get("action") in AFTER_FINISH_CHOICES:
            default = data["action"]
    return session_after_finish(default)


def observe_step(key, action, skipped=None):
    session = _current_session
    if session is None:
        return action

    def observed():
        started = time.monotonic()
        previous_image = session.record.get("screenshot"), session.record.get("screenshot_step")
        previous_frames = list(session.record.get("frames", ()))
        screenshot_marker = failure_screenshot_marker()
        previous_error = session.last_error
        error = None
        failure_image = None
        item = {"id": key, "status": "running"}
        items = list(session.record.get("steps", ()))
        items.append(item)
        publish_progress(phase="execute", current_step=key, steps=items)
        state = "interrupted"
        try:
            skip = False
            if skipped is not None:
                try:
                    skip = skipped()
                except Exception:
                    logging.getLogger("March7thAssistant").debug("无法判断步骤跳过原因", exc_info=True)
            result = action()
            state = "failed" if result is False else "skipped" if skip else "success"
            if state == "failed":
                error = session.last_error if session.last_error != previous_error else f"{key}未完成"
            return result
        except Exception as exc:
            state = "failed"
            error = str(exc)
            failure_image = getattr(exc, "screenshot", None)
            if failure_image:
                register_failure_screenshot(failure_image, error=error, kind="recovery")
            raise
        finally:
            item.update(status=state, seconds=round(time.monotonic() - started, 2), ended_at=_now_iso())
            if state == "failed" and not failure_image:
                from utils.screenshot_util import save_error_screenshot
                save_error_screenshot(logging.getLogger("March7thAssistant"), error=error,
                                      kind="step", since=screenshot_marker)
            elif state in ("success", "skipped"):
                # 步骤内部重试成功后，不要把已恢复的画面归给后续失败。
                session.record["screenshot"], session.record["screenshot_step"] = previous_image
                session.record["frames"] = previous_frames
            publish_progress(current_step=None, steps=items)

    return observed


class LockResult(NamedTuple):
    """RunSession.acquire_lock 的结果。"""
    status: str                     # LOCK_ACQUIRED / LOCK_FORCED / LOCK_BUSY / LOCK_UNAVAILABLE
    holder: Optional[dict] = None   # busy：仍在运行的持有者；forced：被越过的运行
    error: Optional[str] = None     # unavailable：锁文件无法读写的原因


class RunSession:
    """一次任务运行：负责运行记录的创建与收尾、运行锁的取得与释放。"""

    def __init__(self, record: dict):
        self.record = record
        self.run_id = record["run_id"]
        self._pending = {}
        self._finished = False
        self._next_log_cleanup = time.monotonic() + LOG_CHECK_INTERVAL
        self._record_write_failed = False
        self.lock_held = False
        self.account_prepared = False
        self.print_json = False
        # 最后一条错误日志：任务失败但调用方没有显式登记错误时，写入运行记录的 error
        self.last_error = None

    @classmethod
    def begin(cls, *, run_id=None, task=None, workflow=None, workflow_step_path=None,
              argv=None, invoker="cli", version=None, capture=True, retry_step=None, trigger=None):
        """开始一次运行：分配编号、捕获输出、准备控制文件并写入初始记录。"""
        if not is_valid_run_id(run_id):
            run_id = new_run_id()
        # 运行记录只是附加信息：目录不可写等问题不能影响任务本身运行
        try:
            os.makedirs(runs_dir(), exist_ok=True)
            cleanup_old_runs()
            cleanup_old_screenshots()
            log_retention.enforce_budget()
        except Exception:
            pass
        log_path = run_file(run_id, ".log")
        if capture:
            try:
                capture_output(log_path)
            except OSError:
                pass
        # 图形界面会注入自己的控制文件；独立运行时为本次运行分配一个，使命令行也能暂停 / 继续 / 停止
        control_path = os.environ.get(CONTROL_FILE_ENV)
        if not control_path:
            control_path = run_file(run_id, ".control")
            reset_files(control_path)
            os.environ[CONTROL_FILE_ENV] = control_path
        pid = os.getpid()
        record = {
            "schema": RUN_SCHEMA,
            "run_id": run_id,
            "status": STATUS_RUNNING,
            "task": task,
            "workflow": workflow,
            "workflow_step_path": workflow_step_path,
            "account": None,
            "plan": [],
            "detail": None,
            "args": list(argv or []),
            "invoker": invoker,
            "version": version,
            "pid": pid,
            "pid_create_time": process_create_time(pid),
            "started_at": _now_iso(),
            "ended_at": None,
            "exit_code": None,
            "reason": None,
            "error": None,
            "screenshot": None,
            "frames": [],
            "lock": None,
            "lock_error": None,
            "log_file": log_path,
            "control_file": os.path.abspath(control_path),
        }
        if trigger:
            record["trigger"] = trigger
        if retry_step:
            record["retry_step"] = retry_step
        record["phase"] = "prepare"
        session = cls(record)
        # Publish under the restore lock so a new task and an import cannot pass each other's idle check.
        from utils.data_files import data_lock
        try:
            with data_lock(paths.layout().storage):
                if os.getenv(paths.RECOVERY_ENV) or (paths.layout().storage / "backup" / paths.RESTORE_RECORD).is_file():
                    from utils.data_migration import recovery_instruction
                    raise TimeoutError(recovery_instruction())
                session._save()
        except TimeoutError as exc:
            message = str(exc).rstrip("。") + "。本次任务未启动。"
            print(message, file=sys.stderr)
            session.note(status=STATUS_BLOCKED, reason="data_busy", error=message)
            session.finish(EXIT_BUSY)
            raise SystemExit(EXIT_BUSY) from None
        except OSError:
            # Existing behavior for installations with read-only/unavailable run history.
            session._save()
        global _current_session
        _current_session = session
        return session

    def _save(self):
        try:
            _atomic_write_json(run_file(self.run_id, ".json"), self.record)
            self._record_write_failed = False
        except Exception:
            if not self._record_write_failed:
                logging.getLogger("March7thAssistant").warning("本次运行记录未能写入，任务继续", exc_info=True)
                self._record_write_failed = True

    def update_record(self, **fields):
        """登记本次运行的元数据，供其他进程立即读取。"""
        if not self._finished:
            self.record.update(fields)
            self._save()
            if time.monotonic() >= self._next_log_cleanup:
                self._next_log_cleanup = time.monotonic() + LOG_CHECK_INTERVAL
                log_retention.enforce_budget()

    def note(self, **fields):
        """登记收尾时要写入的字段（status / error / reason / screenshot / steps_finished）。"""
        self._pending.update({key: value for key, value in fields.items() if value is not None})

    def error_log_handler(self) -> logging.Handler:
        """日志处理器：记下最后一条错误日志（挂到项目日志器上）。"""
        session = self

        class _LastErrorHandler(logging.Handler):
            def emit(self, record):
                try:
                    session.last_error = _ANSI_RE.sub("", record.getMessage())
                except Exception:
                    pass

        return _LastErrorHandler(level=logging.ERROR)

    def lock_info(self) -> dict:
        return {
            "run_id": self.run_id,
            "pid": self.record["pid"],
            "pid_create_time": self.record["pid_create_time"],
            "task": self.record["task"],
            "workflow": self.record["workflow"],
            "invoker": self.record["invoker"],
            "started_at": self.record["started_at"],
            **({"rotation": True} if self.record.get("rotation") else {}),
        }

    def acquire_lock(self, force: bool = False) -> "LockResult":
        """取得运行锁，结果同时写入运行记录的 lock / lock_error。

        锁被占用与锁不可用分开处理：前者由调用方拒绝运行；后者无法判断是否已有任务在运行，
        由调用方决定如何处理（main.py 照常运行并给出警告，与引入运行锁之前的行为一致）。
        """
        try:
            acquired, holder = acquire_run_lock(self.lock_info(), force=force)
        except (RunLockUnavailable, OSError) as e:
            result = LockResult(LOCK_UNAVAILABLE, error=str(e))
        else:
            if acquired:
                self.lock_held = True
                result = LockResult(LOCK_FORCED if holder else LOCK_ACQUIRED, holder)
            else:
                result = LockResult(LOCK_BUSY, holder)
        self.record["lock"] = result.status
        self.record["lock_error"] = result.error
        self._save()
        return result

    def release_lock(self):
        try:
            release_run_lock(self.run_id)
        except OSError:
            pass
        self.lock_held = False

    def finish(self, exit_code: int):
        """写入最终结果并释放运行锁（多次调用只生效一次）。"""
        if self._finished:
            return
        self._finished = True
        if self.record.get("task") == "external":
            # 外部程序的非零退出码没有助手的「未执行」「已停止」等特殊含义。
            status, reason = (STATUS_SUCCESS if exit_code == EXIT_OK else STATUS_FAILED), None
        else:
            status, reason = _status_for_exit_code(exit_code)
        status = self._pending.get("status", status)
        error = self._pending.get("error")
        if error is None and status != STATUS_SUCCESS:
            error = self.last_error
        screenshot = self._pending.get("screenshot")
        if status == STATUS_FAILED and not screenshot:
            screenshot = self.record.get("screenshot")
        if not screenshot or screenshot != self.record.get("screenshot"):
            self.record.pop("screenshot_step", None)
        if status == STATUS_FAILED and self.record.get("steps"):
            self.record["steps_finished"] = self._pending.get("steps_finished", False)
        self.record.update({
            "phase": "finish",
            "detail": None,
            "current_step": None,
            "status": status,
            "reason": self._pending.get("reason", reason),
            "error": error,
            "screenshot": screenshot,
            "exit_code": exit_code,
            "ended_at": _now_iso(),
        })
        self._save()
        self.release_lock()
        log_retention.enforce_budget()
        if self.print_json:
            try:
                print(json.dumps(self.record, ensure_ascii=True), flush=True)
            except Exception:
                pass


@contextmanager
def idle_without_run_lock(on_wait=None, on_unavailable=None, poll_seconds: float = 30):
    """长时间空闲等待（如循环模式等待下次运行）期间让出运行锁，结束后重新取得。

    重新取得时若锁被其他运行占用，则等待其结束（首次等待时调用 on_wait(持有者信息)）；
    锁不可用时与首次取得时一样照常继续（调用 on_unavailable(原因)）。
    当前进程没有运行会话或未持有锁时不做任何事。
    """
    session = _current_session
    if session is None or not session.lock_held:
        yield
        return
    session.release_lock()
    try:
        yield
    finally:
        notified = False
        while True:
            pause_ctl.check_stop()
            result = session.acquire_lock()
            if result.status == LOCK_UNAVAILABLE and on_unavailable is not None:
                try:
                    on_unavailable(result.error)
                except Exception:
                    pass
            if result.status != LOCK_BUSY:
                break
            if not notified and on_wait is not None:
                notified = True
                try:
                    on_wait(result.holder)
                except Exception:
                    pass
            time.sleep(min(1, poll_seconds) if pause_ctl.enabled else poll_seconds)


def describe_run(info) -> str:
    """一行中文描述某次运行（用于日志与命令行提示）。"""
    if not isinstance(info, dict):
        return "未知运行"
    target = f"流程「{info['workflow']}」" if info.get("workflow") else f"任务 {info.get('task') or 'main'}"
    return f"{target}（运行编号 {info.get('run_id')}，进程 {info.get('pid')}，开始于 {info.get('started_at')}）"
