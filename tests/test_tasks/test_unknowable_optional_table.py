from unittest.mock import Mock

import pytest

from tasks.weekly import unknowable_ui as ui
from tests.test_tasks.test_unknowable import runtime, EventHandoffStop


def optional_table_world(runtime, monkeypatch, *, fault=None, task_class=None):
    from utils.pause import RunStopRequested
    module, clock, _, control, auto = runtime
    task = (task_class or module.UnknowableDomain)(preserve_run=True)
    task.stage = ui.Stage(1, 4, '首领')
    task.finished_stage = (1, 4)
    task.workbench_enabled = True
    task._next_region = Mock(side_effect=EventHandoffStop('skipped'))
    task._rotate = Mock(side_effect=lambda _: clock.sleep(.02))
    state = dict(steps=0, captures=0, actions=[], failed=False)

    def capture():
        state['captures'] += 1
        clock.sleep(.01)
        if state['steps'] and (fault == 'unavailable' or fault == 'capture_once' and not state['failed']):
            state['failed'] = True
            raise RuntimeError('靠近调试台时截图不可用')

    def read(*args, **kwargs):
        labels = [ui.Label('(4/4)第一位面-区域-首领', (168, 28))]
        if fault != 'absent' and not (fault == 'lost' and state['steps']):
            labels.append(ui.Label('造物调试台', (960, 270)))
        frame = ui.Frame(auto.screenshot, labels)
        frame.match = lambda *args, **kwargs: None
        return frame

    def key(name, wait_time=.12):
        assert name == 'w' and wait_time == .15
        state['steps'] += 1
        state['actions'].append(name)
        clock.sleep(wait_time)
        if state['steps'] == 3:
            if fault == 'stop':
                control.checkpoint.side_effect = RunStopRequested()
            elif fault == 'deadline':
                clock.now = task.deadline
            elif fault == 'operation_timeout':
                clock.now = task.operation_deadline

    auto.take_screenshot.side_effect = capture
    auto.press_key.side_effect = key
    auto.press_key_down.side_effect = lambda name: state['actions'].append(name)
    monkeypatch.setattr(ui.Frame, 'read', read)
    return task, state


@pytest.mark.parametrize('fault', [None, 'absent', 'lost', 'capture_once', 'operation_timeout',
                                   'stop', 'deadline', 'unavailable'])
def test_optional_table_never_blocks_a_confirmed_playable_area(runtime, monkeypatch, tmp_path, fault):
    from utils import paths
    from utils.pause import RunStopRequested
    module, _, _, _, auto = runtime
    monkeypatch.setattr(paths, 'error_screenshots_dir', lambda: tmp_path)
    task, state = optional_table_world(runtime, monkeypatch, fault=fault)
    expected = {'stop': RunStopRequested, 'deadline': module.UnknowableTimeout,
                'unavailable': module.UnknowableReviewRequired}.get(fault, EventHandoffStop)
    with pytest.raises(expected):
        task.start(resume=True)
    advanced = expected is EventHandoffStop
    assert task.workbench_done == ({(1, 4)} if advanced else set())
    assert task.workbench_counts == dict(upgraded=0, synthesized=0, rewritten=0)
    assert task.finished_stage == (1, 4) and task.completed == task.defeats == task.restarts == 0
    assert not task.held
    assert all(action == 'w' for action in state['actions'])
    assert state['steps'] <= 20
    if fault is None:
        assert state['steps'] == 20
    if advanced:
        task._next_region.assert_called_once()
    else:
        task._next_region.assert_not_called()
    auto.press_mouse.assert_not_called()
