import sys

import pytest

from module.update.downloader import (
    DownloadRecovery,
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


@pytest.mark.parametrize("fallback", [False, True])
@pytest.mark.parametrize("broken_notice", [False, True])
def test_download_recovery_signals_only_scheduled_attempts(tmp_path, monkeypatch, fallback, broken_notice):
    from unittest.mock import Mock
    from module.update import downloader
    from module.update.update_engine import UpdateEngine, UpdateError

    session = Mock()
    session.get.side_effect = downloader.requests.ConnectionError("offline")
    monkeypatch.setattr(downloader.requests, "Session", lambda: session)
    sleep = Mock()
    monkeypatch.setattr(downloader.Downloader, "_sleep_with_cancel", sleep)
    aria2 = Mock(side_effect=OSError("offline"))
    monkeypatch.setattr(downloader.Downloader, "_download_with_aria2", aria2)
    recovery = []

    def on_recovery(event):
        recovery.append(event)
        if broken_notice:
            raise RuntimeError("Signal source has been deleted")

    engine = UpdateEngine(logger=Mock(), recovery_callback=on_recovery)
    engine.temp_path = str(tmp_path)
    engine.set_package("https://example.com/test.zip", "test.zip")
    engine.aria2_path = str(tmp_path / "aria2c.exe") if fallback else None
    if fallback:
        (tmp_path / "aria2c.exe").touch()

    with pytest.raises(UpdateError) as exc:
        engine.download_with_progress()

    assert isinstance(exc.value.__cause__, downloader.DownloadError)
    assert str(exc.value.__cause__.__cause__) == "offline"
    assert session.get.call_count == 5
    assert [call.args for call in sleep.call_args_list] == [(2,)] * 4
    expected = [DownloadRecovery.RETRY] * 4
    if fallback:
        expected.append(DownloadRecovery.FALLBACK)
    assert recovery == expected
    assert aria2.call_count == int(fallback)


@pytest.mark.parametrize("cancel_at, attempts", [(DownloadRecovery.RETRY, 1), (DownloadRecovery.FALLBACK, 5)])
def test_cancelling_during_recovery_stops_further_attempts(tmp_path, monkeypatch, cancel_at, attempts):
    from unittest.mock import Mock
    from module.update import downloader
    from module.update.update_engine import UpdateCancelledError, UpdateEngine

    session = Mock()
    session.get.side_effect = downloader.requests.ConnectionError("offline")
    monkeypatch.setattr(downloader.requests, "Session", lambda: session)
    launch = Mock(side_effect=AssertionError("aria2 should not start after cancellation"))
    monkeypatch.setattr(downloader.subprocess, "Popen", launch)
    recovery = []

    def on_recovery(event):
        recovery.append(event)
        if event is cancel_at:
            engine.request_cancel()

    engine = UpdateEngine(logger=Mock(), recovery_callback=on_recovery)
    engine.temp_path = str(tmp_path)
    engine.set_package("https://example.com/test.zip", "test.zip")
    engine.aria2_path = str(tmp_path / "aria2c.exe")
    (tmp_path / "aria2c.exe").touch()
    if cancel_at is DownloadRecovery.FALLBACK:
        monkeypatch.setattr(downloader.Downloader, "_sleep_with_cancel", lambda self, delay: None)

    with pytest.raises(UpdateCancelledError):
        engine.download_with_progress()

    assert recovery[-1] is cancel_at
    assert session.get.call_count == attempts
    launch.assert_not_called()
    assert engine._active_downloader is None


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
