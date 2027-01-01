from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, call

import cv2
import numpy as np
import pytest
from PIL import Image, ImageDraw

from module.automation.input_base import begin_input_dispatch, guard_input_dispatch, observe_input_dispatch
from module.instance_limits import STAGNANT_SHADOW
from tasks.daily.tasks import Tasks
from tasks.daily.training import TrainingCards
from tasks.power import daily_refill, refill_amount, supplement
from tasks.power.daily_refill import DailyRefill, RECEIPT
from tasks.power.policy import PowerError


@pytest.mark.parametrize(("words", "values"), [
    (["累计消耗120点开拓力 +200 10/120"], {10}),
    (["累计消耗120点开拓力", "已击败敌人 3/20"], {None}),
    (["累计消耗120点开拓力 30/120 已领取"], {None}),
    (["累计消耗120点开拓力 30/120", "累计消耗120点开拓力 60/120"], {30, 60}),
    (["其他任务 +200 0/120"], set()),
])
def test_task_progress_belongs_to_a_single_card(words, values):
    reader = Tasks("./assets/config/task_mappings.json")
    for line in words:
        reader.parse_ocr([([(0, 0), (250, 0), (250, 14), (0, 14)], (line, .99))], require_status=True)
    assert reader.power_progress == values


def test_no_max_in_daily_mode_even_for_other_tasks():
    ui = Mock()
    cfg = SimpleNamespace(use_fuel=True, use_reserved_trailblaze_power=True, daily_refill_only=True)
    result = supplement.supplement(ui, Mock(), cfg, 7, Mock(), Mock(), return_screen="map")
    assert result == 7
    ui.find_element.assert_not_called()


def test_input_guard_runs_on_every_input_and_restores_on_error():
    check = Mock(side_effect=[None, PowerError("失焦")])
    report = Mock()
    with pytest.raises(PowerError), guard_input_dispatch(check), observe_input_dispatch(report):
        assert begin_input_dispatch(1)
        begin_input_dispatch(2)
    assert begin_input_dispatch(3)
    report.assert_called_once_with(1)
    assert check.call_count == 2


@pytest.fixture
def active(monkeypatch):
    from utils.registry import gameaccount
    from tasks.power.instance import Instance

    cfg = SimpleNamespace(game_path=__file__, instance_type=STAGNANT_SHADOW,
                          instance_names={STAGNANT_SHADOW: "副本甲"}, instance_names_challenge_count={STAGNANT_SHADOW: 4},
                          use_reserved_trailblaze_power=True, use_fuel=True, daily_refill_only=True,
                          refresh_hour=4, prefer_fuel_tickets=False, build_target_enable=False,
                          local_control_mode="foreground", power_plan=[])
    monkeypatch.setattr(daily_refill, "get_control_backend", lambda _: "local")
    session = Mock(run_id="this", record={"run_id": "this", "task": "routine"})
    session.update_record.side_effect = session.record.update
    monkeypatch.setattr(daily_refill.runs, "_current_session", session)
    monkeypatch.setattr(daily_refill.runs, "recent_runs", lambda _: [])
    monkeypatch.setattr(daily_refill.runs, "load_run", lambda _: session.record.copy())
    monkeypatch.setattr(gameaccount, "gamereg_uid", lambda _: 123456789)
    monkeypatch.setattr(daily_refill, "screen", Mock())
    monkeypatch.setattr(Instance, "prepare_instance", Mock(return_value=True))
    api = Mock()
    api.foreground.return_value = 5
    api.psutil.Process.return_value.exe.return_value = __file__
    return DailyRefill(cfg, "副本甲", api, SimpleNamespace(hwnd=5, pid=6), Mock(lost=False))


@pytest.mark.parametrize(("start", "used", "reserve", "expected", "batches"), [
    (37, 0, 23, [("后备开拓力", 7), ("后备开拓力", 0), ("燃料", 0)], [1, 1, 2]),
    (37, 0, 0, [("后备开拓力", 7), ("燃料", 7), ("后备开拓力", 7), ("燃料", 7)], [1, 2, 1]),
    (7, 90, 3, [("后备开拓力", 7), ("燃料", 7)], [1]),
    (7, 100, 50, [("后备开拓力", 7)], [1]),
    (120, 0, 50, [], [4]),
    (300, 10, 0, [], [4, 4, 2]),
    (226, 10, 0, [], [4, 3]),
    (226, 120, 0, [], [4, 3]),
    (37, None, 0, [], [1]),
    (7, 110, 0, [("后备开拓力", 7), ("燃料", 7)], [1]),
    (7, 120, 80, [], []),
    (7, None, 80, [], []),
])
def test_refill_only_for_remaining_daily_challenges(active, monkeypatch, start, used, reserve, expected, batches):
    status = dict(balance=start, used=used, reserve=reserve)
    sources, waves = [], []
    power = Mock()
    power.get.side_effect = lambda: status["balance"]
    monkeypatch.setattr(daily_refill, "_progress", lambda: status["used"])

    def fight(kind, name, *, planned_attempts, support):
        assert (kind, name) == (STAGNANT_SHADOW, "副本甲")
        waves.append(planned_attempts)
        assert 1 <= planned_attempts <= 4
        status["balance"] -= planned_attempts * 30
        if status["used"] is not None:
            status["used"] = min(120, status["used"] + planned_attempts * 30)
        return planned_attempts

    def use(guard, current, source, balance):
        assert 0 <= balance < 30 and status["used"] < 120
        sources.append((source, balance))
        value = 60 if source == "燃料" else (30 - balance if status["reserve"] >= 30 - balance else 0)
        status["balance"] += value
        if source != "燃料":
            status["reserve"] -= value
        return value

    power.process.side_effect = fight
    monkeypatch.setattr(refill_amount, "withdraw", use)
    active.run(power, None)
    assert sources == expected and waves == batches


@pytest.mark.parametrize("case", ["role", "missing", "progress", "stale", "lost", "session", "day", "save", "target"])
def test_do_not_redeem_when_checks_fail(active, monkeypatch, case):
    from tasks.reward.quest import Quest
    from utils.registry import gameaccount

    cards = TrainingCards({})
    if case != "missing":
        cards.power_used = 0
    monkeypatch.setattr(Quest, "scan", Mock(return_value=(100, cards, 0)))
    if case == "role":
        monkeypatch.setattr(gameaccount, "gamereg_uid", lambda _: 987654321)
    if case == "progress":
        monkeypatch.setattr(daily_refill, "_progress", Mock(side_effect=[10, 40]))
    if case == "lost":
        active.watch.lost = True
    if case == "session":
        monkeypatch.setattr(daily_refill.runs, "_current_session", None)
    if case == "day":
        active.day = "yesterday"
    if case == "save":
        monkeypatch.setattr(daily_refill.runs, "load_run", lambda _: None)
    if case == "target":
        active.config.instance_names[STAGNANT_SHADOW] = "副本乙"
    power = Mock()
    power.get.side_effect = [37, 38] if case == "stale" else [37, 37]
    use = Mock()
    monkeypatch.setattr(refill_amount, "withdraw", use)
    if case == "missing":
        power.get.side_effect = [7, 7]
        active.run(power, None)
    else:
        with pytest.raises(PowerError):
            active.run(power, None)
    power.process.assert_not_called()
    use.assert_not_called()


def test_pending_exchange_blocks_next_try(active, monkeypatch):
    active.record("pending", balance=7)
    monkeypatch.setattr(daily_refill.runs, "recent_runs", lambda _: [active.session.record])
    with pytest.raises(PowerError, match="尚未核实"):
        DailyRefill(active.config, active.name, active.api, active.window, active.watch)


def test_unconfirmed_reserve_never_uses_fuel(active, monkeypatch):
    use = Mock(return_value=3)
    monkeypatch.setattr(refill_amount, "withdraw", use)
    monkeypatch.setattr(daily_refill, "_progress", lambda: 0)
    power = Mock()
    power.get.return_value = 7
    with pytest.raises(PowerError, match="未核实"):
        active.run(power, None)
    use.assert_called_once_with(active, power, "后备开拓力", 7)
    power.process.assert_not_called()


def test_one_quantity_field_required():
    frame = Image.new("RGB", (1280, 720), "#eee")
    draw = ImageDraw.Draw(frame)
    with pytest.raises(PowerError):
        refill_amount._amount_field(frame, "后备开拓力")
    draw.rounded_rectangle((550, 368, 810, 402), radius=17, outline="#555")
    x, y, a, b = refill_amount._amount_field(frame, "后备开拓力")
    assert x < 640 < a and y < 383 < b
    draw.rounded_rectangle((550, 300, 810, 334), radius=17, outline="#555")
    with pytest.raises(PowerError):
        refill_amount._amount_field(frame, "后备开拓力")


@pytest.mark.parametrize(("source", "stock", "qty"), [("后备开拓力", 82, 23), ("后备开拓力", 23, 23), ("燃料", 7, 1)])
def test_no_max_and_verify_stock_before_and_after(active, monkeypatch, source, stock, qty):
    ui = Mock()
    order = refill_amount._Order(active, source, 7)
    assert order._stock(stock) and order.count == qty
    assert order.remaining == stock - qty
    order.click = Mock()
    monkeypatch.setattr(refill_amount, "_read_amount", Mock(side_effect=[
        (1, 11, 12), (qty, 11, 12), (qty, 11, 12)
    ]))
    assert order.amount_button(ui) == 12
    if source == "后备开拓力":
        order.click.assert_called_once_with(ui, 11)
        assert ui.press_key.call_args_list == [call(k, wait_time=0.05) for k in ["end", "backspace", *str(qty)]]
    else:
        order.click.assert_not_called()
        ui.press_key.assert_not_called()
    order.sent = True
    assert not order._stock(stock - qty)
    with pytest.raises(PowerError):
        order._stock(stock)


@pytest.mark.parametrize(("source", "text", "accepted"), [
    ("燃料", "消耗1燃料可兑换60开拓力", True),
    ("后备开拓力", "取出等量后备开拓力", True),
    ("燃料", "兑换60开拓力", False),
    ("燃料", "消耗50星琼可兑换60开拓力，还能兑换8次", False),
    ("燃料", "消耗10燃料可兑换60开拓力", False),
    ("燃料", "购买1燃料可兑换60开拓力", False),
    ("燃料", "消耗1燃料可兑换60开拓力，星琼不足", False),
    ("后备开拓力", "取出等量后备开拓力并兑换", False),
])
def test_method_must_identify_the_consumable(source, text, accepted):
    assert refill_amount._method_matches(source, text) is accepted


@pytest.mark.parametrize("case", ["covered", "late", "missing", "never_sent", "focus", "busy"])
def test_preflight_rejection_leaves_no_spending_receipt(active, case):
    order = refill_amount._Order(active, "燃料", 7)
    order._stock(1)
    ui = Mock(screenshot_age=.1)
    ui.input_handler.reports_dispatch = case != "missing"
    ui.calculate_click_position.return_value = (40, 20)
    active.api.gui.WindowFromPoint.return_value = 6 if case == "covered" else 5
    if case == "late":
        ui.screenshot_age = 5
    if case == "busy":
        ui.screenshot_age = None
    if case == "focus":
        active.watch.lost = True
    ui.click_element_with_pos.side_effect = lambda _: False if case == "never_sent" else begin_input_dispatch(0)
    with pytest.raises(PowerError):
        order.click(ui, 10, confirm=True)
    assert not order.sent and RECEIPT not in active.session.record


def fresh_amount(ui, source):
    ui._screenshot_seq += 1
    return 1, 11, 12


def test_dispatch_without_result_stays_pending(active, monkeypatch):
    monkeypatch.setattr(refill_amount, "_read_amount", fresh_amount)
    active.meter = 90
    order = refill_amount._Order(active, "燃料", 7)
    order._stock(1)
    ui = Mock(screenshot_age=.1)
    ui.input_handler.reports_dispatch = True
    ui.calculate_click_position.return_value = (40, 20)
    active.api.gui.WindowFromPoint.return_value = 5

    ui._screenshot_seq = 3

    def ambiguous(_):
        assert begin_input_dispatch(0)
        assert active.session.record[RECEIPT]["state"] == "pending"
        raise TimeoutError

    ui.click_element_with_pos.side_effect = ambiguous
    with pytest.raises(TimeoutError):
        order.click(ui, 10, confirm=True)
    assert order.sent and active.session.record[RECEIPT]["state"] == "pending"
    with pytest.raises(PowerError):
        order.click(ui, 10, confirm=True)


@pytest.mark.parametrize("source", ["燃料", "后备开拓力"])
@pytest.mark.parametrize("case", ["none", "paid_off_center", "center", "overlap"])
def test_last_item_needs_positive_inventory_evidence(monkeypatch, active, source, case):
    order = refill_amount._Order(active, source, 7)
    order._stock(1 if source == "燃料" else 23)
    order.sent = True
    ui = Mock()
    ui.take_screenshot.return_value = Image.new("RGB", (1280, 720)), 0, 1
    monkeypatch.setattr(refill_amount, "_text", lambda *_: "开拓力补充")
    jade = {"none": None, "paid_off_center": ((705, 310), (780, 387)), "center": ((602, 310), (678, 387))}
    template = "fuel" if source == "燃料" else "reserved_trailblaze_power"

    def visible_card(name, *_a, **_k):
        if case == "overlap":
            return None if template in name else jade["center"]
        return jade[case] if "stellar_jade" in name else None

    ui.find_element.side_effect = visible_card
    if case == "center":
        order.check_hidden(ui, "", template)
        assert order.verified and ui.take_screenshot.call_count == 2
    else:
        with pytest.raises(PowerError):
            order.check_hidden(ui, "", template)
        assert not order.verified
    ui.click_element_with_pos.assert_not_called()


@pytest.mark.parametrize("count", [1, 20, 22, 24, 30])
def test_reserve_rounding_is_not_an_acceptable_quantity(monkeypatch, active, count):
    order = refill_amount._Order(active, "后备开拓力", 7)
    order._stock(250)
    order.click = Mock()
    monkeypatch.setattr(refill_amount, "_read_amount", Mock(side_effect=[(1, 8, 9), (count, 8, 9)]))
    with pytest.raises(PowerError):
        order.amount_button(Mock())
    assert not order.sent


@pytest.mark.parametrize("first", ["three-cards-fuel-selected", "three-cards-reserve-selected"])
@pytest.mark.parametrize("last", ["two-cards-fuel-selected", "two-cards-jade-selected"])
def test_real_card_rows_have_one_fewer_slot(first, last):
    # 真实触屏裁片只验证卡片几何。两卡图是燃料和星琼，不能证明后备和星琼已到账。
    def row(scene, expected):
        with Image.open(Path("tests/fixtures/touch_power") / f"{scene}.png") as image:
            pixels = np.asarray(image.convert("RGB"))
        mask = (pixels.std(axis=2) > 7).astype(np.uint8)
        stats = cv2.connectedComponentsWithStats(mask)[2][1:]
        boxes = sorted(((int(x) + 470, int(y) + 268), (int(x + w) + 470, int(y + h) + 268))
                       for x, y, w, h, area in stats if area > 1000)
        assert len(boxes) == expected
        return refill_amount._card_row(1280, boxes[0], boxes[-1], boxes[1] if expected == 3 else None)

    three, two = row(first, 3), row(last, 2)
    assert three["centers"] == [528, 752, 640]
    assert two["centers"] == [584, 696]
    assert refill_amount._recentered(three, two)
    assert not refill_amount._recentered(three, row(first, 3))


@pytest.mark.parametrize("case", [
    "verified", "restart", "empty", "unsent", "occluded", "shifted", "jade_changed", "reserve_changed",
    "purchasable", "same_frame", "lost", "fuel_visible", "missing_receipt", "outdated_stock",
    "jitter_0", "jitter_1", "jitter_2", "jitter_5", "jitter_8", "jitter_25", "jitter_45",
    "wrong_row", "one_moved", "too_narrow", "no_widths",
])
def test_last_fuel_with_reserve_keeps_both_other_cards(monkeypatch, active, case):
    frame = Image.new("RGB", (1280, 720))
    active.meter = 90
    order = refill_amount._Order(active, "燃料", 7)
    ui = Mock(_screenshot_seq=0)
    ui.calculate_text_position.side_effect = lambda box, _: (box[0], box[2])
    ui.calculate_click_position.side_effect = lambda p: tuple((a + b) // 2 for a, b in zip(*p))
    active.api.gui.WindowFromPoint.return_value = active.window.hwnd
    after = False

    def take():
        if not after or case != "same_frame":
            ui._screenshot_seq += 1
        return frame, 0, 1

    def card(name, *_a, **_k):
        offset = 56 if after else 112
        if after and case.startswith("jitter_"):
            offset = 112 - int(case.split("_")[1])
        if "fuel" in name:
            if after and case != "fuel_visible":
                return None
            x = 640
        elif "reserved_trailblaze_power" in name:
            x = 640 - offset + (8 if case == "shifted" and ui._screenshot_seq == 4 else 0)
        else:
            x = 640 + (112 if after and case == "one_moved" else offset)
        y = 309 if after and case == "wrong_row" else 278
        radius = 28 if after and case == "too_narrow" else 48
        return (x - radius, y), (x + radius, y + 96)

    def text(_frame, box):
        if box[1] == 175:
            return "开拓力补充"
        if box[1] == 391:
            if after and case == "purchasable":
                return "消耗50星琼可兑换60开拓力"
            return "取出等量后备开拓力" if after else "消耗1燃料可兑换60开拓力"
        center = (box[0] + box[2]) // 2
        if center == 640:
            return "1"
        if center > 640:
            return "150" if after and case == "jade_changed" else "200"
        return "4" if after and case == "reserve_changed" else "3"

    ui.take_screenshot.side_effect = take
    ui.find_element.side_effect = card
    monkeypatch.setattr(refill_amount, "_text", text)
    monkeypatch.setattr(refill_amount, "_confirm", lambda *_: (8, 9))
    monkeypatch.setattr(refill_amount, "read_number", lambda *_a, **_k: 0 if case == "empty" else 1)
    crop = supplement._crop((604, 362, 72, 29))
    if case == "empty":
        assert order.select(ui, crop, 0) is None
        ui.click_element_with_pos.assert_not_called()
        return
    assert order.select(ui, crop, 1) == (8, 9)
    active.before_confirm("燃料", 7, 1, 1, lambda: None, neighbors=order.neighbors)
    if case == "unsent":
        with pytest.raises(PowerError):
            order.check_hidden(ui, "", "fuel")
        assert not order.verified
        return
    after = True
    if case == "restart":
        active.pending = active.session.record.pop(RECEIPT)
    if case == "missing_receipt":
        active.session.record.pop(RECEIPT)
    if case == "outdated_stock":
        active.session.record[RECEIPT]["stock"] = 3
    if case == "no_widths":
        active.session.record[RECEIPT]["neighbors"].pop("widths")
    if case == "occluded":
        active.api.gui.WindowFromPoint.side_effect = lambda p: 999 if p[0] == 640 else active.window.hwnd
    if case == "lost":
        active.watch.lost = True

    def probe(guard, check, *, verify):
        assert guard is active and verify
        check.check_hidden(ui, "", "fuel")

    monkeypatch.setattr(refill_amount, "_visit", probe)
    if case in ("verified", "restart"):
        refill_amount.verify_stock(active, "燃料", 7, 1, 1)
        assert ui._screenshot_seq == 4
    else:
        with pytest.raises(PowerError):
            refill_amount.verify_stock(active, "燃料", 7, 1, 1)
    ui.click_element_with_pos.assert_not_called()


@pytest.mark.parametrize(("reserve", "fuel", "enabled"), [(True, False, True), (False, True, True),
                                                          (True, True, True), (False, False, False)])
def test_default_task_dispatch(active, monkeypatch, reserve, fuel, enabled):
    from tasks.power import power

    cfg = active.config
    cfg.use_fuel = fuel
    cfg.use_reserved_trailblaze_power = reserve
    monkeypatch.setattr(power, "cfg", cfg)
    run = Mock()
    regular = Mock()
    monkeypatch.setattr(daily_refill, "run_daily_shadow", run)
    monkeypatch.setattr(power.Power, "process", regular)
    assert power.Power._run_impl(skip_weekly_cleanup=True, support="support")
    if enabled:
        run.assert_called_once_with(cfg, power.Power, "副本甲", "support")
        regular.assert_not_called()
    else:
        run.assert_not_called()
        regular.assert_called_once()


@pytest.mark.parametrize("failure", [None, "unknown_stock", "wrong_balance", "mismatch", "disabled", "payment"])
def test_exchange_dispatched_once_then_only_read_back(active, monkeypatch, failure):
    active.meter = 90
    power = Mock()
    power.get.return_value = 67 if failure != "wrong_balance" else 7
    ui = Mock(screenshot_age=.1)
    ui.input_handler.reports_dispatch = True
    ui.calculate_click_position.return_value = (40, 20)
    active.api.gui.WindowFromPoint.return_value = 5
    monkeypatch.setattr(refill_amount, "auto", ui)
    monkeypatch.setattr(refill_amount, "screen", Mock())
    ui._screenshot_seq = 3
    monkeypatch.setattr(refill_amount, "_read_amount", fresh_amount)
    monkeypatch.setattr(refill_amount, "_confirm", lambda *_: 9)
    monkeypatch.setattr(supplement, "_find_text", lambda *_a, **_k: True)
    method = "消耗50星琼可兑换60开拓力" if failure == "payment" else "消耗1燃料可兑换60开拓力"
    monkeypatch.setattr(refill_amount, "_text", Mock(side_effect=[method, "开拓力补充", "2"] * 2))
    stock = 2
    confirmations = []

    def read_stock(*_a, **_k):
        if failure == "unknown_stock" and confirmations:
            raise PowerError("未读取到库存")
        return stock

    def click(point):
        nonlocal stock
        assert begin_input_dispatch(0)
        if point == 12:
            assert active.session.record[RECEIPT]["state"] == "pending"
            confirmations.append(point)
            if failure != "mismatch":
                stock -= 1
            if failure == "disabled":
                active.config.use_fuel = False
        return True

    ui.click_element_with_pos.side_effect = click
    ui.screenshot.width = 1280
    ui.take_screenshot.return_value = Image.new("RGB", (1280, 720)), 0, 1
    ui.find_element.return_value = ((475, 290), (550, 365))
    monkeypatch.setattr(supplement, "read_number", read_stock)
    monkeypatch.setattr(refill_amount, "read_number", read_stock)
    if failure:
        with pytest.raises(PowerError):
            refill_amount.withdraw(active, power, "燃料", 7)
    else:
        assert refill_amount.withdraw(active, power, "燃料", 7) == 60
    if failure != "payment":
        assert active.session.record[RECEIPT]["state"] == "pending"
    assert confirmations == ([] if failure == "payment" else [12])


@pytest.mark.parametrize("stock", [0, 3, 22, 23, 24, 500])
@pytest.mark.parametrize("use_fuel", [False, True])
def test_never_spend_an_unusable_remainder(active, monkeypatch, stock, use_fuel):
    active.config.use_fuel = use_fuel
    active.sources = (True, use_fuel)
    spent = []
    balance = 7
    power = Mock()
    power.get.side_effect = lambda: balance
    monkeypatch.setattr(daily_refill, "_progress", lambda: 90)

    def use(guard, _power, source, before):
        nonlocal balance
        order = refill_amount._Order(guard, source, before)
        if not order._stock(stock if source == "后备开拓力" else 1):
            return 0
        spent.append((source, order.count))
        amount = order.count if source == "后备开拓力" else 60
        balance += amount
        return amount

    monkeypatch.setattr(refill_amount, "withdraw", use)
    assert active.refill(power, 90, 7) == (30 if stock >= 23 else 67 if use_fuel else 7)
    assert spent == ([("后备开拓力", 23)] if stock >= 23 else [("燃料", 1)] if use_fuel else [])


@pytest.mark.parametrize("source", ["后备开拓力", "燃料"])
@pytest.mark.parametrize("case", ["settled", "full", "wrong_stock", "no_credit", "changed", "next_day"])
def test_previous_unconfirmed_refill_only_reconciles_with_credit_and_inventory(active, monkeypatch, source, case):
    reserve = source == "后备开拓力"
    count, stock, balance = (23, 42, 30) if reserve else (1, 3, 67)
    active.record("pending", source=source, balance=7, count=count, stock=stock, used=90)
    original = active.session.record.pop(RECEIPT)
    if case == "next_day":
        original["at"] -= 24 * 60 * 60
        original["day"] = daily_refill._day(active.config, original["at"])
    monkeypatch.setattr(daily_refill.runs, "recent_runs", lambda _: [{RECEIPT: original}])
    active.pending = active.previous_order()
    if case == "next_day":
        assert active.pending == original
        return
    if case == "no_credit":
        balance = 7
    used = None if case == "full" else 90
    monkeypatch.setattr(daily_refill, "_progress", lambda: used)
    power = Mock()
    power.get.side_effect = lambda: balance
    verify = Mock()
    monkeypatch.setattr(refill_amount, "verify_stock", verify)
    withdraw = Mock()
    monkeypatch.setattr(refill_amount, "withdraw", withdraw)
    if case == "wrong_stock":
        verify.side_effect = PowerError("库存未变")
    if case == "changed":
        power.get.side_effect = [balance, balance, balance + 1, balance + 1]

    def finish(kind, name, planned_attempts, *, support):
        nonlocal balance, used
        assert planned_attempts == 1
        assert active.session.record[RECEIPT]["recovered"]["id"] == original["id"]
        balance -= 30
        used = 120
        return 1

    power.process.side_effect = finish
    if case in ("full", "settled"):
        active.run(power, None)
        verify.assert_called_once_with(active, source, 7, stock, count)
        assert active.previous_order() is None
        assert power.process.call_count == (0 if case == "full" else 1)
    else:
        with pytest.raises(PowerError):
            active.run(power, None)
        power.process.assert_not_called()
        assert active.previous_order() == original
    assert original["state"] == "pending"
    withdraw.assert_not_called()


def test_focus_loss_before_actual_dispatch_restores_previous_receipt(active):
    active.meter = 90
    active.record("settled", used=90)
    old = active.session.record[RECEIPT]
    ui = Mock(screenshot_age=.1)
    ui.input_handler.reports_dispatch = True
    ui.calculate_click_position.return_value = (30, 20)
    active.api.gui.WindowFromPoint.side_effect = [5, 6]
    ui.click_element_with_pos.side_effect = lambda _: begin_input_dispatch(0)
    order = refill_amount._Order(active, "燃料", 7)
    order._stock(3)
    with pytest.raises(PowerError):
        order.click(ui, 10, confirm=True)
    assert not order.sent and active.session.record[RECEIPT] == old


@pytest.mark.parametrize("case", ["plan", "build", "other", "background", "ticket", "power", "workflow", "cloud"])
def test_other_entries_keep_the_balance_without_using_max(active, monkeypatch, case):
    from tasks.power import power

    cfg = active.config
    if case == "plan":
        cfg.power_plan = [[STAGNANT_SHADOW, "副本甲", 1]]
        cfg.power_plan_continue = True
    elif case == "build":
        cfg.build_target_enable = True
        monkeypatch.setattr(power, "BuildTarget", SimpleNamespace(get_target_instance=lambda: (STAGNANT_SHADOW, "乙")))
    elif case == "other":
        cfg.instance_type = "其他"
        cfg.instance_names["其他"] = "乙"
    elif case == "background":
        cfg.local_control_mode = "background"
    elif case == "ticket":
        cfg.prefer_fuel_tickets = True
    elif case == "cloud":
        monkeypatch.setattr(daily_refill, "get_control_backend", lambda _: "cloud")
    else:
        active.session.record["task"] = case
    ui = Mock()
    legacy = Mock()
    exchange = Mock()
    monkeypatch.setattr(power, "cfg", cfg)
    monkeypatch.setattr(supplement, "_prepare_exchange", legacy)
    monkeypatch.setattr(refill_amount, "withdraw", exchange)

    def normal(*_args, **_kwargs):
        return supplement.supplement(ui, Mock(), cfg, 37, Mock(), Mock(), return_screen="map", desktop=True)

    process = Mock(side_effect=normal)
    plan = Mock(side_effect=normal)
    monkeypatch.setattr(power.Power, "process", process)
    monkeypatch.setattr(power.Power, "execute_power_plan", plan)
    assert power.Power._run_impl(skip_weekly_cleanup=True, support="support")
    assert plan.call_count == (1 if case == "plan" else 0)
    process.assert_called_once()
    ui.find_element.assert_not_called()
    legacy.assert_not_called()
    exchange.assert_not_called()


@pytest.mark.parametrize("source", ["后备开拓力", "燃料"])
@pytest.mark.parametrize("case", [
    "stale", "sufficient", "full", "arrived", "wrong_stock", "uncertain", "other_role",
    "switch_role", "settled_yesterday", "unknown_time", "old_challenge", "interrupted",
])
def test_rollover_keeps_unsettled_refill_but_resets_training(active, monkeypatch, source, case):
    from utils.registry import gameaccount

    class Clock(datetime):
        @classmethod
        def now(cls):
            return now

    now = datetime(2026, 1, 3, 3, 59, 58)
    monkeypatch.setattr(daily_refill, "datetime", Clock)
    monkeypatch.setattr(daily_refill, "time", lambda: now.timestamp())
    active.day = daily_refill._day(active.config)
    count = 23 if source == "后备开拓力" else 1
    active.record("pending", source=source, balance=7, stock=count, count=count, used=90)
    original = active.session.record.pop(RECEIPT)
    assert original["day"] == "2026-01-02"

    now = datetime(2026, 1, 3, 4, 0, 3)
    active.day = daily_refill._day(active.config)
    assert active.day == "2026-01-03"
    if case == "old_challenge":
        original.pop("source")
    if case == "settled_yesterday":
        original["state"] = "settled"
    if case == "other_role":
        original["role"] = "other"
    if case == "unknown_time":
        original["at"] = None
    history = [{RECEIPT: original}]
    monkeypatch.setattr(daily_refill.runs, "recent_runs", lambda _: history)
    if case == "old_challenge":
        with pytest.raises(PowerError, match="尚未核实"):
            active.previous_order()
        assert active.session.record[RECEIPT]["unresolved_challenge"] == original
        return
    active.pending = active.previous_order()
    if case in ("settled_yesterday", "other_role"):
        assert active.pending is None
        return
    assert active.pending == original
    if case == "switch_role":
        monkeypatch.setattr(gameaccount, "gamereg_uid", lambda _: 987654321)
    credited = 30 if source == "后备开拓力" else 67
    balance = 37 if case == "sufficient" else 7 if case in ("stale", "unknown_time") else credited
    used = None if case == "full" else 0
    verify, withdraw = Mock(), Mock(return_value=0)
    if case == "wrong_stock":
        verify.side_effect = refill_amount.InventoryMismatch("库存未扣")
    elif case == "uncertain":
        verify.side_effect = PowerError("库存识别不确定")
    monkeypatch.setattr(refill_amount, "verify_stock", verify)
    monkeypatch.setattr(refill_amount, "withdraw", withdraw)
    monkeypatch.setattr(daily_refill, "_progress", lambda: used)
    power = Mock()
    power.get.side_effect = lambda: balance

    def fight(*_args, planned_attempts, **_kwargs):
        nonlocal balance, used
        assert planned_attempts == balance // 30
        balance -= planned_attempts * 30
        used += planned_attempts * 30
        if case == "interrupted":
            raise PowerError("战斗未决")
        return planned_attempts

    power.process.side_effect = fight
    if case in ("uncertain", "switch_role", "unknown_time", "interrupted"):
        with pytest.raises(PowerError):
            active.run(power, None)
        withdraw.assert_not_called()
        if case != "interrupted":
            power.process.assert_not_called()
        return
    active.run(power, None)
    if case in ("arrived", "full"):
        verify.assert_called_once_with(active, source, 7, count, count)
        assert active.previous_order() is None
        recovered = active.session.record[RECEIPT]["recovered"]
        assert (recovered["day"], recovered["id"]) == (original["day"], original["id"])
        if case == "full":
            power.process.assert_not_called()
            withdraw.assert_not_called()
        else:
            assert power.process.call_count == 1
    else:
        assert power.process.call_count == (0 if case == "stale" else 1)
        withdraw.assert_not_called()
        history.clear()
        assert active.previous_order() == original
        history.append({RECEIPT: {**original, "balance": 6}})
        with pytest.raises(PowerError):
            active.previous_order()
    assert original["state"] == "pending"


@pytest.mark.parametrize("before,after,second", [
    (90, 120, 7), (90, None, 7), (90, 90, 7), (90, None, 37),
    (90, 120, 37), (60, None, 7), (60, 60, 7), (None, None, 7),
])
def test_lower_training_reading_cannot_trigger_another_refill(active, monkeypatch, before, after, second):
    state = SimpleNamespace(balance=37, used=before)
    power, withdraw = Mock(), Mock(return_value=0)
    power.get.side_effect = lambda: state.balance
    monkeypatch.setattr(daily_refill, "_progress", lambda: state.used)
    monkeypatch.setattr(refill_amount, "withdraw", withdraw)

    def fight(*_a, planned_attempts, **_kw):
        assert planned_attempts == 1
        state.balance -= 30
        state.used = after
        return 1

    power.process.side_effect = fight
    active.run(power, None)
    order = active.session.record.pop(RECEIPT)
    assert order["minimum_used"] == min(120, (before or 0) + 30)
    if before is not None and after != order["minimum_used"]:
        assert order["state"] == "progress_pending"
    monkeypatch.setattr(daily_refill.runs, "recent_runs", lambda _: [{RECEIPT: order}])
    second_run = DailyRefill(active.config, active.name, active.api, active.window, active.watch)
    state.balance, state.used = second, before or 0
    second_run.run(power, None)
    assert power.process.call_count == (2 if second >= 30 else 1)
    withdraw.assert_not_called()


@pytest.mark.parametrize("case", ["lost", "stale_balance", "missing_result", "missing_power"])
def test_unsettled_challenge_blocks_replay_even_if_training_is_low(active, monkeypatch, case):
    power, withdraw = Mock(), Mock()
    power.get.side_effect = [37, 37, 37, 37] if case != "missing_power" else [37, 37, None]
    monkeypatch.setattr(daily_refill, "_progress", lambda: 90)
    monkeypatch.setattr(refill_amount, "withdraw", withdraw)
    power.process.return_value = None if case == "missing_result" else 1
    if case == "lost":
        power.process.side_effect = PowerError("结算窗口消失")
    with pytest.raises(PowerError):
        active.run(power, None)
    old = active.session.record.pop(RECEIPT)
    assert old["state"] == "pending" and old["waves"] == 1
    monkeypatch.setattr(daily_refill.runs, "recent_runs", lambda _: [{RECEIPT: old}])
    with pytest.raises(PowerError):
        DailyRefill(active.config, active.name, active.api, active.window, active.watch)
    assert power.process.call_count == 1
    withdraw.assert_not_called()


@pytest.mark.parametrize("step", [1, 2])
@pytest.mark.parametrize("case", ["paused", "resumed", "stopped", "source_off", "power_off", "late", "lost"])
def test_interrupted_confirmation_does_not_reuse_the_old_point(active, monkeypatch, step, case):
    from utils.pause import RunStopRequested

    sent, count = [], 0
    ctl = SimpleNamespace(is_paused=lambda: False, paused_seconds=active.paused_seconds, check_stop=Mock())
    ui = Mock(screenshot_age=.1)
    ui.input_handler.reports_dispatch = True
    ui.calculate_click_position.return_value = (40, 20)
    active.api.gui.WindowFromPoint.return_value = active.window.hwnd
    active.meter = 90

    def dispatch(point):
        if begin_input_dispatch(0):
            sent.append(point)
        return True

    def checkpoint():
        nonlocal count
        count += 1
        if count != step:
            return
        if case == "paused":
            ctl.is_paused = lambda: True
        elif case == "resumed":
            ctl.paused_seconds += .1
        elif case == "stopped":
            ctl.check_stop.side_effect = RunStopRequested()
        elif case == "source_off":
            active.config.use_fuel = False
        elif case == "power_off":
            active.config.power_enable = False
        elif case == "late":
            ui.screenshot_age = 2.1
        else:
            active.watch.lost = True

    ui.click_element_with_pos.side_effect = dispatch
    ctl.checkpoint = checkpoint
    monkeypatch.setattr(supplement, "pause_ctl", ctl)
    monkeypatch.setattr(daily_refill, "pause_ctl", ctl)
    order = refill_amount._Order(active, "燃料", 7)
    order._stock(1)
    with guard_input_dispatch(active.check), pytest.raises(RunStopRequested if case == "stopped" else PowerError):
        order.click(ui, (40, 20), confirm=True)
    assert not order.sent and not sent and count == step
    assert active.session.record.get(RECEIPT) is None


@pytest.mark.parametrize("balance", [7, 37, 226])
@pytest.mark.parametrize("end", ["2026-01-03T03:59:59+08:00", "2026-01-03T04:00:03+08:00", None])
def test_old_challenge_requires_a_result_before_another_use(active, monkeypatch, end, balance):
    active.record("pending", used=90, balance=37, waves=1)
    order = active.session.record.pop(RECEIPT)
    order.update(day="2026-01-02", at=datetime(2026, 1, 3, 3, 59, 58).timestamp())
    history = [{"ended_at": end, RECEIPT: order}]
    monkeypatch.setattr(daily_refill, "_day", lambda *_: "2026-01-03")
    monkeypatch.setattr(daily_refill.runs, "recent_runs", lambda _: history)
    monkeypatch.setattr(daily_refill, "_progress", lambda: 0)
    withdraw, power = Mock(), Mock()
    power.get.return_value = balance
    monkeypatch.setattr(refill_amount, "withdraw", withdraw)
    for _ in range(2):
        with pytest.raises(PowerError, match="尚未核实"):
            DailyRefill(active.config, active.name, active.api, active.window, active.watch).run(power, None)
        # 即使最早的历史轮转，也必须保留原始未决单。
        history[:] = [{RECEIPT: active.session.record.pop(RECEIPT)}]
        assert history[0][RECEIPT]["unresolved_challenge"] == order
    withdraw.assert_not_called()
    power.process.assert_not_called()


@pytest.mark.parametrize("source", ["后备开拓力", "燃料"])
@pytest.mark.parametrize("change", [
    "paid", "source", "mixed", "count", "button", "buy", "frame", "old", "covered", "none",
    "insufficient", "additional", "coins", "negative", "verb",
])
def test_recheck_after_persisting_the_order(active, monkeypatch, source, change):
    ui = Mock(screenshot_age=.15, _screenshot_seq=31)
    ui.input_handler.reports_dispatch = True
    ui.calculate_click_position.side_effect = lambda point: point
    active.api.gui.WindowFromPoint.return_value = 5
    active.meter = 90
    order = refill_amount._Order(active, source, 7)
    assert order._stock(25)
    sent = []
    frame = Image.new("RGB", (1280, 720), "#eee")
    ImageDraw.Draw(frame).rounded_rectangle((550, 368, 810, 402), radius=17, outline="#555")
    ui.calculate_text_position.side_effect = lambda box, _: box[0]
    left, top, _, _ = refill_amount._rect(frame, refill_amount.CONFIRM)
    initial = (left + 10, top + 3)

    def dispatch(point):
        if begin_input_dispatch(0):
            sent.append(point)
        return True

    def fresh():
        assert active.session.record[RECEIPT]["state"] == "pending"
        if change != "frame":
            ui._screenshot_seq += 1
        if change == "old":
            ui.screenshot_age = 2.1
        if change == "covered":
            active.api.gui.WindowFromPoint.return_value = 6
        return frame.copy(), None, None

    def words(text, x=10):
        return [([(x, 3), (x + 8, 3), (x + 8, 10), (x, 10)], (text, .99))]

    ui.click_element_with_pos.side_effect = dispatch
    ui.take_screenshot.side_effect = fresh
    ocr = Mock()
    monkeypatch.setattr(refill_amount, "ocr", ocr)
    other = "后备开拓力" if source == "燃料" else "燃料"
    title = {
        "paid": "使用星琼兑换" + source, "source": other, "mixed": other + source,
        "insufficient": f"使用{source}不足，是否消耗50兑换", "additional": f"{source}额外消耗50",
        "coins": f"使用代币兑换{source}", "negative": f"取消使用{source}",
        "verb": "取出后备开拓力" if source == "后备开拓力" else "使用燃料",
    }.get(change, source)
    ocr.recognize_multi_lines.side_effect = [
        words(title), words(str(order.count + (change == "count"))),
        words("购买" if change == "buy" else "确认", x=11 if change == "button" else 10),
    ]
    if change in ("none", "verb"):
        order.click(ui, initial, confirm=True)
        assert sent == [initial] and order.sent
        return
    with pytest.raises(PowerError):
        order.click(ui, initial, confirm=True)
    ui.take_screenshot.assert_called_once_with()
    assert not sent and not order.sent and active.session.record.get(RECEIPT) is None


@pytest.mark.parametrize("source", ["后备开拓力", "燃料"])
@pytest.mark.parametrize("case", [
    "low", "tick", "partial", "hidden", "unknown", "full", "spent", "recovered", "natural", "other", "new_day",
])
def test_credited_balance_must_agree_with_training(active, monkeypatch, source, case):
    amount = 23 if source == "后备开拓力" else 60
    used = 10 if case in ("spent", "partial") else 90
    active.record("settled", source=source, used=used, amount=amount, before=7, after=7 + amount)
    receipt = active.session.record.pop(RECEIPT)
    balance = 8 if case == "tick" else 7
    current = used
    if case == "spent":
        current += amount
    if case == "partial":
        current += amount - 1
    if case == "full":
        current = 120
    if case == "hidden":
        current = None
    if case == "unknown":
        receipt.pop("used")
    if case == "other":
        receipt["role"] = "other"
    if case == "new_day":
        receipt["day"] = "previous"
    if case == "natural":
        balance = 37
    if case == "recovered":
        balance += amount
    monkeypatch.setattr(daily_refill.runs, "recent_runs", lambda _: [{RECEIPT: receipt}])
    monkeypatch.setattr(daily_refill, "_progress", lambda: current)
    withdraw, power = Mock(return_value=0), Mock()
    monkeypatch.setattr(refill_amount, "withdraw", withdraw)
    power.get.side_effect = lambda: balance

    def fight(*args, planned_attempts, **kwargs):
        nonlocal balance, current
        balance -= 30 * planned_attempts
        current = min(120, current + 30 * planned_attempts)
        return planned_attempts

    power.process.side_effect = fight
    trial = DailyRefill(active.config, active.name, active.api, active.window, active.watch)
    trial.run(power, None)
    assert power.process.call_count == (1 if case in ("natural", "recovered") else 0)
    if case in ("spent", "other", "new_day"):
        assert withdraw.call_count == 2
    else:
        withdraw.assert_not_called()
    if case == "low":
        # 不用人工清账。稍后真实进度补齐或余额恢复，原任务仍能按实读推进。
        balance = 7 + amount
        assert trial.read(power) == (used, balance)
