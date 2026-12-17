import csv
from pathlib import Path
from unittest.mock import Mock

import pytest
from PySide6.QtWidgets import QPushButton, QWidget
from qfluentwidgets import InfoBarIcon, InfoBarPosition

from app.common.notice import NoticeEvent, NoticeLevel
from app.common.run_result import LEVEL_BADGES, RUN_BADGES
from app.components.notice_bar import show_notice
from module.overview.history import read_record
from module.overview.run_data import RunView, history_entry, run_steps


CASES = Path(__file__).resolve().parents[2] / "Android/app/src/test/resources/ui-notice-cases.tsv"
with CASES.open(encoding="utf-8", newline="") as stream:
    cases = list(csv.DictReader(stream, delimiter="\t"))


@pytest.mark.parametrize("case", cases, ids=[row["event"] for row in cases])
def test_shared_notice_case(case):
    assert NoticeEvent[case["event"]].level is NoticeLevel[case["level"]], case["scenario"]


def test_shared_cases_cover_all_events_and_levels():
    assert {row["event"] for row in cases} == {event.name for event in NoticeEvent}
    assert {row["level"] for row in cases} == {level.name for level in NoticeLevel}


with CASES.with_name("ui-run-result-cases.tsv").open(encoding="utf-8", newline="") as stream:
    run_cases = list(csv.DictReader(stream, delimiter="\t"))


@pytest.mark.parametrize("case", run_cases, ids=[row["scenario"] for row in run_cases])
def test_shared_run_results(case):
    status = case["desktop"]
    states = {"DONE": "success", "FAILED": "failed", "DISABLED": "skipped", "RUNNING": "interrupted"}
    steps = [] if case["steps"] == "-" else case["steps"].split(",")
    plan = ("power", "reward", "daily")[:len(steps)]
    record = dict(task="routine", started_at="2026-12-01T10:00:00", status=status, plan=plan,
                  steps=[dict(id=key, status=states[state]) for key, state in zip(plan, steps, strict=True)
                         if state != "PENDING"])
    if case["finished"] != "-":
        record["steps_finished"] = case["finished"] == "yes"
    if status == "timeout":
        record.update(status="stopped", stop_reason="timeout")
    elif status == "forced_stop":
        record.update(status="stopped", reason="forced_stop")
    elif status == "aborted":
        record.update(status="running", pid=-1)
    overview = read_record("run", record)
    history = history_entry("run", record, {})
    assert overview.status == history.status
    badge = RUN_BADGES[history.status]
    assert badge == LEVEL_BADGES[NoticeLevel[case["level"]]]
    assert badge[1] == case["icon"]
    icons = [] if case["step_icons"] == "-" else case["step_icons"].split(",")
    tones = {"check": "success", "alert": "error", "info": "neutral", "dash": "neutral"}
    assert [(s.id, RUN_BADGES[s.status]) for s in history.steps] == [
        (key, (tones[icon], icon)) for key, icon in zip(plan, icons, strict=True)
    ]
    # 总览只列实际执行记录，历史还会补上计划中未开始的步骤。
    assert [(s.id, RUN_BADGES[s.status][1]) for s in overview.steps] == [
        (key, icon) for key, state, icon in zip(plan, steps, icons, strict=True) if state != "PENDING"
    ]


def test_history_shows_the_only_step_when_it_identifies_the_retry_target(qtbot, monkeypatch):
    from app.run.history import HistoryPage

    record = dict(task="routine", page_task="reward", started_at="2026-12-01T10:00:00", status="running", pid=-1,
                  steps=[dict(id="redemption", status="running")])
    entry = history_entry("run", record, {})
    model = Mock()
    model.accounts.return_value = model.days.return_value = model.log.return_value = ()
    model.entry.return_value = entry
    model.retry_text.return_value = "重试这一项"
    page = HistoryPage(model)
    qtbot.addWidget(page)
    monkeypatch.setattr(page, "_reports", lambda: Mock(sent_code=lambda _: None))
    page.show()
    page.show_(entry.id)
    assert entry.retry_step == "redemption" and page.card.titleLabel.fullText() == "领取奖励"
    assert page.card.stepper.isVisible()
    assert page.card.stepper.accessibleName() == "兑换码 异常结束"


def test_current_run_shows_distinct_step_without_repeating_the_title(qtbot):
    from app.run.cards import CurrentRunCard

    card = CurrentRunCard()
    qtbot.addWidget(card)
    card.show()
    record = {"page_task": "reward"}
    card.setRunning(RunView("running", "领取奖励", steps=run_steps(record, "routine", "running")))
    assert not card.stepper.isVisible()
    record["current_step"] = "redemption"
    card.setRunning(RunView("running", "领取奖励", steps=run_steps(record, "routine", "running")))
    assert card.stepper.isVisible()
    assert card.stepper.accessibleName() == "兑换码 进行中"
    card.setRunning(RunView("running", "清体力", steps=run_steps({}, "power", "running")))
    assert not card.stepper.isVisible()


@pytest.mark.parametrize(("level", "icon"), [
    (NoticeLevel.INFO, InfoBarIcon.INFORMATION),
    (NoticeLevel.SUCCESS, InfoBarIcon.SUCCESS),
    (NoticeLevel.WARNING, InfoBarIcon.WARNING),
    (NoticeLevel.ERROR, InfoBarIcon.ERROR),
])
def test_notice_styles_and_actions(qtbot, level, icon):
    parent = QWidget()
    qtbot.addWidget(parent)
    bar = show_notice(level, "相同的正文", parent=parent, title="标题",
                      duration=-1, position=InfoBarPosition.NONE)
    assert bar.icon == icon
    assert bar.titleLabel.text() == "标题"
    assert bar.contentLabel.text() == "相同的正文"
    assert bar.duration == -1
    assert bar.position == InfoBarPosition.NONE
    action = QPushButton("操作")
    bar.addWidget(action)
    assert bar.widgetLayout.indexOf(action) >= 0
    with qtbot.waitSignal(bar.closedSignal):
        bar.closeButton.click()


def test_warning_bar_draws_triangle_and_keeps_fluent_controls(qtbot, monkeypatch):
    from app.pages import style

    parent = QWidget()
    qtbot.addWidget(parent)
    marks = []
    draw = style.glyph

    def record(painter, kind, rect, color):
        marks.append((kind, color.name()))
        draw(painter, kind, rect, color)

    monkeypatch.setattr(style, "glyph", record)
    bar = show_notice(NoticeLevel.WARNING, "message", parent=parent, duration=-1, position=InfoBarPosition.NONE)
    try:
        bar.iconWidget.grab()
        assert marks[-1] == ("triangle", style.status_line("warning").name())
        assert bar.icon == InfoBarIcon.WARNING and bar.isClosable and bar.duration == -1
    finally:
        bar.close()
