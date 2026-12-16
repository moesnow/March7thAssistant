import json
import os
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock

import pytest

from utils import log_retention as retention, paths, runs
from utils.logger.logger import Logger


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "_layout", paths.select(tmp_path, tmp_path))
    monkeypatch.setattr(paths, "readonly_role", lambda: False)
    return Path(paths.logs_dir())


def make(file, size=10, timestamp=100):
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_bytes(b"x" * size)
    os.utime(file, (timestamp, timestamp))
    return file


def test_budget_prefers_oldest_sample_and_stops_at_limit(root, monkeypatch):
    monkeypatch.setattr(retention, "LOG_BUDGET", 30)
    daily = make(root / "2026-01-02.log")
    old = make(root / "kitchen/shift-01/001-initial.jpg", timestamp=200)
    recent = make(root / "kitchen/shift-01/002-success.jpg", timestamp=300)
    error = make(root / "screenshots/error_2026-01-02_12-11-00.png")
    other = make(root / "personal.log", size=500)
    retention.enforce_budget()
    assert not old.exists()
    assert all(file.exists() for file in (daily, recent, error, other))


def test_budget_keeps_running_and_latest_failed_diagnostics(root, monkeypatch):
    monkeypatch.setattr(retention, "LOG_BUDGET", 1)
    active = []
    for i, status in enumerate(("failed", "failed", "running"), start=1):
        rid = f"2026010{i}-120000-aaaa"
        output = make(root / "runs" / f"{rid}.log")
        image = make(root / "screenshots" / f"error_2026-01-0{i}_12-00-00.png")
        record = output.with_suffix(".json")
        record.write_text(json.dumps(dict(run_id=rid, status=status, pid=os.getpid(),
                                          frames=[{"file": str(image)}])), encoding="utf-8")
        if i == 1:
            expired = [output, image]
        else:
            active.extend([output, image])
        active.append(record)
    active.append(make(root / f"{datetime.now():%Y-%m-%d}.log"))
    active.append(make(root / "config_diag.log"))
    rotated = make(root / "config_diag.1.log")
    retention.enforce_budget()
    assert all(file.exists() for file in active)
    assert not any(file.exists() for file in [*expired, rotated])


def test_budget_keeps_last_failed_round_and_ignores_unrelated_files(root, monkeypatch):
    monkeypatch.setattr(retention, "LOG_BUDGET", 1)
    loop = make(root / "runs/20260101-120000-aaaa.log")
    image = make(root / "screenshots/error_2026-01-01_12-00-00.png")
    private = make(root / "screenshots/error_personal.png")
    orphan = make(root / "runs/20260102-120000-bbbb.log")
    starting = make(root / "runs/20260103-120000-cccc.log", timestamp=datetime.now().timestamp())
    loop.with_suffix(".json").write_text(json.dumps({
        "status": "success", "last_failed_round": {"screenshot": str(image)},
    }), encoding="utf-8")
    retention.enforce_budget()
    assert all(file.exists() for file in (loop, image, private, starting))
    assert not orphan.exists()


def test_budget_skips_readonly_and_locked_files(root, monkeypatch):
    monkeypatch.setattr(retention, "LOG_BUDGET", 10)
    locked = make(root / "2026-01-01.log")
    removable = make(root / "2026-01-02.log")
    monkeypatch.setattr(paths, "readonly_role", lambda: True)
    retention.enforce_budget()
    assert locked.exists() and removable.exists()
    monkeypatch.setattr(paths, "readonly_role", lambda: False)
    unlink = Path.unlink

    def remove(file):
        if file == locked:
            raise PermissionError
        unlink(file)

    monkeypatch.setattr(Path, "unlink", remove)
    retention.enforce_budget()
    assert locked.exists() and not removable.exists()


def test_daily_retention_respects_configured_days_and_private_files(root):
    logger = Logger.__new__(Logger)
    logger._retention_days = 30
    now = datetime.now().timestamp()
    kept = make(root / "2026-01-01.log", timestamp=now - 20 * 86400)
    private = make(root / "personal.log")
    expired = make(root / "2025-12-31.log", timestamp=now - 31 * 86400)
    logger._cleanup_old_logs()
    assert kept.exists() and private.exists() and not expired.exists()


def test_long_running_session_checks_budget_on_progress_and_finish(root, monkeypatch):
    check = Mock()
    monkeypatch.setattr(retention, "enforce_budget", check)
    session = runs.RunSession({"run_id": "20260101-120000-abcd"})
    session._save = Mock()
    session.release_lock = Mock()
    session.update_record(phase="prepare")
    check.assert_not_called()
    session._next_log_cleanup = 0
    session.update_record(phase="execute")
    session.update_record(phase="execute")
    check.assert_called_once()
    session.finish(0)
    assert check.call_count == 2


def test_count_limit_keeps_last_failure_and_latest_success(root):
    records = []
    for i, status in enumerate(("failed", "failed", "success", "success"), start=1):
        file = root / "runs" / f"2026010{i}-120000-aaaa.json"
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(json.dumps(dict(run_id=file.stem, status=status)), encoding="utf-8")
        records.append(file)
    runs.cleanup_old_runs(keep=1)
    assert [file.exists() for file in records] == [False, True, False, True]
