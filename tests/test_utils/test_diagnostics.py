"""以实际 ZIP 内容验证排查包的隐私边界和运行记录关联。"""
from io import BytesIO
import json
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import Mock
import zipfile

import pytest
from PIL import Image

from utils import data_backup, diagnostic_screenshot, paths, runs


RID = "20261206-120000-aaaa"


@pytest.fixture
def root(tmp_path, monkeypatch):
    layout = paths.select(tmp_path)
    monkeypatch.setattr(paths, "_layout", layout)
    monkeypatch.setattr(runs, "_current_session", None)
    monkeypatch.setenv(runs.CONTROL_FILE_ENV, str(tmp_path / "control"))
    (layout.root / "logs/runs").mkdir(parents=True)
    (layout.root / "logs/screenshots").mkdir()
    monkeypatch.setattr(diagnostic_screenshot, "_local_ocr", lambda image: [line("Retry")])
    return layout.root


def line(text, top=250):
    return ([[150, top], [500, top], [500, top + 30], [150, top + 30]], (text, .99))


def run(root, rid=RID, *, log="test", status="failed", **fields):
    base = root / "logs/runs" / rid
    base.with_suffix(".log").write_text(log, encoding="utf-8")
    base.with_suffix(".json").write_text(json.dumps(dict(run_id=rid, status=status, **fields)), encoding="utf-8")


def shot(root, name="error_2026-12-06_12-00-00.png"):
    source = root / "logs/screenshots" / name
    image = Image.new("RGB", (640, 360), "white")
    image.putpixel((320, 175), (20, 30, 40))
    image.save(source)
    return str(source)


def export(root, *, skipped=None):
    target = root.parent / "diagnostics.zip"
    count = data_backup.diagnostics(target)
    if skipped is not None:
        assert count == skipped
    with zipfile.ZipFile(target) as archive:
        assert archive.testzip() is None
        return {name: archive.read(name) for name in archive.namelist()}


@pytest.mark.parametrize("variants", [("mobile",), ("infer",), ("mobile", "infer"), ()])
def test_offline_ocr_uses_packaged_or_source_models(tmp_path, monkeypatch, variants):
    models = tmp_path / "models"
    models.mkdir()
    stems = {"Det": "ch_PP-OCRv4_det", "Rec": "ch_PP-OCRv4_rec", "Cls": "ch_ppocr_mobile_v2.0_cls"}
    for variant in variants:
        for stem in stems.values():
            (models / f"{stem}_{variant}.onnx").touch()
    # 模型不完整时不能让 RapidOCR 自行联网补齐。
    if not variants:
        (models / "ch_PP-OCRv4_det_mobile.onnx").touch()
    engine = Mock()
    engine.return_value.return_value.to_json.return_value = [{"box": [], "txt": "Retry", "score": .99}]
    monkeypatch.setitem(sys.modules, "rapidocr", SimpleNamespace(__file__=str(tmp_path / "__init__.py"), RapidOCR=engine))
    lines = diagnostic_screenshot._local_ocr(Image.new("RGB", (640, 360)))
    if not variants:
        assert lines is None
        engine.assert_not_called()
        return
    assert lines == [([], ("Retry", .99))]
    params = engine.call_args.kwargs["params"]
    for key, stem in stems.items():
        assert Path(params[f"{key}.model_path"]) == models / f"{stem}_{variants[0]}.onnx"


@pytest.mark.parametrize("label,fields", [
    ("账号登录", {}), ("Username", {}), ("Sign in", {}), ("ログイン", {}), ("로그인", {}),
    ("Retry", {"error": "尝试自动登录失败"}), ("Retry", {"reason": "account_switch_failed"}),
    ("Retry", {"login_required": "cloud"}), ("Retry", {"reason": "account_verification"}),
    ("Retry", {"task": "redemption"}), ("兑换码", {}),
])
def test_login_redaction_includes_separate_input_and_ocr_logs(root, monkeypatch, label, fields):
    monkeypatch.setattr(diagnostic_screenshot, "_local_ocr", lambda image: [
        line(label, 105), line("UserTest97", 165)])
    run(root, screenshot=shot(root), log="OCR识别结果: ['UserTest97']\nOCR文本已替换: UserTest97\nRetry", **fields)
    result = export(root)
    assert b"UserTest97" not in result[RID + ".log"] and b"Retry" in result[RID + ".log"]
    report = json.loads(result[RID + ".json"])
    assert report["screenshot_status"] == "pixelated"
    with Image.open(BytesIO(result[report["screenshot"]])) as image:
        assert image.getpixel((320, 175)) == image.getpixel((321, 175))


def test_codes_and_serial_are_masked_but_task_status_and_error_code_survive(root):
    (root / paths.CONFIG).write_text(
        "scheduled_tasks: [{name: daily}, {name: failed}, {name: child_failed}, {name: '4871'}]\n"
        "redemption_code: [PrivateNewCode]\nalready_used_codes: ['global:UsedGiftCode']\nadb_serial: null\n",
        encoding="utf-8")
    lines = ["开始使用兑换码: NoLongerConfigured (1/1)", "PrivateNewCode UsedGiftCode",
             "ADB 设备：ZXDEMO42 · ZXDEMO42 · Android 15（API 35）",
             "ADB device: ZXDEMO42 · Pixel · Android 14", "ADB 裝置 ZXDEMO42 的狀態為 offline",
             "ADB デバイス ZXDEMO42 の状態は offline です。", "ADB 기기 ZXDEMO42의 상태는 offline입니다."]
    run(root, log="\n".join(lines), task="daily", reason="child_failed", exit_code=1,
        error="ADB 设备 ZXDEMO42 的状态为 unauthorized，PrivateNewCode", plan=["daily"],
        steps=[{"id": "daily", "status": "failed", "error": "UsedGiftCode"}])
    (root / "logs/desktop-twin.log").write_text("RDP 4871 | OnDisconnected=4871", encoding="utf-8")
    items = export(root)
    text = b"\n".join(items.values())
    for value in (b"PrivateNewCode", b"UsedGiftCode", b"NoLongerConfigured", b"ZXDEMO42"):
        assert value not in text
    assert b"Android 15" in text and b"unauthorized" in text and b"RDP 4871" in text
    report = json.loads(items[RID + ".json"])
    assert report["status"] == "failed" and report["task"] == "daily" and report["reason"] == "child_failed"
    assert report["exit_code"] == 1 and report["plan"] == ["daily"]
    assert report["steps"][0]["id"] == "daily" and report["steps"][0]["status"] == "failed"


def test_rotations_are_limited_and_use_the_same_filter(root):
    for name in ("config_diag", "desktop-twin", "crash"):
        for suffix in ("", ".1", ".2"):
            (root / f"logs/{name}{suffix}.log").write_text(
                "diagnostic\n    raw-source-line\npassword=private-pass\n", encoding="utf-8")
    items = export(root)
    for name in ("config_diag", "desktop-twin", "crash"):
        assert f"{name}.2.log" not in items
        assert b"diagnostic" in items[f"{name}.1.log"]
        assert b"private-pass" not in items[f"{name}.1.log"]
        if name != "desktop-twin":
            assert b"raw-source-line" not in items[f"{name}.1.log"]


def test_user_names_cannot_disable_credential_filter_or_rename_settings(root):
    (root / paths.CONFIG).write_text(
        "scheduled_tasks: [{name: password}, {name: token}, {name: daily}, {name: auth}, {name: mirrorchyan_cdk}]\n"
        "daily_enable: true\nnotes: 'password=DemoPrivateText'\n", encoding="utf-8")
    run(root, log="password=DemoPrivateText\napi_token=DemoPrivateTokenValue\nauth=DemoPrivateAuth\n"
                  "mirrorchyan_cdk: DemoPrivateCDK",
        error='{"token": "DemoPrivateText"}')
    items = export(root)
    assert b"DemoPrivate" not in b"".join(items.values())
    assert b"daily_enable" in items[paths.CONFIG]


def test_historical_redemption_summary_hides_codes_even_if_configuration_changed(root):
    body = "内容: 成功使用了2个兑换码: \nOrphanCodeA\nOrphanCodeB\nretry later"
    run(root, log=body + "\n成功使用了1个兑换码:\n12:00:00 | INFO | OrphanCodeC\n", error=body)
    items = export(root)
    for suffix in (".log", ".json"):
        assert b"OrphanCode" not in items[RID + suffix]
        assert b"retry later" in items[RID + suffix]


def test_saved_nonterminal_error_is_registered_to_its_run_and_step(root, monkeypatch):
    from module import automation
    from module.config import platform
    from utils.screenshot_util import save_error_screenshot

    monkeypatch.setattr(platform, "get_control_backend", lambda cfg: "local")
    from module.automation.screenshot import Screenshot

    monkeypatch.setattr(Screenshot, "get_window", lambda title: True)
    image = Image.new("RGB", (640, 360), "white")
    image.putpixel((320, 175), (20, 30, 40))
    monkeypatch.setattr(automation, "auto", SimpleNamespace(
        window_title="test", input_handler=None, take_screenshot=lambda: None, screenshot=image))
    session = runs.RunSession.begin(run_id=RID, task="main", capture=False)
    session.update_record(current_step="weekly_currencywars")
    path = save_error_screenshot(Mock())
    assert path and Path(path).is_file()
    session.update_record(current_step=None)
    session.finish(runs.EXIT_FAILED)
    record = runs.load_run(RID)
    assert record["screenshot"] == path and record["screenshot_step"] == "weekly_currencywars"
    items = export(root)
    report = json.loads(items[RID + ".json"])
    assert report["screenshot"] in items and report["screenshot_step"] == "weekly_currencywars"


@pytest.mark.parametrize("status", ["running", "failed"])
def test_failed_loop_round_has_its_own_evidence(root, status):
    old = "20261205-120000-bbbb"
    run(root, old)
    run(root, status=status, last_failed_round={"error": "parse timeout", "screenshot": shot(root), "args": "private"})
    items = export(root)
    report = json.loads(items[RID + ".json"])
    assert report["status"] == status and report["screenshot"] is None
    prior = report["last_failed_round"]
    assert prior["screenshot"] in items and prior["error"] == "parse timeout" and "args" not in prior
    if status == "running":
        assert old + ".json" in items


@pytest.mark.parametrize("status", ["running", "stopped"])
@pytest.mark.parametrize("failure_after_loop", [False, True])
def test_loop_evidence_survives_later_tasks(root, status, failure_after_loop):
    previous = "20261204-120000-1111"
    failed = "20261207-120000-2222" if failure_after_loop else "20261205-120000-2222"
    latest = "20261208-120000-3333"
    run(root, previous, status="stopped", last_failed_round={"error": "older round"})
    run(root, RID, status=status, log="loop timeout former-user", account={"name": "former-user"},
        last_failed_round={"error": "timeout former-user", "screenshot": shot(root)})
    run(root, failed, log="independent failure")
    run(root, latest, status="success", log="latest success")

    items = export(root)
    assert items[latest + ".log"] == b"latest success"
    assert items[failed + ".log"] == b"independent failure" and failed + ".json" in items
    assert items[RID + ".log"] == b"loop timeout ***"
    report = json.loads(items[RID + ".json"])
    assert report["status"] == status and report["log_file"] == RID + ".log"
    assert report["screenshot"] is None
    last = report["last_failed_round"]
    assert last["error"] == "timeout ***" and last["screenshot"] in items
    assert not any(name.startswith(previous) for name in items)


def test_loop_report_survives_missing_log_and_invalid_newer_round(root):
    run(root, status="stopped", last_failed_round={"error": "game unavailable", "screenshot": shot(root)})
    (root / "logs/runs" / (RID + ".log")).unlink()
    run(root, "20261206-120001-1111", status="success", last_failed_round={})
    items = export(root)
    report = json.loads(items[RID + ".json"])
    assert report["log_file"] is None and report["last_failed_round"]["screenshot"] in items
    assert "20261206-120001-1111.json" not in items


@pytest.mark.parametrize("suffix", ["0001", "ffff"])
def test_parent_order_cannot_hide_failed_child(root, suffix):
    child = RID[:-4] + suffix
    run(root, rotation={"accounts": [{"status": "failed", "name": "private-user", "run_id": child}]})
    run(root, child, parent_run_id=RID, screenshot=shot(root), log="child evidence private-user")
    items = export(root)
    assert child + ".png" in items and b"child evidence" in items[child + ".log"]
    report = json.loads(items[child + ".json"])
    assert report["parent_run_id"] == RID and report["screenshot"] in items
    assert json.loads(items[RID + ".json"])["rotation"]["accounts"] == [{"run_id": child, "status": "failed"}]
    assert b"private-user" not in items[child + ".log"]


@pytest.mark.parametrize(("outcome", "reason", "status"), [
    ("timeout", "account_timeout", "stopped"),
    ("timeout", "account_timeout", "running"),
    ("failed", "child_crashed", "running"),
])
def test_rotation_failure_preserves_child_log_after_later_success(root, outcome, reason, status):
    first, child, later = ("20261206-120001-1111", "20261206-120002-2222", "20261206-120003-3333")
    run(root, rotation={"accounts": [
        {"run_id": first, "status": "failed"},
        {"run_id": child, "status": outcome, "reason": reason, "name": "former-user"},
        {"run_id": later, "status": "success"},
    ]})
    run(root, first, parent_run_id=RID)
    run(root, child, parent_run_id=RID, status=status, log="child diagnostic former-user")
    run(root, later, parent_run_id=RID, status="success")
    items = export(root)
    assert first + ".log" not in items and later + ".log" in items
    assert items[child + ".log"] == b"child diagnostic ***"
    assert json.loads(items[child + ".json"])["status"] == status
    row = json.loads(items[RID + ".json"])["rotation"]["accounts"][1]
    assert row == {"run_id": child, "status": outcome, "reason": reason}


@pytest.mark.parametrize(("outcome", "status", "parent"), [
    ("stopped", "stopped", RID), ("skipped", "failed", RID), ("timeout", "running", "20261201-000001-aaaa"),
])
def test_rotation_does_not_collect_cancelled_or_unrelated_child(root, outcome, status, parent):
    child = "20261206-120001-1111"
    run(root, status="stopped" if outcome == "stopped" else "failed",
        rotation={"accounts": [{"run_id": child, "status": outcome}]})
    run(root, child, status=status, parent_run_id=parent)
    run(root, "20261206-120010-2222", status="success")
    items = export(root)
    assert child + ".log" not in items and child + ".json" not in items


def test_migrated_screenshot_is_read_only_from_current_logs(root):
    current = Path(shot(root))
    legacy = root.parent / "logs/screenshots" / current.name
    run(root, screenshot=str(legacy))
    assert RID + ".png" in export(root)
    current.unlink()
    legacy.parent.mkdir(parents=True)
    Image.new("RGB", (640, 360), "blue").save(legacy)
    assert RID + ".png" not in export(root)


def test_old_failure_uses_only_an_unambiguous_save_message_from_its_log(root):
    path = shot(root)
    another = shot(root, "error_2026-12-06_12-00-01.png")
    line = f"2026-12-06 12:00:00,123 | INFO | 错误截图已保存: {path}\n"
    run(root, log=line)
    assert RID + ".png" in export(root)
    for log in (f"任意消息: {path}", line + f"错误截图已保存: {another}", "错误截图已保存: ../" + Path(path).name):
        run(root, log=log)
        assert RID + ".png" not in export(root)


def test_recovered_step_does_not_contribute_screenshot_to_later_failure(root, monkeypatch):
    from utils import screenshot_util

    monkeypatch.setattr(screenshot_util, "save_error_screenshot", Mock(return_value=None))
    session = runs.RunSession.begin(run_id=RID, task="main", capture=False)
    runs.observe_step("daily", lambda: runs.register_failure_screenshot(shot(root)))()
    assert runs.observe_step("power", lambda: False)() is False
    session.finish(runs.EXIT_FAILED)
    assert not runs.load_run(RID)["screenshot"]
    assert RID + ".png" not in export(root)


def test_frames_are_exported_redacted_and_share_the_latest_screenshot(root):
    first, second, latest = (shot(root, f"error_frame-{i}.png") for i in range(3))
    run(root, screenshot=latest, screenshot_step="power", account={"name": "former-user"}, frames=[
        {"file": first, "step": "daily", "time": "2026-12-06T12:00:00+08:00", "kind": "step",
         "error": "识别失败 former-user UID 123456789", "private": "private-field"},
        {"file": second, "step": None, "time": "2026-12-06T12:01:00+08:00", "kind": "task", "error": "待核对"},
        {"file": latest, "step": "power", "time": "2026-12-06T12:02:00+08:00", "kind": "exception", "error": "超时"},
    ])
    items = export(root)
    frames = json.loads(items[RID + ".json"])["frames"]
    assert [frame["screenshot"] for frame in frames] == [RID + ".frame-1.png", RID + ".frame-2.png", RID + ".png"]
    assert RID + ".frame-3.png" not in items
    assert all(frame["screenshot_status"] in ("masked", "pixelated") for frame in frames)
    assert frames[0]["step"] == "daily" and frames[1]["step"] is None
    assert "former-user" not in frames[0]["error"] and "123456789" not in frames[0]["error"]
    assert all("file" not in frame and "private" not in frame for frame in frames)
    assert first.encode() not in items[RID + ".json"]
    assert len([name for name in items if name.endswith(".png")]) == 3


def test_last_failed_round_frames_are_exported_and_missing_images_are_described(root):
    first, latest = (shot(root, f"error_loop-{i}.png") for i in range(2))
    run(root, status="running", frames=[], last_failed_round={"error": "识别失败", "screenshot": latest, "frames": [
        {"file": first, "step": "daily", "time": "2026-12-06T12:00:00+08:00", "error": "账号登录失败", "kind": "step"},
        {"file": latest, "step": "power", "time": "2026-12-06T12:01:00+08:00", "error": "超时", "kind": "recovery"},
        {"file": "../outside.png", "step": None, "time": "2026-12-06T12:02:00+08:00", "error": "无图", "kind": "task"},
    ]})
    items = export(root, skipped=1)
    last = json.loads(items[RID + ".json"])["last_failed_round"]
    first_frame, latest_frame, missing = last["frames"]
    assert first_frame["screenshot"] == RID + ".last-failed-round.frame-1.png"
    assert first_frame["screenshot_status"] == "pixelated"
    assert latest_frame["screenshot"] == last["screenshot"] == RID + ".last-failed-round.png"
    assert missing["screenshot"] is None and missing["screenshot_status"] == "unavailable"
    assert len([name for name in items if name.endswith(".png")]) == 2


def test_latest_frames_login_error_controls_redaction_of_shared_image(root):
    path = shot(root)
    run(root, screenshot=path, error="本次运行失败", frames=[
        {"file": path, "step": "daily", "time": "2026-12-06T12:00:00+08:00",
         "kind": "step", "error": "账号登录失败"},
    ])
    items = export(root)
    report = json.loads(items[RID + ".json"])
    assert report["screenshot_status"] == "pixelated"
    assert report["frames"][0]["screenshot"] == report["screenshot"]
    assert report["frames"][0]["screenshot_status"] == "pixelated"
