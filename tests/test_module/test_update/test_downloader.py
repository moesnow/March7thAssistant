import sys

import pytest

from module.update.downloader import (
    format_size,
    resolve_filename_from_content_disposition,
    normalize_sha256,
    build_download_error_message,
    build_checksum_mismatch_detail,
)


class TestFormatSize:
    def test_bytes(self):
        assert format_size(100) == "100 B"

    def test_kilobytes(self):
        assert format_size(1024) == "1.0 KB"

    def test_megabytes(self):
        assert format_size(1024 * 1024) == "1.0 MB"

    def test_gigabytes(self):
        assert format_size(1024 * 1024 * 1024) == "1.0 GB"

    def test_none(self):
        assert format_size(None) == "--"

    def test_zero(self):
        assert format_size(0) == "0 B"

    def test_large_number(self):
        result = format_size(5 * 1024 * 1024 * 1024)
        assert "GB" in result


class TestResolveFilenameFromContentDisposition:
    def test_inline_filename(self):
        header = 'inline; filename="test.zip"'
        assert resolve_filename_from_content_disposition(header) == "test.zip"

    def test_attachment_filename(self):
        header = 'attachment; filename="app.exe"'
        assert resolve_filename_from_content_disposition(header) == "app.exe"

    def test_rfc5987_filename(self):
        header = "attachment; filename*=UTF-8''%E4%B8%AD%E6%96%87.zip"
        result = resolve_filename_from_content_disposition(header)
        assert result is not None
        assert result.endswith(".zip")

    def test_none_header(self):
        assert resolve_filename_from_content_disposition(None) is None

    def test_empty_header(self):
        assert resolve_filename_from_content_disposition("") is None

    def test_no_filename(self):
        header = "attachment"
        assert resolve_filename_from_content_disposition(header) is None

    def test_path_traversal_blocked(self):
        header = 'attachment; filename="../../../etc/passwd"'
        result = resolve_filename_from_content_disposition(header)
        assert result == "passwd"


class TestNormalizeSha256:
    def test_valid(self):
        sha = "a" * 64
        assert normalize_sha256(sha) == sha

    def test_with_prefix(self):
        sha = f"sha256:{'a' * 64}"
        assert normalize_sha256(sha) == "a" * 64

    def test_empty(self):
        assert normalize_sha256("") == ""

    def test_none(self):
        assert normalize_sha256(None) == ""


class TestBuildDownloadErrorMessage:
    def test_generic_error(self):
        error = Exception("test error")
        result = build_download_error_message(error)
        assert "test error" in result

    def test_checksum_mismatch(self):
        from module.update.downloader import ChecksumMismatchError
        error = ChecksumMismatchError("checksum failed")
        result = build_download_error_message(error)
        assert "checksum failed" in result


class TestBuildChecksumMismatchDetail:
    def test_detail_message(self):
        result = build_checksum_mismatch_detail("abc123", "def456")
        assert "abc123" in result
        assert "def456" in result


class TestAria2LongPath:
    @pytest.mark.parametrize("deep", [False, True])
    def test_download_with_aria2_uses_runtime_path_for_executable(self, tmp_path, monkeypatch, deep):
        import os
        import shutil
        import sys
        from unittest.mock import Mock
        from module.update import downloader as dl_mod
        from module.update.extractor import to_windows_long_path

        if deep and sys.platform != "win32":
            pytest.skip("Windows 扩展路径")
        install = tmp_path / "星铁 安装"
        if deep:
            install = install.joinpath(*["a" * 50 for _ in range(5)])
        aria2 = str(install / "aria2c.exe")
        dest = str(tmp_path / "pkg.7z")
        os.makedirs(to_windows_long_path(str(install)), exist_ok=True)
        try:
            with open(to_windows_long_path(aria2), "wb") as stream:
                stream.write(b"")
            dl = dl_mod.Downloader(
                url="https://example.com/pkg.7z",
                dest_path=to_windows_long_path(dest) if sys.platform == "win32" else dest,
                file_name="pkg.7z",
                aria2_path=to_windows_long_path(aria2) if sys.platform == "win32" else aria2,
                log_fn=Mock(),
            )
            proc = Mock()
            proc.poll.return_value = 0
            popen = Mock(return_value=proc)
            monkeypatch.setattr(dl_mod.subprocess, "Popen", popen)

            dl._download_with_aria2([])
            popen.assert_called_once()
            cmd = popen.call_args.args[0]
            if sys.platform == "win32":
                assert (len(aria2) >= 260) is deep
                expected = to_windows_long_path(aria2) if deep else aria2
            else:
                expected = aria2
            assert cmd[0] == expected
            assert f"--dir={tmp_path}" in cmd
        finally:
            shutil.rmtree(to_windows_long_path(str(tmp_path / "星铁 安装")), ignore_errors=True)


class TestDownloaderDeepPath:
    @pytest.mark.skipif(sys.platform != "win32", reason="Windows 扩展路径仅在 Windows 测试")
    def test_requests_download_and_sha256_verify_on_deep_dest_path(self, tmp_path, monkeypatch):
        import hashlib
        import os
        import shutil
        from unittest.mock import Mock
        from module.update import downloader as dl_mod
        from module.update.extractor import to_windows_long_path

        payload = b"march7th-deep-download-payload"
        expected_sha = hashlib.sha256(payload).hexdigest()
        deep_dir = tmp_path.joinpath(*["d" + "x" * 50 for _ in range(5)])
        dest = deep_dir / "March7thAssistant_full.7z"
        assert len(str(dest)) >= 260
        os.makedirs(to_windows_long_path(str(deep_dir)), exist_ok=True)
        try:
            class _FakeResponse:
                status_code = 200
                url = "https://example.com/March7thAssistant_full.7z"
                headers = {"content-length": str(len(payload))}

                def __enter__(self):
                    return self

                def __exit__(self, *args):
                    return False

                def raise_for_status(self):
                    return None

                def iter_content(self, chunk_size=8192):
                    yield payload

            class _FakeSession:
                def get(self, *args, **kwargs):
                    return _FakeResponse()

                def close(self):
                    return None

            monkeypatch.setattr(dl_mod.requests, "Session", _FakeSession)

            dl = dl_mod.Downloader(
                url="https://example.com/March7thAssistant_full.7z",
                dest_path=str(dest),
                file_name="March7thAssistant_full.7z",
                sha256=expected_sha,
                checksum_in_subprocess=True,
                log_fn=Mock(),
            )
            dl._download_with_requests(None)
            dl._verify_sha256()
            assert dl._calculate_sha256_in_process(str(dest)) == expected_sha
            assert dl._calculate_sha256_in_subprocess(str(dest)) == expected_sha

            # 校验不匹配时也能删除超长路径文件
            dl.sha256 = "0" * 64
            with pytest.raises(dl_mod.ChecksumMismatchError):
                dl._verify_sha256()
            assert not os.path.exists(to_windows_long_path(str(dest)))
        finally:
            shutil.rmtree(to_windows_long_path(str(tmp_path / ("d" + "x" * 50))), ignore_errors=True)
