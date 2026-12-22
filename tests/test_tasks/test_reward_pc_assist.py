import itertools
from unittest.mock import Mock

import pytest

from tasks.reward import assist, receipt


BUTTON = ((10, 20), (30, 40))


def test_pc_assist_finds_the_gift_after_switching_to_the_character_tab(monkeypatch):
    """礼盒搜索要带缩放范围，切到角色展示后能找到并领取。"""
    state = {"switched": False}

    def find(target, *_args, **_kwargs):
        if target in (assist.GIFT, "支援角色"):
            return BUTTON if state["switched"] else None
        return None

    def click(target, *_args, **_kwargs):
        if target == "角色展示":
            state["switched"] = True
        return True

    auto = Mock(find_element=Mock(side_effect=find), click_element=Mock(side_effect=click))
    confirm, close = Mock(), Mock(return_value=True)
    monkeypatch.setattr(assist, "auto", auto)
    monkeypatch.setattr(assist, "confirm_item_reward", confirm)
    monkeypatch.setattr(assist, "close_item_reward", close)

    assert assist.Assist("支援礼盒", True, "visa").run()

    auto.click_element.assert_called_once_with("角色展示", "text", crop=assist.TAB, max_retries=3, retry_delay=0.3)
    auto.find_element.assert_any_call(assist.GIFT, "image", 0.9, crop=assist.SUPPORT,
                                      scale_range=assist.GIFT_SCALES, max_retries=3, retry_delay=0.3)
    auto.click_element_with_pos.assert_called_once_with(BUTTON)
    confirm.assert_called_once_with("支援礼盒", titles=assist.REWARD_TITLES)
    close.assert_called_once_with(warn=False)
    auto.press_key.assert_not_called()


def test_pc_assist_reports_no_gift_without_claiming(monkeypatch):
    """确认在支援角色栏且没有礼盒时，只记录暂无，不能点空。"""
    auto = Mock(find_element=Mock(side_effect=lambda target, *_a, **_k: BUTTON if target == "支援角色" else None))
    confirm, info = Mock(), Mock()
    monkeypatch.setattr(assist, "auto", auto)
    monkeypatch.setattr(assist, "confirm_item_reward", confirm)
    monkeypatch.setattr(assist.log, "info", info)

    assert assist.Assist("支援礼盒", True, "visa").run() is False

    auto.click_element.assert_not_called()
    auto.click_element_with_pos.assert_not_called()
    confirm.assert_not_called()
    info.assert_called_once_with("暂无支援礼盒")


def test_pc_assist_closes_the_support_panel_with_esc_when_there_is_no_close_button(monkeypatch):
    """「支援奖励」面板没有 ✕，关闭失败时要按 ESC 收起并确认回到漫游签证页。"""
    auto = Mock(find_element=Mock(return_value=BUTTON), ocr_result=[])
    confirm, close = Mock(), Mock(return_value=False)
    check = Mock(return_value=True)
    monkeypatch.setattr(assist, "auto", auto)
    monkeypatch.setattr(assist, "confirm_item_reward", confirm)
    monkeypatch.setattr(assist, "close_item_reward", close)
    monkeypatch.setattr(assist.screen, "check_screen", check)
    monkeypatch.setattr(assist.time, "sleep", Mock())

    assert assist.Assist("支援礼盒", True, "visa").run()

    auto.press_key.assert_called_once_with("esc")
    # 标题与页面都基于同一张完整截图判断，且要求连续两帧干净。
    assert auto.take_screenshot.call_count == 2
    assert auto.perform_ocr.call_count == 2
    assert check.call_count == 2
    check.assert_called_with("visa", take_screenshot=False)


def test_pc_assist_raises_when_the_support_panel_stays_open(monkeypatch):
    """面板标题还在时，即使背景页可识别也不能算关闭成功。"""
    auto = Mock(find_element=Mock(return_value=BUTTON), ocr_result=[(None, ("支援奖励", 0.99))])
    auto.press_key.return_value = False
    check = Mock(return_value=True)
    monkeypatch.setattr(assist, "auto", auto)
    monkeypatch.setattr(assist, "confirm_item_reward", Mock())
    monkeypatch.setattr(assist, "close_item_reward", Mock(return_value=False))
    monkeypatch.setattr(assist.screen, "check_screen", check)
    ticks = itertools.count(step=1)
    monkeypatch.setattr(assist.time, "monotonic", lambda: next(ticks))
    monkeypatch.setattr(assist.time, "sleep", Mock())

    with pytest.raises(assist.RewardError, match="支援奖励面板未能关闭"):
        assist.Assist("支援礼盒", True, "visa").run()

    assert auto.press_key.call_count == 2
    assert auto.take_screenshot.call_count >= 1


def test_pc_assist_rechecks_before_pressing_esc_again(monkeypatch):
    """慢速 OCR 让第一轮只攒到一帧干净时，第二轮要先复核，不能再按一次 ESC（会把签证页退回菜单）。"""
    auto = Mock(find_element=Mock(return_value=BUTTON), ocr_result=[])
    monkeypatch.setattr(assist, "auto", auto)
    monkeypatch.setattr(assist, "confirm_item_reward", Mock())
    monkeypatch.setattr(assist, "close_item_reward", Mock(return_value=False))
    monkeypatch.setattr(assist.screen, "check_screen", Mock(return_value=True))
    ticks = itertools.chain([0, 0, 10], itertools.repeat(10))
    monkeypatch.setattr(assist.time, "monotonic", lambda: next(ticks))
    monkeypatch.setattr(assist.time, "sleep", Mock())

    assert assist.Assist("支援礼盒", True, "visa").run()

    assert auto.press_key.call_count == 1

def test_pc_assist_treats_ocr_failure_as_panel_still_visible(monkeypatch):
    """OCR 抛异常时不能把「没识别到」当成标题消失。"""
    auto = Mock(find_element=Mock(return_value=BUTTON), ocr_result=[])
    auto.perform_ocr.side_effect = RuntimeError("ocr boom")
    warn = Mock()
    monkeypatch.setattr(assist, "auto", auto)
    monkeypatch.setattr(assist, "confirm_item_reward", Mock())
    monkeypatch.setattr(assist, "close_item_reward", Mock(return_value=False))
    monkeypatch.setattr(assist.screen, "check_screen", Mock(return_value=True))
    monkeypatch.setattr(assist.log, "warning", warn)
    ticks = itertools.count(step=1)
    monkeypatch.setattr(assist.time, "monotonic", lambda: next(ticks))
    monkeypatch.setattr(assist.time, "sleep", Mock())

    with pytest.raises(assist.RewardError, match="支援奖励面板未能关闭"):
        assist.Assist("支援礼盒", True, "visa").run()

    assert auto.press_key.call_count == 2
    assert any("标题识别失败" in str(call.args[0]) for call in warn.call_args_list)


def test_receipt_confirmation_accepts_the_support_reward_title(monkeypatch):
    """支援礼盒的到账面板标题是「支援奖励」，不是「获得物品」。"""
    auto = Mock()
    auto.find_element.return_value = None
    monkeypatch.setattr(receipt, "auto", auto)

    with pytest.raises(receipt.RewardError, match="支援奖励/获得物品"):
        receipt.confirm_item_reward("支援礼盒", titles=("支援奖励", "获得物品"))

    auto.find_element.assert_called_once_with(("支援奖励", "获得物品"), "text",
                                              crop=receipt.ITEM_POPUP, max_retries=10, retry_delay=0.3)