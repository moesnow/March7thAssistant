from unittest.mock import Mock

import pytest
from PIL import Image

from tasks.weekly import unknowable_ui as ui
from tests.test_tasks.test_unknowable import runtime, EventHandoffStop
from tests.test_tasks.test_unknowable_target import target_image


def missing_battle_world(runtime, monkeypatch, *, fault=None, task_class=None, stage=None):
    from utils.pause import RunStopRequested

    module, clock, _, control, auto = runtime
    task = (task_class or module.UnknowableDomain)(preserve_run=True)
    task.stage = stage or ui.Stage(1, 2, '战斗')
    task.finished_stage = (1, 1)
    initial = task.stage
    native_target = target_image()
    blank = Image.new('RGB', (1920, 1080))
    state = dict(reentries=0, attacks=0, attack_at=None, second_attack_at=None, steps=0, f=0,
                 advanced=False, read_failed=False, capture_failed=False, navigation=0, budget=[])

    def capture():
        clock.sleep(.01)
        if state['reentries'] and (fault == 'unavailable' or fault == 'capture_once' and not state['capture_failed']):
            state['capture_failed'] = True
            raise RuntimeError('重进后截图暂不可用')
        target = not state['reentries'] or fault in ('still_target', 'battle_after_reentry')
        auto.screenshot = native_target if target else blank
        return True

    def read(image):
        clock.sleep(.1)
        if state['reentries'] and fault == 'ocr_once' and not state['read_failed']:
            state['read_failed'] = True
            raise RuntimeError('重进后 OCR 暂不可用')
        battle = (fault == 'late_battle' and state['attack_at'] is not None and clock.now-state['attack_at'] > 15
                  or fault == 'battle_after_reentry' and state['second_attack_at'] is not None)
        labels = [] if battle or fault == 'unknown' and state['reentries'] else [ui.Label(
            '(3/4)第一位面-区域-战斗' if state['advanced'] else
            f'({initial.area}/{initial.total})第{("一二三四")[initial.plane-1]}位面-区域-{initial.kind}', (168, 28))]
        if state['steps'] >= 2:
            labels.append(ui.Label('区域-战斗', (1270, 612)))
        frame = ui.Frame(image, labels)
        frame.match = lambda path, *args, **kwargs: (1600, 40) if battle and path.endswith('battle_speed.png') else None
        return frame

    def attack(**kwargs):
        state['attacks'] += 1
        if state['attack_at'] is None:
            state['attack_at'] = clock.now
        if state['reentries'] and state['second_attack_at'] is None:
            state['second_attack_at'] = clock.now
        return True

    def reenter(frame, **kwargs):
        assert frame.page == 'field'
        state['reentries'] += 1
        state['budget'].append(task.operation_deadline)
        clock.sleep(20)
        if fault == 'stop_reentry':
            control.checkpoint.side_effect = RunStopRequested()
        elif fault == 'deadline_reentry':
            clock.now = task.operation_deadline
        elif fault == 'total_reentry':
            clock.now = task.deadline
        return task._observe()

    def key(name, **kwargs):
        if name == '1':
            return True
        assert name == 'w' and state['reentries'] == 1
        state['steps'] += 1
        if fault == 'stop_exit':
            control.checkpoint.side_effect = RunStopRequested()
        elif fault == 'deadline_exit':
            clock.now = task.operation_deadline
        elif fault == 'total_exit':
            clock.now = task.deadline
        return True

    def down(name):
        if name == 'f':
            assert state['steps'] >= 2
            state['f'] += 1
            state['advanced'] = True

    def battle(frame):
        assert frame.page == 'battle' and task.operation_deadline is None
        raise EventHandoffStop('battle')

    original_navigation = task._next_region
    def navigate(frame):
        state['navigation'] += 1
        state['budget'].append(task.operation_deadline)
        if fault == 'exit_unavailable':
            raise module.UnknowableError('出口持续不可用')
        return original_navigation(frame)

    original_fight = task._fight
    def fight(frame):
        if state['advanced']:
            raise EventHandoffStop('advanced')
        return original_fight(frame)

    auto.take_screenshot.side_effect = capture
    auto.press_mouse.side_effect = attack
    auto.press_key.side_effect = key
    auto.press_key_down.side_effect = down
    task._reenter_area = Mock(side_effect=reenter)
    task._next_region = navigate
    task._fight = fight
    task._battle = Mock(side_effect=battle)
    task._prompt = lambda frame: state['steps'] >= 2
    task._rotate = Mock(side_effect=AssertionError('入口已居中'))
    monkeypatch.setattr(ui.Frame, 'read', read)
    monkeypatch.setattr(ui, 'portal_targets', lambda frame: (ui.Portal('red', (960, 350), 60),))
    return task, state


@pytest.mark.parametrize('fault', [None, 'capture_once', 'ocr_once', 'late_battle', 'battle_after_reentry',
                                   'still_target', 'unknown', 'unavailable', 'stop_reentry', 'deadline_reentry',
                                   'stop_exit', 'deadline_exit', 'total_reentry', 'total_exit', 'exit_unavailable'])
def test_missing_battle_rechecks_once_and_uses_actual_exit_without_claiming_victory(runtime, monkeypatch, tmp_path, fault):
    from utils import paths
    from utils.pause import RunStopRequested

    module, _, _, _, _ = runtime
    monkeypatch.setattr(paths, 'error_screenshots_dir', lambda: tmp_path)
    task, state = missing_battle_world(runtime, monkeypatch, fault=fault)
    expected = {'stop_reentry': RunStopRequested, 'stop_exit': RunStopRequested,
                'deadline_reentry': module.UnknowableReviewRequired, 'deadline_exit': module.UnknowableReviewRequired,
                'total_reentry': module.UnknowableTimeout, 'total_exit': module.UnknowableTimeout,
                'still_target': module.UnknowableReviewRequired, 'unknown': module.UnknowableReviewRequired,
                'unavailable': module.UnknowableReviewRequired, 'exit_unavailable': module.UnknowableReviewRequired}.get(fault, EventHandoffStop)
    with pytest.raises(expected):
        task.start(resume=True)
    assert not task.held and not task.final_won and task.completed == task.defeats == task.restarts == 0
    assert state['reentries'] == int(fault != 'late_battle')
    assert len(set(state['budget'])) <= 1
    if fault in (None, 'capture_once', 'ocr_once'):
        assert state['advanced'] and state['f'] == 1 and state['navigation'] == 1
        assert task.stage.key == (1, 3) and task.finished_stage == (1, 2)
    else:
        assert not state['advanced'] and not state['f'] and task.stage.key == (1, 2)
    if fault in ('late_battle', 'battle_after_reentry'):
        task._battle.assert_called_once()


@pytest.mark.parametrize('stage', [ui.Stage(1, 4, '首领'), ui.Stage(2, 4, '精英')])
def test_missing_boss_or_elite_battle_never_uses_ordinary_exit_fallback(runtime, monkeypatch, tmp_path, stage):
    from utils import paths
    module, _, _, _, _ = runtime
    monkeypatch.setattr(paths, 'error_screenshots_dir', lambda: tmp_path)
    task, state = missing_battle_world(runtime, monkeypatch, stage=stage)
    with pytest.raises(module.UnknowableReviewRequired):
        task.start(resume=True)
    assert not state['reentries'] and not state['navigation'] and not state['f']
    assert not task.final_won and task.completed == 0 and not task.held
