from unittest.mock import Mock

import pytest

from tasks.weekly import unknowable_ui as ui
from tests.test_tasks.test_unknowable import runtime, EventHandoffStop


def alignment_progress_world(runtime,monkeypatch,*,delay=2,pattern='progress',fault=None,task_class=None):
    from utils.pause import RunStopRequested

    module,clock,_,control,auto=runtime
    task=(task_class or module.UnknowableDomain)(preserve_run=True)
    task.stage=ui.Stage(3,2,'战斗')
    task.finished_stage=(3,2)
    sequence=[-658,-431,-273,-177,-116,-76,-44]
    if pattern=='repeat':
        sequence=[-658,-431,-431,-273,-177,-116,-76,-44]
    state=dict(index=0,turns=0,bypasses=0,after_a=False,reentry_w=0,ready=False,steps=0,f=0,
               advanced=False,capture_failed=False,actions=[])

    def offset():
        if state['ready']:
            return 0
        if pattern in ('oscillate','blocked'):
            return 260 if state['index']%2 else -260
        return sequence[min(state['index'],len(sequence)-1)]

    def capture():
        clock.sleep(.01)
        if fault=='capture_once' and state['turns']>=2 and not state['capture_failed']:
            state['capture_failed']=True
            raise RuntimeError('对准时截图暂时不可用')

    def read(image):
        clock.sleep(delay)
        labels=[ui.Label('(3/6)第三位面-区域-战斗' if state['advanced'] else '(2/6)第三位面-区域-战斗',(168,28))]
        if state['ready'] or state['steps']:
            labels.append(ui.Label('区域-战斗',(1270,612)))
        frame=ui.Frame(image,labels)
        frame.match=lambda *args,**kwargs:None
        return frame

    def rotate(value):
        state['turns']+=1
        state['index']+=1
        state['actions'].append(('rotate',value))
        clock.sleep(.2)
        if fault=='stop':
            control.checkpoint.side_effect=RunStopRequested()
        elif fault=='deadline':
            clock.now=task.deadline

    def key(name,**kwargs):
        assert name=='w' and abs(offset())<=65
        state['steps']+=1
        state['actions'].append(('tap',name))

    def down(name):
        state['actions'].append(('down',name))
        if name=='a':
            state['after_a']=True
            state['bypasses']+=1
        elif name=='w':
            if state['after_a']:
                state['after_a']=False
                state['index']=0
                state['ready']=pattern=='oscillate'
            else:
                assert not state['reentry_w'] and getattr(task._reenter_area,'called',False)
                state['reentry_w']+=1
        else:
            assert name=='f' and (state['steps'] or state['ready'])
            state['f']+=1
            state['advanced']=True

    auto.take_screenshot.side_effect=capture
    auto.press_key.side_effect=key
    auto.press_key_down.side_effect=down
    task._rotate=Mock(side_effect=rotate)
    task._prompt=lambda frame:state['ready'] or bool(state['steps'])
    task._fight=Mock(side_effect=EventHandoffStop('advanced'))
    monkeypatch.setattr(ui.Frame,'read',read)
    monkeypatch.setattr(ui,'portal_targets',lambda frame:(ui.Portal('red',(960+offset(),300),350),))
    return task,state


@pytest.mark.parametrize('delay',[1,2,4])
@pytest.mark.parametrize('pattern',['progress','repeat'])
def test_slow_but_converging_native_offsets_never_trigger_sideways_bypass(runtime,monkeypatch,delay,pattern):
    task,state=alignment_progress_world(runtime,monkeypatch,delay=delay,pattern=pattern)
    with pytest.raises(EventHandoffStop):
        task.start(resume=True)
    assert state['advanced'] and state['f']==1 and not state['bypasses']
    assert task.stage.key==(3,3) and task.finished_stage==(3,2)
    assert not task.final_won and not task.held


@pytest.mark.parametrize('fault',['capture_once','stop','deadline'])
def test_alignment_progress_rechecks_capture_and_honors_stop_and_total_deadline(runtime,monkeypatch,fault):
    from utils.pause import RunStopRequested
    module,_,_,_,_=runtime
    task,state=alignment_progress_world(runtime,monkeypatch,fault=fault)
    expected=RunStopRequested if fault=='stop' else module.UnknowableTimeout if fault=='deadline' else EventHandoffStop
    with pytest.raises(expected):
        task.start(resume=True)
    assert not state['bypasses'] and not task.held and not task.final_won
    assert state['advanced'] is (fault=='capture_once')
    assert state['f']==int(fault=='capture_once')


@pytest.mark.parametrize('pattern',['oscillate','blocked'])
def test_no_alignment_progress_still_uses_bounded_bypass(runtime,monkeypatch,tmp_path,pattern):
    from utils import paths
    module,_,_,_,_=runtime
    monkeypatch.setattr(paths,'error_screenshots_dir',lambda:tmp_path)
    task,state=alignment_progress_world(runtime,monkeypatch,pattern=pattern)
    task._reenter_area=Mock(side_effect=module.UnknowableError('重进入口仍不可达'))
    with pytest.raises(EventHandoffStop if pattern=='oscillate' else module.UnknowableReviewRequired):
        task.start(resume=True)
    assert state['bypasses']==(1 if pattern=='oscillate' else 2)
    assert state['advanced'] is (pattern=='oscillate')
    assert task._reenter_area.call_count==int(pattern=='blocked')
    assert not task.held and not task.final_won
