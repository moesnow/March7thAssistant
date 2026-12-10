import csv
from pathlib import Path

import pytest
from PySide6.QtWidgets import QWidget
from qfluentwidgets import InfoBarIcon, InfoBarPosition

from app.common.notice import NoticeEvent, NoticeLevel
from app.components.notice_bar import show_notice


CASES = Path(__file__).resolve().parents[2] / "Android/app/src/test/resources/ui-notice-cases.tsv"
with CASES.open(encoding="utf-8", newline="") as stream:
    cases = list(csv.DictReader(stream, delimiter="\t"))


@pytest.mark.parametrize("case", cases, ids=[row["event"] for row in cases])
def test_shared_notice_case(case):
    assert NoticeEvent[case["event"]].level is NoticeLevel[case["level"]], case["scenario"]


def test_shared_cases_cover_all_events():
    assert {row["event"] for row in cases} == {event.name for event in NoticeEvent}


@pytest.mark.parametrize(("level", "icon"), [
    (NoticeLevel.INFO, InfoBarIcon.INFORMATION),
    (NoticeLevel.SUCCESS, InfoBarIcon.SUCCESS),
    (NoticeLevel.WARNING, InfoBarIcon.WARNING),
    (NoticeLevel.ERROR, InfoBarIcon.ERROR),
])
def test_show_notice_selects_fluent_style(qtbot, level, icon):
    parent = QWidget()
    qtbot.addWidget(parent)
    bar = show_notice(level, "相同的正文", parent=parent, title="标题",
                      duration=-1, position=InfoBarPosition.NONE)
    assert bar.icon == icon
    assert bar.titleLabel.text() == "标题"
    assert bar.contentLabel.text() == "相同的正文"
    assert bar.duration == -1
