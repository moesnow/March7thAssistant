"""用临时记录、实际 PNG/gzip 和假会话验证问题上报，不请求线上。"""
from dataclasses import asdict
from datetime import datetime, timezone
from email.utils import format_datetime
import gzip
import hashlib
import io
import json
import os
from pathlib import Path
import platform
import random
import subprocess
import sys
import threading
from types import SimpleNamespace

from PIL import Image
import pytest
import requests

from utils import cli_entry, data_backup, diagnostic_screenshot, issue_report as report, paths, runs


RID = "20261207-120000-ab12"
REPO = Path(__file__).resolve().parents[2]
REAL_ENVIRONMENT = report._environment


class Config:
    def __init__(self, **values):
        self.__dict__.update(values)
        self.writes = []

    def set_value(self, key, value):
        self.writes.append((key, value))
        setattr(self, key, value)


def environment():
    return {
        "app": {"version": "2026.12.9", "type": "source", "python": "3.14.8", "language": "zh_CN", "log_level": "INFO"},
        "system": {"os": "Windows 11", "version": "10.0.26100", "build": 26100, "edition": "Professional", "arch": "amd64"},
        "display": {"screen": "2560x1440", "scale_percent": 150},
        "game": {"run_mode": "local", "ui_profile": "pc_1080", "client": "cn", "background_input": False, "background_screenshot": False},
        "ocr": {"mode": "cpu"},
        "run": {"invoker": "gui", "trigger": "manual", "desktop_twin": False, "accounts": False},
    }


@pytest.fixture
def root(tmp_path, monkeypatch):
    layout = paths.Layout(REPO, tmp_path, "custom")
    monkeypatch.setattr(paths, "_layout", layout)
    monkeypatch.setenv(paths.SESSION_ENV, layout.serialize())
    monkeypatch.setenv("M7A_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("M7A_REPORT_SERVER", "http://report.invalid/telemetry")
    (tmp_path / "logs/runs").mkdir(parents=True)
    (tmp_path / "logs/screenshots").mkdir()
    monkeypatch.setattr(report, "_report_lock", threading.Lock())
    monkeypatch.setattr(report, "_environment", lambda record: environment())
    monkeypatch.setattr(report, "_config", lambda: Config(telemetry_id="a" * 32, telemetry_secret="b" * 64))
    monkeypatch.setattr(diagnostic_screenshot, "_local_ocr", lambda image: [
        ([[200, 300], [250, 300], [250, 330], [200, 330]], ("Retry", .99))])
    from module.update import download_proxy
    monkeypatch.setattr(download_proxy, "get_update_download_requests_proxies", lambda: None)

    def forbidden():
        raise AssertionError("测试禁止使用真实网络")

    monkeypatch.setattr(report.requests, "Session", forbidden)
    return tmp_path


def write_run(root, rid=RID, *, log="运行日志", **fields):
    record = dict(run_id=rid, status="failed", task="daily", invoker="gui", trigger="manual",
                  ended_at="2026-12-07T12:00:00+08:00")
    record.update(fields)
    base = root / "logs/runs" / rid
    base.with_suffix(".json").write_text(json.dumps(record), encoding="utf-8")
    base.with_suffix(".log").write_text(log, encoding="utf-8")
    return record


def screenshot(root, number=1, size=(1280, 720), noise=False):
    path = root / "logs/screenshots" / f"error_{number}.png"
    image = Image.frombytes("RGB", size, random.Random(number).randbytes(size[0] * size[1] * 3)) if noise else Image.new("RGB", size, "white")
    image.save(path)
    return str(path)


def package(draft, include_frames=True, note=""):
    folder = report._folder(draft.run_id)
    pending = report._build_package(draft, include_frames, note, folder)
    return folder, pending, json.loads((folder / "meta.json").read_bytes())


class Response:
    def __init__(self, status, body=None, headers=None):
        self.status_code = status
        self.body = body
        self.headers = headers or {}

    def json(self):
        if self.body is None:
            raise ValueError("no JSON")
        return self.body


def accepted(*parts, **extra):
    return {"report_id": "A7K3F9QX", "code": "A7K3-F9QX", "status": "pending",
            "upload_token": "c" * 64, "accept": list(parts), "frames_skipped": False, **extra}


class Session:
    def __init__(self, posts, puts=()):
        self.posts, self.puts = list(posts), list(puts)
        self.calls = []
        self.proxies = {}
        self.closed = False

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.closed = True

    def _request(self, method, url, kwargs, replies):
        self.calls.append((method, url, kwargs))
        response = replies.pop(0)
        if isinstance(response, Exception):
            raise response
        return response

    def post(self, url, **kwargs):
        return self._request("POST", url, kwargs, self.posts)

    def put(self, url, **kwargs):
        return self._request("PUT", url, kwargs, self.puts)


def use_session(monkeypatch, session):
    monkeypatch.setattr(report.requests, "Session", lambda: session)
    return session


def test_fixed_signature_vector():
    body = ('{"platform":"android","app_version":"2026.12.2","run_id":"vector-1","privilege":"shizuku",'
            '"game_client":"cn","device":{"model":"测试机","sdk":37},"parts":[{"name":"meta","size":2,'
            '"sha256":"' + "0" * 64 + '"},{"name":"log","size":20,"sha256":"' + "1" * 64 + '"}]}').encode("utf-8")
    assert len(body) == 361
    assert hashlib.sha256(body).hexdigest() == "5ecc18417d6e8a75110a877f9b73afb8613a30892dafbf0f4d5bf797c7f61e8e"
    assert report.report_signature("0123456789abcdef" * 4, "1796342400", "00112233445566778899aabbccddeeff", body) == "dcab3fba672797ca6aef8b897573b2a055d38c1f0cf3bc3861e2d5183365f127"


def test_package_structure_sections_and_privacy(root):
    private = "former-user 100937547 13812345678 C:\\Users\\PrivateUser\\Folder\\test.txt"
    (root / paths.CONFIG).write_text("scheduled_tasks: [{name: former-user}]\nuid: '100937547'\n", encoding="utf-8")
    write_run(root, log=private, error=private, account={"name": "former-user", "uid": "100937547"},
              steps=[{"id": "daily", "status": "failed", "error": private}])
    for name in ("crash", "config_diag", "desktop-twin"):
        for suffix in ("", ".1"):
            (root / f"logs/{name}{suffix}.log").write_text(private, encoding="utf-8")
    draft = report.prepare()
    folder, pending, meta = package(draft, note=private)
    text = gzip.decompress((folder / "log.gz").read_bytes()).decode("utf-8")
    assert set(meta) == {"environment", "run", "settings", "frames"}
    assert meta["environment"] == environment()
    assert meta["run"]["run_id"] == RID and meta["frames"] == []
    assert text.startswith(f"{report.SECTION} 运行日志 {RID}\n")
    for name in ("crash.log", "crash.1.log", "config_diag.log", "config_diag.1.log", "desktop-twin.log", "desktop-twin.1.log"):
        assert f"{report.SECTION} {name}\n" in text
    serialized = json.dumps(meta) + text + (folder / "application.json").read_text(encoding="utf-8")
    for value in ("former-user", "100937547", "13812345678", "PrivateUser", str(root)):
        assert value not in serialized
    application = json.loads((folder / "application.json").read_bytes())
    assert application["platform"] == "desktop" and application["step_id"] == "daily"
    assert application["device"]["scale"] == "150%" and pending["note"] == "*** *** *********** ***test.txt"
    for part in application["parts"]:
        content = (folder / pending["files"][part["name"]]).read_bytes()
        assert part["size"] == len(content) and part["sha256"] == hashlib.sha256(content).hexdigest()


def test_meta_oversize_drops_settings(root):
    write_run(root)
    draft = report.prepare()
    draft._context.settings = {"large": "汉" * 40000}
    folder, _, meta = package(draft)
    assert "settings" not in meta
    assert (folder / "meta.json").stat().st_size <= report.MAX_META_BYTES
    draft.record["error"] = "a" * report.MAX_META_BYTES
    with pytest.raises(report.ReportProblem, match="other") as exc:
        package(draft)
    assert exc.value.detail == "meta_too_large"


def test_log_8mb_limit_and_reserved_marker(root):
    write_run(root, log="old-start\n" + "x" * (9 * 1024 * 1024) + f"\n{report.SECTION} fake\nnew-end")
    folder, _, _ = package(report.prepare())
    body = gzip.decompress((folder / "log.gz").read_bytes())
    assert len(body) <= 8 * 1024 * 1024
    assert b"old-start" not in body and body.endswith(b"new-end\n")
    assert body.count(report.SECTION.encode()) == 1


def test_log_compression_over_3mb_reduces_text_budget(root):
    # 随机 ASCII 在 gzip 后仍超过 3 MiB，必须执行真实的第二次压缩。
    log = random.Random(42).randbytes(5 * 1024 * 1024).hex()
    write_run(root, log=log)
    folder, _, _ = package(report.prepare())
    packed = (folder / "log.gz").read_bytes()
    body = gzip.decompress(packed)
    assert len(packed) <= 3 * 1024 * 1024
    assert len(body) <= 2 * 1024 * 1024
    assert body.endswith(log[-100:].encode() + b"\n")


def test_diagnostic_logs_keep_only_last_512kb(root):
    write_run(root)
    (root / "logs/crash.log").write_text("old-diagnostic\n" + "x" * (600 * 1024) + "tail", encoding="utf-8")
    folder, _, _ = package(report.prepare())
    text = gzip.decompress((folder / "log.gz").read_bytes())
    tail = text.split(b"crash.log\n", 1)[1]
    assert b"old-diagnostic" not in tail and len(tail) <= 512 * 1024 + 1


@pytest.mark.parametrize("size,expected,scaled", [((1920, 1080), (1920, 1080), False), ((1280, 720), (1280, 720), False), ((600, 600), (1280, 720), True)])
def test_frame_sizes_fallback_and_letterboxing(root, size, expected, scaled):
    raw = screenshot(root, size=size)
    write_run(root, screenshot=raw, screenshot_step="daily", error="timeout")
    draft = report.prepare()
    assert len(draft.frames) == 1
    frame = draft.frames[0]
    assert frame.status == "masked" and frame.size == expected and frame.scaled is scaled
    with Image.open(frame.path) as image:
        assert image.size == expected
        if size == (600, 600):
            assert image.getpixel((0, 360)) == (0, 0, 0)
    _, _, meta = package(draft)
    row = meta["frames"][0]
    assert row["file"] == "error-1.png" and row["ocr"] is True and row["cached"] is False
    assert row["frame_time"] == int(Path(raw).stat().st_mtime * 1000)
    assert row["error_time"] == 1796616000000


@pytest.mark.parametrize("reason", ["ocr", "login"])
def test_pixelated_frame_state(root, monkeypatch, reason):
    if reason == "ocr":
        monkeypatch.setattr(diagnostic_screenshot, "_local_ocr", lambda image: None)
    write_run(root, screenshot=screenshot(root), error="登录失败" if reason == "login" else "timeout")
    assert report.prepare().frames[0].status == "pixelated"


def test_real_1080p_over_3mb_is_scaled(root, monkeypatch):
    # 保留真实高熵像素，只替代 OCR 遮挡，独立验证大小控制。
    monkeypatch.setattr(diagnostic_screenshot, "_mask", lambda image, scrub, login, layout: "masked")
    write_run(root, screenshot=screenshot(root, size=(1920, 1080), noise=True))
    frame = report.prepare().frames[0]
    assert frame.size == (1280, 720) and frame.scaled is True
    assert Path(frame.path).stat().st_size <= 3 * 1024 * 1024


def test_frame_still_oversize_is_skipped(root, monkeypatch):
    write_run(root, screenshot=screenshot(root, noise=True))
    monkeypatch.setattr(report, "MAX_PART_BYTES", 10)
    draft = report.prepare()
    assert draft.frames == [] and draft.frames_unavailable


def test_frames_deduplicate_sort_and_keep_first_last_two(root):
    raw = [screenshot(root, i) for i in range(1, 6)]
    frames = [{"file": path, "step": "daily", "time": f"2026-12-07T12:00:0{i}+08:00", "error": f"error-{i}", "kind": "step"}
              for i, path in enumerate(raw)]
    write_run(root, frames=[frames[3], frames[0], frames[2]], screenshot=raw[3],
              last_failed_round={"frames": [frames[1], frames[4]], "screenshot": raw[4]})
    draft = report.prepare()
    assert [f.error for f in draft.frames] == ["error-0", "error-3", "error-4"]
    assert not draft.frames_unavailable
    assert [Path(f.path).name for f in draft.frames] == ["error-1.png", "error-2.png", "error-3.png"]


@pytest.mark.parametrize("path", ["../secret.png", "C:/elsewhere/error.png", "missing.png"])
def test_unavailable_frame_is_skipped(root, path):
    write_run(root, screenshot=path)
    draft = report.prepare()
    assert draft.frames == [] and draft.frames_unavailable


@pytest.mark.parametrize("outcome,status", [("failed", "failed"), ("timeout", "stopped"), ("failed", "running")])
def test_rotation_parent_adds_failed_child(root, outcome, status):
    child, later = "20261207-120001-1111", "20261207-120002-2222"
    write_run(root, rotation={"accounts": [{"run_id": child, "status": outcome, "name": "old-account"},
                                            {"run_id": later, "status": "success"}]})
    write_run(root, child, parent_run_id=RID, error="old-account error", log="child old-account")
    row = json.loads((root / f"logs/runs/{child}.json").read_bytes())
    row["status"] = status
    (root / f"logs/runs/{child}.json").write_text(json.dumps(row), encoding="utf-8")
    write_run(root, later)
    folder, _, meta = package(report.prepare(RID))
    assert meta["run"]["child"]["run_id"] == child
    assert meta["run"]["child"]["error"] == "*** error"
    assert meta["run"]["child"]["status"] == status
    log = gzip.decompress((folder / "log.gz").read_bytes()).decode("utf-8")
    assert f"运行日志 {RID}" in log and f"运行日志 {child}" in log and later not in log
    assert report.prepare(child).record["parent_run_id"] == RID


@pytest.mark.parametrize("outcome,parent", [("skipped", RID), ("stopped", RID), ("failed", "20261207-100000-aaaa")])
def test_rotation_rejects_unrelated_or_cancelled_child(root, outcome, parent):
    child = "20261207-120001-1111"
    write_run(root, rotation={"accounts": [{"run_id": child, "status": outcome}]})
    write_run(root, child, parent_run_id=parent)
    assert "child" not in report.prepare(RID).record


def test_running_missing_and_latest_finished(root):
    write_run(root)
    newer = "20261207-130000-ab12"
    write_run(root, newer, pid=os.getpid())
    path = root / f"logs/runs/{newer}.json"
    row = json.loads(path.read_bytes())
    row["status"] = "running"
    path.write_text(json.dumps(row), encoding="utf-8")
    assert report.latest_run_id() == RID
    for rid, kind in ((newer, "running"), ("bad", "missing"), ("20261207-140000-ab12", "missing")):
        with pytest.raises(report.ReportProblem) as exc:
            report.prepare(rid)
        assert exc.value.kind == kind


def test_normal_flow_uses_preview_bytes_and_progress(root, monkeypatch):
    write_run(root, screenshot=screenshot(root))
    draft = report.prepare()
    preview = Path(draft.frames[0].path).read_bytes()
    session = use_session(monkeypatch, Session([Response(201, accepted("meta", "log", "frame-1"))], [Response(204)] * 3))
    progress = []
    result = report.submit(draft, include_frames=True, note="测试", progress=lambda *p: progress.append(p))
    assert result == report.Result("A7K3-F9QX", "A7K3F9QX", False, False)
    assert progress == [(1, 3), (2, 3), (3, 3)] and session.closed
    assert session.calls[-1][2]["data"] == preview
    assert [c[2]["headers"]["Content-Type"] for c in session.calls[1:]] == ["application/json", "application/gzip", "image/png"]
    post = session.calls[0][2]
    headers = post["headers"]
    assert headers["X-M7A-Signature"] == report.report_signature("b" * 64, headers["X-M7A-Timestamp"], headers["X-M7A-Nonce"], post["data"])
    assert all(c[2]["timeout"] == (10, 60) for c in session.calls)
    assert all(c[1].startswith("http://report.invalid/telemetry/") for c in session.calls)
    assert not report._folder(RID).exists() and report.sent_code(RID) == result.code
    # 同一个 draft 再次提交直接复用本机成功记录。
    assert report.submit(draft, include_frames=False, note="changed").already is True
    assert len(session.calls) == 4


def test_unknown_installation_registers_and_retries_same_body(root, monkeypatch):
    write_run(root)
    session = use_session(monkeypatch, Session([
        Response(401, {"error": "unknown_installation"}), Response(201), Response(201, accepted("meta", "log"))],
        [Response(204)] * 2))
    report.submit(report.prepare(), include_frames=False, note="")
    assert session.calls[0][2]["data"] == session.calls[2][2]["data"]
    assert session.calls[0][2]["headers"]["X-M7A-Nonce"] != session.calls[2][2]["headers"]["X-M7A-Nonce"]
    assert session.calls[1][2]["json"] == {"uuid": "a" * 32, "secret": "b" * 64, "client_platform": "desktop"}


@pytest.mark.parametrize("status,body,kind", [(409, None, "identity"), (429, None, "busy"),
                                           (429, {"error": "quota"}, "busy")])
def test_registration_failures(root, monkeypatch, status, body, kind):
    write_run(root)
    use_session(monkeypatch, Session([Response(401, {"error": "unknown_installation"}), Response(status, body)]))
    with pytest.raises(report.ReportProblem) as exc:
        report.submit(report.prepare(), include_frames=False, note="")
    assert exc.value.kind == kind


@pytest.mark.parametrize("status,error,kind,retry", [(429, "quota", "limit", 3600), (429, None, "busy", 60),
    (503, "paused", "closed", None), (503, "storage_full", "closed", None),
    (400, "bad_request", "other", None), (500, None, "other", None)])
def test_http_errors(root, monkeypatch, status, error, kind, retry):
    write_run(root)
    use_session(monkeypatch, Session([Response(status, {"error": error} if error else None,
                                              {"Retry-After": str(retry)} if retry else {})]))
    with pytest.raises(report.ReportProblem) as exc:
        report.submit(report.prepare(), include_frames=False, note="")
    assert exc.value.kind == kind and exc.value.retry_after == retry
    if kind == "other":
        assert exc.value.detail == (error or f"HTTP {status}")


@pytest.mark.parametrize("skew,kind", [(601, "clock"), (-601, "clock"), (500, "other")])
def test_signature_clock_skew(root, monkeypatch, skew, kind):
    write_run(root)
    monkeypatch.setattr(report.time, "time", lambda: 1800000000)
    date = format_datetime(datetime.fromtimestamp(1800000000 + skew, timezone.utc), usegmt=True)
    use_session(monkeypatch, Session([Response(401, {"error": "invalid_signature"}, {"Date": date})]))
    with pytest.raises(report.ReportProblem) as exc:
        report.submit(report.prepare(), include_frames=False, note="")
    assert exc.value.kind == kind


@pytest.mark.parametrize("error", ["upload_expired", "invalid_token"])
def test_expired_token_reapplies_and_only_uploads_remaining(root, monkeypatch, error):
    write_run(root)
    session = use_session(monkeypatch, Session([Response(201, accepted("meta", "log")),
        Response(200, accepted("log", upload_token="new-token"))],
        [Response(204), Response(401, {"error": error}), Response(204)]))
    progress = []
    assert not report.submit(report.prepare(), include_frames=False, note="", progress=lambda *p: progress.append(p)).already
    posts = [c for c in session.calls if c[0] == "POST"]
    assert posts[0][2]["data"] == posts[1][2]["data"]
    assert session.calls[-1][2]["headers"]["Authorization"] == "Bearer new-token"
    assert progress == [(1, 2), (2, 2)]


def test_repeated_expiration_does_not_loop(root, monkeypatch):
    write_run(root)
    session = use_session(monkeypatch, Session([Response(201, accepted("meta")), Response(200, accepted("meta"))],
                                               [Response(401, {"error": "upload_expired"})] * 2))
    with pytest.raises(report.ReportProblem) as exc:
        report.submit(report.prepare(), include_frames=False, note="")
    assert exc.value.detail == "upload_expired" and len(session.calls) == 4


def test_complete_and_frames_skipped(root, monkeypatch):
    write_run(root, screenshot=screenshot(root))
    session = use_session(monkeypatch, Session([Response(200, accepted(status="complete", frames_skipped=True))]))
    result = report.submit(report.prepare(), include_frames=True, note="")
    assert result.already and result.frames_skipped and len(session.calls) == 1


def test_frames_skipped_uploads_only_accept(root, monkeypatch):
    write_run(root, screenshot=screenshot(root))
    session = use_session(monkeypatch, Session([Response(201, accepted("meta", "log", frames_skipped=True))], [Response(204)] * 2))
    assert report.submit(report.prepare(), include_frames=True, note="").frames_skipped
    assert all("frame-1" not in c[1] for c in session.calls)


@pytest.mark.parametrize("error", [requests.ConnectionError("offline"), requests.Timeout("timeout")])
def test_network_failure_preserves_package(root, monkeypatch, error):
    write_run(root)
    use_session(monkeypatch, Session([error]))
    with pytest.raises(report.ReportProblem) as exc:
        report.submit(report.prepare(), include_frames=False, note="saved-note")
    assert exc.value.kind == "network"
    assert (report._folder(RID) / "application.json").is_file()


def test_failed_submit_and_new_prepare_reuse_exact_body_files_note_and_frames(root, monkeypatch):
    write_run(root, screenshot=screenshot(root))
    first = use_session(monkeypatch, Session([Response(201, accepted("meta", "log", "frame-1"))], [Response(204), requests.Timeout()]))
    with pytest.raises(report.ReportProblem):
        report.submit(report.prepare(), include_frames=True, note="original-note")
    original = first.calls[0][2]["data"]
    folder = report._folder(RID)
    meta_before, log_before = (folder / "meta.json").read_bytes(), (folder / "log.gz").read_bytes()
    # 原记录与日志变化也不能影响已申请报告的清单。
    write_run(root, log="changed log", error="changed error")
    draft = report.prepare()
    assert draft.pending.note == "original-note" and draft.pending.include_frames is True
    preview = Path(draft.frames[0].path).read_bytes()
    second = use_session(monkeypatch, Session([Response(200, accepted("log", "frame-1"))], [Response(204)] * 2))
    report.submit(draft, include_frames=False, note="new-note")
    assert second.calls[0][2]["data"] == original
    assert second.calls[1][2]["data"] == log_before
    assert meta_before == first.calls[1][2]["data"]
    assert second.calls[2][2]["data"] == preview


@pytest.mark.parametrize("install,secret", [(None, None), ("A" * 32, "bad"), ("a" * 32, None), (None, "b" * 64)])
def test_identity_is_regenerated_as_a_pair(root, monkeypatch, install, secret):
    # 只换一半时，服务端会把同一安装的新密钥当成冲突，再也注册不上。
    config = Config(telemetry_id=install, telemetry_secret=secret, telemetry_enable=False)
    monkeypatch.setattr(report, "_config", lambda: config)
    result = report._identity()
    assert len(config.writes) == 2
    assert len(result[0]) == 32 and len(result[1]) == 64
    assert result[0] != install and result[1] != secret


def test_application_never_sends_null_device_fields(tmp_path):
    part = tmp_path / "meta.json"
    part.write_bytes(b"{}")
    environment = {"app": {"version": "2026.12.9", "language": None}, "system": {"os": None, "build": None, "arch": None},
                   "display": {"screen": None, "scale_percent": None}, "game": {"run_mode": None, "client": "unknown"}}
    draft = report.Draft(RID, {"status": "failed"}, environment, [], None, None)
    body = json.loads(report._application(draft, "", {"meta": part}))
    assert body["run_mode"] == "local" and set(body["device"].values()) == {""}


def test_valid_identity_is_kept(root, monkeypatch):
    config = Config(telemetry_id="a" * 32, telemetry_secret="b" * 64, telemetry_enable=False)
    monkeypatch.setattr(report, "_config", lambda: config)
    assert report._identity() == ("a" * 32, "b" * 64) and config.writes == []


def test_prepare_does_not_generate_identity(root, monkeypatch):
    write_run(root)
    config = Config()
    monkeypatch.setattr(report, "_config", lambda: config)
    report.prepare()
    assert config.writes == []


def test_history_keeps_20_and_cleanup_expires_packages(root, monkeypatch):
    write_run(root)
    for i in range(25):
        report._remember(f"20261207-120000-{i:04x}", report.Result(f"C{i}", f"ID{i}", False, False))
    assert len(report.history(100)) == 20 and report.history()[0].code == "C24"
    assert report.history(limit=0) == []
    draft = report.prepare()
    folder, pending, _ = package(draft)
    pending["created_at"] -= 20 * 3600 + 1
    (folder / "pending.json").write_text(json.dumps(pending), encoding="utf-8")
    report.prepare()
    assert not (folder / "pending.json").exists()
    assert not (folder / "application.json").exists()


def test_module_lock_returns_busy_and_releases_after_failure(root):
    write_run(root)
    with report._report_lock:
        with pytest.raises(report.ReportProblem) as exc:
            report.prepare()
    assert (exc.value.kind, exc.value.detail) == ("busy", "local")
    assert report.prepare().run_id == RID


def test_request_error_fields_and_traceback(root):
    write_run(root, reason="failed", error="Traceback (most recent call last):\n  frame\nValueError: timeout",
              current_step="power", screenshot_step="daily")
    folder, _, _ = package(report.prepare(), note="n" * 400)
    body = json.loads((folder / "application.json").read_bytes())
    assert body["last_error"] == "ValueError: timeout" and body["step_id"] == "daily"
    assert len(body["note"]) == 300


@pytest.mark.parametrize("kind,expected,retry", [
    ("network", "没连上服务器", None), ("limit", "晚点再试", None), ("limit", "约 2 分钟", 61),
    ("limit", "约 2 小时", 3601), ("busy", "过一分钟再试", None), ("clock", "自动设置时间", None),
    ("closed", "上报通道暂时关闭了", None), ("identity", "上报身份校验没通过", None),
    ("running", "这次运行还没结束", None), ("missing", "找不到这次运行的记录", None),
    ("other", "上报失败（bad_request）", None)])
@pytest.mark.parametrize("json_output", [False, True])
def test_cli_failures_and_exit_code(monkeypatch, kind, expected, retry, json_output):
    def fail(rid):
        raise report.ReportProblem(kind, retry, "bad_request" if kind == "other" else "")
    monkeypatch.setattr(report, "prepare", fail)
    out = io.StringIO()
    assert cli_entry.report_command(json_output=json_output, out=out) == 1
    if json_output:
        assert json.loads(out.getvalue()) == {"ok": False, "error": kind, "retry_after": retry, "detail": "bad_request" if kind == "other" else ""}
    else:
        assert expected in out.getvalue()


@pytest.mark.parametrize("already,skipped,json_output", [(False, False, False), (True, True, False), (False, True, True)])
def test_cli_success(monkeypatch, already, skipped, json_output):
    monkeypatch.setattr(report, "prepare", lambda rid: SimpleNamespace(run_id=RID))
    calls = []
    def submit(draft, **kwargs):
        calls.append(kwargs)
        return report.Result("A7K3-F9QX", "A7K3F9QX", skipped, already)
    monkeypatch.setattr(report, "submit", submit)
    out = io.StringIO()
    assert cli_entry.report_command(RID, note="note", include_frames=False, json_output=json_output, out=out) == 0
    assert calls == [{"note": "note", "include_frames": False}]
    if json_output:
        assert json.loads(out.getvalue()) == {"ok": True, "code": "A7K3-F9QX", "report_id": "A7K3F9QX", "run_id": RID,
                                             "frames_skipped": skipped, "already": already}
    else:
        assert ("之前已经上报过" if already else "如需反馈，带上这个编号") in out.getvalue()
        if skipped:
            assert "截图没有上传" in out.getvalue()


@pytest.mark.parametrize("arguments,expected", [(["--report", "--json"], "missing"),
    (["--report", "latest", "--report-note", "note", "--report-no-frames", "--json"], "missing"),
    (["--report", RID, "--json"], "missing")])
def test_real_main_exits_before_admin_lock_or_new_record(root, arguments, expected):
    env = dict(os.environ, M7A_DATA_DIR=str(root), M7A_SESSION_LAYOUT=paths.layout().serialize())
    completed = subprocess.run([sys.executable, "main.py", *arguments], cwd=REPO, env=env,
                               capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert completed.returncode == 1, completed.stdout + completed.stderr
    assert json.loads(completed.stdout)["error"] == expected
    assert list((root / "logs/runs").iterdir()) == []


def test_help_lists_report_arguments(root):
    completed = subprocess.run([sys.executable, "main.py", "--help"], cwd=REPO, env=os.environ.copy(),
                               capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert completed.returncode == 0
    for flag in ("--report", "--report-note", "--report-no-frames"):
        assert flag in completed.stdout


@pytest.mark.parametrize("backend,client,title,expected", [("adb", "global", None, "global"),
    ("adb", "bilibili", None, "bilibili"), ("adb", "cloud", None, "cloud"), ("adb", "bad", None, "unknown"),
    ("cloud", None, None, "cloud"), ("local", None, "Honkai: Star Rail", "global"),
    ("local", None, "崩坏：星穹铁道", "cn"), (None, None, None, "unknown")])
def test_game_client_selection(root, backend, client, title, expected):
    config = Config(adb_game_client=client, launcher_title_name=title)
    assert report._game_client(config, backend) == expected


@pytest.mark.parametrize("mode,expected", [("cpu", "cpu"), ("onnx_dml", "onnx_dml"), ("auto", None), ("gpu", None)])
def test_real_environment_does_not_resolve_or_load_ocr(root, monkeypatch, mode, expected):
    config = Config(version="v2026.12.9", ui_language="zh_CN", log_level="DEBUG", control_backend="local",
                    local_control_mode="background", use_background_screenshot=True, ocr_gpu_acceleration=mode)
    monkeypatch.setattr(report, "_config", lambda: config)
    monkeypatch.setattr(report, "_display", lambda: {"screen": "2560x1440", "scale_percent": 150})
    env = REAL_ENVIRONMENT({"invoker": "desktop_twin", "trigger": "scheduled", "account": {"uid": "100937547"}})
    assert env["app"]["version"] == "2026.12.9" and env["app"]["type"] == "source"
    assert env["ocr"]["mode"] == expected
    assert env["game"]["background_input"] and env["game"]["background_screenshot"]
    assert env["run"] == {"invoker": "desktop_twin", "trigger": "scheduled", "desktop_twin": True, "accounts": True}
    if sys.platform == "win32":
        assert env["system"]["edition"] == (platform.win32_edition() or None)


def test_fresh_prepare_is_qt_free_and_display_dpi_independent(root):
    write_run(root)
    (root / paths.CONFIG).write_text("auto_set_game_path_enable: false\n", encoding="utf-8")
    script = '''
import json, sys
from utils import issue_report
draft = issue_report.prepare()
before = draft.environment["display"]
from utils.dpi import configure_dpi_awareness
configure_dpi_awareness()
after = issue_report._display()
heavy = [name for name in sys.modules if name.startswith(("PySide", "PyQt", "qfluentwidgets", "module.automation", "module.ocr"))]
print(json.dumps({"before": before, "after": after, "heavy": heavy}))
'''
    completed = subprocess.run([sys.executable, "-c", script], cwd=REPO, env=os.environ.copy(),
                               capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert completed.returncode == 0, completed.stdout + completed.stderr
    result = json.loads(completed.stdout)
    assert result["heavy"] == []
    assert result["before"] == result["after"]
    if sys.platform == "win32":
        assert result["before"]["screen"] is not None and result["before"]["scale_percent"] > 0


def test_real_main_success_persists_identity_but_no_task_or_lock(root):
    write_run(root)
    (root / paths.CONFIG).write_text("auto_set_game_path_enable: false\ntelemetry_enable: false\n", encoding="utf-8")
    script = '''
import runpy, sys
from utils import issue_report
def fake_apply(session, endpoint, body, install, secret):
    return {"status": "complete", "report_id": "A7K3F9QX", "code": "A7K3-F9QX", "accept": [], "frames_skipped": False}
issue_report._apply = fake_apply
sys.argv = ["main.py", "--report", "--report-note", "测试", "--report-no-frames", "--json"]
runpy.run_path("main.py", run_name="__main__")
'''
    completed = subprocess.run([sys.executable, "-c", script], cwd=REPO, env=os.environ.copy(),
                               capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert json.loads(completed.stdout) == {"ok": True, "code": "A7K3-F9QX", "report_id": "A7K3F9QX", "run_id": RID,
                                             "frames_skipped": False, "already": True}
    assert sorted(p.name for p in (root / "logs/runs").iterdir()) == [RID + ".json", RID + ".log"]
    from ruamel.yaml import YAML
    config = YAML(typ="safe").load(root / paths.CONFIG)
    assert len(config["telemetry_id"]) == 32 and len(config["telemetry_secret"]) == 64
    assert config["telemetry_enable"] is False
    assert report.sent_code(RID) == "A7K3-F9QX"


def test_frame_masks_known_identity_and_uid_regions(root, monkeypatch):
    (root / paths.CONFIG).write_text("scheduled_tasks: [{name: private-name}]\n", encoding="utf-8")
    monkeypatch.setattr(diagnostic_screenshot, "_local_ocr", lambda image: [
        ([[600, 300], [750, 300], [750, 330], [600, 330]], ("private-name", .99))])
    raw = screenshot(root)
    write_run(root, screenshot=raw)
    frame = report.prepare().frames[0]
    with Image.open(frame.path) as image:
        assert image.getpixel((650, 315)) == (0, 0, 0)
        assert image.getpixel((100, 700)) == (0, 0, 0)
        assert image.getpixel((650, 500)) == (255, 255, 255)
    with Image.open(raw) as image:
        assert image.getpixel((650, 315)) == (255, 255, 255)


def test_pending_keeps_unavailable_frame_warning(root, monkeypatch):
    write_run(root, screenshot="missing.png")
    draft = report.prepare()
    assert draft.frames_unavailable and not draft.frames
    use_session(monkeypatch, Session([requests.Timeout()]))
    with pytest.raises(report.ReportProblem):
        report.submit(draft, include_frames=False, note="retry")
    resumed = report.prepare()
    assert resumed.pending and resumed.frames_unavailable and not resumed.frames

    # 旧版待发包没有记录截图是否缺失，仍然可以继续提交。
    path = report._folder(RID) / "pending.json"
    pending = json.loads(path.read_bytes())
    del pending["frames_unavailable"]
    path.write_text(json.dumps(pending), encoding="utf-8")
    legacy = report.prepare()
    assert legacy.pending and not legacy.frames_unavailable


@pytest.mark.parametrize("include_frames", [True, False])
def test_pending_partial_preview_respects_the_attachment_choice(root, monkeypatch, include_frames):
    write_run(root, frames=[{"file": screenshot(root)}], screenshot="missing.png")
    draft = report.prepare()
    assert len(draft.frames) == 1 and draft.frames_unavailable
    use_session(monkeypatch, Session([requests.Timeout()]))
    with pytest.raises(report.ReportProblem) as error:
        report.submit(draft, include_frames=include_frames, note="retry")
    assert error.value.kind == "network"
    resumed = report.prepare()
    assert resumed.pending.include_frames is include_frames
    assert bool(resumed.frames) is include_frames
    assert resumed.frames_unavailable is include_frames


def test_pending_keeps_frame_time_and_original_no_frame_choice(root, monkeypatch):
    write_run(root, frames=[{"file": screenshot(root), "time": "2026-12-07T12:00:00+08:00", "step": "daily", "error": "timeout", "kind": "step"}])
    draft = report.prepare()
    package(draft)
    resumed = report.prepare()
    assert resumed.frames[0].time == draft.frames[0].time
    # 覆盖为一份不附图的包后，恢复提交不能被新的 include_frames=True 改写。
    folder = report._folder(RID)
    import shutil
    shutil.rmtree(folder)
    draft = report.prepare()
    use_session(monkeypatch, Session([requests.Timeout()]))
    with pytest.raises(report.ReportProblem):
        report.submit(draft, include_frames=False, note="without frames")
    resumed = report.prepare()
    assert resumed.pending.include_frames is False and resumed.frames == []
    session = use_session(monkeypatch, Session([Response(201, accepted("meta", "log"))], [Response(204)] * 2))
    report.submit(resumed, include_frames=True, note="changed")
    body = json.loads(session.calls[0][2]["data"])
    assert [part["name"] for part in body["parts"]] == ["meta", "log"]
    assert body["note"] == "without frames"


def test_log_budget_stops_at_256kb(root, monkeypatch):
    write_run(root, log="x" * (9 * 1024 * 1024))
    calls = []
    def compressed(text, **kwargs):
        calls.append(len(text))
        return b"x" * (report.MAX_PART_BYTES + 1)
    monkeypatch.setattr(report.gzip, "compress", compressed)
    with pytest.raises(report.ReportProblem) as exc:
        package(report.prepare())
    assert exc.value.detail == "log_too_large"
    assert calls[-1] <= 256 * 1024 and len(calls) == 4


@pytest.mark.parametrize("response,kind", [(Response(503, {"error": "paused"}), "closed"),
    (Response(429, {"error": "quota"}), "limit"), (requests.ConnectionError(), "network")])
def test_upload_failures_keep_package_and_do_not_mark_sent(root, monkeypatch, response, kind):
    write_run(root)
    use_session(monkeypatch, Session([Response(201, accepted("meta", "log"))], [response]))
    with pytest.raises(report.ReportProblem) as exc:
        report.submit(report.prepare(), include_frames=False, note="")
    assert exc.value.kind == kind and report.sent_code(RID) is None
    assert (report._folder(RID) / "pending.json").is_file()


def test_token_refresh_can_return_complete(root, monkeypatch):
    write_run(root)
    session = use_session(monkeypatch, Session([Response(201, accepted("meta")),
        Response(200, accepted(status="complete"))], [Response(401, {"error": "upload_expired"})]))
    result = report.submit(report.prepare(), include_frames=False, note="")
    assert result.already and len(session.calls) == 3


def test_proxy_mapping_is_reused(root, monkeypatch):
    write_run(root)
    from module.update import download_proxy
    proxies = {"http": "http://proxy.invalid:1234", "https": "http://proxy.invalid:1234"}
    monkeypatch.setattr(download_proxy, "get_update_download_requests_proxies", lambda: proxies)
    session = use_session(monkeypatch, Session([Response(200, accepted(status="complete"))]))
    report.submit(report.prepare(), include_frames=False, note="")
    assert session.proxies == proxies


@pytest.mark.parametrize("bundle,expected", [("com.miHoYo.hkrpg", "cn"), ("com.HoYoverse.hkrpgoversea", "global"),
                                             (None, "unknown")])
def test_playcover_game_client_follows_detected_bundle(root, monkeypatch, bundle, expected):
    from module.game import playcover
    from module.game.playcover_transport import PlayCoverError

    def resolve():
        if bundle is None:
            raise PlayCoverError("game_ambiguous", "两个都装了")
        return bundle
    monkeypatch.setattr(playcover, "resolve_game_bundle", resolve)
    assert report._game_client(Config(), "playcover") == expected
