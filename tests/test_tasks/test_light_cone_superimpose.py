from types import SimpleNamespace
from unittest.mock import Mock

from PIL import Image
import pytest

from tasks.daily import synthesis


CONE = ((200, 300), (240, 340))
AUTO_PLACE = ((1320, 930), (1420, 970))
APPLY = ((1630, 930), (1730, 970))
RECEIPT = ((860, 920), (1010, 970))


def _default_screenshot_handler():
    white_border = Image.new("RGB", (60, 20), color=(250, 250, 250))
    blue_title = Image.new("RGB", (60, 20), color=(83, 123, 187))
    empty_slots = Image.new("RGB", (80, 30), color=(28, 32, 42))
    filled_slots = Image.new("RGB", (80, 30), color=(90, 145, 220))
    grid_toggle = {"n": 0}
    slot_toggle = {"n": 0}

    def take_shot(*args, **kwargs):
        crop = kwargs.get("crop")
        if crop == synthesis.Synthesis.LC3_DETAIL_TITLE_CROP:
            return (blue_title, (0, 0), 1.0)
        if crop == synthesis.Synthesis.LC3_GRID_CROP:
            grid_toggle["n"] += 1
            val = 60 if grid_toggle["n"] % 2 else 180
            return (Image.new("RGB", (64, 64), color=(val, val, val)), (0, 0), 1.0)
        if crop == synthesis.Synthesis.LC3_MATERIAL_SLOTS_CROP:
            slot_toggle["n"] += 1
            img = empty_slots if slot_toggle["n"] % 2 else filled_slots
            return (img, (0, 0), 1.0)
        return (white_border, (0, 0), 1.0)

    return take_shot


@pytest.fixture
def bag(monkeypatch):
    auto = Mock()
    auto.click_element.return_value = True
    auto.click_element_with_pos.return_value = True
    auto.take_screenshot.side_effect = _default_screenshot_handler()
    auto.find_element.side_effect = lambda _path, kind, *args, **kwargs: [] if kind == "image_with_multiple_targets" else None
    scroll = Mock(return_value=True)
    log = Mock()
    screen = Mock()
    save_error_screenshot = Mock()
    monkeypatch.setattr(synthesis, "auto", auto)
    monkeypatch.setattr(synthesis, "screen", screen)
    monkeypatch.setattr(synthesis, "time", SimpleNamespace(sleep=Mock()))
    monkeypatch.setattr(synthesis, "drag_list", scroll)
    monkeypatch.setattr(synthesis, "log", log)
    monkeypatch.setattr(synthesis, "save_error_screenshot", save_error_screenshot)
    return SimpleNamespace(
        auto=auto,
        scroll=scroll,
        log=log,
        screen=screen,
        save_error_screenshot=save_error_screenshot,
    )


def show_one_cone(bag, *, missing=None):
    candidates = iter([[CONE]])
    controls = {
        "three_rarity.png": CONE,
        "auto_superimpose.png": AUTO_PLACE,
        "superimpose.png": APPLY,
        "close.png": RECEIPT,
    }
    if missing:
        del controls[missing]

    def find(path, kind, *args, **kwargs):
        name = path.rsplit("/", 1)[-1]
        if kind == "image_with_multiple_targets":
            return next(candidates, []) if name == "four.png" else []
        return controls.get(name)

    bag.auto.find_element.side_effect = find


def test_scanning_the_bag_without_candidates_completes_successfully(bag):
    assert synthesis.Synthesis.lc3star_superimpose() is True
    bag.auto.click_element_with_pos.assert_not_called()
    assert bag.scroll.call_count == 5


@pytest.mark.parametrize("missing", [None, "auto_superimpose.png", "superimpose.png"])
def test_finishing_the_scan_succeeds_with_or_without_a_superimpose_result(bag, missing):
    show_one_cone(bag, missing=missing)

    assert synthesis.Synthesis.lc3star_superimpose() is True
    bag.auto.press_key.assert_called_once_with("esc")
    bag.log.error.assert_not_called()
    messages = [entry.args[0] for entry in bag.log.info.call_args_list]
    assert ("3星光锥叠加完成，继续查找" in messages) is (missing is None)
    assert bag.scroll.call_count == (5 if missing is None else 6)
    bag.log.error.assert_not_called()


def test_unconfirmed_superimpose_receipt_returns_failure(bag):
    show_one_cone(bag, missing="close.png")

    assert synthesis.Synthesis.lc3star_superimpose() is False
    bag.auto.press_key.assert_called_once_with("esc")
    assert "叠影结果未确认" in bag.log.error.call_args.args[0]


def test_a_failed_click_on_the_known_superimpose_button_returns_failure(bag):
    show_one_cone(bag)
    bag.auto.click_element_with_pos.side_effect = lambda point: point != APPLY

    assert synthesis.Synthesis.lc3star_superimpose() is False
    assert "无法点击叠影" in bag.log.error.call_args.args[0]


def test_sorting_or_scrolling_failure_still_returns_failure(bag):
    bag.scroll.return_value = False
    assert synthesis.Synthesis.lc3star_superimpose() is False
    bag.scroll.assert_called_once()

    bag.scroll.reset_mock()
    bag.auto.click_element.return_value = False
    assert synthesis.Synthesis.lc3star_superimpose() is False
    bag.scroll.assert_not_called()


def test_repeated_non_superimposable_cone_stops_after_no_progress_limit(bag):
    def find(path, kind, *args, **kwargs):
        name = path.rsplit("/", 1)[-1]
        if kind == "image_with_multiple_targets":
            return [CONE] if name == "one.png" else []
        if name == "three_rarity.png":
            return CONE
        return None

    bag.auto.find_element.side_effect = find
    assert synthesis.Synthesis.lc3star_superimpose() is True
    assert bag.scroll.call_count == synthesis.Synthesis.LC3_MAX_NO_PROGRESS_ROUNDS


def test_ocr_fallback_completes_superimpose_when_image_templates_miss(bag):
    candidates = iter([[CONE]])

    def find(path, kind, *args, **kwargs):
        if kind == "image_with_multiple_targets":
            return next(candidates, []) if path.endswith("four.png") else []
        if kind == "image" and path.endswith("three_rarity.png"):
            return CONE
        if kind == "text":
            return {
                "自动置入": AUTO_PLACE,
                "叠影": APPLY,
                "点击空白处关闭": RECEIPT,
            }.get(path)
        return None

    bag.auto.find_element.side_effect = find
    assert synthesis.Synthesis.lc3star_superimpose() is True
    messages = [entry.args[0] for entry in bag.log.info.call_args_list]
    assert "3星光锥叠加完成，继续查找" in messages


def test_non_three_star_detail_title_color_skips_candidate(bag):
    from PIL import Image

    candidates = iter([[CONE]])
    # 4-star purple title (R=180, G=120, B=230) must be rejected
    purple_title = Image.new("RGB", (60, 20), color=(180, 120, 230))
    white_border = Image.new("RGB", (60, 20), color=(250, 250, 250))

    def take_shot(*args, **kwargs):
        crop = kwargs.get("crop")
        if crop == synthesis.Synthesis.LC3_DETAIL_TITLE_CROP:
            return (purple_title, (0, 0), 1.0)
        if crop == synthesis.Synthesis.LC3_GRID_CROP:
            return None
        return (white_border, (0, 0), 1.0)

    def find(path, kind, *args, **kwargs):
        name = path.rsplit("/", 1)[-1]
        if kind == "image_with_multiple_targets":
            return next(candidates, []) if name == "four.png" else []
        if name == "three_rarity.png":
            return CONE
        return None

    bag.auto.take_screenshot.side_effect = take_shot
    bag.auto.find_element.side_effect = find
    assert synthesis.Synthesis.lc3star_superimpose() is True
    clicked = [c.args[0] for c in bag.auto.click_element.call_args_list]
    assert all("detail.png" not in str(target) for target in clicked)


def test_same_screen_second_cone_is_superimposed_when_first_has_no_material(bag):
    cone_a = ((200, 300), (240, 340))
    cone_b = ((400, 300), (440, 340))
    selected = {"cone": None}
    done = {"b": False}

    def click_pos(pos):
        if pos in (cone_a, cone_b):
            selected["cone"] = pos
        return True

    def find(path, kind, *args, **kwargs):
        name = path.rsplit("/", 1)[-1]
        if kind == "image_with_multiple_targets":
            if name != "one.png":
                return []
            return [cone_a] if done["b"] else [cone_a, cone_b]
        if name == "three_rarity.png":
            return CONE
        if selected["cone"] == cone_b:
            if name == "auto_superimpose.png":
                return AUTO_PLACE
            if name == "superimpose.png":
                return APPLY
            if name == "close.png":
                done["b"] = True
                return RECEIPT
        return None

    bag.auto.click_element_with_pos.side_effect = click_pos
    bag.auto.find_element.side_effect = find

    assert synthesis.Synthesis.lc3star_superimpose() is True
    assert done["b"] is True
    messages = [entry.args[0] for entry in bag.log.info.call_args_list]
    assert "3星光锥叠加完成，继续查找" in messages


def test_fatal_game_error_propagates_without_returning_true_or_navigating_main(bag):
    from tasks.base.task_steps import GameRecoveryError

    bag.auto.click_element.side_effect = GameRecoveryError("window lost")

    with pytest.raises(GameRecoveryError):
        synthesis.Synthesis.lc3star_superimpose()

    change_targets = [c.args[0] for c in bag.screen.change_to.call_args_list]
    assert change_targets == ["bag_lc"]

    bag.auto.click_element.side_effect = None
    bag.auto.click_element.return_value = True
    bag.screen.change_to.reset_mock()
    bag.screen.change_to.side_effect = (
        lambda target: (_ for _ in ()).throw(GameRecoveryError("lost on main"))
        if target == "main"
        else None
    )

    with pytest.raises(GameRecoveryError):
        synthesis.Synthesis.lc3star_superimpose()


def test_error_screenshot_saved_before_returning_to_main(bag):
    events = []
    bag.save_error_screenshot.side_effect = lambda _log: events.append("screenshot")
    bag.screen.change_to.side_effect = lambda target: events.append(f"screen:{target}")
    show_one_cone(bag)
    bag.auto.click_element_with_pos.side_effect = lambda point: point != APPLY

    assert synthesis.Synthesis.lc3star_superimpose() is False
    assert events == ["screen:bag_lc", "screenshot", "screen:main"]


def test_unselected_white_border_skips_candidate(bag):
    from PIL import Image

    candidates = iter([[CONE]])
    dark_border = Image.new("RGB", (60, 20), color=(20, 24, 32))
    blue_title = Image.new("RGB", (60, 20), color=(83, 123, 187))

    def take_shot(*args, **kwargs):
        crop = kwargs.get("crop")
        if crop == synthesis.Synthesis.LC3_DETAIL_TITLE_CROP:
            return (blue_title, (0, 0), 1.0)
        if crop == synthesis.Synthesis.LC3_GRID_CROP:
            return None
        return (dark_border, (0, 0), 1.0)

    def find(path, kind, *args, **kwargs):
        name = path.rsplit("/", 1)[-1]
        if kind == "image_with_multiple_targets":
            return next(candidates, []) if name == "four.png" else []
        if name == "three_rarity.png":
            return CONE
        return None

    bag.auto.take_screenshot.side_effect = take_shot
    bag.auto.find_element.side_effect = find
    assert synthesis.Synthesis.lc3star_superimpose() is True
    clicked = [c.args[0] for c in bag.auto.click_element.call_args_list]
    assert all("detail.png" not in str(target) for target in clicked)


def test_unchanged_material_slots_after_auto_place_skips_apply_without_error(bag):
    empty_slots = Image.new("RGB", (80, 30), color=(28, 32, 42))
    base_shot = _default_screenshot_handler()
    show_one_cone(bag, missing="close.png")
    bag.auto.take_screenshot.side_effect = (
        lambda *args, **kwargs: (empty_slots, (0, 0), 1.0)
        if kwargs.get("crop") == synthesis.Synthesis.LC3_MATERIAL_SLOTS_CROP
        else base_shot(*args, **kwargs)
    )

    assert synthesis.Synthesis.lc3star_superimpose() is True
    bag.log.error.assert_not_called()
    clicked_pos = [c.args[0] for c in bag.auto.click_element_with_pos.call_args_list]
    assert APPLY not in clicked_pos


def test_stagnant_drag_keeps_tried_positions_and_stops_early(bag):
    static_frame = Image.new("RGB", (64, 64), color=(120, 120, 120))
    base_shot = _default_screenshot_handler()
    bag.auto.take_screenshot.side_effect = (
        lambda *args, **kwargs: (static_frame, (0, 0), 1.0)
        if kwargs.get("crop") == synthesis.Synthesis.LC3_GRID_CROP
        else base_shot(*args, **kwargs)
    )
    detail_clicks = []

    def click_el(target, *args, **kwargs):
        if "detail.png" in str(target):
            detail_clicks.append(target)
        return True

    def find(path, kind, *args, **kwargs):
        name = path.rsplit("/", 1)[-1]
        if kind == "image_with_multiple_targets":
            return [CONE] if name == "one.png" else []
        if name == "three_rarity.png":
            return CONE
        return None

    bag.auto.click_element.side_effect = click_el
    bag.auto.find_element.side_effect = find

    assert synthesis.Synthesis.lc3star_superimpose() is True
    assert len(detail_clicks) == 1
    assert bag.scroll.call_count == 2


def test_negative_monitor_origin_preserves_client_crop_coordinates(bag):
    # Game window on a left secondary monitor: origin (-1920, 0), size (1920, 1080)
    captured_crops = []
    white_border = Image.new("RGB", (60, 20), color=(250, 250, 250))

    def calc_crop(left_top, size):
        return ((left_top[0] - (-1920)) / 1920, left_top[1] / 1080, size[0] / 1920, size[1] / 1080)

    def take_shot(*args, **kwargs):
        captured_crops.append(kwargs.get("crop"))
        return (white_border, (0, 0), 1.0)

    bag.auto.calculate_crop_with_pos.side_effect = calc_crop
    bag.auto.take_screenshot.side_effect = take_shot

    neg_tgt = ((-1720, 300), (-1680, 340))
    assert synthesis.Synthesis._cell_is_selected(neg_tgt) is True
    assert len(captured_crops) >= 1
    x, y, w, h = captured_crops[0]
    assert 0.0 <= x < 0.2
    assert 0.0 <= y < 1.0
    assert w > 0 and h > 0


@pytest.mark.parametrize("missing_area", ["border", "title", "slots"])
def test_missing_confirmation_screenshot_fails_closed(bag, missing_area):
    base_shot = _default_screenshot_handler()
    show_one_cone(bag)

    def take_shot(*args, **kwargs):
        crop = kwargs.get("crop")
        if missing_area == "title" and crop == synthesis.Synthesis.LC3_DETAIL_TITLE_CROP:
            return None
        if missing_area == "slots" and crop == synthesis.Synthesis.LC3_MATERIAL_SLOTS_CROP:
            return None
        if missing_area == "border" and crop not in (
            synthesis.Synthesis.LC3_DETAIL_TITLE_CROP,
            synthesis.Synthesis.LC3_GRID_CROP,
            synthesis.Synthesis.LC3_MATERIAL_SLOTS_CROP,
        ):
            return None
        return base_shot(*args, **kwargs)

    bag.auto.take_screenshot.side_effect = take_shot
    assert synthesis.Synthesis.lc3star_superimpose() is True
    clicked_pos = [c.args[0] for c in bag.auto.click_element_with_pos.call_args_list]
    assert APPLY not in clicked_pos


def test_missing_drag_screenshot_clears_tried_positions_and_superimposes_new_page_cone(bag):
    base_shot = _default_screenshot_handler()
    page = {"n": 0, "done": False}
    grid_calls = {"n": 0}

    def scroll(*args, **kwargs):
        page["n"] += 1
        return True

    def take_shot(*args, **kwargs):
        crop = kwargs.get("crop")
        if crop == synthesis.Synthesis.LC3_GRID_CROP:
            grid_calls["n"] += 1
            if grid_calls["n"] == 1:
                return None
            return base_shot(*args, **kwargs)
        return base_shot(*args, **kwargs)

    def find(path, kind, *args, **kwargs):
        name = path.rsplit("/", 1)[-1]
        if kind == "image_with_multiple_targets":
            if name != "one.png" or page["done"]:
                return []
            return [CONE]
        if name == "three_rarity.png":
            return CONE
        if page["n"] == 1:
            if name == "auto_superimpose.png":
                return AUTO_PLACE
            if name == "superimpose.png":
                return APPLY
            if name == "close.png":
                page["done"] = True
                page["done_at_page"] = page["n"]
                return RECEIPT
        return None

    bag.scroll.side_effect = scroll
    bag.auto.take_screenshot.side_effect = take_shot
    bag.auto.find_element.side_effect = find

    assert synthesis.Synthesis.lc3star_superimpose() is True
    assert page["done"] is True
    assert page.get("done_at_page") == 1
    messages = [entry.args[0] for entry in bag.log.info.call_args_list]
    assert "3星光锥叠加完成，继续查找" in messages


def _padded_sort_icon_image(*, ascending: bool):
    from pathlib import Path
    import numpy as np

    tpl_path = Path(__file__).resolve().parents[2] / "assets" / "images" / "share" / "synthesis" / "descend.png"
    with Image.open(tpl_path) as tpl:
        icon = tpl.convert("RGB")
    if ascending:
        icon = icon.rotate(180)
    canvas = Image.new("RGB", (icon.width + 24, icon.height + 24), color=(220, 220, 220))
    canvas.paste(icon, (12, 12))
    assert np.asarray(canvas).size > 0
    return canvas


def test_stops_immediately_once_four_or_five_star_region_reached(bag):
    descend_checks = {"n": 0}
    sort_crop = (0.125, 0.875, 0.0625, 0.0625)
    asc_patch = _padded_sort_icon_image(ascending=True)
    base_shot = _default_screenshot_handler()

    bag.auto.calculate_crop_with_pos.side_effect = (
        lambda left_top, size: sort_crop if left_top[0] < CONE[0][0] and left_top[1] < CONE[0][1] else (0.125, 0.25, 0.125, 0.125)
    )
    bag.auto.take_screenshot.side_effect = (
        lambda *args, **kwargs: (asc_patch, (0, 0), 1.0)
        if kwargs.get("crop") == sort_crop
        else base_shot(*args, **kwargs)
    )

    def find(path, kind, *args, **kwargs):
        name = path.rsplit("/", 1)[-1]
        if name == "descend.png":
            descend_checks["n"] += 1
            return CONE if descend_checks["n"] == 1 else None
        if kind == "image_with_multiple_targets":
            return [CONE] if name == "one.png" else []
        if name == "four_rarity.png":
            return CONE
        return None

    bag.auto.find_element.side_effect = find

    assert synthesis.Synthesis.lc3star_superimpose() is True
    # 已正向确认稀有度升序（升序图标匹配通过）后，扫到 4 星区域即直接停止，不浪费 5 轮无效拖动
    bag.scroll.assert_not_called()
    messages = [entry.args[0] for entry in bag.log.info.call_args_list]
    assert "已确认稀有度升序并进入 4/5 星光锥区域且无更多可叠加的 3 星光锥，结束扫描" in messages


@pytest.mark.parametrize("sort_patch_kind", ["still_descend", "blank", "missing"])
def test_failed_sort_toggle_with_missed_descend_icon_still_scans_past_four_star(bag, sort_patch_kind):
    sort_icon = ((100, 900), (128, 934))
    sort_crop = (0.0625, 0.8125, 0.0625, 0.0625)
    desc_patch = _padded_sort_icon_image(ascending=False)
    blank_patch = Image.new("RGB", (60, 60), color=(255, 255, 255))
    descend_checks = {"n": 0}
    sort_patch_checked = {"called": False}
    page = {"n": 0, "done": False}
    frames = [
        Image.new("RGB", (80, 60), (10, 20, 30)),
        Image.new("RGB", (80, 60), (200, 210, 220)),
        Image.new("RGB", (80, 60), (200, 210, 220)),
    ]

    def scroll(*args, **kwargs):
        page["n"] += 1
        return True

    def calc_crop(left_top, size):
        if left_top[0] < sort_icon[0][0] and left_top[1] < sort_icon[0][1]:
            return sort_crop
        return (0.125, 0.25, 0.125, 0.125)

    def take_shot(crop=None):
        if crop == sort_crop:
            sort_patch_checked["called"] = True
            if sort_patch_kind == "missing":
                return None
            if sort_patch_kind == "blank":
                return blank_patch, (0, 0, 60, 60), 1.0
            return desc_patch, (0, 0, desc_patch.width, desc_patch.height), 1.0
        if crop == synthesis.Synthesis.LC3_GRID_CROP:
            idx = min(page["n"], len(frames) - 1)
            return frames[idx], (0, 0, 80, 60), 1.0
        if crop == synthesis.Synthesis.LC3_MATERIAL_SLOTS_CROP:
            if not page.get("slot_seen"):
                page["slot_seen"] = True
                return Image.new("RGB", (40, 20), (10, 10, 10)), (0, 0, 40, 20), 1.0
            return Image.new("RGB", (40, 20), (240, 240, 240)), (0, 0, 40, 20), 1.0
        if crop == synthesis.Synthesis.LC3_DETAIL_TITLE_CROP:
            return Image.new("RGB", (40, 20), (40, 120, 240)), (0, 0, 40, 20), 1.0
        return Image.new("RGB", (40, 20), (255, 255, 255)), (0, 0, 40, 20), 1.0

    def find(path, kind, *args, **kwargs):
        name = path.rsplit("/", 1)[-1]
        if name == "descend.png":
            descend_checks["n"] += 1
            # 第一次看到降序图标并点击，第二次模板查找漏识别返回 None，
            # 但按钮实际仍为降序/空白/缺帧，不得误判为已切换升序而提前结束
            return sort_icon if descend_checks["n"] == 1 else None
        if kind == "image_with_multiple_targets":
            if name != "one.png" or page["done"]:
                return []
            return [CONE]
        if page["n"] == 0:
            return CONE if name == "four_rarity.png" else None
        if page["n"] == 1:
            if name == "three_rarity.png":
                return CONE
            if name == "auto_superimpose.png":
                return AUTO_PLACE
            if name == "superimpose.png":
                return APPLY
            if name == "close.png":
                page["done"] = True
                return RECEIPT
        return None

    bag.scroll.side_effect = scroll
    bag.auto.calculate_crop_with_pos.side_effect = calc_crop
    bag.auto.take_screenshot.side_effect = take_shot
    bag.auto.find_element.side_effect = find

    assert synthesis.Synthesis.lc3star_superimpose() is True
    assert sort_patch_checked["called"] is True
    assert page["done"] is True
    assert page["n"] >= 1
    messages = [entry.args[0] for entry in bag.log.info.call_args_list]
    assert "3星光锥叠加完成，继续查找" in messages


def test_unconfirmed_sort_direction_continues_past_four_star_to_superimpose_three_star(bag):
    page = {"n": 0, "done": False}
    frames = [
        Image.new("RGB", (80, 60), (10, 20, 30)),
        Image.new("RGB", (80, 60), (200, 210, 220)),
        Image.new("RGB", (80, 60), (200, 210, 220)),
    ]

    def scroll(*args, **kwargs):
        page["n"] += 1
        return True

    def take_shot(crop=None):
        if crop == synthesis.Synthesis.LC3_GRID_CROP:
            idx = min(page["n"], len(frames) - 1)
            return frames[idx], (0, 0, 80, 60), 1.0
        if crop == synthesis.Synthesis.LC3_MATERIAL_SLOTS_CROP:
            # 模拟自动置入后槽位画面变化
            if not page.get("slot_seen"):
                page["slot_seen"] = True
                return Image.new("RGB", (40, 20), (10, 10, 10)), (0, 0, 40, 20), 1.0
            return Image.new("RGB", (40, 20), (240, 240, 240)), (0, 0, 40, 20), 1.0
        if crop == synthesis.Synthesis.LC3_DETAIL_TITLE_CROP:
            return Image.new("RGB", (40, 20), (40, 120, 240)), (0, 0, 40, 20), 1.0
        return Image.new("RGB", (40, 20), (255, 255, 255)), (0, 0, 40, 20), 1.0

    def find(path, kind, *args, **kwargs):
        name = path.rsplit("/", 1)[-1]
        if name == "descend.png":
            # 首帧未识别到降序图标，排序方向未确认
            return None
        if kind == "image_with_multiple_targets":
            if name != "one.png" or page["done"]:
                return []
            return [CONE]
        if page["n"] == 0:
            if name == "four_rarity.png":
                return CONE
            return None
        if page["n"] == 1:
            if name == "three_rarity.png":
                return CONE
            if name == "auto_superimpose.png":
                return AUTO_PLACE
            if name == "superimpose.png":
                return APPLY
            if name == "close.png":
                page["done"] = True
                return RECEIPT
        return None

    bag.scroll.side_effect = scroll
    bag.auto.take_screenshot.side_effect = take_shot
    bag.auto.find_element.side_effect = find

    assert synthesis.Synthesis.lc3star_superimpose() is True
    assert page["done"] is True
    assert page["n"] >= 1
    messages = [entry.args[0] for entry in bag.log.info.call_args_list]
    assert "3星光锥叠加完成，继续查找" in messages


def test_esc_return_handles_background_interrupt_when_list_recovered_and_fails_when_stuck(bag):
    # 1) 后台模式 press_key("esc") 虽返回 False，但界面已回到光锥列表（可见 filter.png）：应正常继续且不再重按 ESC
    show_one_cone(bag)
    base_find = bag.auto.find_element.side_effect

    def find_with_filter(path, kind, *args, **kwargs):
        if str(path).endswith("filter.png"):
            return ((100, 960), (150, 1000))
        return base_find(path, kind, *args, **kwargs)

    bag.auto.find_element.side_effect = find_with_filter
    bag.auto.press_key.return_value = False
    assert synthesis.Synthesis.lc3star_superimpose() is True
    bag.auto.press_key.assert_called_once_with("esc")
    bag.log.error.assert_not_called()

    # 2) 仍停留在叠影页且重试 ESC 后仍未回到光锥列表（无 filter.png，即使第二次 press_key 返回 True）：必须报错失败
    bag.auto.press_key.reset_mock()
    bag.log.error.reset_mock()
    show_one_cone(bag)
    bag.auto.press_key.side_effect = [False, True]
    assert synthesis.Synthesis.lc3star_superimpose() is False
    assert bag.auto.press_key.call_count == 2
    assert "无法返回光锥列表" in bag.log.error.call_args.args[0]

    # 3) 首次 ESC 返回 False 且既看不到 filter.png 也不在叠影/详情页（过渡或未知界面）：不得盲目重按第二次 ESC，直接失败
    bag.auto.press_key.reset_mock()
    bag.log.error.reset_mock()
    show_one_cone(bag, missing="superimpose.png")
    bag.auto.press_key.side_effect = None
    bag.auto.press_key.return_value = False
    assert synthesis.Synthesis.lc3star_superimpose() is False
    bag.auto.press_key.assert_called_once_with("esc")
    assert "无法返回光锥列表" in bag.log.error.call_args.args[0]

