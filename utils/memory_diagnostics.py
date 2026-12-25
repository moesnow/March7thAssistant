"""仅在内存告警或分配失败时按需采集本机资源，不记录进程列表和文件路径。"""
import os
import sys
import threading
import time


class _Reports:
    """OCR 和界面匹配会在工作线程里报告，限频和近期失败需要跨线程共享。一个进程同时只运行一个任务。"""

    def __init__(self):
        self.lock = threading.Lock()
        self.last_warning = None
        self.last_failure = None
        self.recent_failure = None


_reports = _Reports()
_INTERVAL = 60
_EXIT_WINDOW = 30


def _windows_commit():
    """GetPerformanceInfo 的提交量和上限以页为单位，不能用分页文件用量替代。"""
    import ctypes
    from ctypes import c_size_t, wintypes

    class PerformanceInfo(ctypes.Structure):
        _fields_ = [
            ("cb", wintypes.DWORD),
            ("CommitTotal", c_size_t), ("CommitLimit", c_size_t), ("CommitPeak", c_size_t),
            ("PhysicalTotal", c_size_t), ("PhysicalAvailable", c_size_t),
            ("SystemCache", c_size_t), ("KernelTotal", c_size_t),
            ("KernelPaged", c_size_t), ("KernelNonpaged", c_size_t), ("PageSize", c_size_t),
            ("HandleCount", wintypes.DWORD), ("ProcessCount", wintypes.DWORD),
            ("ThreadCount", wintypes.DWORD),
        ]

    info = PerformanceInfo()
    if not ctypes.windll.psapi.GetPerformanceInfo(ctypes.byref(info), ctypes.sizeof(info)):
        raise ctypes.WinError()
    return info.CommitTotal * info.PageSize, info.CommitLimit * info.PageSize


def _game_rss():
    import psutil
    from module.config import cfg
    from module.config.platform import get_control_backend
    from module.automation.windows_input import WindowsInputApi

    if get_control_backend(cfg) != "local":
        return "非本地游戏"
    window = WindowsInputApi().resolve(cfg.game_title_name, cfg.game_process_name)
    return _gib(psutil.Process(window.pid).memory_info().rss)


def _gib(value):
    return f"{value / 1024**3:.2f} GiB"


def _pair(used, total):
    return f"{used / 1024**3:.2f}/{_gib(total)}"


def ocr_memory_usage():
    """用于引擎切换前后对照，采集失败不影响识别。"""
    try:
        import psutil
        return (f"助手 RSS {_gib(psutil.Process().memory_info().rss)}，"
                f"系统可用 {_gib(psutil.virtual_memory().available)}")
    except Exception:
        return "不可用"


def _snapshot():
    import psutil

    def physical():
        memory = psutil.virtual_memory()
        return _pair(memory.available, memory.total)

    fields = [
        ("物理内存(可用/总量)", physical),
        ("助手当前进程 RSS", lambda: _gib(psutil.Process().memory_info().rss)),
    ]
    if sys.platform == "win32":
        fields.extend([
            ("系统提交量/上限", lambda: _pair(*_windows_commit())),
            ("系统盘剩余", lambda: _gib(psutil.disk_usage(os.environ["SystemDrive"] + "\\").free)),
            ("游戏进程 RSS", _game_rss),
        ])
    result = []
    for label, read in fields:
        try:
            value = read()
        except Exception:
            value = "不可用"
        result.append(f"{label}={value}")
    return "，".join(result)


def is_allocation_error(error):
    # RapidOCR 可能只保留推理引擎的异常文本。
    for _ in range(5):
        if error is None:
            break
        if isinstance(error, MemoryError):
            return True
        message = str(error).lower()
        if any(marker in message for marker in (
            "bad allocation", "bad_alloc", "out of memory", "outofmemoryerror",
            "insufficient memory", "failed to allocate memory", "failed to allocate buffer",
            "cannot allocate memory",
        )):
            return True
        error = error.__cause__ or (None if error.__suppress_context__ else error.__context__)
    return False


def report_memory(logger, source, *, error=None):
    """低内存和实际分配失败分别限频，诊断失败不能覆盖原异常或阻止降级。"""
    try:
        if error is not None and not is_allocation_error(error):
            return
        last = "last_failure" if error is not None else "last_warning"
        now = time.monotonic()
        with _reports.lock:
            if error is not None:
                _reports.recent_failure = (now, source)
            previous = getattr(_reports, last)
            if previous is not None and 0 <= now - previous < _INTERVAL:
                return
            setattr(_reports, last, now)
        reason = "内存分配失败" if error is not None else "可用内存偏低"
        logger.warning(f"{source} {reason}，资源快照：{_snapshot()}")
    except Exception:
        pass


def reset_memory_context():
    """新任务不沿用上一任务的故障提示，快照仍独立限频。"""
    _reports.recent_failure = None


def _advice():
    if sys.platform == "win32":
        return "请关闭占用内存较多的程序，检查系统盘剩余空间后重试。"
    return "请关闭占用内存较多的程序后重试。"


def _recent_source():
    recent = _reports.recent_failure
    if recent is not None:
        when, source = recent
        if 0 <= time.monotonic() - when <= _EXIT_WINDOW:
            return source
    return None


def game_exit_message():
    message = "游戏进程已退出，游戏窗口已关闭"
    if source := _recent_source():
        return f"{message}。退出前，{source}曾申请内存失败。{_advice()}"
    return message


def task_error_message(error, logger):
    """保留底层异常供日志排查，在任务记录和通知中给出简短提示。"""
    if not is_allocation_error(error):
        message = str(error)
        source = _recent_source()
        # 游戏退出的提示里已经带有这条线索。
        if source and "申请内存失败" not in message:
            return f"{message}（此前不久，{source}曾申请内存失败，可能与此有关。{_advice()}）"
        return message
    report_memory(logger, "任务执行", error=error)
    logger.error(f"{type(error).__name__}: {error}")
    return f"任务执行时申请内存失败，当前任务已停止。{_advice()}"
