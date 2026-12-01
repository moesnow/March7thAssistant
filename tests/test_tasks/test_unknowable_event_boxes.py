from unittest.mock import Mock

import pytest

from tasks.weekly import unknowable_ui as ui
from tests.test_tasks.test_unknowable import runtime, EventHandoffStop


NATIVE_FULL=((684,65),(1038,570))
NATIVE_CROP=((665,124),(1033,586))


def test_native_same_painting_with_shifted_crop_center_is_counted_once():
    assert abs(sum(point[1] for point in NATIVE_FULL)/2-sum(point[1] for point in NATIVE_CROP)/2)>30
    assert ui.distinct_event_boxes([NATIVE_FULL,NATIVE_CROP])==[NATIVE_FULL]


@pytest.mark.parametrize('boxes,expected',[
    ([((100,100),(300,400)),((110,110),(290,390))],1),
    ([((100,100),(300,400)),((150,200),(250,300))],1),
    ([((100,100),(300,400)),((320,100),(520,400))],2),
    ([((100,100),(300,400)),((270,100),(470,400))],2),
    ([((100,100),(100,400)),((100,100),(300,400))],1),
    ([],0),
])
def test_event_overlap_deduplication_preserves_distinct_paintings(boxes,expected):
    assert len(ui.distinct_event_boxes(boxes))==expected


def event_box_count_world(runtime,monkeypatch,*,kind='crop',fault=None,task_class=None):
    from utils.pause import RunStopRequested

    module,clock,_,control,auto=runtime
    task=(task_class or module.UnknowableDomain)(preserve_run=True)
    task.stage=ui.Stage(2,6,'遭遇')
    task.finished_stage=(2,5)
    needed=2 if kind=='two' else 1
    state=dict(handled=0,phase='field',reentries=0,steps=0,f=0,advanced=False,crop=0,failed=False)

    def read(image):
        labels=[ui.Label('事件',(150,80))] if state['phase']=='event' else [ui.Label(
            '(7/8)第二位面-区域-战斗' if state['advanced'] else '(6/8)第二位面-区域-遭遇',(168,28))]
        if state['phase']=='field':
            if state['handled']<needed:
                labels.append(ui.Label('事件',(1270,612)))
            elif state['steps']:
                labels.append(ui.Label('区域-战斗',(1270,612)))
        frame=ui.Frame(image,labels)
        frame.match=lambda *args,**kwargs:None
        return frame

    def find(target,mode,threshold,**kwargs):
        assert mode=='yolo_with_multiple_targets' and threshold==.2 and kwargs['take_screenshot'] is False
        if fault=='stop':
            control.checkpoint.side_effect=RunStopRequested()
        elif fault=='deadline':
            clock.now=task.deadline
        if state['handled']>=needed:
            return []
        if auto.screenshot.size==(1920,1080):
            state['crop']=0
            if kind=='full':
                return [NATIVE_FULL,NATIVE_CROP]
            if kind=='two':
                boxes=[((650,200),(800,440)),((1000,200),(1150,440))]
                return boxes[state['handled']:]
            return [NATIVE_FULL]
        state['crop']+=1
        return [((265,4),(633,466))] if kind=='crop' and state['crop']==2 else []

    def process():
        state['handled']+=1
        state['phase']='field'
        return task._observe()

    def key(name,**kwargs):
        if name=='f':
            assert state['handled']<needed
            state['phase']='event'
        else:
            assert name=='w' and state['handled']==needed
            state['steps']+=1
        return True

    def down(name):
        if name=='f':
            assert state['handled']==needed and state['steps']
            state['f']+=1
            state['advanced']=True
        else:
            assert name=='w'  # 基线误计数量后再次前进寻找不存在的画框。

    def reenter(frame,**kwargs):
        state['reentries']+=1
        return task._observe()

    auto.find_element.side_effect=find
    auto.press_key.side_effect=key
    auto.press_key_down.side_effect=down
    task._process_event=Mock(side_effect=process)
    task._reenter_area=Mock(side_effect=reenter)
    task._prompt=lambda frame:state['handled']<needed or bool(state['steps'])
    task._fight=Mock(side_effect=EventHandoffStop('advanced'))
    task._rotate=Mock(side_effect=AssertionError('画框与出口均已有交互提示'))
    monkeypatch.setattr(ui.Frame,'read',read)
    monkeypatch.setattr(ui,'portal_targets',lambda frame:(ui.Portal('red',(960,350),50),))
    return task,state


@pytest.mark.parametrize('kind',['crop','full','two'])
@pytest.mark.parametrize('fault',[None,'stop','deadline'])
def test_duplicate_event_boxes_run_through_detection_interaction_and_actual_exit(runtime,monkeypatch,tmp_path,kind,fault):
    from utils import paths
    from utils.pause import RunStopRequested

    module,_,_,_,_=runtime
    monkeypatch.setattr(paths,'error_screenshots_dir',lambda:tmp_path)
    task,state=event_box_count_world(runtime,monkeypatch,kind=kind,fault=fault)
    expected=RunStopRequested if fault=='stop' else module.UnknowableTimeout if fault=='deadline' else EventHandoffStop
    with pytest.raises(expected):
        task.start(resume=True)
    assert not task.held and not task.final_won and task.completed==task.defeats==task.restarts==0
    if fault is None:
        assert state['handled']==(2 if kind=='two' else 1) and not state['reentries']
        assert state['advanced'] and state['f']==1 and task.stage.key==(2,7) and task.finished_stage==(2,6)
    else:
        assert not state['handled'] and not state['f'] and not state['advanced']


@pytest.mark.parametrize('fault',['once','unavailable','stop','deadline'])
def test_remaining_event_read_errors_never_count_as_stable_empty_frames(runtime,fault):
    from utils.pause import RunStopRequested

    module,clock,_,_,_=runtime
    task=module.UnknowableDomain()
    task.deadline=clock.now+100
    if fault=='once':
        task._detect_event=Mock(side_effect=[RuntimeError('首帧不可用'),None,None])
        assert task._remaining_events_visible() is False and task._detect_event.call_count==3
    else:
        error=RunStopRequested() if fault=='stop' else module.UnknowableTimeout('任务总时限') if fault=='deadline' else RuntimeError('模型持续不可用')
        task._detect_event=Mock(side_effect=error)
        with pytest.raises(type(error) if fault in ('stop','deadline') else module.UnknowableError):
            task._remaining_events_visible()
        assert task._detect_event.call_count==(1 if fault in ('stop','deadline') else 4)
    assert not task.final_won and task.finished_stage is None
