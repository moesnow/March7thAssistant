from unittest.mock import Mock

import pytest

from tasks.weekly import unknowable_ui as ui
from tests.test_tasks.test_unknowable import runtime, EventHandoffStop


def workbench_esc_world(runtime, monkeypatch, *, fault=None, task_class=None):
    from tasks.weekly.unknowable_workbench import Workbench
    from utils.pause import RunStopRequested
    module, clock, _, control, auto = runtime
    task = (task_class or module.UnknowableDomain)(preserve_run=True)
    task.workbench_enabled = True
    task.stage = ui.Stage(2, 8, '首领')
    task.finished_stage = (2, 8)
    task._next_region = Mock(side_effect=EventHandoffStop('recovered'))
    state = dict(page='menu', failed=False, captures=0, actions=[], pending=None, capture_failed=False, selections=0)
    labels = {
        'menu': [ui.Label('造物调试台', (165, 80)), ui.Label('组件覆写', (1300, 270)), ui.Label('875', (1740, 66))],
        'synthesis': [ui.Label('组件合成', (165, 80))],
        'reward': [ui.Label('选择组件', (165, 80))],
        'field': [ui.Label('(8/8)第二位面-区域-首领', (168, 28))],
    }

    def capture():
        state['captures'] += 1
        clock.sleep(.05)
        if state['pending'] and clock.now >= state['pending'][0]:
            state['page'] = state['pending'][1]
            state['pending'] = None
        if state['failed'] and (fault == 'unavailable' or fault == 'capture_once' and not state['capture_failed']):
            state['capture_failed'] = True
            raise RuntimeError('Esc 收尾期间截图暂不可用')

    def read(*args, **kwargs):
        frame = ui.Frame(auto.screenshot, labels.get(state['page'], []))
        frame.match = lambda *args, **kwargs: None
        return frame

    def run(bench, frame, **kwargs):
        bench.upgraded = 2
        bench.synthesized = 1
        state.update(failed=True, page='reward' if fault == 'reward' else 'synthesis')
        raise RuntimeError('模拟已确认操作后的非关键收尾故障')

    def key(name, **kwargs):
        assert name == 'esc' and state['pending'] is None
        state['actions'].append((name, state['page'], clock.now))
        target = {'synthesis': 'menu', 'menu': 'field'}[state['page']]
        if fault in ('late', 'late_unknown'):
            state['pending'] = (clock.now+4, target)
            if fault == 'late_unknown':
                state['page'] = 'unknown'
        elif fault != 'stuck':
            state['page'] = target
        if fault == 'stop':
            control.checkpoint.side_effect = RunStopRequested()
        elif fault == 'deadline':
            clock.now = task.deadline
        return not (fault == 'input_once' and len(state['actions']) == 1)

    def select(frame):
        assert frame.page == 'component'
        state.update(page='menu', selections=state['selections']+1)
        return read()

    auto.take_screenshot.side_effect = capture
    auto.press_key.side_effect = key
    monkeypatch.setattr(ui.Frame, 'read', read)
    runner = Mock(side_effect=run)
    def run_once(bench, *args, **kwargs):
        return runner(bench, *args, **kwargs)
    monkeypatch.setattr(Workbench, 'run', run_once)
    task._select = Mock(side_effect=select)
    return task, state, runner


@pytest.mark.parametrize('fault', [None, 'capture_once', 'late', 'late_unknown', 'input_once', 'reward',
                                   'stop', 'deadline', 'stuck', 'unavailable'])
def test_esc_recovery_keeps_confirmed_work_and_never_repeats_paid_actions(runtime, monkeypatch, tmp_path, fault):
    from utils import paths
    from utils.pause import RunStopRequested
    module, _, _, _, auto = runtime
    monkeypatch.setattr(paths, 'error_screenshots_dir', lambda: tmp_path)
    task, state, runner = workbench_esc_world(runtime, monkeypatch, fault=fault)
    expected = {'stop': RunStopRequested, 'deadline': module.UnknowableTimeout,
                'stuck': module.UnknowableReviewRequired, 'unavailable': module.UnknowableReviewRequired}.get(fault, EventHandoffStop)
    with pytest.raises(expected):
        task.start(resume=True)
    runner.assert_called_once()
    assert task.workbench_counts == dict(upgraded=2, synthesized=1, rewritten=0)
    assert task.completed == task.defeats == task.restarts == 0 and not task.held
    assert task.finished_stage == (2, 8)
    advanced = expected is EventHandoffStop
    assert task.workbench_done == ({(2, 8)} if advanced else set())
    assert len(state['actions']) == (0 if fault == 'unavailable' else 8 if fault == 'stuck' else
                                     1 if fault in ('stop', 'deadline', 'reward') else 2)
    if advanced:
        task._next_region.assert_called_once()
    else:
        task._next_region.assert_not_called()
    assert state['selections'] == (1 if fault == 'reward' else 0)
    auto.press_mouse.assert_not_called()
