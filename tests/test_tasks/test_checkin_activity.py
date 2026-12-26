from types import SimpleNamespace
from unittest.mock import Mock, call

from tasks.activity import checkInactivity


BUTTON = ((1041, 587), (1089, 613))


def test_checkin_falls_back_to_exact_text_match_when_templates_miss(monkeypatch):
    def find_element(target, kind, *_args, **kwargs):
        if kind == "text" and target == checkInactivity.CheckInActivity.RECEIVE_TEXT:
            assert kwargs["crop"] == checkInactivity.CheckInActivity.RECEIVE_TEXT_CROP
            assert kwargs["include"] is False
            return BUTTON
        return None

    clicks = {"text": 0, "close": 0}

    def click_element(target, kind, *_args, **kwargs):
        if kind == "text" and target == checkInactivity.CheckInActivity.RECEIVE_TEXT:
            assert kwargs["crop"] == checkInactivity.CheckInActivity.RECEIVE_TEXT_CROP
            assert kwargs["include"] is False
            clicks["text"] += 1
            return clicks["text"] == 1
        if target == checkInactivity.CheckInActivity.CLOSE_PATH:
            assert kwargs["max_retries"] == 10
            clicks["close"] += 1
            return True
        return False

    auto = Mock(find_element=Mock(side_effect=find_element), click_element=Mock(side_effect=click_element))
    info = Mock()
    warning = Mock()
    sleep = Mock()
    monkeypatch.setattr(checkInactivity, "auto", auto)
    monkeypatch.setattr(checkInactivity, "time", SimpleNamespace(sleep=sleep))
    monkeypatch.setattr(checkInactivity.log, "hr", Mock())
    monkeypatch.setattr(checkInactivity.log, "info", info)
    monkeypatch.setattr(checkInactivity.log, "warning", warning)

    task = checkInactivity.CheckInActivity("巡星之礼", True)
    assert task.run() is True

    assert clicks == {"text": 2, "close": 1}
    sleep.assert_called_once_with(1)
    info.assert_called_once_with("领取巡星之礼奖励完成")
    warning.assert_not_called()


def test_checkin_prefers_existing_image_template_before_ocr(monkeypatch):
    auto = Mock()
    auto.find_element.side_effect = lambda target, kind, *_args, **_kwargs: (
        BUTTON if kind == "image" and target == checkInactivity.CheckInActivity.RECEIVE_PATH else None
    )
    click_results = iter([True, True, False, False, False, False])
    auto.click_element.side_effect = lambda *_args, **_kwargs: next(click_results)
    monkeypatch.setattr(checkInactivity, "auto", auto)
    monkeypatch.setattr(checkInactivity, "time", SimpleNamespace(sleep=Mock()))
    monkeypatch.setattr(checkInactivity.log, "hr", Mock())
    monkeypatch.setattr(checkInactivity.log, "info", Mock())

    task = checkInactivity.CheckInActivity("巡星之礼", True)
    assert task.run() is True

    assert auto.find_element.call_args_list == [
        call(checkInactivity.CheckInActivity.RECEIVE_PATH, "image", checkInactivity.CheckInActivity.IMAGE_SIMILARITY_THRESHOLD)
    ]
    assert auto.click_element.call_args_list[0] == call(
        checkInactivity.CheckInActivity.RECEIVE_PATH, "image", checkInactivity.CheckInActivity.IMAGE_SIMILARITY_THRESHOLD
    )


def test_checkin_stops_when_close_prompt_is_missing(monkeypatch):
    def click_element(target, kind, *_args, **_kwargs):
        if kind == "text" and target == checkInactivity.CheckInActivity.RECEIVE_TEXT:
            return True
        if target == checkInactivity.CheckInActivity.CLOSE_PATH:
            return False
        return False

    auto = Mock(
        find_element=Mock(side_effect=lambda target, kind, *_args, **_kwargs: BUTTON if kind == "text" else None),
        click_element=Mock(side_effect=click_element),
    )
    info = Mock()
    warning = Mock()
    monkeypatch.setattr(checkInactivity, "auto", auto)
    monkeypatch.setattr(checkInactivity, "time", SimpleNamespace(sleep=Mock()))
    monkeypatch.setattr(checkInactivity.log, "hr", Mock())
    monkeypatch.setattr(checkInactivity.log, "info", info)
    monkeypatch.setattr(checkInactivity.log, "warning", warning)

    task = checkInactivity.CheckInActivity("巡星之礼", True)
    assert task.run() is True

    info.assert_not_called()
    warning.assert_called_once()
    assert "未检测到关闭提示" in warning.call_args.args[0]


def test_checkin_stops_at_max_collect_attempts(monkeypatch):
    def click_element(target, kind, *_args, **_kwargs):
        if kind == "text" and target == checkInactivity.CheckInActivity.RECEIVE_TEXT:
            return True
        if target == checkInactivity.CheckInActivity.CLOSE_PATH:
            return True
        return False

    auto = Mock(
        find_element=Mock(side_effect=lambda target, kind, *_args, **_kwargs: BUTTON if kind == "text" else None),
        click_element=Mock(side_effect=click_element),
    )
    info = Mock()
    warning = Mock()
    sleep = Mock()
    monkeypatch.setattr(checkInactivity, "auto", auto)
    monkeypatch.setattr(checkInactivity, "time", SimpleNamespace(sleep=sleep))
    monkeypatch.setattr(checkInactivity.log, "hr", Mock())
    monkeypatch.setattr(checkInactivity.log, "info", info)
    monkeypatch.setattr(checkInactivity.log, "warning", warning)

    task = checkInactivity.CheckInActivity("巡星之礼", True)
    assert task.run() is True

    assert sleep.call_count == checkInactivity.CheckInActivity.MAX_COLLECT_ATTEMPTS
    info.assert_not_called()
    warning.assert_called_once()
    assert "最大尝试次数" in warning.call_args.args[0]


def test_checkin_warns_if_detected_reward_cannot_be_clicked(monkeypatch):
    auto = Mock(
        find_element=Mock(side_effect=lambda target, kind, *_args, **_kwargs: BUTTON if kind == "text" else None),
        click_element=Mock(return_value=False),
    )
    info = Mock()
    warning = Mock()
    monkeypatch.setattr(checkInactivity, "auto", auto)
    monkeypatch.setattr(checkInactivity, "time", SimpleNamespace(sleep=Mock()))
    monkeypatch.setattr(checkInactivity.log, "hr", Mock())
    monkeypatch.setattr(checkInactivity.log, "info", info)
    monkeypatch.setattr(checkInactivity.log, "warning", warning)

    task = checkInactivity.CheckInActivity("巡星之礼", True)
    assert task.run() is True

    info.assert_not_called()
    warning.assert_called_once()
    assert "未能点击领取按钮" in warning.call_args.args[0]
