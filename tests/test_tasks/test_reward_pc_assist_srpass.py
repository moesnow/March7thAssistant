from unittest.mock import Mock

from tasks.reward import srpass


BUTTON = ((10, 20), (30, 40))


def test_pc_srpass_claims_level_rewards_when_the_paid_track_is_unlocked(monkeypatch):
    """购买「无名客的荣勋」后页面没有挂锁，等级奖励仍然要领取。"""
    auto = Mock()
    auto.click_element.return_value = False
    auto.find_element.return_value = BUTTON
    confirm, close = Mock(), Mock()
    monkeypatch.setattr(srpass, "auto", auto)
    monkeypatch.setattr(srpass, "screen", Mock())
    monkeypatch.setattr(srpass, "confirm_item_reward", confirm)
    monkeypatch.setattr(srpass, "close_item_reward", close)
    monkeypatch.setattr(srpass.time, "sleep", Mock())

    assert srpass.SRPass("无名勋礼", True, "pass2").run()

    auto.find_element.assert_called_once_with(srpass.RECEIVE, "image", 0.8, max_retries=4, retry_delay=0.3)
    auto.click_element_with_pos.assert_called_once_with(BUTTON)
    confirm.assert_called_once_with("无名勋礼等级奖励")
    close.assert_called_once_with()


def test_pc_srpass_logs_instead_of_failing_when_there_is_nothing_to_claim(monkeypatch):
    """没有「一键领取」按钮时只记一次提示，不能把正常状态变成故障。"""
    auto = Mock()
    auto.click_element.return_value = False
    auto.find_element.return_value = None
    confirm, info = Mock(), Mock()
    monkeypatch.setattr(srpass, "auto", auto)
    monkeypatch.setattr(srpass, "screen", Mock())
    monkeypatch.setattr(srpass, "confirm_item_reward", confirm)
    monkeypatch.setattr(srpass.log, "info", info)
    monkeypatch.setattr(srpass.time, "sleep", Mock())

    assert srpass.SRPass("无名勋礼", True, "pass2").run()

    confirm.assert_not_called()
    auto.click_element_with_pos.assert_not_called()
    info.assert_any_call("无名勋礼暂无可领取的等级奖励")
