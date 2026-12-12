from unittest.mock import Mock

import pytest
from PIL import Image

from tasks.weekly import unknowable_ui as ui
from tests.test_tasks.test_unknowable import runtime


def target_image():
    image = Image.new('RGB', (1920, 1080))
    with Image.open('assets/images/screen/divergent_universe/enemy.png') as template:
        image.paste(template.convert('RGB'), (700, 41))
    return image


def test_target_uses_divergent_enemy_template_in_the_immediate_target_check():
    frame = ui.Frame(target_image())
    assert not ui.Frame(Image.new("RGB", (1920, 1080))).target_locked
    assert frame.match('./assets/images/screen/divergent_universe/enemy.png', (675, 41, 949, 78), .9)
    assert frame.target_locked


def test_elite_target_stops_sprinting_and_attacks_before_releasing_forward(runtime, monkeypatch):
    module, clock, _, _, auto = runtime
    auto.screenshot = target_image()
    task = module.UnknowableDomain()
    task.stage = ui.Stage(2, 4, '精英')
    task._approach_kind = 'battle'
    task.held = {'w', 'shift'}
    actions = []
    auto.press_key_down.side_effect = lambda key: (actions.append(('down_' + key, clock.now)), True)[1]
    auto.input_handler.press_key_up.side_effect = lambda key: actions.append(('up_' + key, clock.now))
    auto.press_mouse.side_effect = lambda **kwargs: actions.append(('attack', clock.now))
    read = Mock(side_effect=lambda image: ui.Frame(image))
    monkeypatch.setattr(ui.Frame, 'read', read)
    task._observe()
    expected = [('up_shift', 100), ('attack', pytest.approx(100.2)), ('up_w', pytest.approx(100.2))]
    for index in range(4):
        w_start = 100.2 + .25 + index * .75
        attack_at = w_start + .5
        expected.extend([
            ('down_w', pytest.approx(w_start)),
            ('attack', pytest.approx(attack_at)),
            ('up_w', pytest.approx(attack_at)),
        ])
    assert actions == expected
    assert not task.held
    read.assert_called_once()


@pytest.mark.parametrize('fault', ['capture', 'ocr', 'stop', 'deadline', 'input'])
def test_target_rechecks_local_faults_and_honors_stop_and_deadline(runtime, monkeypatch, fault):
    from module.automation.background_input import InputInterrupted
    from utils.pause import RunStopRequested

    module, clock, _, control, auto = runtime
    auto.screenshot = target_image()
    task = module.UnknowableDomain()
    task._approach_kind = 'battle'
    task.held = {'w', 'shift'}
    task.deadline = clock.now+30
    read = Mock(side_effect=lambda image: ui.Frame(image))
    monkeypatch.setattr(ui.Frame, 'read', read)
    if fault == 'capture':
        auto.take_screenshot.side_effect = [False, True]
    elif fault == 'ocr':
        read.side_effect = [RuntimeError('首次 OCR 不可用'), ui.Frame(auto.screenshot)]
    elif fault == 'stop':
        control.checkpoint.side_effect = RunStopRequested()
    elif fault == 'deadline':
        auto.take_screenshot.side_effect = lambda: setattr(clock, 'now', task.deadline)
    else:
        auto.press_mouse.side_effect = InputInterrupted('输入已停止')
    if fault in ('capture', 'ocr'):
        task._observe()
        auto.press_mouse.assert_called_once_with(wait_time=.08)
        assert not task.held
    else:
        error = RunStopRequested if fault == 'stop' else module.UnknowableTimeout if fault == 'deadline' else InputInterrupted
        with pytest.raises(error):
            task._observe()
        if fault != 'input':
            auto.press_mouse.assert_not_called()


@pytest.mark.parametrize('stage', [ui.Stage(1, 2, '战斗'), ui.Stage(2, 4, '精英')])
def test_battle_and_elite_blindly_advance_w_four_times_without_any_detection_between_attacks(runtime, monkeypatch, stage):
    module, clock, _, _, auto = runtime
    auto.screenshot = target_image()
    task = module.UnknowableDomain()
    task.stage = stage
    plane = '一二三四'[stage.plane - 1]
    stage_label = ui.Label(f'({stage.area}/{stage.total})第{plane}位面-区域-{stage.kind}', (168, 28))
    events = []
    attacks = 0

    def capture():
        events.append(('capture', None, clock.now))
        return True

    def down(key):
        events.append(('down', key, clock.now))
        return True

    def up(key):
        events.append(('up', key, clock.now))

    def attack(**kwargs):
        nonlocal attacks
        attacks += 1
        events.append(('attack', set(task.held), clock.now))
        return True

    def read(image):
        events.append(('read', None, clock.now))
        if attacks >= 16:
            frame = ui.Frame(image)
            frame.match = lambda path, *args, **kwargs: (1600, 40) if path.endswith('battle_speed.png') else None
            return frame
        return ui.Frame(image, [stage_label])

    auto.take_screenshot.side_effect = capture
    auto.press_key_down.side_effect = down
    auto.input_handler.press_key_up.side_effect = up
    auto.press_mouse.side_effect = attack
    monkeypatch.setattr(ui.Frame, 'read', read)

    initial_frame = ui.Frame(auto.screenshot, [stage_label])
    frame, missing = task._engage_battle(initial_frame)
    assert frame.page == 'battle' and not missing and not task.held
    # 首次开怪 + 4 次盲按 W 前进攻击 + 11 次原地补刀 = 16 次左键。
    attack_indices = [i for i, item in enumerate(events) if item[0] == 'attack']
    assert len(attack_indices) == 16
    assert [events[i][1] for i in attack_indices[:5]] == [{'w'}] * 5
    assert [events[i][1] for i in attack_indices[5:]] == [set()] * 11

    w_down_indices = [i for i, item in enumerate(events) if item[0] == 'down' and item[1] == 'w']
    w_up_indices = [i for i, item in enumerate(events) if item[0] == 'up' and item[1] == 'w']
    assert len(w_down_indices) == len(w_up_indices) == 5
    # 首刀与 4 次 W 盲按期间，不发生任何截图或 OCR 识别。
    between = events[attack_indices[0]:w_up_indices[4] + 1]
    assert not any(item[0] in ('capture', 'read') for item in between)
    for idx in range(1, 5):
        down_pos = w_down_indices[idx]
        attack_pos = attack_indices[idx]
        up_pos = w_up_indices[idx]
        assert down_pos < attack_pos < up_pos
        assert events[attack_pos][2] - events[down_pos][2] == pytest.approx(.5)
        assert events[up_pos][2] == pytest.approx(events[attack_pos][2])


@pytest.mark.parametrize('stage', [ui.Stage(1, 2, '战斗'), ui.Stage(2, 4, '精英')])
def test_battle_and_elite_complete_four_blind_w_attacks_then_stop_once_in_battle(runtime, monkeypatch, stage):
    module, _, _, _, auto = runtime
    auto.screenshot = target_image()
    task = module.UnknowableDomain()
    task.stage = stage
    plane = '一二三四'[stage.plane - 1]
    stage_label = ui.Label(f'({stage.area}/{stage.total})第{plane}位面-区域-{stage.kind}', (168, 28))
    attacks = 0

    def attack(**kwargs):
        nonlocal attacks
        attacks += 1
        return True

    def read(image):
        if attacks >= 1:
            frame = ui.Frame(image)
            frame.match = lambda path, *args, **kwargs: (1600, 40) if path.endswith('battle_speed.png') else None
            return frame
        return ui.Frame(image, [stage_label])

    auto.press_mouse.side_effect = attack
    monkeypatch.setattr(ui.Frame, 'read', read)

    initial_frame = ui.Frame(auto.screenshot, [stage_label])
    frame, missing = task._engage_battle(initial_frame)
    assert frame.page == 'battle' and not missing and not task.held
    assert attacks == 5  # 首刀 + 4 次盲按 W 前进左键，盲按结束后检测到已进战不再原地补刀
    w_downs = [call.args[0] for call in auto.press_key_down.call_args_list if call.args[0] == 'w']
    assert len(w_downs) == 5


@pytest.mark.parametrize('stage', [ui.Stage(1, 4, '首领'), ui.Stage(4, 1, '谬误')])
def test_boss_stages_do_not_advance_w_on_followup_attacks(runtime, monkeypatch, stage):
    module, _, _, _, auto = runtime
    auto.screenshot = target_image()
    task = module.UnknowableDomain()
    task.stage = stage
    attacks = 0
    held_on_attack = []

    def attack(**kwargs):
        nonlocal attacks
        attacks += 1
        held_on_attack.append(set(task.held))
        return True

    def read(image):
        if attacks >= 4:
            frame = ui.Frame(image)
            frame.match = lambda path, *args, **kwargs: (1600, 40) if path.endswith('battle_speed.png') else None
            return frame
        plane = '一二三四'[stage.plane - 1]
        return ui.Frame(image, [ui.Label(f'({stage.area}/{stage.total})第{plane}位面-区域-{stage.kind}', (168, 28))])

    auto.press_mouse.side_effect = attack
    monkeypatch.setattr(ui.Frame, 'read', read)

    frame, missing = task._engage_battle(read(auto.screenshot))
    assert frame.page == 'battle' and not missing and not task.held
    assert held_on_attack == [{'w'}, set(), set(), set()]


@pytest.mark.parametrize('stage', [ui.Stage(1, 2, '战斗'), ui.Stage(2, 4, '精英')])
def test_without_target_marker_does_not_advance_w_on_followup_attacks(runtime, monkeypatch, stage):
    module, _, _, _, auto = runtime
    auto.screenshot = Image.new('RGB', (1920, 1080))
    task = module.UnknowableDomain()
    task.stage = stage
    plane = '一二三四'[stage.plane - 1]
    stage_label = ui.Label(f'({stage.area}/{stage.total})第{plane}位面-区域-{stage.kind}', (168, 28))
    attacks = 0
    held_on_attack = []

    def attack(**kwargs):
        nonlocal attacks
        attacks += 1
        held_on_attack.append(set(task.held))
        return True

    def read(image):
        if attacks >= 3:
            frame = ui.Frame(image)
            frame.match = lambda path, *args, **kwargs: (1600, 40) if path.endswith('battle_speed.png') else None
            return frame
        return ui.Frame(image, [stage_label])

    auto.press_mouse.side_effect = attack
    monkeypatch.setattr(ui.Frame, 'read', read)

    frame, missing = task._engage_battle(read(auto.screenshot))
    assert frame.page == 'battle' and not missing and not task._opener_sent and not task.held
    assert held_on_attack == [set(), set(), set()]


@pytest.mark.parametrize('stage', [ui.Stage(1, 2, '战斗'), ui.Stage(2, 4, '精英')])
@pytest.mark.parametrize('fault', ['during_w_sleep', 'during_followup_attack'])
def test_followup_w_advance_always_releases_w_when_interrupted(runtime, monkeypatch, stage, fault):
    from module.automation.background_input import InputInterrupted
    from utils.pause import RunStopRequested

    module, _, _, control, auto = runtime
    auto.screenshot = target_image()
    task = module.UnknowableDomain()
    task.stage = stage
    plane = '一二三四'[stage.plane - 1]
    stage_label = ui.Label(f'({stage.area}/{stage.total})第{plane}位面-区域-{stage.kind}', (168, 28))
    attacks = 0

    def down(key):
        if key == 'w' and attacks == 1 and fault == 'during_w_sleep':
            control.checkpoint.side_effect = RunStopRequested()
        return True

    def attack(**kwargs):
        nonlocal attacks
        attacks += 1
        if attacks == 2 and fault == 'during_followup_attack':
            raise InputInterrupted('补刀点击中断')
        return True

    auto.press_key_down.side_effect = down
    auto.press_mouse.side_effect = attack
    monkeypatch.setattr(ui.Frame, 'read', lambda image: ui.Frame(image, [stage_label]))

    expected = RunStopRequested if fault == 'during_w_sleep' else InputInterrupted
    with pytest.raises(expected):
        task._engage_battle(ui.Frame(auto.screenshot, [stage_label]))
    assert not task.held
