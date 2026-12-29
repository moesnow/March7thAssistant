"""Automation 同帧数组缓存与模板缓存线程安全性测试。"""

from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import Mock

import cv2
import numpy as np
import pytest
from PIL import Image

import module.automation.automation as automation_mod


def _make_automation(*, initialized=True):
    auto = object.__new__(automation_mod.Automation)
    auto.logger = Mock()
    auto.screenshot = None
    auto.screenshot_pos = (0, 0, 64, 48)
    auto.screenshot_scale_factor = 1
    auto.img_cache = {}
    if initialized:
        import threading

        auto._img_cache_lock = threading.Lock()
        auto._screenshot_cache_lock = threading.Lock()
        auto._screenshot_cache = None
        auto._stats_lock = threading.Lock()
        auto.template_match_time = 0.0
        auto.template_match_count = 0
    return auto


def _fake_profile():
    return SimpleNamespace(name="pc_1080", resolve_image_path=lambda p: p)


def test_same_pil_frame_converts_once_and_preserves_pixels(monkeypatch):
    auto = _make_automation()
    img = Image.new("RGB", (64, 48), (10, 20, 30))
    auto.screenshot = img
    expected_bgr = cv2.cvtColor(np.array(img), cv2.COLOR_BGR2RGB)
    expected_gray = cv2.cvtColor(np.array(img), cv2.COLOR_BGR2GRAY)

    calls = {"color": 0, "gray": 0}
    orig_cvt = cv2.cvtColor

    def spy_cvt(src, code, *args, **kwargs):
        if code == cv2.COLOR_BGR2RGB:
            calls["color"] += 1
        elif code == cv2.COLOR_BGR2GRAY:
            calls["gray"] += 1
        return orig_cvt(src, code, *args, **kwargs)

    monkeypatch.setattr(automation_mod.cv2, "cvtColor", spy_cvt)
    monkeypatch.setattr(automation_mod, "get_ui_profile", lambda _cfg: _fake_profile())
    monkeypatch.setattr(automation_mod.ImageUtils, "read_template_with_mask", Mock(return_value=None))
    monkeypatch.setattr(
        automation_mod.ImageUtils,
        "read_image",
        Mock(return_value=np.zeros((4, 4, 3), dtype=np.uint8)),
    )
    monkeypatch.setattr(automation_mod.ImageUtils, "scale_and_match_template", Mock(return_value=(0.95, (0, 0))))
    monkeypatch.setattr(automation_mod.pause_ctl, "checkpoint", lambda: None)

    for _ in range(5):
        auto.find_image_element("dummy.png", 0.88, None)

    assert calls["color"] == 1
    bgr = auto._get_screenshot_bgr()
    assert bgr.flags.writeable is False
    assert np.array_equal(bgr, expected_bgr)

    gray1 = auto._get_screenshot_gray()
    gray2 = auto._get_screenshot_gray()
    assert calls["gray"] == 1
    assert gray1 is gray2
    assert gray1.flags.writeable is False
    assert np.array_equal(gray1, expected_gray)


def test_direct_screenshot_reassignment_and_clear_invalidate_cache():
    auto = _make_automation()
    first = Image.new("RGB", (32, 24), (10, 20, 30))
    second = Image.new("RGB", (32, 24), (200, 100, 50))

    auto.screenshot = first
    bgr1 = auto._get_screenshot_bgr()
    gray1 = auto._get_screenshot_gray()

    auto.screenshot = second
    bgr2 = auto._get_screenshot_bgr()
    gray2 = auto._get_screenshot_gray()

    assert not np.array_equal(bgr1, bgr2)
    assert not np.array_equal(gray1, gray2)
    assert tuple(bgr2[0, 0]) == (50, 100, 200)

    auto._clear_screenshot_cache()
    assert auto._screenshot_cache is None


def test_non_pil_screenshot_is_not_cached_when_mutated_in_place():
    auto = _make_automation()
    arr = np.zeros((16, 16, 3), dtype=np.uint8)
    auto.screenshot = arr

    bgr1 = auto._get_screenshot_bgr()
    gray1 = auto._get_screenshot_gray()
    assert int(bgr1[0, 0, 0]) == 0
    assert int(gray1[0, 0]) == 0

    arr[0, 0] = (10, 20, 30)
    bgr2 = auto._get_screenshot_bgr()
    gray2 = auto._get_screenshot_gray()
    assert tuple(bgr2[0, 0]) == (30, 20, 10)
    assert int(gray2[0, 0]) > 0


def test_uninitialized_instance_works_with_fallback_lock(monkeypatch):
    auto = _make_automation(initialized=False)
    auto.screenshot = Image.new("RGB", (32, 24), (40, 80, 120))

    monkeypatch.setattr(automation_mod, "get_ui_profile", lambda _cfg: _fake_profile())
    monkeypatch.setattr(automation_mod.ImageUtils, "read_template_with_mask", Mock(return_value=None))
    monkeypatch.setattr(
        automation_mod.ImageUtils,
        "read_image",
        Mock(side_effect=lambda _path, flags=cv2.IMREAD_COLOR: (
            np.zeros((4, 4), dtype=np.uint8)
            if flags == cv2.IMREAD_GRAYSCALE
            else np.zeros((4, 4, 3), dtype=np.uint8)
        )),
    )
    monkeypatch.setattr(automation_mod.ImageUtils, "scale_and_match_template", Mock(return_value=(0.95, (1, 2))))
    monkeypatch.setattr(
        automation_mod.ImageUtils,
        "scale_and_match_template_with_multiple_targets",
        Mock(return_value=[(1, 2)]),
    )
    monkeypatch.setattr(automation_mod.pause_ctl, "checkpoint", lambda: None)

    assert auto.find_image_element("a.png", 0.8, None)[0] == (1, 2)
    assert auto.find_image_with_multiple_targets("a.png", 0.8, None) == [((1, 2), (5, 6))]
    assert auto._get_screenshot_bgr() is auto._get_screenshot_bgr()
    assert auto._get_screenshot_gray() is auto._get_screenshot_gray()


def test_grayscale_and_color_templates_coexist_and_reset_with_img_cache(monkeypatch):
    auto = _make_automation()
    auto.screenshot = Image.new("RGB", (32, 24), (0, 0, 0))

    color_tmpl = np.full((4, 4, 3), 100, dtype=np.uint8)
    gray_tmpl = np.full((4, 4), 200, dtype=np.uint8)
    read_image = Mock(side_effect=lambda _path, flags=cv2.IMREAD_COLOR: (
        gray_tmpl if flags == cv2.IMREAD_GRAYSCALE else color_tmpl
    ))
    read_mask = Mock(return_value=None)

    monkeypatch.setattr(automation_mod, "get_ui_profile", lambda _cfg: _fake_profile())
    monkeypatch.setattr(automation_mod.ImageUtils, "read_image", read_image)
    monkeypatch.setattr(automation_mod.ImageUtils, "read_template_with_mask", read_mask)
    monkeypatch.setattr(automation_mod.ImageUtils, "scale_and_match_template", Mock(return_value=(0.9, (0, 0))))
    monkeypatch.setattr(
        automation_mod.ImageUtils,
        "scale_and_match_template_with_multiple_targets",
        Mock(return_value=[]),
    )
    monkeypatch.setattr(automation_mod.ImageUtils, "count_template_matches", Mock(return_value=0))
    monkeypatch.setattr(automation_mod.pause_ctl, "checkpoint", lambda: None)

    auto.find_image_with_multiple_targets("shared.png", 0.8, None)
    auto.find_image_and_count("shared.png", 0.8, (0, 0, 0))
    assert read_image.call_count == 1

    # 同一路径的彩色模板匹配不受灰度缓存条目影响，且仅加载一次。
    auto.find_image_element("shared.png", 0.8, None)
    auto.find_image_element("shared.png", 0.8, None)
    assert read_image.call_count == 2
    assert read_mask.call_count == 1
    assert "gray" in auto.img_cache["shared.png"]
    assert "template" in auto.img_cache["shared.png"]

    # 测试与外部重置 img_cache = {} 后重新读取。
    auto.img_cache = {}
    auto.find_image_with_multiple_targets("shared.png", 0.8, None)
    assert read_image.call_count == 3


def test_concurrent_frame_access_converts_once(monkeypatch):
    auto = _make_automation()
    auto.screenshot = Image.new("RGB", (128, 96), (12, 34, 56))
    calls = 0
    orig_cvt = cv2.cvtColor

    def spy_cvt(src, code, *args, **kwargs):
        nonlocal calls
        if code == cv2.COLOR_BGR2RGB:
            calls += 1
        return orig_cvt(src, code, *args, **kwargs)

    monkeypatch.setattr(automation_mod.cv2, "cvtColor", spy_cvt)

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda _i: auto._get_screenshot_bgr(), range(32)))

    assert calls == 1
    assert all(r is results[0] for r in results)
