import pytest

from module.automation import background_input as module
from module.automation.background_input import InputInterrupted
from module.automation.input_base import limit_input_deadline, observe_input_dispatch
from tests.test_module.test_background_input import backend
from utils.pause import RunStopRequested


@pytest.mark.parametrize('captured', [False, True])
def test_camera_restores_foreground_before_returning_the_cursor(backend, captured):
    b = backend
    b.api.on_focus = lambda window: setattr(b.api, 'captured', captured and window == b.api.game)
    b.banner.show.side_effect = lambda *args, **kwargs: b.api.events.append(('banner',))
    dispatched = []
    with observe_input_dispatch(dispatched.append):
        assert b.input.mouse_move_relative(-80, 3)
    assert b.api.events[0] == ('banner',)
    assert [event for event in b.api.events if event[0] == 'relative'] == [('relative', -80, 3, 10)]
    assert b.api.events.index(('focus', 20, 10)) < b.api.events.index(('move', (7, 9)))
    assert b.api.foreground() == 20 and b.api.cursor() == (7, 9)
    assert len(dispatched) == 1 and not b.api.watchers
    b.banner.hide.assert_called_once_with(immediate=False)


@pytest.mark.parametrize('fault', ['raise', 'stop', 'pause', 'switch', 'roundtrip', 'deadline'])
def test_camera_failure_always_releases_focus_without_repeating_the_move(backend, fault):
    b = backend
    def interrupt():
        if fault == 'raise':
            raise OSError('相对输入失败')
        if fault == 'stop':
            b.ctl.cancelled = True
        elif fault == 'pause':
            b.ctl.paused = True
        elif fault in ('switch', 'roundtrip'):
            b.api.change_focus(30)
            if fault == 'roundtrip':
                b.api.change_focus(10)
        elif fault == 'deadline':
            b.clock.now = 2
    b.api.on_relative = interrupt
    with limit_input_deadline(2):
        if fault in ('pause', 'switch', 'roundtrip'):
            assert b.input.mouse_move_relative(80) is False
        else:
            expected = OSError if fault == 'raise' else RunStopRequested if fault == 'stop' else InputInterrupted
            with pytest.raises(expected):
                b.input.mouse_move_relative(80)
    assert len([event for event in b.api.events if event[0] == 'relative']) == 1
    assert b.api.foreground() == (30 if fault == 'switch' else 10 if fault == 'roundtrip' else 20)
    assert not b.api.watchers and not b.input._keys and b.input._session is None
    assert b.banner.hide.called
    assert all(call.kwargs == {'immediate': True} for call in b.banner.hide.call_args_list)


@pytest.mark.parametrize('fault', ['focus', 'banner', 'deadline', 'stop'])
def test_camera_does_not_dispatch_when_preparation_cannot_finish(backend, fault):
    b = backend
    if fault == 'focus':
        b.api.focus_denied.add(10)
    elif fault == 'banner':
        b.banner.show.side_effect = RuntimeError('横幅不可用')
    elif fault == 'stop':
        b.ctl.cancelled = True
    expected = RunStopRequested if fault == 'stop' else RuntimeError if fault == 'banner' else InputInterrupted
    with limit_input_deadline(.1 if fault == 'deadline' else 2):
        with pytest.raises(expected):
            b.input.mouse_move_relative(80)
    assert not [event for event in b.api.events if event[0] == 'relative']
    assert b.api.foreground() == 20 and not b.api.watchers


def test_camera_cursor_cleanup_error_still_returns_focus_and_closes_the_watch(backend):
    b = backend
    def fail_restore(point):
        if point == (7, 9):
            raise OSError('光标恢复失败')
    b.api.on_move = fail_restore
    assert b.input.mouse_move_relative(80)
    assert b.api.foreground() == 20 and not b.api.watchers
    assert any('恢复光标' in call.args[0] for call in b.input.logger.warning.call_args_list)


def test_camera_already_in_foreground_keeps_game_focus(backend):
    b = backend
    b.api.fg = 10
    assert b.input.mouse_move_relative(80)
    assert b.api.foreground() == 10
    assert not [event for event in b.api.events if event[0] == 'focus']
    b.banner.show.assert_not_called()
