# coding:utf-8
"""macOS 更新检测、官网下载引导、Windows 更新器拦截与选包兼容测试。"""
from __future__ import annotations

import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QWidget

from app.card.messagebox_custom import MessageBoxUpdate
from app.content import PageHost, build_page
from app.tools import check_update
from module.config import cfg
from module.content_visibility import Visibility
from module.settings_registry import find_setting
from module.update import update_window, version_check
from tasks.version import app_update
from utils.runs import EXIT_FAILED
from utils.tasks import supported_tasks, task_is_supported


MIXED_RELEASE_ASSETS = [
    "March7thAssistant_full.zip",
    "March7thAssistant_full.7z",
    "update.7z",
    "March7thAssistant_full_android.apk",
    "March7thAssistant_full_macos_arm64.dmg",
]


def _make_assets(names: list[str], tag: str = "v2026.12.15") -> list[dict]:
    return [
        {
            "name": name,
            "browser_download_url": f"https://github.com/moesnow/March7thAssistant/releases/download/{tag}/{name}",
        }
        for name in names
    ]


def _legacy_pick(assets: list[dict], full: bool) -> str | None:
    """复刻旧版客户端（含发布校验脚本中的 legacy_pick）选包规则。"""
    for asset in assets:
        if ("full" in asset["browser_download_url"]) == full:
            return asset["name"]
    return None


class TestPlatformCapabilityAndAssetPicking:
    @pytest.mark.parametrize(
        "platform, expected",
        [("win32", True), ("darwin", False), ("linux", False)],
    )
    def test_supports_in_app_update_is_windows_only(self, platform, expected):
        assert version_check.supports_in_app_update(platform) is expected

    @pytest.mark.parametrize("full, expected_names", [
        (True, {"March7thAssistant_full.zip", "March7thAssistant_full.7z"}),
        (False, {"update.7z"}),
    ])
    @pytest.mark.parametrize("ordering", ["upload", "lexicographical", "non_windows_first"])
    def test_pick_asset_never_selects_dmg_or_apk(self, full, expected_names, ordering):
        if ordering == "upload":
            names = list(MIXED_RELEASE_ASSETS)
        elif ordering == "lexicographical":
            names = sorted(MIXED_RELEASE_ASSETS)
        else:
            names = [
                "March7thAssistant_full_macos_arm64.dmg",
                "March7thAssistant_full_android.apk",
                "March7thAssistant_full.zip",
                "March7thAssistant_full.7z",
                "update.7z",
            ]
        picked = version_check.pick_asset(_make_assets(names), full=full)
        assert picked is not None
        assert picked["name"] in expected_names
        assert not picked["name"].endswith((".dmg", ".apk"))

    @pytest.mark.parametrize("ordering", ["upload", "lexicographical"])
    def test_legacy_pick_keeps_windows_packages_with_dmg_present(self, ordering):
        names = list(MIXED_RELEASE_ASSETS) if ordering == "upload" else sorted(MIXED_RELEASE_ASSETS)
        assets = _make_assets(names)

        picked_full = _legacy_pick(assets, True)
        picked_inc = _legacy_pick(assets, False)

        assert picked_full in {"March7thAssistant_full.7z", "March7thAssistant_full.zip"}
        assert picked_inc == "update.7z"
        assert picked_full != "March7thAssistant_full_macos_arm64.dmg"
        assert picked_inc != "March7thAssistant_full_macos_arm64.dmg"

    def test_check_for_update_without_asset_requirement_works_without_windows_archives(self, monkeypatch):
        monkeypatch.setattr(sys, "platform", "darwin")
        monkeypatch.setattr(version_check, "get_local_version", lambda: "v2026.12.1")
        monkeypatch.setattr(version_check, "get_update_download_requests_proxies", lambda: None)
        monkeypatch.setattr(version_check, "get_update_requests_proxy_description", lambda: "")
        monkeypatch.setattr(version_check, "get_github_api_auth_headers", lambda: {})
        monkeypatch.setattr(version_check, "_find_fastest_api", lambda urls, **kwargs: urls[0])
        mirror = Mock(side_effect=AssertionError("macOS 不应请求 Mirror酱"))
        monkeypatch.setattr(version_check, "_check_mirrorchyan", mirror)

        release = {
            "tag_name": "v2026.12.15",
            "body": "- macOS 正式版发布",
            "html_url": "https://github.com/moesnow/March7thAssistant/releases/tag/v2026.12.15",
            "assets": _make_assets(["March7thAssistant_full_macos_arm64.dmg"]),
        }
        get = Mock(return_value=Mock(status_code=200, json=Mock(return_value=release)))
        monkeypatch.setattr(version_check.requests, "get", get)

        info = version_check.check_for_update(
            source="MirrorChyan",
            cdk="MIGRATED-WINDOWS-CDK",
            prerelease=False,
            full=True,
        )

        mirror.assert_not_called()
        assert info is not None
        assert info.source == "GitHub"
        assert info.version == "v2026.12.15"
        assert info.release_note == "- macOS 正式版发布"
        assert info.html_url == release["html_url"]
        assert info.api_base == version_check.GITHUB_API_BASES[0]
        assert info.url == ""
        assert info.file_name == ""
        assert info.sha256 == ""
        assert info.has_compatible_macos_dmg == version_check.is_compatible_macos_dmg_host()

    def test_pick_macos_dmg_asset_checks_host_arch_and_os_version(self):
        assets = _make_assets(MIXED_RELEASE_ASSETS)
        win_only = _make_assets(["March7thAssistant_full.zip", "update.7z"])

        # Apple Silicon + macOS 15+ 且存在 arm64 DMG 时匹配成功
        picked = version_check.pick_macos_dmg_asset(assets, platform_name="darwin", machine="arm64", mac_ver="15.2")
        assert picked is not None and picked["name"] == "March7thAssistant_full_macos_arm64.dmg"

        # 目标 Release 不含 DMG 时返回 None
        assert version_check.pick_macos_dmg_asset(win_only, platform_name="darwin", machine="arm64", mac_ver="15.2") is None
        # Intel Mac 或 macOS 14 不视为兼容
        assert version_check.pick_macos_dmg_asset(assets, platform_name="darwin", machine="x86_64", mac_ver="15.2") is None
        assert version_check.pick_macos_dmg_asset(assets, platform_name="darwin", machine="arm64", mac_ver="14.7") is None
        assert version_check.pick_macos_dmg_asset(assets, platform_name="linux", machine="aarch64", mac_ver="") is None

    def test_403_fallback_with_require_asset_false_skips_expanded_assets(self, monkeypatch):
        monkeypatch.setattr(version_check, "get_github_api_auth_headers", lambda: {})
        monkeypatch.setattr(version_check, "_find_fastest_api", lambda urls, **kwargs: urls[0])
        get = Mock(side_effect=[
            Mock(status_code=403),
            Mock(status_code=302, headers={
                "Location": "https://github.com/moesnow/March7thAssistant/releases/tag/v2026.12.15",
            }),
        ])
        monkeypatch.setattr(version_check.requests, "get", get)

        info = version_check._check_github(False, "v2026.12.1", full=True, require_asset=False)

        assert info is not None
        assert info.version == "v2026.12.15"
        assert info.html_url == "https://github.com/moesnow/March7thAssistant/releases/tag/v2026.12.15"
        assert info.url == ""
        assert info.file_name == ""
        assert info.api_base is None
        assert info.has_compatible_macos_dmg is None
        assert get.call_count == 2


class TestMacosUpdateThreadAndDialog:
    def test_update_thread_on_macos_skips_mirrorchyan_and_clears_download_urls(self, monkeypatch):
        monkeypatch.setattr(sys, "platform", "darwin")
        config = Mock(
            update_source="MirrorChyan",
            mirrorchyan_cdk="MIGRATED-CDK",
            update_prerelease_enable=False,
            update_full_enable=True,
            version="v2026.12.1",
        )
        monkeypatch.setattr(check_update, "cfg", config)
        monkeypatch.setattr(version_check, "get_local_version", lambda: config.version)
        monkeypatch.setattr(version_check, "get_update_download_requests_proxies", lambda: None)
        monkeypatch.setattr(version_check, "get_update_requests_proxy_description", lambda: "")
        monkeypatch.setattr(version_check, "get_github_api_auth_headers", lambda: {})
        monkeypatch.setattr(version_check, "_find_fastest_api", lambda urls, **kwargs: urls[0])
        mirror = Mock(side_effect=AssertionError("macOS UpdateThread 不应调用 Mirror酱"))
        monkeypatch.setattr(version_check, "_check_mirrorchyan", mirror)

        release = {
            "tag_name": "v2026.12.15",
            "body": "- 新增 macOS 支持",
            "html_url": "https://github.com/moesnow/March7thAssistant/releases/tag/v2026.12.15",
            "assets": _make_assets(MIXED_RELEASE_ASSETS),
        }
        monkeypatch.setattr(
            version_check.requests,
            "get",
            Mock(return_value=Mock(status_code=200, json=Mock(return_value=release))),
        )

        thread = check_update.UpdateThread(5, False)
        statuses = []
        thread.updateSignal.connect(statuses.append)
        thread.run()

        mirror.assert_not_called()
        assert statuses == [check_update.UpdateStatus.UPDATE_AVAILABLE]
        assert thread.version == "v2026.12.15"
        assert thread.html_url == release["html_url"]
        assert thread.github_assert_url == ""
        assert thread.github_assert_name == ""
        assert thread.github_assert_sha256 == ""
        assert thread.mirrorchyan_assert_url == ""
        assert thread.mirrorchyan_assert_name == ""
        assert thread.mirrorchyan_assert_sha256 == ""
        assert thread.mirror_version_mismatch is False

    def test_message_box_update_on_macos_shows_official_guide_and_opens_links(self, qtbot, monkeypatch):
        from app.card import messagebox_custom

        monkeypatch.setattr(sys, "platform", "darwin")
        monkeypatch.setattr(messagebox_custom, "is_macos_app_bundle", lambda: True)
        opened_urls = []
        monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: opened_urls.append(url.toString()) or True)

        parent = QWidget()
        parent.resize(952, 635)
        qtbot.addWidget(parent)
        parent.show()

        release_url = "https://github.com/moesnow/March7thAssistant/releases/tag/v2026.12.15"
        long_notes = "<ul>" + "".join(f"<li>第 {i} 条更新说明</li>" for i in range(120)) + "</ul>"
        dlg = MessageBoxUpdate(
            "发现新版本",
            long_notes,
            parent,
            release_url=release_url,
            has_macos_dmg=True,
        )
        qtbot.addWidget(dlg)
        dlg.show()
        qtbot.wait(50)

        assert dlg.githubUpdateCard.isHidden()
        assert not dlg.githubUpdateCard.isEnabled()
        assert dlg.mirrorchyanUpdateCard.isHidden()
        assert not dlg.mirrorchyanUpdateCard.isEnabled()
        assert dlg.textLayout.indexOf(dlg.githubUpdateCard) == -1
        assert dlg.textLayout.indexOf(dlg.mirrorchyanUpdateCard) == -1

        assert dlg.officialDownloadCard is not None
        assert not dlg.officialDownloadCard.isHidden()
        assert dlg.officialDownloadCard.isEnabled()
        assert dlg.textLayout.indexOf(dlg.officialDownloadCard) != -1
        assert ".dmg" in dlg.officialDownloadCard.contentLabel.text()
        assert dlg.yesButton.text() == "GitHub Releases"
        assert dlg.cancelButton.text() == check_update.tr("好的")

        # 弹窗与卡片/按钮均在宿主窗口内完整可见，说明文本不被裁切
        assert dlg.widget.height() <= dlg.height()
        widget_geo = dlg.widget.geometry()
        card_bottom = widget_geo.y() + dlg.officialDownloadCard.geometry().y() + dlg.officialDownloadCard.height()
        button_bottom = widget_geo.y() + dlg.buttonGroup.geometry().y() + dlg.buttonGroup.height()
        assert card_bottom <= dlg.height()
        assert button_bottom <= dlg.height()
        label = dlg.officialDownloadCard.contentLabel
        assert label.width() >= label.sizeHint().width()
        assert label.height() >= label.sizeHint().height()

        dlg.officialDownloadCard.button.click()
        assert opened_urls == [release_url]
        dlg.done(0)

    @pytest.mark.parametrize(
        "is_bundle, has_dmg, expected_fragment, forbidden_fragment",
        [
            (True, False, "暂未提供兼容的 macOS 安装包", ".dmg"),   # macOS 打包版，确知不含兼容 DMG
            (True, None, "发现新版本，请前往发布页查看安装包", "暂未提供"),  # macOS 打包版，403 回退未查资产（未知）
            (False, True, "当前平台暂不支持自动更新", "暂未提供"),   # macOS 源码运行，即使含 DMG 也不提示拖入 .app
            (False, False, "当前平台暂不支持自动更新", "暂未提供"),  # macOS 源码运行且无 DMG
            (False, None, "当前平台暂不支持自动更新", "暂未提供"),   # macOS 源码运行且资产未知
        ],
    )
    def test_message_box_update_hides_dmg_replace_guide_when_inapplicable(
        self, qtbot, monkeypatch, is_bundle, has_dmg, expected_fragment, forbidden_fragment
    ):
        from app.card import messagebox_custom

        monkeypatch.setattr(sys, "platform", "darwin")
        monkeypatch.setattr(messagebox_custom, "is_macos_app_bundle", lambda: is_bundle)
        opened_urls = []
        monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: opened_urls.append(url.toString()) or True)

        parent = QWidget()
        parent.resize(952, 635)
        qtbot.addWidget(parent)

        release_url = "https://github.com/moesnow/March7thAssistant/releases/tag/v2026.12.15"
        dlg = MessageBoxUpdate(
            "发现新版本",
            "<p>更新说明</p>",
            parent,
            release_url=release_url,
            has_macos_dmg=has_dmg,
        )
        qtbot.addWidget(dlg)

        assert dlg.officialDownloadCard is not None
        content = dlg.officialDownloadCard.contentLabel.text()
        assert ".dmg" not in content
        assert "拖入" not in content
        assert expected_fragment in content
        assert forbidden_fragment not in content
        dlg.officialDownloadCard.button.click()
        assert opened_urls == [release_url]
        dlg.done(0)

    def test_403_fallback_shows_neutral_release_guide_in_macos_bundle(self, qtbot, monkeypatch):
        """GitHub API 返回 403 回退页面未查资产时，macOS 安装版应给中性提示，不能误报“暂未提供”。"""
        from app.card import messagebox_custom

        monkeypatch.setattr(sys, "platform", "darwin")
        monkeypatch.setattr(messagebox_custom, "is_macos_app_bundle", lambda: True)
        opened_urls = []
        monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: opened_urls.append(url.toString()) or True)

        config = Mock(
            update_source="GitHub",
            mirrorchyan_cdk="",
            update_prerelease_enable=False,
            update_full_enable=False,
            version="v2026.12.1",
            check_update=True,
        )
        monkeypatch.setattr(check_update, "cfg", config)
        monkeypatch.setattr(version_check, "get_local_version", lambda: config.version)
        monkeypatch.setattr(version_check, "get_update_download_requests_proxies", lambda: None)
        monkeypatch.setattr(version_check, "get_update_requests_proxy_description", lambda: "")
        monkeypatch.setattr(version_check, "get_github_api_auth_headers", lambda: {})
        monkeypatch.setattr(version_check, "_find_fastest_api", lambda urls, **kwargs: urls[0])
        monkeypatch.setattr(check_update, "fetch_changelog", Mock(return_value=""))
        monkeypatch.setattr(check_update.UpdateThread, "start", lambda self: self.run())

        release_url = "https://github.com/moesnow/March7thAssistant/releases/tag/v2026.12.15"
        http_get = Mock(side_effect=[
            Mock(status_code=403),
            Mock(status_code=302, headers={"Location": release_url}),
        ])
        monkeypatch.setattr(version_check.requests, "get", http_get)

        parent = QWidget()
        parent.resize(952, 635)
        qtbot.addWidget(parent)

        captured_text = []

        def fake_exec(dlg):
            assert dlg.officialDownloadCard is not None
            captured_text.append(dlg.officialDownloadCard.contentLabel.text())
            dlg.officialDownloadCard.button.click()
            dlg.done(0)
            return False

        monkeypatch.setattr(check_update.MessageBoxUpdate, "exec", fake_exec)

        check_update.checkUpdate(parent)
        qtbot.waitUntil(lambda: not getattr(parent, "_update_notes_threads", set()))

        assert http_get.call_count == 2
        assert parent.update_thread.has_compatible_macos_dmg is None
        assert len(captured_text) == 1
        assert "发现新版本，请前往发布页查看安装包" in captured_text[0]
        assert "暂未提供" not in captured_text[0]
        assert ".dmg" not in captured_text[0]
        assert opened_urls == [release_url]

    def test_api_release_without_dmg_explicitly_reports_unavailable_in_macos_bundle(self, qtbot, monkeypatch):
        """GitHub API 明确返回资产列表且不含兼容 DMG 时，macOS 安装版仍应明确说明暂未提供。"""
        from app.card import messagebox_custom

        monkeypatch.setattr(sys, "platform", "darwin")
        monkeypatch.setattr(messagebox_custom, "is_macos_app_bundle", lambda: True)

        config = Mock(
            update_source="GitHub",
            mirrorchyan_cdk="",
            update_prerelease_enable=False,
            update_full_enable=False,
            version="v2026.12.1",
            check_update=True,
        )
        monkeypatch.setattr(check_update, "cfg", config)
        monkeypatch.setattr(version_check, "get_local_version", lambda: config.version)
        monkeypatch.setattr(version_check, "get_update_download_requests_proxies", lambda: None)
        monkeypatch.setattr(version_check, "get_update_requests_proxy_description", lambda: "")
        monkeypatch.setattr(version_check, "get_github_api_auth_headers", lambda: {})
        monkeypatch.setattr(version_check, "_find_fastest_api", lambda urls, **kwargs: urls[0])
        monkeypatch.setattr(check_update, "fetch_changelog", Mock(return_value=""))
        monkeypatch.setattr(check_update.UpdateThread, "start", lambda self: self.run())

        release = {
            "tag_name": "v2026.12.15",
            "body": "- 仅发布 Windows 版",
            "html_url": "https://github.com/moesnow/March7thAssistant/releases/tag/v2026.12.15",
            "assets": _make_assets(["March7thAssistant_full.zip", "update.7z"]),
        }
        http_get = Mock(return_value=Mock(status_code=200, json=Mock(return_value=release)))
        monkeypatch.setattr(version_check.requests, "get", http_get)

        parent = QWidget()
        parent.resize(952, 635)
        qtbot.addWidget(parent)

        captured_text = []

        def fake_exec(dlg):
            assert dlg.officialDownloadCard is not None
            captured_text.append(dlg.officialDownloadCard.contentLabel.text())
            dlg.done(0)
            return False

        monkeypatch.setattr(check_update.MessageBoxUpdate, "exec", fake_exec)

        check_update.checkUpdate(parent)
        qtbot.waitUntil(lambda: not getattr(parent, "_update_notes_threads", set()))

        assert parent.update_thread.has_compatible_macos_dmg is False
        assert len(captured_text) == 1
        assert "当前新版本暂未提供兼容的 macOS 安装包" in captured_text[0]

    def test_check_update_flow_on_macos_never_calls_show_update_window(self, qtbot, monkeypatch):
        monkeypatch.setattr(sys, "platform", "darwin")
        opened_urls = []
        monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: opened_urls.append(url.toString()) or True)
        show_updater = Mock(side_effect=AssertionError("macOS 绝不应调用 show_update_window"))
        monkeypatch.setattr(update_window, "show_update_window", show_updater)

        config = Mock(
            update_source="MirrorChyan",
            mirrorchyan_cdk="SECRET",
            update_prerelease_enable=False,
            update_full_enable=True,
            version="v2026.12.1",
            check_update=True,
        )
        monkeypatch.setattr(check_update, "cfg", config)
        info = version_check.UpdateInfo(
            source="GitHub",
            url="",
            file_name="",
            version="v2026.12.15",
            release_note="- 测试更新日志",
            html_url="https://github.com/moesnow/March7thAssistant/releases/tag/v2026.12.15",
            api_base=version_check.GITHUB_API_BASES[0],
        )
        check_mock = Mock(return_value=info)
        monkeypatch.setattr(check_update, "check_for_update", check_mock)
        monkeypatch.setattr(check_update, "fetch_changelog", Mock(return_value=""))
        monkeypatch.setattr(check_update.UpdateThread, "start", lambda self: self.run())

        parent = QWidget()
        parent.resize(952, 635)
        qtbot.addWidget(parent)

        def fake_exec(dlg):
            assert dlg.githubUpdateCard.isHidden()
            assert dlg.mirrorchyanUpdateCard.isHidden()
            assert dlg.officialDownloadCard is not None and not dlg.officialDownloadCard.isHidden()
            # 即使手动触发隐藏卡片的 clicked 信号，也绝不会调用 show_update_window
            dlg.githubUpdateCard.clicked.emit()
            dlg.mirrorchyanUpdateCard.clicked.emit()
            dlg.officialDownloadCard.button.click()
            dlg.done(1)
            return True

        monkeypatch.setattr(check_update.MessageBoxUpdate, "exec", fake_exec)

        check_update.checkUpdate(parent)
        qtbot.waitUntil(lambda: not getattr(parent, "_update_notes_threads", set()))

        check_mock.assert_called_once()
        assert check_mock.call_args.kwargs.get("require_asset") is False
        show_updater.assert_not_called()
        assert opened_urls == [
            "https://github.com/moesnow/March7thAssistant/releases/tag/v2026.12.15",
            "https://github.com/moesnow/March7thAssistant/releases/tag/v2026.12.15",
        ]

    def test_show_update_window_and_launch_helper_blocked_on_macos(self, qtbot, monkeypatch):
        monkeypatch.setattr(sys, "platform", "darwin")
        opened_urls = []
        monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: opened_urls.append(url.toString()) or True)
        popen = Mock(side_effect=AssertionError("macOS 绝不应启动 Windows 更新器"))
        monkeypatch.setattr(update_window.subprocess, "Popen", popen)

        parent = QWidget()
        qtbot.addWidget(parent)

        result = update_window.show_update_window(parent, "https://example.com/pkg.7z", "pkg.7z")

        assert result is None
        assert not hasattr(parent, "gui_update_window")
        assert opened_urls == [version_check.OFFICIAL_DOWNLOAD_URL]
        popen.assert_not_called()

        helper = update_window.UpdaterWindow.__new__(update_window.UpdaterWindow)
        with pytest.raises(RuntimeError, match="m7a.top"):
            helper._launch_helper("pkg.7z", "/tmp/extract")
        popen.assert_not_called()


class TestMacosSettingsAndTaskGuards:
    def test_visibility_hides_windows_only_update_settings_on_macos(self):
        fake_cfg = SimpleNamespace(
            control_backend="playcover",
            ui_profile="touch_720",
            get_value=lambda key, default=None: {
                "control_backend": "playcover",
                "ui_profile": "touch_720",
            }.get(key, default),
        )
        mac_vis = Visibility.read(fake_cfg, platform="darwin")
        win_vis = Visibility.read(fake_cfg, platform="win32")

        assert not mac_vis.setting(find_setting("update_full_enable"))
        assert not mac_vis.setting(find_setting("mirrorchyan_cdk"))
        for kept in ("update_source", "check_update", "update_download_proxy", "github_token"):
            assert mac_vis.setting(find_setting(kept))

        assert win_vis.setting(find_setting("update_full_enable"))
        assert win_vis.setting(find_setting("mirrorchyan_cdk"))

    def test_update_settings_page_on_macos_keeps_migrated_config_and_hides_mirrorchyan(self, qtbot, tmp_path, monkeypatch):
        from pathlib import Path
        from ruamel.yaml import YAML

        monkeypatch.setattr(sys, "platform", "darwin")
        config = YAML(typ="safe").load(Path(cfg.example_path))
        config.update(update_source="MirrorChyan", update_prerelease_enable=False)
        monkeypatch.setattr(cfg, "config", config)
        monkeypatch.setattr(cfg, "config_path", str(tmp_path / "config.yaml"))
        monkeypatch.setattr(check_update, "checkUpdate", Mock())

        window = QWidget()
        qtbot.addWidget(window)
        host = PageHost(window, QWidget(window))
        build_page("update", host)

        assert host.updateFullEnableCard.isHidden()
        assert host.mirrorchyanCdkCard.isHidden()
        assert not host.checkUpdateCard.isHidden()
        assert not host.updateDownloadProxyCard.isHidden()
        assert not host.githubTokenCard.isHidden()

        combo = host.updateSourceCard.comboBox
        assert [combo.itemData(i) for i in range(combo.count())] == ["GitHub"]
        assert not combo.isEnabled()
        assert combo.currentIndex() == 0
        # 迁移自 Windows 的 update_source 字段不得被覆盖
        assert cfg.get_value("update_source") == "MirrorChyan"

        # 切换正式版 / 公测版时，update_source 保持原值且下拉框不变空白
        channel_combo = host.updateSourceCard.secondaryComboBox
        assert [channel_combo.itemData(i) for i in range(channel_combo.count())] == [False, True]
        channel_combo.setCurrentIndex(1)
        assert cfg.get_value("update_prerelease_enable") is True
        assert cfg.get_value("update_source") == "MirrorChyan"
        assert combo.currentIndex() == 0

    def test_task_is_supported_app_update_platform_and_twin_guard(self, monkeypatch):
        fake_cfg = SimpleNamespace(
            control_backend="cloud",
            ui_profile="pc_1080",
            get_value=lambda key, default=None: {"control_backend": "cloud", "ui_profile": "pc_1080"}.get(key, default),
        )
        monkeypatch.delenv("MARCH7TH_DESKTOP_TWIN", raising=False)

        monkeypatch.setattr(sys, "platform", "darwin")
        assert task_is_supported("app_update", fake_cfg) is False
        assert "app_update" not in supported_tasks(fake_cfg)

        monkeypatch.setattr(sys, "platform", "linux")
        assert task_is_supported("app_update", fake_cfg) is False

        monkeypatch.setattr(sys, "platform", "win32")
        assert task_is_supported("app_update", fake_cfg) is True

        monkeypatch.setenv("MARCH7TH_DESKTOP_TWIN", "1")
        assert task_is_supported("app_update", fake_cfg) is False

    def test_cli_app_update_start_is_blocked_safely_on_macos(self, monkeypatch):
        monkeypatch.setattr(sys, "platform", "darwin")
        check = Mock(side_effect=AssertionError("macOS 下 app_update.start() 不应发起更新包检测"))
        popen = Mock(side_effect=AssertionError("macOS 下绝不应启动 March7th Updater.exe"))
        exists = Mock(side_effect=AssertionError("macOS 下不应检查 March7th Updater.exe"))
        warnings = []
        monkeypatch.setattr(app_update, "check_for_update", check)
        monkeypatch.setattr(app_update.subprocess, "Popen", popen)
        monkeypatch.setattr(app_update.os.path, "exists", exists)
        monkeypatch.setattr(app_update.log, "warning", warnings.append)

        with pytest.raises(SystemExit) as exc:
            app_update.start()

        assert exc.value.code == EXIT_FAILED
        check.assert_not_called()
        popen.assert_not_called()
        exists.assert_not_called()
        assert any("暂不支持自动更新" in msg and version_check.OFFICIAL_DOWNLOAD_URL in msg for msg in warnings)
