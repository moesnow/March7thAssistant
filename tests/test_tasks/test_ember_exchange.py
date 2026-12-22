from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from tasks.base import task_steps
from tasks.daily import ember_exchange
from tasks.daily.ember_exchange import EmberExchange
from utils import wait
from utils.pause import RunStopRequested


@pytest.mark.parametrize(
    ("entry_pages", "animation_exit", "fault", "expected_inputs"),
    [
        pytest.param(["legacy"], None, None, ["商店", "兑换商店", "余烬兑换"], id="legacy-shop"),
        pytest.param(["recommended"], None, None, ["商店", "常驻商店", "兑换商店", "余烬兑换"], id="new-shop"),
        pytest.param(["recommended"], None, "frame", ["商店", "常驻商店", "兑换商店", "余烬兑换"], id="transient-frame"),
        pytest.param(["animation"], "recommended", None,
                     ["商店", "esc", "常驻商店", "兑换商店", "余烬兑换"], id="esc-reveals-shop"),
        pytest.param(["animation", "recommended"], "menu", None,
                     ["商店", "esc", "商店", "常驻商店", "兑换商店", "余烬兑换"], id="esc-returns-to-menu"),
        pytest.param(["menu", "recommended"], None, None,
                     ["商店", "商店", "常驻商店", "兑换商店", "余烬兑换"], id="click-missed"),
        pytest.param(["animation"] * 3, "menu", "unavailable", ["商店", "esc"] * 3, id="entry-budget-exhausted"),
        pytest.param(["animation"], None, "stop", ["商店"], id="user-stop"),
    ],
)
def test_ember_exchange_shop_navigation(monkeypatch, entry_pages, animation_exit, fault, expected_inputs):
    page = "menu"
    inputs = []
    pages_after_click = iter(entry_pages)
    screen = SimpleNamespace(current_screen=None)
    time_now = 0.0
    frame_failed = False
    stop_requested = False
    texts = {
        "menu": {"商店"},
        "recommended": {"常驻商店"},
        "regular": {"常驻商店", "兑换商店"},
        "exchange": {"兑换商店", "余烬兑换"},
        "legacy": {"兑换商店"},
        "legacy_tabs": {"兑换商店", "余烬兑换"},
    }

    def sleep(seconds):
        nonlocal time_now
        time_now += seconds

    def check_screen(target, **kwargs):
        if page == target:
            screen.current_screen = target
            return True
        return False

    def change_to_main(target, **kwargs):
        nonlocal page
        assert target == "main"
        page = "main"

    def check_stop():
        if stop_requested:
            raise RunStopRequested()

    def find_element(target, kind, *args, **kwargs):
        nonlocal frame_failed, stop_requested
        if kind == "image":
            assert target == EmberExchange.UNDERLINED_EMBER_TAB_IMAGE
            return page == "ember"
        if target == EmberExchange.SHOP_ENTRY_TEXTS and fault == "frame" and not frame_failed:
            frame_failed = True
            raise RuntimeError("截图暂时不可用")
        if page == "animation" and fault == "stop":
            stop_requested = True
            check_stop()
        targets = (target,) if isinstance(target, str) else target
        return next((text for text in targets if text in texts.get(page, ())), None)

    def click(text):
        nonlocal page
        inputs.append(text)
        if text == "商店":
            page = next(pages_after_click)
        elif text == "常驻商店":
            page = "regular"
        elif text == "兑换商店":
            page = "legacy_tabs" if page == "legacy" else "exchange"
        elif text == "余烬兑换":
            page = "legacy_ember" if page == "legacy_tabs" else "ember"
        # 输入返回失败时，仍以随后画面反映的实际变化为准。
        return False

    def press_key(key):
        nonlocal page
        assert key == "esc"
        inputs.append(key)
        page = animation_exit if page == "animation" else "menu"

    def purchase(item):
        assert page in {"ember", "legacy_ember"}
        assert inputs == expected_inputs
        return EmberExchange.RESULT_SUCCESS

    clock = SimpleNamespace(monotonic=lambda: time_now, sleep=sleep)
    monkeypatch.setattr(ember_exchange, "time", clock)
    monkeypatch.setattr(wait, "time", clock)
    screen.check_screen = check_screen
    screen.change_to = Mock(side_effect=change_to_main)
    monkeypatch.setattr(ember_exchange, "screen", screen)
    monkeypatch.setattr(task_steps, "screen", screen)
    monkeypatch.setattr(ember_exchange, "pause_ctl", SimpleNamespace(check_stop=check_stop))
    monkeypatch.setattr(ember_exchange, "auto", SimpleNamespace(
        find_element=find_element, click_element_with_pos=click, press_key=press_key, take_screenshot=Mock(),
        is_rgb_ratio_above_threshold=lambda *args, **kwargs: page == "legacy_ember",
    ))

    item = EmberExchange.ITEMS[0]
    cfg = SimpleNamespace(get_value={item.enable_key: True}.get, save_timestamp=Mock(), refresh_hour=4)
    monkeypatch.setattr(ember_exchange, "cfg", cfg)
    monkeypatch.setattr(ember_exchange.Date, "is_next_month_x_am", Mock(return_value=True))
    purchase_item = Mock(side_effect=purchase)
    monkeypatch.setattr(EmberExchange, "_purchase_item", purchase_item)
    next_step = Mock(return_value=True)
    steps = [("余烬兑换", EmberExchange.start), ("后续日常任务", next_step)]

    if fault == "stop":
        with pytest.raises(RunStopRequested):
            task_steps.run_steps(steps)
        assert inputs == expected_inputs
        screen.change_to.assert_not_called()
        next_step.assert_not_called()
        purchase_item.assert_not_called()
        cfg.save_timestamp.assert_not_called()
    elif fault == "unavailable":
        assert task_steps.run_steps(steps) is False
        assert inputs == expected_inputs
        assert time_now < 60
        assert page == "main"
        next_step.assert_called_once_with()
        purchase_item.assert_not_called()
        cfg.save_timestamp.assert_not_called()
    else:
        assert task_steps.run_steps(steps) is True
        assert page == "main"
        next_step.assert_called_once_with()
        purchase_item.assert_called_once_with(item)
        cfg.save_timestamp.assert_called_once_with(item.timestamp_key)


def _ocr_box(text):
    return ([(1072, 598), (1195, 598), (1195, 619), (1072, 619)], (text, 0.999))


@pytest.mark.parametrize(
    ("texts", "max_quantity", "expected"),
    [
        (["兑换数量：1"], 5, 1),
        (["兑换数量: 5"], 5, 5),
        (["兑换数量：", "3"], 5, 3),
        (["数量：2"], 2, 2),
        (["兑換数里：4"], 5, 4),
        (["3"], 5, 3),
        (["兑换数量：11"], 5, None),
        (["兑换数量：0"], 5, None),
        (["兑换数量："], 5, None),
        ([], 5, None),
    ],
)
def test_ember_exchange_extract_purchase_quantity(texts, max_quantity, expected):
    assert EmberExchange._extract_purchase_quantity(texts, max_quantity=max_quantity) == expected


def test_ember_exchange_plus_click_retries_and_recovers(monkeypatch):
    # 初始为 1；第 1 次点击成功到 2；第 2 次点击漏点停留在 2；第 3 次（重试 1）延迟到第二次核对才显示 3；
    # 第 4 次点击返回 False 但画面涨到 4；第 5 次点击到 5。
    quantity = 1
    clicks = 0
    pending_delayed_quantity = None
    ocr_reads_after_click = 0

    fake_auto = SimpleNamespace(ocr_result=[])

    def find_element(target, kind, *args, **kwargs):
        assert target == EmberExchange.PLUS_BUTTON_IMAGE
        assert kind == "image"
        return ((1357, 620), (1392, 644))

    def click_with_pos(pos):
        nonlocal quantity, clicks, pending_delayed_quantity, ocr_reads_after_click
        clicks += 1
        ocr_reads_after_click = 0
        if clicks == 1:
            quantity = 2
            return True
        if clicks == 2:
            # 模拟点击发出但游戏未响应
            return True
        if clicks == 3:
            # 模拟画面稍慢，第二次读取时才更新到 3
            pending_delayed_quantity = 3
            return True
        if clicks == 4:
            # 模拟输入返回 False，但画面实际已涨到 4
            quantity = 4
            return False
        quantity = 5
        return True

    def take_screenshot(crop):
        assert crop == EmberExchange.PURCHASE_QUANTITY_CROP

    def perform_ocr():
        nonlocal quantity, pending_delayed_quantity, ocr_reads_after_click
        ocr_reads_after_click += 1
        if pending_delayed_quantity is not None and ocr_reads_after_click >= 2:
            quantity = pending_delayed_quantity
            pending_delayed_quantity = None
        fake_auto.ocr_result = [_ocr_box(f"兑换数量：{quantity}")]

    fake_auto.find_element = find_element
    fake_auto.click_element_with_pos = click_with_pos
    fake_auto.take_screenshot = take_screenshot
    fake_auto.perform_ocr = perform_ocr

    warnings = []
    infos = []
    monkeypatch.setattr(ember_exchange, "auto", fake_auto)
    monkeypatch.setattr(ember_exchange, "time", SimpleNamespace(sleep=lambda _: None))
    monkeypatch.setattr(ember_exchange, "log", SimpleNamespace(
        info=infos.append, warning=warnings.append, debug=lambda _: None,
    ))

    assert EmberExchange._increase_purchase_quantity("星轨专票", 5) is True
    assert quantity == 5
    assert clicks == 5
    assert any("准备重试（1/3）" in message for message in warnings)
    assert any("重试点击加号成功" in message for message in infos)


def test_ember_exchange_plus_click_retry_exhausted_continues_purchase(monkeypatch):
    # 模拟余烬不足或界面卡住：数量最高只能到 2（目标 5），超过 3 次重试后记录日志并继续点击确认完成原流程。
    quantity = 1
    plus_clicks = 0
    confirm_clicked = False

    fake_auto = SimpleNamespace(ocr_result=[])

    def find_element(target, kind, *args, **kwargs):
        if target == EmberExchange.PLUS_BUTTON_IMAGE:
            return ((1357, 620), (1392, 644))
        if target == "./assets/images/zh_CN/base/confirm.png":
            return ((1100, 720), (1220, 760))
        return None

    def click_with_pos(pos):
        nonlocal quantity, plus_clicks
        if pos == ((1357, 620), (1392, 644)):
            plus_clicks += 1
            quantity = min(quantity + 1, 2)
        return True

    def click_element(target, kind, *args, **kwargs):
        nonlocal confirm_clicked
        if target == "./assets/images/zh_CN/base/confirm.png":
            confirm_clicked = True
            return True
        return False

    def perform_ocr():
        fake_auto.ocr_result = [_ocr_box(f"兑换数量：{quantity}")]

    fake_auto.find_element = find_element
    fake_auto.click_element_with_pos = click_with_pos
    fake_auto.click_element = click_element
    fake_auto.take_screenshot = Mock()
    fake_auto.perform_ocr = perform_ocr

    warnings = []
    monkeypatch.setattr(ember_exchange, "auto", fake_auto)
    monkeypatch.setattr(ember_exchange, "time", SimpleNamespace(sleep=lambda _: None, time=lambda: 0.0))
    monkeypatch.setattr(ember_exchange, "log", SimpleNamespace(
        info=lambda _: None, warning=warnings.append, debug=lambda _: None,
    ))
    monkeypatch.setattr(EmberExchange, "_find_purchasable_item", Mock(return_value={
        "status": EmberExchange.RESULT_SUCCESS,
        "remaining_count": 5,
        "total_count": 5,
        "absolute_box": ((384, 394), (484, 428)),
    }))
    monkeypatch.setattr(EmberExchange, "_wait_for_purchase_dialog", Mock(return_value=True))
    close_popup = Mock(return_value=True)
    monkeypatch.setattr(EmberExchange, "_close_success_popup", close_popup)
    close_dialog = Mock()
    monkeypatch.setattr(EmberExchange, "_close_current_dialog", close_dialog)

    result = EmberExchange._purchase_item(EmberExchange.ITEMS[0])

    assert result == EmberExchange.RESULT_SUCCESS
    # 1->2 用 1 次，2->3 尝试 1 次 + 3 次重试 = 共 5 次点击
    assert plus_clicks == 5
    assert confirm_clicked is True
    close_popup.assert_called_once_with("星轨专票")
    close_dialog.assert_not_called()
    assert any("重试已超过上限（3 次）" in message and "当前识别兑换数量：2" in message and "目标数量：5" in message
               for message in warnings)


def test_ember_exchange_plus_click_unreadable_ocr_finishes_with_finite_retries(monkeypatch):
    # 始终无法识别兑换数量时，完成基础次数后重试有限次，记录日志并按原流程继续。
    clicks = 0
    fake_auto = SimpleNamespace(ocr_result=[])

    def click_with_pos(pos):
        nonlocal clicks
        clicks += 1
        return True

    fake_auto.find_element = Mock(return_value=((1357, 620), (1392, 644)))
    fake_auto.click_element_with_pos = click_with_pos
    fake_auto.take_screenshot = Mock()
    fake_auto.perform_ocr = Mock()

    warnings = []
    monkeypatch.setattr(ember_exchange, "auto", fake_auto)
    monkeypatch.setattr(ember_exchange, "time", SimpleNamespace(sleep=lambda _: None))
    monkeypatch.setattr(ember_exchange, "log", SimpleNamespace(
        info=lambda _: None, warning=warnings.append, debug=lambda _: None,
    ))

    assert EmberExchange._increase_purchase_quantity("星轨通票", 5) is True
    # 基础 4 次 + 3 次重试 = 7 次
    assert clicks == 7
    assert any("重试已超过上限（3 次）" in message and "未识别" in message and "目标数量：5" in message
               for message in warnings)


def test_ember_exchange_plus_click_recovers_after_initial_ocr_miss(monkeypatch):
    # 初始 OCR 未识别，第 1 次点击后识别出数量仍为 1（说明第 1 次漏点），随后正常补点至目标。
    clicks = 0
    quantity = 1
    ocr_outputs = [
        [], [],  # 初始读取 2 次均未识别
        [_ocr_box("兑换数量：1")], [_ocr_box("兑换数量：1")],  # 第 1 次点击后仍为 1
        [_ocr_box("兑换数量：2")],  # 重试 1 成功到 2
    ]
    fake_auto = SimpleNamespace(ocr_result=[])

    def click_with_pos(pos):
        nonlocal clicks, quantity
        clicks += 1
        if clicks == 2:
            quantity = 2
        return True

    def perform_ocr():
        fake_auto.ocr_result = ocr_outputs.pop(0) if ocr_outputs else [_ocr_box(f"兑换数量：{quantity}")]

    fake_auto.find_element = Mock(return_value=((1357, 620), (1392, 644)))
    fake_auto.click_element_with_pos = click_with_pos
    fake_auto.take_screenshot = Mock()
    fake_auto.perform_ocr = perform_ocr

    warnings = []
    monkeypatch.setattr(ember_exchange, "auto", fake_auto)
    monkeypatch.setattr(ember_exchange, "time", SimpleNamespace(sleep=lambda _: None))
    monkeypatch.setattr(ember_exchange, "log", SimpleNamespace(
        info=lambda _: None, warning=warnings.append, debug=lambda _: None,
    ))

    assert EmberExchange._increase_purchase_quantity("命运的足迹", 2) is True
    assert clicks == 2
    assert any("准备重试（1/3）" in message for message in warnings)


def test_ember_exchange_plus_button_missing_fails_safely(monkeypatch):
    fake_auto = SimpleNamespace(
        ocr_result=[_ocr_box("兑换数量：1")],
        find_element=Mock(return_value=None),
        click_element_with_pos=Mock(),
        take_screenshot=Mock(),
        perform_ocr=Mock(),
    )
    warnings = []
    monkeypatch.setattr(ember_exchange, "auto", fake_auto)
    monkeypatch.setattr(ember_exchange, "time", SimpleNamespace(sleep=lambda _: None))
    monkeypatch.setattr(ember_exchange, "log", SimpleNamespace(
        info=lambda _: None, warning=warnings.append, debug=lambda _: None,
    ))

    assert EmberExchange._increase_purchase_quantity("星轨专票", 5) is False
    fake_auto.click_element_with_pos.assert_not_called()
    assert any("未找到加号按钮" in message for message in warnings)
