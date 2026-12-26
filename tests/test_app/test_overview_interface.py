"""总览的真实 Qt 渲染与交互。所有任务入口由记录调用的模型代替。"""
from dataclasses import replace
from unittest.mock import Mock, call

import numpy as np
import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, Qt
from PySide6.QtGui import QColor, QImage, QMouseEvent, QPainter
from PySide6.QtWidgets import QApplication, QBoxLayout, QWidget
from qfluentwidgets import InfoBadge, Theme, qconfig, setTheme
from shiboken6 import isValid

from app import overview_interface as ui
from app.common.design_tokens import DARK, EVERNIGHT_LAVENDER, EVERNIGHT_RED, LIGHT
from app.overview import greeting
from app.overview.style import PLAN_TONES, tone, with_alpha
from module.localization import tr
from module.overview.samples import sample_snapshot
from module.overview.types import Button, DailyTraining, WeeklyItem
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


def test_evernight_progress_distinguishes_completed_weekly_and_current(page):
    def fill(meter):
        image = meter.grab().toImage()
        return image.pixelColor(image.width() // 2, image.height() // 2).name()

    previous = qconfig.get(qconfig.themeMode)
    try:
        setTheme(Theme.DARK, save=False)
        page.setEvernightMode(True)
        snapshot = sample_snapshot("running")
        page.render(replace(snapshot, daily=DailyTraining(True, snapshot.now, 500),
                            weekly=(WeeklyItem("echo", "历战余响", True, True),)))
        QApplication.processEvents()
        assert fill(page.dailyCard.meter) == DARK.success
        assert fill(page.weeklyCard.meter) == EVERNIGHT_LAVENDER

        phases = page.greeting.phaseProgress.grab().toImage()
        y = round(2 * phases.devicePixelRatio())
        for segment, expected in enumerate((DARK.success, DARK.success, EVERNIGHT_RED)):
            assert phases.pixelColor(round((segment + 0.5) * phases.width() / 4), y).name() == expected

        page.setEvernightMode(False)
        assert fill(page.weeklyCard.meter) == DARK.sky_blue
    finally:
        setTheme(previous, save=False)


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
        rows = page.planCard.rows
        assert len({row.pill.geometry().left() for row in rows}) == 1
        assert len({row.pill.width() for row in rows}) == 1
        assert all(row.pill.width() >= row.pill.sizeHint().width() for row in rows)
        if state == "completed":
            pill = next(row.pill for row in rows if row.item.id == "power")
            assert page.greeting.pill.text() == pill.text() == "今日已完成"
            assert pill.toolTip() == pill.accessibleName() == "今日已完成，将再次执行"
            weekly = next(row.pill for row in page.planCard.rows if row.item.id == "echo")
            assert weekly.text() == "本周已完成" and not weekly.toolTip()
            daily = next(row.pill for row in page.planCard.rows if row.item.id == "support")
            assert daily.text() == "今日已完成" and not daily.toolTip()
            assert daily.geometry() == weekly.geometry() == pill.geometry()
            assert "↻" in page.planCard.subtitleLabel.fullText()
            assert pill.grab().toImage() == daily.grab().toImage()
            repeat_badge = pill.parentWidget().findChild(InfoBadge)
            pending_background, pending_foreground = tone(PLAN_TONES["pending"], theme == "evernight")
            assert repeat_badge.lightBackgroundColor == with_alpha(LIGHT.brand_pink, 0.14)
            assert repeat_badge._backgroundColor() == pending_background
            assert repeat_badge.palette().color(repeat_badge.foregroundRole()) == pending_foreground
            for row in rows:
                badge = row.findChild(InfoBadge)
                if row.item.status == "done_repeat":
                    assert badge.isVisible() and badge.text() == "↻"
                    assert badge.geometry().contains(row.pill.geometry().topRight())
                    assert badge.y() < row.pill.y() and badge.geometry().right() > row.pill.geometry().right()
                    assert row.rect().contains(badge.geometry())
                    assert not badge.geometry().intersects(row.chevron.geometry())
                else:
                    assert badge is None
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


def _render_mascot(card):
    dpr = card.mascot.devicePixelRatioF()
    image = QImage((card.size().toSizeF() * dpr).toSize(), QImage.Format.Format_ARGB32_Premultiplied)
    image.setDevicePixelRatio(dpr)
    image.fill(Qt.GlobalColor.transparent)
    with QPainter(image) as painter:
        painter.translate(card.mascot.pos())
        card.mascot.paintArtwork(painter)
    return image


@pytest.mark.parametrize("width", [760, 1060])
@pytest.mark.parametrize("night", [False, True])
def test_overview_figures_share_pose_height_and_touch_card_bottom(page, width, night):
    page.resize(width, 740)
    page.setEvernightMode(night)
    card = page.greeting
    mascot = card.mascot

    def assert_shoes_touch_floor():
        QApplication.processEvents()
        art = mascot.imageRect().translated(mascot.pos())
        assert art.bottom() == card.rect().bottom()
        assert mascot.geometry().right() == card.rect().right()
        assert card.rect().contains(art)
        # 直接验绘制出来的鞋底；坐姿只看两只鞋，避开桌脚和椅轮。
        image = _render_mascot(card)
        dpr = image.devicePixelRatio()
        left, right = 0, 1
        if mascot.pose() == greeting.Mascot.TYPING:
            left, right = (0.51, 0.68) if night else (0.37, 0.63)
        xs = range(round((art.left() + left * art.width()) * dpr),
                   round((art.left() + right * art.width()) * dpr))
        shoes = [x for x in xs if image.pixelColor(x, image.height() - 1).alpha() >= 128]
        assert len(shoes) >= 3, mascot.pose()
        # 两只鞋可能一高一低，从鞋底附近的一小段轮廓量中心。
        near_floor = [x for x in xs if any(image.pixelColor(x, y).alpha() >= 128
                                           for y in range(image.height() - round(4 * dpr), image.height()))]
        foot_x = (near_floor[0] + near_floor[-1]) / (2 * dpr)
        assert card.width() - foot_x == pytest.approx(greeting.OVERVIEW_ANCHOR_RIGHT, abs=8), mascot.pose()

        if mascot._squash == 0:
            # 从静止画面的发色轮廓取发顶，撑伞和眩晕时避开伞面和星星。
            rgba = image.convertToFormat(QImage.Format.Format_RGBA8888)
            pixels = np.frombuffer(rgba.bits(), dtype=np.uint8).reshape(rgba.height(), rgba.width(), 4)
            region = pixels[round(art.top() * dpr):, round(art.left() * dpr):round((art.right() + 1) * dpr)]
            h, w = region.shape[:2]
            if night and mascot.pose() == greeting.Mascot.WAVE:
                x1, x2, y1, y2 = 0.37, 0.49, 0.15, 0.23
            elif mascot.pose() == greeting.Mascot.DIZZY:
                x1, x2, y1, y2 = 0.43, 0.55, 0.07, 0.14
            else:
                x1, x2, y1, y2 = 0.30, 0.65, 0, 0.15
            sample = region[round(h * y1):round(h * y2), round(w * x1):round(w * x2)]
            r, g, b, alpha = sample.astype(int).transpose(2, 0, 1)
            hair = (alpha >= 128) & (r >= 148) & (g >= 75) & (b >= 95) & (r > g + 9) & (b > g + 3) & (r > b + 5)
            crown = np.flatnonzero(hair.sum(axis=1) >= 3)[0] + round(h * y1)
            reference = 243 if mascot.pose() == greeting.Mascot.TYPING else 232
            assert h - 1 - crown == pytest.approx(reference * dpr / 1.5, abs=2)

    surfaces = {}
    for state in ("ready", "setup", "completed", "failed", "stopped", "running"):
        page.render(sample_snapshot(state))
        QApplication.processEvents()
        # 同尺寸下，换姿势不会移动左侧内容，也不会重新生成星轨背景。
        key = (card.width(), card.height())
        surface = card._surfaceImage(), card.titleLabel.geometry().right()
        assert surfaces.setdefault(key, surface) == surface
        assert not card.buttonBox.geometry().intersects(mascot.geometry())
        for squash in (1, -greeting.STRETCH, 0):
            mascot._squash = squash
            assert_shoes_touch_floor()
    if not night:
        page.playLogoHint("mascot")
        assert_shoes_touch_floor()
        page.dismissLogoHint()
        assert_shoes_touch_floor()

    failed = sample_snapshot("failed")
    page.render(replace(failed, greeting=replace(failed.greeting, description="第一行\n第二行\n第三行")))
    assert_shoes_touch_floor()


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
def test_greeting_buttons_dispatch(page, state, monkeypatch):
    snapshot = sample_snapshot(state)
    page.render(snapshot)
    opened = Mock()
    monkeypatch.setattr("app.run.report.open_report", opened)
    methods = {"start_full": "start_full", "continue": "start_full", "stop": "stop",
               "toggle_pause": "toggle_pause", "retry_run": "retry_run", "start_task": "start_task"}
    for action in snapshot.greeting.buttons:
        widget = next(b for b in page.greeting._buttons if b.text().removesuffix(" ›") == action.text)
        if action.id == "choose_task":
            continue
        page.model.reset_mock()
        page.window().navigate.reset_mock()
        widget.click()
        if action.id == "return_home":
            assert page.model.method_calls == [call.return_home(action.target)]
        elif action.id == "report_issue":
            opened.assert_called_once_with(page.window(), action.target)
            assert not page.model.method_calls
        elif action.id in methods:
            args = (action.target,) if action.id in ("start_task", "retry_run") else ()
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


def test_plan_status_width_is_reserved_before_any_task_is_completed(page):
    first, second = sample_snapshot("ready").plan[:2]
    pending = replace(first, status="pending", status_text=tr("将执行"))
    disabled = replace(second, status="disabled", status_text=tr("未开启"))
    card = page.planCard
    card.setItems([pending, disabled])
    pill = card.rows[0].pill
    completed_width = max(pill.widthForText(tr(label)) for label in ("今日已完成", "本周已完成", "本月已完成"))
    assert pill.width() == completed_width > pill.sizeHint().width()
    card.foldLink.click()
    assert [row.pill.width() for row in card.rows] == [completed_width, completed_width]
    for status, label in (("done_day", "今日已完成"), ("done_month", "本月已完成")):
        card.setItems([pending, replace(second, status=status, status_text=tr(label))])
        assert [row.pill.width() for row in card.rows] == [completed_width, completed_width]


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


def test_stat_text_scope_cache_and_native_fallback(page, monkeypatch):
    from app.overview import stat_text

    snapshot = sample_snapshot("setup")
    page.render(snapshot)
    QApplication.processEvents()
    cards = (page.powerCard, page.dailyCard, page.weeklyCard, page.scheduleCard)
    native = [card.grab().toImage() for card in cards]
    render = Mock(side_effect=RuntimeError("mask failed"))
    monkeypatch.setattr(stat_text, "_render", render)
    page.render(replace(snapshot, text_rendering="crisp"))
    for _ in range(2):  # 失败也应缓存，避免每次重绘都报错。
        for card, original in zip(cards, native):
            assert card.grab().toImage() == original
    texts = [c.args[0] for c in render.call_args_list]
    for card in cards:
        assert texts.count(card.titleLabel.text()) == 1
        assert card.valueLabel.text() not in texts
    assert page.powerCard.noteLabel.text() in texts

    # 混排和已经省略的说明交还原控件，保留提示。切回原生后纯汉字也不再走文字层。
    render.reset_mock()
    card = page.dailyCard
    long_note = "每日实训" * 20
    for note in ("今天还差 20 活跃度", "Today", long_note):
        card.setNote(note)
        card.noteLabel.grab()
    assert card.noteLabel.toolTip() == card.noteLabel.fullText() == long_note
    page.render(snapshot)
    for current, original in zip(cards, native):
        assert current.grab().toImage() == original
    render.assert_not_called()


def test_stat_text_paints_transparent_glyphs_and_reuses_only_matching_rows(qtbot):
    from app.overview.stat_text import StatText
    from app.overview.widgets import ElidedLabel

    label = ElidedLabel(size=12)
    qtbot.addWidget(label)
    label.resize(180, 36)
    label.ensurePolished()
    label.setFullText("运行一次清体力后显示")
    if not all(label.fontMetrics().inFontUcs4(ord(c)) for c in label.text()):
        pytest.skip("当前平台没有可用的中文字体")
    layer = StatText(label)
    native = label.grab().toImage()
    layer.setMode("soft")
    soft = label.grab().toImage()
    cached = layer._image
    assert cached is not None and cached.pixelColor(0, 0).alpha() == 0
    assert label.grab().toImage() == soft and layer._image is cached
    layer.setMode("crisp")
    label.grab()
    assert layer._image is not None and layer._image is not cached
    previous = layer._image
    label.setFullText("本周周常")
    label.grab()
    assert layer._image is not None and layer._image != previous
    previous = layer._image
    label.setTextColor(QColor("red"), QColor("red"))
    label.grab()
    assert layer._image is not None and layer._image != previous
    label.setTextColor()
    label.setFullText("运行一次清体力后显示")
    layer.setMode("native")
    assert label.grab().toImage() == native and layer._image is None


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


@pytest.mark.parametrize("mode", ["light", "dark", "evernight"])
def test_christmas_changes_greeting_without_resetting_task(page, mode, christmas_day, monkeypatch):
    monkeypatch.setattr(greeting, "isDarkTheme", lambda: mode != "light")
    page.setEvernightMode(mode == "evernight")
    page.render(sample_snapshot("running"))
    QApplication.processEvents()
    card = page.greeting
    assert card._mode() == mode
    buttons = tuple(card._buttons)
    title = card.titleLabel.fullText()
    ordinary = card._surfaceImage()
    card.crossfade.play(ordinary)
    christmas_day(24)
    decorated = card._surfaceImage()
    assert decorated != ordinary and card.crossfade._previous is None
    for day in (25, 26, 27):
        christmas_day(day)
        assert card._surfaceImage().cacheKey() == decorated.cacheKey()
    christmas_day(28)
    assert card._surfaceImage() == ordinary
    assert card.titleLabel.fullText() == title and tuple(card._buttons) == buttons
    page.model.refresh.assert_not_called()


@pytest.mark.parametrize("mode", ["light", "dark", "evernight"])
def test_christmas_ornament_swings_independently_and_returns_to_rest(page, qtbot, monkeypatch, mode, christmas_day):
    monkeypatch.setattr(greeting, "isDarkTheme", lambda: mode != "light")
    page.setEvernightMode(mode == "evernight")
    page.render(sample_snapshot("completed"))
    QApplication.processEvents()
    card = page.greeting
    button = card.ornament
    assert button.isHidden()
    christmas_day(24)
    clicked = Mock()
    card.mascotClicked.connect(clicked)
    card.themeRequested.connect(clicked)
    card.actionTriggered.connect(clicked)
    still = card._surfaceImage()
    center = button.geometry().center()
    assert card.childAt(center) is button
    assert card.childAt(button.geometry().topLeft()) is not button
    if mode == "evernight":
        assert card.childAt(card.themeButton.geometry().center()) is card.themeButton
    before = card.grab(button.geometry()).toImage()
    pos = button.mapFromParent(center)
    qtbot.mousePress(button, Qt.LeftButton, pos=pos)
    assert button.isDown()
    pressed = card.grab(button.geometry()).toImage()

    def difference(image):
        return np.frombuffer(image.constBits(), np.uint8).astype(np.int16) - np.frombuffer(before.constBits(), np.uint8)

    # 白色高光只提亮挂饰，深色背景不应透过来。
    delta = difference(pressed)
    assert delta.min() >= -1 and delta.max() > 20
    qtbot.mouseRelease(button, Qt.LeftButton, pos=pos)
    assert card.grab(button.geometry()).toImage() == pressed
    animation = button.animation
    animation.setCurrentTime(100)
    assert button._angle == pytest.approx(14, abs=.1)
    assert card.grab(button.geometry()).toImage() != before
    assert card._surfaceImage().cacheKey() == still.cacheKey()
    # 点击已经摆出原范围的左缘，连点从当前角度继续。
    edge = button._transform.map(QPoint(-21, 46))
    assert card.childAt(button.pos() + edge) is button
    qtbot.mouseClick(button, Qt.LeftButton, pos=edge)
    assert button._angle == pytest.approx(14, abs=.1)
    animation.setCurrentTime(100)
    assert button._angle < 0
    # 每 225 ms 摆回正中，在相同位置比较高光，避免把角度变化算成亮度变化。
    for ms, strength in ((225, 1.), (450, .84), (675, .32)):
        animation.setCurrentTime(ms)
        frame = card.grab(button.geometry()).toImage()
        assert difference(frame).sum() / delta.sum() == pytest.approx(strength, abs=.03)
    animation.setCurrentTime(animation.duration())
    assert button._angle == 0 and card.grab(button.geometry()).toImage() == before
    assert card.childAt(button.pos() + edge) is not button

    # 在摆出的左缘按住不动，等挂饰摆离指针再松手，应取消高光且不再起摆。
    button.click()
    animation.setCurrentTime(100)
    qtbot.mousePress(button, Qt.LeftButton, pos=edge)
    assert button.isDown()
    animation.setCurrentTime(animation.duration())
    assert not button.hitButton(edge) and card.grab(button.geometry()).toImage() == pressed
    qtbot.mouseRelease(button, Qt.LeftButton, pos=edge)
    assert not button.isDown() and animation.state() == animation.State.Stopped
    assert card.grab(button.geometry()).toImage() == before
    clicked.assert_not_called()
    page.model.refresh.assert_not_called()


def test_christmas_ornament_repeated_taps_keep_the_highlight(page, qtbot, christmas_day, monkeypatch):
    christmas_day(24)
    page.render(sample_snapshot("ready"))
    button = page.greeting.ornament
    # 同时检查 Qt 在松手信号前的同步重绘，只比较事件后的截图会漏掉中间的暗帧。
    painted = []
    current_art = button._currentArt

    def capture():
        art = current_art()
        painted.append(art)
        return art

    monkeypatch.setattr(button, "_currentArt", capture)
    qtbot.mousePress(button, Qt.LeftButton)
    bright = button.grab().toImage()
    qtbot.mouseRelease(button, Qt.LeftButton)
    for _ in range(3):
        button.animation.setCurrentTime(225)
        qtbot.mousePress(button, Qt.LeftButton)
        assert button.grab().toImage() == bright
        qtbot.mouseRelease(button, Qt.LeftButton)
        assert button.grab().toImage() == bright
    assert all(art == button._lit for art in painted)

    # 淡出时快速再点，按下和松手两帧都应接续原亮度，再逐渐回到最高亮度。
    button.animation.setCurrentTime(675)
    fading = button.grab().toImage()
    assert fading != bright
    qtbot.mousePress(button, Qt.LeftButton)
    assert button.grab().toImage() == fading
    qtbot.mouseRelease(button, Qt.LeftButton)
    assert button.grab().toImage() == fading
    button._relight.setCurrentTime(45)
    midway = button.grab().toImage()
    assert midway != bright and midway != fading
    qtbot.mouseClick(button, Qt.LeftButton)
    assert button.grab().toImage() == midway
    button._relight.setCurrentTime(90)
    assert button.grab().toImage() == bright


def test_christmas_ornament_respects_reduced_motion(page, qtbot, monkeypatch, christmas_day):
    from app.overview import style

    monkeypatch.setattr(style, "animations_enabled", lambda: False)
    christmas_day(24)
    page.render(sample_snapshot("ready"))
    button = page.greeting.ornament
    before = button.grab().toImage()
    qtbot.mousePress(button, Qt.LeftButton)
    assert button.isDown()
    pressed = button.grab().toImage()
    assert pressed != before
    qtbot.mouseRelease(button, Qt.LeftButton)
    assert button.animation.state() == button.animation.State.Stopped
    assert button._flash.interval() == 300 and button.grab().toImage() == pressed
    qtbot.waitUntil(lambda: button.grab().toImage() == before)
    button.click()
    christmas_day(28)
    assert not button._flash.isActive()


def test_christmas_keeps_custom_cover_and_hidden_mascot(page, christmas_day, tmp_path):
    image = QImage(32, 32, QImage.Format.Format_RGB32)
    image.fill(Qt.GlobalColor.darkGreen)
    path = str(tmp_path / "cover.png")
    assert image.save(path)
    page.render(replace(sample_snapshot("ready"), background=path, show_mascot=False))
    card = page.greeting
    original = card._surfaceImage()
    for day in (24, 28):
        christmas_day(day)
        assert card.mascot.isHidden()
        assert card.ornament.isHidden()
        assert card._surfaceImage() == original


def test_greeting_layers_keep_their_positions_when_mascot_is_hidden(page, tmp_path):
    snapshot = sample_snapshot("ready")
    card = page.greeting
    # 超宽自定义图片只有最右边的一条红色。同一条边在裁剪后仍应可见。
    image = QImage(2400, 200, QImage.Format.Format_RGB32)
    image.fill(Qt.GlobalColor.blue)
    with QPainter(image) as painter:
        painter.fillRect(2380, 0, 20, 200, Qt.GlobalColor.red)
    path = str(tmp_path / "wide.png")
    assert image.save(path)
    for background in ("", path):
        page.render(replace(snapshot, background=background))
        QApplication.processEvents()
        if background:
            cover = card._coverImage()
            assert cover.pixelColor(cover.width() - 1, 0) == QColor(Qt.GlobalColor.red)
        surface = card._surfaceImage()
        title, buttons = card.titleLabel.geometry(), card.buttonBox.geometry()
        page.render(replace(snapshot, background=background, show_mascot=False))
        QApplication.processEvents()
        assert card.mascot.isHidden()
        assert card._surfaceImage() == surface
        assert card.titleLabel.geometry() == title and card.buttonBox.geometry() == buttons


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


@pytest.mark.parametrize("theme", ["light", "dark", "evernight"])
def test_mascot_can_cover_controls_and_be_dragged_back(page, qtbot, monkeypatch, theme):
    monkeypatch.setattr(greeting, "animations_enabled", lambda: False)
    previous = qconfig.get(qconfig.themeMode)
    try:
        setTheme(Theme.LIGHT if theme == "light" else Theme.DARK, save=False)
        page.setEvernightMode(theme == "evernight")
        page.render(sample_snapshot("completed"))
        QApplication.processEvents()
        card = page.greeting
        mascot = card.mascot
        button = card._buttons[0]
        center = button.mapTo(card, button.rect().center())
        clicks = Mock()
        page.mascotClicked.connect(clicks)
        card.actionTriggered.connect(clicks)

        def drag_to(point):
            start = mascot.imageRect().center()
            assert card.childAt(mascot.pos() + start) is mascot
            qtbot.mousePress(mascot, Qt.MouseButton.LeftButton, pos=start)
            qtbot.mouseMove(mascot, pos=point - mascot.pos())
            qtbot.mouseRelease(mascot, Qt.MouseButton.LeftButton, pos=point - mascot.pos())
            assert not mascot._timer.isActive() and mascot.animation.state() == mascot.animation.State.Stopped
            clicks.assert_not_called()
            return mascot.imageRect().translated(mascot.pos())

        art = drag_to(center)
        assert art.contains(center) and card.childAt(center) is mascot
        if theme == "evernight":
            # 伞下空白处有极淡的 WebP 像素，按插画比例取样，避免受按钮字体影响。
            gap = art.topLeft() + QPoint(round(art.width() * .86), round(art.height() * .68))
            assert card.childAt(gap) is not mascot
        # 再抓起人偶，把控件的空白边距移到同一点，按钮应能重新接收点击。
        art = drag_to(center + QPoint(art.width() // 2 + 6, 0))
        assert mascot.geometry().contains(center) and not art.contains(center)
        assert card.childAt(center) is button
        art = drag_to(QPoint(-100, -100))
        assert art.bottomLeft() == card.rect().bottomLeft()
        page.resize(780, 740)
        page.render(sample_snapshot("running"))
        QApplication.processEvents()
        assert mascot.pos() + mascot.imageRect().bottomLeft() == card.rect().bottomLeft()
        art = drag_to(card.rect().bottomRight() + QPoint(100, 100))
        assert art.bottomRight() == card.rect().bottomRight()
        assert card.childAt(art.center()) is mascot
    finally:
        setTheme(previous, save=False)


def test_drag_across_mixed_dpi_screens_follows_the_pointer_inside_the_card(page, monkeypatch):
    monkeypatch.setattr(greeting, "animations_enabled", lambda: False)
    page.render(sample_snapshot("completed"))
    QApplication.processEvents()
    mascot = page.greeting.mascot
    origin = mascot.pos()
    press = origin + mascot.imageRect().center()
    left, none = Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton

    def send(kind, point, screen_x, button, buttons):
        local = QPointF(point - mascot.pos())
        event = QMouseEvent(kind, local, QPointF(screen_x, 402), button, buttons, Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(mascot, event)

    # 窗口横跨不同缩放的显示器。鼠标在横幅内左移 80，全局坐标却跨过了 900 多个单位。
    target = press - QPoint(80, 0)
    send(QEvent.Type.MouseButtonPress, press, 19, left, left)
    send(QEvent.Type.MouseMove, target, -914, none, left)
    assert mascot.pos() == origin - QPoint(80, 0)
    send(QEvent.Type.MouseButtonRelease, target, -914, left, none)
    assert mascot.pos() == origin - QPoint(80, 0)


def test_mascot_lifts_swings_and_lands_without_clicking(page, qtbot, monkeypatch):
    monkeypatch.setattr(greeting, "animations_enabled", lambda: True)
    page.render(sample_snapshot("ready"))
    QApplication.processEvents()
    card = page.greeting
    mascot = card.mascot
    clicks = Mock()
    page.mascotClicked.connect(clicks)
    start = mascot.imageRect().center()
    target = card.rect().center()
    qtbot.mousePress(mascot, Qt.MouseButton.LeftButton, pos=start)
    assert mascot._timer.isActive()
    # 用固定帧间隔检查反向摇摆，避免机器繁忙时错过回摆峰值。
    monkeypatch.setattr(mascot._clock, "restart", lambda: 50)
    mascot._step()
    mascot._step()
    assert mascot._motion.y() > 0.5
    qtbot.mouseMove(mascot, pos=target - mascot.pos())
    mascot._step()
    assert mascot._motion.x() < -1
    assert (mascot.pos() + start - target).manhattanLength() <= 1
    target += QPoint(100, 0)
    qtbot.mouseMove(mascot, pos=target - mascot.pos())
    mascot._step()
    mascot._step()
    assert mascot._motion.x() > 1
    qtbot.mouseRelease(mascot, Qt.MouseButton.LeftButton, pos=target - mascot.pos())
    assert mascot._fall.state() == mascot._fall.State.Running
    assert mascot.animation.state() == mascot.animation.State.Stopped
    mascot._fall.setCurrentTime(mascot._fall.duration())
    assert mascot.animation.state() == mascot.animation.State.Running
    qtbot.waitUntil(lambda: not mascot._timer.isActive() and mascot.animation.state() == mascot.animation.State.Stopped)
    assert mascot._motion.isNull() and mascot._scale() == (1, 1)
    assert (mascot.pos() + start).x() == target.x()
    assert mascot.geometry().bottom() == card.rect().bottom()
    clicks.assert_not_called()

    qtbot.mousePress(mascot, Qt.MouseButton.LeftButton, pos=start)
    qtbot.mouseMove(mascot, pos=start - QPoint(0, 50))
    assert mascot.geometry().bottom() < card.rect().bottom()
    QApplication.sendEvent(mascot, QEvent(QEvent.Type.WindowDeactivate))
    qtbot.mouseRelease(mascot, Qt.MouseButton.LeftButton, pos=start)
    assert mascot.geometry().bottom() == card.rect().bottom()
    clicks.assert_not_called()
    qtbot.mouseClick(mascot, Qt.MouseButton.LeftButton, pos=start)
    clicks.assert_called_once_with()


def test_umbrella_falls_straight_to_the_floor_before_bouncing(page, qtbot):
    page.move(0, 48)  # 模拟主窗口的标题栏
    page.setEvernightMode(True)
    page.render(sample_snapshot("completed"))
    QApplication.processEvents()
    card = page.greeting
    mascot = card.mascot
    size = mascot.imageSize()
    floor = mascot.geometry().bottom()
    header = QRect(0, 0, page.width(), page.y())
    original = page.window().grab(header).toImage()
    target = QPoint(card.width() // 3, 12)
    qtbot.mousePress(mascot, Qt.MouseButton.LeftButton, pos=mascot.imageRect().center())
    qtbot.mouseMove(mascot, pos=target - mascot.pos())
    raised = mascot.geometry()
    assert raised.bottom() < floor and mascot.imageSize() == size
    assert mascot.mapTo(page.view, mascot.imageRect().topLeft()).y() < 0
    assert page.window().grab(header).toImage() != original
    qtbot.mouseRelease(mascot, Qt.MouseButton.LeftButton, pos=target - mascot.pos())
    fall = mascot._fall
    fall.pause()
    fall.setCurrentTime(fall.duration() // 2)
    assert raised.bottom() < mascot.geometry().bottom() < floor
    assert mascot.x() == raised.x() and mascot._squash == 0
    fall.resume()
    qtbot.waitUntil(lambda: not mascot._timer.isActive() and mascot.animation.state() == mascot.animation.State.Stopped)
    assert mascot.x() == raised.x() and mascot.imageSize() == size
    assert mascot.geometry().bottom() == floor == card.rect().bottom()
    assert page.window().grab(header).toImage() == original


@pytest.mark.parametrize("rise", [0, 36])
def test_mascot_shoes_stay_on_floor_from_first_bounce_frame(page, qtbot, monkeypatch, rise):
    monkeypatch.setattr(greeting, "animations_enabled", lambda: True)
    page.move(0, 48)
    page.setEvernightMode(True)
    page.render(sample_snapshot("completed"))
    QApplication.processEvents()
    card = page.greeting
    mascot = card.mascot
    monkeypatch.setattr(mascot._clock, "restart", lambda: 16)
    start = mascot.imageRect().center()
    target = mascot.pos() + start - QPoint(40, rise)
    qtbot.mousePress(mascot, Qt.MouseButton.LeftButton, pos=start)
    qtbot.mouseMove(mascot, pos=target - mascot.pos())
    for _ in range(4):
        mascot._step()
    assert abs(mascot._motion.x()) > 1
    qtbot.mouseRelease(mascot, Qt.MouseButton.LeftButton, pos=target - mascot.pos())
    if rise:
        fall = mascot._fall
        assert fall.state() == fall.State.Running
        for ms in range(16, fall.duration(), 16):
            mascot._step()
            fall.setCurrentTime(ms)
        fall.setCurrentTime(fall.duration())

    # 控件已经落地时，残余摆动仍可能把实际画出的鞋底抬高。
    assert mascot.geometry().bottom() == card.rect().bottom()
    assert mascot.animation.state() == mascot.animation.State.Running
    mascot.animation.pause()
    for ms in (0, greeting.PRESS_MS, 194, greeting.BOUNCE_MS):
        mascot.animation.setCurrentTime(ms)
        image = _render_mascot(card)
        assert sum(image.pixelColor(x, image.height() - 1).alpha() >= 128 for x in range(image.width())) >= 3


def test_scrolling_while_held_does_not_leave_artwork_on_the_title_bar(page, qtbot):
    page.resize(960, 430)
    page.move(0, 48)
    page.setEvernightMode(True)
    page.render(sample_snapshot("completed"))
    QApplication.processEvents()
    mascot = page.greeting.mascot
    header = QRect(0, 0, page.width(), page.y())
    original = page.window().grab(header).toImage()
    qtbot.mousePress(mascot, Qt.MouseButton.LeftButton, pos=mascot.imageRect().center())
    qtbot.mouseMove(mascot, pos=QPoint(300, 0) - mascot.pos())
    assert page.window().grab(header).toImage() != original
    page.verticalScrollBar().setValue(220)
    assert page.window().grab(header).toImage() == original
    qtbot.mouseRelease(mascot, Qt.MouseButton.LeftButton, pos=QPoint(300, 0) - mascot.pos())
    page.verticalScrollBar().setValue(0)
    assert mascot.geometry().bottom() == page.greeting.rect().bottom()


def test_regrabbing_interrupts_the_previous_bounce_and_fall(page, qtbot):
    page.move(0, 48)
    page.setEvernightMode(True)
    page.render(sample_snapshot("completed"))
    QApplication.processEvents()
    card = page.greeting
    mascot = card.mascot
    clicks = Mock()
    page.mascotClicked.connect(clicks)
    left = Qt.MouseButton.LeftButton
    qtbot.mouseClick(mascot, left)
    mascot.animation.pause()
    mascot.animation.setCurrentTime(greeting.PRESS_MS)
    assert mascot._squash == 1

    for target in (QPoint(190, 30), QPoint(410, 40)):
        qtbot.mousePress(mascot, left, pos=mascot.imageRect().center())
        assert mascot._fall.state() == mascot._fall.State.Stopped
        qtbot.mouseMove(mascot, pos=target - mascot.pos())
        qtbot.mouseRelease(mascot, left, pos=target - mascot.pos())
        assert mascot._fall.state() == mascot._fall.State.Running
        mascot._fall.setCurrentTime(mascot._fall.duration() // 2)
        assert mascot.geometry().bottom() < card.rect().bottom()
        assert mascot.animation.state() == mascot.animation.State.Stopped and mascot._squash == 0

    mascot._fall.setCurrentTime(mascot._fall.duration())
    assert mascot.geometry().bottom() == card.rect().bottom()
    assert mascot.animation.state() == mascot.animation.State.Running
    clicks.assert_called_once_with()


@pytest.mark.parametrize("night,scene", [(True, "completed"), (False, "running"), (True, "running")])
def test_mascot_keeps_room_to_swing_after_drag_and_pose_change(page, night, scene):
    page.move(0, 48)
    page.setEvernightMode(night)
    page.render(sample_snapshot(scene))
    QApplication.processEvents()
    card = page.greeting
    mascot = card.mascot
    size = mascot.imageSize()
    mascot.place(QPoint(card.width() // 2, 0))
    assert mascot.imageSize() == size
    assert mascot.pos().y() + mascot.imageRect().top() < 0
    mascot.setOverride(greeting.Mascot.DIZZY)
    mascot.setOverride(None)
    mascot.place(QPoint(0, card.height()))
    assert mascot.imageSize() == size
    for angle, lift, squash in ((0, 0, 1), (0, 0, -greeting.STRETCH), (-13, 1.35, 0), (13, 1.35, 0)):
        if lift:
            mascot.place(QPoint(0, 0))
        mascot._motion.setX(angle)
        mascot._motion.setY(lift)
        mascot._squash = squash
        # 在画布外多留一圈，直接检查伞尖、桌角和鞋底的实色像素有没有越界。
        image = QImage(mascot.width() + 64, mascot.height() + 64, QImage.Format.Format_RGBA8888)
        image.fill(Qt.GlobalColor.transparent)
        with QPainter(image) as painter:
            painter.translate(32, 32)
            mascot.paintArtwork(painter)
        alpha = np.frombuffer(image.bits(), np.uint8).reshape(image.height(), image.width(), 4)[:, :, 3]
        ys, xs = np.nonzero(alpha >= 128)
        assert 32 + max(0, -mascot.mapTo(page.window(), QPoint()).y()) <= ys.min() <= ys.max() < image.height() - 32
        assert 32 + max(0, -mascot.x()) <= xs.min() <= xs.max() < image.width() - 32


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


@pytest.mark.parametrize("lines", [1, 4, 11])
def test_umbrella_keeps_standing_height_and_bounces_from_its_shoes(page, monkeypatch, qtbot, lines):
    monkeypatch.setattr(greeting, "animations_enabled", lambda: True)
    page.setEvernightMode(True)
    snapshot = sample_snapshot("completed")
    description = "\n".join([snapshot.greeting.description] * lines)
    page.render(replace(snapshot, greeting=replace(snapshot.greeting, description=description)))
    QApplication.processEvents()
    card = page.greeting
    mascot = card.mascot
    art = mascot.imageRect()
    assert art.bottom() == mascot.rect().bottom()
    assert art.height() <= card.height()
    # 原图发顶到鞋底跨 417 行；说明换行后仍使用相同身高。
    assert art.height() * 417 / 507 == pytest.approx(232 / 1.5, abs=1)
    source = QImage(greeting.mascot_path(greeting.Mascot.WAVE, evernight=True, overview=True))
    assert art.width() / art.height() == pytest.approx(source.width() / source.height(), abs=0.015)
    assert card.themeButton.geometry().right() < mascot.geometry().left()

    margin = QRect(mascot.mapTo(page.view, QPoint()).x(), 0, mascot.width(), card.y())
    original = page.view.grab(margin).toImage()

    qtbot.mouseClick(mascot, Qt.MouseButton.LeftButton)
    mascot.animation.pause()
    for elapsed in (70, 194, 319, greeting.BOUNCE_MS):
        mascot.animation.setCurrentTime(elapsed)
        sx, sy = mascot._scale()
        assert round(art.width() * sx) <= mascot.width()
        overflow = (mascot._drawSize().height() * sy - card.height()) * mascot.devicePixelRatioF()
        # 伞尖在半透明边缘只越过不足一个物理像素时，取样取决于平台光栅化。
        if abs(overflow) >= 1 or elapsed == greeting.BOUNCE_MS:
            assert (page.view.grab(margin).toImage() != original) == (overflow >= 1)
        if elapsed == 194:
            assert sy == pytest.approx(1.082, abs=0.001)
    assert mascot._scale() == (1, 1)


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
