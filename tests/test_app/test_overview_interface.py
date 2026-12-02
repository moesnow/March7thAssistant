"""总览的真实 Qt 渲染与交互。所有任务入口由记录调用的模型代替。"""
from dataclasses import replace
from unittest.mock import Mock, call

import pytest
from PySide6.QtCore import QEvent, QPoint, QRect, Qt
from PySide6.QtWidgets import QApplication, QBoxLayout, QWidget
from qfluentwidgets import Theme, qconfig, setTheme
from shiboken6 import isValid

from app import overview_interface as ui
from app.overview import greeting
from module.localization import tr
from module.overview.samples import sample_snapshot
from module.overview.types import Button
from module.config import cfg
from utils.tasks import supported_tasks


@pytest.fixture
def page(qtbot):
    host = QWidget()
    qtbot.addWidget(host)
    host.navigate = Mock()
    host.resize(1060, 740)
    widget = ui.OverviewInterface(host)
    widget.resize(host.size())
    widget.model = Mock()
    host.show()
    yield widget
    host.hide()


@pytest.mark.parametrize("theme", ["light", "dark", "evernight"])
@pytest.mark.parametrize("state", ["ready", "running", "completed", "failed", "setup", "stopped"])
def test_sample_renders(page, state, theme):
    previous = qconfig.get(qconfig.themeMode)
    try:
        setTheme(Theme.LIGHT if theme == "light" else Theme.DARK, save=False)
        page.setEvernightMode(theme == "evernight")
        snapshot = sample_snapshot(state)
        page.render(snapshot)
        QApplication.processEvents()
        assert page.greeting._mode() == theme and page.greeting.pill.text() == snapshot.greeting.badge
        assert page.greeting.titleLabel.fullText() == snapshot.greeting.title
        if state == "completed":
            pill = next(row.pill for row in page.planCard.rows if row.item.id == "power")
            assert page.greeting.pill.text() == pill.text() == "今日已完成"
            assert pill.toolTip() == pill.accessibleName() == "今日已完成，将再次执行"
            weekly = next(row.pill for row in page.planCard.rows if row.item.id == "echo")
            assert weekly.text() == "本周已完成" and not weekly.toolTip()
            daily = next(row.pill for row in page.planCard.rows if row.item.id == "support")
            assert daily.text() == "今日已完成" and not daily.toolTip()
            assert daily.geometry() == weekly.geometry() == pill.geometry()
            assert daily.width() > daily.sizeHint().width()
            assert "↻" in page.planCard.subtitleLabel.fullText()
            image = pill.grab().toImage()
            # 「完成」仍在绿色区域，主题强调色从文字与 ↻ 的间隙才开始。
            pending = next(row.pill for row in page.planCard.rows if row.item.status == "claim_only")
            completed_image = weekly.grab().toImage()
            pending_image = pending.grab().toImage()
            scale = image.devicePixelRatio()
            y = round(3 * scale)
            completed_color = completed_image.pixelColor(completed_image.width() // 2, y)
            accent_color = pending_image.pixelColor(pending_image.width() // 2, y)
            assert completed_color != accent_color
            padding = pill.widthForText("") / 2
            text_end = round((pill.widthForText(pill.text()) - padding) * scale)
            assert all(image.pixelColor(x, y) == completed_color for x in range(image.width() // 2, text_end))
            icon_center = (text_end + image.width() - round(padding * scale)) // 2
            assert image.pixelColor(icon_center, y) == accent_color
            # 将普通标签的文字起点与带图标的标签对齐，直接比较字形，兼容 Windows 次像素抗锯齿。
            daily.setFixedWidth(daily.sizeHint().width())
            reference = daily.grab().toImage()
            daily.setFixedWidth(pill.width())
            text_x = round(padding * scale)
            text_area = (text_x, y, text_end - text_x, image.height() - 2 * y)
            assert image.copy(*text_area) == reference.copy(*text_area)
            assert any(image.pixelColor(x, row_y).red() > image.pixelColor(x, row_y).green() + 30
                       for x in range(text_end, image.width())
                       for row_y in range(image.height() // 4, image.height() * 3 // 4))
        assert page.greeting.phaseBox.isVisible() == (state == "running")
        assert page.greeting.mascot.pose().value == snapshot.greeting.mascot
        art = page.greeting.mascot.imageRect()  # 压到底和弹起时都不会被裁掉
        assert art.width() * (1 + greeting.SQUASH_WIDTH) <= page.greeting.mascot.width()
        mascot = page.greeting.mascot
        mascot._squash = -greeting.STRETCH
        floor = mascot.mapTo(page.view, art.bottomLeft()).y() + 1
        assert round(art.height() * mascot._scale()[1]) <= floor
        mascot._squash = 0
        button = page.greeting.themeButton  # 只在长夜主题下出现，放在状态胶囊那一行、小人左边
        assert button.isVisible() == (theme == "evernight")
        if button.isVisible():
            art = page.greeting.mascot.imageRect().translated(page.greeting.mascot.pos())
            assert button.geometry().right() < art.left()
            assert abs(button.geometry().center().y() - page.greeting.pill.geometry().center().y()) <= 1
            assert not button.geometry().intersects(page.greeting.titleLabel.geometry())
        image = page.view.grab()
        assert image.width() >= 900 and image.height() >= page.greeting.height() and not image.isNull()
    finally:
        setTheme(previous, save=False)


@pytest.mark.parametrize("width", [760, 1060])
def test_overview_head_position_survives_pose_theme_and_card_height_changes(page, width):
    page.resize(width, 740)
    # 在 512 像素高的原画上量发顶（普通打字图高 498），不计黑伞、星星和发饰。
    landmarks = {
        "ready": (4 / 512, 9 / 512),
        "setup": (6 / 512, 21 / 512),
        "running": (13 / 498, 22 / 512),
        "failed": (4 / 512, 21 / 512),
        "completed": (6 / 512, 91 / 512),
    }
    card = page.greeting
    heights = []
    for night in (False, True):
        page.setEvernightMode(night)
        for state, crowns in landmarks.items():
            page.render(sample_snapshot(state))
            QApplication.processEvents()
            rect = card.mascot.imageRect().translated(card.mascot.pos())
            assert card.rect().contains(rect)
            assert rect.height() >= 172  # 原版站姿的插画高度
            if state == "running":
                assert rect.height() == 172 and rect.bottom() == card.height() - 3
            elif night and state == "completed":
                # 撑伞图用满标准横幅中的可用高度；文字换行时插画仍停在原位。
                assert rect.top() == 1 and rect.bottom() == greeting.GREETING_MIN_HEIGHT - 3
            else:
                heights.append(rect.y() + rect.height() * crowns[int(night)])
            if not night and state == "ready":
                assert rect.height() == 172
    page.setEvernightMode(False)
    page.playLogoHint("logo")
    rect = card.mascot.imageRect().translated(card.mascot.pos())
    heights.append(rect.y() + rect.height() * 47 / 512)
    assert all(14 <= y <= 19 for y in heights)


@pytest.mark.parametrize("width", [760, 1060])
def test_result_actions_place_home_next_to_primary_button(page, width):
    page.resize(width, 740)
    for state in ("completed", "failed", "stopped"):
        page.render(sample_snapshot(state))
        QApplication.processEvents()
        primary, home, *others = page.greeting._buttons
        assert home.text() == tr("返回首页") and not home.icon().isNull()
        assert primary.geometry().left() == 0
        assert home.x() - (primary.x() + primary.width()) == page.greeting.buttonLayout.spacing()
        assert all(b.x() > home.geometry().right() for b in others)


@pytest.mark.parametrize("save_fails", [False, True])
def test_evernight_theme_button_opens_the_theme_setting_only_once(page, monkeypatch, save_fails):
    from module.navigation import resolve_link
    from module.overview.snapshot import THEME_BUTTON_USED
    assert resolve_link(ui.THEME_LINK).item.widget == "themeCard"
    set_value = Mock(side_effect=PermissionError("配置文件不可写") if save_fails else None)
    monkeypatch.setattr(cfg, "set_value", set_value)
    page.setEvernightMode(False)
    snapshot = sample_snapshot("ready")
    assert snapshot.theme_button
    page.render(snapshot)
    button = page.greeting.themeButton
    assert button.isHidden()
    page.setEvernightMode(True)
    assert button.isVisible() and button.text() == tr("界面主题")
    button.click()
    page.window().navigate.assert_called_once_with(ui.THEME_LINK)
    set_value.assert_called_once_with(THEME_BUTTON_USED, True)
    assert button.isHidden()
    # 快照还没刷新、或者保存失败时，本次运行也不再出现。
    page.render(snapshot)
    page.setEvernightMode(False)
    page.setEvernightMode(True)
    assert button.isHidden()


def test_used_theme_button_stays_hidden_after_restart(page):
    page.setEvernightMode(True)
    page.render(replace(sample_snapshot("ready"), theme_button=False))
    assert page.greeting._mode() == "evernight" and page.greeting.themeButton.isHidden()


@pytest.mark.parametrize("state", ["ready", "running", "completed", "failed", "setup", "stopped"])
def test_greeting_buttons_dispatch(page, state):
    snapshot = sample_snapshot(state)
    page.render(snapshot)
    methods = {"start_full": "start_full", "continue": "start_full", "stop": "stop",
               "toggle_pause": "toggle_pause", "retry_step": "retry_step", "start_task": "start_task"}
    for action in snapshot.greeting.buttons:
        widget = next(b for b in page.greeting._buttons if b.text().removesuffix(" ›") == action.text)
        if action.id == "choose_task":
            continue
        page.model.reset_mock()
        page.window().navigate.reset_mock()
        widget.click()
        if action.id == "return_home":
            assert page.model.method_calls == [call.return_home(action.target)]
        elif action.id in methods:
            args = (action.target,) if action.id in ("start_task", "retry_step") else ()
            assert page.model.method_calls == [getattr(call, methods[action.id])(*args), call.request_refresh()]
        else:
            page.window().navigate.assert_called_once_with(action.link)
            assert not page.model.method_calls


def test_run_one_task_menu_matches_backend(page, monkeypatch):
    monkeypatch.setattr(cfg, "config", dict(cfg.config, control_backend="adb", ui_profile="touch_720"))
    actions = supported_tasks(cfg)
    captured = []

    def open_menu(menu, *args, **kwargs):
        captured.extend(menu.actions())
        for action in captured:
            action.trigger()
    monkeypatch.setattr(ui.RoundMenu, "exec", open_menu)
    snapshot = sample_snapshot("ready")
    page.render(snapshot)
    choose = next(b for b in snapshot.greeting.buttons if b.id == "choose_task")
    next(w for w in page.greeting._buttons if w.text() == choose.text).click()
    assert [a.text() for a in captured] == [tr(name) for name in actions.values()]
    assert page.model.start_task.call_args_list == [call(key) for key in actions]


def test_default_shortcuts_launch_the_selected_task(page):
    page.render(sample_snapshot("ready"))
    routine, power, currency_wars, divergent = page.shortcutsCard._buttons
    routine.click()
    power.click()
    for button, name in ((currency_wars, "货币战争"), (divergent, "差分宇宙")):
        assert button.text() == tr(name)
        actions = button.menu().actions()
        assert [action.text() for action in actions] == [tr("运行一次"), tr("循环运行"), tr("中途接管")]
        for action in actions:
            action.trigger()
    assert page.model.launch_shortcut.call_args_list == [
        call("routine"), call("power"),
        call("currencywars"), call("currencywarsloop"), call("currencywarstemp"),
        call("divergent"), call("divergentloop"), call("divergenttemp"),
    ]


def test_shortcut_rows_keep_their_spacing_on_first_show(page, qtbot):
    page.render(sample_snapshot("ready"))
    card = page.shortcutsCard
    qtbot.waitUntil(lambda: card._columns == 2 and card._buttons[0].isVisible())
    QApplication.processEvents()

    for column in range(2):
        upper, lower = card._buttons[column], card._buttons[column + 2]
        assert lower.y() - upper.geometry().bottom() - 1 >= card.grid.verticalSpacing()


def test_empty_shortcuts_card_tells_why(page):
    snapshot = sample_snapshot("ready")
    card = page.shortcutsCard
    for values, text in (
        ({"shortcuts_hidden": True}, "当前连接方式没有可用的快捷启动"),
        ({}, "还没有快捷启动，点「编辑」添加常用操作"),
        ({"unavailable": ("shortcuts",)}, "暂时读不到快捷启动"),
    ):
        page.render(replace(snapshot, shortcuts=(), **values))
        assert card.emptyLabel.isVisible() and card.emptyLabel.text() == tr(text) and not card._buttons
        assert card.editLink.isVisible() == ("unavailable" not in values)
    page.render(snapshot)
    assert not card.emptyLabel.isVisible() and len(card._buttons) == 4


def test_retry_without_step_starts_original_task(page):
    snapshot = sample_snapshot("failed")
    retry = Button("start_task", tr("重新运行"), target="power")
    page.render(replace(snapshot, greeting=replace(snapshot.greeting, buttons=(retry,))))
    page.greeting._buttons[0].click()
    page.model.start_task.assert_called_once_with("power")


def test_fold_and_breakpoint(page, qtbot):
    snapshot = sample_snapshot("ready")
    page.render(snapshot)
    card = page.planCard
    active = [item for item in snapshot.plan if item.status not in ("disabled", "unsupported", "suspended")]
    assert 0 < len(active) < len(snapshot.plan)
    assert [row.item for row in card.rows] == active
    card.foldLink.click()
    assert [row.item for row in card.rows] == list(snapshot.plan)
    card.foldLink.click()
    assert [row.item for row in card.rows] == active
    for width, wide in ((ui.WIDE_LAYOUT - 1, False), (ui.WIDE_LAYOUT, True), (ui.WIDE_LAYOUT + 1, True)):
        page.resize(width + page.width() - page.viewport().width(), page.height())
        qtbot.waitUntil(lambda: page.viewport().width() == width)
        assert page.statsGrid.itemAtPosition(0 if wide else 1, 2 if wide else 0).widget() is page.weeklyCard
        expected = QBoxLayout.Direction.LeftToRight if wide else QBoxLayout.Direction.BottomToTop
        assert page.bottomLayout.direction() == expected
        if wide:
            qtbot.waitUntil(lambda: card.geometry().right() < page.sideWidget.geometry().left())
        else:
            qtbot.waitUntil(lambda: page.sideWidget.geometry().bottom() < card.geometry().top())


def test_power_card_counts_up_between_readings(page):
    snapshot = sample_snapshot("ready")  # 17 分钟前为 186
    card = page.powerCard
    card._elapsed = Mock(elapsed=Mock(return_value=0))
    page.render(snapshot)
    assert (card.valueLabel.text(), card.unitLabel.text(), card.badge.text()) == ("188", "/ 300", "+1 · 1:00")
    assert card.meter._fraction == 188 / 300 and "186" in card.noteLabel.fullText()
    for elapsed, value, countdown in ((59_000, "188", "0:01"), (60_000, "189", "6:00"), (421_000, "190", "5:59")):
        card._elapsed.elapsed.return_value = elapsed
        card._refresh()
        assert (card.valueLabel.text(), card.badge.text()) == (value, f"+1 · {countdown}")
        assert card._timer.isActive()
    card.hide()
    assert not card._timer.isActive()
    card.show()
    assert card._timer.isActive()
    page.render(replace(snapshot, power=replace(snapshot.power, value=300)))
    assert (card.valueLabel.text(), card.badge.text()) == ("300", tr("已回满")) and not card._timer.isActive()
    page.render(replace(snapshot, power=replace(snapshot.power, value=None)))
    assert card.valueLabel.text() == "—" and card.badge.isHidden() and not card._timer.isActive()
    page.render(replace(snapshot, power=None, unavailable=("power",)))
    assert card.valueLabel.text() == "—" and card.noteLabel.fullText() == tr("暂时读不到开拓力")


def test_context_menu_changes_background_and_mascot(page, monkeypatch, tmp_path):
    chosen = str(tmp_path / "custom.webp")
    write = Mock()
    monkeypatch.setattr(cfg, "set_value", write)
    monkeypatch.setattr(ui.QFileDialog, "getOpenFileName", lambda *_: (chosen, ""))
    snapshot = sample_snapshot("ready")
    for label, background, shown, expected in (
        ("更换问候区背景", "", True, ("banner_path", chosen)),
        ("恢复默认背景", chosen, True, ("banner_path", "")),
        ("隐藏 Q 版小人", "", True, ("overview_show_mascot", False)),
        ("显示 Q 版小人", "", False, ("overview_show_mascot", True)),
    ):
        def open_menu(menu, *args):
            next(action for action in menu.actions() if action.text() == tr(label)).trigger()
        monkeypatch.setattr(ui.RoundMenu, "exec", open_menu)
        page.render(replace(snapshot, background=background, show_mascot=shown))
        page.greeting.customContextMenuRequested.emit(QPoint(12, 12))
        write.assert_called_once_with(*expected)
        page.model.refresh.assert_called_once_with()
        write.reset_mock()
        page.model.reset_mock()


def test_theme_signal_disconnects_on_destruction(qapp):
    previous = qconfig.get(qconfig.themeMode)
    widget = ui.OverviewInterface()
    widget.render(sample_snapshot("ready"))
    widget.deleteLater()
    QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert not isValid(widget)
    try:
        setTheme(Theme.DARK, save=False)
        setTheme(Theme.LIGHT, save=False)
        QApplication.processEvents()
    finally:
        setTheme(previous, save=False)


def test_reduced_motion_suppresses_mascot_bounce(page, monkeypatch, qtbot):
    page.render(sample_snapshot("ready"))
    mascot = page.greeting.mascot
    for enabled in (False, True):
        monkeypatch.setattr(greeting, "animations_enabled", lambda: enabled)
        qtbot.mouseClick(mascot, Qt.MouseButton.LeftButton)
        assert (mascot.animation.state() == mascot.animation.State.Running) == enabled


def test_mascot_squash_follows_android(page, monkeypatch, qtbot):
    monkeypatch.setattr(greeting, "animations_enabled", lambda: True)
    page.render(sample_snapshot("ready"))
    mascot = page.greeting.mascot
    animation = mascot.animation
    qtbot.mousePress(mascot, Qt.MouseButton.LeftButton)
    assert animation.state() == animation.State.Stopped  # 松手才算点击
    qtbot.mouseRelease(mascot, Qt.MouseButton.LeftButton)
    animation.pause()
    for elapsed, scale in ((0, (1, 1)), (70, (1.14, 0.78)), (194, (0.9479, 1.0819)), (319, (1.0194, 0.9695))):
        animation.setCurrentTime(elapsed)
        assert mascot._scale() == pytest.approx(scale, abs=0.001)
    animation.setCurrentTime(194)
    stretched = mascot._squash
    mascot.bounce()  # 连点：从当前的形变继续
    animation.pause()
    animation.setCurrentTime(0)
    assert mascot._squash == stretched
    animation.setCurrentTime(70)
    assert mascot._scale() == pytest.approx((1.14, 0.78))
    animation.setCurrentTime(greeting.BOUNCE_MS)
    assert mascot._scale() == (1, 1)


def test_umbrella_bounces_into_page_margin_and_returns(page, monkeypatch, qtbot):
    monkeypatch.setattr(greeting, "animations_enabled", lambda: True)
    page.setEvernightMode(True)
    page.render(sample_snapshot("completed"))
    QApplication.processEvents()
    card = page.greeting
    mascot = card.mascot
    margin = QRect(mascot.mapTo(page.view, QPoint()).x(), 0, mascot.width(), card.y())

    def margin_image():
        return page.view.grab(margin).toImage()

    original = margin_image()
    qtbot.mouseClick(mascot, Qt.MouseButton.LeftButton)
    mascot.animation.pause()
    mascot.animation.setCurrentTime(70)
    assert margin_image() == original
    mascot.animation.setCurrentTime(194)
    assert mascot._scale()[1] == pytest.approx(1.082, abs=0.001)
    assert margin_image() != original
    mascot.animation.setCurrentTime(greeting.BOUNCE_MS)
    assert margin_image() == original


@pytest.mark.parametrize("accepted", [True, False])
def test_edit_link_refreshes_only_after_save(page, monkeypatch, accepted):
    from app.overview import shortcut_dialog
    dialog = Mock()
    dialog.return_value.exec.return_value = accepted
    monkeypatch.setattr(shortcut_dialog, "ShortcutEditDialog", dialog)
    page.render(sample_snapshot("ready"))
    assert page.shortcutsCard.editLink.isVisible()
    page.shortcutsCard.editLink.click()
    dialog.assert_called_once_with(page.window())
    assert page.model.request_refresh.call_count == int(accepted)


@pytest.mark.parametrize("accepted", [True, False])
def test_order_link_refreshes_only_after_save(page, monkeypatch, accepted):
    from app.overview import order_dialog
    dialog = Mock()
    dialog.return_value.exec.return_value = accepted
    monkeypatch.setattr(order_dialog, "RunOrderDialog", dialog)
    page.render(sample_snapshot("ready"))
    assert page.planCard.orderLink.isVisible() and page.planCard.orderLink.text() == tr("调整顺序")
    page.planCard.orderLink.click()
    dialog.assert_called_once_with(page.window())
    assert page.model.request_refresh.call_count == int(accepted)


def test_order_link_is_hidden_for_touch_or_an_unreadable_plan(page):
    snapshot = sample_snapshot("ready")
    page.render(replace(snapshot, plan_orderable=False))
    assert not page.planCard.orderLink.isVisible()
    page.render(replace(snapshot, unavailable=("plan",)))
    assert not page.planCard.orderLink.isVisible()
