from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from tasks.weekly import unknowable_ui as ui
from tests.test_tasks.test_unknowable import runtime, EventHandoffStop


def portal_burst_world(runtime, monkeypatch, *, fault=None, f_at=17, task_class=None, ui_module=None):
    from utils.pause import RunStopRequested
    module, clock, _, control, auto = runtime
    u = ui_module or ui
    task = (task_class or module.UnknowableDomain)(preserve_run=True)
    task.stage = u.Stage(1, 1, '战斗')
    task.finished_stage = (1, 1)
    state = dict(steps=0, sent=0, advanced=False, receipt_at=None, actions=[], full=[], targets=[], captures=0,
                 fault_used=False, threshold=f_at)

    def visible():
        return state['steps'] >= state['threshold'] and not state['advanced']

    def capture():
        state['captures'] += 1
        clock.sleep(.01)
        if state['steps'] == 3 and not state['sent']:
            if fault == 'capture_once' and not state['fault_used'] or fault == 'unavailable':
                state['fault_used'] = True
                return False
            if fault == 'stop':
                control.checkpoint.side_effect = RunStopRequested()
            elif fault == 'deadline':
                clock.now = task.deadline
        if state['receipt_at'] is not None and clock.now >= state['receipt_at']:
            state['advanced'] = True
        return True

    def read(*args, **kwargs):
        state['full'].append(state['steps'])
        clock.sleep(.25)
        if state['steps'] == 10 and fault == 'full_stop':
            control.checkpoint.side_effect = RunStopRequested()
        if state['steps'] == 10 and fault == 'full_deadline':
            clock.now = task.deadline
        if fault == 'faded' and state['steps'] == f_at and not state['sent']:
            state['threshold'] = f_at+1
        area = 2 if state['advanced'] else 1
        labels = [u.Label(f'({area}/4)第一位面-区域-战斗', (170, 28))]
        if not state['advanced']:
            labels.append(u.Label('区域-战斗', (960, 250)))
            if visible():
                labels.append(u.Label('区域-战斗', (1270, 612)))
        frame = u.Frame(auto.screenshot, labels)
        frame.match = lambda *args, **kwargs: None
        if state['sent'] and not state['advanced'] and fault == 'late_ack':
            frame.page = 'unknown'
        return frame

    def prompt(frame):
        if fault == 'miss_prompt' and not frame.labels:
            return False
        return visible()

    def key(name, wait_time=.12):
        state['actions'].append((name, state['steps'], state['sent']))
        assert name == 'w' and wait_time == .15 and not state['sent']
        state['steps'] += 1
        clock.sleep(wait_time)
        return not (fault == 'input' and state['steps'] == 3)

    def down(name):
        state['actions'].append((name, state['steps'], state['sent']))
        assert name == 'f'
        state['sent'] += 1
        state['receipt_at'] = clock.now+(4 if fault == 'late_ack' else .1)

    def targets(frame):
        state['targets'].append(state['steps'])
        return (u.Portal('red', (960, 350), 80),)

    auto.take_screenshot.side_effect = capture
    auto.press_key.side_effect = key
    auto.press_key_down.side_effect = down
    monkeypatch.setattr(u.Frame, 'read', read)
    monkeypatch.setattr(u, 'portal_targets', targets)
    task._prompt = Mock(side_effect=prompt)
    task._rotate = Mock(side_effect=AssertionError('入口已对准'))
    task._fight = Mock(side_effect=EventHandoffStop('advanced'))
    return task, state, clock


@pytest.mark.parametrize('fault,steps', [(None, 17), ('capture_once', 17), ('faded', 18),
                                       ('miss_prompt', 20), ('late_ack', 17)])
def test_ten_taps_only_check_f_until_full_recheck_or_interaction(runtime, monkeypatch, fault, steps):
    task, state, _ = portal_burst_world(runtime, monkeypatch, fault=fault)
    with pytest.raises(EventHandoffStop):
        task.start(resume=True)
    assert state['steps'] == steps and state['sent'] == 1 and state['advanced']
    allowed = {0, 10, steps}
    if fault == 'faded':
        allowed.add(17)
    assert set(state['full']) <= allowed
    assert set(state['targets']) <= {0, 10, 17}
    assert all(name != 'w' or sent == 0 for name, _, sent in state['actions'])
    assert not task.held and task.completed == task.restarts == 0


@pytest.mark.parametrize('fault', ['unavailable', 'stop', 'deadline', 'full_stop', 'full_deadline', 'input'])
def test_fast_prompt_failures_keep_stage_and_stop_before_further_inputs(runtime, monkeypatch, tmp_path, fault):
    from utils import paths
    from utils.pause import RunStopRequested
    module, _, _, _, _ = runtime
    monkeypatch.setattr(paths, 'error_screenshots_dir', lambda: tmp_path)
    task, state, _ = portal_burst_world(runtime, monkeypatch, fault=fault)
    expected = {'stop': RunStopRequested, 'full_stop': RunStopRequested,
                'deadline': module.UnknowableTimeout, 'full_deadline': module.UnknowableTimeout}.get(
                    fault, module.UnknowableReviewRequired)
    with pytest.raises(expected):
        task.start(resume=True)
    assert state['steps'] == (10 if fault.startswith('full_') else 3)
    assert state['sent'] == 0 and not state['advanced']
    assert task.finished_stage == (1, 1) and task.completed == task.restarts == 0
    assert not task.held


@pytest.mark.parametrize('visible', [False, True])
def test_fast_prompt_capture_does_not_read_text_or_find_portals(runtime, monkeypatch, visible):
    module, _, _, _, auto = runtime
    task = module.UnknowableDomain()
    recognize = Mock(side_effect=AssertionError('快速检测不得执行 OCR'))
    portals = Mock(side_effect=AssertionError('快速检测不得找入口'))
    monkeypatch.setattr(ui.Frame, 'read', recognize)
    monkeypatch.setattr(ui, 'portal_targets', portals)
    task._prompt = Mock(return_value=visible)
    assert task._portal_prompt_visible() is visible
    frame = task._prompt.call_args.args[0]
    assert not frame.labels and 'page' not in frame.__dict__ and 'stage' not in frame.__dict__
    recognize.assert_not_called()
    portals.assert_not_called()
    auto.take_screenshot.assert_called_once()


def test_approach_rechecks_once_after_ten_taps_without_waiting_for_caption(runtime):
    module, _, _, _, auto = runtime
    task = module.UnknowableDomain()
    before = ui.Frame(auto.screenshot, [ui.Label('(1/4)第一位面-区域-战斗', (170, 28))])
    task._portal_prompt_visible = Mock(return_value=False)
    task._observe = Mock(return_value=before)
    assert task._walk_portal(before, (1, 1), 'red', dict(left=3, last_sent=0)) is before
    assert auto.press_key.call_count == task._portal_prompt_visible.call_count == 10
    assert all(call.args == ('w',) and call.kwargs == dict(wait_time=.15) for call in auto.press_key.call_args_list)
    task._observe.assert_called_once_with()
    auto.press_key_down.assert_not_called()


def test_prompt_belonging_to_station_never_sends_f(runtime):
    module, _, _, _, auto = runtime
    task = module.UnknowableDomain()
    frame = ui.Frame(auto.screenshot, [ui.Label('(1/4)第一位面-区域-战斗', (170, 28)),
                                      ui.Label('造物调试台', (1270, 612))])
    task._portal_prompt_visible = Mock(return_value=True)
    task._observe = Mock(return_value=frame)
    assert task._walk_portal(frame, (1, 1), 'red', dict(left=3, last_sent=0)) is frame
    auto.press_key.assert_called_once_with('w', wait_time=.15)
    auto.press_key_down.assert_not_called()


@pytest.mark.parametrize('page', ['unknown', 'battle'])
def test_approach_never_walks_on_an_unconfirmed_initial_page(runtime, page):
    module, _, _, _, auto = runtime
    task = module.UnknowableDomain()
    frame = SimpleNamespace(page=page)
    assert task._walk_portal(frame, (1, 1), 'red', dict(left=3, last_sent=0)) is frame
    auto.press_key.assert_not_called()
    auto.take_screenshot.assert_not_called()


def test_portal_scan_and_alignment_skip_full_ocr_until_aligned(runtime, monkeypatch):
    module, clock, _, _, auto = runtime
    task = module.UnknowableDomain()
    task.stage = ui.Stage(1, 1, '战斗')
    initial = ui.Frame(auto.screenshot, [ui.Label('(1/4)第一位面-区域-战斗', (170, 28))])
    state = dict(turns=0, reads=0, target_calls=[], advanced=False, first_rotate_at=None)

    def read(image):
        state['reads'] += 1
        labels = [ui.Label('(2/4)第一位面-区域-战斗' if state['advanced'] else '(1/4)第一位面-区域-战斗', (170, 28))]
        if not state['advanced']:
            labels.append(ui.Label('区域-战斗', (1270, 612)))
        frame = ui.Frame(image, labels, ocr_read=True)
        frame.match = lambda *args, **kwargs: None
        return frame

    def fake_find(image, *, colors=None, stop_on_match=False):
        state['target_calls'].append((state['turns'], colors, stop_on_match))
        if state['turns'] < 3:
            return ()
        if state['turns'] == 3:
            return (ui.Portal('red', (660, 350), 90),)
        if state['turns'] == 4:
            return (ui.Portal('red', (840, 350), 90),)
        return (ui.Portal('red', (950, 350), 90),)

    def rotate(offset):
        if state['first_rotate_at'] is None:
            state['first_rotate_at'] = clock.now
        state['turns'] += 1
        clock.sleep(.12)

    def interact(frame, old, budget):
        assert frame.ocr_read and frame.stage.key == (1, 1)
        state['advanced'] = True
        return read(auto.screenshot)

    monkeypatch.setattr(ui.Frame, 'read', read)
    monkeypatch.setattr(ui, 'find_portals', fake_find)
    monkeypatch.setattr(ui, '_BASE_FIND_PORTALS', fake_find)
    task._rotate = Mock(side_effect=rotate)
    task._prompt = lambda frame: state['turns'] >= 5
    task._interact_portal = Mock(side_effect=interact)
    started = clock.now
    result = task._next_region(initial)
    assert result.stage.key == (1, 2)
    assert [call.args[0] for call in task._rotate.call_args_list] == [-570, -570, -570, -300, -120]
    # 3 次扫描旋转 + 2 次对准旋转期间均未执行 OCR；对准到 F 提示后直接补跑一次 OCR 进交互（不再多跑一次图案匹配）。
    assert state['reads'] == 2
    # 首次开始旋转前强制等待 2 秒，之后 5 次旋转 × 0.12s = 0.60s，且对准阶段不再出现多余的重复 sleep。
    assert state['first_rotate_at'] - started == pytest.approx(2.0)
    assert clock.now - started == pytest.approx(2.60)
    # 扫描阶段不查紫色且启用短路；首次旋转前等待 2 秒后会复查一次当前视野，命中后复用结果不重复扫同帧；对准阶段只查目标单色。
    assert state['target_calls'] == [
        (0, ('red', 'green', 'blue'), True),
        (0, ('red', 'green', 'blue'), True),
        (1, ('red', 'green', 'blue'), True),
        (2, ('red', 'green', 'blue'), True),
        (3, ('red', 'green', 'blue'), True),
        (4, ('red',), False),
    ]


def test_portal_backtrack_skips_full_ocr_and_scans_only_fallback_color(runtime, monkeypatch):
    module, _, _, _, auto = runtime
    task = module.UnknowableDomain()
    task.stage = ui.Stage(1, 1, '战斗')
    initial = ui.Frame(auto.screenshot, [ui.Label('(1/4)第一位面-区域-战斗', (170, 28))])
    state = dict(turns=0, reads=0, target_calls=[])

    def read(image):
        state['reads'] += 1
        frame = ui.Frame(image, [ui.Label('(1/4)第一位面-区域-战斗', (170, 28)),
                                 ui.Label('区域-事件', (1270, 612))], ocr_read=True)
        frame.match = lambda *args, **kwargs: None
        return frame

    def fake_find(image, *, colors=None, stop_on_match=False):
        state['target_calls'].append((state['turns'], colors, stop_on_match))
        if state['turns'] == 0:
            return (ui.Portal('blue', (700, 350), 60),)
        if state['turns'] == 37:
            return (ui.Portal('blue', (960, 350), 60),)
        return ()

    monkeypatch.setattr(ui.Frame, 'read', read)
    monkeypatch.setattr(ui, 'find_portals', fake_find)
    monkeypatch.setattr(ui, '_BASE_FIND_PORTALS', fake_find)
    task._rotate = Mock(side_effect=lambda offset: state.__setitem__('turns', state['turns'] + 1))
    task._prompt = lambda frame: state['turns'] >= 37
    task._interact_portal = Mock(return_value='entered')
    assert task._next_region(initial) == 'entered'
    assert [call.args[0] for call in task._rotate.call_args_list] == [-570] * 36 + [570]
    # 36 次左转 + 1 次右转回看全部免 OCR，仅在命中并出现 F 提示进入交互前做一次完整复核。
    assert state['reads'] == 1
    assert state['target_calls'][-1] == (37, ('blue',), False)


def test_portal_scan_enables_full_ocr_fallback_after_reentry(runtime, monkeypatch):
    module, _, _, _, auto = runtime
    task = module.UnknowableDomain()
    task.stage = ui.Stage(1, 1, '战斗')
    initial = ui.Frame(auto.screenshot, [ui.Label('(1/4)第一位面-区域-战斗', (170, 28))])
    state = dict(reentered=False, turns=0, ocr_calls=0)

    def read(image):
        state['ocr_calls'] += 1
        labels = [ui.Label('(1/4)第一位面-区域-战斗', (170, 28))]
        if state['reentered'] and state['turns'] == 37:
            labels.append(ui.Label('区域-战斗', (960, 300)))
        frame = ui.Frame(image, labels, ocr_read=True)
        frame.match = lambda *args, **kwargs: None
        return frame

    def reenter(frame, **kwargs):
        state['reentered'] = True
        return initial

    monkeypatch.setattr(ui.Frame, 'read', read)
    monkeypatch.setattr(ui, 'find_portals', lambda image, **kwargs: ())
    monkeypatch.setattr(ui, '_BASE_FIND_PORTALS', ui.find_portals)
    task._rotate = Mock(side_effect=lambda offset: state.__setitem__('turns', state['turns'] + 1))
    task._reenter_area = Mock(side_effect=reenter)
    task._prompt = lambda frame: False
    task._walk_portal = Mock(return_value=ui.Frame(auto.screenshot, [ui.Label('(2/4)第一位面-区域-战斗', (170, 28))]))
    result = task._next_region(initial)
    assert result.stage.key == (1, 2)
    task._reenter_area.assert_called_once()
    # 首轮 36 步纯视觉扫描免 OCR（仅结束复核 1 次 + 暂离前复核 1 次）；重进后先按 W 2 秒并复核 1 次 + 首次旋转前复查 1 次 + 第 1 步旋转后由 OCR 悬浮字补漏命中。
    assert state['turns'] == 37
    assert state['ocr_calls'] == 5
    auto.press_key_down.assert_called_once_with('w')
    auto.input_handler.press_key_up.assert_called_once_with('w')


def test_fast_scan_aborts_immediately_if_battle_appears(runtime, monkeypatch):
    module, _, _, _, auto = runtime
    task = module.UnknowableDomain()
    task.stage = ui.Stage(1, 1, '战斗')
    initial = ui.Frame(auto.screenshot, [ui.Label('(1/4)第一位面-区域-战斗', (170, 28))])
    state = dict(turns=0, reads=0)

    def read(image):
        state['reads'] += 1
        frame = ui.Frame(image, [], ocr_read=True)
        frame.match = lambda path, *args, **kwargs: (1600, 50) if 'battle_speed' in path else None
        return frame

    def capture():
        frame = ui.Frame(auto.screenshot, ocr_read=False)
        frame.match = lambda path, *args, **kwargs: (1600, 50) if state['turns'] >= 2 and 'battle_speed' in path else None
        return frame

    monkeypatch.setattr(ui.Frame, 'read', read)
    monkeypatch.setattr(ui, 'find_portals', lambda image, **kwargs: ())
    monkeypatch.setattr(ui, '_BASE_FIND_PORTALS', ui.find_portals)
    task._capture_portal_frame = capture
    task._rotate = Mock(side_effect=lambda offset: state.__setitem__('turns', state['turns'] + 1))
    task._prompt = lambda frame: False
    result = task._next_region(initial)
    assert result.page == 'battle'
    assert state['turns'] == 2 and state['reads'] == 1


def test_find_portals_color_filter_and_text_supplement(monkeypatch):
    from PIL import Image
    image = Image.new('RGB', (1920, 1080))
    frame = ui.Frame(image, [ui.Label('区域-战斗', (500, 300)), ui.Label('区域-事件', (1100, 300))])
    assert ui.find_portals(frame, colors=('purple',)) == ()
    assert ui.portal_text_targets(frame, colors=('red',)) == (ui.Portal('red', (500, 350), 40),)
    # 实拍图标存在时，同位置的悬浮文字不得覆盖图标颜色。
    existing = (ui.Portal('red', (1105, 340), 100),)
    assert ui.portal_text_targets(frame, existing, colors=('blue',)) == ()


def test_find_portals_matches_sharp_dark_swirl_combat_and_blue_icons_via_whiteness():
    import cv2
    import numpy as np
    from PIL import Image, ImageDraw

    # 构造接近低 Bloom 实机的暗红/暗蓝漩涡 + 锐利白色中央图标，验证白度前景匹配不受泛光背景明暗影响。
    canvas = Image.new('RGB', (1920, 1080), (12, 18, 30))
    draw = ImageDraw.Draw(canvas)
    # 左侧红色战斗门菱形光圈（高饱和橙红边 + 暗红内芯）
    draw.polygon([(1156, 270), (1212, 384), (1156, 498), (1100, 384)], fill=(255, 85, 0))
    draw.polygon([(1156, 298), (1196, 384), (1156, 470), (1116, 384)], fill=(120, 35, 8))
    # 右侧蓝色门菱形光圈（高饱和亮蓝边 + 深蓝内芯）
    draw.polygon([(1480, 270), (1536, 384), (1480, 498), (1424, 384)], fill=(15, 130, 255))
    draw.polygon([(1480, 298), (1520, 384), (1480, 470), (1440, 384)], fill=(10, 45, 130))
    pixels = np.array(canvas)

    # 贴入白度前景缩放后的战斗图标（tw=50）与蓝门图标（tw=51），叠加暗背景模拟低 Bloom 实机画面。
    combat_w = cv2.resize(ui._portal_template_channel('portal_combat'), (50, 53), interpolation=cv2.INTER_AREA)
    blue_w = cv2.resize(ui._portal_template_channel('portal_blue'), (51, 51), interpolation=cv2.INTER_AREA)
    for cx, cy, glyph, bg in (
        (1156, 384, combat_w, np.array([120, 35, 8], dtype=np.uint8)),
        (1480, 384, blue_w, np.array([10, 45, 130], dtype=np.uint8)),
    ):
        gh, gw = glyph.shape
        y0, x0 = cy - gh // 2, cx - gw // 2
        alpha = (glyph.astype(np.float32) / 255.0)[:, :, None]
        blended = np.clip(bg * (1.0 - alpha) + 245.0 * alpha, 0, 255).astype(np.uint8)
        pixels[y0:y0 + gh, x0:x0 + gw] = blended

    frame = ui.Frame(Image.fromarray(pixels), ocr_read=False)
    found = ui.find_portals(frame)
    assert len(found) == 2
    assert found[0].color == 'red' and abs(found[0].point[0] - 1156) <= 4 and abs(found[0].point[1] - 384) <= 4
    assert found[1].color == 'blue' and abs(found[1].point[0] - 1480) <= 4 and abs(found[1].point[1] - 384) <= 4
    # stop_on_match=True 命中红门后应短路跳过蓝门。
    short = ui.find_portals(frame, colors=('red', 'green', 'blue'), stop_on_match=True)
    assert len(short) == 1 and short[0].color == 'red'


def test_portal_scan_waits_two_seconds_before_first_rotation_and_skips_turn_if_loaded(runtime, monkeypatch):
    module, clock, _, _, auto = runtime
    task = module.UnknowableDomain()
    task.stage = ui.Stage(1, 1, '战斗')
    initial = ui.Frame(auto.screenshot, [ui.Label('(1/4)第一位面-区域-战斗', (170, 28))])
    started = clock.now
    state = dict(checks=0, reads=0)

    def read(image):
        state['reads'] += 1
        frame = ui.Frame(image, [ui.Label('(1/4)第一位面-区域-战斗', (170, 28))], ocr_read=True)
        frame.match = lambda *args, **kwargs: None
        return frame

    def fake_find(image, *, colors=None, stop_on_match=False):
        state['checks'] += 1
        # 刚回场时出口尚未加载；等待 2 秒后出口在正前方出现。
        if clock.now - started >= 2.0:
            return (ui.Portal('red', (960, 350), 90),)
        return ()

    monkeypatch.setattr(ui.Frame, 'read', read)
    monkeypatch.setattr(ui, 'find_portals', fake_find)
    monkeypatch.setattr(ui, '_BASE_FIND_PORTALS', fake_find)
    task._rotate = Mock(side_effect=AssertionError('等待 2 秒后正前方已加载出口，不应旋转'))
    task._prompt = lambda frame: False
    task._walk_portal = Mock(return_value=ui.Frame(auto.screenshot, [ui.Label('(2/4)第一位面-区域-战斗', (170, 28))]))
    result = task._next_region(initial)
    assert result.stage.key == (1, 2)
    assert clock.now - started == pytest.approx(2.0)
    assert state['checks'] == 2
    # 等待 2 秒后的纯视觉复查免 OCR，仅在对准准备前进前补跑 1 次 OCR。
    assert state['reads'] == 1
    task._walk_portal.assert_called_once()


def test_portal_scan_skips_pre_rotate_wait_when_preferred_portal_already_visible(runtime, monkeypatch):
    module, clock, _, _, auto = runtime
    task = module.UnknowableDomain()
    task.stage = ui.Stage(1, 1, '战斗')
    initial = ui.Frame(auto.screenshot, [ui.Label('(1/4)第一位面-区域-战斗', (170, 28))])
    started = clock.now
    state = dict(turns=0)

    def read(image):
        frame = ui.Frame(image, [ui.Label('(1/4)第一位面-区域-战斗', (170, 28)),
                                 ui.Label('区域-战斗', (1270, 612))], ocr_read=True)
        frame.match = lambda *args, **kwargs: None
        return frame

    def fake_find(image, *, colors=None, stop_on_match=False):
        return (ui.Portal('red', (660 if state['turns'] == 0 else 960, 350), 90),)

    def rotate(offset):
        state['turns'] += 1
        clock.sleep(.12)

    monkeypatch.setattr(ui.Frame, 'read', read)
    monkeypatch.setattr(ui, 'find_portals', fake_find)
    monkeypatch.setattr(ui, '_BASE_FIND_PORTALS', fake_find)
    task._rotate = Mock(side_effect=rotate)
    task._prompt = lambda frame: state['turns'] >= 1
    task._interact_portal = Mock(return_value='entered')
    assert task._next_region(initial) == 'entered'
    assert [call.args[0] for call in task._rotate.call_args_list] == [-300]
    assert clock.now - started == pytest.approx(.12)


def test_portal_pre_rotate_wait_aborts_without_rotating_if_battle_appears(runtime, monkeypatch):
    module, clock, _, _, auto = runtime
    task = module.UnknowableDomain()
    task.stage = ui.Stage(1, 1, '战斗')
    initial = ui.Frame(auto.screenshot, [ui.Label('(1/4)第一位面-区域-战斗', (170, 28))])
    started = clock.now

    def read(image):
        frame = ui.Frame(image, [], ocr_read=True)
        frame.match = lambda path, *args, **kwargs: (1600, 50) if 'battle_speed' in path else None
        return frame

    def capture():
        frame = ui.Frame(auto.screenshot, ocr_read=False)
        frame.match = lambda path, *args, **kwargs: (1600, 50) if 'battle_speed' in path else None
        return frame

    monkeypatch.setattr(ui.Frame, 'read', read)
    monkeypatch.setattr(ui, 'find_portals', lambda image, **kwargs: ())
    monkeypatch.setattr(ui, '_BASE_FIND_PORTALS', ui.find_portals)
    task._capture_portal_frame = capture
    task._rotate = Mock(side_effect=AssertionError('等待期间已进战，不应旋转'))
    task._prompt = lambda frame: False
    result = task._next_region(initial)
    assert result.page == 'battle'
    assert clock.now - started == pytest.approx(2.0)


def test_portal_reentry_holds_w_two_seconds_and_aborts_if_page_changes(runtime, monkeypatch):
    module, clock, _, _, auto = runtime
    task = module.UnknowableDomain()
    task.stage = ui.Stage(1, 1, '战斗')
    initial = ui.Frame(auto.screenshot, [ui.Label('(1/4)第一位面-区域-战斗', (170, 28))])
    initial.match = lambda *args, **kwargs: None
    battle = ui.Frame(auto.screenshot, [], ocr_read=True)
    battle.match = lambda path, *args, **kwargs: (1600, 50) if 'battle_speed' in path else None
    state = dict(reentered=False, w_started=None, w_duration=None, navigate_calls=0)

    def navigate(frame, *, preferred, budget):
        state['navigate_calls'] += 1
        assert state['navigate_calls'] == 1
        raise module.UnknowableError('未找到下一区域交互点')

    def reenter(frame, **kwargs):
        state['reentered'] = True
        return initial

    def down(name):
        assert name == 'w' and state['reentered']
        state['w_started'] = clock.now

    def up(name):
        if name == 'w' and state['w_started'] is not None:
            state['w_duration'] = clock.now - state['w_started']
            state['w_started'] = None

    task._navigate_portal = Mock(side_effect=navigate)
    task._reenter_area = Mock(side_effect=reenter)
    task._observe = Mock(side_effect=lambda: battle if state['reentered'] else initial)
    auto.press_key_down.side_effect = down
    auto.input_handler.press_key_up.side_effect = up
    result = task._next_region(initial)
    assert result.page == 'battle'
    assert state['navigate_calls'] == 1
    assert state['w_duration'] == pytest.approx(2.0)
    assert not task.held


def test_find_portals_matches_sharp_dark_outlined_boss_portal_across_scales():
    import cv2
    import numpy as np
    from PIL import Image, ImageDraw

    canvas = Image.new('RGB', (1920, 1080), (14, 20, 34))
    draw = ImageDraw.Draw(canvas)
    # 远景与中景两个低 Bloom 暗红首领门，外加紫色第四位面入口。
    draw.polygon([(1108, 286), (1140, 355), (1108, 424), (1076, 355)], fill=(255, 95, 0))
    draw.polygon([(1108, 308), (1130, 355), (1108, 402), (1086, 355)], fill=(100, 28, 6))
    draw.polygon([(1480, 245), (1530, 348), (1480, 451), (1430, 348)], fill=(255, 95, 0))
    draw.polygon([(1480, 278), (1516, 348), (1480, 418), (1444, 348)], fill=(100, 28, 6))
    draw.polygon([(700, 245), (750, 348), (700, 451), (650, 348)], fill=(220, 30, 240))
    draw.polygon([(700, 278), (736, 348), (700, 418), (664, 348)], fill=(115, 18, 125))
    pixels = np.array(canvas)

    boss_src = cv2.imread('./assets/images/share/unknowable/portal_boss_sharp.png')
    boss_rgb = cv2.cvtColor(boss_src, cv2.COLOR_BGR2RGB)
    raw_white = np.min(boss_rgb, axis=2)
    for cx, cy, tw, bg in (
        (1108, 355, 30, np.array([100, 28, 6], dtype=np.uint8)),
        (1480, 348, 49, np.array([100, 28, 6], dtype=np.uint8)),
        (700, 348, 46, np.array([115, 18, 125], dtype=np.uint8)),
    ):
        th = round(tw * raw_white.shape[0] / raw_white.shape[1])
        glyph = cv2.resize(raw_white, (tw, th), interpolation=cv2.INTER_AREA)
        y0, x0 = cy - th // 2, cx - tw // 2
        alpha = (glyph.astype(np.float32) / 255.0)[:, :, None]
        blended = np.clip(bg * (1.0 - alpha) + 245.0 * alpha, 0, 255).astype(np.uint8)
        pixels[y0:y0 + th, x0:x0 + tw] = blended

    frame = ui.Frame(Image.fromarray(pixels), ocr_read=False)
    found = ui.find_portals(frame)
    reds = [item for item in found if item.color == 'red']
    purples = [item for item in found if item.color == 'purple']
    assert len(reds) == 2
    assert any(abs(item.point[0] - 1108) <= 4 and abs(item.point[1] - 355) <= 4 for item in reds)
    assert any(abs(item.point[0] - 1480) <= 4 and abs(item.point[1] - 348) <= 4 for item in reds)
    assert len(purples) == 1 and abs(purples[0].point[0] - 700) <= 4 and abs(purples[0].point[1] - 348) <= 4


def test_portal_text_targets_ignores_top_center_stage_entry_banner():
    from PIL import Image

    image = Image.new('RGB', (1920, 1080))
    header = ui.Label('(3/4)第一位面-区域-战斗', (168, 28))
    banner_frame = ui.Frame(image, [header, ui.Label('3/4', (961, 122)), ui.Label('区域-战斗', (959, 172))])
    assert ui.portal_text_targets(banner_frame) == ()

    # 没有顶部进度横幅或位置不在顶部中央横幅带时，正常保留真实悬浮入口文字。
    real_mid = ui.Frame(image, [header, ui.Label('3/4', (961, 122)), ui.Label('区域-战斗', (959, 260))])
    assert ui.portal_text_targets(real_mid) == (ui.Portal('red', (959, 310), 40),)
    real_side = ui.Frame(image, [header, ui.Label('3/4', (961, 122)), ui.Label('区域-战斗', (500, 172))])
    assert ui.portal_text_targets(real_side) == (ui.Portal('red', (500, 222), 40),)
    real_no_banner = ui.Frame(image, [header, ui.Label('区域-战斗', (959, 172))])
    assert ui.portal_text_targets(real_no_banner) == (ui.Portal('red', (959, 222), 40),)


def test_first_slot_is_aha_handles_name_variants_and_same_frame_crop_fallback(monkeypatch):
    import importlib
    import numpy as np
    from PIL import Image

    ocr_module = importlib.import_module('module.ocr')
    recognize = Mock(return_value=[([[10, 10], [110, 10], [110, 32], [10, 32]], ('星神★阿哈', .97))])
    monkeypatch.setattr(ocr_module, 'ocr', SimpleNamespace(recognize_multi_lines=recognize))

    blank = Image.new('RGB', (1920, 1080))
    for variant in ('星神★阿哈', '星神阿哈', '星神★阿哈·群星乐透'):
        frame = ui.Frame(blank, [ui.Label(variant, (1724, 321))])
        assert ui.first_slot_is_aha(frame) is True
    # 2 号位出现阿哈或 1 号位为其他角色时均不触发，且不调用局部 OCR。
    assert ui.first_slot_is_aha(ui.Frame(blank, [ui.Label('星神★阿哈', (1724, 415))])) is False
    assert ui.first_slot_is_aha(ui.Frame(blank, [ui.Label('长夜月', (1743, 320))])) is False
    assert ui.first_slot_is_aha(ui.Frame(blank, [ui.Label('(1/4)第一位面-区域-战斗', (170, 28))])) is False
    recognize.assert_not_called()

    # 全图漏读 1 号位（即使右侧边缘恰好飘过入口文字）且局部有可读对比度时，仅补跑一次局部 OCR 并缓存结果。
    textured = np.zeros((1080, 1920, 3), dtype=np.uint8)
    textured[310:332, 1670:1770] = 240
    missed = ui.Frame(Image.fromarray(textured), [ui.Label('区域-战斗', (1640, 320))])
    assert ui.first_slot_is_aha(missed) is True
    assert ui.first_slot_is_aha(missed) is True
    recognize.assert_called_once()
    assert recognize.call_args.args[0].shape[:2] == (65, 270)


@pytest.mark.parametrize('aha_name', ['星神★阿哈', '星神阿哈', '星神★阿哈·群星乐透'])
def test_portal_scan_switches_to_slot2_before_rotating_when_slot1_is_aha_and_restores_slot1(
    runtime, monkeypatch, aha_name
):
    module, clock, _, _, auto = runtime
    task = module.UnknowableDomain()
    task.stage = ui.Stage(1, 1, '战斗')
    initial = ui.Frame(auto.screenshot, [ui.Label('(1/4)第一位面-区域-战斗', (170, 28)),
                                         ui.Label(aha_name, (1724, 321))])
    next_stage = ui.Frame(auto.screenshot, [ui.Label('(2/4)第一位面-区域-战斗', (170, 28)),
                                            ui.Label(aha_name, (1724, 321))])
    started = clock.now
    events = []
    state = dict(turns=0, first_rotate_at=None)

    def press_key(name, wait_time=.12):
        events.append(('key', name, round(clock.now - started, 2)))
        return True

    def rotate(offset):
        if state['first_rotate_at'] is None:
            state['first_rotate_at'] = clock.now - started
        state['turns'] += 1
        events.append(('rotate', offset))
        clock.sleep(.12)

    def fake_find(image, *, colors=None, stop_on_match=False):
        return (ui.Portal('red', (960, 350), 90),) if state['turns'] >= 1 else ()

    def read(image):
        frame = ui.Frame(image, [ui.Label('(1/4)第一位面-区域-战斗', (170, 28)),
                                 ui.Label(aha_name, (1724, 321))], ocr_read=True)
        frame.match = lambda *args, **kwargs: None
        return frame

    def walk(frame, old, color, budget):
        events.append(('walk', color))
        return next_stage

    auto.press_key.side_effect = press_key
    monkeypatch.setattr(ui.Frame, 'read', read)
    monkeypatch.setattr(ui, 'find_portals', fake_find)
    monkeypatch.setattr(ui, '_BASE_FIND_PORTALS', fake_find)
    task._rotate = Mock(side_effect=rotate)
    task._prompt = lambda frame: False
    task._walk_portal = Mock(side_effect=walk)

    result = task._next_region(initial)
    assert result is next_stage
    # 切 2 号位发生在 2 秒等待前（不额外增加等待耗时），旋转与靠近结束后切回 1 号位。
    assert state['first_rotate_at'] == pytest.approx(2.0)
    assert events == [
        ('key', '2', 0.0),
        ('rotate', -570),
        ('walk', 'red'),
        ('key', '1', 2.12),
    ]


def test_portal_scan_skips_slot_switch_when_portal_visible_or_slot1_not_aha(runtime, monkeypatch):
    module, clock, _, _, auto = runtime
    keys = []
    auto.press_key.side_effect = lambda name, wait_time=.12: (keys.append(name), True)[1]

    # 1 号位是星神★阿哈，但首帧已直接看到目标红门：不切 2 号位也不多余按 1。
    task = module.UnknowableDomain()
    task.stage = ui.Stage(1, 1, '战斗')
    initial_aha = ui.Frame(auto.screenshot, [ui.Label('(1/4)第一位面-区域-战斗', (170, 28)),
                                             ui.Label('星神★阿哈', (1724, 321))])
    next_stage = ui.Frame(auto.screenshot, [ui.Label('(2/4)第一位面-区域-战斗', (170, 28))])
    monkeypatch.setattr(ui, 'find_portals', lambda image, **kwargs: (ui.Portal('red', (960, 350), 90),))
    monkeypatch.setattr(ui, '_BASE_FIND_PORTALS', ui.find_portals)
    task._prompt = lambda frame: False
    task._walk_portal = Mock(return_value=next_stage)
    assert task._next_region(initial_aha) is next_stage
    assert keys == []

    # 1 号位为非阿哈角色且需要转圈：不切 2 号位也不按 1。
    task2 = module.UnknowableDomain()
    task2.stage = ui.Stage(1, 1, '战斗')
    initial_other = ui.Frame(auto.screenshot, [ui.Label('(1/4)第一位面-区域-战斗', (170, 28)),
                                               ui.Label('长夜月', (1743, 320))])
    turns = 0

    def rotate(offset):
        nonlocal turns
        turns += 1
        clock.sleep(.12)

    monkeypatch.setattr(ui, 'find_portals', lambda image, **kwargs: (ui.Portal('red', (960, 350), 90),) if turns >= 1 else ())
    monkeypatch.setattr(ui, '_BASE_FIND_PORTALS', ui.find_portals)
    monkeypatch.setattr(ui.Frame, 'read', lambda image: ui.Frame(image, initial_other.labels, ocr_read=True))
    task2._rotate = Mock(side_effect=rotate)
    task2._prompt = lambda frame: False
    task2._walk_portal = Mock(return_value=next_stage)
    assert task2._next_region(initial_other) is next_stage
    assert keys == []


@pytest.mark.parametrize('scenario', ['scan_fail', 'battle', 'window_lost', 'restore_fails'])
def test_portal_slot1_restore_respects_page_and_error_isolation(runtime, monkeypatch, scenario):
    from module.automation.background_input import GameWindowLost

    module, clock, _, _, auto = runtime
    task = module.UnknowableDomain()
    task.stage = ui.Stage(1, 1, '战斗')
    initial = ui.Frame(auto.screenshot, [ui.Label('(1/4)第一位面-区域-战斗', (170, 28)),
                                         ui.Label('星神★阿哈', (1724, 321))])
    next_stage = ui.Frame(auto.screenshot, [ui.Label('(2/4)第一位面-区域-战斗', (170, 28)),
                                            ui.Label('星神★阿哈', (1724, 321))])
    keys = []

    def press_key(name, wait_time=.12):
        keys.append(name)
        if scenario == 'restore_fails' and name == '1':
            return False
        return True

    auto.press_key.side_effect = press_key
    task._prompt = lambda frame: False

    if scenario == 'scan_fail':
        monkeypatch.setattr(ui.Frame, 'read', lambda image: ui.Frame(image, initial.labels, ocr_read=True))
        monkeypatch.setattr(ui, 'find_portals', lambda image, **kwargs: ())
        monkeypatch.setattr(ui, '_BASE_FIND_PORTALS', ui.find_portals)
        task._rotate = Mock(side_effect=lambda _: clock.sleep(.01))
        with pytest.raises(module.UnknowableError, match='未找到下一区域交互点'):
            task._navigate_portal(initial, preferred='red', budget={'left': 60, 'last_sent': 0})
        assert keys == ['2', '1']
    elif scenario == 'battle':
        def read_battle(image):
            frame = ui.Frame(image, [], ocr_read=True)
            frame.match = lambda path, *args, **kwargs: (1600, 50) if 'battle_speed' in path else None
            return frame

        def capture_battle():
            frame = ui.Frame(auto.screenshot, ocr_read=False)
            frame.match = lambda path, *args, **kwargs: (1600, 50) if 'battle_speed' in path else None
            task.frame = frame
            return frame

        monkeypatch.setattr(ui.Frame, 'read', read_battle)
        monkeypatch.setattr(ui, 'find_portals', lambda image, **kwargs: ())
        monkeypatch.setattr(ui, '_BASE_FIND_PORTALS', ui.find_portals)
        task._capture_portal_frame = capture_battle
        task._rotate = Mock(side_effect=AssertionError('等待期间已进战，不应旋转'))
        result = task._navigate_portal(initial, preferred='red', budget={'left': 60, 'last_sent': 0})
        assert result.page == 'battle'
        assert keys == ['2']
    elif scenario == 'window_lost':
        monkeypatch.setattr(ui, 'find_portals', lambda image, **kwargs: ())
        monkeypatch.setattr(ui, '_BASE_FIND_PORTALS', ui.find_portals)
        task._rotate = Mock(side_effect=GameWindowLost('窗口已关闭'))
        with pytest.raises(GameWindowLost):
            task._navigate_portal(initial, preferred='red', budget={'left': 60, 'last_sent': 0})
        assert keys == ['2']
    else:
        turns = 0

        def rotate(offset):
            nonlocal turns
            turns += 1
            clock.sleep(.05)

        monkeypatch.setattr(ui.Frame, 'read', lambda image: ui.Frame(image, initial.labels, ocr_read=True))
        monkeypatch.setattr(ui, 'find_portals', lambda image, **kwargs: (ui.Portal('red', (960, 350), 90),) if turns >= 1 else ())
        monkeypatch.setattr(ui, '_BASE_FIND_PORTALS', ui.find_portals)
        task._rotate = Mock(side_effect=rotate)
        task._walk_portal = Mock(return_value=next_stage)
        # 切回 1 号位失败时不能把已经成功进入下一区域的结果误判为失败。
        assert task._navigate_portal(initial, preferred='red', budget={'left': 60, 'last_sent': 0}) is next_stage
        assert keys == ['2', '1']
