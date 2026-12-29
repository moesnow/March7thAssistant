import threading
import time
import sys
from unittest.mock import Mock

import pytest
from PySide6.QtWidgets import QApplication, QWidget
from qfluentwidgets import InfoBarIcon

from app.common.icon import NoticeIcon
from app.common.notice import NoticeLevel
from app.components import update_notice
from app.tools import check_update
from module.update.changelog import ChangelogCancelled
from module.update.version_check import UpdateInfo


pytestmark = pytest.mark.skipif(sys.platform != 'win32', reason='GUI 测试仅在 Windows 平台运行')


@pytest.fixture
def qapp():
    return QApplication.instance() or QApplication([])


def pump_until(qapp, predicate):
    deadline = time.monotonic() + 3
    while not predicate() and time.monotonic() < deadline:
        qapp.processEvents()
        time.sleep(0.01)
    assert predicate()


@pytest.fixture
def update_env(qapp, monkeypatch):
    config = Mock(update_source='GitHub', mirrorchyan_cdk='', update_prerelease_enable=False,
                  update_full_enable=False, version='v1.0', check_update=True)
    monkeypatch.setattr(check_update, 'cfg', config)
    info = UpdateInfo('GitHub', 'https://example.com/update.7z', 'update.7z', 'v3.0',
                      release_note='- 最新发布说明', html_url='https://example.com/release')
    monkeypatch.setattr(check_update, 'check_for_update', Mock(return_value=info))
    monkeypatch.setattr(check_update.UpdateThread, 'start', lambda self: self.run())
    parent = QWidget()
    parent.resize(952, 635)
    yield parent, config, info
    pump_until(qapp, lambda: not getattr(parent, '_update_notes_threads', set()))
    parent.deleteLater()
    qapp.processEvents()


@pytest.mark.parametrize("level, icon, mark", [
    (NoticeLevel.WARNING, InfoBarIcon.WARNING, "triangle"),
    (NoticeLevel.ERROR, InfoBarIcon.ERROR, "alert"),
])
def test_update_bar_paints_semantic_icon_without_changing_level(monkeypatch, update_env, level, icon, mark):
    parent, _, _ = update_env
    marks = []
    draw = update_notice.glyph

    def record_mark(painter, kind, rect, color):
        marks.append((kind, rect.getRect()))
        draw(painter, kind, rect, color)

    monkeypatch.setattr(update_notice, 'glyph', record_mark)
    bar = update_notice.show_update_notice(level, "message", parent=parent, duration=-1)
    try:
        bar.iconWidget.grab()
        assert bar.icon == icon
        assert marks[-1] == (mark, (10, 10, 15, 15))
    finally:
        bar.close()


@pytest.mark.parametrize("automatic", [False, True])
@pytest.mark.parametrize("reason", [None, "offline", "  "])
@pytest.mark.parametrize("cached", [None, "v2.0"])
def test_check_notice_depends_on_current_result(monkeypatch, update_env, automatic, reason, cached):
    parent, _, _ = update_env
    parent.detected_update_version = cached
    parent.setDetectedUpdateVersion = Mock()
    notice = Mock()
    monkeypatch.setattr(update_notice, 'show_notice', notice)
    monkeypatch.setattr(check_update, 'check_for_update', Mock(
        return_value=None, side_effect=OSError(reason) if reason is not None else None,
    ))
    check_update.checkUpdate(parent, flag=automatic)
    if reason is not None:
        parent.setDetectedUpdateVersion.assert_not_called()
        assert parent.detected_update_version == cached
        expected = check_update.tr("检查更新失败，请稍后重试。")
        if reason.strip():
            expected += "\n" + reason
        assert notice.call_args.args == (NoticeLevel.ERROR, expected)
    else:
        assert notice.call_args.args[0] is NoticeLevel.SUCCESS
        parent.setDetectedUpdateVersion.assert_called_once_with(None)


@pytest.mark.parametrize("options, enabled", [({"silent": True}, True), ({"flag": True}, False)])
@pytest.mark.parametrize("failed", [False, True])
def test_suppressed_check_stays_quiet(monkeypatch, update_env, options, enabled, failed):
    parent, config, _ = update_env
    config.check_update = enabled
    parent.detected_update_version = "v2.0"
    parent.setDetectedUpdateVersion = Mock()
    notice = Mock()
    monkeypatch.setattr(update_notice, 'show_notice', notice)
    monkeypatch.setattr(check_update, 'check_for_update', Mock(
        return_value=None, side_effect=OSError("offline") if failed else None,
    ))
    check_update.checkUpdate(parent, **options)
    notice.assert_not_called()
    check_update.check_for_update.assert_called_once()
    if failed:
        parent.setDetectedUpdateVersion.assert_not_called()
    else:
        parent.setDetectedUpdateVersion.assert_called_once_with(None)


def test_check_in_progress_is_informational_only_for_visible_requests(monkeypatch, update_env):
    parent, config, _ = update_env
    config.check_update = False
    parent.update_thread = Mock(isRunning=Mock(return_value=True))
    notice = Mock()
    monkeypatch.setattr(update_notice, 'show_notice', notice)
    check_update.checkUpdate(parent, flag=True)
    check_update.checkUpdate(parent, silent=True)
    notice.assert_not_called()
    check_update.checkUpdate(parent)
    assert notice.call_args.args[0] is NoticeLevel.INFO
    check_update.check_for_update.assert_not_called()


def test_history_failure_keeps_release_note_and_download_available(qapp, monkeypatch, update_env):
    parent, _, _ = update_env
    monkeypatch.setattr(check_update, 'fetch_changelog', Mock(side_effect=OSError('offline')))
    seen = []
    def inspect_dialog(dlg):
        assert '最新发布说明' in dlg.contentLabel.text()
        assert dlg.githubUpdateCard.isEnabled()
        assert (dlg.banner.currentPill.text(), dlg.banner.targetPill.text()) == ('v1.0', 'v3.0')
        pump_until(qapp, lambda: '暂时无法加载' in dlg.historyStatusLabel.text())
        assert dlg.historyStatus.iconWidget._icon.mark == "alert"
        assert '最新发布说明' in dlg.contentLabel.text()
        assert dlg.githubUpdateCard.isEnabled()
        seen.append(True)
        dlg.done(0)
        return False
    monkeypatch.setattr(check_update.MessageBoxUpdate, 'exec', inspect_dialog)
    check_update.checkUpdate(parent)
    assert seen == [True]


def test_closed_dialog_cancels_running_request(qapp, monkeypatch, update_env):
    parent, _, _ = update_env
    entered = threading.Event()
    cancelled = threading.Event()
    def fetch(target, **kwargs):
        entered.set()
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            if kwargs['cancelled']():
                cancelled.set()
                raise ChangelogCancelled()
            time.sleep(0.01)
        raise AssertionError('closing dialog did not cancel history request')
    monkeypatch.setattr(check_update, 'fetch_changelog', fetch)
    def close_dialog(dlg):
        pump_until(qapp, entered.is_set)
        dlg.done(0)
        pump_until(qapp, cancelled.is_set)
        return False
    monkeypatch.setattr(check_update.MessageBoxUpdate, 'exec', close_dialog)
    check_update.checkUpdate(parent)


@pytest.mark.parametrize("options, enabled", [({"silent": True}, True), ({"flag": True}, False)])
def test_suppressed_discovery_updates_badge_without_opening_dialog(monkeypatch, update_env, options, enabled):
    parent, config, info = update_env
    config.check_update = enabled
    parent.setDetectedUpdateVersion = Mock()
    fetch = Mock()
    monkeypatch.setattr(check_update, 'fetch_changelog', fetch)
    monkeypatch.setattr(check_update, 'MessageBoxUpdate', Mock())
    monkeypatch.setattr(update_notice, 'show_notice', Mock())
    check_update.checkUpdate(parent, **options)
    parent.setDetectedUpdateVersion.assert_called_once_with(info.version)
    check_update.MessageBoxUpdate.assert_not_called()
    update_notice.show_notice.assert_not_called()
    fetch.assert_not_called()
    assert not hasattr(parent, '_update_notes_threads')


@pytest.mark.parametrize("options", [{"silent": True}, {"flag": True}])
def test_desktop_twin_skips_background_checks(monkeypatch, update_env, options):
    parent, _, _ = update_env
    monkeypatch.setattr('utils.desktop_twin.in_desktop_twin', lambda: True)
    monkeypatch.setattr(update_notice, 'show_notice', Mock())
    check_update.checkUpdate(parent, **options)
    check_update.check_for_update.assert_not_called()
    update_notice.show_notice.assert_not_called()


def test_unconfigured_mirror_warns_and_keeps_github_available(monkeypatch, update_env):
    parent, _, _ = update_env
    notice = Mock()
    monkeypatch.setattr(update_notice, 'show_notice', notice)
    monkeypatch.setattr(check_update, 'fetch_changelog', Mock(return_value=''))

    def inspect(dlg):
        dlg.mirrorchyanUpdateCard.button.click()
        assert dlg.githubUpdateCard.button.isEnabled()
        dlg.done(0)
        return False

    monkeypatch.setattr(check_update.MessageBoxUpdate, 'exec', inspect)
    check_update.checkUpdate(parent)
    assert notice.call_args.args[0] is NoticeLevel.WARNING


def test_mirror_with_cdk_checks_mirrorchyan_directly_and_reports_macos_digest_mismatch(monkeypatch, update_env):
    from module.update import release_manifest

    parent, config, _ = update_env
    config.update_source = 'MirrorChyan'
    config.mirrorchyan_cdk = 'test'
    manifest = release_manifest.ReleaseManifest(
        version=1,
        tag='v3.0',
        assets=(
            release_manifest.ReleaseAssetMeta(
                'March7thAssistant_full_macos_arm64.dmg', 'macos', 'arm64', 'full', 12345, 'a' * 64,
            ),
        ),
    )
    note = release_manifest.embed_manifest_comment('- macOS 最新发布说明', manifest)
    mirror = UpdateInfo(
        'MirrorChyan',
        'https://example.com/March7thAssistant_full_macos_arm64.dmg',
        'March7thAssistant_full_macos_arm64.dmg',
        'v3.0',
        sha256='f' * 64,
        release_note=note,
        html_url='https://github.com/moesnow/March7thAssistant/releases/tag/v3.0',
        api_base=None,
        has_compatible_macos_dmg=True,
    )
    monkeypatch.setattr(check_update, 'is_macos_bundle_update_supported', lambda **kwargs: True)
    monkeypatch.setattr('module.update.version_check.is_macos_bundle_update_supported', lambda **kwargs: True)
    monkeypatch.setattr('module.update.version_check.is_compatible_macos_dmg_host', lambda **kwargs: True)
    check_mock = Mock(return_value=mirror)
    monkeypatch.setattr(check_update, 'check_for_update', check_mock)
    thread = check_update.UpdateThread(5, False)
    statuses = []
    thread.updateSignal.connect(statuses.append)
    thread.run()
    assert check_mock.call_count == 1
    assert check_mock.call_args.args[0] == 'MirrorChyan'
    assert statuses == [check_update.UpdateStatus.UPDATE_AVAILABLE]
    assert thread.mirror_version_mismatch
    assert not thread.mirrorchyan_assert_url
    assert thread.github_assert_url == 'https://github.com/moesnow/March7thAssistant/releases/download/v3.0/March7thAssistant_full_macos_arm64.dmg'

    # 再走一次真实弹窗入口，检查摘要不一致的 Mirror酱 卡片和按钮都禁用，开源渠道仍可用。
    monkeypatch.setattr(check_update, 'check_for_update', Mock(return_value=mirror))
    monkeypatch.setattr(check_update, 'fetch_changelog', Mock(return_value=''))
    seen = []
    def inspect(dlg):
        card = dlg.mirrorchyanUpdateCard
        assert not card.isEnabled() and not card.button.isEnabled()
        assert card.findChild(NoticeIcon)._icon.mark == "triangle"
        assert dlg.githubUpdateCard.isEnabled()
        assert card.contentLabel.text() == check_update.tr("该渠道版本与目标版本不一致，请稍后重试")
        assert "QPushButton:disabled" in card.button.styleSheet()
        seen.append(True)
        dlg.done(0)
        return False
    monkeypatch.setattr(check_update.MessageBoxUpdate, 'exec', inspect)
    check_update.checkUpdate(parent)
    assert seen == [True]


def test_successful_history_is_appended_after_latest_note(qapp, monkeypatch, update_env):
    parent, _, _ = update_env
    document = '## v3.0\n- 旧的目标说明\n## v2.0\n- 中间版本\n## v1.0\n- 已安装'
    monkeypatch.setattr(check_update, 'fetch_changelog', Mock(return_value=document))
    def inspect(dlg):
        pump_until(qapp, lambda: '中间版本' in dlg.contentLabel.text())
        assert dlg.historyStatus.iconWidget._icon == InfoBarIcon.SUCCESS
        text = dlg.contentLabel.text()
        assert text.index('最新发布说明') < text.index('中间版本')
        assert '旧的目标说明' not in text
        assert '已安装' not in text
        dlg.done(0)
        return False
    monkeypatch.setattr(check_update.MessageBoxUpdate, 'exec', inspect)
    check_update.checkUpdate(parent)
