"""自动登录的文本输入：只截获底层事件，不向真实窗口发送键盘输入。"""
import ctypes
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from module.automation import cdp_input
from module.automation.input_base import limit_input_deadline
from utils.pause import RunStopRequested


@pytest.fixture
def local_typing(monkeypatch):
    if sys.platform != "win32":
        pytest.skip("验证 Windows 本地键盘输入")
    import win32api
    from module.automation import local_input

    caps = [False]
    events = []
    monkeypatch.setattr(win32api, "GetKeyState", lambda key: int(caps[0]) if key == 0x14 else 0)
    monkeypatch.setattr(local_input.pyautogui.platformModule.ctypes.windll.user32, "keybd_event",
                        lambda *args: events.append((args, caps[0])))
    handler = local_input.LocalInput(Mock())

    # 用 Windows 自己的字符转换解码真实 PyAutoGUI 按键，涵盖 Shift 与 Caps Lock 的共同作用。
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.GetKeyboardLayoutList.argtypes = [ctypes.c_int, ctypes.POINTER(ctypes.c_void_p)]
    count = user32.GetKeyboardLayoutList(0, None)
    layouts = (ctypes.c_void_p * count)()
    user32.GetKeyboardLayoutList(count, layouts)
    layout = next((value for value in layouts if value & 0xFFFF == 0x0409), None)
    if layout is None:
        pytest.skip("没有已安装的英文键盘布局；测试不更改系统布局")
    user32.MapVirtualKeyExW.argtypes = [ctypes.c_uint, ctypes.c_uint, ctypes.c_void_p]
    user32.ToUnicodeEx.argtypes = [ctypes.c_uint, ctypes.c_uint, ctypes.POINTER(ctypes.c_ubyte),
                                  ctypes.c_wchar_p, ctypes.c_int, ctypes.c_uint, ctypes.c_void_p]

    def result():
        state = (ctypes.c_ubyte * 256)()
        text = []
        for (key, _scan, flags, _extra), locked in events:
            state[0x14] = int(locked)
            if flags & 2:
                state[key] &= 0x7F
                continue
            state[key] |= 0x80
            if key in (0x10, 0x11, 0x12):
                continue
            buffer = ctypes.create_unicode_buffer(16)
            size = user32.ToUnicodeEx(key, user32.MapVirtualKeyExW(key, 0, layout), state, buffer, 16, 4, layout)
            if size > 0:
                text.append(buffer.value[:size])
        assert not [key for key, value in enumerate(state) if value & 0x80], "输入结束必须释放按键"
        return "".join(text)

    return SimpleNamespace(handler=handler, caps=caps, events=events, result=result, module=local_input)


@pytest.fixture
def cloud_typing(monkeypatch):
    events = []
    control = SimpleNamespace(check_stop=Mock())
    clock = SimpleNamespace(monotonic=lambda: 0.0, sleep=Mock())
    cloud = SimpleNamespace(execute_cdp_cmd=Mock(
        side_effect=lambda command, payload: events.append(payload.copy()) if command == "Input.dispatchKeyEvent" else None
    ))
    monkeypatch.setattr(cdp_input, "pause_ctl", control)
    monkeypatch.setattr(cdp_input, "time", clock)
    return SimpleNamespace(handler=cdp_input.CdpInput(cloud, Mock()), events=events, control=control,
                           cloud=cloud, clock=clock)


def cloud_text(events):
    """云端按物理键位与 Shift 状态生成字符，不能只靠浏览器事件的 key 字段。"""
    held = set()
    result = []
    for event in events:
        code = event["code"]
        if event["type"] == "keyUp":
            held.discard(code)
            continue
        held.add(code)
        shifted = bool(held.intersection(("ShiftLeft", "ShiftRight")))
        if code.startswith("Key"):
            char = code[-1] if shifted else code[-1].lower()
            assert event["key"] == char
            assert bool(event["modifiers"] & 8) == shifted
            result.append(char)
        elif code.startswith("Digit"):
            result.append(code[-1])
    assert not held, "输入结束必须释放按键，包括临时按下的 Shift"
    return "".join(result)


@pytest.mark.parametrize("caps", [False, True])
def test_local_text_preserves_case_digits_and_symbols(local_typing, caps):
    local_typing.caps[0] = caps
    sample = "AbC123zZ@example.com!_+-"
    local_typing.handler.secretly_write(sample, interval=0)
    assert local_typing.result() == sample
    assert all(event[0][0] != 0x14 for event in local_typing.events), "不能切换用户的 Caps Lock"


def test_local_text_rechecks_caps_lock_between_characters(local_typing, monkeypatch):
    typing = local_typing
    record = typing.module.pyautogui.platformModule.ctypes.windll.user32.keybd_event

    def key_event(key, scan, flags, extra):
        record(key, scan, flags, extra)
        if key == ord("A") and flags & 2:
            typing.caps[0] = True

    monkeypatch.setattr(typing.module.pyautogui.platformModule.ctypes.windll.user32, "keybd_event", key_event)
    sample = "AbC123"
    typing.handler.secretly_write(sample, interval=0)
    assert typing.result() == sample


@pytest.mark.parametrize("fault", ["stop", "deadline"])
def test_local_typing_releases_the_first_character_before_stopping(local_typing, monkeypatch, fault):
    typing = local_typing
    typing.caps[0] = True
    clock = SimpleNamespace(monotonic=lambda: 0.0)
    control = SimpleNamespace(check_stop=Mock())
    monkeypatch.setattr(typing.module, "time", clock)
    monkeypatch.setattr(typing.module, "pause_ctl", control)
    record = typing.module.pyautogui.platformModule.ctypes.windll.user32.keybd_event

    def key_event(key, scan, flags, extra):
        record(key, scan, flags, extra)
        if key == ord("A") and not flags & 2:
            if fault == "stop":
                control.check_stop.side_effect = RunStopRequested()
            else:
                clock.monotonic = lambda: 2.0

    monkeypatch.setattr(typing.module.pyautogui.platformModule.ctypes.windll.user32, "keybd_event", key_event)
    with limit_input_deadline(1.0):
        if fault == "stop":
            with pytest.raises(RunStopRequested):
                typing.handler.secretly_write("AbC123", interval=0)
        else:
            assert typing.handler.secretly_write("AbC123", interval=0) is False
    assert typing.result() == "A"


def test_cloud_text_preserves_mixed_case_and_digits(cloud_typing):
    sample = "AbC123zZ"
    cloud_typing.handler.secretly_write(sample, interval=0)
    assert cloud_text(cloud_typing.events) == sample
    assert cloud_typing.handler.active_modifiers == 0


def test_cloud_typing_reports_unsupported_characters_instead_of_skipping_them(cloud_typing):
    typing = cloud_typing
    sample = "Ab?C123"
    assert typing.handler.secretly_write(sample, interval=0) is False
    assert cloud_text(typing.events) == "Ab"
    assert sample not in str(typing.handler.logger.mock_calls)


@pytest.mark.parametrize("entry", ["auto_login", "auto_login_os"])
@pytest.mark.parametrize("backend", ["local", "cloud"])
def test_login_passes_mixed_case_credentials_through_the_real_input_backend(
        request, monkeypatch, entry, backend):
    import tasks.game as game

    typing = request.getfixturevalue(backend + "_typing")
    if backend == "local":
        typing.caps[0] = True
    credentials = ("ExampleUser123", "AbC901Z")
    monkeypatch.setattr(game, "load_acc_and_pwd", lambda uid: credentials)
    monkeypatch.setattr(game, "gamereg_uid", lambda: "fictional")
    monkeypatch.setattr(game, "ensure_IME_lang_en", Mock(return_value=True))
    monkeypatch.setattr(game, "time", SimpleNamespace(sleep=lambda _: None))
    monkeypatch.setattr(game, "auto", SimpleNamespace(
        click_element=Mock(return_value=True), find_element=Mock(return_value=True),
        secretly_write=lambda text, **kwargs: typing.handler.secretly_write(text, interval=0),
    ))
    getattr(game, entry)()
    actual = typing.result() if backend == "local" else cloud_text(typing.events)
    assert actual == "".join(credentials)


@pytest.mark.parametrize("after", ["shift", "character"])
@pytest.mark.parametrize("fault", ["stop", "timeout", "deadline"])
def test_cloud_typing_releases_keys_and_sends_no_further_characters(cloud_typing, after, fault):
    typing = cloud_typing
    fired = False
    sample = "AbC123"

    def dispatch(command, payload):
        nonlocal fired
        if command != "Input.dispatchKeyEvent":
            return
        typing.events.append(payload.copy())
        target = "ShiftLeft" if after == "shift" else "KeyA"
        if fired or payload["type"] != "keyDown" or payload["code"] != target:
            return
        fired = True
        if fault == "stop":
            typing.control.check_stop.side_effect = RunStopRequested()
        elif fault == "deadline":
            typing.clock.monotonic = lambda: 2.0
        else:
            raise TimeoutError(sample)  # 第三方异常也可能携带明文，不能写入日志。

    typing.cloud.execute_cdp_cmd.side_effect = dispatch
    with limit_input_deadline(1.0):
        if fault == "stop":
            with pytest.raises(RunStopRequested):
                typing.handler.secretly_write(sample, interval=0)
        else:
            assert typing.handler.secretly_write(sample, interval=0) is False
    assert fired
    assert cloud_text(typing.events) == ("" if after == "shift" else "A")
    assert typing.handler.active_modifiers == 0
    assert sample not in str(typing.handler.logger.mock_calls)


@pytest.mark.parametrize("fault", ["stop", "deadline"])
def test_cloud_typing_checks_stop_and_deadline_after_focus(cloud_typing, fault):
    typing = cloud_typing

    def focus():
        if fault == "stop":
            typing.control.check_stop.side_effect = RunStopRequested()
        else:
            typing.clock.monotonic = lambda: 2.0

    typing.handler.focus = focus
    with limit_input_deadline(1.0):
        if fault == "stop":
            with pytest.raises(RunStopRequested):
                typing.handler.secretly_write("AbC123", interval=0)
        else:
            assert typing.handler.secretly_write("AbC123", interval=0) is False
    assert typing.events == []


@pytest.mark.parametrize("release", ["KeyA", "ShiftLeft"])
def test_cloud_release_failure_does_not_hide_a_stop_request(cloud_typing, release):
    typing = cloud_typing

    def dispatch(command, payload):
        if command != "Input.dispatchKeyEvent":
            return
        typing.events.append(payload.copy())
        if payload["type"] == "keyDown" and payload["code"] == "KeyA":
            typing.control.check_stop.side_effect = RunStopRequested()
        if payload["type"] == "keyUp" and payload["code"] == release:
            raise TimeoutError("释放回执丢失")

    typing.cloud.execute_cdp_cmd.side_effect = dispatch
    with pytest.raises(RunStopRequested):
        typing.handler.secretly_write("AbC123", interval=0)
    assert cloud_text(typing.events) == "A"


@pytest.mark.parametrize("entry", ["auto_login", "auto_login_os"])
@pytest.mark.parametrize("failed_field", ["account", "password"])
def test_login_does_not_submit_incomplete_credentials(monkeypatch, entry, failed_field):
    import tasks.game as game

    monkeypatch.setattr(game, "load_acc_and_pwd", lambda uid: ("ExampleUser123", "AbC901Z"))
    monkeypatch.setattr(game, "gamereg_uid", lambda: "fictional")
    monkeypatch.setattr(game, "ensure_IME_lang_en", Mock(return_value=True))
    monkeypatch.setattr(game, "time", SimpleNamespace(sleep=lambda _: None))
    clicks = Mock(return_value=True)
    write = Mock(side_effect=[False] if failed_field == "account" else [True, False])
    monkeypatch.setattr(game, "auto", SimpleNamespace(click_element=clicks, secretly_write=write))
    with pytest.raises(PermissionError, match="自动填写账号密码未完成"):
        getattr(game, entry)()
    assert not any("enter_game" in call.args[0] for call in clicks.call_args_list)
    assert write.call_count == (1 if failed_field == "account" else 2)
