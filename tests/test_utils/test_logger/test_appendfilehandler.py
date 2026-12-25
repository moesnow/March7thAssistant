import logging
import os
import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import Mock

from utils import log_retention, paths
from utils.logger import appendfilehandler
from utils.logger.appendfilehandler import DailyAppendFileHandler
from utils.logger.logger import Logger

ROOT = Path(__file__).resolve().parents[3]
WRITER = """
import logging, sys
from utils.logger.appendfilehandler import AppendFileHandler
path, tag, count = sys.argv[1], sys.argv[2], int(sys.argv[3])
# 与 Logger 一样，同一进程里两个日志器各自打开同一份文件。
loggers = []
for name in ("main", "title"):
    logger = logging.getLogger("race-" + name)
    logger.propagate = False
    handler = AppendFileHandler(path, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(message)s"))
    logger.addHandler(handler)
    loggers.append(logger)
for i in range(count):
    loggers[i % 2].warning(f"{tag} {i:04d} " + "备战节点" * (i % 7) + " END")
"""


def _line(tag, index):
    return f"{tag} {index:04d} " + "备战节点" * (index % 7) + " END"


def test_processes_appending_to_one_log_never_overwrite_each_other(tmp_path):
    """Windows 的普通追加模式先移到文件末尾再写入，几个进程同时写会互相盖掉，留下丢失的行和截断的 UTF-8 字节。"""
    path = tmp_path / "shared.log"
    processes, count = 6, 1000
    writers = [subprocess.Popen([sys.executable, "-c", WRITER, str(path), f"P{n}", str(count)], cwd=ROOT)
               for n in range(processes)]
    assert all(writer.wait(timeout=120) == 0 for writer in writers)
    lines = path.read_bytes().decode("utf-8").split(os.linesep)
    assert lines.pop() == ""
    assert sorted(lines) == sorted(_line(f"P{n}", i) for n in range(processes) for i in range(count))


def test_logger_writes_the_daily_log_through_append_handlers(isolated_layout, monkeypatch):
    """主日志器和标题日志器都用追加处理器写当天的日志，内容和换行与原先一致。"""
    created = {}
    monkeypatch.setattr(logging, "getLogger", lambda name=None: created.setdefault(name, logging.Logger(name)))
    logger = Logger.__new__(Logger)
    logger._level = "INFO"
    logger._create_logger()
    logger._create_logger_title()
    handlers = [handler for item in created.values() for handler in item.handlers
                if isinstance(handler, logging.FileHandler)]
    try:
        assert len(handlers) == 2
        assert all(isinstance(handler, DailyAppendFileHandler) for handler in handlers)
        logger.info("中文日志")
        logger.hr("标题", level=1)
    finally:
        for handler in handlers:
            handler.close()
    data = (Path(paths.logs_dir()) / f"{logger._current_datetime()}.log").read_bytes()
    text = data.decode("utf-8")
    assert "| INFO | 中文日志" + os.linesep in text
    assert " 标题 " in text
    assert data.count(b"\n") == data.count(os.linesep.encode())


def test_daily_handler_switches_after_idle(isolated_layout, monkeypatch):
    today = date.today()
    previous = today - timedelta(days=2)
    log_dir = Path(paths.logs_dir())
    log_dir.mkdir(parents=True, exist_ok=True)
    clock = Mock()
    clock.today.return_value = previous
    monkeypatch.setattr(appendfilehandler, "date", clock)
    handler = DailyAppendFileHandler(log_dir, encoding="utf-8")
    try:
        handler.handle(logging.makeLogRecord({"msg": "before"}))
        old_log = log_dir / f"{previous}.log"
        assert old_log.read_text(encoding="utf-8").strip() == "before"
        clock.today.return_value = today
        handler.handle(logging.makeLogRecord({"msg": "after"}))
        assert (log_dir / f"{today}.log").read_text(encoding="utf-8").strip() == "after"
        assert old_log.read_text(encoding="utf-8").strip() == "before"
    finally:
        handler.close()


def test_daily_handler_switches_after_idle_even_if_previous_file_was_reclaimed(isolated_layout, monkeypatch):
    today = date.today()
    previous = today - timedelta(days=2)
    yesterday = today - timedelta(days=1)
    log_dir = Path(paths.logs_dir())
    log_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(log_retention, "LOG_BUDGET", 1)
    clock = Mock()
    clock.today.return_value = previous
    monkeypatch.setattr(appendfilehandler, "date", clock)
    handler = DailyAppendFileHandler(log_dir, encoding="utf-8")
    try:
        handler.handle(logging.makeLogRecord({"msg": "before"}))
        old_log = log_dir / f"{previous}.log"
        assert old_log.read_text(encoding="utf-8").strip() == "before"
        yesterday_log = log_dir / f"{yesterday}.log"
        yesterday_log.write_text("recent", encoding="utf-8")
        clock.today.return_value = today
        log_retention.enforce_budget()
        assert yesterday_log.exists()
        assert not old_log.exists()
        handler.handle(logging.makeLogRecord({"msg": "after"}))
        assert (log_dir / f"{today}.log").read_text(encoding="utf-8").strip() == "after"
    finally:
        handler.close()
