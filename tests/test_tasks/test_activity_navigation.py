from types import SimpleNamespace
from unittest.mock import Mock, call

from tasks.activity import activitytemplate, checkInactivity, doubleactivity
from tasks.base import task_steps


def test_failed_selection_skips_previous_reward_and_continues(monkeypatch):
    screen = Mock()
    select = Mock(side_effect=[False, True])
    previous = Mock(find_element=Mock(return_value=((10, 10), (20, 20))), click_element=Mock(return_value=False))
    monkeypatch.setattr(activitytemplate, "screen", screen)
    monkeypatch.setattr(activitytemplate, "auto", SimpleNamespace(click_element=select))
    monkeypatch.setattr(activitytemplate, "time", SimpleNamespace(sleep=Mock()))
    monkeypatch.setattr(checkInactivity, "auto", previous)
    monkeypatch.setattr(task_steps, "screen", screen)
    monkeypatch.setattr(task_steps, "save_error_screenshot", Mock())
    monkeypatch.setattr(task_steps, "raise_if_cloud_floating_ball", Mock())

    missed = checkInactivity.CheckInActivity("巡星之礼", True)
    following = checkInactivity.CheckInActivity("庆典祝礼", True)
    following.run = Mock(return_value=True)

    result = task_steps.run_steps([(missed.name, missed.start), (following.name, following.start)])

    previous.find_element.assert_not_called()
    previous.click_element.assert_not_called()
    following.run.assert_called_once_with()
    assert result is False
    assert screen.change_to.call_args_list == [call("activity"), call("main", max_recursion=1), call("activity")]


def test_failed_selection_does_not_read_other_double_activity_count(monkeypatch):
    monkeypatch.setattr(activitytemplate, "screen", Mock())
    monkeypatch.setattr(activitytemplate, "auto", Mock(click_element=Mock(return_value=False)))
    task = doubleactivity.DoubleActivity("位面分裂300%", True, "饰品提取", {})
    task._get_reward_count = Mock(return_value=2)
    task._run_instances = Mock(return_value=True)

    result = task.start()

    task._get_reward_count.assert_not_called()
    task._run_instances.assert_not_called()
    assert result is False
