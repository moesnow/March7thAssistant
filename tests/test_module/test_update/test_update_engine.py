import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from unittest.mock import Mock, patch

import pytest

from module.update.extractor import to_windows_long_path
from module.update.update_engine import (
    build_independent_process_env,
    UpdateEngine,
)
from utils import paths


class TestBuildIndependentProcessEnv:
    def test_contains_reset_flag(self):
        env = build_independent_process_env()
        assert "PYINSTALLER_RESET_ENVIRONMENT" in env
        assert env["PYINSTALLER_RESET_ENVIRONMENT"] == "1"

    def test_inherits_current_env(self):
        import os
        env = build_independent_process_env()
        qt_keys = {'QT_PLUGIN_PATH', 'QT_QPA_PLATFORM_PLUGIN_PATH', 'QML2_IMPORT_PATH', 'QT_QPA_FONTDIR'}
        removed = qt_keys & os.environ.keys()
        # 应该包含当前环境变量（减去被清理的 Qt key）加上 PYINSTALLER_RESET_ENVIRONMENT
        assert len(env) >= len(os.environ) - len(removed)


class TestShouldEmitCoverProgress:
    def test_zero_total_returns_true(self):
        engine = UpdateEngine.__new__(UpdateEngine)
        assert engine._should_emit_cover_progress(0, 0, 0) is True

    def test_completed_equals_total(self):
        engine = UpdateEngine.__new__(UpdateEngine)
        assert engine._should_emit_cover_progress(10, 0, 10) is True

    def test_first_step(self):
        engine = UpdateEngine.__new__(UpdateEngine)
        assert engine._should_emit_cover_progress(1, 0, 100) is True

    def test_not_enough_progress(self):
        engine = UpdateEngine.__new__(UpdateEngine)
        # step = max(1, 100 // 100) = 1, so completed - last_emitted = 5 - 3 = 2 >= 1
        # This means it should emit (True), not False
        assert engine._should_emit_cover_progress(5, 3, 100) is True

    def test_enough_progress(self):
        engine = UpdateEngine.__new__(UpdateEngine)
        # step = max(1, 100 // 100) = 1, so any difference >= 1 should emit
        assert engine._should_emit_cover_progress(5, 4, 100) is True

    def test_large_total(self):
        engine = UpdateEngine.__new__(UpdateEngine)
        # step = max(1, 10000 // 100) = 100
        assert engine._should_emit_cover_progress(150, 50, 10000) is True
        assert engine._should_emit_cover_progress(105, 50, 10000) is False


class TestLaunchApplicationEnvironment:
    @staticmethod
    def _engine():
        engine = UpdateEngine.__new__(UpdateEngine)
        engine._check_cancelled = Mock()
        engine._emit_progress = Mock()
        engine._log = Mock()
        engine._describe_user_data = Mock(return_value="")
        engine.self_backup_path = None
        return engine

    @pytest.mark.parametrize("readonly", [None, "1", "true"])
    @pytest.mark.parametrize("fallback", [False, True])
    @pytest.mark.parametrize("minimized", [False, True])
    def test_launch_environment(self, monkeypatch, readonly, fallback, minimized):
        if readonly is None:
            monkeypatch.delenv("MARCH7TH_CONFIG_READONLY", raising=False)
        else:
            monkeypatch.setenv("MARCH7TH_CONFIG_READONLY", readonly)
        qt_keys = ("QT_PLUGIN_PATH", "QT_QPA_PLATFORM_PLUGIN_PATH",
                   "QML2_IMPORT_PATH", "QT_QPA_FONTDIR")
        for key in qt_keys:
            monkeypatch.setenv(key, "updater-qt-path")
        monkeypatch.setenv("MARCH7TH_START_MINIMIZED_TO_TRAY", "1")
        monkeypatch.setenv("M7A_SESSION_LAYOUT", "previous process")
        original_env = os.environ.copy()
        engine = self._engine()
        effects = [OSError("detached launch failed"), Mock()] if fallback else None
        with patch("module.update.update_engine.subprocess.Popen", side_effect=effects) as popen:
            engine.launch_application(start_minimized_to_tray=minimized)

        assert popen.call_count == (2 if fallback else 1)
        expected_env = original_env.copy()
        for key in (*qt_keys, "MARCH7TH_CONFIG_READONLY", "M7A_SESSION_LAYOUT"):
            expected_env.pop(key, None)
        expected_env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
        for call in popen.call_args_list:
            env = call.kwargs["env"]
            assert env.get("MARCH7TH_CONFIG_READONLY") is None
            assert env == expected_env
            assert call.kwargs["close_fds"] is True
            expected_command = [os.path.abspath("./March7th Launcher.exe")]
            if minimized:
                expected_command.append("--start-minimized-to-tray")
            assert call.args[0] == expected_command
        assert dict(os.environ) == original_env

    @pytest.mark.skipif(sys.platform != "win32", reason="Windows 扩展路径")
    @pytest.mark.parametrize("deep", [False, True])
    def test_launch_prefix_only_for_long_paths(self, tmp_path, monkeypatch, deep):
        install = tmp_path / "星铁 安装"
        if deep:
            install = install.joinpath(*["a" * 50 for _ in range(4)])
        launcher = str(install / "March7th Launcher.exe")
        prefixed = to_windows_long_path(launcher)
        original_abspath = os.path.abspath
        # 模拟旧更新器从当前目录得到的带前缀绝对路径，不要求系统允许超长工作目录。
        monkeypatch.setattr(os.path, "abspath", lambda path: prefixed if path == "./March7th Launcher.exe"
                            else original_abspath(path))
        with patch("module.update.update_engine.subprocess.Popen") as popen:
            self._engine().launch_application()

        assert (len(launcher) >= 260) is deep
        expected = to_windows_long_path(launcher) if deep else launcher
        assert popen.call_args.args[0] == [expected]

    def test_cleanup_keeps_readonly_after_launch(self, tmp_path, monkeypatch):
        monkeypatch.setenv("MARCH7TH_CONFIG_READONLY", "1")
        backup = tmp_path / "March7th Updater.old.exe"
        backup.touch()
        engine = self._engine()
        engine.self_backup_path = str(backup)
        engine._build_self_cleanup_command = Mock(return_value=["updater", "--mode", "cleanup-backup"])
        with patch("module.update.update_engine.subprocess.Popen") as popen:
            engine.launch_application()
        assert popen.call_count == 2
        application, cleanup = popen.call_args_list
        assert application.kwargs["env"].get("MARCH7TH_CONFIG_READONLY") is None
        assert cleanup.kwargs["env"]["MARCH7TH_CONFIG_READONLY"] == "1"
        assert cleanup.args[0] == ["updater", "--mode", "cleanup-backup"]
        assert os.environ["MARCH7TH_CONFIG_READONLY"] == "1"

    @pytest.mark.parametrize("application", [False, True])
    def test_child_config_persistence(self, tmp_path, monkeypatch, application):
        """Real child process: application writes disk, observer changes memory only."""
        monkeypatch.setenv("MARCH7TH_CONFIG_READONLY", "1")
        env = build_independent_process_env()
        if application:
            with patch("module.update.update_engine.subprocess.Popen") as popen:
                self._engine().launch_application()
            env = popen.call_args.kwargs["env"]
        (tmp_path / "version.txt").write_text("test", encoding="utf-8")
        for name in ("example.yaml", "config.yaml"):
            (tmp_path / name).write_text("cloud_game_enable: true\n", encoding="utf-8")
        root = Path(__file__).resolve().parents[3]
        script = """
import importlib.util
import json
from pathlib import Path
import sys
sys.path.insert(0, sys.argv[1])
spec = importlib.util.spec_from_file_location("config_under_test", Path(sys.argv[1]) / "module/config/config.py")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
config = module.Config("version.txt", "example.yaml", "config.yaml")
config.set_value("cloud_game_enable", False)
with open("config.yaml", encoding="utf-8") as file:
    disk = config.yaml.load(file)
print(json.dumps({"readonly": module.Config._readonly,
                  "memory": config.config["cloud_game_enable"],
                  "disk": disk["cloud_game_enable"]}))
"""
        result = subprocess.run([sys.executable, "-c", script, str(root)],
                                cwd=tmp_path, env=env, capture_output=True,
                                text=True, encoding="utf-8", errors="replace", check=True, timeout=30)
        assert json.loads(result.stdout) == {
            "readonly": not application, "memory": False, "disk": not application,
        }


class TestFullUpdateDeepPaths:
    def test_full_update_deep_path_extract_cover_and_cleanup(self, tmp_path, monkeypatch):
        repo_root = Path(__file__).resolve().parents[3]
        exe_7za = repo_root / "assets/binary/7za.exe"
        # 构造足够深的安装根目录：
        # 1) 让缓存解压目录中的文件全路径 >= 290 字符、安装目标路径约 245~255 字符（复现深目录覆盖漏文件场景）；
        # 2) 再附带一条安装目标本身也 > 265 字符的超深路径，确保两条边界都被覆盖。
        install_root = tmp_path / ("inst_" + "a" * 55) / ("sub_" + "b" * 55)
        install_root.mkdir(parents=True, exist_ok=True)
        monkeypatch.chdir(install_root)
        monkeypatch.setattr(paths, "_layout", paths.select(install_root))

        try:
            data_dir = install_root / paths.USERDATA
            data_dir.mkdir(parents=True, exist_ok=True)
            (data_dir / paths.CONFIG).write_text("keep_me: true\n", encoding="utf-8")

            engine = UpdateEngine(logger=Mock())
            engine.exe_path = str(exe_7za)

            mid_rel = ("dir_" + "c" * 35) + "/" + ("file_" + "d" * 35) + ".txt"
            deep_rel = ("deep_" + "e" * 35) + "/" + ("nested_" + "f" * 40) + ".txt"

            cached_mid = Path(engine.temp_path) / "March7thAssistant_full" / Path(mid_rel)
            dest_mid = install_root / Path(mid_rel)
            cached_deep = Path(engine.temp_path) / "March7thAssistant_full" / Path(deep_rel)
            dest_deep = install_root / Path(deep_rel)
            if sys.platform == "win32":
                assert len(str(cached_mid)) > 260
                assert len(str(dest_deep)) > 260

            # 预先在缓存目录放一份超长路径的旧残余文件，验证提取阶段清理 & 覆盖阶段不混淆
            stale_dir = cached_mid.parent
            os.makedirs(to_windows_long_path(str(stale_dir)), exist_ok=True)
            with open(to_windows_long_path(str(stale_dir / "stale_old.txt")), "w", encoding="utf-8") as f:
                f.write("stale")

            use_7z = False
            if sys.platform == "win32" and exe_7za.is_file():
                try:
                    import py7zr
                    use_7z = True
                except ImportError:
                    py7zr = None

            if use_7z:
                pkg_name = "March7thAssistant_full.7z"
                engine.set_package("unused-local-fixture", pkg_name)
                src_dir = tmp_path / "src_stage"
                src_dir.mkdir()
                mid_src = src_dir / "mid.txt"
                deep_src = src_dir / "deep.txt"
                mid_src.write_text("mid-v2", encoding="utf-8")
                deep_src.write_text("deep-v2", encoding="utf-8")
                with py7zr.SevenZipFile(engine.download_file_path, mode="w") as archive:
                    archive.write(mid_src, arcname=f"March7thAssistant_full/{mid_rel}")
                    archive.write(deep_src, arcname=f"March7thAssistant_full/{deep_rel}")
            else:
                import zipfile
                pkg_name = "March7thAssistant_full.zip"
                engine.set_package("unused-local-fixture", pkg_name)
                with zipfile.ZipFile(engine.download_file_path, "w") as archive:
                    archive.writestr(f"March7thAssistant_full/{mid_rel}", b"mid-v2")
                    archive.writestr(f"March7thAssistant_full/{deep_rel}", b"deep-v2")

            engine.extract_file()
            engine.cover_folder()
            engine.cleanup()

            assert not os.path.exists(to_windows_long_path(str(dest_mid.parent / "stale_old.txt")))
            with open(to_windows_long_path(str(dest_mid)), "r", encoding="utf-8") as f:
                assert f.read() == "mid-v2"
            with open(to_windows_long_path(str(dest_deep)), "r", encoding="utf-8") as f:
                assert f.read() == "deep-v2"
            assert (data_dir / paths.CONFIG).read_text(encoding="utf-8") == "keep_me: true\n"
            assert not os.path.exists(to_windows_long_path(engine.download_file_path))
            assert not os.path.exists(to_windows_long_path(engine.extract_folder_path))
        finally:
            shutil.rmtree(to_windows_long_path(str(install_root)), ignore_errors=True)

    @pytest.mark.skipif(sys.platform != "win32", reason="Windows 长路径前缀仅在 Windows 生效")
    def test_cover_and_cleanup_use_windows_long_path_prefix(self, tmp_path, monkeypatch):
        import zipfile
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr(paths, "_layout", paths.select(tmp_path))

        engine = UpdateEngine(logger=Mock())
        engine.set_package("unused-local-fixture", "update.zip")
        with zipfile.ZipFile(engine.download_file_path, "w") as archive:
            archive.writestr("update/sub/hello.txt", b"hello")
        engine.extract_file()

        seen_walk = []
        seen_replace = []
        seen_rmtree = []
        orig_walk = os.walk
        orig_replace = os.replace
        orig_rmtree = shutil.rmtree

        def spy_walk(top, *args, **kwargs):
            seen_walk.append(top)
            return orig_walk(top, *args, **kwargs)

        def spy_replace(src, dst):
            seen_replace.append((src, dst))
            return orig_replace(src, dst)

        def spy_rmtree(path, *args, **kwargs):
            seen_rmtree.append(path)
            return orig_rmtree(path, *args, **kwargs)

        monkeypatch.setattr(os, "walk", spy_walk)
        monkeypatch.setattr(os, "replace", spy_replace)
        monkeypatch.setattr(shutil, "rmtree", spy_rmtree)

        engine.cover_folder()
        engine.cleanup()

        assert seen_walk and all(p.startswith("\\\\?\\") for p in seen_walk)
        assert seen_replace and all(s.startswith("\\\\?\\") and d.startswith("\\\\?\\") for s, d in seen_replace)
        assert seen_rmtree and all(p.startswith("\\\\?\\") for p in seen_rmtree)
        assert (tmp_path / "sub/hello.txt").read_bytes() == b"hello"

    @pytest.mark.skipif(sys.platform != "win32", reason="Windows 长路径前缀仅在 Windows 生效")
    def test_self_rename_and_cleanup_helper_use_long_paths(self, tmp_path, monkeypatch):
        updater = tmp_path / "March7th Updater.exe"
        updater.write_bytes(b"old")
        new_updater = tmp_path / "staged" / "March7th Updater.exe"
        new_updater.parent.mkdir(parents=True, exist_ok=True)
        new_updater.write_bytes(b"new")

        monkeypatch.setattr(sys, "argv", [to_windows_long_path(str(updater))])
        engine = UpdateEngine.__new__(UpdateEngine)
        engine._log = Mock()
        engine.self_backup_path = None

        assert engine._get_self_path() == os.path.normcase(os.path.normpath(str(updater)))
        seen_replace = []
        orig_replace = os.replace

        def spy_replace(src, dst):
            seen_replace.append((src, dst))
            return orig_replace(src, dst)

        monkeypatch.setattr(os, "replace", spy_replace)
        assert engine._ensure_self_renamed([(str(new_updater), str(updater))]) is True

        expected_backup = str(tmp_path / "March7th Updater.old.exe")
        assert engine.self_backup_path == expected_backup
        assert not expected_backup.startswith("\\\\?\\")
        assert seen_replace == [(to_windows_long_path(str(updater)), to_windows_long_path(expected_backup))]

        # 覆盖新文件后再验证 _get_cleanup_helper_path：普通路径不加前缀，超长路径保留前缀
        updater.write_bytes(b"new")
        helper = engine._get_cleanup_helper_path(expected_backup)
        assert helper == str(updater)
        assert not helper.startswith("\\\\?\\")

        deep_dir = tmp_path.joinpath(*["a" * 50 for _ in range(5)])
        deep_updater = deep_dir / "March7th Updater.exe"
        deep_backup = deep_dir / "March7th Updater.old.exe"
        os.makedirs(to_windows_long_path(str(deep_dir)), exist_ok=True)
        try:
            with open(to_windows_long_path(str(deep_updater)), "wb") as stream:
                stream.write(b"new")
            deep_helper = engine._get_cleanup_helper_path(str(deep_backup))
            assert len(str(deep_updater)) >= 260
            assert deep_helper == to_windows_long_path(str(deep_updater))
            assert deep_helper.startswith("\\\\?\\")
        finally:
            shutil.rmtree(to_windows_long_path(str(tmp_path / ("a" * 50))), ignore_errors=True)

    @pytest.mark.skipif(sys.platform != "win32", reason="Windows 长路径前缀仅在 Windows 生效")
    def test_self_matching_and_cover_with_prefixed_cwd_and_dest(self, tmp_path, monkeypatch):
        """回归测试：cwd 与 dest 带 \\\\?\\\\ 前缀时，自身文件仍必须被正确识别、跳过占用检测并自重命名。"""
        install_dir = tmp_path / "install"
        install_dir.mkdir()
        updater = install_dir / "March7th Updater.exe"
        updater.write_bytes(b"old-updater")
        other = install_dir / "app.txt"
        other.write_bytes(b"old-app")

        staged = install_dir / "userdata" / "cache" / "pkg"
        staged.mkdir(parents=True)
        (staged / "March7th Updater.exe").write_bytes(b"new-updater")
        (staged / "app.txt").write_bytes(b"new-app")

        monkeypatch.chdir(to_windows_long_path(str(install_dir)))
        monkeypatch.setattr(paths, "_layout", paths.select(Path.cwd()))
        monkeypatch.setattr(sys, "argv", [to_windows_long_path(str(updater))])

        engine = UpdateEngine(logger=Mock())
        # 初始化后的逻辑路径不得携带 \\?\ 前缀
        assert not engine.cover_folder_path.startswith("\\\\?\\")
        assert not engine.temp_path.startswith("\\\\?\\")
        assert not engine.exe_path.startswith("\\\\?\\")
        assert not engine.aria2_path.startswith("\\\\?\\")

        # set_local_package 收到带 \\?\ 的目录时也应剥离前缀
        engine.set_local_package("pkg.7z", to_windows_long_path(str(staged)))
        assert not engine.extract_folder_path.startswith("\\\\?\\")

        # 模拟运行中的 March7th Updater.exe 被系统锁定，且目标列表里的 dest 带 \\?\ 前缀
        engine._is_file_locked = lambda p: os.path.basename(p).lower() == "march7th updater.exe"
        prefixed_files = [
            (str(staged / "March7th Updater.exe"), to_windows_long_path(str(updater))),
            (str(staged / "app.txt"), to_windows_long_path(str(other))),
        ]
        assert engine._check_target_files_locked(prefixed_files) == []

        # 其他非自身文件被锁定时，返回给弹窗的路径也不得暴露 \\?\ 前缀
        engine._is_file_locked = lambda p: os.path.basename(p).lower() == "app.txt"
        assert engine._check_target_files_locked(prefixed_files) == [str(other)]

        # 完整执行 cover_folder：先覆盖其他文件、再重命名自身并替换为新版本
        engine._is_file_locked = lambda p: os.path.basename(p).lower() == "march7th updater.exe"
        engine.cover_folder()

        assert other.read_bytes() == b"new-app"
        assert updater.read_bytes() == b"new-updater"
        backup = install_dir / "March7th Updater.old.exe"
        assert backup.read_bytes() == b"old-updater"
        assert engine.self_backup_path == str(backup)

    @pytest.mark.skipif(sys.platform != "win32", reason="Windows 长路径前缀仅在 Windows 生效")
    def test_frozen_self_path_prefers_sys_executable(self, tmp_path, monkeypatch):
        updater = tmp_path / "March7th Updater.exe"
        updater.write_bytes(b"old")
        monkeypatch.setattr(sys, "frozen", True, raising=False)
        monkeypatch.setattr(sys, "executable", to_windows_long_path(str(updater)))
        # 模拟命令行省略 .exe 扩展名启动
        monkeypatch.setattr(sys, "argv", ["March7th Updater"])

        engine = UpdateEngine.__new__(UpdateEngine)
        assert engine._get_self_path() == os.path.normcase(os.path.normpath(str(updater)))

    @pytest.mark.skipif(sys.platform != "win32", reason="Windows 长路径前缀仅在 Windows 生效")
    def test_get_local_version_and_user_data_snapshot_handle_deep_paths(self, tmp_path, monkeypatch):
        deep_install = tmp_path.joinpath(*["v" + "a" * 50 for _ in range(5)])
        version_file = deep_install / "assets" / "config" / "version.txt"
        config_file = deep_install / "userdata" / "config.yaml"
        os.makedirs(to_windows_long_path(str(version_file.parent)), exist_ok=True)
        os.makedirs(to_windows_long_path(str(config_file.parent)), exist_ok=True)
        try:
            assert len(str(version_file)) >= 260
            with open(to_windows_long_path(str(version_file)), "w", encoding="utf-8") as stream:
                stream.write("v2026.12.8\n")
            with open(to_windows_long_path(str(config_file)), "w", encoding="utf-8") as stream:
                stream.write("theme: dark\n")

            engine = UpdateEngine.__new__(UpdateEngine)
            engine.cover_folder_path = str(deep_install)
            assert engine.get_local_version() == "v2026.12.8"

            monkeypatch.setattr(paths, "config_path", lambda: str(config_file))
            snapshot = engine._describe_user_data()
            assert "config.yaml[size=" in snapshot
            assert "读取失败" not in snapshot
        finally:
            shutil.rmtree(to_windows_long_path(str(tmp_path / ("v" + "a" * 50))), ignore_errors=True)


class TestGithubMirrorFallback:
    @staticmethod
    def _make_engine(tmp_path, url):
        engine = UpdateEngine.__new__(UpdateEngine)
        engine.temp_path = str(tmp_path)
        engine.download_url = url
        engine.file_name = "app.7z"
        engine.download_file_path = str(tmp_path / "app.7z")
        engine.extract_folder_path = str(tmp_path / "app")
        engine.sha256 = "a" * 64
        engine.checksum_in_subprocess = False
        engine.aria2_path = ""
        engine._active_downloader = None
        engine._require_package = Mock()
        engine._check_cancelled = Mock()
        engine._emit_progress = Mock()
        engine._log = Mock()
        return engine

    def test_mirror_failure_cleans_partial_and_falls_back_to_direct(self, tmp_path):
        from module.update.downloader import DownloadError

        orig_url = "https://github.com/moesnow/March7thAssistant/releases/download/v1/app.7z"
        mirrored_url = f"https://www.gh-proxy.cn/{orig_url}"
        engine = self._make_engine(tmp_path, orig_url)
        seen_urls = []

        def make_downloader(**kwargs):
            seen_urls.append(kwargs["url"])
            d = Mock()
            d.file_name = kwargs["file_name"]
            d.dest_path = kwargs["dest_path"]
            if kwargs["url"] == mirrored_url:
                def fail_download():
                    Path(d.dest_path).write_bytes(b"corrupt")
                    Path(f"{d.dest_path}.aria2").write_bytes(b"meta")
                    raise DownloadError("mirror failed")
                d.download.side_effect = fail_download
            else:
                def ok_download():
                    assert not Path(d.dest_path).exists()
                    assert not Path(f"{d.dest_path}.aria2").exists()
                d.download.side_effect = ok_download
            return d

        with patch("module.update.update_engine.apply_github_mirror", return_value=mirrored_url), \
             patch("module.update.update_engine.Downloader", side_effect=make_downloader):
            engine.download_with_progress()

        assert seen_urls == [mirrored_url, orig_url]

    def test_cancel_does_not_fall_back(self, tmp_path):
        from module.update.update_engine import UpdateCancelledError

        orig_url = "https://github.com/moesnow/March7thAssistant/releases/download/v1/app.7z"
        mirrored_url = f"https://www.gh-proxy.cn/{orig_url}"
        engine = self._make_engine(tmp_path, orig_url)
        seen_urls = []

        def make_downloader(**kwargs):
            seen_urls.append(kwargs["url"])
            d = Mock()
            d.file_name = kwargs["file_name"]
            d.dest_path = kwargs["dest_path"]
            d.download.side_effect = UpdateCancelledError("cancelled")
            return d

        with patch("module.update.update_engine.apply_github_mirror", return_value=mirrored_url), \
             patch("module.update.update_engine.Downloader", side_effect=make_downloader):
            with pytest.raises(UpdateCancelledError):
                engine.download_with_progress()

        assert seen_urls == [mirrored_url]
