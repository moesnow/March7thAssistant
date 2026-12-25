import re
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


@pytest.fixture
def set_fonts(monkeypatch):
    from app.common import fonts
    from module.config import cfg

    monkeypatch.setattr(fonts, "_active_families", {})
    monkeypatch.setattr(fonts, "installed_font_families", lambda: {
        "harmonyos sans sc": "HarmonyOS Sans SC", "google sans mono": "Google Sans Mono",
    })

    def apply(ui="auto", code="auto"):
        monkeypatch.setitem(cfg.config, "ui_font", ui)
        monkeypatch.setitem(cfg.config, "code_font", code)
        fonts.load_font_preferences(cfg)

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

    @pytest.mark.parametrize("ui", ["auto", "Uninstalled UI"])
    def test_auto_or_missing_fonts_preserve_defaults(self, qapp, monkeypatch, set_fonts, ui):
        from qfluentwidgets import Theme
        from app.common import style_sheet
        from app.help import style as help_style
        from app.common.style_sheet import StyleSheet

        set_fonts(ui=ui, code="Uninstalled Code")
        monkeypatch.setattr(sys, "platform", "win32")
        monkeypatch.setattr(style_sheet, "_is_korean_language", lambda: False)
        assert "font: 33px 'Microsoft YaHei';" in StyleSheet.WORKFLOW_INTERFACE.content(Theme.LIGHT)
        monkeypatch.setattr(style_sheet, "_is_korean_language", lambda: True)
        assert "font: 33px 'Malgun Gothic';" in StyleSheet.WORKFLOW_INTERFACE.content(Theme.LIGHT)
        assert help_style.mono(13).families()[0] == "Cascadia Mono"

    def test_custom_ui_font_applies_to_qfluent_and_application(self, qapp, monkeypatch, set_fonts):
        from PySide6.QtWidgets import QLabel
        from qfluentwidgets import getFont, qconfig, setFontFamilies
        from qfluentwidgets.common import style_sheet as fluent_qss
        from app.common.application import configure_application_fonts
        from app.common.fonts import ui_font_families

        monkeypatch.setattr(fluent_qss, "QssTemplate", fluent_qss.QssTemplate)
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

    @pytest.mark.parametrize("family", [
        "Dad's Recipe",
        'Family "Quoted"',
        r"Back\Slash",
        "Smith, Sons",
        "Ada’s Recipe",
        "名称 [Foundry]",
        "A < B > C",
        "A<AB>C",
        "A &#39; B",
        "Before </style> After",
        "Literal--ThemeColorPrimary",
    ])
    def test_special_font_names_in_fluent_cards_and_rich_text(self, qapp, qtbot, monkeypatch, family):
        from PySide6.QtGui import QIcon, QTextDocument
        from qfluentwidgets import SettingCard, getFont, qconfig, setFontFamilies
        from qfluentwidgets.common import style_sheet as fluent_qss
        from app.card.messagebox_custom import style_update_notes_html
        from app.common import fonts
        from app.common.application import configure_application_fonts
        from module.config import cfg

        monkeypatch.setitem(cfg.config, "ui_font", family)
        monkeypatch.setitem(cfg.config, "code_font", family)
        monkeypatch.setattr(fonts, "_active_families", {})
        monkeypatch.setattr(fonts, "installed_font_families", lambda: {family.casefold(): family})
        monkeypatch.setattr(fluent_qss, "QssTemplate", fluent_qss.QssTemplate)
        old_families = qconfig.get(qconfig.fontFamilies).copy()
        old_font = qapp.font()
        try:
            configure_application_fonts(qapp)
            assert qapp.font().families()[0] == getFont(14).families()[0] == family

            card = SettingCard(QIcon(), "Appearance", "Choose a font")
            qtbot.addWidget(card)
            for theme in (fluent_qss.Theme.LIGHT, fluent_qss.Theme.DARK):
                fluent_qss.FluentStyleSheet.SETTING_CARD.apply(card, theme)
                card.ensurePolished()
                for label, size in ((card.titleLabel, 14), (card.contentLabel, 11)):
                    label.ensurePolished()
                    assert label.font().families() == list(fonts.ui_font_families())
                    assert label.font().pixelSize() == size

            document = QTextDocument()
            document.setHtml(style_update_notes_html("<p><code>inline</code></p><pre><code>block</code></pre>"))
            for text in ("inline", "block"):
                cursor = document.find(text)
                assert not cursor.isNull(), text
                assert cursor.charFormat().font().families()[0] == family, text
        finally:
            qapp.setFont(old_font)
            setFontFamilies(old_families, save=False)

    def test_configured_fonts_resolve_in_native_widgets_and_rich_text(self, qapp, monkeypatch):
        from PySide6.QtGui import QFont, QFontInfo, QTextDocument
        from PySide6.QtWidgets import QLabel
        from app.card.messagebox_custom import style_update_notes_html
        from app.common import fonts
        from module.config import cfg

        installed = tuple(fonts.installed_font_families().values())

        def resolvable_family(*preferred):
            for family in (*preferred, *installed):
                if family in installed and QFontInfo(QFont(family)).family() == family:
                    return family
            pytest.skip("No installed font family resolved by its canonical name")

        monkeypatch.setattr(fonts, "_active_families", {})
        pairs = [
            ("HarmonyOS Sans SC", "Google Sans Mono"),
            ("Segoe UI", "Consolas"),
            ("微软雅黑", "Cascadia Mono"),
            ("Times New Roman", "DejaVu Sans Mono"),
            ("宋体", "Google Sans Mono"),
            ("Yu Gothic", "Consolas"),
            ("Malgun Gothic", "Cascadia Mono"),
            ("PingFang SC", "Menlo"),
            ("DejaVu Sans", "DejaVu Sans Mono"),
        ]
        available = set(installed)
        pairs = [(ui, code) for ui, code in pairs if {ui, code} <= available]
        if not pairs:
            family = resolvable_family()
            pairs = [(family, family)]

        for ui, code in pairs:
            monkeypatch.setitem(cfg.config, "ui_font", ui)
            monkeypatch.setitem(cfg.config, "code_font", code)
            fonts.load_font_preferences(cfg)

            label = QLabel("Font test")
            label.setStyleSheet(f"QLabel {{ font: 18px {fonts.ui_font_css()}; }}")
            label.ensurePolished()
            assert label.font().families()[0] == ui
            assert QFontInfo(label.font()).family() == QFontInfo(QFont(ui)).family(), ui
            assert label.font().pixelSize() == 18

            document = QTextDocument()
            document.setHtml(style_update_notes_html("<p><code>inline</code></p><pre><code>block</code></pre>"))
            for text in ("inline", "block"):
                font = document.find(text).charFormat().font()
                assert font.families()[0] == code
                assert QFontInfo(font).family() == QFontInfo(QFont(code)).family(), (text, code)

    @pytest.mark.skipif(sys.platform != "darwin", reason="仅在 macOS 验证系统字体表")
    def test_macos_target_families_exist_in_font_database(self, qapp):
        from PySide6.QtGui import QFontDatabase

        available = set(QFontDatabase.families())
        for family in ("Menlo", "PingFang SC", ".AppleSystemUIFont", "Apple SD Gothic Neo"):
            assert family in available
