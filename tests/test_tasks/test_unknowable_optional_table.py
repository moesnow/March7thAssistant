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


def test_workbench_rotation_switches_to_slot2_for_aha_and_restores_on_abandon(runtime, monkeypatch):
    module, clock, _, _, auto = runtime
    task = module.UnknowableDomain(preserve_run=True)
    task.stage = ui.Stage(1, 4, '首领')
    base = [ui.Label('(4/4)第一位面-区域-首领', (168, 28)), ui.Label('星神★阿哈', (1724, 321))]
    events = []

    def press_key(name, wait_time=.12):
        events.append(('key', name))
        return True

    def rotate(offset):
        events.append(('rotate', offset))
        clock.sleep(.01)

    auto.press_key.side_effect = press_key
    task._rotate = Mock(side_effect=rotate)
    monkeypatch.setattr(ui.Frame, 'read', lambda image: ui.Frame(image, base, ocr_read=True))

    # 首帧可见调试台文字时不需要转圈，也不切 2 号位。
    direct = ui.Frame(auto.screenshot, [*base, ui.Label('区域-调试台', (1270, 612))])
    bench_menu = ui.Frame(auto.screenshot, [ui.Label('造物调试台', (165, 80)), ui.Label('权杖改装', (1260, 712))])
    monkeypatch.setattr(ui.Frame, 'read', lambda image: bench_menu)
    assert task._open_workbench(direct) is bench_menu
    assert events == [('key', 'f')]
    assert task._workbench_switched_slot is False

    # 首帧看不到调试台时：首次旋转前先切 2 号位，放弃返回大世界后切回 1 号位。
    events.clear()
    monkeypatch.setattr(ui.Frame, 'read', lambda image: ui.Frame(image, base, ocr_read=True))
    initial = ui.Frame(auto.screenshot, base)
    result = task._open_workbench(initial)
    assert result.page == 'field'
    assert events[0] == ('key', '2')
    assert events[1] == ('rotate', 570)
    assert events[-1] == ('key', '1')
    assert sum(1 for kind, key in events if kind == 'key' and key == '2') == 1
    assert sum(1 for kind, key in events if kind == 'key' and key == '1') == 1
    assert task._workbench_switched_slot is False


@pytest.mark.parametrize('bench_fails', [False, True])
def test_workbench_rotation_restores_slot1_only_after_returning_to_field(runtime, monkeypatch, bench_fails):
    from tasks.weekly import unknowable_workbench

    module, clock, _, _, auto = runtime
    task = module.UnknowableDomain(preserve_run=True)
    task.stage = ui.Stage(1, 4, '首领')
    base = [ui.Label('(4/4)第一位面-区域-首领', (168, 28)), ui.Label('星神★阿哈', (1724, 321))]
    initial = ui.Frame(auto.screenshot, base)
    bench_menu = ui.Frame(auto.screenshot, [ui.Label('造物调试台', (165, 80)),
                                            ui.Label('权杖改装', (1260, 712)),
                                            ui.Label('500', (1740, 66))])
    field_after = ui.Frame(auto.screenshot, base)
    events = []
    state = dict(turns=0, opened=False, escaped=False)

    def press_key(name, wait_time=.12):
        events.append(('key', name))
        if name == 'f':
            state['opened'] = True
        elif name == 'esc':
            state['escaped'] = True
        return True

    def rotate(offset):
        state['turns'] += 1
        events.append(('rotate', offset))
        clock.sleep(.01)

    def read(image):
        if state['escaped']:
            return field_after
        if state['opened']:
            return bench_menu
        if state['turns'] >= 1:
            return ui.Frame(image, [*base, ui.Label('区域-调试台', (1270, 612))], ocr_read=True)
        return initial

    def run_bench(self, frame, **kwargs):
        events.append(('bench_run', frame.page))
        # 打开调试台期间绝不能在菜单里提前按 1。
        assert ('key', '1') not in events
        if bench_fails:
            raise module.UnknowableError('调试台模拟异常')
        return field_after

    auto.press_key.side_effect = press_key
    task._rotate = Mock(side_effect=rotate)
    monkeypatch.setattr(ui.Frame, 'read', read)
    monkeypatch.setattr(unknowable_workbench.Workbench, 'run', run_bench)

    result = task._use_workbench(initial)
    assert result.page == 'field'
    assert task._workbench_switched_slot is False
    assert events[0] == ('key', '2')
    assert events[1] == ('rotate', 570)
    assert ('key', 'f') in events
    assert ('bench_run', 'bench_menu') in events
    assert events[-1] == ('key', '1')
    assert events.index(('bench_run', 'bench_menu')) < events.index(('key', '1'))
