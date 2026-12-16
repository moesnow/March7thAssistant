"""仅回收助手生成的历史输出。保留运行索引，不能跟随记录中提供的任意文件路径。"""
import logging
from datetime import datetime
from pathlib import Path
import re

from utils import paths


LOG_BUDGET = 200 * 1024 ** 2
SCREENSHOT_NAME = r"(?:error_.*|adb-check-.*|unknowable_.*)\.png"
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


def kitchen_samples():
    """只枚举默认目录中已知的厨房日志和截图，不扫描用户指定的采样目录。"""
    root = Path(paths.logs_dir()) / "kitchen"
    if not root.is_dir() or linked(root):
        return

    yield from _files(root, r"flow\.log|(?:recipe-guide-\d+|recipe-tofu-(?:\d+|served)|shop-\d+-(?:prices|unconfirmed)"
                r"|stalled-page|unknown-page|interrupted-restart)\.jpg")
    for directory in root.iterdir():
        if not directory.is_dir() or linked(directory):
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


def _protected_files(root, records):
    from utils import runs

    protected = {root / f"{datetime.now():%Y-%m-%d}.log"}
    latest_failure = False
    kitchen_active = False
    for file in sorted(records, reverse=True):
        record = runs.load_run(file.stem)
        if not record:
            protected.add(file.with_suffix(".log"))
            continue
        status = runs.effective_status(record)
        if status == runs.STATUS_RUNNING:
            kitchen_active |= record.get("task") == "kitchen"
        elif status == runs.STATUS_FAILED and not latest_failure:
            latest_failure = True
        else:
            continue
        protected.add(file.with_suffix(".log"))
        date = file.stem[:8]
        protected.add(root / f"{date[:4]}-{date[4:6]}-{date[6:]}.log")
        frames = record.get("frames") or []
        images = [frame.get("file") for frame in frames if isinstance(frame, dict)]
        for image in [record.get("screenshot"), *images]:
            if isinstance(image, str) and image:
                protected.add(Path(paths.error_screenshots_dir()) / Path(image).name)
    return protected, kitchen_active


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
        _files(Path(paths.error_screenshots_dir()), SCREENSHOT_NAME),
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
    protected, kitchen_active = _protected_files(root, records)
    for priority, modified, file, size in sorted(candidates):
        if total <= LOG_BUDGET:
            break
        if file in protected or (priority == 0 and kitchen_active):
            continue
        # 仅删除有对应记录的输出，启动中的任务可能尚未写入 JSON。
        if file.parent == run_dir and file.with_suffix(".json") not in records:
            continue
        try:
            if file.stat().st_mtime_ns != modified or file.is_symlink():
                continue
            file.unlink()
            total -= size
        except OSError:
            continue
