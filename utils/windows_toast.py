"""Windows 原生通知：当前用户的应用身份及少量 WinRT ABI，无额外运行时依赖。"""
from contextlib import ExitStack, contextmanager
import ctypes
from pathlib import Path
import re
import subprocess
import sys
import threading
from uuid import UUID, uuid4
from xml.etree import ElementTree as ET

from utils.christmas import notification_logo


APP_ID = "March7thAssistant"
APP_NAME = "三月七小助手"
# 保留原通知等待横幅消失的间隔，避免后续游戏点击落到通知上；期间接收 Failed 回执。
BANNER_SECONDS = 7.0
_REGISTRATION_LOCK = threading.Lock()
_HRESULT = ctypes.c_int32
_ULONG = ctypes.c_uint32
_PTR = ctypes.c_void_p
_CALL = getattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE)
_CHANGED_MODE = 0x80010106
_NO_INTERFACE = -2147467262

# 来自 Windows SDK 的 windows.ui.notifications.h / windows.data.xml.dom.h。
_MANAGER = "50ac103f-d235-4598-bbef-98fe4d1a3ad4"
_FACTORY = "04124b20-82c6-4229-b109-fd9ed4662b53"
_XML_DOCUMENT = "f7f3a506-1e87-42d6-bcfb-b8c809fa5494"
_XML_IO = "6cd0e74e-ee65-4489-9ebf-ca43e87ba637"
_TOAST2 = "9dfb9fd1-143a-490e-90bf-b9fba7132de7"
_FAILED_HANDLER = "95e3e803-c969-5e3a-9753-ea2ad22a9a33"
_UNKNOWN = "00000000-0000-0000-c000-000000000046"
_AGILE = "94ea2b94-e9cc-49e0-c0ff-ee64ca8f5b90"
_SETTINGS = {1: "windows_disabled_app", 2: "windows_disabled_user",
             3: "windows_disabled_policy", 4: "windows_identity"}


class ToastError(Exception):
    def __init__(self, operation, hresult=None, code="windows_failed"):
        self.code = code
        self.hresult = None if hresult is None else hresult & 0xFFFFFFFF
        detail = f"（系统错误码 0x{self.hresult:08X}）" if self.hresult is not None else ""
        super().__init__(operation + detail)


def _check(result, operation):
    if _HRESULT(result).value < 0:
        raise ToastError(operation, result)


class _GUID(ctypes.Structure):
    _fields_ = [("data1", ctypes.c_uint32), ("data2", ctypes.c_uint16),
                ("data3", ctypes.c_uint16), ("data4", ctypes.c_ubyte * 8)]

    @classmethod
    def parse(cls, value):
        return cls.from_buffer_copy(UUID(value).bytes_le)


class _ComPtr:
    def __init__(self, pointer=None):
        self.pointer = _PTR(pointer)

    def call(self, slot, argtypes, *args, operation):
        table = ctypes.cast(self.pointer, ctypes.POINTER(ctypes.POINTER(_PTR))).contents
        method = _CALL(_HRESULT, _PTR, *argtypes)(table[slot])
        _check(method(self.pointer, *args), operation)

    def query(self, iid):
        result = _ComPtr()
        self.call(0, (ctypes.POINTER(_GUID), ctypes.POINTER(_PTR)),
                  ctypes.byref(_GUID.parse(iid)), ctypes.byref(result.pointer),
                  operation="获取 Windows 通知接口失败")
        return result

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        if self.pointer:
            table = ctypes.cast(self.pointer, ctypes.POINTER(ctypes.POINTER(_PTR))).contents
            _CALL(_ULONG, _PTR)(table[2])(self.pointer)
            self.pointer = _PTR()


class _WinRT:
    def __init__(self):
        self.dll = ctypes.WinDLL("combase")
        functions = {
            "RoInitialize": (_HRESULT, (ctypes.c_uint32,)),
            "RoUninitialize": (None, ()),
            "WindowsCreateString": (_HRESULT, (ctypes.c_wchar_p, ctypes.c_uint32, ctypes.POINTER(_PTR))),
            "WindowsDeleteString": (_HRESULT, (_PTR,)),
            "RoActivateInstance": (_HRESULT, (_PTR, ctypes.POINTER(_PTR))),
            "RoGetActivationFactory": (_HRESULT, (_PTR, ctypes.POINTER(_GUID), ctypes.POINTER(_PTR))),
        }
        for name, (restype, argtypes) in functions.items():
            function = getattr(self.dll, name)
            function.restype, function.argtypes = restype, argtypes

    def __enter__(self):
        result = self.dll.RoInitialize(1)  # RO_INIT_MULTITHREADED；也兼容 Qt 等已初始化的 STA。
        self.initialized = result >= 0
        if result & 0xFFFFFFFF != _CHANGED_MODE:
            _check(result, "初始化 Windows 通知失败")
        return self

    def __exit__(self, *exc):
        if self.initialized:
            self.dll.RoUninitialize()

    @contextmanager
    def string(self, value):
        handle = _PTR()
        # HSTRING 的长度单位是 UTF-16 代码单元，不能用 Python 的字符数计算 emoji。
        _check(self.dll.WindowsCreateString(value, len(value.encode("utf-16-le")) // 2,
                                           ctypes.byref(handle)), "创建通知文本失败")
        try:
            yield handle
        finally:
            self.dll.WindowsDeleteString(handle)

    def create(self, name, iid=None):
        result = _ComPtr()
        with self.string(name) as class_name:
            if iid is None:
                status = self.dll.RoActivateInstance(class_name, ctypes.byref(result.pointer))
            else:
                status = self.dll.RoGetActivationFactory(class_name, ctypes.byref(_GUID.parse(iid)),
                                                         ctypes.byref(result.pointer))
            _check(status, "创建 Windows 通知对象失败")
        return result


class _FailedHandler:
    """IUnknown 派生的敏捷事件委托，原生引用释放前保留 Python 回调及其 vtable。"""
    _live = {}
    _lock = threading.RLock()

    def __init__(self):
        self.event = threading.Event()
        self.error = None
        self.references = 1
        self.callbacks = (
            _CALL(_HRESULT, _PTR, ctypes.POINTER(_GUID), ctypes.POINTER(_PTR))(self._query),
            _CALL(_ULONG, _PTR)(self._add_ref),
            _CALL(_ULONG, _PTR)(self._release),
            _CALL(_HRESULT, _PTR, _PTR, _PTR)(self._invoke),
        )
        self.table = (_PTR * 4)(*(ctypes.cast(f, _PTR).value for f in self.callbacks))
        self.instance = ctypes.pointer(self.table)
        self.pointer = ctypes.cast(ctypes.pointer(self.instance), _PTR)
        with self._lock:
            self._live[self.pointer.value] = self

    def _query(self, this, iid, result):
        if bytes(iid.contents) in (UUID(value).bytes_le for value in (_UNKNOWN, _AGILE, _FAILED_HANDLER)):
            result[0] = self.pointer
            self._add_ref(this)
            return 0
        result[0] = None
        return _NO_INTERFACE

    def _add_ref(self, this):
        with self._lock:
            self.references += 1
            return self.references

    def _release(self, this=None):
        with self._lock:
            self.references -= 1
            if self.references == 0:
                self._live.pop(self.pointer.value, None)
            return self.references

    def _invoke(self, this, sender, args):
        try:
            code = _HRESULT()
            # args 为借用的 IToastFailedEventArgs，所有权仍在 Windows。
            _ComPtr(args).call(6, (ctypes.POINTER(_HRESULT),), ctypes.byref(code),
                               operation="读取 Windows 通知失败回执失败")
            self.error = ToastError("Windows 未能显示通知", code.value)
        except Exception as error:
            self.error = error
        self.event.set()
        return 0


def _install_root():
    return Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parents[1]


def _register_identity(root):
    """在已初始化 COM 的调用线程注册；不改动任何用户通知开关。"""
    import pythoncom
    import winreg
    import win32timezone  # GetPath 的 WIN32_FIND_DATA 时间转换会动态导入，需让打包器收集。
    from win32com.propsys import propsys, pscon
    from win32com.shell import shell, shellcon

    if getattr(sys, "frozen", False):
        target, arguments = str(root / "March7th Launcher.exe"), ""
    else:
        interpreter = Path(sys.executable)
        hidden = interpreter.with_name("pythonw.exe")
        target = str(hidden if hidden.is_file() else interpreter)
        arguments = subprocess.list2cmdline([str(root / "app.py")])
    if not Path(target).is_file() or (not getattr(sys, "frozen", False) and not (root / "app.py").is_file()):
        raise ToastError("通知快捷方式的应用入口不存在", code="windows_registration")
    shortcut = Path(shell.SHGetFolderPath(0, shellcon.CSIDL_PROGRAMS, None, 0)) / (APP_NAME + ".lnk")
    icon = str(root / "assets/logo/March7th.ico")
    link = pythoncom.CoCreateInstance(shell.CLSID_ShellLink, None, pythoncom.CLSCTX_INPROC_SERVER,
                                      shell.IID_IShellLink)
    persist = link.QueryInterface(pythoncom.IID_IPersistFile)
    store = link.QueryInterface(propsys.IID_IPropertyStore)
    if shortcut.exists():
        # IPersistFile 默认只读，更新安装路径时 SetValue 会返回 STG_E_ACCESSDENIED。
        persist.Load(str(shortcut), 2)  # STGM_READWRITE
        identity = store.GetValue(pscon.PKEY_AppUserModel_ID).GetValue()
        stored_target = link.GetPath(shell.SLGP_RAWPATH)[0]
        stored_arguments = link.GetArguments()
        same_command = stored_target.casefold() == target.casefold() and stored_arguments == arguments
        if identity != APP_ID and (identity or not same_command):
            raise ToastError("开始菜单存在同名的其他应用快捷方式", code="windows_registration")
        current = (stored_target.casefold(), stored_arguments,
                   link.GetWorkingDirectory().casefold(), link.GetIconLocation(), identity)
    else:
        current = None
    expected = (target.casefold(), arguments, str(root).casefold(), (icon, 0), APP_ID)
    if current != expected:
        shortcut.parent.mkdir(parents=True, exist_ok=True)
        link.SetPath(target)
        link.SetArguments(arguments)
        link.SetWorkingDirectory(str(root))
        link.SetIconLocation(icon, 0)
        store.SetValue(pscon.PKEY_AppUserModel_ID, propsys.PROPVARIANTType(APP_ID))
        store.Commit()
        persist.Save(str(shortcut), True)

    key_path = rf"Software\Classes\AppUserModelId\{APP_ID}"
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_READ | winreg.KEY_WRITE) as key:
        for name, value in {"DisplayName": APP_NAME, "IconUri": str(root / "assets/screenshot/March7th.png")}.items():
            try:
                previous, kind = winreg.QueryValueEx(key, name)
            except FileNotFoundError:
                previous, kind = None, None
            if previous != value or kind != winreg.REG_SZ:
                winreg.SetValueEx(key, name, 0, winreg.REG_SZ, value)


def _xml(title, content, icon):
    # XML 1.0 不接受控制字符及孤立代理项；其余文字交给 XML 库转义，绝不插入脚本。
    def text(value):
        return re.sub(r"[^\x09\x0A\x0D\x20-\uD7FF\uE000-\uFFFD\U00010000-\U0010FFFF]", "", value)
    toast = ET.Element("toast", duration="short")
    binding = ET.SubElement(ET.SubElement(toast, "visual"), "binding", template="ToastGeneric")
    ET.SubElement(binding, "text").text = text(title)
    ET.SubElement(binding, "text").text = text(content)
    if icon.is_file():
        ET.SubElement(binding, "image", placement="appLogoOverride", src=icon.as_uri())
    ET.SubElement(toast, "audio", src="ms-winsoundevent:Notification.Mail")
    return ET.tostring(toast, encoding="unicode")


def _check_setting(notifier):
    setting = ctypes.c_int32()
    try:
        notifier.call(8, (ctypes.POINTER(ctypes.c_int32),), ctypes.byref(setting),
                      operation="读取 Windows 通知开关失败")
    except ToastError as error:
        # Win32 应用首次通知前可能尚未有平台记录，Setting 会返回 ERROR_NOT_FOUND。
        # 只在这一已知情形提交一次，并在回执等待后复核；其他查询错误直接反馈。
        # https://github.com/MicrosoftDocs/windows-dev-docs/issues/1431
        if error.hresult == 0x80070490:
            return False
        raise
    if setting.value:
        raise ToastError(f"Windows 通知被禁用（状态 {setting.value}）",
                         code=_SETTINGS.get(setting.value, "windows_failed"))
    return True


def _raise_send_error(notifier, error):
    # WPN_E_NOTIFICATION_DISABLED / WPN_E_NOTIFICATION_TYPE_DISABLED。
    if isinstance(error, ToastError) and error.hresult in (0x803E0111, 0x803E0114):
        code = "windows_disabled"
        try:
            _check_setting(notifier)
        except ToastError as setting_error:
            if setting_error.code in _SETTINGS.values():
                code = setting_error.code
        raise ToastError("Windows 通知被系统设置禁用", error.hresult, code) from error
    raise error


def _show(runtime, xml):
    with ExitStack() as stack:
        manager = stack.enter_context(runtime.create("Windows.UI.Notifications.ToastNotificationManager", _MANAGER))
        notifier = stack.enter_context(_ComPtr())
        with runtime.string(APP_ID) as app_id:
            manager.call(7, (_PTR, ctypes.POINTER(_PTR)), app_id, ctypes.byref(notifier.pointer),
                         operation="创建 Windows 通知发送器失败")
        setting_known = _check_setting(notifier)

        document = stack.enter_context(runtime.create("Windows.Data.Xml.Dom.XmlDocument"))
        document_io = stack.enter_context(document.query(_XML_IO))
        with runtime.string(xml) as markup:
            document_io.call(6, (_PTR,), markup, operation="读取 Windows 通知内容失败")
        xml_document = stack.enter_context(document.query(_XML_DOCUMENT))
        factory = stack.enter_context(runtime.create("Windows.UI.Notifications.ToastNotification", _FACTORY))
        toast = stack.enter_context(_ComPtr())
        factory.call(6, (_PTR, ctypes.POINTER(_PTR)), xml_document.pointer, ctypes.byref(toast.pointer),
                     operation="创建 Windows 通知内容失败")
        attributes = stack.enter_context(toast.query(_TOAST2))
        # 每条通知独立，避免相同标题被系统当作更新而不再弹出。
        with runtime.string(uuid4().hex[:16]) as tag:
            attributes.call(6, (_PTR,), tag, operation="设置 Windows 通知标识失败")
        handler = _FailedHandler()
        token = ctypes.c_int64()
        attached = False
        try:
            toast.call(13, (_PTR, ctypes.POINTER(ctypes.c_int64)), handler.pointer, ctypes.byref(token),
                       operation="订阅 Windows 通知失败回执失败")
            attached = True
            try:
                notifier.call(6, (_PTR,), toast.pointer, operation="提交 Windows 通知失败")
            except ToastError as error:
                _raise_send_error(notifier, error)
            handler.event.wait(BANNER_SECONDS)
        finally:
            try:
                if attached:
                    toast.call(14, (ctypes.c_int64,), token, operation="释放 Windows 通知回执失败")
            finally:
                handler._release()
        if handler.error is not None:
            _raise_send_error(notifier, handler.error)
        if not setting_known and not _check_setting(notifier):
            raise ToastError("Windows 尚未识别通知身份", 0x80070490, "windows_identity")


def send_toast(title, content):
    """系统接受发送且等待期内未报告失败后返回；不表示用户已看到横幅。"""
    if sys.platform != "win32":
        raise ToastError("当前系统不支持 Windows 通知", code="windows_unavailable")
    root = _install_root()
    with _WinRT() as runtime:
        try:
            with _REGISTRATION_LOCK:
                _register_identity(root)
        except ToastError:
            raise
        except Exception as error:
            status = getattr(error, "hresult", None) or getattr(error, "winerror", None)
            raise ToastError("注册 Windows 通知身份失败", status, "windows_registration") from error
        _show(runtime, _xml(title, content, notification_logo(root)))
