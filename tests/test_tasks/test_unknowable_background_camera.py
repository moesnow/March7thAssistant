from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from module.automation import background_input
from tests.test_module.test_background_input import backend
from tests.test_tasks.test_unknowable import EventHandoffStop, runtime
from tests.test_tasks.test_unknowable_alignment_progress import alignment_progress_world
from utils.pause import RunStopRequested


def background_camera_world(runtime, backend, monkeypatch, fault=None):
    module, clock, _, _, auto = runtime
    b = backend
    monkeypatch.setattr(background_input, 'time', SimpleNamespace(monotonic=clock.monotonic, sleep=clock.sleep))
    task, state = alignment_progress_world(runtime, monkeypatch, delay=.05,
                                          fault=fault if fault in ('capture_once', 'stop', 'deadline') else None)
    on_turn = task._rotate.side_effect
    task._rotate = module.UnknowableDomain._rotate.__get__(task)
    task._reenter_area = Mock(side_effect=lambda frame, **kwargs: task._observe())
    auto.input_handler = b.input
    controller = Mock()
    controller.switch_to_game.side_effect = lambda **kwargs: b.api.change_focus(10)
    monkeypatch.setattr(module, 'get_game_controller', lambda: controller)
    import ctypes
    monkeypatch.setattr(ctypes, 'windll', SimpleNamespace(user32=SimpleNamespace(
        mouse_event=lambda *args: b.api.mouse_move_relative(args[1], args[2]))), raising=False)
    attempts = []
    def turn():
        attempts.append(b.api.foreground())
        if fault == 'unavailable' or fault == 'input_once' and len(attempts) == 1:
            raise TimeoutError('转向输入暂不可用')
        if fault == 'switch':
            b.api.change_focus(30)
        on_turn(0)
    b.api.on_relative = turn
    return task, state, attempts, controller


@pytest.mark.parametrize('fault', [None, 'capture_once', 'input_once', 'unavailable', 'switch', 'stop', 'deadline'])
def test_background_camera_task_entry_keeps_progress_and_returns_focus(runtime, backend, monkeypatch, fault):
    module, _, _, _, _ = runtime
    task, state, attempts, controller = background_camera_world(runtime, backend, monkeypatch, fault)
    expected = (RunStopRequested if fault == 'stop' else module.UnknowableTimeout if fault == 'deadline'
                else module.UnknowableReviewRequired if fault in ('unavailable', 'switch') else EventHandoffStop)
    with pytest.raises(expected):
        task.start(resume=True)
    success = fault in (None, 'capture_once', 'input_once')
    assert state['advanced'] is success and state['f'] == int(success)
    assert backend.api.foreground() == (30 if fault == 'switch' else 20)
    assert not task.held and not backend.input._keys and not backend.api.watchers
    assert task.completed == task.defeats == task.restarts == 0
    assert len(attempts) <= 10
    controller.switch_to_game.assert_not_called()
