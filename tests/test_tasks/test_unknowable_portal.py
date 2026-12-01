from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from tasks.weekly import unknowable_ui as ui
from tests.test_tasks.test_unknowable import runtime, EventHandoffStop


def portal_burst_world(runtime, monkeypatch, *, fault=None, f_at=17, task_class=None, ui_module=None):
    from utils.pause import RunStopRequested
    module, clock, _, control, auto = runtime
    u = ui_module or ui
    task = (task_class or module.UnknowableDomain)(preserve_run=True)
    task.stage = u.Stage(1, 1, '战斗')
    task.finished_stage = (1, 1)
    state = dict(steps=0, sent=0, advanced=False, receipt_at=None, actions=[], full=[], targets=[], captures=0,
                 fault_used=False, threshold=f_at)

    def visible():
        return state['steps'] >= state['threshold'] and not state['advanced']

    def capture():
        state['captures'] += 1
        clock.sleep(.01)
        if state['steps'] == 3 and not state['sent']:
            if fault == 'capture_once' and not state['fault_used'] or fault == 'unavailable':
                state['fault_used'] = True
                return False
            if fault == 'stop':
                control.checkpoint.side_effect = RunStopRequested()
            elif fault == 'deadline':
                clock.now = task.deadline
        if state['receipt_at'] is not None and clock.now >= state['receipt_at']:
            state['advanced'] = True
        return True

    def read(*args, **kwargs):
        state['full'].append(state['steps'])
        clock.sleep(.25)
        if state['steps'] == 10 and fault == 'full_stop':
            control.checkpoint.side_effect = RunStopRequested()
        if state['steps'] == 10 and fault == 'full_deadline':
            clock.now = task.deadline
        if fault == 'faded' and state['steps'] == f_at and not state['sent']:
            state['threshold'] = f_at+1
        area = 2 if state['advanced'] else 1
        labels = [u.Label(f'({area}/4)第一位面-区域-战斗', (170, 28))]
        if not state['advanced']:
            labels.append(u.Label('区域-战斗', (960, 250)))
            if visible():
                labels.append(u.Label('区域-战斗', (1270, 612)))
        frame = u.Frame(auto.screenshot, labels)
        frame.match = lambda *args, **kwargs: None
        if state['sent'] and not state['advanced'] and fault == 'late_ack':
            frame.page = 'unknown'
        return frame

    def prompt(frame):
        if fault == 'miss_prompt' and not frame.labels:
            return False
        return visible()

    def key(name, wait_time=.12):
        state['actions'].append((name, state['steps'], state['sent']))
        assert name == 'w' and wait_time == .15 and not state['sent']
        state['steps'] += 1
        clock.sleep(wait_time)
        return not (fault == 'input' and state['steps'] == 3)

    def down(name):
        state['actions'].append((name, state['steps'], state['sent']))
        assert name == 'f'
        state['sent'] += 1
        state['receipt_at'] = clock.now+(4 if fault == 'late_ack' else .1)

    def targets(frame):
        state['targets'].append(state['steps'])
        return (u.Portal('red', (960, 350), 80),)

    auto.take_screenshot.side_effect = capture
    auto.press_key.side_effect = key
    auto.press_key_down.side_effect = down
    monkeypatch.setattr(u.Frame, 'read', read)
    monkeypatch.setattr(u, 'portal_targets', targets)
    task._prompt = Mock(side_effect=prompt)
    task._rotate = Mock(side_effect=AssertionError('入口已对准'))
    task._fight = Mock(side_effect=EventHandoffStop('advanced'))
    return task, state, clock


@pytest.mark.parametrize('fault,steps', [(None, 17), ('capture_once', 17), ('faded', 18),
                                       ('miss_prompt', 20), ('late_ack', 17)])
def test_ten_taps_only_check_f_until_full_recheck_or_interaction(runtime, monkeypatch, fault, steps):
    task, state, _ = portal_burst_world(runtime, monkeypatch, fault=fault)
    with pytest.raises(EventHandoffStop):
        task.start(resume=True)
    assert state['steps'] == steps and state['sent'] == 1 and state['advanced']
    allowed = {0, 10, steps}
    if fault == 'faded':
        allowed.add(17)
    assert set(state['full']) <= allowed
    assert set(state['targets']) <= {0, 10, 17}
    assert all(name != 'w' or sent == 0 for name, _, sent in state['actions'])
    assert not task.held and task.completed == task.restarts == 0


@pytest.mark.parametrize('fault', ['unavailable', 'stop', 'deadline', 'full_stop', 'full_deadline', 'input'])
def test_fast_prompt_failures_keep_stage_and_stop_before_further_inputs(runtime, monkeypatch, tmp_path, fault):
    from utils import paths
    from utils.pause import RunStopRequested
    module, _, _, _, _ = runtime
    monkeypatch.setattr(paths, 'error_screenshots_dir', lambda: tmp_path)
    task, state, _ = portal_burst_world(runtime, monkeypatch, fault=fault)
    expected = {'stop': RunStopRequested, 'full_stop': RunStopRequested,
                'deadline': module.UnknowableTimeout, 'full_deadline': module.UnknowableTimeout}.get(
                    fault, module.UnknowableReviewRequired)
    with pytest.raises(expected):
        task.start(resume=True)
    assert state['steps'] == (10 if fault.startswith('full_') else 3)
    assert state['sent'] == 0 and not state['advanced']
    assert task.finished_stage == (1, 1) and task.completed == task.restarts == 0
    assert not task.held


@pytest.mark.parametrize('visible', [False, True])
def test_fast_prompt_capture_does_not_read_text_or_find_portals(runtime, monkeypatch, visible):
    module, _, _, _, auto = runtime
    task = module.UnknowableDomain()
    recognize = Mock(side_effect=AssertionError('快速检测不得执行 OCR'))
    portals = Mock(side_effect=AssertionError('快速检测不得找入口'))
    monkeypatch.setattr(ui.Frame, 'read', recognize)
    monkeypatch.setattr(ui, 'portal_targets', portals)
    task._prompt = Mock(return_value=visible)
    assert task._portal_prompt_visible() is visible
    frame = task._prompt.call_args.args[0]
    assert not frame.labels and 'page' not in frame.__dict__ and 'stage' not in frame.__dict__
    recognize.assert_not_called()
    portals.assert_not_called()
    auto.take_screenshot.assert_called_once()


def test_approach_rechecks_once_after_ten_taps_without_waiting_for_caption(runtime):
    module, _, _, _, auto = runtime
    task = module.UnknowableDomain()
    before = ui.Frame(auto.screenshot, [ui.Label('(1/4)第一位面-区域-战斗', (170, 28))])
    task._portal_prompt_visible = Mock(return_value=False)
    task._observe = Mock(return_value=before)
    assert task._walk_portal(before, (1, 1), 'red', dict(left=3, last_sent=0)) is before
    assert auto.press_key.call_count == task._portal_prompt_visible.call_count == 10
    assert all(call.args == ('w',) and call.kwargs == dict(wait_time=.15) for call in auto.press_key.call_args_list)
    task._observe.assert_called_once_with()
    auto.press_key_down.assert_not_called()


def test_prompt_belonging_to_station_never_sends_f(runtime):
    module, _, _, _, auto = runtime
    task = module.UnknowableDomain()
    frame = ui.Frame(auto.screenshot, [ui.Label('(1/4)第一位面-区域-战斗', (170, 28)),
                                      ui.Label('造物调试台', (1270, 612))])
    task._portal_prompt_visible = Mock(return_value=True)
    task._observe = Mock(return_value=frame)
    assert task._walk_portal(frame, (1, 1), 'red', dict(left=3, last_sent=0)) is frame
    auto.press_key.assert_called_once_with('w', wait_time=.15)
    auto.press_key_down.assert_not_called()


@pytest.mark.parametrize('page', ['unknown', 'battle'])
def test_approach_never_walks_on_an_unconfirmed_initial_page(runtime, page):
    module, _, _, _, auto = runtime
    task = module.UnknowableDomain()
    frame = SimpleNamespace(page=page)
    assert task._walk_portal(frame, (1, 1), 'red', dict(left=3, last_sent=0)) is frame
    auto.press_key.assert_not_called()
    auto.take_screenshot.assert_not_called()
