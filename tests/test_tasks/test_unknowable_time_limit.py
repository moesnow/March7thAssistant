from unittest.mock import Mock

import pytest

from tasks.weekly import unknowable_ui as ui
from tests.test_tasks.test_unknowable import EventHandoffStop, repeat_defeat_world, runtime
from tests.test_tasks.test_unknowable_collection import collection_world
from tests.test_tasks.test_unknowable_office import office_reentry_world


def timed_match_world(runtime, monkeypatch, mode, *, fault=None, task_class=None):
    """每局战斗消耗 35 秒，实际走入口、胜负结算和下一局；总耗时必定超过一局预算。"""
    module, clock, config, _, auto = runtime
    if mode == '庸众集':
        task, state = collection_world(runtime, monkeypatch, fault=fault, task_class=task_class,
                                       development=fault != 'technical_restart')
        if fault == 'technical_restart':
            state['done'] = set(ui.COLLECTION_LEVELS[:5])
        original_fight = task._fight.side_effect
    else:
        task, state = repeat_defeat_world(runtime, monkeypatch, fault=fault, task_class=task_class,
                                          preserve=fault != 'technical_restart')
        config['unknowable_count'] = 1 if fault == 'technical_restart' else 10
        original_fight = None
    config['unknowable_time_limit'] = 1
    config['unknowable_max_restarts'] = 2
    state.update(match_budgets=[], technical_injected=False)

    def fight(frame):
        state['match_budgets'].append((clock.now, task.deadline))
        if fault == 'technical_restart' and not state['technical_injected']:
            # 连续三次局部恢复无效后，由实际任务入口结算并重开。
            clock.sleep(35 if not state.get('technical_failures') else 0)
            state['technical_failures'] = state.get('technical_failures', 0)+1
            state['technical_injected'] = state['technical_failures'] == 3
            raise RuntimeError('当前对局无法前进')
        clock.sleep(35)
        task._check()
        if original_fight:
            return original_fight(frame)
        state.update(won=True, page='result')
        task.stage = ui.Stage(4, 1, '谬误')
        task._record_victory()
        return ui.Frame.read(auto.screenshot)

    task._fight = Mock(side_effect=fight)
    if fault == 'technical_restart':
        task._restart = (task_class or module.UnknowableDomain)._restart.__get__(task)
    return task, state


@pytest.mark.parametrize('mode', ui.MODES)
@pytest.mark.parametrize('fault', [None, 'capture', 'technical_restart'])
def test_each_new_match_receives_its_own_time_budget_through_task_entry(runtime, monkeypatch, mode, fault):
    if mode == '庸众集' and fault == 'capture':
        fault = 'capture_once'
    task, state = timed_match_world(runtime, monkeypatch, mode, fault=fault)
    started = runtime[1].now
    assert task.start()
    assert task.completed == (6 if mode == '庸众集' else 1 if fault == 'technical_restart' else 10)
    assert runtime[1].now-started > 60
    budgets = state['match_budgets']
    if fault == 'technical_restart':
        assert len(budgets) == 4
        assert budgets[0][1] == budgets[1][1] == budgets[2][1] < budgets[3][1]
        assert 35 < budgets[3][1]-budgets[3][0] <= 60
    else:
        assert len(budgets) == (6 if mode == '庸众集' else 10)
        assert all(35 < deadline-now <= 60 for now, deadline in budgets)
        assert all(a[1] < b[1] for a, b in zip(budgets, budgets[1:]))
    assert task.restarts == int(fault == 'technical_restart')


@pytest.mark.parametrize('fault', [None, 'capture_once', 'late_unknown'])
@pytest.mark.parametrize('minutes', [1, 0])
def test_temporary_reentry_keeps_original_match_deadline(runtime, monkeypatch, fault, minutes):
    module, clock, config, _, _ = runtime
    config['unknowable_time_limit'] = minutes
    task, state = office_reentry_world(runtime, monkeypatch, fault=fault)
    started = clock.now
    with pytest.raises(EventHandoffStop):
        task.start(resume=True)
    assert state['continued'] and task.completed == task.restarts == task.defeats == 0
    assert task.deadline == (started+60 if minutes else None)
    assert clock.now > started


@pytest.mark.parametrize('mode', ui.MODES)
@pytest.mark.parametrize('value', [-1, float('nan'), float('inf'), 'bad'])
def test_invalid_match_limit_is_reported_before_game_inputs(runtime, mode, value):
    module, _, config, _, auto = runtime
    config.update(unknowable_mode=mode, unknowable_time_limit=value)
    with pytest.raises(ValueError, match='单局时限'):
        module.UnknowableDomain().start()
    auto.take_screenshot.assert_not_called()
    auto.click_element_with_pos.assert_not_called()


def test_unlimited_match_still_honors_step_deadlines_and_user_stop(runtime):
    from utils.pause import RunStopRequested
    module, clock, config, control, auto = runtime
    config['unknowable_time_limit'] = 0
    task = module.UnknowableDomain()
    task._run_one = Mock()
    assert task.start(resume=True)
    clock.sleep(24*60*60)
    task._check()
    assert task.deadline is None
    with pytest.raises(module.UnknowableError, match='当前步骤超时'):
        with task._operation(1):
            task._key('w', 2)
    assert not task.held
    control.checkpoint.side_effect = RunStopRequested()
    with pytest.raises(RunStopRequested):
        task._key('f')
    auto.press_key.assert_not_called()
