from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import Mock

import pytest

from PySide6.QtCore import QObject, Signal
from ruamel.yaml import YAML

from app.common.signal_bus import signalBus
from app.overview_model import OverviewModel
from app.navigation import navigate
from module.navigation import parse_link
from module.overview.samples import _Config
from utils import runs


class Page(QObject):
    taskStarted = Signal()
    taskFinished = Signal(int)
    pauseStateChanged = Signal()


def test_signals_actions_and_late_created_runs(qtbot, monkeypatch, tmp_path):
    import json
    from PySide6.QtTest import QSignalSpy
    cfg = _Config(**YAML(typ="safe").load(Path("assets/config/config.example.yaml")))
    cfg.config_path = str(tmp_path / "config.yaml")
    Path(cfg.config_path).write_text("enabled", encoding="utf-8")
    cfg._load_config = Mock()
    window = QObject()
    page = window.runController = Page(window)
    page.isTaskRunning, page.stop, page.toggle_pause = Mock(return_value=False), Mock(), Mock()
    page._pause_supported, page._pause_state, page._task_name_is_msgid = True, "running", True
    page._task_display_name, page.current_task, page.process = "完整运行", "main", None
    window.startFullTask = Mock()
    directory = tmp_path / "logs/runs"
    monkeypatch.setattr(runs, "runs_dir", lambda: str(directory))
    now = datetime(2026, 11, 23, 13)
    model = OverviewModel(window, config=cfg, clock=lambda: now)
    spy = QSignalSpy(model.changed)
    with qtbot.waitSignal(model.changed):
        model._minute.timeout.emit()
    with qtbot.waitSignal(model.changed):
        page.isTaskRunning.return_value = True
        page.taskStarted.emit()
    assert model.snapshot.greeting.state == "running"
    with qtbot.waitSignal(model.changed):
        page._pause_state = "paused"
        page.pauseStateChanged.emit()
    assert model.snapshot.greeting.buttons[1].text == "继续任务"
    assert model.stop() and model.toggle_pause()
    page.stop.assert_called_once()
    page.toggle_pause.assert_called_once()
    with qtbot.waitSignal(model.changed):
        page.isTaskRunning.return_value = False
        page.taskFinished.emit(0)
    with qtbot.waitSignal(model.changed, timeout=3000):
        Path(cfg.config_path).write_text("changed and saved", encoding="utf-8")
    cfg._load_config.assert_called()
    with qtbot.waitSignal(model.changed, timeout=3000):
        directory.mkdir(parents=True)
        data = {"task":"daily", "started_at": now.isoformat(), "status":"success", "invoker":"gui"}
        (directory / "20261123-130000-abcd.json").write_text(json.dumps(data), encoding="utf-8")
    assert model.snapshot.last_run.task == "daily" and spy.count() >= 6
    with qtbot.waitSignal(signalBus.startTaskSignal) as signal:
        assert model.start_task("power")
    assert signal.args == ["power"] and not model.start_task("unknown")
    model.start_full()
    window.startFullTask.assert_called_once()
    window.toolsInterface = Mock()
    assert model.launch_shortcut("autoplot") and model.launch_shortcut("screenshot")
    window.toolsInterface.toggleAutoPlot.assert_called_once()
    window.toolsInterface.gameScreenshotCard.clicked.emit.assert_called_once()
    assert not model.launch_shortcut("unregistered")
    window.runHistory = Mock()
    window.runHistory.entry.return_value = model.snapshot.last_run
    assert model.retry_run(model.snapshot.last_run.id)
    window.runHistory.retry.assert_called_once_with(model.snapshot.last_run)
    window.runHistory.entry.return_value = None
    assert not model.retry_run("deleted")
    window.runHistory.retry.assert_called_once()


def test_run_navigation(qtbot, monkeypatch, tmp_path):
    from PySide6.QtWidgets import QWidget
    from qfluentwidgets import InfoBarIcon
    from app.components.notice_bar import InfoBar
    monkeypatch.setattr(runs, "runs_dir", lambda: str(tmp_path))
    window = QWidget()
    qtbot.addWidget(window)
    window.logInterface = Mock()
    window.switchTo = Mock()
    monkeypatch.setattr("app.navigation.highlight", Mock())
    assert navigate(window, "run:current")
    window.switchTo.assert_called_once_with(window.logInterface)
    assert navigate(window, "run:schedule")
    window.logInterface.showSchedule.assert_called_once()
    for link in ("run:../test", "run:current#file", "run:fake.json"):
        assert parse_link(link) is None
    run_id = "20261123-130000-abcd"
    window.logInterface.showRun.return_value = False
    assert not navigate(window, "run:" + run_id)
    bar, = window.findChildren(InfoBar)
    assert bar.icon == InfoBarIcon.ERROR and bar.duration == 3500
    window.logInterface.showRun.return_value = True
    assert navigate(window, "run:" + run_id)
    window.logInterface.showRun.assert_called_with(run_id)
    assert window.findChildren(InfoBar) == [bar]


@pytest.mark.parametrize("activation", ["mouse", "keyboard"])
@pytest.mark.parametrize("scroll_position", [0, 48])
@pytest.mark.parametrize("width", [760, 1060])
@pytest.mark.parametrize("status,banner,steps", [
    ("success", "completed", [("power", "success")]),
    ("failed", "failed", [("power", "failed")]),
    ("partial", "failed", [("activity", "success"), ("power", "failed")]),
    ("blocked", "failed", []),
    ("aborted", "failed", [("power", "running")]),
    ("stopped", "stopped", [("power", "interrupted")]),
    ("interrupted", "stopped", [("power", "interrupted")]),
], ids=["success", "failed", "partial", "blocked", "aborted", "stopped", "interrupted"])
def test_round_trip_between_result_and_home_until_a_new_result(
        qtbot, monkeypatch, tmp_path, status, banner, steps, width, scroll_position, activation):
    import json
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication, QVBoxLayout, QWidget
    from app.overview_interface import OverviewInterface

    cfg = _Config(**YAML(typ="safe").load(Path("assets/config/config.example.yaml")))
    for key in vars(cfg):
        if key.endswith("_enable"):
            setattr(cfg, key, False)
    cfg.power_enable = True
    cfg.config_path = cfg.game_path = str(tmp_path / "config.yaml")
    Path(cfg.config_path).touch()
    monkeypatch.setattr(runs, "runs_dir", lambda: str(tmp_path))
    now = datetime(2026, 11, 23, 13)
    # 运行记录将部分失败保存为 failed，由成功与失败的步骤共同决定界面上的结果。
    record = dict(task="main", started_at=now.isoformat(), ended_at=now.isoformat(),
                  status="failed" if status == "partial" else status,
                  steps=[{"id": step, "status": outcome} for step, outcome in steps])
    (tmp_path / "20261123-130000-aaaa.json").write_text(json.dumps(record), encoding="utf-8")
    window = QWidget()
    qtbot.addWidget(window)
    window.startFullTask = Mock()
    window.runController = Page(window)
    window.runController.isTaskRunning = lambda: False
    model = OverviewModel(window, config=cfg, clock=lambda: now)
    page = OverviewInterface(window)
    page.attachModel(model)
    layout = QVBoxLayout(window)
    layout.addWidget(page)
    window.resize(width, 600)
    window.show()
    # 测试窗口默认不上屏，显式设为 Qt 的活动窗口，才能验证按钮间的焦点交接。
    QApplication.setActiveWindow(window)
    QApplication.processEvents()
    bar = page.verticalScrollBar()
    assert bar.maximum() > scroll_position
    bar.setValue(scroll_position)
    scroll_changes = []
    bar.valueChanged.connect(scroll_changes.append)

    def click(text):
        button = next(b for b in page.greeting._buttons if b.text() == text)
        index = page.greeting._buttons.index(button)
        button.setFocus(Qt.FocusReason.TabFocusReason if activation == "keyboard" else Qt.FocusReason.MouseFocusReason)
        QApplication.processEvents()
        assert button.hasFocus()
        assert bar.value() == scroll_position
        scroll_changes.clear()
        if activation == "keyboard":
            qtbot.keyClick(button, Qt.Key.Key_Space)
        else:
            qtbot.mouseClick(button, Qt.MouseButton.LeftButton)
        QApplication.processEvents()
        assert bar.value() == scroll_position and not scroll_changes
        assert page.greeting._buttons[index].hasFocus()

    result = model.snapshot.greeting
    assert result.state == banner
    expected = {"success": ("success", "check"), "partial": ("warning", "triangle"),
                "blocked": ("warning", "triangle"), "failed": ("error", "alert"), "aborted": ("error", "alert"),
                "stopped": ("neutral", "info"), "interrupted": ("neutral", "info")}[status]
    for pill in (page.greeting.pill, page.lastRunCard.resultPill):
        assert (pill._kind, pill._mark) == expected
    if status == "partial":
        assert page.greeting.pill.text() == page.lastRunCard.resultPill.text() == "部分完成"
        icon = page.lastRunCard._steps[-1].glyph
        assert (icon.tone, icon.mark) == ("error", "alert")
    click("返回首页")
    assert page.greeting.pill._mark is None
    model._minute.timeout.emit()
    assert model.snapshot.greeting.state == "ready" and model.snapshot.last_run.status == status
    click("返回运行结果")
    model._minute.timeout.emit()
    assert model.snapshot.greeting == result
    window.startFullTask.assert_not_called()
    click("返回首页")
    click("开始完整运行")
    window.startFullTask.assert_called_once()

    record.update(ended_at="2026-11-23T13:01:00", status="failed")
    (tmp_path / "20261123-130100-bbbb.json").write_text(json.dumps(record), encoding="utf-8")
    assert model.refresh().greeting.state == "failed"
    click("返回首页")
    click("返回运行结果")
    assert next(b.target for b in model.snapshot.greeting.buttons if b.id == "return_home") == "20261123-130100-bbbb"
    click("返回首页")
    now += timedelta(days=1)
    assert [b.id for b in model.refresh().greeting.buttons] == ["start_full", "choose_task"]


def test_appearance_controls_offscreen(qtbot, monkeypatch, tmp_path):
    from app.setting_interface import SettingInterface
    from app.content.settings.appearance import cfg, QFileDialog
    from module.overview.cards import background_path
    example = YAML(typ="safe").load(Path("assets/config/config.example.yaml"))
    monkeypatch.setattr(cfg, "config", example)
    monkeypatch.setattr(cfg, "config_path", str(tmp_path / "config.yaml"))
    cfg.set_values({"banner_path": "./assets/app/images/bg37.jpg", "overview_show_mascot": True})
    page = SettingInterface()
    qtbot.addWidget(page)
    assert background_path(cfg) == ""
    chosen = str(tmp_path / "背景.png")
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_: (chosen, "Images"))
    page.pages["appearance"].host.overviewBackgroundCard.leftClicked.emit()
    assert cfg.banner_path == background_path(cfg) == chosen
    page.pages["appearance"].host.overviewBackgroundCard.rightClicked.emit()
    assert cfg.banner_path == ""
    page.pages["appearance"].host.overviewMascotCard.switchButton.setChecked(False)
    assert cfg.overview_show_mascot is False


def test_task_icons_resolve_and_extra_actions_use_original_targets(qapp, monkeypatch, tmp_path):
    from qfluentwidgets import FluentIcon
    from PySide6.QtGui import QDesktopServices
    from app.common.icon import UiIcon
    from app.common.home_actions import run_home_extra
    from module.overview.plan import STEPS
    from module.overview.shortcuts import ICONS
    from utils import external_config
    enums = {"UiIcon": UiIcon, "FIF": FluentIcon}
    for name in set(ICONS) | {step.icon for step in STEPS.values()}:
        family, member = name.split(".")
        assert member in enums[family].__members__
    cfg = _Config(fight_path=str(tmp_path))
    reset, open_url = Mock(return_value=[]), Mock(return_value=True)
    monkeypatch.setattr(external_config, "reset", reset)
    monkeypatch.setattr(QDesktopServices, "openUrl", open_url)
    assert run_home_extra(None, cfg, "_reset_fight_config")
    reset.assert_called_once_with("fight", str(tmp_path))
    assert run_home_extra(None, cfg, "_open_fight_dir")
    assert Path(open_url.call_args.args[0].toLocalFile()) == tmp_path
    assert run_home_extra(None, cfg, "_open_fight_homepage")
    assert open_url.call_args.args[0].host() == "github.com"
