from unittest.mock import Mock

import pytest
from PIL import Image, ImageDraw

from tasks.weekly import unknowable_ui as ui
from tests.test_tasks.test_unknowable import runtime, EventHandoffStop


def tracking_image():
    image = Image.new('RGB', (1920, 1080))
    ImageDraw.Draw(image).polygon(((992, 250), (1030, 364), (954, 364)), fill=(255, 55, 0))
    return image


@pytest.mark.parametrize('previous,expected', [(None,(978,306)), (ui.Portal('blue',(390,324),183),(978,306)),
                                             (ui.Portal('red',(390,324),183),None),
                                             (ui.Portal('red',(390,324),183),(400,306))])
def test_color_tracking_requires_a_verified_nearby_red_target(previous,expected):
    assert ui.track_portal(ui.Frame(tracking_image()),previous,expected) is None


def test_background_without_the_portal_does_not_keep_tracking():
    image=tracking_image()
    ImageDraw.Draw(image).rectangle((930,220,1060,400),fill='black')
    assert ui.track_portal(ui.Frame(image),ui.Portal('red',(390,324),183),(978,306)) is None


def occluded_tracking_world(runtime,monkeypatch,*,fault=None,gain=1.2,task_class=None):
    from module.automation.background_input import InputInterrupted
    from utils.pause import RunStopRequested

    module,clock,_,control,auto=runtime
    task=(task_class or module.UnknowableDomain)(preserve_run=True)
    task.stage=ui.Stage(3,5,'休整')
    task.finished_stage=(3,5)
    native=tracking_image()
    state=dict(x=390.,reads=0,turns=0,steps=0,f=0,sent_at=None,advanced=False,failed=False,actions=[])

    def capture():
        clock.sleep(.01)
        if state['turns']:
            if fault=='capture_once' and not state['failed'] or fault=='unavailable':
                state['failed']=True
                raise RuntimeError('转向后截图暂不可用')
        shifted=Image.new('RGB',(1920,1080))
        shifted.paste(native,(round(state['x']-992),0))
        auto.screenshot=shifted
        return True

    def read(image):
        clock.sleep(.1)
        if state['turns'] and fault=='ocr_once' and not state['failed']:
            state['failed']=True
            raise RuntimeError('转向后文字暂不可读')
        state['reads']+=1
        if state['sent_at'] is not None and clock.now-state['sent_at']>=(2 if fault=='late_receipt' else 0):
            state['advanced']=True
        labels=[ui.Label('(6/6)第三位面-区域-首领' if state['advanced'] else '(5/6)第三位面-区域-休整',(168,28))]
        if state['steps']>=4 and fault!='never_ready':
            labels.append(ui.Label('区域-首领',(1270,612)))
        frame=ui.Frame(image,labels)
        frame.match=lambda *args,**kwargs:None
        return frame

    def rotate(offset):
        state['turns']+=1
        state['actions'].append(('rotate',offset))
        state['x']-=round(max(-240,min(240,offset*.42)))*gain
        clock.sleep(.2)
        if fault=='stop':
            control.checkpoint.side_effect=RunStopRequested()
        elif fault=='deadline':
            clock.now=task.deadline
        elif fault=='input':
            raise InputInterrupted('输入已停止')

    def key(name,**kwargs):
        assert name=='w' and abs(state['x']-960)<70
        state['steps']+=1
        state['actions'].append(('tap',name))

    def down(name):
        assert name=='f' and state['steps']>=4
        state['f']+=1
        state['sent_at']=clock.now

    def portals(frame):
        if not state['turns'] and fault!='no_seed':
            return (ui.Portal('red',(390,324),183),)
        return ()

    auto.take_screenshot.side_effect=capture
    auto.press_key.side_effect=key
    auto.press_key_down.side_effect=down
    task._rotate=Mock(side_effect=rotate)
    task._prompt=lambda frame:state['steps']>=4 and fault!='never_ready'
    task._fight=Mock(side_effect=EventHandoffStop('advanced'))
    task._reenter_area=Mock(side_effect=module.UnknowableError('未确认入口，保留现场'))
    monkeypatch.setattr(ui.Frame,'read',read)
    monkeypatch.setattr(ui,'portal_targets',portals)
    tracked=Mock(wraps=ui.track_portal)
    monkeypatch.setattr(ui,'track_portal',tracked)
    return task,state,tracked


@pytest.mark.parametrize('fault',[None,'capture_once','ocr_once','late_receipt','unavailable','stop','deadline','input','no_seed','never_ready'])
def test_occluded_portal_tracking_runs_through_task_entry_and_honors_fault_bounds(runtime,monkeypatch,tmp_path,fault):
    from module.automation.background_input import InputInterrupted
    from utils import paths
    from utils.pause import RunStopRequested

    module,_,_,_,_=runtime
    monkeypatch.setattr(paths,'error_screenshots_dir',lambda:tmp_path)
    task,state,tracked=occluded_tracking_world(runtime,monkeypatch,fault=fault)
    expected={'unavailable':module.UnknowableReviewRequired,'stop':RunStopRequested,'deadline':module.UnknowableTimeout,
              'input':InputInterrupted,'no_seed':module.UnknowableReviewRequired,'never_ready':module.UnknowableReviewRequired}.get(fault,EventHandoffStop)
    with pytest.raises(expected):
        task.start(resume=True)
    assert not task.held and not task.final_won and task.completed==task.defeats==task.restarts==0
    assert state['advanced'] is (expected is EventHandoffStop)
    assert state['f']==int(expected is EventHandoffStop)
    if expected is EventHandoffStop:
        assert task.stage.key==(3,6) and task.finished_stage==(3,5)
        assert state['steps']==4 and tracked.call_count<=8
    else:
        assert task.stage.key==task.finished_stage==(3,5)
    if fault=='no_seed':
        assert not tracked.called
    if fault=='never_ready':
        assert state['steps']<=90


@pytest.mark.parametrize('gain',[.8,1.6])
def test_tracking_tolerates_observed_camera_motion_variation(runtime,monkeypatch,gain):
    task,state,_=occluded_tracking_world(runtime,monkeypatch,gain=gain)
    with pytest.raises(EventHandoffStop):
        task.start(resume=True)
    assert state['advanced'] and state['f']==1
