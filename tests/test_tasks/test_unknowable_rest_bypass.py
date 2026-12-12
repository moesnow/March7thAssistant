from unittest.mock import Mock

import pytest

from tasks.weekly import unknowable_ui as ui
from tests.test_tasks.test_unknowable import runtime, EventHandoffStop


def obscured_portal_world(runtime, monkeypatch, *, fault=None, task_class=None, offset=0):
    from utils.pause import RunStopRequested

    module, clock, _, control, auto = runtime
    task = (task_class or module.UnknowableDomain)(preserve_run=True)
    task.stage = ui.Stage(3, 5, '休整')
    task.finished_stage = (3, 5)
    state = dict(reads=0, turns=0, bypasses=0, a=False, ready=False, advanced=False, captures_failed=0,
                 missing_headers=0, sent_at=None, actions=[], reacquire_turns=0, budget=dict(left=60, last_sent=0,
                 bypasses=1 if fault == 'shared_last' else 0))

    def capture():
        clock.sleep(.02)
        if state['bypasses'] and (fault == 'unavailable' or fault == 'capture_once' and not state['captures_failed']):
            state['captures_failed'] += 1
            raise RuntimeError('绕行后截图暂时不可用')

    def read(image):
        state['reads'] += 1
        clock.sleep(.1)
        if state['sent_at'] is not None and clock.now-state['sent_at'] >= (2 if fault == 'late_receipt' else 0):
            state['advanced'] = True
        labels = [ui.Label('(6/6)第三位面-区域-首领' if state['advanced'] else '(5/6)第三位面-区域-休整', (168, 28))]
        if fault == 'unknown_header' and state['bypasses'] and state['missing_headers'] < 2:
            state['missing_headers'] += 1
            labels = []
        elif state['ready'] and not state['advanced']:
            labels.append(ui.Label('区域-首领', (1270, 612)))
        elif fault != 'no_table':
            world_x = 816 if fault == 'near_table_edge' else 1607 if state['bypasses'] and fault and fault.startswith('lost_') else 1300 if fault == 'off_route' else 944
            labels.append(ui.Label('造物调试台', (world_x, 320)))
            if fault == 'near_table_edge':
                labels.append(ui.Label('造物调试台', (1276, 612)))
        frame = ui.Frame(image, labels)
        frame.match = lambda *args, **kwargs: None
        return frame

    def key(name, **kwargs):
        assert name == 'w'
        state['actions'].append('tap_w')

    def down(name):
        state['actions'].append(name)
        if name == 'a':
            state['a'] = True
            if fault == 'stop':
                control.checkpoint.side_effect = RunStopRequested()
            elif fault == 'deadline':
                clock.now = task.deadline
        elif name == 'w':
            assert state['a']
            state['a'] = False
            state['bypasses'] += 1
            state['ready'] = fault not in ('stuck', 'shared_last', 'lost_after_bypass', 'lost_permanent', 'lost_stop', 'lost_deadline')
        else:
            assert name == 'f' and state['ready']
            state['sent_at'] = clock.now

    def targets(frame):
        initial = not state['turns'] and not state['actions'] and not state['bypasses']
        return (ui.Portal('red', (960+offset if initial else 960, 300), 50),) if initial or state['ready'] else ()

    def rotate(value):
        state['turns'] += 1
        clock.sleep(.25)
        if state['bypasses'] and fault and fault.startswith('lost_'):
            assert value == 160
            state['reacquire_turns'] += 1
            if fault == 'lost_after_bypass' and state['reacquire_turns'] >= 2:
                state['ready'] = True
            elif fault == 'lost_stop':
                control.checkpoint.side_effect = RunStopRequested()
            elif fault == 'lost_deadline':
                clock.now = task.deadline

    task._prompt = lambda frame: bool(frame.find('区域-首领', area=(1130, 550, 1650, 720)))
    task._rotate = Mock(side_effect=rotate)
    task._fight = Mock(side_effect=EventHandoffStop('advanced'))
    task._reenter_area = Mock(side_effect=module.UnknowableError('重进入口仍不可达'))
    auto.take_screenshot.side_effect = capture
    auto.press_key.side_effect = key
    auto.press_key_down.side_effect = down
    monkeypatch.setattr(ui.Frame, 'read', read)
    monkeypatch.setattr(ui, 'portal_targets', targets)
    monkeypatch.setattr(ui, 'track_portal', lambda *args: None)
    original = task._next_region
    task._next_region = lambda frame: original(frame, _budget=state['budget'])
    return task, state


@pytest.mark.parametrize('fault', [None, 'capture_once', 'unknown_header', 'late_receipt', 'stuck',
                                   'shared_last', 'stop', 'deadline', 'unavailable', 'off_route', 'no_table',
                                   'near_table_edge', 'lost_after_bypass', 'lost_permanent', 'lost_stop', 'lost_deadline'])
@pytest.mark.parametrize('offset', [0, -590])
def test_world_caption_on_lost_exit_route_uses_shared_bounded_bypass(runtime, monkeypatch, tmp_path, fault, offset):
    from utils import paths
    from utils.pause import RunStopRequested

    module, _, _, _, _ = runtime
    monkeypatch.setattr(paths, 'error_screenshots_dir', lambda: tmp_path)
    task, state = obscured_portal_world(runtime, monkeypatch, fault=fault, offset=offset)
    error = {'stop': RunStopRequested, 'deadline': module.UnknowableTimeout,
             'stuck': module.UnknowableReviewRequired, 'shared_last': module.UnknowableReviewRequired,
             'unavailable': module.UnknowableReviewRequired, 'off_route': module.UnknowableReviewRequired,
             'no_table': module.UnknowableReviewRequired, 'lost_permanent': module.UnknowableReviewRequired,
             'lost_stop': RunStopRequested, 'lost_deadline': module.UnknowableTimeout}.get(fault, EventHandoffStop)
    with pytest.raises(error):
        task.start(resume=True)
    assert not task.held and task.defeats == task.completed == task.restarts == 0
    assert state['budget']['bypasses'] <= 2
    assert state['bypasses'] == (0 if fault in ('stop', 'deadline', 'off_route', 'no_table') else 2 if fault == 'stuck' else 1)
    assert state['actions'].count('f') == int(error is EventHandoffStop)
    assert state['advanced'] is (error is EventHandoffStop)
    if error is EventHandoffStop:
        assert task.stage.key == (3, 6) and task.finished_stage == (3, 5)
        assert state['actions'] == (['tap_w']*10 if not offset and fault != 'near_table_edge' else [])+['a', 'w', 'f']
        assert task._rotate.call_count == int(bool(offset))+(2 if fault == 'lost_after_bypass' else 0)
    elif fault in ('stop', 'deadline'):
        assert state['actions'] == (['tap_w']*10 if not offset else [])+['a']
    else:
        assert task.stage.key == task.finished_stage == (3, 5)
    if fault and fault.startswith('lost_'):
        assert state['actions'] == (['tap_w']*10 if not offset else [])+['a','w']+(['f'] if fault == 'lost_after_bypass' else [])
        assert state['reacquire_turns'] <= 16


@pytest.mark.parametrize('offset', [0, 115])
def test_nearby_table_prompt_does_not_bypass_when_world_table_is_beside_the_exit(runtime, monkeypatch, offset):
    module, _, _, _, auto = runtime
    task = module.UnknowableDomain()
    task.stage = ui.Stage(3, 5, '休整')
    state = dict(aligned=not offset, walked=False, entered=False)

    def frame():
        labels = [ui.Label('(6/6)第三位面-区域-首领' if state['entered'] else '(5/6)第三位面-区域-休整', (168, 28)),
                  ui.Label('造物调试台', (1607, 172)),
                  ui.Label('区域-首领' if state['walked'] else '造物调试台', (1276, 612))]
        current = ui.Frame(auto.screenshot, labels)
        current.match = lambda *args, **kwargs: None
        return current

    def turn(value):
        assert value == offset
        state['aligned'] = True

    def walk(key, **kwargs):
        assert key == 'w' and state['aligned']
        state['walked'] = True

    def down(key):
        assert key == 'f' and state['walked']
        state['entered'] = True

    task._observe = frame
    task._capture_portal_frame = frame
    task._rotate = Mock(side_effect=turn)
    task._prompt = lambda current: True
    task._portal_prompt_visible = Mock(return_value=True)
    auto.press_key.side_effect = walk
    auto.press_key_down.side_effect = down
    monkeypatch.setattr(ui, 'portal_targets', lambda current: (
        ui.Portal('red', (960 if state['aligned'] else 960+offset, 300), 70),))
    assert task._next_region(frame()).stage.key == (3, 6)
    assert task._rotate.call_count == int(bool(offset))
    auto.press_key.assert_called_once_with('w', wait_time=.15)
    auto.press_key_down.assert_called_once_with('f')
