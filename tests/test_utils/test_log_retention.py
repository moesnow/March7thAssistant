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


@pytest.mark.parametrize("child_status", ["stopped", "running"])
def test_cleanup_keeps_failed_rotation_parent_and_child(root, monkeypatch, child_status):
    monkeypatch.setattr(runs, "_screenshots_cleaned", False)
    monkeypatch.setattr(retention, "LOG_BUDGET", 1)
    monkeypatch.setattr(runs, "is_process_alive", lambda *args: False)
    old = datetime.now().timestamp() - 32 * 86400
    parent_id, child_id = "20260101-120000-ffff", "20260101-120000-0000"
    parent = make(root / "runs" / f"{parent_id}.log", timestamp=old)
    child = make(root / "runs" / f"{child_id}.log", timestamp=old)
    image = make(root / "screenshots/error_2026-01-01_12-00-00.png", timestamp=old)
    daily = make(root / "2026-01-01.log", timestamp=old)
    unrelated = make(root / "screenshots/error_2026-01-01_12-00-01.png", timestamp=old)
    parent.with_suffix(".json").write_text(json.dumps({
        "status": "failed", "rotation": {"accounts": [{"run_id": child_id, "status": "timeout"}]},
    }), encoding="utf-8")
    child.with_suffix(".json").write_text(json.dumps({
        "status": child_status, "parent_run_id": parent_id, "screenshot": str(image),
    }), encoding="utf-8")

    runs.cleanup_old_screenshots()
    logger = Logger.__new__(Logger)
    logger._retention_days = 14
    logger._cleanup_old_logs()
    retention.enforce_budget()

    assert all(file.exists() for file in (parent, child, image, daily))
    assert not unrelated.exists()


def test_failed_kitchen_samples_survive_finish_and_expiry(root, monkeypatch):
    monkeypatch.setattr(runs, "_screenshots_cleaned", False)
    monkeypatch.setattr(retention, "LOG_BUDGET", 1)
    start = int(datetime.now().timestamp()) - 8 * 86400
    monkeypatch.setattr(runs, "_now_iso", lambda: datetime.fromtimestamp(start + 1).astimezone().isoformat())
    previous = make(root / "kitchen/stalled-page.jpg", timestamp=start - 1)
    failed = make(root / "kitchen/unknown-page.jpg", timestamp=start + 1.5)
    flow = make(root / "kitchen/flow.log", timestamp=start + 1.75)
    run_id = "20260101-120000-aaaa"
    session = runs.RunSession({"run_id": run_id, "task": "kitchen",
                               "started_at": datetime.fromtimestamp(start).astimezone().isoformat()})
    session.release_lock = Mock()
    session.finish(1)
    assert failed.exists() and flow.exists() and not previous.exists()

    # 新的非厨房失败和历史条数上限也不会让厨房的失败保护失效。
    newer = root / "runs/20260102-120000-bbbb.json"
    newer.write_text(json.dumps({"status": "failed"}), encoding="utf-8")
    runs.cleanup_old_runs(keep=1)
    monkeypatch.setattr(runs, "_screenshots_cleaned", False)
    runs.cleanup_old_screenshots()
    assert (root / "runs" / f"{run_id}.json").exists()
    assert failed.exists() and flow.exists()


def test_budget_continues_when_kitchen_is_unreadable(root, monkeypatch):
    monkeypatch.setattr(retention, "LOG_BUDGET", 1)
    kitchen = root / "kitchen"
    kitchen.mkdir(parents=True)
    old = make(root / "2026-01-01.log")
    iterdir = Path.iterdir

    def listing(directory):
        if directory == kitchen:
            raise PermissionError
        return iterdir(directory)

    monkeypatch.setattr(Path, "iterdir", listing)
    retention.enforce_budget()
    assert not old.exists()


@pytest.mark.parametrize("outcome, child_status", [("timeout", "stopped"), ("running", "running")])
def test_budget_keeps_unfailed_child_of_running_rotation(root, monkeypatch, outcome, child_status):
    monkeypatch.setattr(retention, "LOG_BUDGET", 1)
    parent_id, child_id, other_id = (f"20260101-12000{i}-aaaa" for i in range(3))
    child = make(root / "runs" / f"{child_id}.log")
    image = make(root / "screenshots/error_2026-01-01_12-00-00.png")
    other = make(root / "runs" / f"{other_id}.log")
    parent = root / "runs" / f"{parent_id}.json"
    record = {"status": "running", "pid": os.getpid(), "rotation": {"accounts": [
        {"run_id": child_id, "status": outcome}, {"run_id": other_id, "status": "timeout"}]}}
    parent.write_text(json.dumps(record), encoding="utf-8")
    child.with_suffix(".json").write_text(json.dumps({
        "status": child_status, "parent_run_id": parent_id, "screenshot": str(image)}), encoding="utf-8")
    # 没有反向关联的记录不受保护。
    other.with_suffix(".json").write_text(json.dumps({"status": "stopped"}), encoding="utf-8")
    retention.enforce_budget()
    assert child.exists() and image.exists() and not other.exists()

    parent.write_text(json.dumps({**record, "status": "success"}), encoding="utf-8")
    retention.enforce_budget()
    assert not child.exists() and not image.exists()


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
