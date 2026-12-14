# coding:utf-8
"""更新弹窗测试：长更新日志可滚动，更新卡片与按钮固定可见可点。"""
import sys

import pytest

pytestmark = pytest.mark.skipif(
    sys.platform != "win32" or not hasattr(sys, 'getwindowsversion'),
    reason="GUI 测试仅在 Windows 平台运行"
)


LONG_CHANGELOG = (
    '<style>a {color: #f18cb9; font-weight: bold;}</style>'
    '<h2>v2026.9.25 更新日志</h2><ul>'
    + ''.join(f'<li>第 {i} 条很长很长的更新内容，用于把弹窗撑到超出窗口高度</li>' for i in range(200))
    + '</ul><p>详见 <a href="https://github.com">GitHub</a></p>'
)
SHORT_CHANGELOG = '<p>短日志</p>'


@pytest.fixture(scope="session")
def qapp():
    try:
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance()
        if app is None:
            app = QApplication(sys.argv)
        return app
    except ImportError:
        pytest.skip("PySide6 未安装")


def _pump(qapp, seconds):
    import time
    t0 = time.monotonic()
    while time.monotonic() - t0 < seconds:
        qapp.processEvents()
        time.sleep(0.01)


def _build_dialog(qapp, content, size=(952, 635)):
    from PySide6.QtWidgets import QWidget

    from app.card.messagebox_custom import MessageBoxUpdate

    parent = QWidget()
    parent.resize(*size)
    parent.show()
    dlg = MessageBoxUpdate("发现新版本", content, parent)
    dlg.show()
    _pump(qapp, 0.6)  # 等淡入动画结束（opacity 回到 1）再断言/采样
    return dlg, parent


@pytest.fixture
def updater(qapp, monkeypatch):
    from PySide6.QtWidgets import QWidget
    from module.update import update_window

    monkeypatch.setattr(update_window.UpdatePrepareWorker, "start", lambda worker: None)
    monkeypatch.setattr(update_window, "in_desktop_twin", lambda: False)
    parent = QWidget()
    parent.resize(952, 635)
    parent.show()
    window = update_window.UpdaterWindow(parent, None, None)
    yield window
    parent.deleteLater()


def test_failed_download_after_automatic_recovery_is_an_error_even_with_retry_button(updater):
    from module.update.downloader import DownloadRecovery

    for recovery in (DownloadRecovery.RETRY, DownloadRecovery.FALLBACK):
        updater.worker.recoveryStarted.emit(recovery)
        assert updater.status.iconWidget._icon.mark == "triangle"
    updater.worker.failed.emit("offline")
    assert updater.status.iconWidget._icon.mark == "alert"
    assert updater.retry_button.isEnabled()


def test_download_recovery_and_cancellation(updater):
    from module.update.downloader import DownloadRecovery
    from module.update.update_engine import UpdateProgress, UpdateStage
    from qfluentwidgets import InfoBarIcon

    icon = updater.status.iconWidget
    assert icon._icon == InfoBarIcon.INFORMATION
    updater.worker.recoveryStarted.emit(DownloadRecovery.RETRY)
    assert icon._icon.mark == "triangle"
    updater._send_to_background()
    tooltip = updater.background_tooltip
    assert tooltip.notice_icon._icon.mark == "triangle"
    updater.worker.progressChanged.emit(UpdateProgress(UpdateStage.DOWNLOAD, "progress", 1, 2))
    assert icon._icon == InfoBarIcon.INFORMATION
    assert tooltip.rotateTimer.isActive() and tooltip.notice_icon.isHidden()
    updater.worker.recoveryStarted.emit(DownloadRecovery.FALLBACK)
    assert tooltip.notice_icon._icon.mark == "triangle"
    assert not tooltip.rotateTimer.isActive()
    tooltip.clicked.emit()
    updater.close_button.click()
    cancelling = updater.status.textLabel.text()
    updater.worker.recoveryStarted.emit(DownloadRecovery.RETRY)
    updater.worker.progressChanged.emit(UpdateProgress(UpdateStage.DOWNLOAD, "late progress", 2, 2))
    assert updater.status.textLabel.text() == cancelling
    assert icon._icon == InfoBarIcon.INFORMATION
    updater.worker.cancelled.emit()
    assert icon._icon == InfoBarIcon.INFORMATION
    assert updater.retry_button.isEnabled()
    updater.retry_button.click()
    updater.worker.failed.emit("failed")
    assert icon._icon.mark == "alert"
    updater.retry_button.click()
    assert icon._icon == InfoBarIcon.INFORMATION
    updater.worker.noUpdate.emit("latest")
    assert icon._icon == InfoBarIcon.SUCCESS


def test_background_ready_keeps_install_action_and_distinguishes_launch_failure(updater, monkeypatch):
    from unittest.mock import Mock
    from qfluentwidgets import InfoBarIcon
    from module.update import update_window

    launch = Mock(side_effect=OSError("unavailable"))
    monkeypatch.setattr(updater, "_launch_helper", launch)
    updater._send_to_background()
    updater.worker.prepared.emit("test.zip", "test")
    tooltip = updater.background_tooltip
    assert tooltip.notice_icon._icon == InfoBarIcon.SUCCESS
    assert not tooltip.rotateTimer.isActive()
    assert not tooltip.notice_icon.isHidden()
    tooltip.clicked.emit()
    assert updater.install_button.isEnabled()
    monkeypatch.setattr(update_window, "in_desktop_twin", lambda: True)
    updater.install_button.click()
    assert updater.status.iconWidget._icon.mark == "triangle"
    launch.assert_not_called()
    monkeypatch.setattr(update_window, "in_desktop_twin", lambda: False)
    updater.install_button.click()
    launch.assert_called_once()
    assert updater.status.iconWidget._icon.mark == "alert"
    assert updater.retry_button.isEnabled()


class TestUpdateDialogLayout:

    @pytest.mark.parametrize("size", [(952, 635), (1280, 640)])
    def test_long_changelog_keeps_buttons_and_cards_visible(self, qapp, size):
        dlg, parent = _build_dialog(qapp, LONG_CHANGELOG, size)
        assert dlg.banner.titleLabel.text() == "发现新版本"
        assert dlg.banner.versions.isHidden()
        assert dlg.rect().contains(dlg.widget.geometry())
        try:
            # 整体不超出遮罩窗口（遮罩尺寸跟随父窗口）
            assert dlg.widget.height() <= dlg.height()

            widget_geo = dlg.widget.geometry()
            # 两张更新卡片固定在滚动区外、完整可见
            for card in (dlg.githubUpdateCard, dlg.mirrorchyanUpdateCard):
                card_bottom = widget_geo.y() + card.geometry().y() + card.height()
                assert card_bottom <= dlg.height()
            # 底部按钮完整可见（布局算术，不用 mapToGlobal）
            buttons_geo = dlg.buttonGroup.geometry()
            button_bottom = widget_geo.y() + buttons_geo.y() + buttons_geo.height()
            assert button_bottom <= dlg.height()
        finally:
            dlg.deleteLater()
            parent.deleteLater()

    def test_only_changelog_scrolls_cards_are_pinned(self, qapp):
        dlg, parent = _build_dialog(qapp, LONG_CHANGELOG)
        try:
            scroll = dlg._scroll
            assert scroll is not None
            # 更新日志在滚动区内
            assert dlg.contentLabel in scroll.widget().findChildren(type(dlg.contentLabel))
            # 两张更新卡片在滚动区之外（固定布局位置）
            assert dlg.textLayout.indexOf(dlg.githubUpdateCard) != -1
            assert dlg.textLayout.indexOf(dlg.mirrorchyanUpdateCard) != -1
            assert dlg.githubUpdateCard not in scroll.widget().findChildren(type(dlg.githubUpdateCard))
            assert dlg.mirrorchyanUpdateCard not in scroll.widget().findChildren(type(dlg.mirrorchyanUpdateCard))
            # 长内容时滚动区受限高约束（内部滚动而非撑破窗口）
            assert scroll.maximumHeight() > 0
            assert scroll.height() <= scroll.maximumHeight()
        finally:
            dlg.deleteLater()
            parent.deleteLater()

    def test_fade_split_applies(self, qapp):
        dlg, parent = _build_dialog(qapp, LONG_CHANGELOG)
        try:
            dlg._start_fade(0.5, 0.5, 5000, None)
            # 整窗挂效果是动画内容突兀闪现的根因，绝不能出现
            assert dlg.graphicsEffect() is None
            assert dlg.widget.graphicsEffect() is not None
            assert dlg._scroll.widget().graphicsEffect() is not None
            dlg._stop_fade()
            assert dlg._scroll.widget().graphicsEffect() is None
        finally:
            dlg.deleteLater()
            parent.deleteLater()


class TestUpdateDialogScrollBackground:
    """滚动区底色必须与面板同色（回归：容器自填底与外框割裂）。"""

    @pytest.mark.parametrize("theme_name", ["light", "dark"])
    def test_scroll_bg_matches_panel(self, qapp, theme_name):
        from PySide6.QtCore import QPoint
        from qfluentwidgets import Theme, qconfig, setTheme

        old_theme = qconfig.theme
        setTheme(Theme.LIGHT if theme_name == "light" else Theme.DARK)
        dlg = parent = None
        try:
            dlg, parent = _build_dialog(qapp, SHORT_CHANGELOG)
            img = dlg.grab().toImage()
            container = dlg._scroll.widget()
            # 滚动区内日志右侧的空白区（底色透出点；短日志很矮，
            # 必须横向取空白，采到字形边缘会得到次像素彩边导致误报）
            p_scroll = container.mapTo(dlg, QPoint(container.width() - 30, container.height() // 2))
            # 滚动区之外的面板底色（按钮区上方）
            p_panel = QPoint(dlg.widget.x() + dlg.widget.width() // 2,
                             dlg.widget.y() + dlg.buttonGroup.y() - 12)
            # mapTo 返回逻辑坐标，抓图的 pixelColor 使用物理像素。
            ratio = img.devicePixelRatio()
            c_scroll = img.pixelColor(p_scroll * ratio)
            c_panel = img.pixelColor(p_panel * ratio)
            delta = max(abs(c_scroll.red() - c_panel.red()),
                        abs(c_scroll.green() - c_panel.green()),
                        abs(c_scroll.blue() - c_panel.blue()))
            assert delta <= 2, (
                f"{theme_name} 主题下滚动区底色 {c_scroll.name()} 与面板 {c_panel.name()} 不一致"
            )
        finally:
            if dlg is not None:
                dlg.deleteLater()
            if parent is not None:
                parent.deleteLater()
            setTheme(old_theme)


class TestUpdateDialogHistory:
    def test_partial_history_warns_without_displacing_channel_buttons(self, qapp, monkeypatch, compiled_locales):
        import gettext
        from PySide6.QtWidgets import QWidget
        from app.card import messagebox_custom
        from module.update.changelog import UpdateNotes, VersionNote

        catalog = gettext.translation("march7th", compiled_locales, languages=["en_US"])
        monkeypatch.setattr(messagebox_custom, "tr", catalog.gettext)
        parent = QWidget()
        parent.resize(952, 635)
        parent.show()
        dlg = messagebox_custom.MessageBoxUpdate("Update", SHORT_CHANGELOG, parent)
        try:
            dlg.prepareHistory("v1.0", "v3.0", "latest")
            dlg.showMirrorMismatch()
            dlg.show()
            dlg.setHistory(UpdateNotes((VersionNote("v3.0", "latest"),), partial=True))
            _pump(qapp, 0.3)
            assert dlg.historyStatus.iconWidget._icon.mark == "triangle"
            assert dlg.rect().contains(dlg.widget.geometry())
            label = dlg.mirrorchyanUpdateCard.contentLabel
            assert label.width() >= label.sizeHint().width()
            assert label.height() >= label.sizeHint().height()
            assert dlg.githubUpdateCard.button.isEnabled()
        finally:
            dlg.deleteLater()
            parent.deleteLater()

    def test_history_appends_without_moving_controls_or_scroll(self, qapp):
        from module.update.changelog import UpdateNotes, VersionNote
        from app.card.messagebox_custom import MessageBoxUpdate
        from PySide6.QtWidgets import QWidget

        parent = QWidget()
        parent.resize(952, 635)
        parent.show()
        dlg = MessageBoxUpdate('更新记录', '', parent)
        dlg.prepareHistory('v1.0', 'v30.0', '- 最新说明\n' * 30)
        dlg.show()
        _pump(qapp, 0.3)
        assert dlg.banner.versions.isVisible()
        assert [p.text() for p in (dlg.banner.currentPill, dlg.banner.targetPill)] == ["v1.0", "v30.0"]
        fixed = (dlg.banner, dlg.githubUpdateCard, dlg.mirrorchyanUpdateCard, dlg.yesButton, dlg.cancelButton)
        before = [w.geometry() for w in fixed]
        dlg._scroll.verticalScrollBar().setValue(20)
        assert dlg._scroll.verticalScrollBar().value() == 20
        sections = tuple(VersionNote(f'v{i}.0', f'- 第 {i} 版\n' * 10) for i in range(30, 0, -1))
        dlg.setHistory(UpdateNotes(sections))
        _pump(qapp, 0.1)
        assert before == [w.geometry() for w in fixed]
        assert dlg.rect().contains(dlg.widget.geometry())
        assert dlg._scroll.verticalScrollBar().value() == 20
        assert 'v21.0' in dlg.contentLabel.text()
        assert 'v20.0' not in dlg.contentLabel.text()
        assert dlg.moreHistoryButton.isVisible()
        dlg.moreHistoryButton.click()
        _pump(qapp, 0.1)
        assert 'v20.0' in dlg.contentLabel.text()
        assert 'v11.0' in dlg.contentLabel.text()
        assert 'v10.0' not in dlg.contentLabel.text()
        dlg.moreHistoryButton.click()
        assert not dlg.moreHistoryButton.isVisible()
        assert 'v1.0' in dlg.contentLabel.text()
        assert 'v30.0/assets/docs/Changelog.md' in dlg.fullHistoryLabel.text()
        dlg.deleteLater()
        parent.deleteLater()

    @pytest.mark.parametrize("outcome", ["loaded", "failed"])
    def test_short_history_releases_reserved_height(self, qapp, outcome):
        from module.update.changelog import UpdateNotes, VersionNote
        from app.card.messagebox_custom import MessageBoxUpdate
        from PySide6.QtWidgets import QWidget

        parent = QWidget()
        parent.resize(1280, 736)
        parent.show()
        dlg = MessageBoxUpdate('发现新版本', '', parent)
        note = '- 修复电脑版启动时未能自动执行指定任务的问题'
        dlg.prepareHistory('v1.0', 'v2.0', note)
        dlg.show()
        _pump(qapp, 0.3)
        scroll = dlg._scroll
        try:
            # 加载期间仍按上限预留高度
            reserved = scroll.height()
            reserved_widget = dlg.widget.height()
            assert reserved == scroll.maximumHeight()
            if outcome == "loaded":
                dlg.setHistory(UpdateNotes((VersionNote('v2.0', note),)))
            else:
                dlg.setHistoryError('历史更新记录暂时无法加载，仍可正常更新')
            _pump(qapp, 0.5)
            # 加载结束后按内容收紧：日志完整显示，底部不留大片空白
            assert scroll.height() < reserved
            assert dlg.widget.height() < reserved_widget
            assert scroll.verticalScrollBar().maximum() == 0
            assert scroll.height() - dlg.fullHistoryLabel.geometry().bottom() <= 12
            assert dlg.rect().contains(dlg.widget.geometry())
            buttons_geo = dlg.buttonGroup.geometry()
            assert dlg.widget.y() + buttons_geo.y() + buttons_geo.height() <= dlg.height()
        finally:
            dlg.deleteLater()
            parent.deleteLater()

    def test_closed_dialog_ignores_late_success_and_failure(self, qapp):
        from module.update.changelog import UpdateNotes, VersionNote
        dlg, parent = _build_dialog(qapp, SHORT_CHANGELOG)
        dlg.prepareHistory('v1.0', 'v2.0', '- 当前发布说明')
        original = dlg.contentLabel.text()
        dlg.setHistory(UpdateNotes((VersionNote('v3.0', '- 错误的目标'),)))
        assert dlg.contentLabel.text() == original
        dlg.done(0)
        previous_status = dlg.historyStatusLabel.text()
        dlg.setHistory(UpdateNotes((VersionNote('v2.0', '- 迟到的说明'),)))
        dlg.setHistoryError('迟到的错误')
        assert dlg.contentLabel.text() == original
        assert dlg.historyStatusLabel.text() == previous_status
        _pump(qapp, 0.2)
        dlg.deleteLater()
        parent.deleteLater()

    def test_update_dialog_renders_extended_markdown_with_theme_styles(self, qapp):
        from module.update.changelog import UpdateNotes, VersionNote
        from app.card.messagebox_custom import MessageBoxUpdate
        from PySide6.QtWidgets import QWidget

        parent = QWidget()
        parent.resize(952, 635)
        parent.show()
        dlg = MessageBoxUpdate('发现新版本', '', parent)
        note = (
            "使用 **v2026.12.5 ～ v2026.12.7**，详见 https://m7a.top/docs/。\n\n"
            "***\n\n"
            "### 升级步骤\n\n"
            "1. 打开目录并双击 `March7th Updater.exe`\n"
            "2. ~~旧方法~~ 已废弃，勿点 [危险链接](javascript:alert(1))\n\n"
            "> **提示：** 不要删除 `userdata`\n\n"
            "```bash\n"
            "m7a --report\n"
            "```\n\n"
            "| 平台 | 支持 |\n"
            "| --- | --- |\n"
            "| 桌面端 | 是 |\n"
        )
        try:
            dlg.prepareHistory('v2026.12.8', 'v2026.12.12', note)
            dlg.setHistory(UpdateNotes((VersionNote('v2026.12.12', note),)))
            html_text = dlg.contentLabel.text()
            assert '<h2 class="version-first">v2026.12.12</h2>' in html_text
            assert '<strong>v2026.12.5 ～ v2026.12.7</strong>' in html_text
            assert '<a href="https://m7a.top/docs/">https://m7a.top/docs/</a>' in html_text
            assert '<h3>升级步骤</h3>' in html_text
            assert '<ol>' in html_text and '<code>March7th Updater.exe</code>' in html_text
            assert '<del>旧方法</del>' in html_text
            assert 'javascript:' not in html_text
            assert '<pre style=' in html_text and 'm7a --report' in html_text
            assert 'class="md-table"' in html_text and 'class="md-th"' in html_text
        finally:
            dlg.deleteLater()
            parent.deleteLater()

    def test_update_dialog_renders_gfm_alerts_as_notice_cards_without_ghosts(self, qapp):
        from module.update.changelog import UpdateNotes, VersionNote
        from app.card.messagebox_custom import MessageBoxUpdate, UpdateAlertCard
        from PySide6.QtWidgets import QWidget

        parent = QWidget()
        parent.resize(1320, 758)
        parent.show()
        dlg = MessageBoxUpdate('发现新版本', '', parent)
        note = (
            "> [!WARNING]\n"
            "> 使用 **v2026.12.5 ～ v2026.12.7** 的用户请参阅 [处理办法](https://m7a.top/docs/#/assets/docs/UpdateBlocked)。\n\n"
            "> [!TIP]\n"
            "> 支持 Mirror酱 增量更新。\n\n"
            "> 普通引用保持原样。\n"
        )
        try:
            dlg.prepareHistory('v2026.12.7', 'v2026.12.12', note)
            dlg.setHistory(UpdateNotes((VersionNote('v2026.12.12', note),)))
            dlg.show()
            _pump(qapp, 0.3)

            assert dlg._notesBlocksHost.isVisible()
            assert not dlg.contentLabel.isVisible()
            cards = dlg._notesBlocksHost.findChildren(UpdateAlertCard)
            assert [c.alertKind for c in cards] == ['warning', 'tip']
            assert '旧版本' not in cards[0].textLabel.text()
            assert 'https://m7a.top/docs/#/assets/docs/UpdateBlocked' in cards[0].textLabel.text()
            # 重建后不应残留未脱离父控件的幽灵子控件
            live_children = [w for w in dlg._notesBlocksHost.children() if isinstance(w, QWidget)]
            assert all(dlg._notesBlocksLayout.indexOf(w) != -1 for w in live_children)
        finally:
            dlg.deleteLater()
            parent.deleteLater()

    @pytest.mark.parametrize("deep", [False, True])
    def test_launch_helper_uses_runtime_path(self, qapp, tmp_path, monkeypatch, deep):
        import os
        import shutil
        import sys
        from unittest.mock import Mock
        from module.update import update_window
        from module.update.extractor import to_windows_long_path

        if deep and sys.platform != "win32":
            pytest.skip("Windows 扩展路径")
        install = tmp_path / "星铁 安装"
        if deep:
            install = install.joinpath(*["a" * 50 for _ in range(5)])
        updater = str(install / "March7th Updater.exe")
        os.makedirs(to_windows_long_path(str(install)), exist_ok=True)
        try:
            with open(to_windows_long_path(updater), "wb") as stream:
                stream.write(b"")
            orig_abspath = os.path.abspath
            monkeypatch.setattr(
                os.path,
                "abspath",
                lambda path: to_windows_long_path(updater) if path == "./March7th Updater.exe" else orig_abspath(path),
            )
            popen = Mock()
            monkeypatch.setattr(update_window.subprocess, "Popen", popen)

            window = update_window.UpdaterWindow.__new__(update_window.UpdaterWindow)
            window.main_window = None
            window._append_log = Mock()
            window._launch_helper("pkg.7z", str(tmp_path / "extract"))

            popen.assert_called_once()
            cmd = popen.call_args.args[0]
            if sys.platform == "win32":
                assert (len(updater) >= 260) is deep
                expected = to_windows_long_path(updater) if deep else updater
            else:
                expected = updater
            assert cmd[0] == expected
        finally:
            shutil.rmtree(to_windows_long_path(str(tmp_path / "星铁 安装")), ignore_errors=True)
