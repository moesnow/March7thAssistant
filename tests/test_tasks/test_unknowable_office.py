from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from tasks.weekly import unknowable_ui as ui
from tests.test_tasks.test_unknowable import runtime, EventHandoffStop


def office_reentry_world(runtime, monkeypatch, *, fault=None, key='f', task_class=None):
    from utils.pause import RunStopRequested
    module, clock, _, control, auto = runtime
    task = (task_class or module.UnknowableDomain)(preserve_run=True)
    task.stage = ui.Stage(1, 2, '事件')
    task.event_battle_finished = (1, 2)
    task.difficulty = 3
    task.actual_difficulty = 1
    task._next_region = Mock(side_effect=EventHandoffStop('continued'))
    task._detect_event = Mock(return_value=None)
    task._configure_difficulty = Mock(side_effect=AssertionError('继续进度不能重新配置难题或开局'))
    monkeypatch.setattr(module.cfg, 'get_game_hotkey', lambda name, default: key if name == 'hotkey_interact' else default)
    state = dict(page='field', interactions=0, continued=False, pending=None, capture_failed=False, entry_started=False, clicks=[], keys=[], navigation=[])
    labels = {
        'field': [ui.Label('(2/4)第一位面-区域-事件', (168, 28))],
        'exit': [ui.Label('暂离', (1350, 897))],
        'office': [ui.Label('黑塔的办公室', (123, 28)),
                   ui.Label('黑塔' if fault == 'other_target' else '「模拟宇宙」', (1270, 612))],
        'expansion': [ui.Label('扩展装置', (126, 65)), ui.Label('不可知域', (920, 560))],
        'home': [ui.Label('谁人的陵寝', (1180, 518))],
        'resume': [ui.Label('谁人的陵寝', (164, 79)), ui.Label('追加难题+1', (357, 285)), ui.Label('继续进度', (1693, 969))],
    }

    def capture():
        clock.sleep(.05)
        if state['pending'] and clock.now >= state['pending'][0]:
            state['page'] = state['pending'][1]
            state['pending'] = None
        if state['entry_started'] and (fault == 'unavailable' or fault == 'capture_once' and not state['capture_failed']):
            state['capture_failed'] = True
            raise RuntimeError('快速入口回执截图暂不可用')

    def read(*args, **kwargs):
        frame = ui.Frame(auto.screenshot, labels.get(state['page'], []))
        frame.match = lambda path, *args, **kwargs: (170, 90) if state['page'] == 'classic' and path.endswith('universe_main.png') else None
        return frame

    def press(name, **kwargs):
        state['keys'].append(name)
        if name == 'esc':
            assert state['page'] == 'field'
            state['page'] = 'exit'
        else:
            assert name == key and state['page'] == 'office'
            state['interactions'] += 1
            state['entry_started'] = True
            assert state['interactions'] == 1
            if fault == 'classic':
                state['page'] = 'classic'
            elif fault in ('late', 'late_unknown'):
                state['pending'] = (clock.now+4, 'expansion')
                if fault == 'late_unknown':
                    state['page'] = 'unknown'
            elif fault != 'ignored':
                state['page'] = 'expansion'
            if fault == 'stop':
                control.checkpoint.side_effect = RunStopRequested()
            elif fault == 'deadline':
                clock.now = task.deadline
            return fault != 'input_receipt'

    def click(box):
        point = box[0]
        page = state['page']
        state['clicks'].append((page, point))
        if page == 'expansion':
            assert point == (1270, 570)
        state['page'] = dict(exit='office', expansion='home', home='resume', resume='field')[page]
        if page == 'resume':
            state['continued'] = True

    def navigate(target):
        assert target == 'universe_expansion' and state['pending'] is None
        state['navigation'].append(state['page'])
        state['entry_started'] = True
        clock.sleep(2 if state['page'] == 'classic' else 12)
        state['page'] = 'expansion'
        if fault == 'stop':
            control.checkpoint.side_effect = RunStopRequested()
        elif fault == 'deadline':
            clock.now = task.deadline

    # 导航会逐帧检查交互提示。这里无需记录调用，避免 Mock 持有所有帧的像素缓存。
    task._prompt = lambda frame: fault != 'no_key' and frame.has('黑塔的办公室')
    auto.take_screenshot.side_effect = capture
    auto.press_key.side_effect = press
    auto.click_element_with_pos.side_effect = click
    monkeypatch.setattr(ui.Frame, 'read', read)
    monkeypatch.setattr(module, 'screen', SimpleNamespace(change_to=navigate))
    return task, state


@pytest.mark.parametrize('fault', [None, 'capture_once', 'late', 'late_unknown', 'classic', 'ignored',
                                   'no_key', 'other_target', 'input_receipt', 'stop', 'deadline', 'unavailable'])
def test_office_f_reentry_preserves_the_same_match_and_has_navigation_fallback(runtime, monkeypatch, tmp_path, fault):
    from utils import paths
    from utils.pause import RunStopRequested
    module, _, _, _, _ = runtime
    monkeypatch.setattr(paths, 'error_screenshots_dir', lambda: tmp_path)
    task, state = office_reentry_world(runtime, monkeypatch, fault=fault)
    expected = {'stop': RunStopRequested, 'deadline': module.UnknowableTimeout,
                'unavailable': module.UnknowableReviewRequired}.get(fault, EventHandoffStop)
    with pytest.raises(expected):
        task.start(resume=True)
    assert state['interactions'] == (0 if fault in ('no_key', 'other_target') else 1)
    assert task.actual_difficulty == 1 and task.completed == task.defeats == task.restarts == 0
    assert not task.held
    assert state['continued'] is (expected is EventHandoffStop)
    assert len(state['navigation']) == (1 if fault in ('classic', 'ignored', 'no_key', 'other_target', 'input_receipt', 'unavailable') else 0)
    if state['continued']:
        assert task.finished_stage == (1, 2)
        assert state['clicks'][-1] == ('resume', (1693, 969))


def test_office_shortcut_uses_the_configured_interact_key(runtime, monkeypatch):
    task, state = office_reentry_world(runtime, monkeypatch, key='g')
    with pytest.raises(EventHandoffStop):
        task.start(resume=True)
    assert state['keys'] == ['esc', 'g'] and not state['navigation']
