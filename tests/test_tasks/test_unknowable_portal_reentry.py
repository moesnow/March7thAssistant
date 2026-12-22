from unittest.mock import Mock

import pytest

from tasks.weekly import unknowable_ui as ui
from tests.test_tasks.test_unknowable import runtime, EventHandoffStop
from tests.test_tasks.test_unknowable_office import office_reentry_world


def portal_reentry_world(runtime, monkeypatch, *, kind='turning', fault=None, task_class=None):
    module, clock, _, control, auto = runtime
    task, state = office_reentry_world(runtime, monkeypatch, fault=fault, task_class=task_class)
    task.finished_stage = task.stage.key
    task.event_battle_finished = None
    navigation = (task_class or module.UnknowableDomain)._next_region.__get__(task)
    state.update(turns=0, bypasses=0, after_a=False, reentry_w=0, reentry_w_started=None, reentry_w_duration=None,
                 steps=0, aligned=False, advanced=False,
                 portal_keys=0, advance_at=None, deadlines=[], budget=dict(left=60, last_sent=0))
    read = ui.Frame.read
    capture = auto.take_screenshot.side_effect
    press = auto.press_key.side_effect
    office_prompt = task._prompt

    def take_screenshot():
        capture()
        if state['advance_at'] is not None and clock.now >= state['advance_at']:
            state['advanced'] = True

    def read_frame(image):
        clock.sleep(.2)
        if state['page'] != 'field':
            return read(image)
        labels = [ui.Label('(3/4)第一位面-区域-战斗' if state['advanced']
                           else '(2/4)第一位面-区域-事件', (168, 28))]
        if state['aligned']:
            labels.append(ui.Label('区域-战斗', (1270, 612)))
        frame = ui.Frame(image, labels)
        frame.match = lambda *args, **kwargs: None
        return frame

    def portals(frame):
        if state['page'] != 'field' or state['advanced']:
            return ()
        if state['continued'] and fault != 'still_stuck':
            return (ui.Portal('red', (960 if state['aligned'] else 1200, 300), 100),)
        if kind == 'scan' or kind == 'lost' and state['steps']:
            return ()
        return (ui.Portal('red', (960 if kind == 'lost' else
                                 700 if state['turns'] % 2 == 0 else 1220, 300), 100),)

    def rotate(offset):
        assert not task.held
        state['turns'] += 1
        clock.sleep(.35)
        if state['continued'] and fault != 'still_stuck':
            state['aligned'] = True

    def key(name, **kwargs):
        state['deadlines'].append(task.operation_deadline)
        if name == 'w':
            assert kind == 'lost' and not state['continued']
            state['steps'] += 1
            return
        result = press(name, **kwargs)
        if name == 'f' and fault == 'operation_deadline':
            clock.now = state['navigation_deadline']
        return result

    def down(name):
        state['deadlines'].append(task.operation_deadline)
        if name == 'a':
            state['after_a'] = True
            state['bypasses'] += 1
        elif name == 'w':
            if state['after_a']:
                state['after_a'] = False
            else:
                assert state['continued'] and not state['reentry_w']
                state['reentry_w'] += 1
                state['reentry_w_started'] = clock.now
        else:
            assert name == 'f' and state['continued'] and state['aligned']
            state['portal_keys'] += 1
            state['advance_at'] = clock.now + (2 if fault == 'late_receipt' else 0)

    def next_region(frame, **kwargs):
        state.setdefault('navigation_deadline', min(clock.now + 140, task.deadline,
                                                    task.operation_deadline or float('inf')))
        return navigation(frame, **dict(_budget=state['budget']) | kwargs)

    def up(name):
        if name == 'w' and state['reentry_w_started'] is not None:
            state['reentry_w_duration'] = clock.now - state['reentry_w_started']
            state['reentry_w_started'] = None

    task._next_region = next_region
    task._rotate = Mock(side_effect=rotate)
    task._prompt = lambda frame: (office_prompt(frame) or state['page'] == 'field'
                                  and state['aligned'] and not state['advanced'])
    task._fight = Mock(side_effect=EventHandoffStop('advanced'))
    task._restart = Mock(side_effect=AssertionError('暂离重进不得重开对局'))
    auto.take_screenshot.side_effect = take_screenshot
    auto.press_key.side_effect = key
    auto.press_key_down.side_effect = down
    auto.input_handler.press_key_up.side_effect = up
    monkeypatch.setattr(ui.Frame, 'read', read_frame)
    monkeypatch.setattr(ui, 'portal_targets', portals)
    monkeypatch.setattr(ui, 'track_portal', lambda *args: None)
    return task, state


@pytest.mark.parametrize('kind', ['turning', 'lost', 'scan'])
@pytest.mark.parametrize('fault', [None, 'capture_once', 'late_unknown', 'late_receipt',
                                   'still_stuck', 'stop', 'deadline', 'operation_deadline', 'unavailable'])
def test_portal_failure_reenters_the_same_match_once_with_shared_limits(
        runtime, monkeypatch, tmp_path, kind, fault):
    from utils import paths
    from utils.pause import RunStopRequested

    module, _, _, _, _ = runtime
    monkeypatch.setattr(paths, 'error_screenshots_dir', lambda: tmp_path)
    task, state = portal_reentry_world(runtime, monkeypatch, kind=kind, fault=fault)
    expected = {'stop': RunStopRequested, 'deadline': module.UnknowableTimeout,
                'operation_deadline': module.UnknowableReviewRequired,
                'unavailable': module.UnknowableReviewRequired,
                'still_stuck': module.UnknowableReviewRequired}.get(fault, EventHandoffStop)
    with pytest.raises(expected):
        task.start(resume=True)
    assert state['keys'].count('esc') == 1 and state['interactions'] == 1
    assert state['budget']['reentered'] and state['budget'].get('bypasses', 0) == state['bypasses']
    assert state['bypasses'] == (2 if kind == 'turning' else 0)
    assert state['portal_keys'] == int(expected is EventHandoffStop)
    assert state['advanced'] is (expected is EventHandoffStop)
    assert state['continued'] is (fault not in ('stop', 'deadline', 'operation_deadline', 'unavailable'))
    assert state['reentry_w'] == int(state['continued'])
    if state['continued']:
        assert state['reentry_w_duration'] == pytest.approx(2.0)
    assert state['deadlines'] and max(state['deadlines']) == state['navigation_deadline']
    assert task.actual_difficulty == 1 and task.defeats == task.completed == task.restarts == 0
    assert not task.held and not task.final_won
    task._restart.assert_not_called()
    task._configure_difficulty.assert_not_called()
    assert task.finished_stage == (1, 2)
    if expected is EventHandoffStop:
        assert task.stage.key == (1, 3)
        assert state['budget']['left'] == 59
    else:
        assert task.stage.key == (1, 2)


@pytest.mark.parametrize('fault', ['late_transition', 'stop', 'deadline', 'operation_deadline', 'no_inputs'])
def test_fallback_rechecks_transition_and_limits_before_leaving(runtime, monkeypatch, fault):
    from utils.pause import RunStopRequested

    module, clock, _, control, auto = runtime
    task = module.UnknowableDomain()
    task.stage = ui.Stage(1, 2, '战斗')
    frame = ui.Frame(auto.screenshot, [ui.Label('(2/4)第一位面-区域-战斗', (168, 28))])
    advanced = ui.Frame(auto.screenshot, [ui.Label('(3/4)第一位面-区域-战斗', (168, 28))])
    budget = dict(left=0 if fault == 'no_inputs' else 57, last_sent=clock.now)
    task.deadline = clock.now + 1200

    def unavailable(*args, **kwargs):
        if fault == 'stop':
            control.checkpoint.side_effect = RunStopRequested()
        elif fault == 'deadline':
            clock.now = task.deadline
        elif fault == 'operation_deadline':
            clock.now = task.operation_deadline
        raise module.UnknowableError('出口暂时丢失')

    task._navigate_portal = Mock(side_effect=unavailable)
    task._observe = Mock(return_value=advanced if fault == 'late_transition' else frame)
    task._reenter_area = Mock()
    if fault == 'late_transition':
        assert task._next_region(frame, _budget=budget) is advanced
    else:
        expected = {'stop': RunStopRequested, 'deadline': module.UnknowableTimeout}.get(fault, module.UnknowableError)
        with pytest.raises(expected):
            task._next_region(frame, _budget=budget)
    task._reenter_area.assert_not_called()
    assert budget['left'] == (0 if fault == 'no_inputs' else 57)
    assert not task.held
    auto.press_key.assert_not_called()
