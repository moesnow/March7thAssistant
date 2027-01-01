import importlib
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock

from PIL import Image
import psutil
import pytest

from module.automation.automation import Automation
from module.game.adb import _pixel_crop
from module.screen.screen import Screen


@pytest.fixture
def detection(monkeypatch):
    screen_module = importlib.import_module("module.screen.screen")
    automation_module = importlib.import_module("module.automation.automation")
    config = SimpleNamespace(control_backend="adb", ui_profile="touch_720")
    monkeypatch.setattr(screen_module, "cfg", config)
    monkeypatch.setattr(automation_module, "cfg", config)
    monkeypatch.setattr(screen_module, "time", SimpleNamespace(sleep=lambda _: None))
    monkeypatch.setattr(screen_module.os, "cpu_count", lambda: 4)
    monkeypatch.setattr(psutil, "virtual_memory", lambda: SimpleNamespace(available=4 * 1024**3))

    auto = object.__new__(Automation)
    auto.logger = Mock()
    auto.img_cache = {}
    auto._is_debug_enabled = lambda: False
    monkeypatch.setattr(screen_module, "auto", auto)
    screen = object.__new__(Screen)
    screen.__init__("assets/touch_720/screens.json", Mock())
    screen.screen_map = {key: value for key, value in screen.screen_map.items() if key in ("main", "monthly_card", "menu")}
    return screen, auto, config


def test_main_to_menu_does_not_replace_the_frame_while_detection_workers_are_matching(detection):
    screen, auto, _ = detection
    pending, release, finished = Event(), Event(), Event()
    state = "main"
    clicks = []
    frames_during_matching = []
    captures = 0

    def capture(crop=(0, 0, 1, 1), *args, **kwargs):
        nonlocal captures
        captures += 1
        if captures > 1:
            frames_during_matching.append(not finished.is_set())
            release.set()
            assert finished.wait(2), "识别线程未按期结束"
        frame = Image.new("RGB", (1280, 720), (35, 35, 35))
        with Image.open(screen.screen_map[state]["image_path"]) as icon:
            frame.paste(icon, (20, 48) if state == "main" else (1120, 70))
        x, y, width, height = _pixel_crop(crop)
        auto.screenshot = frame.crop((x, y, x + width, y + height))
        auto.screenshot_pos = (x, y, width, height)
        auto.screenshot_scale_factor = 1
        assert crop == (0, 0, 1, 1), "导航应使用完整新帧核对同一图标"
        return auto.screenshot, auto.screenshot_pos, 1

    def tap(x, y):
        nonlocal state
        assert state == "main" and 20 <= x <= 53 and 48 <= y <= 80
        clicks.append((x, y))
        state = "menu"
        return True

    original_find = screen._find_screen_image

    def delayed_find(definition, *args, **kwargs):
        target = definition["image_path"]
        if target.endswith("monthly_card.png"):
            pending.set()
            try:
                # 识别尚未结束时，导航不能换掉各工作线程共用的画面。
                release.wait(0.5)
                return original_find(definition, *args, **kwargs)
            finally:
                finished.set()
        if target.endswith("main.png"):
            assert pending.wait(2), "未启动并发识别"
        return original_find(definition, *args, **kwargs)

    auto.take_screenshot = capture
    auto.mouse_click = tap
    screen._find_screen_image = delayed_find
    try:
        screen.change_to("menu", max_recursion=0)
    finally:
        release.set()
        assert finished.wait(2), "测试结束时仍有识别线程运行"

    assert state == screen.current_screen == "menu"
    assert len(clicks) == 1
    assert not auto.logger.error.call_args_list, auto.logger.error.call_args_list
    assert frames_during_matching == [False, False]


@pytest.mark.parametrize("backend, profile", [
    ("adb", "touch_720"),
    ("local", "pc_1080"),
    ("cloud", "pc_1080"),
])
def test_read_only_unknown_screen_uses_debug_for_all_backends(detection, backend, profile):
    screen, auto, config = detection
    config.control_backend, config.ui_profile = backend, profile
    screen._find_screen_image = Mock(return_value=False)
    screen._matches_text_fallback = Mock(return_value=False)
    auto.take_screenshot = Mock()
    assert screen.get_current_screen(autotry=False) is False
    screen.logger.debug.assert_any_call("当前界面：未知")
    screen.logger.error.assert_not_called()
    with pytest.raises(RuntimeError, match="无法识别当前游戏界面"):
        screen.ensure_current_screen_is_clean(autotry=False)
    screen.logger.error.assert_any_call("无法识别当前游戏界面")


@pytest.mark.parametrize("backend, profile, level", [
    ("adb", "touch_720", "debug"),
    ("local", "pc_1080", "error"),
    ("cloud", "pc_1080", "error"),
])
def test_autotry_unknown_screen_logs_error_only_after_recovery_for_desktop(detection, backend, profile, level):
    screen, auto, config = detection
    config.control_backend, config.ui_profile = backend, profile
    screen._find_screen_image = Mock(return_value=False)
    screen._matches_text_fallback = Mock(return_value=False)
    auto.take_screenshot = Mock()
    auto.perform_ocr = Mock()
    auto.ocr_result = []
    auto.find_element = Mock(return_value=None)
    auto.press_key = Mock()
    assert screen.get_current_screen(autotry=True, max_retries=1) is False
    getattr(screen.logger, level).assert_any_call("当前界面：未知")
    if backend == "adb":
        screen.logger.error.assert_not_called()
        screen.logger.warning.assert_not_called()
    else:
        events = [(call.args[0], call[0]) for call in screen.logger.mock_calls if call[0] in ("warning", "error")]
        warning_idx = events.index(("未识别出任何界面，请确保游戏画面干净，按ESC后重试", "warning"))
        error_idx = events.index(("当前界面：未知", "error"))
        assert warning_idx < error_idx


def test_text_fallback_deduplicates_identical_crop_and_skips_black_regions(monkeypatch):
    screen_module = importlib.import_module("module.screen.screen")
    automation_module = importlib.import_module("module.automation.automation")
    config = SimpleNamespace(control_backend="adb", ui_profile="touch_720")
    monkeypatch.setattr(screen_module, "cfg", config)
    monkeypatch.setattr(automation_module, "cfg", config)
    monkeypatch.setattr(screen_module, "time", SimpleNamespace(sleep=lambda _: None))
    monkeypatch.setattr(psutil, "virtual_memory", lambda: SimpleNamespace(available=0))

    auto = object.__new__(Automation)
    auto.logger = Mock()
    auto.img_cache = {}
    auto._is_debug_enabled = lambda: False
    monkeypatch.setattr(screen_module, "auto", auto)

    screen = object.__new__(Screen)
    screen.__init__("assets/touch_720/screens.json", Mock())
    # calyx / stagnant_shadow / cavern / echo 共用 [802, 70, 1233, 116]；ornament 用独立区域。
    screen.screen_map = {
        key: value for key, value in screen.screen_map.items()
        if key in ("calyx", "stagnant_shadow", "cavern", "echo", "ornament")
    }
    screen._find_screen_image = Mock(return_value=None)

    ocr_shapes = []

    def fake_ocr(pixels):
        ocr_shapes.append(pixels.shape)
        return []

    monkeypatch.setattr(screen_module.ocr, "recognize_multi_lines", fake_ocr)

    # 非黑画面：4 个共用 [802, 70, 1233, 116] 的页面只调用 1 次 OCR，加上 ornament 共 2 次（而非 5 次）。
    auto.screenshot = Image.new("RGB", (1280, 720), (80, 90, 100))
    assert screen.get_current_screen(autotry=False, max_retries=1, take_screenshot=False) is False
    assert len(ocr_shapes) == 2

    # allow_text_fallback=False 时完全跳过文字回退 OCR。
    ocr_shapes.clear()
    assert screen.get_current_screen(
        autotry=False, max_retries=1, take_screenshot=False, allow_text_fallback=False,
    ) is False
    assert ocr_shapes == []

    # 纯黑画面：所有裁剪区 max <= 16，0 次 OCR。
    auto.screenshot = Image.new("RGB", (1280, 720), (0, 0, 0))
    assert screen.get_current_screen(autotry=False, max_retries=1, take_screenshot=False) is False
    assert ocr_shapes == []


def test_candidate_screens_limits_matching_to_requested_subset(detection):
    screen, auto, _ = detection
    auto.screenshot = Image.new("RGB", (1280, 720), (40, 40, 40))
    auto.screenshot_pos = (0, 0, 1280, 720)
    auto.screenshot_scale_factor = 1
    with Image.open(screen.screen_map["menu"]["image_path"]) as icon:
        auto.screenshot.paste(icon, (1120, 70))

    # 仅扫描 main 时不匹配 menu，且不会把 menu 当成当前界面。
    assert screen.get_current_screen(
        autotry=False, max_retries=1, take_screenshot=False,
        allow_text_fallback=False, candidate_screens=("main",),
    ) is False
    assert screen.current_screen is None

    # 全量扫描能正常识别 menu。
    assert screen.get_current_screen(
        autotry=False, max_retries=1, take_screenshot=False,
    ) is True
    assert screen.current_screen == "menu"


def _ocr_line(text, x, y, w, h, conf=0.99):
    return ([[x, y], [x + w, y], [x + w, y + h], [x, y + h]], (text, conf))


def _make_claim_harness(monkeypatch, *, profile="pc_1080", backend="local"):
    screen_module = importlib.import_module("module.screen.screen")
    automation_module = importlib.import_module("module.automation.automation")
    resolution = (1280, 720) if profile == "touch_720" else (1920, 1080)
    screens_path = "assets/touch_720/screens.json" if profile == "touch_720" else "assets/config/screens.json"
    config = SimpleNamespace(control_backend=backend, ui_profile=profile)
    clock = SimpleNamespace(now=0.0)

    def fake_sleep(seconds):
        clock.now += max(0.0, float(seconds))

    monkeypatch.setattr(screen_module, "cfg", config)
    monkeypatch.setattr(automation_module, "cfg", config)
    monkeypatch.setattr(screen_module, "time", SimpleNamespace(sleep=fake_sleep, monotonic=lambda: clock.now))
    monkeypatch.setattr(psutil, "virtual_memory", lambda: SimpleNamespace(available=0))

    auto = object.__new__(Automation)
    auto.logger = Mock()
    auto.img_cache = {}
    auto._is_debug_enabled = lambda: False
    auto.screenshot = Image.new("RGB", resolution, (30, 30, 30))
    auto.screenshot_pos = (0, 0, resolution[0], resolution[1])
    auto.screenshot_scale_factor = 1
    auto.ocr_result = []
    monkeypatch.setattr(screen_module, "auto", auto)

    screen = object.__new__(Screen)
    screen.__init__(screens_path, Mock())
    screen.screen_map = {key: value for key, value in screen.screen_map.items() if key in ("main", "menu")}
    return screen, auto, clock, resolution


def test_character_claim_popup_recovers_through_reveal_and_item_reward_to_main(monkeypatch):
    screen, auto, _clock, resolution = _make_claim_harness(monkeypatch)
    stage = {"name": "claim"}
    actions = []
    ocr_by_stage = {
        "claim": [
            _ocr_line("交错的旋律", 1495, 461, 192, 39),
            _ocr_line("领取角色「耀嘉音；并获得直升60级养成补给", 1375, 894, 429, 28),
            _ocr_line("领取", 1571, 957, 64, 29),
        ],
        "reveal": [
            _ocr_line("角色", 328, 490, 51, 26),
            _ocr_line("耀嘉音", 315, 538, 119, 42),
            _ocr_line("同谐", 316, 629, 91, 32),
        ],
        "reward": [
            _ocr_line("获得物品", 909, 159, 102, 31),
            _ocr_line("点击空白处关闭", 876, 777, 169, 27),
        ],
        "main": [],
    }

    def fake_capture(*args, **kwargs):
        auto.screenshot = Image.new("RGB", resolution, (30, 30, 30))
        auto.screenshot_pos = (0, 0, resolution[0], resolution[1])
        auto.screenshot_scale_factor = 1
        return auto.screenshot, auto.screenshot_pos, 1

    def fake_ocr(*args, **kwargs):
        auto.ocr_result = list(ocr_by_stage[stage["name"]])

    def fake_click_pos(coords, *args, **kwargs):
        x, y = auto.calculate_click_position(coords)
        actions.append(("click", stage["name"], x, y))
        if stage["name"] == "claim" and 1550 <= x <= 1650 and 940 <= y <= 1000:
            stage["name"] = "reveal"
        elif stage["name"] == "reward" and 860 <= x <= 1060 and 760 <= y <= 820:
            stage["name"] = "main"
        return True

    def fake_press_key(key):
        actions.append(("key", stage["name"], key))
        if stage["name"] == "reveal" and key == "esc":
            stage["name"] = "reward"
        return True

    auto.take_screenshot = fake_capture
    auto.perform_ocr = fake_ocr
    auto.click_element_with_pos = fake_click_pos
    auto.press_key = fake_press_key
    screen._find_screen_image = lambda definition, *args, **kwargs: (
        0.99 if stage["name"] == "main" and definition["image_path"].endswith("main.png") else None
    )

    assert screen.get_current_screen(autotry=True, max_retries=3) is True
    assert screen.current_screen == "main"
    assert actions == [
        ("click", "claim", 1603, 971),
        ("key", "reveal", "esc"),
        ("click", "reward", 960, 790),
    ]
    assert not any(
        "按ESC后重试" in call.args[0]
        for call in screen.logger.warning.call_args_list
    )


def test_character_claim_popup_handles_icon_prefix_and_stops_immediately_on_main(monkeypatch):
    screen, auto, _clock, resolution = _make_claim_harness(monkeypatch)
    stage = {"name": "claim"}
    actions = []

    auto.take_screenshot = lambda *args, **kwargs: (auto.screenshot, auto.screenshot_pos, 1)

    def fake_ocr(*args, **kwargs):
        if stage["name"] == "claim":
            auto.ocr_result = [
                _ocr_line("交错的旋律", 1495, 461, 192, 39),
                _ocr_line("领取角色耀嘉音并获得直升60级养成补给", 1375, 894, 429, 28),
                _ocr_line("+领取", 1560, 957, 75, 29),
            ]
        elif stage["name"] == "reveal":
            auto.ocr_result = [
                _ocr_line("角色", 405, 489, 53, 29),
                _ocr_line("耀嘉音", 393, 537, 121, 45),
            ]
        else:
            auto.ocr_result = []

    def fake_click_pos(coords, *args, **kwargs):
        x, y = auto.calculate_click_position(coords)
        actions.append(("click", stage["name"], x, y))
        if stage["name"] == "claim":
            stage["name"] = "reveal"
        return True

    def fake_press_key(key):
        actions.append(("key", stage["name"], key))
        if stage["name"] == "reveal" and key == "esc":
            # 模拟直接回到主界面（没有获得物品页），不应多按一次 ESC。
            stage["name"] = "main"
        return True

    auto.perform_ocr = fake_ocr
    auto.click_element_with_pos = fake_click_pos
    auto.press_key = fake_press_key
    screen._find_screen_image = lambda definition, *args, **kwargs: (
        0.98 if stage["name"] == "main" and definition["image_path"].endswith("main.png") else None
    )

    assert screen.dismiss_character_claim_popup(take_screenshot=False, need_ocr=True) is True
    assert screen.current_screen == "main"
    assert actions == [
        ("click", "claim", 1597, 971),
        ("key", "reveal", "esc"),
    ]


@pytest.mark.parametrize("ocr_lines", [
    pytest.param([_ocr_line("领取", 1571, 957, 64, 29)], id="generic-claim-only"),
    pytest.param([
        _ocr_line("星旅寻影", 1495, 461, 192, 39),
        _ocr_line("领取角色「阮·梅」", 1375, 894, 429, 28),
        _ocr_line("领取", 1571, 957, 64, 29),
    ], id="different-event-selector"),
    pytest.param([
        _ocr_line("交错的旋律", 1495, 461, 192, 39),
        _ocr_line("领取角色「耀嘉音」并获得直升60级养成补给", 1375, 894, 429, 28),
        _ocr_line("已领取", 1571, 957, 90, 29),
    ], id="already-claimed"),
    pytest.param([
        _ocr_line("角色", 328, 490, 51, 26),
        _ocr_line("耀嘉音", 315, 538, 119, 42),
        _ocr_line("同谐", 316, 629, 91, 32),
    ], id="standalone-reveal-without-stage1"),
])
def test_character_claim_popup_ignores_unrelated_or_claimed_screens(monkeypatch, ocr_lines):
    screen, auto, _clock, _resolution = _make_claim_harness(monkeypatch)
    auto.ocr_result = ocr_lines
    auto.click_element_with_pos = Mock(return_value=True)
    auto.press_key = Mock(return_value=True)

    assert screen.dismiss_character_claim_popup(take_screenshot=False, need_ocr=False) is False
    auto.click_element_with_pos.assert_not_called()
    auto.press_key.assert_not_called()


def test_character_claim_popup_is_bounded_and_uses_touch_clicks_on_touch_720(monkeypatch):
    screen, auto, _clock, resolution = _make_claim_harness(monkeypatch, profile="touch_720", backend="adb")
    stage = {"name": "claim"}
    events = []

    auto.take_screenshot = lambda *args, **kwargs: (auto.screenshot, auto.screenshot_pos, 1)
    auto.press_key = Mock(side_effect=AssertionError("touch_720 不应发送按键"))

    def fake_ocr(*args, **kwargs):
        if stage["name"] == "claim":
            auto.ocr_result = [
                _ocr_line("交错的旋律", 996, 307, 128, 26),
                _ocr_line("领取角色「耀嘉音」并获得直升60级养成补给", 916, 596, 286, 18),
                _ocr_line("领取", 1047, 638, 43, 19),
            ]
        elif stage["name"] == "reveal":
            auto.ocr_result = [
                _ocr_line("角色", 218, 326, 34, 18),
                _ocr_line("耀嘉音", 210, 358, 80, 28),
            ]
        elif stage["name"] == "reward":
            auto.ocr_result = [
                _ocr_line("获得物品", 606, 106, 68, 20),
            ]
        else:
            auto.ocr_result = []

    def fake_click_pos(coords, *args, **kwargs):
        events.append(("pos", stage["name"]))
        if stage["name"] == "claim":
            stage["name"] = "reveal"
        return True

    def fake_click_element(target, find_type, *args, **kwargs):
        events.append(("crop", stage["name"], target))
        if stage["name"] == "reveal":
            stage["name"] = "reward"
        elif stage["name"] == "reward":
            stage["name"] = "main"
        return True

    auto.perform_ocr = fake_ocr
    auto.click_element_with_pos = fake_click_pos
    auto.click_element = fake_click_element
    screen._find_screen_image = lambda definition, *args, **kwargs: (
        0.98 if stage["name"] == "main" and definition["image_path"].endswith("main.png") else None
    )

    assert screen.dismiss_character_claim_popup(take_screenshot=False, need_ocr=True) is True
    assert screen.current_screen == "main"
    assert [e[0:2] for e in events] == [("pos", "claim"), ("crop", "reveal"), ("crop", "reward")]

    # 持续无法点掉时按上限退出，不会死循环。
    stage["name"] = "claim"
    clicks = []
    auto.click_element_with_pos = lambda coords, *args, **kwargs: clicks.append(coords) or True
    assert screen.dismiss_character_claim_popup(take_screenshot=False, need_ocr=True) is True
    assert len(clicks) == 3


def test_touch_720_get_current_screen_dismisses_character_claim_popup_with_real_layout(monkeypatch):
    screen, auto, _clock, resolution = _make_claim_harness(monkeypatch, profile="touch_720", backend="adb")
    stage = {"name": "claim"}
    actions = []
    ocr_by_stage = {
        # 按实机移动端 720p 采样坐标编写。
        "claim": [
            _ocr_line("交错的旋律", 925, 383, 161, 34),
            _ocr_line("领取角色「耀嘉音」并获得直升60级养成补给", 829, 554, 352, 22),
            _ocr_line("领取", 973, 615, 71, 28),
        ],
        "reveal": [
            _ocr_line("角色", 209, 319, 42, 22),
            _ocr_line("耀嘉音", 196, 357, 103, 37),
            _ocr_line("同谐", 195, 432, 80, 31),
        ],
        "reward": [
            _ocr_line("获得物品", 597, 132, 86, 27),
            _ocr_line("点击空白处关闭", 570, 557, 142, 23),
        ],
        "main": [],
    }

    auto.take_screenshot = lambda *args, **kwargs: (auto.screenshot, auto.screenshot_pos, 1)
    auto.press_key = Mock(side_effect=AssertionError("touch_720 不应发送按键"))

    def fake_ocr(*args, **kwargs):
        auto.ocr_result = list(ocr_by_stage[stage["name"]])

    def fake_click_pos(coords, *args, **kwargs):
        x, y = auto.calculate_click_position(coords)
        actions.append(("pos", stage["name"], x, y))
        if stage["name"] == "claim" and 960 <= x <= 1060 and 605 <= y <= 650:
            stage["name"] = "reveal"
        elif stage["name"] == "reward" and 560 <= x <= 720 and 545 <= y <= 590:
            stage["name"] = "main"
        return True

    def fake_click_element(target, find_type, *args, **kwargs):
        actions.append(("crop", stage["name"], target))
        if stage["name"] == "reveal":
            stage["name"] = "reward"
        return True

    auto.perform_ocr = fake_ocr
    auto.click_element_with_pos = fake_click_pos
    auto.click_element = fake_click_element
    screen._find_screen_image = lambda definition, *args, **kwargs: (
        0.99 if stage["name"] == "main" and definition["image_path"].endswith("main.png") else None
    )

    assert screen.get_current_screen(autotry=True, max_retries=4) is True
    assert screen.current_screen == "main"
    assert actions == [
        ("pos", "claim", 1008, 629),
        ("crop", "reveal", (1080 / 1280, 360 / 720, 0, 0)),
        ("pos", "reward", 641, 568),
    ]


@pytest.mark.parametrize('lines_by_shape,expected', [
    # 主页标题 OCR 可能把“末日幻影”读成“末白幻影”，三区域联合校验仍应命中。
    ({(212, 552): '末白幻影', (160, 370): '规则说明', (120, 400): '当期信息>'}, True),
    ({(212, 552): '末日幻影', (160, 370): '规则说明', (120, 400): '当期信息>'}, True),
    # 缺任一区域都不能误认，例如指南页只有标题、节点详情没有主页锚点组合。
    ({(212, 552): '末日幻影', (160, 370): '规则说明'}, False),
    ({(212, 552): '末日幻影', (120, 400): '当期信息>'}, False),
    ({(160, 370): '规则说明', (120, 400): '当期信息>'}, False),
])
def test_apocalyptic_home_text_fallback_requires_all_regions(monkeypatch, lines_by_shape, expected):
    screen_module = importlib.import_module("module.screen.screen")
    automation_module = importlib.import_module("module.automation.automation")
    config = SimpleNamespace(control_backend="local", ui_profile="pc_1080")
    monkeypatch.setattr(screen_module, "cfg", config)
    monkeypatch.setattr(automation_module, "cfg", config)

    auto = object.__new__(Automation)
    auto.logger = Mock()
    auto.screenshot = Image.new("RGB", (1920, 1080), (80, 90, 100))
    monkeypatch.setattr(screen_module, "auto", auto)

    def fake_ocr(pixels):
        text = lines_by_shape.get(pixels.shape[:2])
        return [_ocr_line(text, 0, 0, 10, 10)] if text else []

    monkeypatch.setattr(screen_module.ocr, "recognize_multi_lines", fake_ocr)
    screen = object.__new__(Screen)
    screen.__init__("assets/config/screens.json", Mock())
    definition = screen.screen_map["apocalyptic"]
    assert len(definition["text_fallback"]) == 3
    assert screen._matches_text_fallback(definition) is expected
