"""仅回收助手生成的历史输出。保留运行索引，不能跟随记录中提供的任意文件路径。"""
import logging
from datetime import datetime, timedelta
from pathlib import Path
import re
import time

from utils import paths


LOG_BUDGET = 5 * 1024 ** 3
SCREENSHOT_NAME = (r"(?:error_\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2}(?:_\d{6})?"
                   r"|adb-check-\d{8}-\d{6}-\d{6}|unknowable_\d+)\.png")
ROOT_LOG_NAME = r"(?:\d{4}-\d{2}-\d{2}|(?:config_diag|crash|desktop-twin)(?:\.1)?)\.log"


def linked(directory):
    return directory.is_symlink() or directory.is_junction()


def _files(directory, pattern):
    if linked(directory):
        return
    try:
        for file in directory.iterdir():
            if re.fullmatch(pattern, file.name) and not file.is_symlink() and file.is_file():
                yield file
    except OSError:
        return


def root_logs():
    return _files(Path(paths.logs_dir()), ROOT_LOG_NAME)


def screenshots():
    return _files(Path(paths.error_screenshots_dir()), SCREENSHOT_NAME)


def kitchen_samples():
    """只枚举默认目录中已知的厨房日志和截图，不扫描用户指定的采样目录。"""
    root = Path(paths.logs_dir()) / "kitchen"
    if not root.is_dir() or linked(root):
        return

    yield from _files(root, r"flow\.log|(?:recipe-guide-\d+|recipe-tofu-(?:\d+|served)|shop-\d+-(?:prices|unconfirmed)"
                r"|stalled-page|unknown-page|interrupted-restart)\.jpg")
    try:
        directories = list(root.iterdir())
    except OSError:
        # 厨房目录不可读时，其他类别仍要继续清理。
        return
    for directory in directories:
        if not directory.is_dir():
            continue
        if re.fullmatch(r"shift-\d{2,}", directory.name):
            yield from _files(directory, r"progress\.log|opening-exit-prompt\.jpg|\d{3,}-(?:initial|success|failed|"
                             r"unconfirmed-result|exit-prompt|ice-cream-batch|unrecognized-combination|"
                             r"(?:served|stored|prepared|parfait|retry|stocked|stock|discard|discarded|"
                             r"skip|service|recovered)-.+)\.jpg")
        elif re.fullmatch(r"story-\d{2,}", directory.name):
            yield from _files(directory, r"story\.log|(?:after-story|stalled-story|unknown-after-story)\.jpg")
        elif directory.name in ("entry", "theme-entry"):
            yield from _files(directory, r"entry\.log|(?:entry-(?:\d+|stalled|timeout|unrecognized)|prince-marker-(?:behind|missing)"
                             r"|prince-approach-stalled|theme-walk-stalled|unverified-unlock|event-list-not-found)\.jpg")


def protected_files(root, records=None, *, kitchen_files=()):
    from utils import runs

    today = datetime.now().date()
    # 跨午夜尚未完成的写入仍可能落在昨天的文件里。
    protected = {root / f"{day}.log" for day in (today, today - timedelta(days=1))}
    if records is None:
        records = _files(Path(paths.runs_dir()), r"\d{8}-\d{6}-[0-9a-f]{4}\.json")
    history = {}
    for file in sorted(records, reverse=True):
        record = runs.load_run(file.stem)
        if not record or record.get("run_id", file.stem) != file.stem:
            protected.add(file.with_suffix(".log"))
        else:
            history[file.stem] = record

    failures = set(runs.latest_failure_group(history, history.get))
    for run_id, record in history.items():
        if runs.effective_status(record) != runs.STATUS_RUNNING:
            continue
        # 轮换仍在进行时，超时或崩溃的子任务可能没有 failed 记录，等父任务收尾后再按最近失败判断。
        for row in runs.rotation_rows(record):
            child_id = row.get("run_id")
            if (row.get("status") in ("failed", "partial", "timeout", "running") and runs.is_valid_run_id(child_id)
                    and history.get(child_id, {}).get("parent_run_id") == run_id):
                failures.add(child_id)
    latest_round = False
    kitchen_active = False
    failed_kitchen = None
    screenshot_dir = Path(paths.error_screenshots_dir())
    for run_id, record in history.items():
        last_round = record.get("last_failed_round")
        keep_round = not latest_round and isinstance(last_round, dict) and bool(last_round)
        status = runs.effective_status(record)
        kitchen = record.get("task") == "kitchen"
        kitchen_active |= kitchen and status == runs.STATUS_RUNNING
        keep_kitchen = failed_kitchen is None and kitchen and status == runs.STATUS_FAILED
        if keep_kitchen:
            failed_kitchen = record
        if not (status == runs.STATUS_RUNNING or run_id in failures or keep_round or keep_kitchen):
            continue
        protected.add(Path(runs.run_file(run_id, ".log")))
        date = run_id[:8]
        protected.add(root / f"{date[:4]}-{date[4:6]}-{date[6:]}.log")
        ended_at = record.get("ended_at")
        if isinstance(ended_at, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", ended_at[:10]):
            protected.add(root / f"{ended_at[:10]}.log")
        if keep_round:
            latest_round = True
        for scene in (record, last_round) if keep_round else (record,):
            frames = scene.get("frames")
            images = [frame.get("file") for frame in frames if isinstance(frame, dict)] if isinstance(frames, list) else []
            for image in [scene.get("screenshot"), *images]:
                if isinstance(image, str) and image:
                    protected.add(screenshot_dir / Path(image).name)
    if kitchen_active:
        protected.update(file for file, _ in kitchen_files)
    elif failed_kitchen and kitchen_files:
        # 厨房采样使用固定文件名。按修改时间关联最近失败运行生成的文件。
        try:
            start, end = (datetime.fromisoformat(failed_kitchen[key]).timestamp()
                          for key in ("started_at", "ended_at"))
        except (KeyError, TypeError, ValueError, OSError, OverflowError):
            pass
        else:
            # 运行记录只有秒精度，包含结束时间所在的整秒。
            protected.update(file for file, modified in kitchen_files
                             if start * 10**9 <= modified < (end + 1) * 10**9)
    return protected


def enforce_budget():
    """按类别、修改时间回收。活跃文件和最近一次失败现场可暂时超过预算。"""
    try:
        root = Path(paths.logs_dir())
        if paths.readonly_role() or linked(root) or not root.is_dir():
            return
        _trim(root)
    except Exception:
        # 存储故障或损坏的运行记录不能阻止任务启动、退出或释放运行锁。
        logging.getLogger(__name__).debug("日志容量检查失败", exc_info=True)


def _trim(root):
    run_dir = Path(paths.runs_dir())
    records = set()
    candidates = []
    total = 0
    sources = (
        kitchen_samples(),
        root_logs(),
        _files(run_dir, r"\d{8}-\d{6}-[0-9a-f]{4}\.(?:log|json)"),
        screenshots(),
    )
    for priority, files in enumerate(sources):
        for file in files:
            try:
                stat = file.stat()
            except OSError:
                continue
            total += stat.st_size
            if file.suffix == ".json":
                records.add(file)
            elif file.parent == root and not (file.name[0].isdigit() or file.name.endswith(".1.log")):
                continue  # 正在追加的配置、崩溃和分身日志由各自写入器轮转。
            elif stat.st_size:
                candidates.append((priority, stat.st_mtime_ns, file, stat.st_size))

    if total <= LOG_BUDGET:
        return
    kitchen = [(file, modified) for priority, modified, file, _ in candidates if priority == 0]
    protected = protected_files(root, records, kitchen_files=kitchen)
    orphan_cutoff = time.time_ns() - 86400 * 10**9
    for priority, modified, file, size in sorted(candidates):
        if total <= LOG_BUDGET:
            break
        if file in protected:
            continue
        # 新任务可能尚未写入 JSON，旧版残留的孤立输出至少保留一天。
        if file.parent == run_dir and file.with_suffix(".json") not in records and modified >= orphan_cutoff:
            continue
        try:
            if file.stat().st_mtime_ns != modified or file.is_symlink():
                continue
            file.unlink()
            total -= size
        except OSError:
            continue
