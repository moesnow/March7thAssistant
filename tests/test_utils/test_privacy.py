"""反馈文件离开手机之前的去标识：日志文字和触屏画面。"""
from pathlib import Path
import re

from PIL import Image
import pytest

from utils.privacy import CLOUD_PASSPORT_REGION, TOUCH_UID_REGIONS, mask_touch_frame, private_boxes, scrub_text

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
