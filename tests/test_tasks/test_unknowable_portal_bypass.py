from unittest.mock import Mock

import pytest

from tasks.weekly import unknowable_ui as ui
from tests.test_tasks.test_unknowable import runtime, EventHandoffStop


def turning_portal_world(runtime, monkeypatch, *, fault=None, task_class=None):
    from utils.pause import RunStopRequested
    module, clock, _, control, auto = runtime
    task = (task_class or module.UnknowableDomain)(preserve_run=True)
    task.stage = ui.Stage(3, 5, '休整')
    task.finished_stage = (3, 5)
    task.workbench_done.add((3, 5))
    state = dict(turns=0, bypasses=0, advanced=False, ready=False, after_a=False, actions=[],
                 capture_failed=False, missing_headers=0, budget=dict(left=60, last_sent=0, bypasses=1 if fault == 'shared_last' else 0))

    def capture():
        clock.sleep(.05)
        if state['bypasses'] and (fault == 'unavailable' or fault == 'capture_once' and not state['capture_failed']):
            state['capture_failed'] = True
            raise RuntimeError('绕行后截图短暂不可用')

    def read(*args, **kwargs):
        clock.sleep(.2)
        if fault == 'unknown_header' and state['bypasses'] and state['missing_headers'] < 2:
            state['missing_headers'] += 1
            labels = []
        else:
            labels = [ui.Label('(6/6)第三位面-区域-首领' if state['advanced'] else '(5/6)第三位面-区域-休整', (168, 28))]
            if state['ready'] and not state['advanced']:
                labels.append(ui.Label('区域-首领', (1270, 612)))
        frame = ui.Frame(auto.screenshot, labels)
        frame.match = lambda *args, **kwargs: None
        return frame

    def rotate(offset):
        assert not task.held
        state['turns'] += 1
        clock.sleep(.25)
        if fault == 'ready_after_turn':
            state['ready'] = True

    def down(name):
        state['actions'].append(name)
        if name == 'a':
            state['after_a'] = True
            if fault == 'stop':
                control.checkpoint.side_effect = RunStopRequested()
            elif fault == 'deadline':
                clock.now = task.deadline
        elif name == 'w':
            assert state['after_a']
            state['bypasses'] += 1
            state['after_a'] = False
            state['ready'] = fault not in ('stuck', 'shared_last')
        else:
            assert name == 'f' and state['ready']
            state['advanced'] = True

    task._prompt = Mock(side_effect=lambda frame: bool(frame.find('区域-首领', area=(1130,550,1650,720))))
    task._rotate = Mock(side_effect=rotate)
    task._fight = Mock(side_effect=EventHandoffStop('advanced'))
    task._reenter_area = Mock(side_effect=module.UnknowableError('重进入口仍不可达'))
    auto.take_screenshot.side_effect = capture
    auto.press_key_down.side_effect = down
    monkeypatch.setattr(ui.Frame, 'read', read)
    monkeypatch.setattr(ui, 'portal_targets', lambda frame: (ui.Portal('red', (960 if state['ready'] else
        700 if state['turns'] % 2 == 0 else 1220, 350), 60),))
    original = task._next_region
    task._next_region = lambda frame: original(frame, _budget=state['budget'])
    return task, state


@pytest.mark.parametrize('fault', [None, 'capture_once', 'unknown_header', 'ready_after_turn', 'stuck',
                                   'shared_last', 'stop', 'deadline', 'unavailable'])
def test_turning_stall_uses_bounded_sideways_bypass_and_preserves_progress(runtime, monkeypatch, tmp_path, fault):
    from utils import paths
    from utils.pause import RunStopRequested
    module, _, _, _, auto = runtime
    monkeypatch.setattr(paths, 'error_screenshots_dir', lambda: tmp_path)
    task, state = turning_portal_world(runtime, monkeypatch, fault=fault)
    expected = {'stop': RunStopRequested, 'deadline': module.UnknowableTimeout,
                'stuck': module.UnknowableReviewRequired, 'shared_last': module.UnknowableReviewRequired,
                'unavailable': module.UnknowableReviewRequired}.get(fault, EventHandoffStop)
    with pytest.raises(expected):
        task.start(resume=True)
    assert not task.held and task.defeats == task.completed == task.restarts == 0
    assert state['bypasses'] == (0 if fault in ('ready_after_turn','stop','deadline') else 2 if fault == 'stuck' else 1)
    assert state['actions'] == (['a'] if fault in ('stop','deadline') else ['a','w']*2 if fault == 'stuck' else
                                ['a','w'] if fault in ('shared_last','unavailable') else ['f'] if fault == 'ready_after_turn' else ['a','w','f'])
    assert state['budget']['bypasses'] <= 2
    assert task._reenter_area.call_count == int(fault in ('stuck', 'shared_last'))
    assert state['advanced'] is (expected is EventHandoffStop)
    if expected is EventHandoffStop:
        assert task.stage.key == (3, 6) and task.finished_stage == (3, 5)
    else:
        assert task.stage.key == task.finished_stage == (3, 5)
    auto.press_key.assert_not_called()
