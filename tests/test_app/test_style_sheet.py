import sys
import re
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


@pytest.fixture
def set_fonts(monkeypatch):
    from module.config import cfg

    def apply(ui="auto", code="auto"):
        monkeypatch.setitem(cfg.config, "ui_font", ui)
        monkeypatch.setitem(cfg.config, "code_font", code)

    apply()
    return apply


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
    def test_style_sheet_replaces_segoe_without_blink_on_macos(self, qapp, monkeypatch, set_fonts):
        from app.common.style_sheet import StyleSheet

        monkeypatch.setattr(sys, "platform", "darwin")
        qss = StyleSheet.LINK_CARD.content()
        assert "Segoe UI" not in qss
        assert "Microsoft YaHei" not in qss
        assert "BlinkMacSystemFont" not in qss
        assert "PingFang SC" in qss
        assert ".AppleSystemUIFont" in qss

    def test_platform_defaults_and_custom_mono_fonts(self, qapp, monkeypatch, set_fonts):
        from app.help import style as help_style
        from app.pages import style as pages_style

        monkeypatch.setattr(sys, "platform", "darwin")
        assert pages_style.mono(13).families() == ["Menlo", "PingFang SC"]
        assert help_style.mono(13).families() == ["Menlo", "PingFang SC"]

        monkeypatch.setattr(sys, "platform", "win32")
        assert pages_style.mono(13).families()[0] == "Cascadia Mono"
        assert help_style.mono(13).families()[0] == "Cascadia Mono"

        set_fonts(code="Google Sans Mono")
        for platform in ("darwin", "win32", "linux"):
            monkeypatch.setattr(sys, "platform", platform)
            assert pages_style.mono(13).families()[0] == "Google Sans Mono"
            assert help_style.mono(13).families()[0] == "Google Sans Mono"
            assert "Google Sans Mono" in pages_style.mono(13).families()
        # 自定义字体仍带原有回退，未安装的机器不会失去字形。
        assert "Cascadia Mono" in pages_style.mono(13).families()

    def test_messagebox_fonts_avoid_missing_families_on_macos(self, qapp, monkeypatch, set_fonts):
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

        set_fonts(ui="HarmonyOS Sans SC", code="Google Sans Mono")
        for platform in ("darwin", "win32", "linux"):
            monkeypatch.setattr(sys, "platform", platform)
            custom_html = style_update_notes_html("<p><code>demo</code></p>")
            assert "Google Sans Mono" in custom_html
            assert "HarmonyOS Sans SC" not in custom_html
            style_card_button(card)
            assert "HarmonyOS Sans SC" in card.button.styleSheet()

    def test_logo_hint_and_overlay_fonts_on_macos(self, qapp, monkeypatch, set_fonts):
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
            win_overlay = GameLogOverlay()
            try:
                assert win_overlay.logLabel.font().families() == ["NSimSun"]
            finally:
                win_overlay.close()
                win_overlay.deleteLater()

            set_fonts(ui="HarmonyOS Sans SC", code="Google Sans Mono")
            custom_hint = LogoHint(host, anchor)
            assert "HarmonyOS Sans SC" in custom_hint.styleSheet()
            custom_overlay = GameLogOverlay()
            try:
                assert custom_overlay.logLabel.font().families()[0] == "Google Sans Mono"
            finally:
                custom_overlay.close()
                custom_overlay.deleteLater()
        finally:
            host.deleteLater()

    def test_custom_ui_font_overrides_qss_on_every_platform(self, qapp, monkeypatch, set_fonts):
        from qfluentwidgets import Theme
        from app.common import style_sheet
        from app.common.style_sheet import StyleSheet

        set_fonts(ui="HarmonyOS Sans SC", code="Google Sans Mono")
        for platform in ("win32", "darwin", "linux"):
            monkeypatch.setattr(sys, "platform", platform)
            monkeypatch.setattr(style_sheet, "_is_korean_language", lambda: True)
            link_qss = StyleSheet.LINK_CARD.content(Theme.LIGHT)
            workflow_qss = StyleSheet.WORKFLOW_INTERFACE.content(Theme.LIGHT)
            assert "font: 18px 'HarmonyOS Sans SC'" in link_qss
            assert "font: 33px 'HarmonyOS Sans SC'" in workflow_qss
            for qss in (link_qss, workflow_qss):
                assert not re.search(
                    r"font:\s*\d+px\s+'(?:Segoe UI|Microsoft YaHei|PingFang SC)'", qss)
            assert link_qss.count("'HarmonyOS Sans SC'") == link_qss.count("font:")
            assert workflow_qss.count("'HarmonyOS Sans SC'") == workflow_qss.count("font:")

    def test_auto_ui_font_keeps_windows_qss_default(self, qapp, monkeypatch, set_fonts):
        from qfluentwidgets import Theme
        from app.common.style_sheet import StyleSheet

        monkeypatch.setattr(sys, "platform", "win32")
        workflow_qss = StyleSheet.WORKFLOW_INTERFACE.content(Theme.LIGHT)
        assert "font: 33px 'Microsoft YaHei';" in workflow_qss

    def test_custom_ui_font_applies_to_qfluent_and_application(self, qapp, monkeypatch, set_fonts):
        from PySide6.QtWidgets import QLabel
        from qfluentwidgets import Theme, getFont, qconfig, setFontFamilies
        from app.common.application import configure_application_fonts
        from app.common.fonts import ui_font_families

        old_families = list(qconfig.get(qconfig.fontFamilies))
        old_font = qapp.font()
        try:
            set_fonts(ui="HarmonyOS Sans SC")
            monkeypatch.setattr(sys, "platform", "linux")
            configure_application_fonts(qapp)
            expected = list(ui_font_families())
            assert expected[0] == "HarmonyOS Sans SC"
            assert qapp.font().families() == expected
            assert qapp.font().pointSize() == old_font.pointSize()
            assert QLabel().font().families()[0] == "HarmonyOS Sans SC"
            assert getFont(14).families() == expected

            set_fonts(ui="auto")
            monkeypatch.setattr(sys, "platform", "darwin")
            configure_application_fonts(qapp)
            assert list(qconfig.get(qconfig.fontFamilies)) == ["PingFang SC"]
        finally:
            qapp.setFont(old_font)
            setFontFamilies(old_families, save=False)

    def test_configured_fonts_resolve_to_installed_families(self, qapp, set_fonts):
        from PySide6.QtGui import QFont, QFontDatabase, QFontInfo
        from app.common.fonts import mono_font_families, ui_font_families

        installed = set(QFontDatabase.families())
        if not {"HarmonyOS Sans SC", "Google Sans Mono"} <= installed:
            pytest.skip("本机未安装 HarmonyOS Sans SC / Google Sans Mono")
        set_fonts(ui="HarmonyOS Sans SC", code="Google Sans Mono")
        ui_font = QFont()
        ui_font.setFamilies(list(ui_font_families()))
        mono_font = QFont()
        mono_font.setFamilies(list(mono_font_families()))
        assert QFontInfo(ui_font).family() == "HarmonyOS Sans SC"
        assert QFontInfo(mono_font).family() == "Google Sans Mono"

    @pytest.mark.skipif(sys.platform != "darwin", reason="仅在 macOS 验证系统字体表")
    def test_macos_target_families_exist_in_font_database(self, qapp):
        from PySide6.QtGui import QFontDatabase

        available = set(QFontDatabase.families())
        for family in ("Menlo", "PingFang SC", ".AppleSystemUIFont", "Apple SD Gothic Neo"):
            assert family in available
