from __future__ import annotations

import io
import os
from pathlib import Path
import plistlib
import stat
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
import zipfile

import pytest
from selenium.common.exceptions import WebDriverException

from module.game import browser_mirror
from module.game.cloud import CloudGameController
from utils.pause import PauseController, RunStopRequested


def _make_zip_bytes(entries: list[tuple[str, bytes | str, int]]) -> bytes:
    """构造测试 ZIP 字节流：entry = (arcname, content_or_link_target, unix_mode)。"""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data, unix_mode in entries:
            info = zipfile.ZipInfo(name)
            info.external_attr = (unix_mode & 0xFFFF) << 16
            payload = data.encode("utf-8") if isinstance(data, str) else data
            zf.writestr(info, payload)
    return buf.getvalue()


class _FakeResponse:
    def __init__(
        self,
        *,
        status_code: int = 200,
        body: bytes = b"",
        json_data=None,
        headers: dict[str, str] | None = None,
        chunk_size_override: int | None = None,
    ):
        self.status_code = status_code
        self._body = body
        self._json_data = json_data
        self.headers = dict(headers or {})
        if "Content-Length" not in self.headers and body:
            self.headers["Content-Length"] = str(len(body))
        self._chunk_size_override = chunk_size_override

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def json(self):
        return self._json_data

    def iter_content(self, chunk_size: int = 8192):
        step = self._chunk_size_override or chunk_size
        for i in range(0, len(self._body), step):
            yield self._body[i : i + step]


class _FakeSession:
    def __init__(self, routes: dict[str, list[_FakeResponse] | _FakeResponse]):
        self.routes = routes
        self.calls: list[str] = []

    def get(self, url: str, **kwargs):
        self.calls.append(url)
        handler = self.routes.get(url)
        if handler is None:
            return _FakeResponse(status_code=404)
        if isinstance(handler, list):
            if not handler:
                return _FakeResponse(status_code=404)
            return handler.pop(0)
        return handler


def test_ensure_integrated_downloads_from_npmmirror_and_preserves_symlinks(tmp_path):
    browser_zip = _make_zip_bytes([
        (
            "chrome-mac-arm64/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing",
            b"#!/bin/sh\necho chrome\n",
            0o100755,
        ),
        (
            "chrome-mac-arm64/Google Chrome for Testing.app/Contents/Frameworks/Framework.framework/Versions/140.0.7339.207/Framework",
            b"binary",
            0o100755,
        ),
        (
            "chrome-mac-arm64/Google Chrome for Testing.app/Contents/Frameworks/Framework.framework/Versions/Current",
            "140.0.7339.207",
            stat.S_IFLNK | 0o777,
        ),
        (
            "chrome-mac-arm64/Google Chrome for Testing.app/Contents/Frameworks/Framework.framework/Framework",
            "Versions/Current/Framework",
            stat.S_IFLNK | 0o777,
        ),
    ])
    driver_zip = _make_zip_bytes([
        ("chromedriver-mac-arm64/chromedriver", b"#!/bin/sh\necho driver\n", 0o100755),
    ])

    mirror_base = "https://registry.npmmirror.com/-/binary/chrome-for-testing"
    session = _FakeSession({
        f"{mirror_base}/140.0.7339.207/mac-arm64/chrome-mac-arm64.zip": _FakeResponse(body=browser_zip),
        f"{mirror_base}/140.0.7339.207/mac-arm64/chromedriver-mac-arm64.zip": _FakeResponse(body=driver_zip),
    })

    browser_path, driver_path = browser_mirror.ensure_integrated_browser_and_driver(
        browser_root=tmp_path,
        version="140.0.7339.207",
        platform_dir="mac-arm64",
        mirror_urls={"chrome": f"{mirror_base}/", "chromedriver": f"{mirror_base}/"},
        session=session,
        system="Darwin",
    )

    assert Path(browser_path).is_file()
    assert Path(driver_path).is_file()
    assert len(session.calls) == 2

    if os.name != "nt":
        current_link = (
            tmp_path
            / "chrome"
            / "mac-arm64"
            / "140.0.7339.207"
            / "Google Chrome for Testing.app"
            / "Contents"
            / "Frameworks"
            / "Framework.framework"
            / "Versions"
            / "Current"
        )
        assert current_link.is_symlink()
        assert os.readlink(current_link) == "140.0.7339.207"
        assert os.access(browser_path, os.X_OK)
        assert os.access(driver_path, os.X_OK)

    # 仅删除驱动后再次调用：应复用已有浏览器，只重新下载驱动。
    Path(driver_path).unlink()
    session2 = _FakeSession({
        f"{mirror_base}/140.0.7339.207/mac-arm64/chromedriver-mac-arm64.zip": _FakeResponse(body=driver_zip),
    })
    b2, d2 = browser_mirror.ensure_integrated_browser_and_driver(
        browser_root=tmp_path,
        version="140.0.7339.207",
        platform_dir="mac-arm64",
        mirror_urls={"chrome": f"{mirror_base}/", "chromedriver": f"{mirror_base}/"},
        session=session2,
        system="Darwin",
    )
    assert b2 == browser_path
    assert Path(d2).is_file()
    assert session2.calls == [f"{mirror_base}/140.0.7339.207/mac-arm64/chromedriver-mac-arm64.zip"]


def test_ensure_integrated_maps_mac64_to_cft_mac_x64_and_supports_win64(tmp_path):
    win_browser_zip = _make_zip_bytes([("chrome-win64/chrome.exe", b"MZ", 0o100666)])
    win_driver_zip = _make_zip_bytes([("chromedriver-win64/chromedriver.exe", b"MZ", 0o100777)])
    mirror_base = "https://registry.npmmirror.com/-/binary/chrome-for-testing"

    session = _FakeSession({
        f"{mirror_base}/140.0.7339.207/win64/chrome-win64.zip": _FakeResponse(body=win_browser_zip),
        f"{mirror_base}/140.0.7339.207/win64/chromedriver-win64.zip": _FakeResponse(body=win_driver_zip),
    })

    browser_path, driver_path = browser_mirror.ensure_integrated_browser_and_driver(
        browser_root=tmp_path,
        version="140.0.7339.207",
        platform_dir="win64",
        mirror_urls=None,
        session=session,
        system="Windows",
    )
    assert Path(browser_path).name == "chrome.exe"
    assert Path(driver_path).name == "chromedriver.exe"
    assert browser_mirror.cft_platform_name("mac64") == "mac-x64"
    assert browser_mirror.cft_platform_name("win-arm64") is None


def test_local_chrome_driver_uses_exact_match_then_build_index_and_cache(tmp_path, monkeypatch):
    mirror_base = "https://registry.npmmirror.com/-/binary/chrome-for-testing"
    driver_zip = _make_zip_bytes([("chromedriver-mac-arm64/chromedriver", b"driver", 0o100755)])

    monkeypatch.setattr(
        browser_mirror,
        "discover_local_browser",
        lambda browser_type, system=None: ("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", "159.0.8154.62"),
    )

    session = _FakeSession({
        # 精确版本 404，触发轻量索引回退至同构建段 .59
        f"{mirror_base}/latest-patch-versions-per-build.json": _FakeResponse(
            json_data={
                "builds": {
                    "159.0.8154": {"version": "159.0.8154.59"},
                    "158.0.8000": {"version": "158.0.8000.10"},
                }
            }
        ),
        f"{mirror_base}/159.0.8154.59/mac-arm64/chromedriver-mac-arm64.zip": _FakeResponse(body=driver_zip),
    })

    result = browser_mirror.ensure_local_browser_driver(
        browser_type="chrome",
        browser_root=tmp_path,
        platform_dir="mac-arm64",
        mirror_urls={"chromedriver": f"{mirror_base}/"},
        session=session,
        system="Darwin",
    )
    assert result is not None
    browser_path, driver_path = result
    assert browser_path.endswith("Google Chrome")
    assert Path(driver_path) == tmp_path / "chromedriver" / "mac-arm64" / "159.0.8154.59" / "chromedriver"
    assert Path(driver_path).is_file()
    assert session.calls == [
        f"{mirror_base}/159.0.8154.62/mac-arm64/chromedriver-mac-arm64.zip",
        f"{mirror_base}/latest-patch-versions-per-build.json",
        f"{mirror_base}/159.0.8154.59/mac-arm64/chromedriver-mac-arm64.zip",
    ]

    # 第二次直接命中同构建段缓存，零网络请求。
    empty_session = _FakeSession({})
    cached_result = browser_mirror.ensure_local_browser_driver(
        browser_type="chrome",
        browser_root=tmp_path,
        platform_dir="mac-arm64",
        mirror_urls={"chromedriver": f"{mirror_base}/"},
        session=empty_session,
        system="Darwin",
    )
    assert cached_result == (browser_path, driver_path)
    assert empty_session.calls == []


def test_local_edge_driver_uses_directory_listing_when_exact_version_missing(tmp_path, monkeypatch):
    mirror_base = "https://registry.npmmirror.com/-/binary/edgedriver"
    edge_zip = _make_zip_bytes([
        ("Driver_Notes/LICENSE", b"MIT", 0o100644),
        ("msedgedriver", b"edge-driver", 0o100755),
    ])

    monkeypatch.setattr(
        browser_mirror,
        "discover_local_browser",
        lambda browser_type, system=None: ("/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge", "159.0.4402.99"),
    )

    session = _FakeSession({
        f"{mirror_base}/": _FakeResponse(
            json_data=[
                {"name": "159.0.4402.50/", "type": "dir"},
                {"name": "159.0.4402.55/", "type": "dir"},
                {"name": "160.0.4410.1/", "type": "dir"},
            ]
        ),
        f"{mirror_base}/159.0.4402.55/edgedriver_mac64_m1.zip": _FakeResponse(body=edge_zip),
    })

    result = browser_mirror.ensure_local_browser_driver(
        browser_type="edge",
        browser_root=tmp_path,
        platform_dir="mac-arm64",
        mirror_urls={"edgedriver": f"{mirror_base}/"},
        session=session,
        system="Darwin",
    )
    assert result is not None
    _, driver_path = result
    assert Path(driver_path) == tmp_path / "msedgedriver" / "mac-arm64" / "159.0.4402.55" / "msedgedriver"
    assert Path(driver_path).is_file()


def test_extract_zip_safely_blocks_zip_slip_and_symlink_escape(tmp_path):
    slip_zip = tmp_path / "slip.zip"
    slip_zip.write_bytes(_make_zip_bytes([("../escape.txt", b"boom", 0o100644)]))
    with pytest.raises(browser_mirror.MirrorDownloadError, match="越界"):
        browser_mirror.extract_zip_safely(slip_zip, tmp_path / "out1")

    link_escape_zip = tmp_path / "link_escape.zip"
    link_escape_zip.write_bytes(_make_zip_bytes([("sub/bad", "../../../etc/passwd", stat.S_IFLNK | 0o777)]))
    with pytest.raises(browser_mirror.MirrorDownloadError, match="符号链接越界"):
        browser_mirror.extract_zip_safely(link_escape_zip, tmp_path / "out2")

    if os.name != "nt":
        traversal_zip = tmp_path / "symlink_write.zip"
        traversal_zip.write_bytes(_make_zip_bytes([
            ("dirlink", "realdir", stat.S_IFLNK | 0o777),
            ("dirlink/file.txt", b"x", 0o100644),
        ]))
        with pytest.raises(browser_mirror.MirrorDownloadError, match="穿过符号链接"):
            browser_mirror.extract_zip_safely(traversal_zip, tmp_path / "out3")


def test_download_rejects_truncated_body_and_cleans_staging(tmp_path, monkeypatch):
    monkeypatch.setattr(browser_mirror, "_sleep_cancellable", lambda _: None)
    truncated = _FakeResponse(body=b"abc", headers={"Content-Length": "100"})
    session = _FakeSession({"https://mirror.example/a.zip": [truncated, truncated, truncated]})

    with pytest.raises(browser_mirror.MirrorDownloadError, match="下载不完整"):
        browser_mirror._download_and_stage_zip(
            url="https://mirror.example/a.zip",
            browser_root=tmp_path,
            dest_dir=tmp_path / "chromedriver" / "mac-arm64" / "140.0.7339.207",
            expected_relpath="chromedriver",
            label="驱动",
            session=session,
        )

    assert not list(tmp_path.glob(".download-*"))
    assert not (tmp_path / "chromedriver").exists()


def test_stop_request_aborts_mirror_download_without_falling_back(tmp_path, monkeypatch):
    control = PauseController()
    control._enabled = True
    monkeypatch.setattr(browser_mirror, "pause_ctl", control)

    class _StoppingResponse(_FakeResponse):
        def iter_content(self, chunk_size: int = 8192):
            yield b"chunk1"
            control.request_stop()
            yield b"chunk2"

    mirror_base = "https://registry.npmmirror.com/-/binary/chrome-for-testing"
    session = _FakeSession({
        f"{mirror_base}/140.0.7339.207/mac-arm64/chrome-mac-arm64.zip": _StoppingResponse(
            body=b"0123456789", headers={"Content-Length": "10"}
        ),
    })

    controller = object.__new__(CloudGameController)
    controller.BROWSER_INSTALL_PATH = str(tmp_path)
    controller.cfg = SimpleNamespace(
        browser_type="integrated",
        browser_download_use_mirror=True,
        browser_mirror_urls={"chrome": f"{mirror_base}/", "chromedriver": f"{mirror_base}/"},
    )
    controller.logger = MagicMock()
    controller._get_platform_dir = lambda: "mac-arm64"
    controller._get_integrated_browser_path = lambda root=None: str(
        tmp_path / "chrome" / "mac-arm64" / "140.0.7339.207" / "Google Chrome for Testing.app" / "Contents" / "MacOS" / "Google Chrome for Testing"
    )
    controller._get_integrated_driver_path = lambda root=None: str(
        tmp_path / "chromedriver" / "mac-arm64" / "140.0.7339.207" / "chromedriver"
    )

    real_ensure = browser_mirror.ensure_integrated_browser_and_driver
    monkeypatch.setattr(
        browser_mirror,
        "ensure_integrated_browser_and_driver",
        lambda **kw: real_ensure(**kw, session=session, system="Darwin"),
    )

    with patch("module.game.cloud.SeleniumManager") as sm_cls:
        with pytest.raises(RunStopRequested):
            controller._prepare_browser_and_driver("chrome", integrated=True)
        sm_cls.assert_not_called()

    assert not list(tmp_path.glob(".download-*"))


def test_read_macos_bundle_version_reads_info_plist_without_spawning_browser(tmp_path):
    app_contents = tmp_path / "Google Chrome.app" / "Contents"
    macos_dir = app_contents / "MacOS"
    macos_dir.mkdir(parents=True)
    binary = macos_dir / "Google Chrome"
    binary.write_bytes(b"")
    with open(app_contents / "Info.plist", "wb") as fh:
        plistlib.dump({"CFBundleShortVersionString": "159.0.8154.59"}, fh)

    assert browser_mirror._read_macos_bundle_version(binary) == "159.0.8154.59"


def test_cloud_controller_uses_direct_mirror_and_falls_back_cleanly_without_broken_mirror_flags(tmp_path, monkeypatch):
    controller = object.__new__(CloudGameController)
    controller.BROWSER_INSTALL_PATH = str(tmp_path)
    controller.cfg = SimpleNamespace(
        browser_type="integrated",
        browser_download_use_mirror=True,
        browser_mirror_urls={
            "chrome": "https://registry.npmmirror.com/-/binary/chrome-for-testing/",
            "chromedriver": "https://registry.npmmirror.com/-/binary/chrome-for-testing/",
            "edgedriver": "https://registry.npmmirror.com/-/binary/edgedriver/",
        },
    )
    controller.logger = MagicMock()
    controller._get_platform_dir = lambda: "mac-arm64"
    browser_target = tmp_path / "chrome" / "mac-arm64" / "140.0.7339.207" / "chrome"
    driver_target = tmp_path / "chromedriver" / "mac-arm64" / "140.0.7339.207" / "chromedriver"
    controller._get_integrated_browser_path = lambda root=None: str(browser_target)
    controller._get_integrated_driver_path = lambda root=None: str(driver_target)

    # 场景 1：直链镜像成功时，绝不调用 SeleniumManager。
    def fake_mirror_ok(**kwargs):
        browser_target.parent.mkdir(parents=True, exist_ok=True)
        driver_target.parent.mkdir(parents=True, exist_ok=True)
        browser_target.write_bytes(b"ok")
        driver_target.write_bytes(b"ok")
        return str(browser_target), str(driver_target)

    monkeypatch.setattr(browser_mirror, "ensure_integrated_browser_and_driver", fake_mirror_ok)
    with patch("module.game.cloud.SeleniumManager") as sm_cls:
        assert controller._prepare_browser_and_driver("chrome", integrated=True) == (
            str(browser_target),
            str(driver_target),
        )
        sm_cls.assert_not_called()

    # 场景 2：直链镜像失败后，回退至 SeleniumManager 官方源（不带失效的 mirror 参数，且带 --avoid-stats）。
    browser_target.unlink()
    driver_target.unlink()
    monkeypatch.setattr(
        browser_mirror,
        "ensure_integrated_browser_and_driver",
        MagicMock(side_effect=browser_mirror.MirrorDownloadError("镜像超时")),
    )
    sm_instance = MagicMock()
    with patch("module.game.cloud.SeleniumManager", return_value=sm_instance):
        controller._prepare_browser_and_driver("chrome", integrated=True)
    sm_args = sm_instance.binary_paths.call_args.args[0]
    assert "--avoid-stats" in sm_args
    assert "--browser-mirror-url" not in sm_args
    assert "--driver-mirror-url" not in sm_args

    # 场景 3：本地 Edge 镜像失败时，回退至官方源且不传 npmmirror（避免 LATEST_RELEASE 404）。
    controller.cfg.browser_type = "edge"
    monkeypatch.setattr(
        browser_mirror,
        "ensure_local_browser_driver",
        MagicMock(side_effect=browser_mirror.MirrorDownloadError("未找到兼容版本")),
    )
    sm_edge = MagicMock()
    sm_edge.binary_paths.return_value = {"browser_path": "/edge", "driver_path": "/msedgedriver"}
    with patch("module.game.cloud.SeleniumManager", return_value=sm_edge):
        assert controller._prepare_browser_and_driver("edge", integrated=False) == ("/edge", "/msedgedriver")
    edge_args = sm_edge.binary_paths.call_args.args[0]
    assert "--avoid-stats" in edge_args
    assert "--driver-mirror-url" not in edge_args

    # 场景 4：镜像与回退同时失败时，错误消息同时保留两侧诊断信息。
    sm_edge.binary_paths.side_effect = WebDriverException("network down")
    with patch("module.game.cloud.SeleniumManager", return_value=sm_edge):
        with pytest.raises(RuntimeError, match="镜像源：未找到兼容版本.*官方源回退："):
            controller._prepare_browser_and_driver("edge", integrated=False)
