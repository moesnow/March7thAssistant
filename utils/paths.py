"""Desktop data paths. Selecting a layout never creates files or starts a migration."""
from dataclasses import dataclass
import json
import os
import re
from pathlib import Path, PurePosixPath
import sys

USERDATA = "userdata"
CONFIG = "config.yaml"
MIGRATION_RECORD = "migration.json"
RESTORE_RECORD = ".restore.json"
RECOVERY_ENV = "M7A_DATA_RECOVERY_PENDING"
COOKIES = "browser/cookies.enc"
PROFILE = "3rdparty/WebBrowser/UserProfile"
LEGACY_MARKERS = (CONFIG, CONFIG + ".bak", "settings", "config/workflows")
GACHA = "gacha"
OLD_GACHA = "gacha/warp.json"
LEGACY_GACHA = "logs/gacha"
UID_FILE = re.compile(r"[0-9]+\.json")
UID_BACKUP = re.compile(r"[0-9]+\.json\.[\w.-]+\.bak", re.ASCII)
# Archive member names use the new layout, including when backing up an old installation.
CRITICAL = {
    CONFIG + ".bak": CONFIG + ".bak",
    CONFIG + ".prefallback": CONFIG + ".prefallback",
    "accounts": "settings/accounts",
    "workflows": "config/workflows",
    OLD_GACHA: "warp.json",
    "exports/characters.json": "characters.json",
    "exports/characters.partial.json": "characters.partial.json",
    COOKIES: "settings/cookies.enc",
    CONFIG: CONFIG,
}
LOGS = "logs"
SCREENSHOTS = "screenshots"
CRASH_LOG = "crash.log"
CONFIG_DIAG_LOG = "config_diag.log"
# 实机验证工具按源码目录保存断点，独立于它为任务创建的临时用户配置。
ADB_BUILDTARGET_DROPS = "temp/adb-buildtarget/all-drops"
OPTIONAL = {LOGS: LOGS, SCREENSHOTS: SCREENSHOTS, "browser": PROFILE}
TOOL_DIRS = {"universe": "3rdparty/Auto_Simulated_Universe", "fight": "3rdparty/Fhoe-Rail"}
EXTERNAL = {"universe": ("info.yml", "info_old.yml"), "fight": ("config.json",)}
SESSION_ENV = "M7A_SESSION_LAYOUT"
APP_NAME = "March7thAssistant"


def strip_windows_long_path(path: str) -> str:
    """移除 Windows 扩展路径前缀，供启动目录和普通路径比较使用。"""
    if not path:
        return path
    if path[:8].upper() == "\\\\?\\UNC\\":
        return "\\\\" + path[8:]
    if path.startswith("\\\\?\\"):
        return path[4:]
    return path


def runtime_path(path: str) -> str:
    """启动时使用普通绝对路径，仅在实际超长时保留 Windows 扩展前缀。"""
    if os.name != "nt" or not path:
        return path
    plain = strip_windows_long_path(os.path.normpath(os.path.abspath(path)))
    if len(plain) < 260:
        return plain
    if plain.startswith("\\\\"):
        return "\\\\?\\UNC\\" + plain[2:]
    return "\\\\?\\" + plain


def bundle_path(executable=None) -> Path | None:
    """在 macOS 冻结态 ``*.app/Contents/MacOS/`` 内返回 ``*.app`` 路径，否则返回 ``None``。"""
    if sys.platform != "darwin" or not getattr(sys, "frozen", False):
        return None
    target = sys.executable if executable is None else executable
    if not target:
        return None
    exe = Path(target).resolve()
    macos_dir = exe.parent
    contents_dir = macos_dir.parent
    app_dir = contents_dir.parent
    if macos_dir.name == "MacOS" and contents_dir.name == "Contents" and app_dir.suffix.lower() == ".app":
        return app_dir
    return None


def is_macos_app_bundle(executable=None) -> bool:
    """当前进程（或指定可执行文件）是否以 macOS ``.app`` 打包形态运行。"""
    return bundle_path(executable) is not None


def executable_dir() -> Path:
    """冻结态返回可执行文件所在目录，源码态返回仓库根目录。"""
    if getattr(sys, "frozen", False):
        return Path(runtime_path(str(Path(sys.executable).resolve().parent)))
    return Path(__file__).resolve().parents[1]


def resource_dir() -> Path:
    """只读程序资源根目录：macOS ``.app`` 为 ``Contents/Resources``，其他冻结态为可执行目录，源码态为仓库根目录。"""
    bundle = bundle_path()
    if bundle is not None:
        return bundle / "Contents" / "Resources"
    return executable_dir()


def cli_executable_path() -> str:
    """当前运行形态下的任务 / CLI 可执行文件路径。"""
    bundle = bundle_path()
    if bundle is not None:
        return str(bundle / "Contents" / "MacOS" / "m7a")
    if getattr(sys, "frozen", False):
        if sys.platform == "win32":
            return runtime_path(str(executable_dir() / "March7th Assistant.exe"))
        return runtime_path(os.path.abspath(sys.executable))
    return runtime_path(sys.executable)


def gui_executable_path() -> str:
    """当前运行形态下的图形界面可执行文件路径。"""
    bundle = bundle_path()
    if bundle is not None:
        return str(bundle / "Contents" / "MacOS" / "March7th Assistant")
    if getattr(sys, "frozen", False):
        if sys.platform == "win32":
            return runtime_path(str(executable_dir() / "March7th Launcher.exe"))
        return runtime_path(os.path.abspath(sys.executable))
    return runtime_path(sys.executable)


def _is_macos_bundle_install(install) -> bool:
    if not is_macos_app_bundle():
        return False
    try:
        return Path(install).resolve() == resource_dir().resolve()
    except OSError:
        return False


def _is_inside_macos_bundle(path: Path) -> bool:
    bundle = bundle_path()
    if bundle is None:
        return False
    try:
        resolved = path.resolve()
        bundle_resolved = bundle.resolve()
        return resolved == bundle_resolved or resolved.is_relative_to(bundle_resolved)
    except OSError:
        return False


def resolve_custom_data_dir(install, override) -> Path:
    """解析 ``--data-dir`` / ``M7A_DATA_DIR`` 指定的自定义数据目录。

    macOS ``.app`` 打包态下，相对路径改按 Application Support 目录解析，
    并禁止最终目录落入当前 ``.app`` 应用包内部。
    """
    install_path = Path(install).absolute()
    override_path = Path(override)
    if _is_macos_bundle_install(install_path):
        override_path = override_path.expanduser()
        base = default_macos_support_dir()
        resolved = override_path.resolve() if override_path.is_absolute() else (base / override_path).resolve()
        if _is_inside_macos_bundle(resolved):
            raise ValueError(
                f"macOS 安装版不能将数据目录设置在 .app 应用包内部（{resolved}），请指定应用包外的路径。"
            )
        return resolved
    return (install_path / override_path).resolve()


def default_macos_support_dir() -> Path:
    """macOS ``.app`` 默认可写应用支持目录（遵循 ``Path.home()`` 以便测试与用户环境隔离）。"""
    return Path.home() / "Library" / "Application Support" / "March7thAssistant"


def default_data_dir(install) -> Path:
    """给定安装目录对应的默认 ``userdata`` 目录。"""
    install_path = Path(install).absolute()
    if _is_macos_bundle_install(install_path):
        return default_macos_support_dir() / USERDATA
    return install_path / USERDATA


def init_process_paths(entry_file: str) -> str:
    """规范化进程自身路径并切换工作目录到程序资源目录，避免短路径下残留 ``\\\\?\\`` 前缀。"""
    if os.name == "nt":
        if sys.executable:
            sys.executable = runtime_path(sys.executable)
        if sys.argv and sys.argv[0] and (getattr(sys, "frozen", False) or sys.argv[0].startswith("\\\\?\\")):
            sys.argv[0] = runtime_path(sys.argv[0])
    if is_macos_app_bundle():
        app_dir = str(resource_dir())
    elif getattr(sys, "frozen", False):
        app_dir = runtime_path(os.path.dirname(sys.executable))
    else:
        app_dir = runtime_path(os.path.dirname(os.path.abspath(entry_file)))
    os.chdir(app_dir)
    return app_dir


@dataclass(frozen=True)
class Layout:
    install: Path
    root: Path
    mode: str
    pending: tuple = ()

    @property
    def storage(self):
        return self.install / USERDATA if self.mode == "legacy" else self.root

    def path(self, member):
        if self.mode == "legacy" or member in self.pending:
            return self.install / legacy_name(member)
        return self.root / member

    def serialize(self):
        return json.dumps([str(self.install), str(self.root), self.mode, self.pending], ensure_ascii=True)


def is_uid_member(member):
    directory, _, name = member.partition("/")
    return directory == GACHA and bool(UID_FILE.fullmatch(name))


def is_extra_backup(member):
    if "\\" in member or ":" in member:
        return False
    p = PurePosixPath(member)
    if len(p.parts) == 1:
        return p.name.startswith(CONFIG + ".bak-")
    return (p.parent.as_posix() == GACHA and
            (bool(UID_BACKUP.fullmatch(p.name)) or
             (p.name.startswith("warp.json.") and p.name.endswith(".bak"))))


def legacy_name(member):
    if member == GACHA:
        return LEGACY_GACHA
    parent, _, name = member.partition("/")
    if parent == GACHA and (UID_FILE.fullmatch(name) or UID_BACKUP.fullmatch(name)):
        return LEGACY_GACHA + "/" + name
    if member.startswith(GACHA + "/"):
        return member.split("/", 1)[1]
    return CRITICAL.get(member, OPTIONAL.get(member, member))


def select(install, override=None):
    install = Path(install).absolute()
    if override:
        return Layout(install, resolve_custom_data_dir(install, override), "custom")
    new = default_data_dir(install)
    if _is_macos_bundle_install(install):
        return Layout(install, new, "userdata")
    if (sys.platform == "android" or hasattr(sys, "getandroidapilevel") or
            (not (new / CONFIG).is_file() and (install / CONFIG).exists())):
        return Layout(install, install, "legacy")
    try:
        record = json.loads((new / MIGRATION_RECORD).read_text(encoding="utf-8"))
        if record.get("phase") == "moving" and (install / CONFIG).is_file():
            return Layout(install, install, "legacy")
        pending = tuple(k for k in record.get("pending", ()) if k in OPTIONAL and (install / OPTIONAL[k]).exists())
    except (OSError, ValueError, TypeError, AttributeError):
        pending = ()
    return Layout(install, new, "userdata", pending)


def inherited(install, value):
    if value:
        try:
            install_path = Path(install).absolute()
            base, root, mode, pending = json.loads(value)
            root = Path(root)
            if (Path(base) == install_path and root.is_absolute() and isinstance(pending, list) and
                    all(k in OPTIONAL for k in pending) and (
                    mode == "custom" and not (_is_macos_bundle_install(install_path) and _is_inside_macos_bundle(root)) or
                    mode == "legacy" and root == install_path and not _is_macos_bundle_install(install_path) or
                    mode == "userdata" and root == default_data_dir(install_path))):
                return Layout(install_path, root, mode, tuple(pending))
        except (ValueError, TypeError):
            pass


def readonly_role():
    """The updater and other observers declare this role before importing the app."""
    return os.environ.get("MARCH7TH_CONFIG_READONLY", "").lower() in ("1", "true")


_layout = None


def layout():
    global _layout
    if _layout is None:
        install = Path.cwd()
        _layout = inherited(install, os.getenv(SESSION_ENV)) or select(install, os.getenv("M7A_DATA_DIR"))
    return _layout


def child_arguments():
    # Windows Terminal and scheduled tasks can start processes with their own environment.
    snapshot = os.getenv(SESSION_ENV)
    return ["--data-session", snapshot] if snapshot else []


def data_dir():
    return str(layout().root)


def config_path():
    return str(layout().path(CONFIG))


def config_backup_path(source=None):
    return f"{config_path() if source is None else source}.bak"


def settings_dir():
    current = layout()
    return str(current.install / "settings" if current.mode == "legacy" else current.root)


def accounts_dir():
    return str(layout().path("accounts"))


def cookies_path():
    return str(layout().path(COOKIES))


def workflows_dir():
    return str(layout().path("workflows"))


def gacha_dir(current=None):
    return str((current or layout()).path(GACHA))


def gacha_path(uid=None, *, current=None):
    current = current or layout()
    if uid is None:
        return str(current.path(OLD_GACHA))
    if not re.fullmatch(r"[0-9]+", str(uid)):
        raise ValueError("无效的 UID")
    return str(current.path(f"{GACHA}/{uid}.json"))


def characters_path(*, partial=False):
    return str(layout().path("exports/characters.partial.json" if partial else "exports/characters.json"))


def logs_dir():
    return str(layout().path("logs"))


def runs_dir():
    return os.path.join(logs_dir(), "runs")


def error_screenshots_dir():
    return os.path.join(logs_dir(), SCREENSHOTS)


def webdump_dir():
    return os.path.join(logs_dir(), "webdump")


def qr_login_path():
    return os.path.join(logs_dir(), "qrcode_login.png")


def crash_log_path():
    return os.path.join(logs_dir(), CRASH_LOG)


def config_diag_path():
    return os.path.join(logs_dir(), CONFIG_DIAG_LOG)


def screenshots_dir():
    return str(layout().path("screenshots"))


def cache_dir():
    return str(layout().storage / "cache")


def browser_install_dir():
    current = layout()
    if _is_macos_bundle_install(current.install):
        return str(default_macos_support_dir() / "WebBrowser")
    return str(current.install / "3rdparty" / "WebBrowser")


def browser_profile_dir(install_dir=None):
    current = layout()
    if install_dir and (current.mode == "legacy" or "browser" in current.pending):
        return os.path.join(install_dir, "UserProfile")
    return str(current.path("browser"))


def universe_config_path(tool_dir=None, *, legacy=False):
    return os.path.join(tool_dir or layout().install / TOOL_DIRS["universe"],
                        EXTERNAL["universe"][int(legacy)])


def fight_config_path(tool_dir=None):
    return os.path.join(tool_dir or layout().install / TOOL_DIRS["fight"], EXTERNAL["fight"][0])


def cli_helper_path() -> str:
    """Bundled command-line helper used by the macOS GUI to run tasks."""
    return str(Path(sys.executable).resolve().parent / "m7a")
