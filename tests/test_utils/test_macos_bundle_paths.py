# coding:utf-8
"""macOS .app 打包形态下的路径体系、只读包保护、单实例 IPC、Dock 激活与进程/资源入口测试。"""
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import Mock
import zipfile

import pytest

from utils import cli_entry, data_backup, data_migration, desktop_twin, install_registry, paths

REPO = Path(__file__).resolve().parents[2]


def _make_fake_macos_app(root: Path, name: str = "三月七 March7th Assistant.app") -> dict[str, Path]:
    app_dir = root / name
    macos_dir = app_dir / "Contents" / "MacOS"
    resources_dir = app_dir / "Contents" / "Resources"
    macos_dir.mkdir(parents=True, exist_ok=True)
    resources_dir.mkdir(parents=True, exist_ok=True)
    gui = macos_dir / "March7th Assistant"
    cli = macos_dir / "m7a"
    gui.write_bytes(b"")
    cli.write_bytes(b"")
    return {
        "app": app_dir,
        "macos": macos_dir,
        "resources": resources_dir,
        "gui": gui,
        "cli": cli,
    }


def _activate_fake_macos_bundle(monkeypatch, tmp_path: Path, *, home: Path | None = None, entry: str = "gui"):
    bundle = _make_fake_macos_app(tmp_path / "应用程序 目录")
    fake_home = (home or (tmp_path / "用户 目录")).resolve()
    fake_home.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(bundle[entry]))
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: fake_home))
    monkeypatch.setattr(paths, "_layout", None)
    monkeypatch.delenv(paths.SESSION_ENV, raising=False)
    monkeypatch.delenv("M7A_DATA_DIR", raising=False)
    return bundle, fake_home


class TestMacOSBundlePaths:
    def test_bundle_detection_and_paths_with_spaces_and_chinese(self, tmp_path, monkeypatch):
        bundle, fake_home = _activate_fake_macos_bundle(monkeypatch, tmp_path)

        assert paths.is_macos_app_bundle() is True
        assert paths.bundle_path() == bundle["app"].resolve()
        assert paths.executable_dir() == bundle["macos"].resolve()
        assert paths.resource_dir() == bundle["resources"].resolve()
        assert Path(paths.cli_executable_path()) == bundle["cli"].resolve()
        assert Path(paths.gui_executable_path()) == bundle["gui"].resolve()

        old_cwd = os.getcwd()
        try:
            cwd = paths.init_process_paths(str(bundle["gui"]))
            assert Path(cwd) == bundle["resources"].resolve()
            assert Path.cwd().resolve() == bundle["resources"].resolve()
        finally:
            os.chdir(old_cwd)

        support = fake_home / "Library" / "Application Support" / "March7thAssistant"
        assert paths.default_macos_support_dir() == support
        assert paths.default_data_dir(bundle["resources"]) == support / "userdata"

        layout = paths.select(bundle["resources"])
        assert layout.mode == "userdata"
        assert layout.root == support / "userdata"
        assert layout.storage == support / "userdata"

        # 外部目录不被误映射到 Application Support
        external = tmp_path / "外部旧目录"
        external.mkdir()
        assert paths.default_data_dir(external) == external / "userdata"
        assert paths.select(external).root == external / "userdata"

        # M7A_SESSION_LAYOUT 透传校验
        snapshot = layout.serialize()
        restored = paths.inherited(bundle["resources"].resolve(), snapshot)
        assert restored == layout

        # 浏览器安装目录落到 Application Support/WebBrowser
        monkeypatch.setattr(paths, "_layout", layout)
        assert Path(paths.browser_install_dir()) == support / "WebBrowser"

    def test_not_macos_bundle_when_not_frozen_or_other_platform(self, tmp_path, monkeypatch):
        bundle = _make_fake_macos_app(tmp_path)

        monkeypatch.setattr(sys, "platform", "darwin")
        monkeypatch.setattr(sys, "frozen", False, raising=False)
        monkeypatch.setattr(sys, "executable", str(bundle["gui"]))
        assert paths.is_macos_app_bundle() is False
        assert paths.bundle_path() is None

        monkeypatch.setattr(sys, "platform", "win32")
        monkeypatch.setattr(sys, "frozen", True, raising=False)
        assert paths.is_macos_app_bundle() is False
        assert paths.bundle_path() is None
        assert Path(paths.cli_executable_path()) == bundle["macos"].resolve() / "March7th Assistant.exe"
        assert Path(paths.gui_executable_path()) == bundle["macos"].resolve() / "March7th Launcher.exe"

        monkeypatch.setattr(sys, "platform", "darwin")
        monkeypatch.setattr(sys, "executable", str(tmp_path / "plain_bin"))
        assert paths.is_macos_app_bundle() is False
        assert paths.bundle_path() is None


class TestReadOnlyBundleMigrationAndBackup:
    def test_initialize_writes_nothing_to_readonly_bundle_and_import_reads_external_folder(self, tmp_path, monkeypatch):
        bundle, fake_home = _activate_fake_macos_bundle(monkeypatch, tmp_path)
        monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg"))
        monkeypatch.setattr(data_migration, "_in_container", lambda: False)
        monkeypatch.setattr(data_migration, "result", {})

        # 即使只读 .app 锁死权限，initialize 也不能向 .app 写任何文件（包括迁移提示/锁/userdata）
        resources = bundle["resources"]
        contents = bundle["app"] / "Contents"
        locked_dirs = [resources, bundle["macos"], contents, bundle["app"]]
        for d in locked_dirs:
            d.chmod(stat.S_IRUSR | stat.S_IXUSR)
        try:
            outcome = data_migration.initialize(install=resources)
            assert outcome["status"] == "unchanged"
            current = paths.layout()
            expected_root = fake_home / "Library" / "Application Support" / "March7thAssistant" / "userdata"
            assert current.mode == "userdata"
            assert current.root == expected_root
            assert current.storage == expected_root
            assert not (resources / data_migration.NOTICE).exists()
            assert not (resources / paths.USERDATA).exists()
            assert os.environ[paths.SESSION_ENV] == current.serialize()

            # 崩溃恢复仍正常作用于 Application Support/userdata/backup/.restore.json
            expected_root.mkdir(parents=True, exist_ok=True)
            config_file = expected_root / paths.CONFIG
            config_file.write_bytes(b"value: old\n")
            archive = expected_root / "backup" / "恢复前_test.zip"
            archive.parent.mkdir(parents=True, exist_ok=True)
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr(paths.CONFIG, b"value: old\n")
            config_file.write_bytes(b"value: half-written\n")
            restore_record = expected_root / "backup" / paths.RESTORE_RECORD
            restore_record.write_text(
                json.dumps({"archive": archive.name, "legacy": False, "started": [paths.CONFIG], "parents": {paths.CONFIG: 0}}),
                encoding="utf-8",
            )
            monkeypatch.delenv(paths.SESSION_ENV, raising=False)
            outcome = data_migration.initialize(install=resources)
            assert outcome["status"] == "unchanged"
            assert config_file.read_bytes() == b"value: old\n"
            assert not restore_record.exists()

            # data_backup.import_folder 导入外部目录时按外部目录本地布局解析，不受 .app 映射干扰
            external_legacy = tmp_path / "旧版 小助手"
            external_legacy.mkdir()
            (external_legacy / paths.CONFIG).write_bytes(b"imported_from: legacy\n")
            (external_legacy / "settings" / "accounts").mkdir(parents=True)
            (external_legacy / "settings" / "accounts" / "1.name").write_bytes(b"player")
            backup_zip = data_backup.import_folder(external_legacy)
            assert backup_zip.parent == expected_root / "backup"
            assert (expected_root / paths.CONFIG).read_bytes() == b"imported_from: legacy\n"
            assert (expected_root / "accounts" / "1.name").read_bytes() == b"player"

            external_userdata = tmp_path / "新版 导出"
            (external_userdata / "userdata").mkdir(parents=True)
            (external_userdata / "userdata" / paths.CONFIG).write_bytes(b"imported_from: userdata\n")
            data_backup.import_folder(external_userdata)
            assert (expected_root / paths.CONFIG).read_bytes() == b"imported_from: userdata\n"
        finally:
            for d in reversed(locked_dirs):
                d.chmod(stat.S_IRWXU)

    def test_macos_bundle_custom_data_dir_resolves_relative_to_support_and_blocks_in_bundle(self, tmp_path, monkeypatch):
        bundle, fake_home = _activate_fake_macos_bundle(monkeypatch, tmp_path)
        resources = bundle["resources"]
        support_dir = fake_home / "Library" / "Application Support" / "March7thAssistant"
        monkeypatch.delenv("M7A_DATA_DIR", raising=False)
        monkeypatch.delenv(paths.SESSION_ENV, raising=False)

        # 1. 相对路径（如 --data-dir ./userdata 或 M7A_DATA_DIR=profile_b）按 Application Support 解析，绝不落入 .app
        layout_rel = paths.select(resources, "./userdata")
        assert layout_rel.mode == "custom"
        assert layout_rel.root == (support_dir / "userdata").resolve()
        assert not layout_rel.root.is_relative_to(bundle["app"].resolve())

        monkeypatch.setenv("M7A_DATA_DIR", "profile_b")
        outcome = data_migration.initialize(install=resources)
        assert outcome["status"] == "unchanged"
        assert Path(paths.data_dir()) == (support_dir / "profile_b").resolve()
        # 子进程通过 SESSION_ENV 继承该自定义路径
        child_session = os.environ[paths.SESSION_ENV]
        inherited = paths.inherited(resources, child_session)
        assert inherited is not None and inherited.root == (support_dir / "profile_b").resolve()

        # 2. 包外绝对路径正常使用并可继承
        outside = tmp_path / "外部 数据目录"
        monkeypatch.delenv("M7A_DATA_DIR", raising=False)
        monkeypatch.delenv(paths.SESSION_ENV, raising=False)
        outcome_abs = data_migration.initialize(install=resources, override=str(outside))
        assert outcome_abs["status"] == "unchanged"
        assert Path(paths.data_dir()) == outside.resolve()

        # 3. 显式指向 .app 内部（绝对路径、相对越界、或伪造会话继承）均被拒绝
        for bad_target in (
            str(resources / "userdata"),
            str(bundle["app"]),
            str(bundle["app"] / "Contents" / "MacOS" / "data"),
            os.path.relpath(resources / "userdata", support_dir),
        ):
            with pytest.raises(ValueError, match=r"\.app"):
                paths.select(resources, bad_target)

        bad_session = paths.Layout(resources.absolute(), (resources / "userdata").resolve(), "custom").serialize()
        assert paths.inherited(resources, bad_session) is None


class TestSingleInstanceIPCAndDock:
    def test_launcher_server_key_short_on_non_windows_and_long_on_windows(self, tmp_path, monkeypatch):
        monkeypatch.setattr(sys, "frozen", True, raising=False)
        monkeypatch.setattr(sys, "executable", str(tmp_path / "March7th Assistant.app/Contents/MacOS/March7th Assistant"))

        monkeypatch.setattr(sys, "platform", "win32")
        win_key = desktop_twin.launcher_server_key()
        assert win_key.startswith("March7thAssistant_")
        assert len(win_key) == len("March7thAssistant_") + 40

        monkeypatch.setattr(sys, "platform", "darwin")
        monkeypatch.setenv("TMPDIR", "/tmp")
        mac_key = desktop_twin.launcher_server_key()
        assert mac_key.startswith("m7a_")
        assert len(mac_key) == len("m7a_") + 16
        assert desktop_twin.launcher_server_key(7) == f"{mac_key}_7"

        # 当 TMPDIR 本身很长时（例如嵌套临时目录或 CI 沙箱），回退到 /tmp 下的短绝对路径避免超过 104 字节上限。
        monkeypatch.setenv("TMPDIR", "/var/folders/dt/f_2q6fb1013c9l8lsr1wlr8m0000gn/T/very-long-sandbox-dir/isolated_home/tmp")
        long_tmp_key = desktop_twin.launcher_server_key()
        assert long_tmp_key.startswith("/tmp/m7a_")
        assert len(long_tmp_key.encode("utf-8")) < 100

    @pytest.mark.skipif(sys.platform == "win32", reason="POSIX / macOS Unix domain socket 路径长度实测")
    def test_local_server_listen_and_notify_succeeds_with_real_socket(self, qtbot, tmp_path, monkeypatch):
        from PySide6.QtNetwork import QLocalServer
        from app.common.local_instance import notify_existing_instance

        monkeypatch.setattr(sys, "frozen", True, raising=False)
        monkeypatch.setattr(
            sys,
            "executable",
            str(tmp_path / "March7th Assistant.app/Contents/MacOS/March7th Assistant"),
        )
        key = desktop_twin.launcher_server_key()
        QLocalServer.removeServer(key)
        server = QLocalServer()
        received = []

        def _on_conn():
            conn = server.nextPendingConnection()
            assert conn is not None
            if not conn.bytesAvailable():
                conn.waitForReadyRead(1000)
            received.append(bytes(conn.readAll()))
            conn.close()
            conn.deleteLater()

        server.newConnection.connect(_on_conn)
        try:
            assert server.listen(key), f"QLocalServer.listen({key!r}) failed: {server.errorString()}"
            payload = json.dumps({"action": "activate", "task": "daily", "exit": False}).encode("utf-8")
            assert notify_existing_instance(key, payload) is True
            qtbot.waitUntil(lambda: len(received) == 1, timeout=2000)
            assert json.loads(received[0].decode("utf-8")) == {"action": "activate", "task": "daily", "exit": False}
        finally:
            server.close()
            QLocalServer.removeServer(key)

    def test_macos_dock_activate_filter_restores_tray_window_safely(self, qapp, monkeypatch):
        from PySide6.QtCore import QEvent
        from PySide6.QtWidgets import QApplication
        from app.common.application import MacOSDockActivateFilter, install_macos_dock_activate_filter

        monkeypatch.setattr(sys, "platform", "win32")
        assert install_macos_dock_activate_filter(qapp, lambda: None) is None

        monkeypatch.setattr(sys, "platform", "darwin")
        shown = []

        class StubWindow:
            def __init__(self, *, tray=True, quitting=False):
                self._tray = tray
                self._quitting = quitting

            def is_minimized_to_tray(self):
                return self._tray

            def _show_main_window(self):
                shown.append(True)
                self._tray = False

        win = StubWindow(tray=True)
        filt = install_macos_dock_activate_filter(qapp, lambda: win)
        assert isinstance(filt, MacOSDockActivateFilter)
        try:
            # 正常从托盘恢复
            filt.eventFilter(qapp, QEvent(QEvent.Type.ApplicationActivate))
            assert shown == [True]

            # 已可见时不再重复调用
            filt.eventFilter(qapp, QEvent(QEvent.Type.ApplicationActivate))
            assert shown == [True]

            # 正在退出时不恢复
            win._tray = True
            win._quitting = True
            filt.eventFilter(qapp, QEvent(QEvent.Type.ApplicationActivate))
            assert shown == [True]

            # 存在模态弹窗时不恢复
            win._quitting = False
            monkeypatch.setattr(QApplication, "activeModalWidget", staticmethod(lambda: object()))
            filt.eventFilter(qapp, QEvent(QEvent.Type.ApplicationActivate))
            assert shown == [True]
        finally:
            qapp.removeEventFilter(filt)


class TestAppArgvAndSubprocessEntrypoints:
    def test_filter_launcher_argv_strips_psn_only_on_darwin(self, monkeypatch):
        import ast

        source = (REPO / "app.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        func_node = next(
            node for node in tree.body
            if isinstance(node, ast.FunctionDef) and node.name == "filter_launcher_argv"
        )
        ns = {"sys": sys}
        exec(compile(ast.Module(body=[func_node], type_ignores=[]), str(REPO / "app.py"), "exec"), ns)
        filter_launcher_argv = ns["filter_launcher_argv"]

        monkeypatch.setattr(sys, "platform", "darwin")
        assert filter_launcher_argv(["-psn_0_123456", "--list"]) == ["--list"]

        for plat in ("win32", "linux"):
            monkeypatch.setattr(sys, "platform", plat)
            assert filter_launcher_argv(["-psn_0_123456", "--list"]) == ["-psn_0_123456", "--list"]

    @pytest.mark.skipif(sys.platform != "darwin", reason="仅 macOS 宿主会在 app.py 中过滤 Finder -psn_* 参数")
    def test_app_py_filters_psn_argument_on_macos(self, tmp_path):
        env = dict(
            os.environ,
            M7A_DATA_DIR=str(tmp_path / "data"),
            MARCH7TH_CONFIG_READONLY="1",
            LOCALAPPDATA=str(tmp_path / "local"),
            XDG_DATA_HOME=str(tmp_path / "local"),
        )
        env.pop(paths.SESSION_ENV, None)
        result = subprocess.run(
            [sys.executable, str(REPO / "app.py"), "-psn_0_123456", "--list"],
            cwd=REPO,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=30,
        )
        assert result.returncode == 0, result.stderr
        assert "可用的任务列表" in result.stdout
        assert "March7th Launcher.exe" not in result.stdout

    def test_run_controller_resolves_macos_bundle_cli_and_workflow(self, qtbot, tmp_path, monkeypatch):
        from PySide6.QtCore import QProcess
        from app.content import run_controller as rc_mod

        bundle, _ = _activate_fake_macos_bundle(monkeypatch, tmp_path)

        # _resolveWorkflowLaunch
        program, args_str = rc_mod.RunController._resolveWorkflowLaunch(
            {"program": "workflow", "workflow_name": "日常 流程", "workflow_step_path": "0/1"}
        )
        assert Path(program) == bundle["cli"].resolve()
        assert "--workflow-name" in args_str and "--workflow-step-path" in args_str

        # _startTask 启动时解析 Contents/MacOS/m7a 且 cwd 指向 Contents/Resources
        started = {}

        class FakeProcess:
            MergedChannels = QProcess.MergedChannels
            CrashExit = QProcess.CrashExit

            def __init__(self, parent=None):
                self.readyReadStandardOutput = SimpleNamespace(connect=lambda cb: None)
                self.readyReadStandardError = SimpleNamespace(connect=lambda cb: None)
                self.finished = SimpleNamespace(connect=lambda cb: None)
                self.errorOccurred = SimpleNamespace(connect=lambda cb: None)

            def setProcessChannelMode(self, mode):
                pass

            def setProcessEnvironment(self, env):
                pass

            def setWorkingDirectory(self, cwd):
                started["cwd"] = cwd

            def start(self, exe, args):
                started["exe"] = exe
                started["args"] = args

        monkeypatch.setattr(rc_mod, "QProcess", FakeProcess)
        logs = []
        host = SimpleNamespace(
            _preview=(),
            _single_page=None,
            _retry_step=None,
            _pending_task_meta=None,
            _active_task_chain=[],
            _account_arg=None,
            _finish_skipped=False,
            _pause_supported=False,
            _resolvePauseSupport=lambda cmd: False,
            clear_log=lambda: None,
            appendLog=logs.append,
            _setRunningStatus=lambda *a, **k: None,
            _syncPauseUi=lambda: None,
            parent=lambda: None,
            _linkScheduledRun=lambda proc, args: None,
            _armTaskTimeout=lambda proc, timeout: None,
            _notifyLaunchFailed=Mock(),
            _onProcessFinished=Mock(),
            _onReadyRead=lambda: None,
            _onProcessError=lambda *a: None,
        )
        rc_mod.RunController._startTask(host, "daily")
        assert Path(started["exe"]) == bundle["cli"].resolve()
        assert Path(started["cwd"]) == bundle["resources"].resolve()
        assert started["args"] == ["daily"]

        # 缺失 m7a 时报错不提示 .exe 或杀毒软件白名单
        bundle["cli"].unlink()
        logs.clear()
        rc_mod.RunController._startTask(host, "daily")
        joined = "".join(logs)
        assert "March7th Assistant.exe" not in joined
        assert "杀毒软件" not in joined
        assert "m7a" in joined
        host._notifyLaunchFailed.assert_called_once()

    def test_cli_entry_registry_and_agent_prompt_in_macos_bundle(self, tmp_path, monkeypatch):
        from app.tools.agent_prompt import build_agent_prompt

        bundle, fake_home = _activate_fake_macos_bundle(monkeypatch, tmp_path)
        monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg"))

        # cli_entry._entrypoints & worker_command
        entrypoints = cli_entry._entrypoints(str(bundle["resources"]))
        assert Path(entrypoints["gui"]) == bundle["gui"].resolve()
        assert Path(entrypoints["cli"]) == bundle["cli"].resolve()
        assert Path(entrypoints["agent_cli"]) == bundle["cli"].resolve()

        cmd = cli_entry.worker_command(["daily"], "20261212-000001-abcd")
        assert Path(cmd[0]) == bundle["cli"].resolve()

        # install_registry
        layout = paths.select(bundle["resources"])
        monkeypatch.setattr(paths, "_layout", layout)
        install_registry.register_install("v2026.12.12", gui_pid=os.getpid())
        entry = install_registry.find_install(str(bundle["resources"]))
        assert entry is not None
        assert Path(entry["path"]) == bundle["resources"].resolve()
        assert Path(entry["data_dir"]) == fake_home / "Library" / "Application Support" / "March7thAssistant" / "userdata"
        assert Path(entry["bundle_path"]) == bundle["app"].resolve()
        assert Path(entry["cli"]) == bundle["cli"].resolve()
        assert install_registry.is_gui_running() is True

        # agent_prompt
        skill_md = bundle["resources"] / "assets" / "agent" / "skills" / "march7th-assistant" / "SKILL.md"
        skill_md.parent.mkdir(parents=True)
        skill_md.write_text("# skill\n", encoding="utf-8")
        prompt = build_agent_prompt()
        assert str(bundle["app"].resolve()) in prompt
        assert str(skill_md.resolve()) in prompt
        assert str(bundle["cli"].resolve()) in prompt
        assert str(layout.root) in prompt
        assert "{" not in prompt


class TestResourcesAndCloudBrowser:
    def test_resource_loaders_resolve_from_macos_bundle_resources(self, tmp_path, monkeypatch):
        from PIL import Image
        import module.localization as loc
        from module.gacha import transfer
        from tasks.daily.buildtarget import DropHandler
        from tools import kitchen_entry, kitchen_flow

        bundle, _ = _activate_fake_macos_bundle(monkeypatch, tmp_path)
        res = bundle["resources"]
        (res / "assets" / "config").mkdir(parents=True)
        (res / "assets" / "images" / "screen").mkdir(parents=True)
        (res / "assets" / "config" / "version.txt").write_text("v9.9.9\n", encoding="utf-8")
        (res / "assets" / "config" / "character_names.json").write_text(json.dumps({"march7th": "三月七"}), encoding="utf-8")
        (res / "assets" / "config" / "instance_names.json").write_text(json.dumps({"拟造花萼（金）": {"回忆之蕾": "经验"}}), encoding="utf-8")
        (res / "assets" / "config" / "instance_drops.json").write_text(json.dumps({"拟造花萼（金）": {"回忆之蕾": ["漫游指南"]}}), encoding="utf-8")
        Image.new("RGB", (16, 16), "white").save(res / "assets" / "images" / "screen" / "main.png")

        monkeypatch.setattr(loc, "_character_names_cache", None)
        monkeypatch.setattr(loc, "_instance_names_cache_raw", None)
        assert loc.get_character_names()["march7th"] == "三月七"
        assert "拟造花萼（金）" in loc.get_raw_instance_names()

        assert transfer._export_info()["export_app_version"] == "v9.9.9"

        handler = DropHandler.__new__(DropHandler)
        handler._instance_drops = []
        assert handler._init_drop_index() == [("拟造花萼（金）", "回忆之蕾", "漫游指南")]

        kitchen_entry._world_template.cache_clear()
        kitchen_flow._dialog_template.cache_clear()
        try:
            assert kitchen_entry._world_template().shape == (16, 16)
            assert kitchen_flow._dialog_template("assets/images/screen/main.png") is not None
        finally:
            kitchen_entry._world_template.cache_clear()
            kitchen_flow._dialog_template.cache_clear()

    def test_cloud_browser_install_dir_is_dynamic_and_creates_cache_dir(self, tmp_path, monkeypatch):
        from module.game import cloud

        bundle, fake_home = _activate_fake_macos_bundle(monkeypatch, tmp_path)
        layout = paths.select(bundle["resources"])
        monkeypatch.setattr(paths, "_layout", layout)

        expected_browser_root = fake_home / "Library" / "Application Support" / "March7thAssistant" / "WebBrowser"
        assert Path(cloud.CloudGameController.BROWSER_INSTALL_PATH) == expected_browser_root
        assert Path(cloud.CloudGameController._get_integrated_browser_path()).is_relative_to(expected_browser_root)
        assert Path(cloud.CloudGameController._get_integrated_driver_path()).is_relative_to(expected_browser_root)

        captured_args = []

        class FakeSeleniumManager:
            def binary_paths(self, args):
                captured_args.append(list(args))
                # 验证下载前已自动创建带空格和中文的目标缓存目录
                cache_dir = Path(args[args.index("--cache-path") + 1])
                assert cache_dir == expected_browser_root
                assert cache_dir.is_dir()
                return {"browser_path": "/fake/chrome", "driver_path": "/fake/chromedriver"}

        monkeypatch.setattr(cloud, "SeleniumManager", FakeSeleniumManager)
        monkeypatch.delenv("MARCH7TH_BROWSER_PATH", raising=False)
        monkeypatch.delenv("MARCH7TH_DRIVER_PATH", raising=False)

        ctrl = cloud.CloudGameController.__new__(cloud.CloudGameController)
        ctrl.cfg = SimpleNamespace(
            browser_type="integrated",
            browser_download_use_mirror=False,
            browser_mirror_urls={},
        )
        ctrl.log_debug = lambda _: None
        ctrl.log_info = lambda _: None

        browser_path, driver_path = ctrl._prepare_browser_and_driver("chrome", True)
        assert Path(browser_path).is_relative_to(expected_browser_root)
        assert Path(driver_path).is_relative_to(expected_browser_root)
        assert Path(ctrl.user_profile_path) == layout.root / "browser" / "Integrated"
        assert expected_browser_root.is_dir()
        assert captured_args
