import json
import os
from pathlib import Path
from types import SimpleNamespace
import zipfile

import pytest
from ruamel.yaml import YAML

from utils import data_backup as data, data_migration, paths
from module.settings_registry import SETTINGS, Scope


@pytest.fixture
def current(tmp_path, monkeypatch):
    layout = paths.select(tmp_path / "app", tmp_path / "personal")
    layout.root.mkdir()
    monkeypatch.setattr(paths, "_layout", layout)
    monkeypatch.setattr(data_migration, "_in_container", lambda: False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "local"))
    monkeypatch.setenv(paths.SESSION_ENV, "")
    monkeypatch.setenv("M7A_DATA_DIR", "")
    monkeypatch.setattr(data_migration, "result", {})
    monkeypatch.setenv(paths.RECOVERY_ENV, "")
    return layout


def write(root, name, value):
    file = root / name
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_bytes(value)
    return file


def package(file, files):
    with zipfile.ZipFile(file, "w") as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    return file


OLD = {paths.CONFIG: b"value: old\n", "accounts/1.name": b"first", "gacha/warp.json": b"old"}
NEW = {paths.CONFIG: b"value: new\n", "accounts/1.name": b"second", "workflows/.current": b"flow"}


def snapshot(current):
    return {name: file.read_bytes() for name, file in data.members_of(data._items(current))}


def test_backup_restore_exact_and_auto_backup(current, tmp_path):
    for name, content in OLD.items():
        write(current.root, name, content)
    for noise in ("logs/debug.log", "browser/Chrome/session", "screenshots/s.png", "cache/tmp"):
        write(current.root, noise, b"private")
    archive = tmp_path / "backup.zip"
    data.backup(archive)
    with zipfile.ZipFile(archive) as z:
        assert set(z.namelist()) == OLD.keys()
    auto = data.restore(package(tmp_path / "new.zip", NEW))
    assert snapshot(current) == NEW
    assert auto.parent == current.storage / "backup"
    with zipfile.ZipFile(auto) as z:
        assert {name: z.read(name) for name in z.namelist()} == OLD
    assert (current.root / "browser/Chrome/session").read_bytes() == b"private"


@pytest.mark.parametrize("layout", ["legacy", "userdata", "direct"])
def test_import_keeps_unrelated_files(current, tmp_path, layout):
    install = tmp_path / "source"
    root = install / "userdata" if layout != "legacy" else install
    for name, content in NEW.items():
        relative = name
        if layout == "legacy":
            relative = name.replace("accounts/", "settings/accounts/").replace("workflows/", "config/workflows/")
        write(root, relative, content)
    write(current.root, "accounts/existing.name", b"keep me")
    if layout == "legacy":
        write(root, "3rdparty/Fhoe-Rail/config.json", b"external")
    auto = data.import_folder(root if layout == "direct" else install)
    assert auto.is_file()
    assert all((current.root / n).read_bytes() == v for n, v in NEW.items())
    assert (current.root / "accounts/existing.name").read_bytes() == b"keep me"
    if layout == "legacy":
        assert (current.root / "external/fight/config.json").read_bytes() == b"external"
    assert root.is_dir() and (root / paths.CONFIG).is_file()


@pytest.mark.parametrize("operation", ["restore", "import"])
@pytest.mark.parametrize("failure", ["write_zip", "stage", "journal", "first", "middle", "last", "verify"])
def test_failure_at_restore_steps(current, tmp_path, monkeypatch, operation, failure):
    for name, content in OLD.items():
        write(current.root, name, content)
    source = tmp_path / "other" / "userdata"
    for name, content in NEW.items():
        write(source, name, content)
    archive = package(tmp_path / "new.zip", NEW)
    method, fail_at = {
        "write_zip": ("write_zip", 1), "stage": ("_extract" if operation == "restore" else "_import", 1),
        "journal": ("atomic_json", 2), "first": ("_install_file", 1), "middle": ("_install_file", 2),
        "last": ("_install_file", 3), "verify": ("file_hash", 5 if operation == "restore" else 11),
    }[failure]
    calls = 0
    original = getattr(data, method)

    def fail(*args):
        nonlocal calls
        calls += 1
        if calls == fail_at:
            raise OSError("模拟磁盘写入失败")
        return original(*args)

    monkeypatch.setattr(data, method, fail)
    with pytest.raises(OSError):
        if operation == "restore":
            data.restore(archive)
        else:
            data.import_folder(source.parent)
    assert snapshot(current) == OLD
    assert not (current.storage / "backup" / data.RESTORE_RECORD).exists()


def test_interrupted_restore_recovered_before_entry_reads_config(current, tmp_path, monkeypatch):
    monkeypatch.setattr(data_migration, "sys", SimpleNamespace(platform="win32"))
    for name, value in OLD.items():
        write(current.root, name, value)
    archive = package(tmp_path / "new.zip", NEW)
    original = data._install_file

    def interrupt(target, stream):
        original(target, stream)
        raise KeyboardInterrupt

    with monkeypatch.context() as patch:
        patch.setattr(data, "_install_file", interrupt)
        with pytest.raises(KeyboardInterrupt):
            data.restore(archive)
    assert (current.storage / "backup" / data.RESTORE_RECORD).exists()
    data_migration.initialize(current.install, override=current.root)
    assert snapshot(current) == OLD


@pytest.mark.parametrize("platform", ["linux", "darwin"])
@pytest.mark.parametrize("operation", ["restore", "import"])
def test_non_windows_finishes_interrupted_restore_only_on_user_action(current, tmp_path, monkeypatch, platform, operation):
    monkeypatch.setattr(data_migration, "sys", SimpleNamespace(platform=platform))
    old, changed = b"value: old\n", b"value: changed\n"
    config = write(current.root, paths.CONFIG, old)
    backup = tmp_path / "settings.zip"
    data.backup(backup)
    report = tmp_path / "diagnostics.zip"
    data.diagnostics(report)
    with zipfile.ZipFile(report) as archive:
        assert archive.namelist() == [paths.CONFIG]
    config.write_bytes(changed)
    install_file = data._install_file

    def interrupt(target, stream):
        install_file(target, stream)
        raise KeyboardInterrupt

    with monkeypatch.context() as patch:
        patch.setattr(data, "_install_file", interrupt)
        with pytest.raises(KeyboardInterrupt):
            data.restore(backup)
    record = current.storage / "backup" / data.RESTORE_RECORD
    journal = record.read_bytes()
    assert data_migration.initialize(current.install, override=current.root)["status"] == "recovery_pending"
    assert os.getenv(paths.RECOVERY_ENV) == "1"
    assert config.read_bytes() == old and record.read_bytes() == journal
    if operation == "restore":
        auto = data.restore(backup)
    else:
        source = tmp_path / "old-install"
        write(source, paths.CONFIG, old)
        auto = data.import_folder(source)
    with zipfile.ZipFile(auto) as archive:
        assert archive.read(paths.CONFIG) == changed  # Finished undo before backing up for the new operation.
    assert config.read_bytes() == old and not record.exists()


@pytest.mark.parametrize("holder", ["active.json", "20261123-123456-abcd.json"])
def test_active_or_idle_task_refuses_both_operations(current, tmp_path, holder):
    write(current.root, "logs/runs/" + holder, json.dumps({"pid": os.getpid(), "status": "running"}).encode())
    for action in (data.restore, data.import_folder):
        with pytest.raises(data.TaskRunningError):
            action(tmp_path)
    assert not (current.root / "backup").exists()


def test_diagnostics_redacts_registered_and_nested_secrets(current, tmp_path):
    keys = [k for s in SETTINGS for k in s.keys if s.key_scope(k) == Scope.SECRET]
    config = {key: "private-" + str(i) + "-value" for i, key in enumerate(keys)}
    config["description"] = "copy: " + config[keys[0]]
    config["nested"] = [{"userPassword": "nested-private", "webhook": ["web-private"], "theme": "light"}]
    secrets = [config[k] for k in keys] + ["nested-private", "web-private"]
    with current.path(paths.CONFIG).open("w", encoding="utf8") as f:
        YAML().dump(config, f)
    for noise in ("accounts/123.acc", paths.COOKIES, "browser/Chrome/cookie"):
        write(current.root, noise, b"do not send")
    write(current.root, "logs/runs/20261001-010203-aaaa.log", b"old log")
    last = "20261001-020203-bbbb.log"
    write(current.root, "logs/runs/" + last,
          ("task completed\n" + "\n".join(secrets) + "\nhttps://push.invalid/private-address\nAuthorization: Bearer hidden\n").encode())
    file = tmp_path / "support.zip"
    data.diagnostics(file)
    with zipfile.ZipFile(file) as archive:
        assert set(archive.namelist()) == {paths.CONFIG, last}
        output = (archive.read(last) + archive.read(paths.CONFIG)).decode()
        assert "task completed" in output and "light" in output
        assert all(value not in output for value in [*secrets, "hidden", "do not send", "old log", "private-address"])


def test_twin_diagnostics_scrubs_secrets_and_preserves_last_task(current, tmp_path):
    write(current.root, paths.CONFIG, b"token: private-value\n")
    task = "20261001-020203-bbbb.log"
    write(current.root, "logs/runs/" + task, b"last task")
    write(current.root, "logs/desktop-twin.log",
          b"RDP 4871\nprivate-value\nhttps://example.invalid/private-link\npassword=private-text\n")
    write(current.root, "logs/desktop-twin.1.log", b"previous rotation")
    write(current.root, "logs/other.log", b"unrelated")
    report = tmp_path / "support.zip"
    data.diagnostics(report)
    with zipfile.ZipFile(report) as archive:
        assert set(archive.namelist()) == {paths.CONFIG, task, "desktop-twin.log", "desktop-twin.1.log"}
        assert archive.read("desktop-twin.1.log") == b"previous rotation"
        assert archive.read(task) == b"last task"
        twin = archive.read("desktop-twin.log")
        assert b"RDP 4871" in twin and b"private" not in twin


def test_twin_log_link_is_not_exported(current, tmp_path, monkeypatch):
    twin = write(current.root, "logs/desktop-twin.log", b"unrelated")
    monkeypatch.setattr(data, "linked", lambda path: path == twin)
    with pytest.raises(ValueError, match="运行日志路径是链接"):
        data.diagnostics(tmp_path / "support.zip")


def test_diagnostics_matches_latest_failure_and_redacts_every_artifact(current, tmp_path, monkeypatch):
    from PIL import Image, PngImagePlugin
    from utils import diagnostic_screenshot

    last = "20261206-150000-0001"
    failed = "20261206-140000-0002"
    old = "20261205-120000-0003"
    root = current.root
    write(root, paths.CONFIG, b"github_token: secret-from-config\nadb_serial: private-device\n"
                              b"hotkey_interact: f\nnotify_qmsg_qq: '1234567'\n"
                              b"scheduled_tasks: [{name: private-job, program: self, args: daily}]\n")
    private = ("UID 100937547 13812345678 private@example.com former-player private-device "
               "secret-from-config 192.168.1.2:5555 https://host.invalid/private-url "
               "C:\\Users\\private-user\\M7A\\app.py")
    for rid, status in ((old, "failed"), (last, "success"), ("20261206-143000-0004", "stopped")):
        write(root, f"logs/runs/{rid}.json", json.dumps({"run_id": rid, "status": status}).encode())
        write(root, f"logs/runs/{rid}.log", f"{status} {private}\n".encode())
    write(root, "logs/runs/20261206-145000-0005.json", b"broken json")
    write(root, "logs/runs/20261206-145500-0006.json", b'{"status":"failed","run_id":"mismatch"}')
    write(root, "logs/config_diag.log", f"config loaded {private}\n    private-continuation\n".encode())
    write(root, "logs/crash.log", (f"Traceback {private}\nAuthorization: Bearer private-auth\n"
                                   '  File "D:\\private-folder\\app.py", line 31\n'
                                   '{"username": "private-name"}\n').encode())
    write(root, "logs/desktop-twin.log", b"RDP 4871\n")
    write(root, f"logs/runs/{failed}.log", f"failed task {private}\n".encode())
    shot = root / "logs/screenshots/private-filename.png"
    shot.parent.mkdir()
    metadata = PngImagePlugin.PngInfo()
    metadata.add_text("Comment", "private-comment")
    Image.new("RGB", (1280, 720), "white").save(shot, pnginfo=metadata)
    original = shot.read_bytes()
    monkeypatch.setattr(diagnostic_screenshot, "_local_ocr", lambda _image: [
        ([[300, 300], [470, 300], [470, 330], [300, 330]], ("former-player", 0.95)),
        ([[500, 400], [655, 400], [655, 430], [500, 430]], ("private@example.com", 0.99)),
    ])
    record = {"run_id": failed, "status": "failed", "task": "daily", "error": f"timeout {private}",
              "args": ["--another-flag", "private-argument"], "account": {"name": "former-player", "uid": "100937547"},
              "plan": ["daily", {"extra": "private-data"}],
              "steps": [{"id": "daily", "status": "failed", "seconds": 12, "unknown": "private-extra"}],
              "rotation": {"accounts": [{"uid": "100937547", "name": "former-player", "status": "failed"}]},
              "screenshot": str(shot), "log_file": str(tmp_path / "private.log"), "control_file": "private-file"}
    record_path = write(root, f"logs/runs/{failed}.json", json.dumps(record).encode())
    report = tmp_path / "support.zip"
    data.diagnostics(report)
    with zipfile.ZipFile(report) as archive:
        assert set(archive.namelist()) == {paths.CONFIG, "desktop-twin.log", "config_diag.log", "crash.log",
                                         f"{last}.log", f"{failed}.log", f"{failed}.json", f"{failed}.png"}
        text = "\n".join(archive.read(name).decode() for name in archive.namelist() if not name.endswith(".png"))
        for value in ("private", "secret-from-config", "100937547", "13812345678", "192.168.1.2", "former-player", "1234567"):
            assert value not in text
        assert "config loaded" in text and "Traceback" in text and "failed task" in text
        assert 'app.py", line 31' in text and "hotkey_interact: f" in text
        clean = json.loads(archive.read(f"{failed}.json"))
        assert clean["status"] == "failed" and clean["task"] == "daily" and "timeout" in clean["error"]
        assert clean["plan"] == ["daily"]
        assert clean["steps"] == [{"id": "daily", "status": "failed", "seconds": 12}]
        assert clean["rotation"]["accounts"] == [{"status": "failed"}]
        assert clean["log_file"] == f"{failed}.log" and clean["screenshot"] == f"{failed}.png"
        with archive.open(clean["screenshot"]) as stream, Image.open(stream) as image:
            assert "Comment" not in image.info and image.getpixel((640, 360)) == (255, 255, 255)
            # 电脑版只遮左下的 UID 水印和 OCR 认出的账号文字，其他位置原样保留。
            for position in ((20, 700), (380, 310), (525, 411)):
                assert image.getpixel(position) == (0, 0, 0)
            for position in ((400, 700), (800, 35), (1200, 700)):
                assert image.getpixel(position) == (255, 255, 255)
    assert shot.read_bytes() == original and json.loads(record_path.read_bytes()) == record


@pytest.mark.parametrize(("layout", "black", "white"), [
    ("pc_1080", [(20, 700)], [(400, 700), (800, 35), (1200, 700)]),
    ("touch_720", [(20, 700), (400, 700), (800, 35)], [(1200, 700), (960, 360)]),
    (None, [(20, 700), (400, 700), (800, 35)], [(1200, 700), (960, 360)]),
])
def test_screenshot_masks_follow_the_ui_layout(tmp_path, monkeypatch, layout, black, white):
    from PIL import Image
    from utils import diagnostic_screenshot as shots

    monkeypatch.setattr(shots, "_local_ocr", lambda image: [
        ([[600, 300], [700, 300], [700, 330], [600, 330]], ("货币战争", 0.99))])
    Image.new("RGB", (1280, 720), "white").save(tmp_path / "error.png")
    output = tmp_path / "safe.png"
    assert shots.export_screenshot(tmp_path, "logs/screenshots/error.png", output, str, layout=layout) == "masked"
    with Image.open(output) as clean:
        assert [clean.getpixel(point) for point in black] == [(0, 0, 0)] * len(black)
        assert [clean.getpixel(point) for point in white] == [(255, 255, 255)] * len(white)


@pytest.mark.parametrize(("config", "layout"), [
    (None, "pc_1080"),
    (b"hotkey_interact: f\n", "pc_1080"),
    (b"control_backend: adb\n", "touch_720"),
    (b"control_backend: adb\nui_profile: pc_1080\n", "touch_720"),
    (b"ui_profile: touch_720\n", "touch_720"),
    (b"scheduled_tasks: [broken\n", None),
])
def test_diagnostic_context_reads_the_ui_layout(current, config, layout):
    if config is not None:
        write(current.root, paths.CONFIG, config)
    assert data.diagnostic_context().layout == layout


@pytest.mark.parametrize("mode", ["no_models", "ocr_error", "login"])
def test_screenshot_fallback_pixelates_and_covers_qr(tmp_path, monkeypatch, mode):
    import cv2
    from PIL import Image
    from utils import diagnostic_screenshot as shots

    def ocr(image):
        if mode == "ocr_error":
            raise RuntimeError("OCR unavailable")
        if mode == "login":
            return [([[10, 20], [50, 20], [50, 35], [10, 35]], ("验证码", 0.98))]
        return None

    monkeypatch.setattr(shots, "_local_ocr", ocr)
    class Detector:
        def detectMulti(self, image):
            return True, [[[100, 60], [130, 60], [130, 90], [100, 90]]]

    monkeypatch.setattr(cv2, "QRCodeDetector", Detector)
    image = Image.new("RGB", (320, 180), "white")
    image.putpixel((190, 85), (0, 0, 0))
    image.save(tmp_path / "error.png")
    output = tmp_path / "safe.png"
    assert shots.export_screenshot(tmp_path, "logs/screenshots/error.png", output, str) == "pixelated"
    with Image.open(output) as clean:
        assert clean.getpixel((190, 85)) == clean.getpixel((191, 85)) != (0, 0, 0)
        assert clean.getpixel((115, 75)) == (0, 0, 0)


@pytest.mark.parametrize("kind", ["missing", "damaged", "outside", "traversal", "linked", "mask_error"])
def test_latest_failed_run_only_once_and_never_copy_unsafe_screenshot(current, tmp_path, monkeypatch, kind):
    from PIL import Image
    from utils import diagnostic_screenshot as shots

    rid = "20261206-144444-abcd"
    source = current.root / "logs/screenshots/error.png"
    source.parent.mkdir(parents=True)
    Image.new("RGB", (120, 80), "red").save(source)
    if kind == "missing":
        source = source.with_name("does-not-exist.png")
    elif kind == "damaged":
        source.write_bytes(b"not an image")
    elif kind == "outside":
        source = tmp_path / "error.png"
        Image.new("RGB", (120, 80), "blue").save(source)
    elif kind == "traversal":
        source = source.parent / ".." / "screenshots" / source.name
    elif kind == "linked":
        monkeypatch.setattr(shots, "linked", lambda path: path == source)
    elif kind == "mask_error":
        monkeypatch.setattr(shots, "_mask", lambda *_: 1 / 0)
    write(current.root, f"logs/runs/{rid}.log", b"failed")
    write(current.root, f"logs/runs/{rid}.json", json.dumps({"status": "failed", "screenshot": str(source)}).encode())
    output = tmp_path / "report.zip"
    data.diagnostics(output)
    with zipfile.ZipFile(output) as archive:
        assert sorted(archive.namelist()) == sorted([paths.CONFIG, f"{rid}.log", f"{rid}.json"])
        record = json.loads(archive.read(f"{rid}.json"))
        assert record["screenshot"] is None and record["screenshot_status"] == "unavailable"


def test_failed_record_without_log_and_damaged_config_still_export(current, tmp_path):
    rid = "20261206-155555-abcd"
    write(current.root, paths.CONFIG, b"token: [secret-unfinished\n")
    write(current.root, "logs/config_diag.log", b"parser error\n    secret-unfinished\n")
    write(current.root, "logs/runs/20261206-150000-aaaa.log", b"earlier")
    write(current.root, f"logs/runs/{rid}.json", b'{"status":"failed","reason":"child_crashed"}')
    report = tmp_path / "support.zip"
    data.diagnostics(report)
    with zipfile.ZipFile(report) as archive:
        assert b"secret-unfinished" not in b"".join(archive.read(name) for name in archive.namelist())
        assert b"parser error" in archive.read("config_diag.log")
        record = json.loads(archive.read(f"{rid}.json"))
        assert record["log_file"] is None and record["reason"] == "child_crashed"
        assert record["screenshot"] is None and archive.read("20261206-150000-aaaa.log") == b"earlier"


def test_diagnostics_scrubs_custom_text_and_tolerates_log_rotation(current, tmp_path, monkeypatch):
    rid = "20261206-161616-abcd"
    write(current.root, paths.CONFIG, b"notes: 'Authorization: Bearer private-auth'\n"
                                      b"contact: 13812345678\nmapping: {private@example.com: true}\n")
    write(current.root, f"logs/runs/{rid}.json", b'{"status":"failed"}')
    log = write(current.root, f"logs/runs/{rid}.log", b"error")
    write(current.root, "logs/config_diag.log", b"configuration error")
    original_open = Path.open

    def open_during_rotation(path, *args, **kwargs):
        if path == log:
            raise FileNotFoundError
        return original_open(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", open_during_rotation)
    report = tmp_path / "support.zip"
    data.diagnostics(report)
    with zipfile.ZipFile(report) as archive:
        assert set(archive.namelist()) == {paths.CONFIG, f"{rid}.json", "config_diag.log"}
        assert json.loads(archive.read(f"{rid}.json"))["log_file"] is None
        config = archive.read(paths.CONFIG)
        assert b"private" not in config and b"13812345678" not in config and b"***" in config


def test_invalid_restore_keeps_original(current, tmp_path):
    write(current.root, paths.CONFIG, OLD[paths.CONFIG])
    with pytest.raises(ValueError):
        data.restore(package(tmp_path / "invalid.zip", {"unknown.txt": "unexpected"}))
    assert current.path(paths.CONFIG).read_bytes() == OLD[paths.CONFIG]


def test_empty_snapshot_can_undo_first_import_and_diagnostics_cannot_restore(current, tmp_path):
    source = tmp_path / "other"
    write(source, paths.CONFIG, NEW[paths.CONFIG])
    auto = data.import_folder(source)
    data.restore(auto)
    assert snapshot(current) == {}
    write(current.root, paths.CONFIG, OLD[paths.CONFIG])
    data.diagnostics(tmp_path / "report.zip")
    with pytest.raises(ValueError):
        data.restore(tmp_path / "report.zip")
    assert current.path(paths.CONFIG).read_bytes() == OLD[paths.CONFIG]


def test_legacy_restore_uses_active_custom_tool_folder(current, tmp_path, monkeypatch):
    install = current.install
    install.mkdir()
    layout = paths.Layout(install, install, "legacy")
    monkeypatch.setattr(paths, "_layout", layout)
    tool = tmp_path / "existing external tool"
    write(install, paths.CONFIG, ("fight_path: '" + tool.as_posix() + "'\n").encode())
    write(tool, "config.json", b"original tool settings")
    backup = tmp_path / "legacy.zip"
    data.backup(backup)
    with zipfile.ZipFile(backup) as archive:
        assert archive.read("external/fight/config.json") == b"original tool settings"
    write(tool, "config.json", b"edited")
    data.restore(backup)
    assert (tool / "config.json").read_bytes() == b"original tool settings"


@pytest.mark.skipif(os.name != "nt", reason="case-insensitive Windows paths")
def test_restore_handles_changed_case_and_directory_conflicts(current, tmp_path):
    write(current.root, "accounts/One.name", b"old")
    data.restore(package(tmp_path / "new.zip", {"accounts/one.name": b"new"}))
    assert (current.root / "accounts/One.name").read_bytes() == b"new"
    (current.root / "workflows/Folder").mkdir(parents=True)
    with pytest.raises(ValueError):
        data.restore(package(tmp_path / "bad.zip", {"workflows/Folder": b"file"}))
    assert (current.root / "accounts/One.name").read_bytes() == b"new"
    assert not (current.storage / "backup" / data.RESTORE_RECORD).exists()

def test_persistent_rollback_error_blocks_tasks_until_recovery(current, tmp_path, monkeypatch):
    monkeypatch.setattr(data_migration, "sys", SimpleNamespace(platform="win32"))
    write(current.root, paths.CONFIG, OLD[paths.CONFIG])
    source = package(tmp_path / "new.zip", {paths.CONFIG: NEW[paths.CONFIG]})
    install_file = data._install_file

    def write_then_lose_access(target, stream):
        install_file(target, stream)
        raise OSError("文件系统离线")

    with monkeypatch.context() as patch:
        patch.setattr(data, "_install_file", write_then_lose_access)
        with pytest.raises(data.RecoveryPendingError):
            data.restore(source)
    # Leave a genuine unfinished write and deny rollback on the following startup.
    current.path(paths.CONFIG).write_bytes(NEW[paths.CONFIG])
    with monkeypatch.context() as patch:
        from unittest.mock import Mock
        patch.setattr(data, "_install_file", Mock(side_effect=PermissionError("被占用")))
        result = data_migration.initialize(current.install, override=current.root)
        assert result["status"] == "recovery_pending"
        assert os.getenv(paths.RECOVERY_ENV) == "1"
        patch.setenv("MARCH7TH_CONTROL_FILE", str(tmp_path / "control"))
        with pytest.raises(SystemExit) as stopped:
            data.runs.RunSession.begin(task="test", capture=False)
        assert stopped.value.code == data.runs.EXIT_BUSY
    data_migration.initialize(current.install, override=current.root)
    assert current.path(paths.CONFIG).read_bytes() == OLD[paths.CONFIG]
    assert not os.getenv(paths.RECOVERY_ENV)
