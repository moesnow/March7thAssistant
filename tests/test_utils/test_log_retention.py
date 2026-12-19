import json
import os
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock

import pytest

from utils import paths, runs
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


@pytest.mark.parametrize("child_status", ["stopped", "running"])
def test_cleanup_keeps_failed_rotation_parent_and_child(root, monkeypatch, child_status):
    monkeypatch.setattr(runs, "_screenshots_cleaned", False)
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

    assert all(file.exists() for file in (parent, child, image, daily))
    assert not unrelated.exists()


def test_failed_kitchen_samples_survive_finish_and_expiry(root, monkeypatch):
    monkeypatch.setattr(runs, "_screenshots_cleaned", False)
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
    runs.cleanup_old_screenshots()
    assert failed.exists() and flow.exists() and not previous.exists()

    # 新的非厨房失败和历史条数上限也不会让厨房的失败保护失效。
    newer = root / "runs/20260102-120000-bbbb.json"
    newer.write_text(json.dumps({"status": "failed"}), encoding="utf-8")
    runs.cleanup_old_runs(keep=1)
    monkeypatch.setattr(runs, "_screenshots_cleaned", False)
    runs.cleanup_old_screenshots()
    assert (root / "runs" / f"{run_id}.json").exists()
    assert failed.exists() and flow.exists()


def test_daily_retention_respects_configured_days_and_private_files(root):
    logger = Logger.__new__(Logger)
    logger._retention_days = 30
    now = datetime.now().timestamp()
    kept = make(root / "2026-01-01.log", timestamp=now - 20 * 86400)
    private = make(root / "personal.log")
    expired = make(root / "2025-12-31.log", timestamp=now - 31 * 86400)
    logger._cleanup_old_logs()
    assert kept.exists() and private.exists() and not expired.exists()


def test_count_limit_keeps_last_failure_and_latest_success(root):
    records = []
    for i, status in enumerate(("failed", "failed", "success", "success"), start=1):
        file = root / "runs" / f"2026010{i}-120000-aaaa.json"
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(json.dumps(dict(run_id=file.stem, status=status)), encoding="utf-8")
        records.append(file)
    runs.cleanup_old_runs(keep=1)
    assert [file.exists() for file in records] == [False, True, False, True]
