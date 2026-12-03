import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from module.update import extractor
from module.update.extractor import ExtractionError, _find_root_dirs, _to_windows_long_path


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
        drive = _to_windows_long_path(r"C:\foo\bar\..")
        assert drive == r"\\?\C:\foo"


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
