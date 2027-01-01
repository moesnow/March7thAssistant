# coding:utf-8
"""macOS 打包版（.app）自动更新、GitHub / Mirror酱 双渠道与 Sparkle 风格原子换包测试。"""
from __future__ import annotations

import os
import plistlib
import stat
import struct
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PySide6.QtWidgets import QWidget

from app.card import messagebox_custom
from app.card.messagebox_custom import MessageBoxUpdate
from app.content import PageHost, build_page
from app.tools import check_update
from module.config import cfg
from module.content_visibility import Visibility
from module.settings_registry import find_setting
from module.update import macos_updater, update_window, version_check
from module.update.update_engine import UpdateError
from tasks.version import app_update
from utils import paths
from utils.tasks import supported_tasks, task_is_supported


MIXED_RELEASE_ASSETS = [
    {
        "name": "March7thAssistant_full.zip",
        "browser_download_url": "https://github.com/moesnow/March7thAssistant/releases/download/v2026.12.20/March7thAssistant_full.zip",
        "digest": "sha256:" + "1" * 64,
    },
    {
        "name": "update.7z",
        "browser_download_url": "https://github.com/moesnow/March7thAssistant/releases/download/v2026.12.20/update.7z",
        "digest": "sha256:" + "2" * 64,
    },
    {
        "name": "March7thAssistant_full_android.apk",
        "browser_download_url": "https://github.com/moesnow/March7thAssistant/releases/download/v2026.12.20/March7thAssistant_full_android.apk",
        "digest": "sha256:" + "3" * 64,
    },
    {
        "name": "March7thAssistant_full_macos_arm64.dmg",
        "browser_download_url": "https://github.com/moesnow/March7thAssistant/releases/download/v2026.12.20/March7thAssistant_full_macos_arm64.dmg",
        "digest": "sha256:" + "a" * 64,
    },
]


def _enable_macos_bundle_env(monkeypatch, *, machine: str = "arm64", mac_ver: str = "15.2"):
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(paths, "is_macos_app_bundle", lambda executable=None: True)
    monkeypatch.setattr(messagebox_custom, "is_macos_app_bundle", lambda executable=None: True)
    monkeypatch.setattr(version_check.platform, "machine", lambda: machine)
    monkeypatch.setattr(version_check.platform, "mac_ver", lambda: (mac_ver, ("", "", ""), machine))


def _make_fake_arm64_macho(path: Path) -> None:
    # 最小 64 位小端 arm64 Mach-O 头（MH_MAGIC_64 + CPU_TYPE_ARM64）
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(struct.pack("<II", 0xFEEDFACF, 0x0100000C) + b"\x00" * 24)
    os.chmod(path, 0o755)


def _make_fake_x86_64_macho(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(struct.pack("<II", 0xFEEDFACF, 0x01000007) + b"\x00" * 24)
    os.chmod(path, 0o755)


def _make_fake_app_bundle(
    app_dir: Path,
    *,
    version: str = "v2026.12.20",
    bundle_id: str = macos_updater.MACOS_BUNDLE_IDENTIFIER,
    min_os: str = "15.0",
    arm64: bool = True,
) -> Path:
    contents = app_dir / "Contents"
    macos_dir = contents / "MacOS"
    res_dir = contents / "Resources" / "assets" / "config"
    macos_dir.mkdir(parents=True, exist_ok=True)
    res_dir.mkdir(parents=True, exist_ok=True)

    plist = {
        "CFBundleIdentifier": bundle_id,
        "CFBundleShortVersionString": version.lstrip("v"),
        "CFBundleVersion": "20261220.9.0",
        "LSMinimumSystemVersion": min_os,
    }
    with (contents / "Info.plist").open("wb") as fh:
        plistlib.dump(plist, fh)

    maker = _make_fake_arm64_macho if arm64 else _make_fake_x86_64_macho
    maker(macos_dir / macos_updater.MACOS_APP_EXECUTABLE)
    maker(macos_dir / macos_updater.MACOS_CLI_EXECUTABLE)
    (res_dir / "version.txt").write_text(f"{version}\n", encoding="utf-8")
    return app_dir


class TestMacosBundleCapabilityAndChannels:
    def test_supports_in_app_update_distinguishes_bundle_from_source(self, monkeypatch):
        _enable_macos_bundle_env(monkeypatch, machine="arm64", mac_ver="15.2")
        assert version_check.is_macos_bundle_update_supported() is True
        assert version_check.supports_in_app_update() is True
        assert version_check.supports_in_app_update("darwin") is True

        # 源码运行仍不支持应用内更新
        monkeypatch.setattr(paths, "is_macos_app_bundle", lambda executable=None: False)
        assert version_check.is_macos_bundle_update_supported() is False
        assert version_check.supports_in_app_update("darwin") is False

        # Intel 或 macOS 14 不支持
        assert version_check.is_macos_bundle_update_supported(
            platform_name="darwin", is_bundle=True, machine="x86_64", mac_ver="15.2"
        ) is False
        assert version_check.is_macos_bundle_update_supported(
            platform_name="darwin", is_bundle=True, machine="arm64", mac_ver="14.7"
        ) is False

    def test_github_channel_picks_macos_dmg_and_digest(self, monkeypatch):
        _enable_macos_bundle_env(monkeypatch)
        monkeypatch.setattr(version_check, "get_local_version", lambda: "v2026.12.12")
        monkeypatch.setattr(version_check, "get_update_download_requests_proxies", lambda: None)
        monkeypatch.setattr(version_check, "get_update_requests_proxy_description", lambda: "")
        monkeypatch.setattr(version_check, "get_github_api_auth_headers", lambda: {})
        monkeypatch.setattr(version_check, "_find_fastest_api", lambda urls, **kwargs: urls[0])

        release = {
            "tag_name": "v2026.12.20",
            "body": "- 新增 macOS 自动更新",
            "html_url": "https://github.com/moesnow/March7thAssistant/releases/tag/v2026.12.20",
            "assets": MIXED_RELEASE_ASSETS,
        }
        monkeypatch.setattr(
            version_check.requests,
            "get",
            Mock(return_value=Mock(status_code=200, json=Mock(return_value=release))),
        )

        info = version_check.check_for_update("GitHub", prerelease=False)

        assert info is not None
        assert info.source == "GitHub"
        assert info.file_name == "March7thAssistant_full_macos_arm64.dmg"
        assert info.url.endswith("/March7thAssistant_full_macos_arm64.dmg")
        assert info.sha256 == "a" * 64
        assert info.has_compatible_macos_dmg is True

    def test_github_403_fallback_picks_macos_dmg_and_sha256_from_expanded_assets(self, monkeypatch):
        _enable_macos_bundle_env(monkeypatch)
        monkeypatch.setattr(version_check, "get_local_version", lambda: "v2026.12.12")
        monkeypatch.setattr(version_check, "get_update_download_requests_proxies", lambda: None)
        monkeypatch.setattr(version_check, "get_update_requests_proxy_description", lambda: "")
        monkeypatch.setattr(version_check, "get_github_api_auth_headers", lambda: {})
        monkeypatch.setattr(version_check, "_find_fastest_api", lambda urls, **kwargs: urls[0])

        tag = "v2026.12.20"
        releases = "https://github.com/moesnow/March7thAssistant/releases"
        expanded_html = f'''
            <li><a href="{releases}/download/{tag}/March7thAssistant_full.zip">win</a>
                <clipboard-copy value="sha256:{'1' * 64}"></clipboard-copy></li>
            <li><a href="{releases}/download/{tag}/March7thAssistant_full_macos_arm64.dmg">mac</a>
                <clipboard-copy value="sha256:{'d' * 64}"></clipboard-copy></li>
        '''
        http_get = Mock(side_effect=[
            Mock(status_code=403),
            Mock(status_code=302, headers={"Location": f"/moesnow/March7thAssistant/releases/tag/{tag}"}),
            Mock(status_code=200, text=expanded_html),
        ])
        monkeypatch.setattr(version_check.requests, "get", http_get)

        info = version_check.check_for_update("GitHub", prerelease=False)

        assert info is not None
        assert info.version == tag
        assert info.file_name == "March7thAssistant_full_macos_arm64.dmg"
        assert info.url == f"{releases}/download/{tag}/March7thAssistant_full_macos_arm64.dmg"
        assert info.sha256 == "d" * 64
        assert info.has_compatible_macos_dmg is True

    def test_github_missing_dmg_raises_by_default_and_degrades_when_allowed(self, monkeypatch):
        _enable_macos_bundle_env(monkeypatch)
        monkeypatch.setattr(version_check, "get_local_version", lambda: "v2026.12.12")
        monkeypatch.setattr(version_check, "get_update_download_requests_proxies", lambda: None)
        monkeypatch.setattr(version_check, "get_update_requests_proxy_description", lambda: "")
        monkeypatch.setattr(version_check, "get_github_api_auth_headers", lambda: {})
        monkeypatch.setattr(version_check, "_find_fastest_api", lambda urls, **kwargs: urls[0])

        win_only_release = {
            "tag_name": "v2026.12.20",
            "body": "- 仅 Windows 热修",
            "html_url": "https://github.com/moesnow/March7thAssistant/releases/tag/v2026.12.20",
            "assets": [MIXED_RELEASE_ASSETS[0], MIXED_RELEASE_ASSETS[1]],
        }
        monkeypatch.setattr(
            version_check.requests,
            "get",
            Mock(return_value=Mock(status_code=200, json=Mock(return_value=win_only_release))),
        )

        with pytest.raises(version_check.VersionCheckError, match="暂未提供兼容的 macOS 安装包"):
            version_check.check_for_update("GitHub", prerelease=False)

        info = version_check.check_for_update("GitHub", prerelease=False, allow_missing_asset=True)
        assert info is not None
        assert info.url == ""
        assert info.file_name == ""
        assert info.has_compatible_macos_dmg is False

    @pytest.mark.parametrize("prerelease", [False, True])
    def test_mirrorchyan_channel_queries_darwin_arm64_and_returns_dmg(self, monkeypatch, prerelease):
        _enable_macos_bundle_env(monkeypatch)
        monkeypatch.setattr(version_check, "get_local_version", lambda: "v2026.12.12")
        monkeypatch.setattr(version_check, "get_update_download_requests_proxies", lambda: None)
        monkeypatch.setattr(version_check, "get_update_requests_proxy_description", lambda: "")

        captured_urls: list[str] = []

        def fake_get(url, timeout=10, proxies=None):
            captured_urls.append(url)
            return Mock(
                status_code=200,
                json=Mock(return_value={
                    "code": 0,
                    "msg": "success",
                    "data": {
                        "version_name": "v2026.12.20-beta1" if prerelease else "v2026.12.20",
                        "url": "https://cdn.mirrorchyan.com/dl/March7thAssistant_full_macos_arm64.dmg?token=secret",
                        "sha256": "a" * 64,
                        "update_type": "full",
                        "release_note": "- macOS MirrorChyan 测试",
                    },
                }),
            )

        monkeypatch.setattr(version_check.requests, "get", fake_get)

        info = version_check.check_for_update(
            "MirrorChyan",
            cdk="DEMO-CDK-123",
            prerelease=prerelease,
            mirrorchyan_fallback=False,
        )

        assert len(captured_urls) == 1
        assert "os=darwin&arch=arm64" in captured_urls[0]
        assert "user_agent=m7a_app_macos" in captured_urls[0]
        assert ("channel=beta" in captured_urls[0]) is prerelease
        assert info is not None
        assert info.source == "MirrorChyan"
        assert info.file_name == "March7thAssistant_full_macos_arm64.dmg"
        assert info.sha256 == "a" * 64
        assert info.has_compatible_macos_dmg is True

    def test_mirrorchyan_rejects_incremental_type_on_macos(self, monkeypatch):
        _enable_macos_bundle_env(monkeypatch)
        monkeypatch.setattr(version_check, "get_local_version", lambda: "v2026.12.12")
        monkeypatch.setattr(version_check, "get_update_download_requests_proxies", lambda: None)
        monkeypatch.setattr(version_check, "get_update_requests_proxy_description", lambda: "")
        monkeypatch.setattr(
            version_check.requests,
            "get",
            Mock(return_value=Mock(
                status_code=200,
                json=Mock(return_value={
                    "code": 0,
                    "data": {
                        "version_name": "v2026.12.20",
                        "url": "https://cdn.mirrorchyan.com/dl/patch.zip",
                        "sha256": "b" * 64,
                        "update_type": "incremental",
                    },
                }),
            )),
        )

        with pytest.raises(version_check.VersionCheckError, match="不受支持的 macOS 更新包类型"):
            version_check.check_for_update("MirrorChyan", cdk="DEMO", mirrorchyan_fallback=False)

    def test_mirrorchyan_error_codes_and_cdk_validation_on_macos(self, monkeypatch):
        _enable_macos_bundle_env(monkeypatch)
        monkeypatch.setattr(version_check, "get_local_version", lambda: "v2026.12.12")
        monkeypatch.setattr(version_check, "get_update_download_requests_proxies", lambda: None)

        monkeypatch.setattr(
            version_check.requests,
            "get",
            Mock(return_value=Mock(
                status_code=404,
                json=Mock(return_value={"code": 8001, "msg": "resource not found"}),
            )),
        )
        with pytest.raises(version_check.VersionCheckError) as exc:
            version_check._check_mirrorchyan("DEMO", False, "v2026.12.12")
        assert exc.value.error_code == 8001
        assert "暂未提供当前平台或通道的更新包" in str(exc.value)

        # validate_mirrorchyan_cdk 不携带 os/arch，确保项目级 CDK 查询通用
        captured: list[str] = []

        def fake_validate(url, timeout=10, proxies=None):
            captured.append(url)
            return Mock(
                status_code=200,
                json=Mock(return_value={"code": 0, "data": {"cdk_expired_time": 1893456000}}),
            )

        monkeypatch.setattr(version_check.requests, "get", fake_validate)
        assert version_check.validate_mirrorchyan_cdk("MY-CDK") == 1893456000
        assert len(captured) == 1
        assert "os=darwin" not in captured[0]
        assert "user_agent=m7a_app_macos" in captured[0]


class TestMacosDualChannelGuiAndCli:
    def test_update_thread_populates_both_github_and_mirrorchyan_directly_from_mirrorchyan_on_macos_bundle(self, monkeypatch):
        from module.update import release_manifest

        _enable_macos_bundle_env(monkeypatch)
        config = Mock(
            update_source="MirrorChyan",
            mirrorchyan_cdk="VALID-CDK",
            update_prerelease_enable=False,
            update_full_enable=True,
            version="v2026.12.12",
        )
        monkeypatch.setattr(check_update, "cfg", config)
        monkeypatch.setattr(version_check, "get_local_version", lambda: config.version)
        monkeypatch.setattr(version_check, "get_update_download_requests_proxies", lambda: None)
        monkeypatch.setattr(version_check, "get_update_requests_proxy_description", lambda: "")
        monkeypatch.setattr(version_check, "get_github_api_auth_headers", lambda: {})

        manifest = release_manifest.ReleaseManifest(
            version=1,
            tag="v2026.12.20",
            assets=(
                release_manifest.ReleaseAssetMeta("March7thAssistant_full_macos_arm64.dmg", "macos", "arm64", "full", 223092224, "a" * 64),
            ),
        )
        note = release_manifest.embed_manifest_comment("- macOS 自动更新正式版", manifest)
        mc_resp = {
            "code": 0,
            "data": {
                "version_name": "v2026.12.20",
                "url": "https://cdn.mirrorchyan.com/dl/March7thAssistant_full_macos_arm64.dmg",
                "sha256": "a" * 64,
                "update_type": "full",
                "release_note": note,
            },
        }
        http_get = Mock(return_value=Mock(status_code=200, json=Mock(return_value=mc_resp)))
        monkeypatch.setattr(version_check.requests, "get", http_get)

        thread = check_update.UpdateThread(5, False)
        statuses = []
        thread.updateSignal.connect(statuses.append)
        thread.run()

        assert http_get.call_count == 1
        assert "mirrorchyan.com" in http_get.call_args.args[0]
        assert statuses == [check_update.UpdateStatus.UPDATE_AVAILABLE]
        assert thread.github_assert_name == "March7thAssistant_full_macos_arm64.dmg"
        assert thread.github_assert_sha256 == "a" * 64
        assert thread.mirrorchyan_assert_name == "March7thAssistant_full_macos_arm64.dmg"
        assert thread.mirrorchyan_assert_sha256 == "a" * 64
        assert thread.mirror_version_mismatch is False
        assert thread.mirror_unavailable_reason == ""

    def test_update_thread_detects_macos_sha256_mismatch_and_8001_gracefully(self, monkeypatch):
        from module.update import release_manifest

        _enable_macos_bundle_env(monkeypatch)
        config = Mock(
            update_source="MirrorChyan",
            mirrorchyan_cdk="VALID-CDK",
            update_prerelease_enable=False,
            update_full_enable=True,
            version="v2026.12.12",
        )
        monkeypatch.setattr(check_update, "cfg", config)
        monkeypatch.setattr(version_check, "get_local_version", lambda: config.version)
        monkeypatch.setattr(version_check, "get_update_download_requests_proxies", lambda: None)
        monkeypatch.setattr(version_check, "get_update_requests_proxy_description", lambda: "")
        monkeypatch.setattr(version_check, "get_github_api_auth_headers", lambda: {})

        manifest = release_manifest.ReleaseManifest(
            version=1,
            tag="v2026.12.20",
            assets=(
                release_manifest.ReleaseAssetMeta("March7thAssistant_full_macos_arm64.dmg", "macos", "arm64", "full", 223092224, "a" * 64),
            ),
        )
        note = release_manifest.embed_manifest_comment("- 更新日志", manifest)

        gh_release = {
            "tag_name": "v2026.12.20",
            "body": note,
            "html_url": "https://github.com/moesnow/March7thAssistant/releases/tag/v2026.12.20",
            "assets": MIXED_RELEASE_ASSETS,
        }
        # 1) Mirror酱直连返回与日志清单不一致的 SHA-256 -> 标记 mirror_version_mismatch，保留从清单恢复的 GitHub 渠道
        http_get_1 = Mock(return_value=Mock(status_code=200, json=Mock(return_value={
            "code": 0,
            "data": {
                "version_name": "v2026.12.20",
                "url": "https://cdn.mirrorchyan.com/dl/March7thAssistant_full_macos_arm64.dmg",
                "sha256": "f" * 64,
                "update_type": "full",
                "release_note": note,
            },
        })))
        monkeypatch.setattr(version_check.requests, "get", http_get_1)
        t1 = check_update.UpdateThread(5, False)
        s1 = []
        t1.updateSignal.connect(s1.append)
        t1.run()
        assert http_get_1.call_count == 1
        assert s1 == [check_update.UpdateStatus.UPDATE_AVAILABLE]
        assert t1.mirror_version_mismatch is True
        assert t1.mirrorchyan_assert_url == ""
        assert t1.github_assert_url.endswith(".dmg")
        assert t1.github_assert_sha256 == "a" * 64

        # 2) MirrorChyan 返回 8001（平台/通道尚未上传）-> 回退到 GitHub 查询，保留 GitHub 更新
        http_get_2 = Mock(side_effect=[
            Mock(status_code=404, json=Mock(return_value={"code": 8001, "msg": "not found"})),
            Mock(status_code=200, json=Mock(return_value=gh_release)),
        ])
        monkeypatch.setattr(version_check.requests, "get", http_get_2)
        t2 = check_update.UpdateThread(5, False)
        s2 = []
        t2.updateSignal.connect(s2.append)
        t2.run()
        assert http_get_2.call_count == 2
        assert "mirrorchyan.com" in http_get_2.call_args_list[0].args[0]
        assert "api.github.com" in http_get_2.call_args_list[1].args[0]
        assert s2 == [check_update.UpdateStatus.UPDATE_AVAILABLE]
        assert t2.mirror_unavailable_reason != ""
        assert t2.mirrorchyan_assert_url == ""
        assert t2.github_assert_url.endswith(".dmg")

    def test_macos_github_failure_recovers_dmg_from_mirrorchyan_without_cdk(self, monkeypatch):
        from module.update import release_manifest

        _enable_macos_bundle_env(monkeypatch)
        monkeypatch.setattr(version_check, "get_local_version", lambda: "v2026.12.12")
        monkeypatch.setattr(version_check, "get_update_download_requests_proxies", lambda: None)
        monkeypatch.setattr(version_check, "get_update_requests_proxy_description", lambda: "")
        monkeypatch.setattr(version_check, "get_github_api_auth_headers", lambda: {})

        manifest = release_manifest.ReleaseManifest(
            version=1,
            tag="v2026.12.20",
            assets=(
                release_manifest.ReleaseAssetMeta("March7thAssistant_full_macos_arm64.dmg", "macos", "arm64", "full", 223092224, "a" * 64),
            ),
        )
        note = release_manifest.embed_manifest_comment("- macOS 无 CDK 回退", manifest)
        http_get = Mock(side_effect=[
            OSError("github unreachable"),
            Mock(status_code=200, json=Mock(return_value={
                "code": 0,
                "data": {"version_name": "v2026.12.20", "release_note": note},
            })),
        ])
        monkeypatch.setattr(version_check.requests, "get", http_get)

        info = version_check.check_for_update("GitHub", prerelease=False)

        assert http_get.call_count == 2
        assert "cdk=" not in http_get.call_args_list[1].args[0]
        assert info is not None
        assert info.source == "GitHub"
        assert info.file_name == "March7thAssistant_full_macos_arm64.dmg"
        assert info.sha256 == "a" * 64
        assert info.has_compatible_macos_dmg is True

    def test_settings_and_dialog_enable_dual_channel_on_macos_bundle(self, qtbot, tmp_path, monkeypatch):
        from ruamel.yaml import YAML

        _enable_macos_bundle_env(monkeypatch)
        fake_cfg = SimpleNamespace(
            control_backend="playcover",
            ui_profile="touch_720",
            get_value=lambda key, default=None: {"control_backend": "playcover", "ui_profile": "touch_720"}.get(key, default),
        )
        vis = Visibility.read(fake_cfg, platform="darwin")
        assert vis.setting(find_setting("mirrorchyan_cdk")) is True
        assert vis.setting(find_setting("update_full_enable")) is False

        config = YAML(typ="safe").load(Path(cfg.example_path))
        config.update(update_source="GitHub", update_prerelease_enable=False)
        monkeypatch.setattr(cfg, "config", config)
        monkeypatch.setattr(cfg, "config_path", str(tmp_path / "config.yaml"))
        monkeypatch.setattr(check_update, "checkUpdate", Mock())

        window = QWidget()
        window.resize(952, 635)
        qtbot.addWidget(window)
        host = PageHost(window, QWidget(window))
        build_page("update", host)

        assert host.updateFullEnableCard.isHidden()
        assert not host.mirrorchyanCdkCard.isHidden()
        combo = host.updateSourceCard.comboBox
        assert combo.isEnabled()
        assert [combo.itemData(i) for i in range(combo.count())] == ["GitHub", "MirrorChyan"]

        dlg = MessageBoxUpdate(
            "发现新版本",
            "<p>macOS 自动更新</p>",
            window,
            release_url="https://github.com/moesnow/March7thAssistant/releases/tag/v2026.12.20",
            has_macos_dmg=True,
        )
        qtbot.addWidget(dlg)
        assert not dlg.githubUpdateCard.isHidden()
        assert not dlg.mirrorchyanUpdateCard.isHidden()
        assert dlg.officialDownloadCard is None
        assert "增量" not in dlg.mirrorchyanUpdateCard.contentLabel.text()
        assert dlg.yesButton.text() == check_update.tr("手动下载")
        dlg.showMirrorUnavailable("该渠道暂未提供当前平台安装包，请稍后重试")
        assert not dlg.mirrorchyanUpdateCard.isEnabled()
        assert dlg.githubUpdateCard.isEnabled()
        dlg.done(0)

    def test_updater_window_and_cli_task_use_macos_helper_not_windows_exe(self, qtbot, monkeypatch, tmp_path):
        _enable_macos_bundle_env(monkeypatch)
        fake_cfg = SimpleNamespace(
            control_backend="playcover",
            ui_profile="touch_720",
            get_value=lambda key, default=None: {"control_backend": "playcover", "ui_profile": "touch_720"}.get(key, default),
        )
        monkeypatch.delenv("MARCH7TH_DESKTOP_TWIN", raising=False)
        assert task_is_supported("app_update", fake_cfg) is True
        assert "app_update" in supported_tasks(fake_cfg)

        # UpdaterWindow._launch_helper 走 macOS 安装器而非 March7th Updater.exe
        launched = []
        monkeypatch.setattr(
            macos_updater,
            "launch_macos_finalize_helper",
            lambda staged, **kw: launched.append((staged, kw)) or Mock(),
        )
        win_popen = Mock(side_effect=AssertionError("macOS 绝不应调用 Windows 更新器 subprocess.Popen"))
        monkeypatch.setattr(update_window.subprocess, "Popen", win_popen)

        helper_win = update_window.UpdaterWindow.__new__(update_window.UpdaterWindow)
        helper_win.main_window = SimpleNamespace(is_minimized_to_tray=lambda: True)
        helper_win._append_log = lambda level, msg: None
        helper_win._launch_helper("March7thAssistant_full_macos_arm64.dmg", str(tmp_path / "staged.app"))

        assert len(launched) == 1
        assert launched[0][0] == str(tmp_path / "staged.app")
        assert launched[0][1]["start_minimized_to_tray"] is True
        assert launched[0][1]["interactive"] is True
        win_popen.assert_not_called()

        # CLI tasks.version.app_update.start() 走 MacOSUpdateEngine + launch_macos_finalize_helper
        launched.clear()
        monkeypatch.setattr(app_update, "check_for_update", Mock(return_value=version_check.UpdateInfo(
            source="MirrorChyan",
            url="https://cdn.mirrorchyan.com/dl/March7thAssistant_full_macos_arm64.dmg?token=secret",
            file_name="March7thAssistant_full_macos_arm64.dmg",
            version="v2026.12.20",
            sha256="a" * 64,
            has_compatible_macos_dmg=True,
        )))
        monkeypatch.setattr(app_update.subprocess, "Popen", win_popen)

        class FakeMacEngine:
            def __init__(self, logger=None, interactive=False, **_):
                self.interactive = interactive
                self.extract_folder_path = str(tmp_path / "staged" / "March7th Assistant.app")

            def set_update_info(self, info):
                self.info = info

            def prepare_update(self):
                return True

        monkeypatch.setattr(macos_updater, "MacOSUpdateEngine", FakeMacEngine)
        monkeypatch.setenv("MARCH7TH_START_MINIMIZED_TO_TRAY", "1")
        with pytest.raises(SystemExit) as exc:
            app_update.start()

        assert exc.value.code == 0
        assert len(launched) == 1
        assert launched[0][1]["interactive"] is False
        assert launched[0][1]["start_minimized_to_tray"] is True
        win_popen.assert_not_called()


class TestMacosUpdaterValidationAndAtomicSwap:
    def test_preflight_blocks_translocation_readonly_and_non_writable_cli(self, tmp_path, monkeypatch):
        app_dir = _make_fake_app_bundle(tmp_path / "March7th Assistant.app")

        # 使用 POSIX 路径字符串模拟 macOS 隔离路径，避免 Windows 下 Path() 转为反斜杠导致误判
        translocated = "/private/var/folders/xx/AppTranslocation/1234/d/March7th Assistant.app"
        assert macos_updater.is_translocated_path(translocated) is True

        monkeypatch.setattr(macos_updater, "is_translocated_path", lambda p: True)
        with pytest.raises(UpdateError, match="临时隔离路径"):
            macos_updater.check_macos_update_environment(app_dir)

        monkeypatch.setattr(macos_updater, "is_translocated_path", lambda p: False)
        monkeypatch.setattr(macos_updater, "is_read_only_volume", lambda p: True)
        with pytest.raises(UpdateError, match="只读"):
            macos_updater.check_macos_update_environment(app_dir)

        monkeypatch.setattr(macos_updater, "is_read_only_volume", lambda p: False)
        monkeypatch.setattr(macos_updater, "needs_admin_privileges", lambda p: True)
        with pytest.raises(UpdateError, match="缺少写入权限"):
            macos_updater.check_macos_update_environment(app_dir, interactive=False)
        # 交互模式允许进入后续提权流程
        assert macos_updater.check_macos_update_environment(app_dir, interactive=True) == app_dir

    def test_verify_udif_dmg_and_macho_arm64_and_mount_discovery(self, tmp_path):
        good_dmg = tmp_path / "good.dmg"
        good_dmg.write_bytes(b"payload" + b"koly" + b"\x00" * 508)
        macos_updater.verify_udif_dmg(good_dmg)

        bad_dmg = tmp_path / "bad.dmg"
        bad_dmg.write_bytes(b"not a dmg" * 100)
        with pytest.raises(UpdateError, match="不是有效的 macOS 磁盘映像"):
            macos_updater.verify_udif_dmg(bad_dmg)

        arm_bin = tmp_path / "arm64_bin"
        x64_bin = tmp_path / "x64_bin"
        _make_fake_arm64_macho(arm_bin)
        _make_fake_x86_64_macho(x64_bin)
        assert macos_updater.binary_supports_arm64(arm_bin) is True
        assert macos_updater.binary_supports_arm64(x64_bin) is False

        # 挂载目录忽略符号链接（如 /Applications）并定位匹配 CFBundleIdentifier 的真实 .app
        mnt = tmp_path / "mnt"
        mnt.mkdir()
        try:
            (mnt / "Applications").symlink_to(tmp_path, target_is_directory=True)
        except OSError:
            pass
        _make_fake_app_bundle(mnt / "Other.app", bundle_id="com.example.other")
        real_app = _make_fake_app_bundle(mnt / "March7th Assistant.app")
        assert macos_updater.find_app_bundle_in_mount(mnt) == real_app

    def test_validate_staged_app_checks_identity_arch_minos_version_and_downgrade(self, tmp_path):
        staged = _make_fake_app_bundle(tmp_path / "good.app", version="v2026.12.20", min_os="15.0")
        ver = macos_updater.validate_staged_macos_app(
            staged,
            current_version="v2026.12.12",
            expected_version="v2026.12.20",
            host_macos_version="15.2",
            verify_codesign=False,
        )
        assert ver == "v2026.12.20"

        # 拒绝降级
        with pytest.raises(UpdateError, match="降级"):
            macos_updater.validate_staged_macos_app(
                staged,
                current_version="v2026.12.30",
                host_macos_version="15.2",
                verify_codesign=False,
            )

        # 拒绝目标版本不一致
        with pytest.raises(UpdateError, match="目标版本"):
            macos_updater.validate_staged_macos_app(
                staged,
                current_version="v2026.12.12",
                expected_version="v2026.12.25",
                host_macos_version="15.2",
                verify_codesign=False,
            )

        # 拒绝最低系统版本不兼容
        with pytest.raises(UpdateError, match="要求 macOS 15.0 及以上"):
            macos_updater.validate_staged_macos_app(
                staged,
                current_version="v2026.12.12",
                host_macos_version="14.7",
                verify_codesign=False,
            )

        # 拒绝错误 Bundle ID
        bad_id = _make_fake_app_bundle(tmp_path / "bad_id.app", bundle_id="com.evil.fake")
        with pytest.raises(UpdateError, match="应用标识不匹配"):
            macos_updater.validate_staged_macos_app(bad_id, host_macos_version="15.2", verify_codesign=False)

        # 拒绝非 arm64 架构
        x64_app = _make_fake_app_bundle(tmp_path / "x64.app", arm64=False)
        with pytest.raises(UpdateError, match="arm64"):
            macos_updater.validate_staged_macos_app(x64_app, host_macos_version="15.2", verify_codesign=False)

    @pytest.mark.skipif(sys.platform != "darwin", reason="macOS 原生 POSIX 换包脚本集成测试仅在 darwin 运行")
    def test_helper_script_waits_for_pid_swaps_atomically_and_cleans_session(self, tmp_path):
        install_dir = tmp_path / "三月七 安装 目录"
        old_app = _make_fake_app_bundle(install_dir / "March7th Assistant.app", version="v2026.1.1")
        (old_app / "Contents" / "Resources" / "old_only.txt").write_text("old", encoding="utf-8")

        session_dir = tmp_path / "cache" / "session-test"
        staged_app = _make_fake_app_bundle(
            session_dir / "staged" / "March7th Assistant.app",
            version="v2026.12.20",
        )
        (staged_app / "Contents" / "Resources" / "new_only.txt").write_text("new", encoding="utf-8")

        userdata_cfg = tmp_path / "userdata" / "config.yaml"
        userdata_cfg.parent.mkdir(parents=True, exist_ok=True)
        userdata_cfg.write_text("sentinel: keep-me\n", encoding="utf-8")

        # 启动短暂子进程模拟旧 GUI 正在保存配置并退出
        waiter = subprocess.Popen(["/bin/sleep", "0.4"])
        log_file = tmp_path / "logs" / "macos_updater.log"

        helper = macos_updater.launch_macos_finalize_helper(
            staged_app,
            target_app_path=old_app,
            wait_pid=waiter.pid,
            start_minimized_to_tray=False,
            interactive=False,
            relaunch_app=False,
            custom_data_dir="",
            log_file_path=log_file,
        )
        waiter.wait(timeout=5)
        rc = helper.wait(timeout=15)

        log_text = log_file.read_text(encoding="utf-8")
        assert rc == 0, log_text
        assert "bundle replacement succeeded" in log_text
        assert (old_app / "Contents" / "Resources" / "assets" / "config" / "version.txt").read_text(encoding="utf-8").strip() == "v2026.12.20"
        assert (old_app / "Contents" / "Resources" / "new_only.txt").is_file()
        assert not (old_app / "Contents" / "Resources" / "old_only.txt").exists()
        assert not session_dir.exists()
        assert userdata_cfg.read_text(encoding="utf-8") == "sentinel: keep-me\n"

    @pytest.mark.skipif(sys.platform != "darwin", reason="macOS 原生回滚测试仅在 darwin 运行")
    def test_swap_script_rolls_back_when_new_bundle_move_fails(self, tmp_path):
        install_dir = tmp_path / "Applications"
        old_app = _make_fake_app_bundle(install_dir / "March7th Assistant.app", version="v2026.1.1")
        session_dir = tmp_path / "session-rollback"
        staged_app = _make_fake_app_bundle(session_dir / "staged" / "March7th Assistant.app", version="v2026.12.20")

        _, swap_script = macos_updater.write_macos_helper_scripts(session_dir)
        # 将 staged 目录设为只读使其无法被 mv 出目录，触发第 2 步 mv 失败并验证原应用无损回滚
        staged_parent = staged_app.parent
        os.chmod(staged_parent, stat.S_IRUSR | stat.S_IXUSR)
        try:
            proc = subprocess.run(
                ["/bin/sh", str(swap_script), str(old_app), str(staged_app), str(session_dir), "", ""],
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=False,
            )
            assert proc.returncode == 11
            assert "rolling back" in proc.stderr
            # 旧应用必须完好回滚到原位
            assert old_app.is_dir()
            assert (old_app / "Contents" / "Resources" / "assets" / "config" / "version.txt").read_text(encoding="utf-8").strip() == "v2026.1.1"
        finally:
            os.chmod(staged_parent, 0o755)

    @pytest.mark.skipif(sys.platform != "darwin", reason="macOS 原生回滚失败保备份测试仅在 darwin 运行")
    def test_apply_script_preserves_backup_and_reports_path_when_rollback_fails(self, tmp_path):
        install_dir = tmp_path / "Applications"
        old_app = _make_fake_app_bundle(install_dir / "March7th Assistant.app", version="v2026.1.1")
        cache_root = tmp_path / "cache"
        session_dir = cache_root / "session-rollback-fail"
        staged_app = _make_fake_app_bundle(
            session_dir / "staged" / "March7th Assistant.app",
            version="v2026.12.20",
        )
        apply_script, swap_script = macos_updater.write_macos_helper_scripts(session_dir)

        # 用测试包装命令模拟「旧包移走后安装目录瞬间变得不可写」，令新包移入与旧包回滚同时失败
        mv_counter = tmp_path / "mv_count.txt"
        fake_mv = tmp_path / "fake_mv.sh"
        fake_mv.write_text(
            "#!/bin/sh\n"
            f'COUNT_FILE="{mv_counter}"\n'
            f'INSTALL_DIR="{install_dir}"\n'
            'if [ ! -f "$COUNT_FILE" ]; then\n'
            '    echo 1 > "$COUNT_FILE"\n'
            '    /bin/mv "$@"\n'
            '    rc=$?\n'
            '    /bin/chmod 555 "$INSTALL_DIR"\n'
            '    exit $rc\n'
            'fi\n'
            'exec /bin/mv "$@"\n',
            encoding="utf-8",
            newline="\n",
        )
        os.chmod(fake_mv, 0o700)
        swap_script.write_text(
            swap_script.read_text(encoding="utf-8").replace("/bin/mv", str(fake_mv)),
            encoding="utf-8",
            newline="\n",
        )

        log_file = tmp_path / "logs" / "macos_updater.log"
        log_file.parent.mkdir(parents=True, exist_ok=True)
        try:
            with log_file.open("wb") as log_stream:
                proc = subprocess.run(
                    [
                        "/bin/sh",
                        str(apply_script),
                        str(old_app),
                        str(staged_app),
                        str(session_dir),
                        str(swap_script),
                        "0",
                        "0",
                        "0",
                        "0",
                        "",
                        "0",
                    ],
                    stdout=log_stream,
                    stderr=subprocess.STDOUT,
                    check=False,
                    timeout=15,
                )

            log_text = log_file.read_text(encoding="utf-8")
            expected_backup = session_dir / "backup" / "March7th Assistant.app"
            marker = session_dir / macos_updater.MACOS_ROLLBACK_BACKUP_MARKER

            assert proc.returncode == 12, log_text
            assert not old_app.exists()
            assert expected_backup.is_dir(), log_text
            assert (
                expected_backup / "Contents" / "Resources" / "assets" / "config" / "version.txt"
            ).read_text(encoding="utf-8").strip() == "v2026.1.1"
            assert marker.is_file()
            assert marker.read_text(encoding="utf-8").strip() == str(expected_backup)
            assert str(expected_backup) in log_text
            assert "original app remains intact" not in log_text

            # 后续常规暂存目录清理不得误删仍保留着旧应用备份的会话目录
            macos_updater.cleanup_stale_staging_dirs(cache_root)
            assert expected_backup.is_dir()
            assert session_dir.is_dir()
        finally:
            os.chmod(install_dir, 0o755)

    def test_failed_second_prepare_preserves_awaiting_install_session_and_cleans_stale(self, tmp_path, monkeypatch):
        app_dir = _make_fake_app_bundle(tmp_path / "Applications" / "March7th Assistant.app", version="v2026.1.1")
        cache_root = tmp_path / "cache" / "macos_update"
        stale_session = cache_root / "session-0000-stale"
        (stale_session / "staged").mkdir(parents=True)
        (stale_session / "staged" / "orphan.txt").write_text("stale", encoding="utf-8")

        monkeypatch.setattr(macos_updater, "check_macos_update_environment", lambda path=None, interactive=True: app_dir)

        # 第一份更新准备完成并进入「等待开始安装」（租约已移交给界面窗口）
        first_engine = macos_updater.MacOSUpdateEngine(target_app_path=app_dir, cache_root=cache_root, interactive=True)
        first_engine.set_package(
            "https://example.com/March7thAssistant_full_macos_arm64.dmg",
            "March7thAssistant_full_macos_arm64.dmg",
        )

        def fake_first_download():
            assert first_engine.session_dir is not None
            dmg = first_engine.session_dir / "March7thAssistant_full_macos_arm64.dmg"
            dmg.write_bytes(b"dmg" + b"koly" + b"\x00" * 508)
            first_engine.download_file_path = str(dmg)

        def fake_first_extract():
            assert first_engine.session_dir is not None
            staged = _make_fake_app_bundle(
                first_engine.session_dir / "staged" / "March7th Assistant.app",
                version="v2026.12.20",
            )
            first_engine.extract_folder_path = str(staged)

        monkeypatch.setattr(first_engine, "download_with_progress", fake_first_download)
        monkeypatch.setattr(first_engine, "extract_file", fake_first_extract)

        assert first_engine.prepare_update() is True
        first_session = first_engine.session_dir
        assert first_session is not None
        first_staged = Path(first_engine.extract_folder_path)
        assert first_staged.is_dir()
        assert not stale_session.exists()

        # 模拟 UpdaterWindow 在「等待开始安装」期间接管会话租约
        waiting_lease = first_engine.take_session_lease()
        assert waiting_lease is not None
        try:
            # 同一数据目录触发第二次准备（如定时任务 app_update）但下载失败
            second_stale = cache_root / "session-0001-stale"
            second_stale.mkdir(parents=True)
            second_engine = macos_updater.MacOSUpdateEngine(
                target_app_path=app_dir, cache_root=cache_root, interactive=False
            )
            second_engine.set_package(
                "https://example.com/March7thAssistant_full_macos_arm64.dmg",
                "March7thAssistant_full_macos_arm64.dmg",
            )
            monkeypatch.setattr(
                second_engine,
                "download_with_progress",
                Mock(side_effect=UpdateError("模拟第二次下载网络超时")),
            )

            with pytest.raises(UpdateError, match="网络超时"):
                second_engine.prepare_update()

            # 失效旧会话与本次失败会话均已清理，但第一份待安装会话必须完好无损
            assert not second_stale.exists()
            assert second_engine.session_dir is not None
            assert not second_engine.session_dir.exists()
            assert first_session.is_dir()
            assert first_staged.is_dir()

            # 无新版本时的检查也不得误删待安装会话
            third_engine = macos_updater.MacOSUpdateEngine(
                target_app_path=app_dir, cache_root=cache_root, interactive=False
            )
            monkeypatch.setattr(third_engine, "check_and_set_update", lambda *a, **kw: None)
            assert third_engine.prepare_update() is False
            assert first_staged.is_dir()
        finally:
            waiting_lease.release()

        # 窗口关闭释放租约后，该会话转为失效并可被正常清理
        macos_updater.cleanup_stale_staging_dirs(cache_root)
        assert not first_session.exists()

    @pytest.mark.skipif(sys.platform == "win32", reason="跨进程 flock 会话租约测试仅在 POSIX 平台运行")
    def test_cross_process_session_lease_protects_session_until_holder_exits(self, tmp_path):
        cache_root = tmp_path / "cache" / "macos_update"
        held_session = cache_root / "session-held-by-other-proc"
        held_session.mkdir(parents=True)
        ready_file = tmp_path / "lease_ready.txt"

        holder_code = (
            "import pathlib, sys, time\n"
            "from module.update.macos_updater import MacOSSessionLease\n"
            "lease = MacOSSessionLease(pathlib.Path(sys.argv[1]))\n"
            "pathlib.Path(sys.argv[2]).write_text('ready', encoding='utf-8')\n"
            "time.sleep(30)\n"
        )
        holder = subprocess.Popen(
            [sys.executable, "-c", holder_code, str(held_session), str(ready_file)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            deadline = time.monotonic() + 10.0
            while not ready_file.exists() and time.monotonic() < deadline:
                assert holder.poll() is None
                time.sleep(0.05)
            assert ready_file.exists()

            # 另一进程仍持有会话租约期间，清理必须跳过该会话
            macos_updater.cleanup_stale_staging_dirs(cache_root)
            assert held_session.is_dir()
        finally:
            holder.terminate()
            holder.wait(timeout=5)

        # 持有进程退出后内核自动释放 flock，后续清理即可正常回收
        macos_updater.cleanup_stale_staging_dirs(cache_root)
        assert not held_session.exists()

    def test_updater_window_holds_and_releases_macos_session_lease(self, qtbot, tmp_path, monkeypatch):
        cache_root = tmp_path / "cache" / "macos_update"
        session_dir = cache_root / "session-gui-awaiting"
        staged_app = _make_fake_app_bundle(session_dir / "staged" / "March7th Assistant.app")
        lease = macos_updater.MacOSSessionLease(session_dir)

        win = update_window.UpdaterWindow.__new__(update_window.UpdaterWindow)
        win._session_lease = None
        win._cancel_requested = False
        win._is_in_background = True
        win._awaiting_install = False
        win._prepared_file_name = None
        win._prepared_extract_folder_path = None
        win.progress_bar = Mock()
        win.title_label = Mock()
        win.detail_label = Mock()
        win._set_running_state = Mock()
        win._set_indeterminate = Mock()
        win._set_status = Mock()
        win._append_log = Mock()
        win._close_background_tooltip = Mock()
        win.main_window = None
        win.is_running = False

        worker = Mock()
        worker.take_session_lease = Mock(return_value=lease)
        worker.release_session_lease = Mock()
        win.worker = worker

        win._on_prepared("March7thAssistant_full_macos_arm64.dmg", str(staged_app))
        assert win._awaiting_install is True
        assert win._session_lease is lease
        macos_updater.cleanup_stale_staging_dirs(cache_root)
        assert staged_app.is_dir()

        # 关闭窗口后租约释放，目录恢复可清理状态
        win.closeEvent(Mock())
        assert win._session_lease is None
        macos_updater.cleanup_stale_staging_dirs(cache_root)
        assert not session_dir.exists()
