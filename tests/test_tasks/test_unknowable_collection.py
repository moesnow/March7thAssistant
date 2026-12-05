from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from tasks.weekly import unknowable_ui as ui
from tasks.weekly.unknowable_collection import CollectionRun
from tests.test_tasks.test_unknowable import runtime


def collection_home(done=(), *, unknown=()):
    return SimpleNamespace(page='home', home_mode='庸众集', collection_cards=tuple(
        ui.CollectionCard(name, (500+index*100, 500), None if name in unknown else name in done)
        for index, name in enumerate(ui.COLLECTION_LEVELS)))


@pytest.mark.parametrize('resume', [False, True])
def test_collection_ignores_fractal_only_gameplay_settings(runtime, resume):
    module, _, config, _, _ = runtime
    config.update(unknowable_mode='庸众集', unknowable_difficulty='错误',
                  unknowable_count='错误', unknowable_fourth_plane=True, unknowable_retry_defeat=False)
    task = module.UnknowableDomain()
    task._observe = Mock(return_value=collection_home(ui.COLLECTION_LEVELS))
    task._run_one = Mock()
    assert task.start(resume=resume)
    assert task.mode == '庸众集' and task.completed == 6
    assert not task.fourth_plane
    assert task.retry_defeat and task.actual_difficulty is None
    task._run_one.assert_not_called()


@pytest.mark.parametrize('mode', ui.MODES)
@pytest.mark.parametrize('enabled,limit', [(False, 20), (True, 0), (True, 7)])
def test_both_modes_follow_the_workbench_switch_and_rewrite_limit(runtime, mode, enabled, limit):
    module, _, config, _, _ = runtime
    config.update(unknowable_mode=mode, unknowable_workbench=enabled, unknowable_rewrite_limit=limit)
    task = module.UnknowableDomain()
    assert task.workbench_enabled is enabled and task.rewrite_limit == limit


def test_unknown_mode_is_reported_before_game_inputs(runtime):
    module, _, config, _, auto = runtime
    config['unknowable_mode'] = '错误'
    with pytest.raises(ValueError, match='unknowable_mode'):
        module.UnknowableDomain().start()
    auto.take_screenshot.assert_not_called()


def test_collection_home_waits_for_known_icons_and_stable_progress(runtime):
    module, _, config, _, _ = runtime
    config['unknowable_mode'] = '庸众集'
    task = module.UnknowableDomain()
    first = collection_home(ui.COLLECTION_LEVELS[:2], unknown=ui.COLLECTION_LEVELS[2:3])
    second = collection_home(ui.COLLECTION_LEVELS[:2])
    task._observe = Mock(return_value=second)
    assert CollectionRun(task)._read_home(first) is second
    assert task.collection_done == set(ui.COLLECTION_LEVELS[:2]) and task.completed == 2
    assert task._observe.call_count == 2


@pytest.mark.parametrize('development', [False, True])
def test_collection_development_stops_at_second_confirmed_defeat(runtime, monkeypatch, tmp_path, development):
    from utils import paths
    module, _, config, _, _ = runtime
    config['unknowable_mode'] = '庸众集'
    monkeypatch.setattr(paths, 'error_screenshots_dir', lambda: tmp_path)
    task = module.UnknowableDomain(preserve_run=development)
    task.collection_done = {ui.COLLECTION_LEVELS[0]}
    flow = CollectionRun(task)
    task.defeats = 1
    flow._defeated()
    assert task.collection_defeat_streak == 1 and task.collection_last_defeat == 1
    flow._defeated()
    assert task.collection_defeat_streak == 1  # 同一败局回执不重复计数。
    task.defeats = 2
    if development:
        with pytest.raises(module.UnknowableReviewRequired, match='连续两次战斗失败'):
            flow._defeated()
    else:
        flow._defeated()
    assert task.collection_done == {ui.COLLECTION_LEVELS[0]} and task.restarts == 0
    assert task.collection_defeat_streak == 2


def collection_world(runtime, monkeypatch, *, done=(), outcomes=None, fault=None, development=True, task_class=None,
                     home_mode='庸众集', saved=None, footer_suffix='', tendency='终结技', saved_tendency='终结技'):
    """有限的六关游戏回执，走真实任务入口、选关、开局、胜负结算与主页复核。"""
    from utils.pause import RunStopRequested
    module, clock, config, control, auto = runtime
    config.update(unknowable_mode='庸众集', unknowable_count=1, unknowable_debug=development,
                  unknowable_tendency=tendency)
    task = (task_class or module.UnknowableDomain)()
    state = dict(page='home', home_mode=home_mode, done=set(done), selected=None, launches=[], resumes=[], fights=[], actions=[], captures=0,
                 won=False, pending_launch=None, pending_done=None, technical=0,
                 tendency='击破', selected_tendency='击破', launch_tendencies=[], pending_selection=None,
                 pending_confirm=None, tendency_inputs=[], capture_faulted=False)
    outcomes = {name: list(values) for name, values in (outcomes or {}).items()}
    points = {name: (640+index*80, 500+index*50) for index, name in enumerate(ui.COLLECTION_LEVELS)}

    def frame():
        if state['page'] == 'home':
            labels = [ui.Label('不可知域', (150, 80)), ui.Label('重整模型', (120, 1000)),
                      ui.Label(('分形档案' if state['home_mode'] == '庸众集' else '庸众集')+footer_suffix, (1810, 948))]
            labels += ([ui.Label(name, point) for name, point in points.items()] if state['home_mode'] == '庸众集'
                       else [ui.Label('谁人的陵寝', (1200, 500))])
        elif state['page'] in ('setup', 'resume'):
            labels = [ui.Label(state['selected'], (165, 80)), ui.Label(state['tendency'], (1300, 835)),
                      ui.Label('继续进度' if state['page'] == 'resume' else '启动「模拟宇宙」', (1680, 970))]
        elif state['page'] == 'tendency':
            labels = [ui.Label('请选择倾向', (960, 218)), ui.Label('确认', (965, 980)),
                      ui.Label('适合以'+state['selected_tendency']+'为主的队伍', (960, 885))]
            labels += [ui.Label(name, (x, 715)) for name, x in zip(ui.TENDENCIES, (480, 805, 1127, 1452))]
        elif state['page'] == 'field':
            labels = [ui.Label('(6/6)第三位面-区域-首领', (168, 28))]
        elif state['page'] == 'exit':
            labels = [ui.Label('结束并结算', (1200, 900))]
        elif state['page'] == 'defeat':
            labels = [ui.Label('战斗失败', (960, 300)), ui.Label('终止战斗并结算', (680, 985))]
        else:
            labels = [ui.Label('返回主界面', (960, 975))]
        current = ui.Frame(auto.screenshot, labels)
        current.match = lambda *args, **kwargs: None
        current.team_size = 4
        current.light_button = lambda area: True
        if state['page'] == 'home' and state['home_mode'] == '庸众集':
            current.collection_cards = tuple(ui.CollectionCard(name, points[name],
                None if fault == 'unknown_tick' and name == state['selected'] and state['won'] else name in state['done'])
                for name in ui.COLLECTION_LEVELS)
        return current

    def capture():
        state['captures'] += 1
        clock.sleep(.02)
        if fault == 'unavailable' or fault == 'capture_once' and state['captures'] == 1:
            return False
        if (fault == 'selection_capture_once' and state['pending_selection'] is not None
                or fault == 'confirm_capture_once' and state['pending_confirm'] is not None):
            if not state['capture_faulted']:
                state['capture_faulted'] = True
                return False
        if state['pending_selection'] is not None and clock.now >= state['pending_selection'][1]:
            state['selected_tendency'] = state['pending_selection'][0]
            state['pending_selection'] = None
        if state['pending_confirm'] is not None and clock.now >= state['pending_confirm']:
            state.update(page='setup', tendency=state['selected_tendency'], pending_confirm=None)
        if state['pending_launch'] is not None:
            if fault == 'stop':
                control.checkpoint.side_effect = RunStopRequested()
            elif fault == 'deadline':
                clock.now = task.deadline
            if clock.now >= state['pending_launch']:
                state.update(page='field', pending_launch=None)
        if state['pending_done'] is not None and clock.now >= state['pending_done'][1]:
            state['done'].add(state['pending_done'][0])
            state['pending_done'] = None
        return True

    def click(bounds):
        point = tuple(round(value) for value in bounds[0])
        state['actions'].append(('click', state['page'], point))
        if state['page'] == 'home':
            if point == (1810, 948):
                state['home_mode'] = '庸众集' if state['home_mode'] == '分形档案' else '分形档案'
                return True
            name = next(name for name, target in points.items() if target == point)
            assert name not in state['done'], '已打勾关卡不应再次开局'
            state.update(page='resume' if name == saved else 'setup', selected=name, won=False)
            state['tendency'] = saved_tendency if name == saved else '击破'
        elif state['page'] in ('setup', 'resume'):
            if state['page'] == 'setup' and point == (1300, 835):
                state.update(page='tendency', selected_tendency=state['tendency'])
                return True
            assert point == (1680, 970) and state['pending_launch'] is None
            state['launches' if state['page'] == 'setup' else 'resumes'].append(state['selected'])
            state['launch_tendencies'].append(state['tendency'])
            state['pending_launch'] = clock.now+(5 if fault in ('late_launch', 'deadline', 'stop') else .1)
        elif state['page'] == 'tendency':
            state['tendency_inputs'].append(point)
            if point == (965, 980):
                if fault != 'confirm_never':
                    state['pending_confirm'] = clock.now+(5 if fault == 'late_confirm' else .1)
            elif point[1] == 570:
                value = ui.TENDENCIES[(480, 805, 1127, 1452).index(point[0])]
                if fault != 'selection_never':
                    state['pending_selection'] = (value, clock.now+(2.2 if fault == 'late_selection' else .1))
                if fault == 'stop_tendency':
                    control.checkpoint.side_effect = RunStopRequested()
                elif fault == 'deadline_tendency':
                    clock.now = task.deadline
        elif state['page'] in ('exit', 'defeat'):
            state['page'] = 'result'
        elif state['page'] == 'result':
            state['page'] = 'home'
            if state['won']:
                state['pending_done'] = (state['selected'], clock.now+(12 if fault == 'late_tick' else .1))
        return True

    def key(name, **kwargs):
        state['actions'].append(('key', state['page'], name))
        assert name == 'esc'
        state['page'] = 'exit' if state['page'] == 'field' else 'home'
        return True

    def fight(current):
        state['fights'].append(state['selected'])
        if fault == 'technical' and state['technical'] < (1 if development else 3):
            state['technical'] += 1
            raise RuntimeError('局部识别故障')
        choices = outcomes.get(state['selected'], [])
        won = choices.pop(0) if choices else True
        state['won'] = won
        state['page'] = 'field' if won else 'defeat'
        if won:
            task._record_victory()
        return frame()

    auto.take_screenshot.side_effect = capture
    auto.click_element_with_pos.side_effect = click
    auto.press_key.side_effect = key
    monkeypatch.setattr(ui.Frame, 'read', lambda *args, **kwargs: frame())
    task._fight = Mock(side_effect=fight)
    task._configure_difficulty = Mock(side_effect=AssertionError('庸众集不得设置难题'))
    return task, state


@pytest.mark.parametrize('fault', [None, 'capture_once', 'late_launch', 'late_tick'])
def test_collection_runs_all_remaining_levels_in_order_through_task_entry(runtime, monkeypatch, fault):
    task, state = collection_world(runtime, monkeypatch, done=ui.COLLECTION_LEVELS[:2], fault=fault)
    assert task.start()
    assert task.completed == 6 and task.collection_done == set(ui.COLLECTION_LEVELS)
    assert state['launches'] == list(ui.COLLECTION_LEVELS[2:])
    assert state['page'] == 'home' and task.collection_defeat_streak == task.defeats == task.restarts == 0
    task._configure_difficulty.assert_not_called()


@pytest.mark.parametrize('tendency', ui.TENDENCIES)
def test_collection_applies_configured_tendency_before_every_new_level(runtime, monkeypatch, tendency):
    task, state = collection_world(runtime, monkeypatch, tendency=tendency)
    assert task.start()
    assert state['launches'] == list(ui.COLLECTION_LEVELS)
    assert state['launch_tendencies'] == [tendency]*6
    assert task.tendency == task.configured_tendency == tendency
    assert all(point[1] in (570, 980) for point in state['tendency_inputs'])


@pytest.mark.parametrize('fault', ['late_selection', 'late_confirm', 'selection_capture_once', 'confirm_capture_once'])
def test_collection_tendency_receipts_recover_without_duplicate_inputs(runtime, monkeypatch, fault):
    task, state = collection_world(runtime, monkeypatch, done=ui.COLLECTION_LEVELS[:5],
                                   tendency='追加攻击', fault=fault)
    assert task.start()
    assert state['launch_tendencies'] == ['追加攻击']
    assert state['tendency_inputs'] == [(1127, 570), (965, 980)]
    assert task.restarts == task.defeats == 0


@pytest.mark.parametrize('fault', ['selection_never', 'confirm_never', 'stop_tendency', 'deadline_tendency'])
def test_collection_tendency_cannot_start_without_receipt_and_honors_stop(runtime, monkeypatch, tmp_path, fault):
    from utils import paths
    from utils.pause import RunStopRequested

    module, _, _, _, _ = runtime
    monkeypatch.setattr(paths, 'error_screenshots_dir', lambda: tmp_path)
    task, state = collection_world(runtime, monkeypatch, done=ui.COLLECTION_LEVELS[:5],
                                   tendency='追加攻击', fault=fault)
    expected = {'stop_tendency': RunStopRequested, 'deadline_tendency': module.UnknowableTimeout}.get(
        fault, module.UnknowableReviewRequired)
    with pytest.raises(expected):
        task.start()
    assert not state['launches'] and not state['resumes']
    assert task.completed == 5 and task.restarts == task.defeats == 0
    assert len(state['tendency_inputs']) <= 3
    if fault == 'selection_never':
        assert (965, 980) not in state['tendency_inputs']
    elif fault in ('stop_tendency', 'deadline_tendency'):
        assert state['tendency_inputs'] == [(1127, 570)]


def test_collection_resumes_actual_tendency_and_next_level_returns_to_configuration(runtime, monkeypatch):
    task, state = collection_world(runtime, monkeypatch, done=ui.COLLECTION_LEVELS[:4],
                                   tendency='追加攻击', saved=ui.COLLECTION_LEVELS[4], saved_tendency='持续伤害')
    assert task.start()
    assert state['resumes'] == [ui.COLLECTION_LEVELS[4]]
    assert state['launches'] == [ui.COLLECTION_LEVELS[5]]
    assert state['launch_tendencies'] == ['持续伤害', '追加攻击']
    assert task.configured_tendency == task.tendency == '追加攻击'


@pytest.mark.parametrize('mode', ui.MODES)
def test_invalid_tendency_is_rejected_in_both_modes_before_game_inputs(runtime, mode):
    module, _, config, _, auto = runtime
    config.update(unknowable_mode=mode, unknowable_tendency='错误')
    with pytest.raises(ValueError, match='unknowable_tendency'):
        module.UnknowableDomain().start()
    auto.take_screenshot.assert_not_called()
    auto.click_element_with_pos.assert_not_called()


def test_collection_actual_defeat_settlement_stops_after_two_failures(runtime, monkeypatch, tmp_path):
    from utils import paths
    module, _, _, _, _ = runtime
    monkeypatch.setattr(paths, 'error_screenshots_dir', lambda: tmp_path)
    target = ui.COLLECTION_LEVELS[2]
    task, state = collection_world(runtime, monkeypatch, done=ui.COLLECTION_LEVELS[:2], outcomes={target: [False, False]})
    with pytest.raises(module.UnknowableReviewRequired, match='连续两次战斗失败'):
        task.start()
    assert state['launches'] == [target, target] and state['page'] == 'home'
    assert task.completed == 2 and task.defeats == task.collection_defeat_streak == 2
    assert task.collection_done == set(ui.COLLECTION_LEVELS[:2]) and task.restarts == 0


def test_collection_victory_resets_consecutive_defeats(runtime, monkeypatch):
    task, state = collection_world(runtime, monkeypatch, outcomes={
        ui.COLLECTION_LEVELS[0]: [False, True], ui.COLLECTION_LEVELS[1]: [False, True]})
    assert task.start()
    assert task.completed == 6 and task.defeats == 2 and task.collection_defeat_streak == 0
    assert state['launches'] == [ui.COLLECTION_LEVELS[0]]*2+[ui.COLLECTION_LEVELS[1]]*2+list(ui.COLLECTION_LEVELS[2:])


@pytest.mark.parametrize('fault', ['unavailable', 'deadline', 'stop', 'unknown_tick', 'technical'])
def test_collection_faults_keep_progress_and_never_count_as_strength_defeats(runtime, monkeypatch, tmp_path, fault):
    from utils import paths
    from utils.pause import RunStopRequested
    module, _, _, _, auto = runtime
    monkeypatch.setattr(paths, 'error_screenshots_dir', lambda: tmp_path)
    task, state = collection_world(runtime, monkeypatch, done=ui.COLLECTION_LEVELS[:2], fault=fault)
    expected = {'deadline': module.UnknowableTimeout, 'stop': RunStopRequested}.get(fault, module.UnknowableReviewRequired)
    with pytest.raises(expected):
        task.start()
    assert task.collection_defeat_streak == task.defeats == task.restarts == 0
    assert task.completed == (0 if fault == 'unavailable' else 2)
    assert len(state['launches']) <= 1
    if fault == 'unknown_tick':
        assert task.goal_won and state['page'] == 'home'
    auto.press_mouse.assert_not_called()


def test_collection_production_recovers_technical_step_in_same_task(runtime, monkeypatch):
    task, state = collection_world(runtime, monkeypatch, done=ui.COLLECTION_LEVELS[:5], fault='technical', development=False)
    assert task.start()
    assert task.completed == 6 and task.collection_done == set(ui.COLLECTION_LEVELS)
    assert task.restarts == 1 and task.defeats == task.collection_defeat_streak == 0
    assert state['launches'] == [ui.COLLECTION_LEVELS[5]]*2


@pytest.mark.parametrize('suffix', ['', '·', '›'])
def test_collection_switches_from_fractal_home_before_selecting_levels(runtime, monkeypatch, suffix):
    task, state = collection_world(runtime, monkeypatch, done=ui.COLLECTION_LEVELS[:5], home_mode='分形档案', footer_suffix=suffix)
    assert task.start()
    assert state['actions'][0] == ('click', 'home', (1810, 948))
    assert state['launches'] == [ui.COLLECTION_LEVELS[5]] and task.completed == 6


@pytest.mark.parametrize('suffix', ['', '·', '›'])
def test_fractal_switches_back_from_collection_home_before_resuming(runtime, suffix):
    module, _, _, _, auto = runtime
    task = module.UnknowableDomain()
    def frame(labels):
        value = ui.Frame(auto.screenshot, [ui.Label(text, point) for text, point in labels])
        value.match = lambda *args, **kwargs: None
        return value
    collection = frame([('不可知域', (150, 80)), ('重整模型', (120, 1000)), ('分形档案'+suffix, (1810, 948))])
    fractal = frame([('不可知域', (150, 80)), ('谁人的陵寝', (1200, 500)), ('庸众集', (1810, 948))])
    resume = frame([('继续进度', (1680, 970))])
    field = frame([('(1/4)第一位面-区域-战斗', (168, 28))])
    task._observe = Mock(side_effect=[collection, fractal, resume, field])
    assert task._enter() is field
    assert [call.args[0][0] for call in auto.click_element_with_pos.call_args_list] == [
        (1810, 948), (1200, 500), (1680, 970)]


@pytest.mark.parametrize('saved', [None, ui.COLLECTION_LEVELS[2]])
def test_collection_resume_search_never_starts_a_new_match(runtime, monkeypatch, saved):
    module, _, _, _, _ = runtime
    task, state = collection_world(runtime, monkeypatch, saved=saved)
    if saved:
        assert task._enter(resume_only=True).page == 'field'
        assert task.collection_current == saved and task.tendency == '终结技'
        assert state['resumes'] == [saved]
    else:
        with pytest.raises(module.UnknowableError, match='未找到可继续'):
            task._enter(resume_only=True)
        assert state['page'] == 'home' and not state['resumes']
    assert not state['launches'] and task.defeats == 0


def test_collection_resume_uses_new_frame_after_saved_tendency_arrives(runtime):
    module, _, config, _, auto = runtime
    config['unknowable_mode'] = '庸众集'
    task = module.UnknowableDomain()
    labels = [ui.Label('伟大谎言', (165, 80))]
    old = ui.Frame(auto.screenshot, labels+[ui.Label('继续进度', (1660, 970))])
    fresh = ui.Frame(auto.screenshot, labels+[ui.Label('终结技', (1300, 835)), ui.Label('继续进度', (1680, 970))])
    field = ui.Frame(auto.screenshot, [ui.Label('(1/4)第一位面-区域-战斗', (168, 28))])
    task._observe = Mock(side_effect=[fresh, field])
    assert CollectionRun(task)._resume(old, '伟大谎言') is field
    auto.click_element_with_pos.assert_called_once_with(((1680, 970), (1680, 970)))


@pytest.mark.parametrize('mode,value,minutes', [('分形档案', None, 240), ('庸众集', None, 240),
                                              ('分形档案', 2, 2), ('庸众集', 2, 2)])
def test_modes_share_default_four_hour_and_explicit_match_limit(runtime, mode, value, minutes):
    module, clock, config, _, _ = runtime
    config.update(unknowable_mode=mode, unknowable_time_limit=value)
    task = module.UnknowableDomain()
    task._observe = Mock(return_value=collection_home(ui.COLLECTION_LEVELS))
    task._run_one = Mock()
    before = clock.now
    assert task.start(resume=True)
    assert task.deadline == before+minutes*60


@pytest.mark.parametrize('mode', ui.MODES)
def test_explicit_zero_limit_allows_unlimited_match_in_both_modes(runtime, mode):
    module, _, config, _, auto = runtime
    config.update(unknowable_mode=mode, unknowable_time_limit=0)
    task = module.UnknowableDomain()
    task._observe = Mock(return_value=collection_home(ui.COLLECTION_LEVELS))
    task._run_one = Mock()
    assert task.start(resume=True)
    assert task.deadline is None


@pytest.mark.parametrize('initial_labels', [
    pytest.param([ui.Label('点击领取今日补给', (960, 880))], id='monthly_card'),
    pytest.param([ui.Label('(1/4)第一位面-区域-战斗', (168, 28))], id='field'),
    pytest.param([ui.Label('战斗失败', (960, 260))], id='defeat'),
])
def test_collection_non_takeover_start_always_enters_via_navigation(runtime, monkeypatch, initial_labels):
    """庸众集按设置运行时不检测对局内画面，始终先经常规导航进入。"""
    module, _, config, _, auto = runtime
    config['unknowable_mode'] = '庸众集'
    task = module.UnknowableDomain(preserve_run=True)
    initial = ui.Frame(auto.screenshot, initial_labels)
    initial.match = lambda *args, **kwargs: None
    done_home = collection_home(ui.COLLECTION_LEVELS)
    state = dict(page='initial')
    frames = {
        'initial': initial,
        'expansion': ui.Frame(auto.screenshot, [ui.Label('扩展装置', (126, 65)), ui.Label('不可知域', (920, 560))]),
        'home': done_home,
    }
    frames['expansion'].match = lambda *args, **kwargs: None
    task._observe = Mock(side_effect=lambda: frames[state['page']])
    task._run_one = Mock()
    task._reenter_area = Mock()
    auto.click_element_with_pos.side_effect = lambda box, **_: state.update(page='home') or True
    navigate = Mock(side_effect=lambda target: state.update(page='expansion'))
    monkeypatch.setattr(module, 'screen', SimpleNamespace(change_to=navigate))

    assert task.start(resume=False) is True
    navigate.assert_called_once_with('universe_expansion')
    task._run_one.assert_not_called()
    task._reenter_area.assert_not_called()

