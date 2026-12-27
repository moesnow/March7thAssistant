"""原生接口的离线故障注入；不会注册应用或向本机发送通知。"""
from contextlib import contextmanager, nullcontext
import ctypes
from datetime import date
from pathlib import Path
import sys
import threading
from types import SimpleNamespace
from unittest.mock import Mock
from xml.etree import ElementTree as ET

import pytest

from utils import christmas, holiday, windows_toast as toast


class NativeObject:
    """用真实 ABI 内存布局提供测试对象，覆盖生产代码的 vtable 调用及释放。"""
    def __init__(self, env, name, methods=None, interfaces=None):
        self.env, self.name = env, name
        self.references = 1
        self.interfaces = interfaces or {}
        self.functions = {}
        specs = {
            0: (toast._HRESULT, (ctypes.POINTER(toast._GUID), ctypes.POINTER(toast._PTR)), self.query),
            1: (toast._ULONG, (), self.add_ref), 2: (toast._ULONG, (), self.release),
        }
        specs.update(methods or {})
        self.table = (toast._PTR * (max(specs) + 1))()
        for slot, (result, args, function) in specs.items():
            callback = toast._CALL(result, toast._PTR, *args)(function)
            self.functions[slot] = callback
            self.table[slot] = ctypes.cast(callback, toast._PTR)
        self.instance = ctypes.pointer(self.table)
        self.pointer = ctypes.cast(ctypes.pointer(self.instance), toast._PTR)

    def query(self, this, iid, output):
        key = bytes(iid.contents)
        target = next((obj for identity, obj in self.interfaces.items()
                       if bytes(toast._GUID.parse(identity)) == key), None)
        if target is None:
            output[0] = None
            return toast._NO_INTERFACE
        target.references += 1
        output[0] = target.pointer
        return 0

    def add_ref(self, this):
        self.references += 1
        return self.references

    def release(self, this):
        self.references -= 1
        self.env.calls.append("release:" + self.name)
        return self.references


class NativeRuntime:
    def __init__(self):
        self.calls = []
        self.strings = {}
        self.setting = 0
        self.setting_results = []
        self.setting_after_show = None
        self.show_result = 0
        self.load_result = 0
        self.failed_result = None
        self.failed_on_remove = False
        self.background_failure = False
        self.worker = None
        self.subscribe_result = 0
        self.error_read_result = 0
        self.handler = None
        self.objects = []
        self.xml = ""
        self.tag = ""
        self.closed = False

        def method(args, function):
            return toast._HRESULT, args, function

        out = (ctypes.POINTER(toast._PTR),)
        self.args = self.object("args", {6: method((ctypes.POINTER(toast._HRESULT),), self.error_code)})
        self.attributes = self.object("attributes", {6: method((toast._PTR,), self.set_tag)})
        self.notification = self.object("toast", {
            13: method((toast._PTR, ctypes.POINTER(ctypes.c_int64)), self.add_failed),
            14: method((ctypes.c_int64,), self.remove_failed),
        }, {toast._TOAST2: self.attributes})
        self.xml_io = self.object("xml_io", {6: method((toast._PTR,), self.load_xml)})
        self.document = self.object("document", {}, {toast._XML_IO: self.xml_io})
        self.document.interfaces[toast._XML_DOCUMENT] = self.document
        self.factory = self.object("factory", {
            6: method((toast._PTR,) + out, self.create_notification),
        })
        self.notifier = self.object("notifier", {
            8: method((ctypes.POINTER(ctypes.c_int32),), self.get_setting),
            6: method((toast._PTR,), self.show),
        })
        self.manager = self.object("manager", {
            7: method((toast._PTR,) + out, self.create_notifier),
        })
        # 未返回给调用方的对象不持有原生引用；返回时按 COM 约定加一。
        for obj in self.objects:
            obj.references = 0

    def object(self, *args):
        obj = NativeObject(self, *args)
        self.objects.append(obj)
        return obj

    def __enter__(self):
        self.calls.append("initialize")
        return self

    def __exit__(self, *exc):
        if self.worker is not None:
            self.worker.join(timeout=2)
            assert not self.worker.is_alive()
        self.closed = True

    @contextmanager
    def string(self, text):
        key = len(self.strings) + 1
        self.strings[key] = text
        yield toast._PTR(key)

    def create(self, name, iid=None):
        obj = {"Windows.UI.Notifications.ToastNotificationManager": self.manager,
               "Windows.UI.Notifications.ToastNotification": self.factory,
               "Windows.Data.Xml.Dom.XmlDocument": self.document}[name]
        obj.references += 1
        return toast._ComPtr(obj.pointer.value)

    def create_notifier(self, this, identity, output):
        self.calls.append("create_notifier:" + self.strings[identity])
        self.notifier.references += 1
        output[0] = self.notifier.pointer
        return 0

    def get_setting(self, this, output):
        self.calls.append("setting")
        if self.setting_results:
            result = self.setting_results.pop(0)
            if result:
                return result
        output[0] = self.setting
        return 0

    def load_xml(self, this, xml):
        self.xml = self.strings[xml]
        return self.load_result

    def create_notification(self, this, document, output):
        self.notification.references += 1
        output[0] = self.notification.pointer
        return 0

    def set_tag(self, this, tag):
        self.tag = self.strings[tag]
        return 0

    def add_failed(self, this, handler, token):
        self.calls.append("subscribe")
        if self.subscribe_result:
            return self.subscribe_result
        self.handler = handler
        # 模拟 Windows 持有事件委托的引用。
        table = ctypes.cast(handler, ctypes.POINTER(ctypes.POINTER(toast._PTR))).contents
        toast._CALL(toast._ULONG, toast._PTR)(table[1])(handler)
        token[0] = 42
        return 0

    def remove_failed(self, this, token):
        self.calls.append("unsubscribe")
        if self.failed_on_remove:
            self.invoke_failed()
        table = ctypes.cast(self.handler, ctypes.POINTER(ctypes.POINTER(toast._PTR))).contents
        toast._CALL(toast._ULONG, toast._PTR)(table[2])(self.handler)
        return 0

    def error_code(self, this, output):
        if self.error_read_result:
            return self.error_read_result
        output[0] = self.failed_result or -2147024891
        return 0

    def invoke_failed(self):
        toast._ComPtr(self.handler).call(3, (toast._PTR, toast._PTR),
                                       self.notification.pointer, self.args.pointer, operation="test callback")

    def show(self, this, notification):
        self.calls.append("show")
        if self.setting_after_show is not None:
            self.setting = self.setting_after_show
        if self.failed_result is not None and not self.failed_on_remove:
            if self.background_failure:
                self.worker = threading.Thread(target=self.invoke_failed)
                self.worker.start()
            else:
                self.invoke_failed()
        return self.show_result


@pytest.fixture
def native(monkeypatch):
    runtime = NativeRuntime()
    monkeypatch.setattr(toast.sys, "platform", "win32")
    monkeypatch.setattr(toast, "_WinRT", lambda: runtime)
    monkeypatch.setattr(toast, "_register_identity", lambda root: runtime.calls.append("register"))
    monkeypatch.setattr(toast, "BANNER_SECONDS", 0)
    active = set(toast._FailedHandler._live)
    yield runtime
    assert runtime.closed
    assert set(toast._FailedHandler._live) == active
    assert all(obj.references == 0 for obj in runtime.objects)


def test_native_send_and_release(native):
    toast.send_toast('标题 "<&$`😀', "正文\n]]>")
    assert native.calls[:4] == ["initialize", "register", "create_notifier:March7thAssistant", "setting"]
    assert native.calls.count("show") == 1
    assert native.calls.index("subscribe") < native.calls.index("show") < native.calls.index("unsubscribe")
    assert ET.fromstring(native.xml).find("./visual/binding/text").text == '标题 "<&$`😀'
    assert len(native.tag) == 16
    assert native.calls.count("setting") == 1


@pytest.mark.parametrize("day", [23, 24, 25, 26, 27, 28])
def test_notification_artwork_follows_send_date(native, monkeypatch, day):
    monkeypatch.setattr(holiday, "date", SimpleNamespace(today=lambda: date(2026, 12, day)))
    name = "assets/app/images/christmas/notification.png" if 24 <= day < 28 else "assets/screenshot/March7th.png"
    assert holiday.notification_logo() == Path(name)
    toast.send_toast("标题", "正文")
    image = ET.fromstring(native.xml).find("./visual/binding/image")
    assert image.get("src") == (toast._install_root() / name).as_uri()


def test_notification_falls_back_to_regular_logo(monkeypatch, tmp_path):
    monkeypatch.setattr(holiday, "date", SimpleNamespace(today=lambda: date(2026, 12, 24)))
    assert holiday.notification_logo(tmp_path) == tmp_path / "assets/screenshot/March7th.png"


@pytest.mark.parametrize("day,preference,festive", [
    (24, "off", False),
    (23, "christmas", True),
    (28, "christmas", True),
    (24, "auto", True),
    (23, "auto", False),
])
def test_notification_artwork_respects_holiday_preference(native, monkeypatch, day, preference, festive):
    from module.config import cfg

    today = date(2026, 12, day)
    monkeypatch.setattr(holiday, "date", SimpleNamespace(today=lambda: today))
    monkeypatch.setitem(cfg.config, "ui_holiday_theme", preference)
    name = "assets/app/images/christmas/notification.png" if festive else "assets/screenshot/March7th.png"
    assert christmas.notification_logo(day=today) == holiday.notification_logo() == Path(name)
    toast.send_toast("标题", "正文")
    image = ET.fromstring(native.xml).find("./visual/binding/image")
    assert image.get("src") == (toast._install_root() / name).as_uri()


@pytest.mark.parametrize("setting, code", list(toast._SETTINGS.items()) + [(99, "windows_failed")])
def test_disabled_notifications_are_not_sent(native, setting, code):
    native.setting = setting
    with pytest.raises(toast.ToastError) as failure:
        toast.send_toast("title", "body")
    assert failure.value.code == code
    assert "show" not in native.calls and "subscribe" not in native.calls


def test_first_notification_bootstraps_missing_platform_record(native):
    native.setting_results = [-2147023728, 0]  # HRESULT_FROM_WIN32(ERROR_NOT_FOUND)
    toast.send_toast("title", "body")
    assert native.calls.count("show") == 1 and native.calls.count("setting") == 2


def test_persistently_unknown_identity_is_not_reported_as_success(native):
    native.setting_results = [-2147023728, -2147023728]
    with pytest.raises(toast.ToastError) as failure:
        toast.send_toast("title", "body")
    assert failure.value.code == "windows_identity"
    assert native.calls.count("show") == 1


@pytest.mark.parametrize("setting, code", [(1, "windows_disabled_app"), (2, "windows_disabled_user")])
def test_first_notification_still_reports_disabled_settings(native, setting, code):
    native.setting_results = [-2147023728, 0]
    native.setting = setting
    with pytest.raises(toast.ToastError) as failure:
        toast.send_toast("title", "body")
    assert failure.value.code == code
    assert native.calls.count("show") == 1


def test_other_setting_errors_stop_before_submission(native):
    native.setting_results = [-2147024891]
    with pytest.raises(toast.ToastError, match="0x80070005"):
        toast.send_toast("title", "body")
    assert "show" not in native.calls


@pytest.mark.parametrize("asynchronous", [False, True])
def test_disabled_receipt_is_reported_even_before_first_platform_record(native, asynchronous):
    native.setting_results = [-2147023728, -2147023728]
    error = toast._HRESULT(0x803E0111).value
    if asynchronous:
        native.failed_result = error
    else:
        native.show_result = error
    with pytest.raises(toast.ToastError) as failure:
        toast.send_toast("title", "body")
    assert failure.value.code == "windows_disabled"
    assert failure.value.hresult == 0x803E0111
    assert native.calls.count("show") == 1


def test_setting_changed_during_submission_reports_the_application_switch(native):
    native.setting_after_show = 1
    native.failed_result = toast._HRESULT(0x803E0111).value
    with pytest.raises(toast.ToastError) as failure:
        toast.send_toast("title", "body")
    assert failure.value.code == "windows_disabled_app"


def test_failed_submission_does_not_retry_or_leak(native):
    native.show_result = -2147024891
    with pytest.raises(toast.ToastError, match="0x80070005"):
        toast.send_toast("title", "body")
    assert native.calls.count("show") == 1
    assert "unsubscribe" in native.calls


@pytest.mark.parametrize("during_cleanup", [False, True])
def test_failure_event_is_reported(native, during_cleanup):
    native.failed_result = -2147024891
    native.failed_on_remove = during_cleanup
    with pytest.raises(toast.ToastError, match="0x80070005"):
        toast.send_toast("title", "body")
    assert native.calls.count("show") == 1


def test_xml_failure_stops_before_show_and_cleans_up(native):
    native.load_result = -2147024809
    with pytest.raises(toast.ToastError, match="0x80070057"):
        toast.send_toast("title", "body")
    assert "show" not in native.calls


def test_failed_subscription_stops_before_show_and_releases_delegate(native):
    native.subscribe_result = -2147024891
    with pytest.raises(toast.ToastError, match="0x80070005"):
        toast.send_toast("title", "body")
    assert "show" not in native.calls and "unsubscribe" not in native.calls


def test_unreadable_failure_receipt_is_still_failure(native):
    native.failed_result = -2147024891
    native.error_read_result = -2147024809
    with pytest.raises(toast.ToastError, match="读取 Windows 通知失败回执失败"):
        toast.send_toast("title", "body")


def test_failure_from_another_thread_is_received_before_cleanup(native, monkeypatch):
    native.failed_result = -2147024891
    native.background_failure = True
    monkeypatch.setattr(toast, "BANNER_SECONDS", 2)
    with pytest.raises(toast.ToastError, match="0x80070005"):
        toast.send_toast("title", "body")
    assert native.calls.count("show") == 1


def test_registration_failure_stops_before_show(native, monkeypatch):
    def denied(root):
        raise PermissionError("SENTINEL")
    monkeypatch.setattr(toast, "_register_identity", denied)
    with pytest.raises(toast.ToastError) as failure:
        toast.send_toast("title", "body")
    assert failure.value.code == "windows_registration"
    assert "SENTINEL" not in str(failure.value)
    assert "show" not in native.calls


def test_repeated_titles_get_independent_tags(native):
    toast.send_toast("same", "body")
    first = native.tag
    toast.send_toast("same", "body")
    assert first != native.tag


def test_text_and_icon_are_xml_safe(tmp_path):
    icon = tmp_path / '图片 & 空格.png'
    icon.touch()
    title = '中文 "<&$` 😀\x00\ud800'
    body = "第一行\n第二行\t]]>"
    element = ET.fromstring(toast._xml(title, body, icon))
    assert element.find("./visual/binding/text").text == title[:-2]
    assert element.findall("./visual/binding/text")[1].text == body
    assert element.find("./visual/binding/image").attrib["src"] == icon.as_uri()
    assert element.find("./audio").attrib["src"] == "ms-winsoundevent:Notification.Mail"
    assert ET.fromstring(toast._xml("", "", tmp_path / "missing.png")).find("./visual/binding/image") is None


def test_non_windows_is_rejected_without_loading_dll(monkeypatch):
    monkeypatch.setattr(toast.sys, "platform", "linux")
    loader = Mock()
    monkeypatch.setattr(toast, "_WinRT", loader)
    with pytest.raises(toast.ToastError) as failure:
        toast.send_toast("title", "body")
    assert failure.value.code == "windows_unavailable"
    loader.assert_not_called()


@pytest.mark.parametrize("status, balanced", [(0, True), (1, True), (-2147417850, False)])
def test_com_initialization_is_balanced(status, balanced):
    runtime = toast._WinRT.__new__(toast._WinRT)
    runtime.dll = SimpleNamespace(RoInitialize=Mock(return_value=status), RoUninitialize=Mock())
    with runtime:
        pass
    assert runtime.dll.RoUninitialize.called is balanced


def test_com_initialization_failure_is_not_uninitialized():
    runtime = toast._WinRT.__new__(toast._WinRT)
    runtime.dll = SimpleNamespace(RoInitialize=Mock(return_value=-2147024891), RoUninitialize=Mock())
    with pytest.raises(toast.ToastError, match="0x80070005"):
        with runtime:
            pass
    runtime.dll.RoUninitialize.assert_not_called()


def test_hstring_uses_utf16_length_and_releases_on_failure():
    runtime = toast._WinRT.__new__(toast._WinRT)
    def create(text, length, output):
        assert text == "中😀" and length == 3
        ctypes.cast(output, ctypes.POINTER(toast._PTR))[0] = 123
        return 0
    runtime.dll = SimpleNamespace(WindowsCreateString=create, WindowsDeleteString=Mock())
    with pytest.raises(RuntimeError):
        with runtime.string("中😀"):
            raise RuntimeError
    assert runtime.dll.WindowsDeleteString.call_args.args[0].value == 123


def test_failed_handler_supports_agile_and_releases():
    handler = toast._FailedHandler()
    try:
        for identity in (toast._UNKNOWN, toast._AGILE, toast._FAILED_HANDLER):
            with toast._ComPtr(handler.pointer.value).query(identity):
                assert handler.references == 2
        with pytest.raises(toast.ToastError):
            toast._ComPtr(handler.pointer.value).query("00000001-0000-0000-c000-000000000046")
        assert handler.references == 1
    finally:
        handler._release()
    assert handler.pointer.value not in handler._live


def test_frozen_installation_uses_executable_directory(tmp_path, monkeypatch):
    monkeypatch.setattr(toast.sys, "frozen", True, raising=False)
    monkeypatch.setattr(toast.sys, "executable", str(tmp_path / "March7th Assistant.exe"))
    assert toast._install_root() == tmp_path


@pytest.fixture
def registration(tmp_path, monkeypatch):
    """用内存注册表及 ShellLink 模拟注册，不触碰当前用户的开始菜单。"""
    root = tmp_path / "安装目录 & 空格"
    root.mkdir()
    (root / "app.py").touch()
    interpreter = tmp_path / "python" / "python.exe"
    interpreter.parent.mkdir()
    interpreter.touch()
    interpreter.with_name("pythonw.exe").touch()
    programs = tmp_path / "开始菜单"
    shortcut = programs / (toast.APP_NAME + ".lnk")
    state = SimpleNamespace(root=root, shortcut=shortcut, saved=0, registry_writes=[], registry_keys=[],
                            properties={}, values={}, target="", arguments="", directory="", icon=("", 0), load_modes=[])

    def save(path, remember):
        Path(path).write_bytes(b"shortcut")
        state.saved += 1

    def set_value(key, name, reserved, kind, value):
        state.values[name] = value, kind
        state.registry_writes.append((name, value))

    def query_value(key, name):
        if name not in state.values:
            raise FileNotFoundError
        return state.values[name]

    def open_key(user, path, reserved, access):
        state.registry_keys.append(path)
        return nullcontext(state.values)

    def load(path, mode=0):
        state.load_modes.append(mode)

    def property_value(key, value):
        if state.load_modes and state.load_modes[-1] != 2:
            raise PermissionError("shortcut loaded read-only")
        state.properties[key] = value

    persist = SimpleNamespace(Load=load, Save=save)
    store = SimpleNamespace(GetValue=lambda key: SimpleNamespace(GetValue=lambda: state.properties.get(key)),
                            SetValue=property_value, Commit=Mock())
    link = SimpleNamespace(
        QueryInterface=lambda iid: persist if iid == "persist" else store,
        GetPath=lambda flags: (state.target, None), GetArguments=lambda: state.arguments,
        GetWorkingDirectory=lambda: state.directory, GetIconLocation=lambda: state.icon,
        SetPath=lambda value: setattr(state, "target", value),
        SetArguments=lambda value: setattr(state, "arguments", value),
        SetWorkingDirectory=lambda value: setattr(state, "directory", value),
        SetIconLocation=lambda value, index: setattr(state, "icon", (value, index)),
    )
    modules = {
        "win32timezone": SimpleNamespace(),
        "pythoncom": SimpleNamespace(CoCreateInstance=Mock(return_value=link), CLSCTX_INPROC_SERVER=1,
                                     IID_IPersistFile="persist"),
        "win32com.propsys": SimpleNamespace(
            propsys=SimpleNamespace(IID_IPropertyStore="store", PROPVARIANTType=lambda v: v),
            pscon=SimpleNamespace(PKEY_AppUserModel_ID="AUMID")),
        "win32com.shell": SimpleNamespace(
            shell=SimpleNamespace(CLSID_ShellLink="link", IID_IShellLink="IShellLink",
                                  SHGetFolderPath=lambda *args: str(programs), SLGP_RAWPATH=4),
            shellcon=SimpleNamespace(CSIDL_PROGRAMS=2)),
    }
    for name, module in modules.items():
        monkeypatch.setitem(sys.modules, name, module)
    # 为没有 pywin32 的平台提供父包。
    monkeypatch.setitem(sys.modules, "win32com", SimpleNamespace())
    monkeypatch.setitem(sys.modules, "winreg", SimpleNamespace(
        HKEY_CURRENT_USER="HKCU", KEY_READ=1, KEY_WRITE=2, REG_SZ=1,
        CreateKeyEx=open_key, QueryValueEx=query_value, SetValueEx=set_value))
    monkeypatch.setattr(toast.sys, "executable", str(interpreter))
    monkeypatch.setattr(toast.sys, "frozen", False, raising=False)
    return state


def test_registration_writes_identity_and_shortcut_idempotently(registration):
    state = registration
    state.values.update({"Enabled": (0, 4), "CustomActivator": ("existing", 1)})
    toast._register_identity(state.root)
    assert state.properties["AUMID"] == toast.APP_ID
    assert state.shortcut.is_file() and state.saved == 1
    assert state.target.endswith("pythonw.exe")
    assert state.arguments == toast.subprocess.list2cmdline([str(state.root / "app.py")])
    assert state.directory == str(state.root)
    assert state.values["DisplayName"] == (toast.APP_NAME, 1)
    assert state.values["IconUri"] == (str(state.root / "assets/screenshot/March7th.png"), 1)
    assert state.values["Enabled"] == (0, 4) and state.values["CustomActivator"] == ("existing", 1)
    first_writes = list(state.registry_writes)
    toast._register_identity(state.root)
    assert state.saved == 1 and state.registry_writes == first_writes
    assert set(state.registry_keys) == {r"Software\Classes\AppUserModelId\March7thAssistant"}


def test_registration_updates_moved_installation(registration):
    state = registration
    toast._register_identity(state.root)
    moved = state.root.parent / "新目录"
    moved.mkdir()
    (moved / "app.py").touch()
    toast._register_identity(moved)
    assert state.saved == 2 and state.directory == str(moved)
    assert state.load_modes == [2]
    assert state.arguments == toast.subprocess.list2cmdline([str(moved / "app.py")])
    assert state.values["IconUri"][0] == str(moved / "assets/screenshot/March7th.png")


def test_registration_does_not_overwrite_another_application(registration):
    state = registration
    state.shortcut.parent.mkdir()
    state.shortcut.touch()
    state.properties["AUMID"] = "AnotherApp"
    state.target = "different.exe"
    with pytest.raises(toast.ToastError) as failure:
        toast._register_identity(state.root)
    assert failure.value.code == "windows_registration"
    assert state.saved == 0 and not state.registry_writes


def test_registration_does_not_overwrite_another_python_script(registration):
    state = registration
    toast._register_identity(state.root)
    state.properties.clear()
    state.arguments = "another_script.py"
    with pytest.raises(toast.ToastError) as failure:
        toast._register_identity(state.root)
    assert failure.value.code == "windows_registration"
    assert state.saved == 1 and state.arguments == "another_script.py"


def test_registration_frozen_shortcut_opens_gui(registration, monkeypatch):
    state = registration
    (state.root / "March7th Launcher.exe").touch()
    monkeypatch.setattr(toast.sys, "frozen", True)
    toast._register_identity(state.root)
    assert state.target == str(state.root / "March7th Launcher.exe") and state.arguments == ""


def test_registration_rejects_incomplete_installation(registration, monkeypatch):
    monkeypatch.setattr(toast.sys, "frozen", True)
    with pytest.raises(toast.ToastError) as failure:
        toast._register_identity(registration.root)
    assert failure.value.code == "windows_registration"
    assert registration.saved == 0
