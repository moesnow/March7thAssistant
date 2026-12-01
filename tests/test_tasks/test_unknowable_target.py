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
    auto.input_handler.press_key_up.side_effect = lambda key: actions.append((key, clock.now))
    auto.press_mouse.side_effect = lambda **kwargs: actions.append(('attack', clock.now))
    read = Mock(side_effect=lambda image: ui.Frame(image))
    monkeypatch.setattr(ui.Frame, 'read', read)
    task._observe()
    assert actions == [('shift', 100), ('attack', pytest.approx(100.2)), ('w', pytest.approx(100.2))]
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
