"""专项任务页：侧栏入口、按状态分组、运行入口、已领完、庸众集的显隐和按设置定位。"""
from datetime import datetime
from unittest.mock import Mock

import pytest
from PySide6.QtWidgets import QApplication

from module.config import cfg
from module.localization import tr
from tests.test_app.test_language_switch import window, switch_language


@pytest.fixture
def editable(window, monkeypatch):
    for method in ("set_value", "set_values"):
        monkeypatch.setattr(cfg, method, getattr(type(cfg), method).__get__(cfg))
    return window


@pytest.fixture
def clock(monkeypatch):
    """把服务器时间定在欢闹厨房结束前一天，活动结没结束不随跑测试的日期变化。"""
    from module import special_catalog
    moment = {"at": datetime(2026, 12, 22, 12, 0, tzinfo=special_catalog.SERVER_TIME)}
    monkeypatch.setattr(special_catalog, "now", lambda: moment["at"])
    return moment


def test_sidebar_entry_sits_under_tasks_and_builds_on_demand(window, clock):
    navigation = window.navigationInterface
    layout = navigation.panel.topLayout
    assert layout.indexOf(navigation.widget("specialInterface")) == layout.indexOf(navigation.widget("taskInterface")) + 1
    assert "specialInterface" not in window._pages
    window.stackedWidget.setAnimationEnabled(False)
    assert window.navigate("page:special")
    page = window.specialInterface
    assert window.stackedWidget.currentWidget() is page
    # 限时活动排在最前面，打开时选中第一项，其余页面点开时再建。
    assert page.currentTask() == "dreamland"
    assert list(page.pages.built()) == ["dreamland"]
    assert page.listPanel.activeHeader.countLabel.text() == "3 项"
    # 二相乐园游梦记专属「跳过剧情」开关默认关闭，并带剧情推荐说明。
    skip_card = page.pages["dreamland"].host.dreamlandSkipStoryCard
    assert not skip_card.switchButton.isChecked()
    assert "不建议跳过" in skip_card.contentLabel.text()


def test_run_button_and_menu_start_each_action(window, monkeypatch):
    page = window.specialInterface
    launched = []
    monkeypatch.setattr(page.model, "can_run", lambda *_args, **_kwargs: True)
    monkeypatch.setattr(window.homeInterface.model, "launch_shortcut", lambda action: launched.append(action) or True)
    header = page.pages["unknowable"].header
    header.refresh()
    assert header.runButton.isEnabled()
    header._run(None)
    header.menuActions["unknowabletemp"].trigger()
    assert launched == ["unknowable", "unknowabletemp"]


def test_unsupported_backend_explains_why_it_cannot_run(window, monkeypatch):
    monkeypatch.setitem(cfg.config, "control_backend", "adb")
    page = window.specialInterface
    page.refresh()
    detail = page.pages["unknowable"]
    assert page.model.state("unknowable").kind == "unsupported"
    assert not detail.header.runButton.isEnabled()
    assert all(check.text != tr("运行方式") for check in page.model.checks("unknowable"))
    assert detail.strip.kind() == "warning" and detail.strip.actionButton.text() == "去设置运行方式"
    assert page.listPanel.rows["unknowable"].statusLabel.fullText() == "当前运行方式不支持"


def test_cloud_pc_backend_can_run_unknowable(window, monkeypatch):
    monkeypatch.setitem(cfg.config, "control_backend", "cloud")
    monkeypatch.setitem(cfg.config, "ui_profile", "pc_1080")
    page = window.specialInterface
    page.refresh()
    assert page.model.state("unknowable").kind != "unsupported"
    assert page.pages["unknowable"].header.runButton.isEnabled()


def test_kitchen_shows_its_deadline_and_has_no_settings(window, clock, monkeypatch):
    monkeypatch.setitem(cfg.config, "control_backend", "cloud")
    monkeypatch.setitem(cfg.config, "ui_profile", "pc_1080")
    page = window.specialInterface
    page.refresh()
    detail = page.pages["kitchen"]
    assert detail.views == {} and detail.note is None
    assert detail.header.typePill.text() == "限时 · 12-23 03:59 截止"
    assert detail.header.runButton.isEnabled() and detail.header.menuActions == {}
    assert [check.state for check in page.model.checks("kitchen")] == ["ok", "note", "note"]
    assert detail.strip.kind() == "info" and detail.strip.actionButton.isHidden()
    row = page.listPanel.rows["kitchen"]
    assert not row.tag.isHidden() and row.statusLabel.fullText() == "还剩 1 天 · 还没运行过"


def test_header_follows_the_page_width_and_never_overflows(window, clock):
    window.stackedWidget.setAnimationEnabled(False)
    window.resize(1100, 760)
    assert window.navigate("special:kitchen")
    QApplication.processEvents()
    page = window.specialInterface.pages["kitchen"]
    header = page.header
    # 按视口宽度排版：放不下就把按钮挪到说明下面，页面不比视口宽，右边不会被裁掉。
    room = page.viewport().width() - 12
    assert header._narrow == (room < header._wideWidth())
    assert page.view.width() <= page.viewport().width()
    # 变回宽版要多留一点，免得在界线附近来回切换。
    wide = header._wideWidth()
    for width, narrow in ((wide - 1, True), (wide, True), (wide + header.WIDE_MARGIN, False), (wide, False),
                          (wide - 1, True)):
        header.fitWidth(width)
        assert header._narrow == narrow, width


def test_long_titles_give_way_in_narrow_pages(window, clock):
    """英文标题长：页头先把胶囊挪到标题下面一行；列表里的名称、页面副标题放不下时省略，全文在提示里。"""
    window.stackedWidget.setAnimationEnabled(False)
    assert window.navigate("special:unknowable")
    page = window.specialInterface
    assert page.listPanel.rows["unknowable"].nameLabel.property("m7aElide")
    assert page.subtitleLabel.property("m7aElide")
    header = page.pages["unknowable"].header
    row = header.titleLabel.sizeHint().width() + 10 + header.pills.sizeHint().width()
    header.fitWidth(row + 108 - 1)
    assert header._narrow and header._pillsBelow and header.textColumn.indexOf(header.pills) == 1
    header.fitWidth(row + 108)
    assert header._narrow and not header._pillsBelow and header.titleRow.indexOf(header.pills) == 1
    header.fitWidth(10000)
    assert not header._narrow and not header._pillsBelow


def test_marking_done_moves_the_task_and_can_be_undone(editable, clock):
    from app.special_interface import SpecialInterface
    page = editable.specialInterface
    header = page.pages["unknowable"].header
    header.markButton.click()
    assert cfg.get_value("unknowable_done_at") > 0
    page.refresh()
    panel = page.listPanel
    assert panel._active == ("dreamland", "kitchen") and panel._finished == ("unknowable",)
    assert panel.rows["unknowable"].statusLabel.fullText().startswith("已领完 · ")
    assert header.markButton.text() == "恢复到进行中"
    # 过了欢闹厨房的结束时间，它也收到下面；过了二相乐园游梦记的结束时间，全部收起。
    from module.special_catalog import SERVER_TIME
    clock["at"] = datetime(2026, 12, 23, 4, 0, tzinfo=SERVER_TIME)
    page.refresh()
    assert panel._active == ("dreamland",) and panel._finished == ("kitchen", "unknowable")
    assert panel.rows["kitchen"].statusLabel.fullText() == "已结束"
    clock["at"] = datetime(2027, 2, 1, 4, 0, tzinfo=SERVER_TIME)
    page.refresh()
    assert panel._finished == ("dreamland", "kitchen", "unknowable") and panel.activeHeader.isHidden()
    assert panel.rows["dreamland"].statusLabel.fullText() == "已结束"
    # 新建页面时没有进行中的任务，右侧是抱礼盒的空状态。
    fresh = SpecialInterface(editable)
    assert fresh.stack.currentWidget() is fresh.empty and fresh.currentTask() is None
    fresh.deleteLater()
    header.markButton.click()
    page.refresh()
    assert not cfg.get_value("unknowable_done_at")
    assert panel._active == ("unknowable",) and header.markButton.text() == "标为已领完"


def test_collection_hides_fractal_settings_and_explains_why(editable):
    page = editable.specialInterface
    detail = page.pages["unknowable"]
    assert not detail.views["fractal"].isHidden() and detail.note.isHidden()
    cfg.set_value("unknowable_mode", "庸众集")
    QApplication.processEvents()
    assert detail.views["fractal"].isHidden() and not detail.note.isHidden()
    assert not editable.navigate("special:unknowable#unknowable_difficulty")
    # 造物调试台两种玩法共用，选了庸众集也留在页面上，覆写次数照样能定位。
    assert not detail.host.unknowableWorkbenchCard.isHidden()
    assert editable.navigate("special:unknowable#unknowable_rewrite_limit")
    assert detail.host.unknowableWorkbenchCard.isExpand
    cfg.set_value("unknowable_mode", "分形档案")
    QApplication.processEvents()
    assert not detail.views["fractal"].isHidden() and detail.note.isHidden()


def test_locate_opens_nested_and_collapsed_settings(window):
    window.stackedWidget.setAnimationEnabled(False)
    page = window.specialInterface
    detail = page.pages["unknowable"]
    assert not detail.views["recovery"].isExpanded()
    assert window.navigate("special:unknowable#unknowable_time_limit")
    assert detail.views["recovery"].isExpanded()
    assert window.navigate("setting:unknowable_rewrite_limit")
    assert detail.host.unknowableWorkbenchCard.isExpand


def test_time_limit_defaults_to_four_hours_and_stores_zero_as_unlimited(editable):
    from app.content.settings_state import refresh_card
    from module.settings_registry import find_setting
    host = editable.specialInterface.pages["unknowable"].host
    card = host.unknowableTimeLimitCard
    assert card.spinBox.specialValueText() == "" and card.spinBox.value() == 240
    assert (card.spinBox.minimum(), card.spinBox.maximum()) == (0, 1440)
    card.spinBox.setValue(90)
    assert cfg.get_value("unknowable_time_limit") == 90
    card.spinBox.setValue(0)
    assert cfg.get_value("unknowable_time_limit") == 0
    cfg.config["unknowable_time_limit"] = None
    refresh_card(find_setting("unknowable_time_limit"), host)
    assert card.spinBox.value() == 240 and cfg.get_value("unknowable_time_limit") is None
    cfg.config["unknowable_time_limit"] = 45
    refresh_card(find_setting("unknowable_time_limit"), host)
    assert card.spinBox.value() == 45 and cfg.get_value("unknowable_time_limit") == 45


def test_last_run_reads_the_latest_record_of_its_actions(window, monkeypatch):
    records = {
        "20261130-100000-aaaa": {"task": "unknowable", "status": "success",
                                 "started_at": "2026-11-30T10:00:00+08:00", "unknowable_completed": 2,
                                 "unknowable_difficulty": 4},
        "20261201-213000-abcd": {"task": "unknowabletemp", "status": "failed", "reason": "unknowable_timeout",
                                 "started_at": "2026-12-01T21:30:00+08:00",
                                 "unknowable_collection_done": ["伟大谎言", "记住他们"]},
        "20261202-080000-ffff": {"task": "daily", "status": "success", "started_at": "2026-12-02T08:00:00+08:00"},
    }
    monkeypatch.setattr(window.runHistory, "records", lambda: records.items())
    model = window.specialInterface.model
    last = model.last_run("unknowable")
    assert last.run_id == "20261201-213000-abcd" and last.progress == "庸众集 2/6"
    assert last.text.endswith("庸众集 2/6 · 到了单局时限，对局已保留")
    monkeypatch.setattr(model, "supported", lambda _task_id: True)
    state = model.state("unknowable")
    assert (state.kind, state.text, state.tone, state.mark) == ("stopped", "上次已停止", "warning", "triangle")
    records["20261201-213000-abcd"].update(status="stopped", reason=None)
    state = model.state("unknowable")
    assert (state.tone, state.mark) == ("neutral", "info")
    del records["20261201-213000-abcd"]
    last = model.last_run("unknowable")
    assert last.text.endswith("通关 2 次 · 难题 4") and model.state("unknowable").kind == "success"
    records["20261203-090000-tomb"] = {
        "task": "unknowable", "status": "failed", "reason": "unknowable_tomb_locked",
        "started_at": "2026-12-03T09:00:00+08:00",
    }
    last = model.last_run("unknowable")
    assert last.text.endswith("要先在游戏里解锁「谁人的陵寝」")
    assert (model.state("unknowable").kind, model.state("unknowable").tone) == ("stopped", "warning")


def test_language_switch_rebuilds_the_page_in_place(window, clock, qtbot):
    window.stackedWidget.setAnimationEnabled(False)
    window.openPage("specialInterface")
    assert window.specialInterface.showTask("unknowable")
    switch_language(qtbot, window, "en_US")
    page = window.specialInterface
    assert page.currentTask() == "unknowable"
    assert page.titleLabel.text() == tr("专项任务")
    assert window.navigationInterface.widget("specialInterface").text() == tr("专项任务")
    switch_language(qtbot, window, "zh_CN")
    assert window.specialInterface.titleLabel.text() == "专项任务"
