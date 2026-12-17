"""差分宇宙选卡优先级、布局和推荐标记识别。"""

import cv2
import numpy as np
import pytest

from tasks.weekly import divergent_cards as cards


def test_order_and_configurable_fallbacks():
    options = [
        cards.Card(490, "蓝", recommendation=1),
        cards.Card(960, "金", new=True),
        cards.Card(1430, "紫", expanded=True, recommendation=2),
    ]
    assert cards.choose_card(options)[0].x == 960
    assert cards.choose_card(options, prefer_new=False)[1] == "已展开"
    options[1] = cards.Card(960, "金")
    assert cards.choose_card(options, prefer_expanded=False)[0].x == 1430
    options[2] = cards.Card(1430, "紫")
    assert cards.choose_card(options)[0].x == 490
    assert cards.choose_card(options, prefer_recommended=False)[0].x == 960
    options[0] = cards.Card(490, "金")
    assert cards.choose_card(options)[0].x == 490
    assert cards.choose_card(options, prefer_quality=False)[0].x == 960
    options[0] = cards.Card(490)
    assert cards.choose_card(options)[0].x == 960


@pytest.mark.parametrize("kind, centers, colors, expected", [
    ("blessing", [484, 960, 1436], "白白蓝", 1436),
    ("blessing", [484, 960, 1436], "蓝蓝金", 1436),
    ("relic", [484, 960, 1436], "白蓝白", 960),
    ("relic", [960], "金", 960),
    ("wish", [472, 960, 1448], "蓝金紫", 960),
    ("equation", [490, 960, 1430], "紫紫紫", 490),
    ("equation", [490, 960, 1430], "蓝紫金", 1430),
    ("blessing", [722, 1198], "白金", 1198),
    ("relic", [722, 1198], "蓝蓝", 722),
    ("wish", [716, 1204], "蓝紫", 1204),
])
def test_color_bands_and_layout(monkeypatch, kind, centers, colors, expected):
    monkeypatch.setattr(cards, "read_line", lambda _: "")
    hsv = np.zeros((1080, 1920, 3), np.uint8)
    palette = {"白": (120, 10, 151), "蓝": (110, 143, 231), "紫": (128, 143, 253), "金": (17, 116, 218)}
    y = {"wish": 315, "relic": 824}.get(kind, 535)
    for x, color in zip(centers, colors):
        hsv[y - 15:y + 15, x - 190:x + 190] = palette[color]
    frame = cv2.cvtColor(hsv, cv2.COLOR_HSV2RGB)
    found = cards.detect_cards(frame, kind)
    assert "".join(c.quality for c in found) == colors
    assert cards.choose_card(found)[0].x == expected


def test_book_color_and_corner_are_distinct():
    hsv = np.full((1080, 1920, 3), (125, 115, 128), np.uint8)
    for x, color in [(960, (110, 150, 250)), (1430, (16, 235, 255))]:
        cv2.circle(hsv, (x + 175, 274), 17, (0, 0, 30), -1)
        cv2.rectangle(hsv, (x + 168, 267), (x + 182, 281), color, -1)
    hsv[255:294, 646:685] = (22, 201, 246)
    hsv[255:285, 670:685] = 0
    assert [cards._book_priority(hsv, x) for x in (490, 960, 1430)] == [0, 1, 2]


def test_new_icon_beats_normal_recommendation():
    rgb = np.zeros((1080, 1920, 3), np.uint8)
    for x in (484, 960, 1436):
        rgb[520:560, x - 160:x + 160] = 155
    for x, name in [(640, "rec_blessing"), (1440, "new_blessing")]:
        icon = cards._template(name)
        h, w = icon.shape[:2]
        rgb[270:270 + h, x:x + w] = icon
    found = cards.detect_cards(rgb, "blessing")
    assert found[0].recommendation == 1 and found[2].new
    assert cards.choose_card(found)[0].x == 1436
