import sys
import pytest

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


class TestStyleSheetEnum:
    def test_has_expected_members(self, qapp):
        from app.common.style_sheet import StyleSheet
        assert 'TOOLS_INTERFACE' not in StyleSheet.__members__
        assert hasattr(StyleSheet, 'WORKFLOW_INTERFACE')
        assert 'SETTING_INTERFACE' not in StyleSheet.__members__
        assert hasattr(StyleSheet, 'LINK_CARD')

    def test_path_returns_string(self, qapp):
        from app.common.style_sheet import StyleSheet
        p = StyleSheet.WORKFLOW_INTERFACE.path()
        assert isinstance(p, str)
        assert p.endswith(".qss")

    def test_path_contains_theme(self, qapp):
        from app.common.style_sheet import StyleSheet
        p = StyleSheet.WORKFLOW_INTERFACE.path()
        assert "qss" in p


class TestIsKoreanLanguage:
    def test_returns_bool(self, qapp):
        from app.common.style_sheet import _is_korean_language
        result = _is_korean_language()
        assert isinstance(result, bool)


class TestMacOSFonts:
    def test_style_sheet_replaces_segoe_without_blink_on_macos(self, qapp, monkeypatch):
        from app.common.style_sheet import StyleSheet

        monkeypatch.setattr(sys, "platform", "darwin")
        qss = StyleSheet.LINK_CARD.content()
        assert "Segoe UI" not in qss
        assert "Microsoft YaHei" not in qss
        assert "BlinkMacSystemFont" not in qss
        assert "PingFang SC" in qss
        assert ".AppleSystemUIFont" in qss

    def test_mono_fonts_skip_missing_windows_families_on_macos(self, qapp, monkeypatch):
        from app.help import style as help_style
        from app.pages import style as pages_style

        monkeypatch.setattr(sys, "platform", "darwin")
        assert pages_style.mono(13).families() == ["Menlo", "PingFang SC"]
        assert help_style.mono(13).families() == ["Menlo", "PingFang SC"]

        monkeypatch.setattr(sys, "platform", "win32")
        assert "Cascadia Mono" in pages_style.mono(13).families()
        assert "Cascadia Mono" in help_style.mono(13).families()

    def test_messagebox_fonts_avoid_missing_families_on_macos(self, qapp, monkeypatch):
        from types import SimpleNamespace
        from PySide6.QtWidgets import QPushButton, QWidget
        from app.card.messagebox_custom import MessageBoxTutorial, style_card_button, style_update_notes_html

        monkeypatch.setattr(sys, "platform", "darwin")
        html = style_update_notes_html("<p>修改 <code>配置.yaml</code></p><pre><code>echo ok</code></pre>")
        assert "Cascadia Mono" not in html
        assert "Consolas" not in html
        assert "monospace" not in html
        assert "'Menlo', 'PingFang SC'" in html

        card = SimpleNamespace(button=QPushButton("确定"))
        style_card_button(card)
        btn_qss = card.button.styleSheet()
        assert "Segoe UI" not in btn_qss
        assert "Microsoft YaHei" not in btn_qss
        assert "'PingFang SC', '.AppleSystemUIFont'" in btn_qss

        host = QWidget()
        dialog = MessageBoxTutorial("教程", "<p>运行 <code>demo</code></p>", host)
        try:
            tutorial_html = dialog.tutorialBrowser.toHtml()
            assert "Consolas" not in tutorial_html
            assert "Menlo" in tutorial_html
        finally:
            dialog.close()
            dialog.deleteLater()
            host.deleteLater()

        monkeypatch.setattr(sys, "platform", "win32")
        win_html = style_update_notes_html("<p><code>demo</code></p>")
        assert "Cascadia Mono" in win_html
        style_card_button(card)
        assert "Segoe UI" in card.button.styleSheet()

    def test_logo_hint_and_overlay_fonts_on_macos(self, qapp, monkeypatch):
        from PySide6.QtWidgets import QWidget
        from app.overview.greeting import LogoHint
        from app.run.overlay import GameLogOverlay

        host = QWidget()
        anchor = QWidget(host)
        try:
            monkeypatch.setattr(sys, "platform", "darwin")
            hint = LogoHint(host, anchor)
            qss = hint.styleSheet()
            assert "Sans Serif Collection" not in qss
            assert "Microsoft YaHei UI" not in qss
            assert "sans-serif" not in qss
            assert '"PingFang SC", ".AppleSystemUIFont"' in qss

            overlay = GameLogOverlay()
            try:
                assert overlay.logLabel.font().families() == ["Menlo", "PingFang SC"]
            finally:
                overlay.close()
                overlay.deleteLater()

            monkeypatch.setattr(sys, "platform", "win32")
            win_hint = LogoHint(host, anchor)
            assert "Sans Serif Collection" in win_hint.styleSheet()
        finally:
            host.deleteLater()

    @pytest.mark.skipif(sys.platform != "darwin", reason="仅在 macOS 验证系统字体表")
    def test_macos_target_families_exist_in_font_database(self, qapp):
        from PySide6.QtGui import QFontDatabase

        available = set(QFontDatabase.families())
        for family in ("Menlo", "PingFang SC", ".AppleSystemUIFont", "Apple SD Gothic Neo"):
            assert family in available
