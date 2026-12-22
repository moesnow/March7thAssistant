"""反馈文件离开手机之前的去标识：日志文字和触屏画面。"""
from pathlib import Path
import re

from PIL import Image
import pytest

from utils.privacy import (CLOUD_PASSPORT_REGION, PC_UID_REGION, TOUCH_UID_REGIONS, is_pc_loading, is_pc_phone_menu,
                           mask_pc_frame, mask_touch_frame, private_boxes, scrub_text)

# App 打包时用同一组例子复查日志（Android/app/src/test/kotlin/top/m7a/FeedbackTest.kt）。
SCRUB_CASES = [
    ("当前账号 UID:100937547", "当前账号 UID:***"),
    ("uid：100937547 已登录", "uid:*** 已登录"),
    ("通行证ID 12345678", "通行证ID:***"),
    ("OCR识别结果: ['100937547', '开拓等级 70']", "OCR识别结果: ['*********', '开拓等级 70']"),
    ("绑定手机 13812345678", "绑定手机 ***********"),
    ("Shizuku API=13, patch=5, UID=2000", "Shizuku API=13, patch=5, UID=2000"),
    ("service_uid: 10234567", "service_uid: 10234567"),
    ("版本号 2026120200，时间戳 1764806400，毫秒 1764806400123", "版本号 2026120200，时间戳 1764806400，毫秒 1764806400123"),
    ("用时 1.234567890 秒，日期 20261204", "用时 1.234567890 秒，日期 20261204"),
]


@pytest.mark.parametrize(("text", "expected"), SCRUB_CASES)
def test_scrub_text_hides_ids_and_phone_numbers(text, expected):
    assert scrub_text(text) == expected


def test_app_checks_logs_with_the_same_cases():
    source = (Path(__file__).resolve().parents[2] / "Android/app/src/test/kotlin/top/m7a/FeedbackTest.kt").read_text(encoding="utf-8")
    block = source.split("// SCRUB_CASES 开始", 1)[1].split("// SCRUB_CASES 结束", 1)[0]
    pairs = re.findall(r'^\s*"((?:[^"\\]|\\.)*)" to "((?:[^"\\]|\\.)*)",$', block, re.M)
    assert pairs == SCRUB_CASES


def white():
    return Image.new("RGB", (1280, 720), "white")


def line(left, top, right, bottom, text):
    return [[[left, top], [right, top], [right, bottom], [left, bottom]], (text, 0.98)]


def test_fixed_regions_cover_the_watermark_seen_on_a_real_phone():
    # Redmi Note 7 的 ADB 画面里，OCR 读到的 UID 水印在 (29, 688)–(141, 707)。
    left, top, right, bottom = TOUCH_UID_REGIONS[0]
    assert left <= 29 and top <= 688 and right >= 141 and bottom >= 707


def test_touch_frame_masks_fixed_regions_and_keeps_the_rest():
    image = white()
    mask_touch_frame(image)
    for left, top, right, bottom in TOUCH_UID_REGIONS:
        assert image.getpixel((left, top)) == (0, 0, 0)
        assert image.getpixel((right, bottom)) == (0, 0, 0)
    assert image.getpixel((640, 360)) == (255, 255, 255)
    # 官服的左上角是页面标题，不遮。
    assert image.getpixel((10, 10)) == (255, 255, 255)


def test_ocr_lines_that_look_like_ids_are_masked_with_padding():
    lines = [
        line(600, 300, 760, 330, "UID:100937547"),
        line(100, 300, 300, 330, "开拓等级 70"),
        line(237, 518, 433, 541, "当前持有：123456789"),
        line(900, 400, 1000, 420, "138****5678"),
    ]
    assert private_boxes(lines) == [(590, 295, 770, 335), (227, 513, 443, 546), (890, 395, 1010, 425)]
    image = white()
    mask_touch_frame(image, lines)
    assert image.getpixel((592, 297)) == (0, 0, 0)
    assert image.getpixel((200, 315)) == (255, 255, 255)


@pytest.mark.parametrize("lines", [None, [line(500, 360, 700, 400, "免费时长 120分钟")]])
def test_cloud_lobby_or_unreadable_frames_cover_the_passport_corner(lines):
    image = white()
    mask_touch_frame(image, lines, cloud=True)
    left, top, right, bottom = CLOUD_PASSPORT_REGION
    assert image.getpixel((left, top)) == (0, 0, 0)
    assert image.getpixel((right, bottom)) == (0, 0, 0)


def test_cloud_game_frames_keep_the_page_title_when_text_was_read():
    image = white()
    mask_touch_frame(image, [line(30, 20, 300, 60, "星际和平指南")], cloud=True)
    assert image.getpixel((10, 10)) == (255, 255, 255)


def test_other_sizes_scale_the_fixed_regions():
    image = Image.new("RGB", (1920, 1080), "white")
    mask_touch_frame(image)
    assert image.getpixel((45, 1060)) == (0, 0, 0)
    assert image.getpixel((1200, 40)) == (0, 0, 0)
    assert image.getpixel((960, 540)) == (255, 255, 255)


def test_malformed_ocr_lines_are_skipped():
    lines = [None, [], ["坏数据"], [[["x", "y"]], ("UID 1", 1)], [[[0, 0]], (None, 1)]]
    assert private_boxes(lines) == []
    image = white()
    assert mask_touch_frame(image, lines) == [tuple(region) for region in TOUCH_UID_REGIONS]


def pc_white():
    return Image.new("RGB", (1920, 1080), "white")


def test_pc_watermark_region_covers_the_uid_seen_in_game():
    # 1920×1080 的手机菜单截图里，OCR 读到左下水印在 (37, 1043)–(160, 1063)，按 720p 换算约为 (25, 695)–(107, 709)。
    left, top, right, bottom = PC_UID_REGION
    assert left <= 25 and top <= 695 and right >= 107 and bottom >= 709


def test_pc_frame_outside_the_phone_menu_only_masks_the_watermark():
    image = pc_white()
    lines = [line(1640, 50, 1780, 90, "更新内容"), line(1430, 270, 1650, 300, "晋升等级"),
             line(1460, 940, 1720, 990, "开始「货币战争」")]
    assert mask_pc_frame(image, lines) == [(0, 1029, 210, 1078)]
    assert image.getpixel((60, 1055)) == (0, 0, 0)
    for point in ((1300, 30), (1700, 70), (1800, 1060), (960, 540)):
        assert image.getpixel(point) == (255, 255, 255)


MENU_UID = line(1286, 22, 1462, 48, "UID100937547")
MENU_WORDS = [line(1287, 251, 1411, 278, "开拓等级70"), line(1431, 654, 1513, 681, "无名勋礼")]


@pytest.mark.parametrize("lines", [[MENU_UID], MENU_WORDS, None], ids=["uid", "menu-words", "unreadable"])
def test_pc_phone_menu_masks_the_profile_header(lines):
    image = pc_white()
    mask_pc_frame(image, lines)
    # 面板顶部的 UID、昵称和签名。
    for point in ((1290, 30), (1400, 100), (1300, 190)):
        assert image.getpixel(point) == (0, 0, 0)
    # 开拓等级下面的菜单格子保留。
    assert image.getpixel((1300, 300)) == (255, 255, 255)


def test_phone_menu_needs_the_top_right_uid_or_two_menu_words():
    size = (1920, 1080)
    assert is_pc_phone_menu([MENU_UID], size)
    assert is_pc_phone_menu(MENU_WORDS, size)
    assert not is_pc_phone_menu(MENU_WORDS[:1], size)
    # 左下水印里的 UID 不算手机菜单。
    assert not is_pc_phone_menu([line(37, 1043, 160, 1063, "UID:100937547")], size)


LOADING_LINE = "CNPR0DWin4.7.0_D17377843_A17211182_L17175930UID:100937547"


@pytest.mark.parametrize("text", [LOADING_LINE, "CNPRODWin4.7.0_D17377843_A17211182_L17175930"],
                         ids=["with-uid", "uid-missed"])
def test_pc_loading_screen_masks_the_version_line(text):
    # 点进游戏后的加载画面，实测 OCR 框在 (38, 1043)–(591, 1063)，UID 在这行的右端。
    # 只读到版本号、漏了 UID 时，也要遮到 UID 的位置。
    image = pc_white()
    mask_pc_frame(image, [line(38, 1043, 591 if "UID" in text else 480, 1063, text)])
    for point in ((560, 1053), (630, 1053)):
        assert image.getpixel(point) == (0, 0, 0)
    assert image.getpixel((700, 1053)) == (255, 255, 255)


def test_watermark_uid_is_not_the_loading_screen():
    size = (1920, 1080)
    assert is_pc_loading([line(38, 1043, 591, 1063, LOADING_LINE)], size)
    assert not is_pc_loading([line(37, 1043, 160, 1063, "UID:100937547")], size)
    assert not is_pc_loading([line(320, 990, 420, 1020, "18000/18000")], size)


@pytest.mark.parametrize("lines", [[line(1320, 669, 1469, 689, "免费时长：590分钟")],
                                   [line(1672, 814, 1823, 834, "通行证ID：186244765")]],
                         ids=["lobby-words", "passport"])
def test_pc_cloud_lobby_masks_the_passport_below_the_panel(lines):
    # 浏览器云游戏大厅实测：通行证 ID 的 OCR 框在 (1672, 814)–(1823, 834)。
    image = pc_white()
    mask_pc_frame(image, lines)
    for point in ((1680, 824), (1815, 824)):
        assert image.getpixel(point) == (0, 0, 0)
    assert image.getpixel((1750, 900)) == (255, 255, 255)
