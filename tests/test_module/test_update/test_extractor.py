import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

from module.update import extractor
from module.update.extractor import (
    ExtractionError,
    _find_root_dirs,
    _to_windows_long_path,
    strip_windows_long_path,
    to_windows_long_path,
)


class TestFindRootDirs:
    def test_single_root(self):
        names = ["folder/file1.txt", "folder/file2.txt"]
        assert _find_root_dirs(names) == {"folder"}

    def test_multiple_roots(self):
        names = ["dir1/file1.txt", "dir2/file2.txt"]
        assert _find_root_dirs(names) == {"dir1", "dir2"}

    def test_nested_paths(self):
        names = ["root/sub/file1.txt", "root/sub/deep/file2.txt"]
        assert _find_root_dirs(names) == {"root"}

    def test_empty_list(self):
        assert _find_root_dirs([]) == set()

    def test_single_file_no_dir(self):
        names = ["file.txt"]
        assert _find_root_dirs(names) == set()

    def test_backslash_paths(self):
        names = ["folder\\file1.txt", "folder\\file2.txt"]
        assert _find_root_dirs(names) == {"folder"}

    def test_mixed_paths(self):
        names = ["dir1/file1.txt", "dir2\\file2.txt"]
        assert _find_root_dirs(names) == {"dir1", "dir2"}

    def test_empty_names_ignored(self):
        names = ["", "folder/file.txt", "/"]
        assert _find_root_dirs(names) == {"folder"}


class TestWindowsLongPath:
    def test_non_windows_returns_original(self, monkeypatch):
        monkeypatch.setattr(extractor.os, "name", "posix")
        assert _to_windows_long_path("/tmp/demo") == "/tmp/demo"

    @pytest.mark.skipif(sys.platform != "win32", reason="Windows 路径格式仅在 Windows 测试")
    def test_drive_unc_and_already_prefixed(self):
        assert _to_windows_long_path("") == ""
        assert _to_windows_long_path(r"\\?\C:\foo\bar") == r"\\?\C:\foo\bar"
        assert _to_windows_long_path(r"\\server\share\dir") == r"\\?\UNC\server\share\dir"
        assert _to_windows_long_path(r"\\?\unc\server\share\dir") == r"\\?\UNC\server\share\dir"
        drive = _to_windows_long_path(r"C:\foo\bar\..")
        assert drive == r"\\?\C:\foo"
        assert to_windows_long_path is _to_windows_long_path

    def test_strip_windows_long_path(self):
        assert strip_windows_long_path("") == ""
        assert strip_windows_long_path(r"C:\foo\bar") == r"C:\foo\bar"
        assert strip_windows_long_path(r"\\?\C:\foo\bar") == r"C:\foo\bar"
        assert strip_windows_long_path(r"\\?\UNC\server\share\dir") == r"\\server\share\dir"
        assert strip_windows_long_path(r"\\?\unc\server\share\dir") == r"\\server\share\dir"


class TestExtractWith7za:
    @pytest.mark.skipif(sys.platform != "win32", reason="仅在 Windows 使用随包 7za.exe 测试长路径")
    def test_extract_long_path_over_260_chars(self, tmp_path):
        py7zr = pytest.importorskip("py7zr")
        exe_7za = Path("assets/binary/7za.exe")
        if not exe_7za.is_file():
            pytest.skip("缺少 assets/binary/7za.exe")

        archive_path = tmp_path / "pkg.7z"
        rel_member = (
            "March7thAssistant_full/"
            + "/".join(["segment_" + "a" * 28 for _ in range(4)])
            + "/"
            + "deep_file_" + "b" * 30 + ".txt"
        )
        src_file = tmp_path / "sample.txt"
        src_file.write_text("ok-long-path", encoding="utf-8")
        with py7zr.SevenZipFile(archive_path, mode="w") as archive:
            archive.write(src_file, arcname=rel_member)

        deep_out = tmp_path / ("d_" + "x" * 70) / ("d_" + "y" * 70)
        deep_out.mkdir(parents=True, exist_ok=True)
        expected_file = deep_out / Path(rel_member)
        assert len(str(expected_file)) > 265

        try:
            extracted_root = extractor.extract(str(archive_path), str(deep_out), exe_path=str(exe_7za))
            assert extracted_root == str(deep_out / "March7thAssistant_full")
            long_expected = _to_windows_long_path(str(expected_file))
            assert os.path.isfile(long_expected)
            with open(long_expected, "r", encoding="utf-8") as f:
                assert f.read() == "ok-long-path"
        finally:
            shutil.rmtree(_to_windows_long_path(str(deep_out)), ignore_errors=True)

    def test_extract_failure_logs_and_includes_7za_stderr(self, tmp_path, monkeypatch):
        fake_7za = tmp_path / "7za.exe"
        fake_7za.write_bytes(b"")
        archive_path = tmp_path / "bad.7z"
        archive_path.write_bytes(b"not-a-7z")

        monkeypatch.setattr(extractor, "detect_root_folder", lambda *args, **kwargs: "pkg")
        logs = []

        def fake_run(command, **kwargs):
            assert kwargs.get("capture_output") is True
            raise subprocess.CalledProcessError(
                2,
                command,
                output=b"7-Zip (a) 23.01\r\n",
                stderr="ERROR: 系统找不到指定的路径。\r\n".encode("gbk", errors="replace"),
            )

        monkeypatch.setattr(extractor, "_run_subprocess_with_cancel", fake_run)

        with pytest.raises(ExtractionError) as exc_info:
            extractor.extract(
                str(archive_path),
                str(tmp_path),
                exe_path=str(fake_7za),
                log_fn=lambda level, msg: logs.append((level, msg)),
            )

        msg = str(exc_info.value)
        assert "7za 解压失败 (exit=2)" in msg
        assert "ERROR:" in msg
        assert any(level == "error" and "exit=2" in text and "stderr=" in text for level, text in logs)

    def test_run_subprocess_drains_large_output_without_deadlock(self):
        # 输出远超系统管道缓冲区（~64 KiB），验证不会因写满管道阻塞导致死锁
        script = (
            "import sys; "
            "sys.stdout.buffer.write(b'HEAD_OUT\\n' + b'o' * (180 * 1024) + b'\\nTAIL_OUT\\n'); "
            "sys.stderr.buffer.write(b'ERROR: head_err\\n' + b'e' * (120 * 1024) + b'\\nTAIL_ERR\\n'); "
            "sys.exit(2)"
        )
        started = time.monotonic()
        with pytest.raises(subprocess.CalledProcessError) as exc_info:
            extractor._run_subprocess_with_cancel(
                [sys.executable, "-c", script],
                capture_output=True,
            )
        elapsed = time.monotonic() - started
        assert elapsed < 5.0
        assert exc_info.value.returncode == 2
        assert b"HEAD_OUT" in exc_info.value.stdout
        assert b"TAIL_OUT" in exc_info.value.stdout
        assert b"ERROR: head_err" in exc_info.value.stderr
        assert b"TAIL_ERR" in exc_info.value.stderr

    def test_run_subprocess_preserves_cancel_while_draining(self):
        class _Cancelled(RuntimeError):
            pass

        script = (
            "import sys, time\n"
            "for i in range(100):\n"
            "    sys.stdout.write(f'line {i}\\n'); sys.stdout.flush()\n"
            "    sys.stderr.write(f'err {i}\\n'); sys.stderr.flush()\n"
            "    time.sleep(0.05)\n"
        )
        started = time.monotonic()

        def cancel_after():
            if time.monotonic() - started >= 0.2:
                raise _Cancelled("cancelled")

        with pytest.raises(_Cancelled):
            extractor._run_subprocess_with_cancel(
                [sys.executable, "-c", script],
                cancel_check=cancel_after,
                capture_output=True,
            )
        assert time.monotonic() - started < 3.0

    @pytest.mark.skipif(sys.platform != "win32", reason="仅在 Windows 使用随包 7za.exe 测试不可写路径")
    def test_7za_unwritable_output_dir_fails_promptly(self, tmp_path):
        py7zr = pytest.importorskip("py7zr")
        exe_7za = Path("assets/binary/7za.exe")
        if not exe_7za.is_file():
            pytest.skip("缺少 assets/binary/7za.exe")

        archive_path = tmp_path / "many.7z"
        sample = tmp_path / "sample.txt"
        sample.write_text("payload", encoding="utf-8")
        with py7zr.SevenZipFile(archive_path, mode="w") as archive:
            for i in range(120):
                archive.write(sample, arcname=f"March7thAssistant_full/dir_{i:03d}/item_{i:03d}.txt")

        # 构造同名文件阻断解压目录创建，促使 7za 输出大量错误信息后快速返回失败而不卡死
        blocker = tmp_path / "March7thAssistant_full"
        blocker.write_text("blocker", encoding="utf-8")
        logs = []
        started = time.monotonic()
        with pytest.raises(ExtractionError) as exc_info:
            extractor.extract(
                str(archive_path),
                str(tmp_path),
                exe_path=str(exe_7za),
                log_fn=lambda level, msg: logs.append((level, msg)),
            )
        elapsed = time.monotonic() - started
        assert elapsed < 10.0
        assert "7za 解压失败" in str(exc_info.value)
        assert any(level == "error" and "7za 解压失败" in text for level, text in logs)

    @pytest.mark.skipif(sys.platform != "win32", reason="Windows 长路径前缀仅在 Windows 测试")
    @pytest.mark.parametrize("deep", [False, True])
    def test_7za_executable_uses_runtime_path(self, tmp_path, monkeypatch, deep):
        install = tmp_path / "星铁 安装"
        if deep:
            install = install.joinpath(*["a" * 50 for _ in range(5)])
        fake_7za = str(install / "7za.exe")
        archive_path = tmp_path / "pkg.zip"
        archive_path.write_bytes(b"zip")
        os.makedirs(to_windows_long_path(str(install)), exist_ok=True)
        try:
            with open(to_windows_long_path(fake_7za), "wb") as stream:
                stream.write(b"")

            monkeypatch.setattr(extractor, "detect_root_folder", lambda *args, **kwargs: "pkg")
            captured = []

            def fake_run(command, **kwargs):
                captured.append(command)
                return subprocess.CompletedProcess(command, 0, b"", b"")

            monkeypatch.setattr(extractor, "_run_subprocess_with_cancel", fake_run)
            result = extractor.extract(
                str(archive_path),
                to_windows_long_path(str(tmp_path)),
                exe_path=to_windows_long_path(fake_7za),
            )
            assert result == str(tmp_path / "pkg")
            assert not result.startswith("\\\\?\\")
            assert len(captured) == 1
            assert (len(fake_7za) >= 260) is deep
            expected = to_windows_long_path(fake_7za) if deep else fake_7za
            assert captured[0][0] == expected
        finally:
            shutil.rmtree(to_windows_long_path(str(tmp_path / "星铁 安装")), ignore_errors=True)

    def test_7za_launch_oserror_falls_back_to_shutil(self, tmp_path, monkeypatch):
        import zipfile

        fake_7za = tmp_path / "7za.exe"
        fake_7za.write_bytes(b"not-a-valid-pe")
        archive_path = tmp_path / "pkg.zip"
        with zipfile.ZipFile(archive_path, "w") as zf:
            zf.writestr("pkg/hello.txt", b"fallback-ok")

        def fake_run(command, **kwargs):
            raise FileNotFoundError("path too long or cannot spawn")

        monkeypatch.setattr(extractor, "_run_subprocess_with_cancel", fake_run)
        logs = []
        result = extractor.extract(
            str(archive_path),
            str(tmp_path),
            exe_path=str(fake_7za),
            log_fn=lambda level, msg: logs.append((level, msg)),
        )
        assert result == str(tmp_path / "pkg")
        assert (tmp_path / "pkg" / "hello.txt").read_bytes() == b"fallback-ok"
        assert any(level == "warning" and "shutil" in text for level, text in logs)
