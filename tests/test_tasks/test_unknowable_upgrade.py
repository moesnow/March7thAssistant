from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PIL import Image

from tasks.weekly import unknowable_ui as ui
from tests.test_tasks.test_unknowable import runtime, EventHandoffStop


def upgrade_world(runtime, monkeypatch, *, fault=None):
    from tasks.weekly import unknowable_workbench as workbench
    from utils.pause import RunStopRequested
    module, clock, _, control, auto = runtime
    monkeypatch.setattr(workbench, 'time', SimpleNamespace(monotonic=clock.monotonic))
    task = module.UnknowableDomain(preserve_run=True)
    task.workbench_enabled = True
    task.rewrite_limit = 0
    task.stage = ui.Stage(2, 8, '首领')
    task.finished_stage = (2, 8)
    task._next_region = Mock(side_effect=EventHandoffStop('upgraded'))
    state = dict(page='details', selected=False, selected_at=0, upgraded=False, paid=0, captures=0, actions=[], receipt_at=0)

    def capture():
        state['captures'] += 1
        clock.sleep(.05)
        if state['selected'] and state['page'] == 'details':
            if fault == 'capture_once' and state['captures'] == 2 or fault == 'unavailable':
                raise RuntimeError('改装详情截图短暂不可用')
            if fault == 'stop':
                control.checkpoint.side_effect = RunStopRequested()
            elif fault == 'deadline':
                clock.now = task.deadline
        if state['page'] == 'paying' and clock.now >= state['receipt_at']:
            state['page'] = 'close'

    def read(*args, **kwargs):
        page = state['page']
        if page == 'details':
            name = '能源改-阻滞' if state['selected'] else '能源改-阴滞'
            title = '尚未显示' if fault == 'late_detail' and clock.now < state['selected_at']+1 else '能源改-阻滞'
            labels = [ui.Label('权杖改装', (165, 80)), ui.Label('643', (1740, 66)),
                      ui.Label(name, (150, 350)), ui.Label(title, (1510, 142)), ui.Label('改装预览', (1660, 982))]
            if state['upgraded']:
                labels.append(ui.Label('已满级', (150, 430)))
        elif page == 'preview':
            labels = [ui.Label('改装预览', (960, 98)), ui.Label('500', (1570, 1000)), ui.Label('改装', (1748, 1004))]
        elif page == 'close':
            labels = [ui.Label('权杖改装', (960, 87)), ui.Label('能源改-阻滞', (960, 485)), ui.Label('点击空白处关闭', (960, 800))]
        elif page == 'menu':
            labels = [ui.Label('造物调试台', (165, 80)), ui.Label('组件合成', (1300, 500))]
        elif page == 'synthesis':
            labels = [ui.Label('组件合成', (165, 80)), ui.Label('剩余次数0', (1300, 1000))]
        elif page == 'field':
            labels = [ui.Label('(8/8)第二位面-区域-首领', (168, 28))]
        else:
            labels = []
        frame = ui.Frame(auto.screenshot, labels)
        frame.match = lambda *args, **kwargs: None
        frame.light_button = lambda area: True
        return frame

    def click(box):
        point = box[0]
        state['actions'].append((state['page'], point))
        if state['page'] == 'details':
            if point == (150, 280):
                state['selected'] = True
                state['selected_at'] = clock.now
            else:
                assert point == (1660, 982) and state['selected']
                state['page'] = 'preview'
        elif state['page'] == 'preview':
            assert point == (1748, 1004)
            state['paid'] += 1
            assert state['paid'] == 1
            state.update(page='paying', upgraded=True, receipt_at=clock.now+(4 if fault == 'late_receipt' else .1))
        elif state['page'] == 'menu':
            assert point == (1300, 500)
            state['page'] = 'synthesis'
        else:
            raise AssertionError(f'不应点击 {state["page"]}')

    def key(name, **kwargs):
        assert name == 'esc'
        state['page'] = {'close': 'details', 'details': 'menu', 'synthesis': 'menu', 'menu': 'field'}[state['page']]

    auto.take_screenshot.side_effect = capture
    auto.click_element_with_pos.side_effect = click
    auto.press_key.side_effect = key
    monkeypatch.setattr(ui.Frame, 'read', read)
    return task, state


@pytest.mark.parametrize('fault', [None, 'capture_once', 'late_detail', 'late_receipt', 'unavailable', 'stop', 'deadline'])
def test_upgrade_rechecks_current_card_name_through_real_entry(runtime, monkeypatch, tmp_path, fault):
    from utils import paths
    from utils.pause import RunStopRequested
    module, _, _, _, _ = runtime
    monkeypatch.setattr(paths, 'error_screenshots_dir', lambda: tmp_path)
    task, state = upgrade_world(runtime, monkeypatch, fault=fault)
    expected = {'stop': RunStopRequested, 'deadline': module.UnknowableTimeout,
                'unavailable': module.UnknowableReviewRequired}.get(fault, EventHandoffStop)
    with pytest.raises(expected):
        task.start(resume=True)
    assert state['paid'] == (0 if fault in ('stop', 'deadline', 'unavailable') else 1)
    assert task.defeats == task.restarts == 0 and task.finished_stage == (2, 8)
    assert not task.held
    if state['paid']:
        assert task.workbench_counts['upgraded'] == 1 and task.workbench_done == {(2, 8)}


@pytest.mark.parametrize('right,point,expected', [('能源改-阻滞', (150, 280), True),
                                               ('推演改-终论', (150, 280), False),
                                               ('能源改-阻滞', (375, 280), False)])
def test_upgrade_selection_requires_current_card_and_matching_details(right, point, expected):
    frame = ui.Frame(Image.new('RGB', (1920, 1080)), [ui.Label('权杖改装', (165, 80)),
                     ui.Label('能源改-阻滞', (150, 350)), ui.Label(right, (1510, 142))])
    assert bool(ui.upgrade_selection(frame, point)) is expected
