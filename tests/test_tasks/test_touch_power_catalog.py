"""生存索引名称、左栏查找和补充后导航的合成场景。"""
import importlib
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, call

from PIL import Image
import pytest

from module.automation.input_base import input_deadline, limit_input_deadline
from tasks.base import list_drag, task_steps
from tasks.power.policy import normalize, normalize_instance_name
from tasks.touch import ornament, power
from utils.pause import RunStopRequested


CATALOG = json.loads((Path(__file__).resolve().parents[2] / "assets/config/instance_names.json").read_text(encoding="utf-8"))


class Clock:
    def __init__(self):
        self.now = 0.0

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        assert seconds >= 0
        self.now += seconds


def line(text, x=100, y=50):
    return ([(x - 20, y - 9), (x + 20, y - 9), (x + 20, y + 9), (x - 20, y + 9)], (text, 0.99))


@pytest.mark.parametrize("kind", CATALOG)
def test_instance_name_normalization_has_no_catalog_collisions(kind):
    names = list(CATALOG[kind])
    normalized = [normalize_instance_name(name) for name in names]
    assert all(normalized)
    assert len(normalized) == len(set(normalized))


@pytest.mark.parametrize("text,expected", [
    ("苏乐达™热砂海选会场", "苏乐达热砂海选会场"),
    (" 「白日梦」酒店 — 梦境 ", "白日梦酒店梦境"),
    ("『世界尽头』酒馆", "世界尽头酒馆"),
    ('\"辉痕圣林\":神悟树庭', "辉痕圣林神悟树庭"),
    ("'葬忆彼岸'：时光归墟", "葬忆彼岸时光归墟"),
    ("“纷争荒墟”，悬锋城。", "纷争荒墟悬锋城"),
    ("《辉痕圣林》（神悟树庭）", "辉痕圣林神悟树庭"),
    ("副本Ａ１·２", "副本A12"), (None, ""),
])
def test_instance_name_normalization_only_removes_decoration(text, expected):
    assert normalize_instance_name(text) == expected
    assert normalize_instance_name(expected) == expected
    assert normalize("™ Ａ") == "TMA"


@pytest.mark.parametrize("name,reading", [
    ("苏乐达™热砂海选会场", "苏乐达热砂海选会场"),
    ("「白日梦」酒店-梦境", "白日梦酒店—梦境"),
    ("「纷争荒墟」悬锋城", "「纷争荒墟悬锋城"),
    ("「世界尽头」酒馆", "世界尽头」酒馆"),
])
def test_entry_matches_the_normalized_location_on_the_same_row(name, reading):
    button = line("进入", 650, 60)
    assert power.find_instance_entry([line(reading), button], name) == (button[0], "进入")


@pytest.mark.parametrize("name_x,buttons", [
    (330, [line("进入", 650, 50)]),
    (100, [line("进入", 560, 50)]),
    (100, [line("进入", 650, 150)]),
    (100, [line("进入", 650, 50), line("传送", 700, 50)]),
])
def test_normalization_keeps_strict_entry_geometry_and_uniqueness(name_x, buttons):
    assert power.find_instance_entry([line("白日梦酒店梦境", name_x), *buttons], "「白日梦」酒店-梦境") is None


def test_normalization_does_not_match_a_different_location():
    assert power.find_instance_entry([line("白日梦酒店现实"), line("进入", 650)], "「白日梦」酒店-梦境") is None


@pytest.mark.parametrize("instance_title", [True, False])
@pytest.mark.parametrize("reading,expected", [("「雳涌之径」", True), ("其他副本", False)])
def test_screen_fallback_normalizes_only_catalog_titles(monkeypatch, instance_title, reading, expected):
    module = importlib.import_module("module.screen.screen")
    nav = module.Screen.__new__(module.Screen)
    nav.logger = Mock()
    monkeypatch.setattr(module, "cfg", SimpleNamespace(ui_profile="touch_720"))
    monkeypatch.setattr(module, "auto", SimpleNamespace(screenshot=Image.new("RGB", (1280, 720), "white")))
    recognize = Mock(return_value=[line(reading)])
    monkeypatch.setattr(module.ocr, "recognize_multi_lines", recognize)
    region = {"instance_types": [power.CAVERN]} if instance_title else {"text": "雳涌之径"}
    region.update(crop=[0, 0, 100, 50])
    definition = {"name": "合成副本", "text_fallback": [region]}
    cache = {}
    assert nav._matches_text_fallback(definition, ocr_cache=cache) is (expected and instance_title)
    assert nav._matches_text_fallback(definition, ocr_cache=cache) is (expected and instance_title)
    recognize.assert_called_once()


class CatalogPage:
    def __init__(self, pages, start=0, *, missed=()):
        self.pages = pages
        self.page = start
        self.missed = missed
        self.current = "guide3"
        self.screenshot = self.frame()
        self.ocr_result = []
        self.last_click_status = None
        self.drags = []
        self.click_element = Mock(side_effect=self.click)
        self.drag_mouse = Mock(side_effect=self.drag)

    def frame(self):
        return Image.new("RGB", (80, 60), (40 + self.page * 50,) * 3)

    def click(self, text, kind, **kwargs):
        assert kind == "text"
        assert kwargs == {"crop": power.INDEX_CATEGORY, "max_retries": 2, "retry_delay": 0.3}
        self.screenshot = self.frame()
        self.ocr_result = [line(label, y=50 + index * 40) for index, label in enumerate(self.pages[self.page])]
        matched = self.current == "guide3" and text in self.pages[self.page]
        self.last_click_status = "clicked" if matched else "not_found"
        return matched

    def take_screenshot(self, *, crop):
        assert crop == power.INDEX_CATEGORY
        self.screenshot = self.frame()
        return self.screenshot, None, 1

    def drag(self, start, end, *args):
        self.drags.append((start, end))
        if len(self.drags) not in self.missed:
            direction = 1 if start[1] > end[1] else -1
            self.page = min(len(self.pages) - 1, max(0, self.page + direction))
        return True


@pytest.fixture
def category_environment(monkeypatch):
    clock = Clock()
    monkeypatch.setattr(power, "time", clock)
    monkeypatch.setattr(list_drag, "time", clock)
    monkeypatch.setattr(power, "pause_ctl", SimpleNamespace(checkpoint=Mock()))

    def install(pages, start=0, **kwargs):
        auto = CatalogPage(pages, start, **kwargs)
        nav = Mock(check_screen=Mock(side_effect=lambda _: auto.current == "guide3"))
        monkeypatch.setattr(power, "auto", auto)
        monkeypatch.setattr(power, "screen", nav)
        return auto, nav, clock

    return install


@pytest.mark.parametrize("pages,start,target,directions", [
    ([(power.GOLDEN_CALYX,), (power.STAGNANT_SHADOW,), (power.CAVERN, power.ECHO)], 0, power.ECHO, [True, True]),
    ([(power.GOLDEN_CALYX,), (power.STAGNANT_SHADOW,), (power.CAVERN, power.ECHO)], 2, power.GOLDEN_CALYX, [False, False]),
    ([(power.ORNAMENT,), (power.GOLDEN_CALYX,), (power.CRIMSON_CALYX,)], 0, power.CRIMSON_CALYX, [True, True]),
    ([(power.STAGNANT_SHADOW,), (power.ECHO,)], 1, power.STAGNANT_SHADOW, [False]),
    ([(), (power.CAVERN,)], 0, power.CAVERN, [True]),
    ([(power.ORNAMENT,), ()], 1, power.ORNAMENT, [False]),
])
def test_category_uses_visible_order_and_can_scroll_multiple_times(category_environment, pages, start, target, directions):
    auto, nav, _ = category_environment(pages, start)
    power._select_category(target)
    assert [first[1] > last[1] for first, last in auto.drags] == directions
    nav.change_to.assert_called_once_with("guide3", max_recursion=1)
    assert input_deadline.get() is None


def test_category_adjusts_a_missed_gesture_once(category_environment):
    auto, _, _ = category_environment([(power.GOLDEN_CALYX,), (power.ECHO,)], missed=(1,))
    power._select_category(power.ECHO)
    assert len(auto.drags) == 2
    assert auto.drags[0][0][0] != auto.drags[1][0][0]
    auto.drag_mouse.assert_called_with(*auto.drags[1], 0.8, 0.2)


@pytest.mark.parametrize("outer_deadline", [None, 1.0], ids=["phase-deadline", "outer-deadline"])
def test_category_success_before_deadline_is_not_a_failure_after_settling(category_environment, outer_deadline):
    auto, _, clock = category_environment([(power.ECHO,)])
    deadline = outer_deadline if outer_deadline is not None else 60

    def click(*args, **kwargs):
        clock.sleep(deadline - 0.2)
        return auto.click(*args, **kwargs)

    auto.click_element.side_effect = click
    with limit_input_deadline(outer_deadline):
        power._select_category(power.ECHO)
    assert clock.now == pytest.approx(deadline)
    auto.click_element.assert_called_once()
    assert not auto.drags


def test_category_success_still_checks_stop_after_settling(category_environment):
    auto, _, clock = category_environment([(power.ECHO,)])

    def checkpoint():
        if clock.now >= 0.5:
            raise RunStopRequested()

    power.pause_ctl.checkpoint.side_effect = checkpoint
    with pytest.raises(RunStopRequested):
        power._select_category(power.ECHO)
    auto.click_element.assert_called_once()
    assert not auto.drags


@pytest.mark.parametrize("ocr_state", ["none", "uninitialized"])
def test_category_empty_ocr_uses_the_default_scroll_direction(category_environment, ocr_state):
    auto, _, _ = category_environment([(), (power.ECHO,)])

    def click(*args, **kwargs):
        matched = auto.click(*args, **kwargs)
        if not matched:
            if ocr_state == "none":
                auto.ocr_result = None
            else:
                del auto.ocr_result
        return matched

    auto.click_element.side_effect = click
    power._select_category(power.ECHO)
    assert len(auto.drags) == 1
    assert auto.drags[0][0][1] > auto.drags[0][1][1]


@pytest.mark.parametrize("pages,target,expected_drags,message", [
    ([()], power.ECHO, 5, "5 次上限"),
    ([(power.GOLDEN_CALYX, power.ECHO)], power.STAGNANT_SHADOW, 2, "连续拖动无位移"),
])
def test_category_stops_at_a_boundary_or_drag_limit(category_environment, pages, target, expected_drags, message):
    auto, _, _ = category_environment(pages)
    with pytest.raises(power.PowerError, match=message) as error:
        power._select_category(target)
    assert len(auto.drags) == expected_drags
    assert "最后可见分类" in str(error.value)
    if pages[0]:
        assert all(label in str(error.value) for label in pages[0])


@pytest.mark.parametrize("status,message", [
    ("stale_screenshot", "画面持续过期"), ("deadline_reached", "超时"),
    ("dispatch_failed", "多次点按失败"),
])
def test_category_click_failures_do_not_scroll(category_environment, status, message):
    auto, nav, _ = category_environment([(power.ECHO,)])

    def fail(*_args, **_kwargs):
        auto.last_click_status = status
        return False

    auto.click_element.side_effect = fail
    with pytest.raises(power.PowerError, match=message):
        power._select_category(power.ECHO)
    assert auto.click_element.call_count == (3 if status == "dispatch_failed" else 1)
    assert not auto.drags
    nav.check_screen.assert_not_called()


def test_category_retries_a_dispatch_failure_without_scrolling(category_environment):
    auto, _, _ = category_environment([(power.ECHO,)])

    def click(*args, **kwargs):
        if auto.click_element.call_count == 1:
            auto.last_click_status = "dispatch_failed"
            return False
        return auto.click(*args, **kwargs)

    auto.click_element.side_effect = click
    power._select_category(power.ECHO)
    assert auto.click_element.call_count == 2
    assert not auto.drags


def test_category_without_a_frame_reports_failure_without_dragging(category_environment):
    auto, _, _ = category_environment([()])

    def missing_frame(*_args, **_kwargs):
        auto.last_click_status = "not_found"
        auto.screenshot = None
        return False

    auto.click_element.side_effect = missing_frame
    with pytest.raises(power.PowerError, match="未取得生存索引分类画面"):
        power._select_category(power.ECHO)
    assert not auto.drags


@pytest.mark.parametrize("restored", [True, False])
def test_category_reenters_a_lost_page_at_most_once(category_environment, restored):
    auto, nav, _ = category_environment([(power.ECHO,)])
    auto.current = "unknown"

    def change(*_args, **_kwargs):
        if restored and nav.change_to.call_count == 2:
            auto.current = "guide3"

    nav.change_to.side_effect = change
    if restored:
        power._select_category(power.ECHO)
    else:
        with pytest.raises(power.PowerError, match="页面再次离开"):
            power._select_category(power.ECHO)
    assert nav.change_to.call_args_list == [call("guide3", max_recursion=1)] * 2
    assert not auto.drags


@pytest.mark.parametrize("stage", ["before-navigation", "during-ocr", "during-drag", "phase-limit", "stop"])
def test_category_obeys_phase_deadlines_outer_deadlines_and_stop(category_environment, stage):
    auto, nav, clock = category_environment([(power.GOLDEN_CALYX,), (power.CRIMSON_CALYX,), (power.ECHO,)])

    def click(*args, **kwargs):
        result = auto.click(*args, **kwargs)
        if stage == "during-ocr":
            clock.sleep(3)
        elif stage == "phase-limit":
            clock.sleep(31)
        return result

    auto.click_element.side_effect = click

    def checkpoint():
        if stage == "stop" and auto.drags:
            raise RunStopRequested()

    power.pause_ctl.checkpoint.side_effect = checkpoint
    deadline = 0 if stage == "before-navigation" else None if stage in ("phase-limit", "stop") else 0.5
    with limit_input_deadline(deadline):
        with pytest.raises(RunStopRequested if stage == "stop" else power.PowerError):
            power._select_category(power.ECHO)
    if stage == "before-navigation":
        nav.change_to.assert_not_called()
        auto.click_element.assert_not_called()
    elif stage == "during-ocr":
        assert not auto.drags
    else:
        assert len(auto.drags) == 1


@pytest.mark.parametrize("kind,name", [(power.CAVERN, "雳涌之径"), (power.ORNAMENT, "浴火钢心")])
@pytest.mark.parametrize("recovery", ["confirmed", "unconfirmed", "failed", "exception"])
def test_supplement_recovers_context_without_repeating_exchange_or_losing_progress(monkeypatch, kind, name, recovery):
    config = SimpleNamespace(
        power_plan=[[kind, name, 2]], power_plan_keep=False, power_plan_continue=False,
        instance_names_challenge_count={kind: 1}, set_value=Mock(),
        use_reserved_trailblaze_power=True, use_fuel=False, borrow_enable=False, instance_team_enable=False,
    )
    nav = Mock()
    state = {"page": "guide3"}

    def select(_kind):
        state["page"] = "guide3"

    def enter(_kind, _name):
        assert state["page"] == "guide3"
        state["page"] = "instance"

    def fill(*_args, status, **_kwargs):
        state["page"] = "item-detail"
        if recovery == "exception":
            raise power.PowerError("合成补充异常")
        status.update(recovered=recovery != "unconfirmed",
                      failure=power.PowerError("合成清理异常") if recovery == "failed" else None)
        if recovery != "unconfirmed":
            state["page"] = "guide3"
        return 80

    for module in (power, ornament):
        monkeypatch.setattr(module, "cfg", config)
        monkeypatch.setattr(module, "screen", nav)
        monkeypatch.setattr(module, "auto", Mock(find_element=Mock(return_value=0)))
    category = Mock(side_effect=select)
    entry = Mock(side_effect=enter)
    exchange = Mock(side_effect=fill)
    balance = Mock(return_value=80 if recovery == "exception" else 40)
    monkeypatch.setattr(power, "_select_category", category)
    monkeypatch.setattr(power, "_enter_instance", entry)
    monkeypatch.setattr(power, "supplement", exchange)
    monkeypatch.setattr(power, "read_power", balance)
    monkeypatch.setattr(power, "save_reading", Mock())
    monkeypatch.setattr(power, "_start_challenge", Mock(return_value=(1, False)))
    monkeypatch.setattr(power, "_wait_battle", Mock())
    monkeypatch.setattr(power, "_exit_result", Mock(return_value="main"))
    monkeypatch.setattr(power, "_click_text", Mock(return_value=True))
    monkeypatch.setattr(power, "_set_challenge_waves", Mock())
    stock = Mock(return_value=0)
    monkeypatch.setattr(ornament, "read_immersifier_stock", stock)
    monkeypatch.setattr(ornament, "_start_challenge", Mock(return_value=True))

    assert power.run()
    assert category.call_count == (1 if recovery == "confirmed" else 2)
    entry.assert_called_once_with(kind, name)
    exchange.assert_called_once()
    balance.assert_called_once_with(*([ornament.INDEX_POWER] if kind == power.ORNAMENT else []))
    assert config.set_value.call_args_list == [call("power_plan", [[kind, name, 1]]), call("power_plan", [])]
    power.save_reading.assert_called_once_with(config, "overview_power", 0)
    if kind == power.ORNAMENT:
        stock.assert_called_once_with(ornament.auto, ornament.INDEX_IMMERSIFIERS)


@pytest.mark.parametrize("kind,name", [(power.CAVERN, "雳涌之径"), (power.ORNAMENT, "浴火钢心")])
def test_supplemented_balances_are_plain_ints_in_settlement_callbacks(monkeypatch, kind, name):
    config = SimpleNamespace(
        instance_names_challenge_count={}, use_reserved_trailblaze_power=True, use_fuel=False,
    )
    for module in (power, ornament):
        monkeypatch.setattr(module, "cfg", config)
        monkeypatch.setattr(module, "screen", Mock())
    monkeypatch.setattr(power, "_select_category", Mock())
    monkeypatch.setattr(power, "read_power", Mock(return_value=10))
    monkeypatch.setattr(ornament, "read_immersifier_stock", Mock(return_value=0))

    def fill(*_args, status, **_kwargs):
        status.update(recovered=True, failure=None)
        return 20

    exchange = Mock(side_effect=fill)
    monkeypatch.setattr(power, "supplement", exchange)
    settled = Mock()

    assert list(power._run_batches(kind, name, 1, [], on_settlement=settled)) == []
    settled.assert_called_once_with(0, 20)
    assert type(settled.call_args.args[1]) is int
    exchange.assert_called_once()


@pytest.mark.parametrize("error_type", power.FATAL_GAME_ERRORS, ids=lambda error_type: error_type.__name__)
def test_supplement_propagates_fatal_game_errors(monkeypatch, error_type):
    args = ("synthetic_failure", "合成补充错误") if error_type in (task_steps.AccountError, task_steps.AdbError) else ("合成补充错误",)
    error = error_type(*args)
    exchange = Mock(side_effect=error)
    monkeypatch.setattr(power, "supplement", exchange)

    with pytest.raises(error_type) as raised:
        power._supplement(40)
    assert raised.value is error
    exchange.assert_called_once()
