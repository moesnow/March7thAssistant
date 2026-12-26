"""桌面端游戏路径识别。导入本模块不会访问系统或加载配置。"""
import ntpath
import os
import sys
from dataclasses import dataclass

from utils.epic_install import find_epic_install, installation_records, inside


def _from_ini(path):
    if path and os.path.exists(path):
        with open(path, encoding="utf-8") as stream:
            for line in stream:
                if line.startswith("game_install_path="):
                    directory = line.split("=")[1].strip()
                    if os.path.exists(directory):
                        return os.path.abspath(os.path.join(directory, "StarRail.exe"))


def _default_path():
    return _from_ini(os.path.join(os.getenv("ProgramFiles"), "Star Rail", "config.ini"))


def _start_menu_path():
    from pylnk3 import Lnk

    shortcut = os.path.join(os.environ["ProgramData"], "Microsoft", "Windows", "Start Menu", "Programs",
                            "崩坏：星穹铁道", "崩坏：星穹铁道.lnk")
    try:
        with open(shortcut, "rb") as stream:
            ini = os.path.join(Lnk(stream).work_dir, "config.ini")
    except Exception:
        return None
    return _from_ini(ini)


def _hoyoplay_path():
    from utils.registry.star_rail_setting import get_game_path

    try:
        return get_game_path()
    except OSError:
        return None


def _wine_prefix():
    """Wine prefix 目录：优先 WINEPREFIX 环境变量，其次默认 ~/.wine。"""
    prefix = os.environ.get("WINEPREFIX")
    if prefix:
        return os.path.abspath(os.path.expanduser(prefix))
    default = os.path.join(os.path.expanduser("~"), ".wine")
    return default if os.path.isdir(default) else None


def _wine_path(win_path):
    """把 Windows 路径（C:\\Foo\\Bar.exe）转换为 Wine prefix 内的实际路径。"""
    prefix = _wine_prefix()
    text = str(win_path or "").strip().strip('"')
    if not text:
        return None
    if len(text) >= 2 and text[1] == ":" and text[0].isalpha():
        if not prefix:
            return None
        drive = text[0].lower()
        rest = text[2:].lstrip("\\/")
        parts = [item for item in rest.replace("/", "\\").split("\\") if item]
        direct = os.path.normpath(os.path.join(prefix, f"drive_{drive}", *parts))
        if os.path.exists(direct):
            return direct
        # 部分盘符只存在 Wine dosdevices 映射，没有对应的 drive_X 目录。
        mapped = os.path.normpath(os.path.join(prefix, "dosdevices", f"{drive}:", *parts))
        if os.path.exists(mapped):
            return mapped
        return direct
    if os.path.isabs(text):
        return os.path.normpath(os.path.expanduser(text))
    return None


def _ini_game_path(ini_path):
    """读取启动器 config.ini 中的 game_install_path 并转换为 prefix 内路径。"""
    if not (ini_path and os.path.exists(ini_path)):
        return None
    try:
        with open(ini_path, encoding="utf-8", errors="ignore") as stream:
            for line in stream:
                if line.startswith("game_install_path="):
                    return _wine_path(line.split("=", 1)[1].strip())
    except OSError:
        return None
    return None


def _wine_game_paths():
    """在 Wine prefix 内查找 StarRail.exe：启动器配置优先，其次有界扫描各盘符。"""
    prefix = _wine_prefix()
    if not prefix:
        return []
    candidates = []
    # 启动器默认安装位置与 Windows 相同：Program Files\Star Rail。
    configured = _ini_game_path(os.path.join(prefix, "drive_c", "Program Files", "Star Rail", "config.ini"))
    if configured:
        # game_install_path 通常指安装目录，拼上 exe 名后由下方的 isfile 校验。
        if os.path.isdir(configured):
            configured = os.path.join(configured, "StarRail.exe")
        candidates.append(configured)
    # 有界扫描：跳过 windows 等目录，深度不超过 3 层。
    try:
        drives = sorted(item for item in os.listdir(prefix) if item.startswith("drive_"))
    except OSError:
        drives = []
    for drive in drives:
        root = os.path.join(prefix, drive)
        if not os.path.isdir(root):
            continue
        for dirpath, dirnames, filenames in os.walk(root):
            depth = dirpath[len(root):].count(os.sep)
            dirnames[:] = [item for item in dirnames
                           if item.lower() not in ("windows", "lost+found") and not item.startswith(".Trash")]
            if depth >= 3:
                # 不再向下展开，但当前层的文件仍参与匹配。
                dirnames[:] = []
            for name in filenames:
                if name.lower() == "starrail.exe":
                    candidates.append(os.path.join(dirpath, name))
    seen = set()
    found = []
    for candidate in candidates:
        key = os.path.normcase(os.path.normpath(candidate))
        if key not in seen and os.path.isfile(candidate):
            seen.add(key)
            found.append(candidate)
    return found


def _wine_game_path():
    paths = _wine_game_paths()
    return paths[0] if paths else None


FLATPAK_APP_ID = "moe.launcher.the-honkers-railway-launcher"


def _flatpak_launcher_config():
    path = os.path.join(os.path.expanduser("~"), ".var", "app", FLATPAK_APP_ID,
                        "data", "honkers-railway-launcher", "config.json")
    try:
        import json
        with open(path, encoding="utf-8") as stream:
            data = json.load(stream)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _flatpak_game_paths():
    data = _flatpak_launcher_config()
    paths = ((data or {}).get("game") or {}).get("path") or {}
    found = []
    for directory in paths.values():
        if not isinstance(directory, str) or not directory:
            continue
        candidate = os.path.join(directory, "StarRail.exe")
        if os.path.isfile(candidate):
            found.append(os.path.abspath(candidate))
    return found


def _flatpak_game_path():
    paths = _flatpak_game_paths()
    return paths[0] if paths else None


def flatpak_launch_mismatch(game_path):
    """启动器当前选中的区服所安装的游戏目录与助手配置的游戏路径不一致时，返回提示消息。

    启动器按自己的 launcher.edition 拉起游戏；中/国际服同时安装时两者可能不同，
    实际启动的游戏便不是助手记录的那个。配置读不到或区服一致时返回 None。
    """
    if not game_path:
        return None
    data = _flatpak_launcher_config()
    if not isinstance(data, dict):
        return None
    edition = str((data.get("launcher") or {}).get("edition") or "").strip().lower()
    directory = ((data.get("game") or {}).get("path") or {}).get(edition)
    if not (isinstance(directory, str) and directory):
        return None
    configured = os.path.dirname(os.path.abspath(game_path))
    launcher = os.path.abspath(directory)
    try:
        same_directory = os.path.samefile(configured, launcher)
    except OSError:
        same_directory = (os.path.normcase(os.path.realpath(configured))
                          == os.path.normcase(os.path.realpath(launcher)))
    if same_directory:
        return None
    return (f"启动器当前选择的区服（{edition}）安装在 {launcher}，"
            f"与助手配置的游戏目录 {configured} 不一致，"
            "请在 Honkers Launcher 或助手设置中使两者一致后再启动")


def _same_path(a, b):
    try:
        return os.path.samefile(a, b)
    except OSError:
        return path_key(os.path.abspath(a)) == path_key(os.path.abspath(b))


def launch_method_for_path(path):
    """按路径识别 Linux 本地客户端的推荐启动方式；仅区分 Wine 与 Flatpak。"""
    if sys.platform != "linux" or not path:
        return None
    try:
        if any(_same_path(path, item) for item in _flatpak_game_paths()):
            return "flatpak"
    except Exception:
        pass
    try:
        if any(_same_path(path, item) for item in _wine_game_paths()):
            return "direct"
    except Exception:
        pass
    return None


def _detected_launch_method(config, method):
    current = getattr(config, "game_launch_method", "direct")
    if current in (None, ""):
        return True
    # 仅在路径为空或仍为模板值时推断启动方式。旧安装迁移后只更新路径。
    default_path = getattr(config, "_account_defaults", {}).get("game_path")
    return (current == "direct" and method == "flatpak"
            and (not config.game_path or config.game_path == default_path))


def detect_game_path(config):
    """启动时沿用旧版判断：ini 中目录存在就保存，不额外探测其它来源。"""
    if not config.game_path or not os.path.exists(config.game_path):
        if sys.platform == "win32":
            detectors = ((_hoyoplay_path, None), (_default_path, None), (_start_menu_path, None))
        else:
            detectors = ((_wine_game_path, "direct"), (_flatpak_game_path, "flatpak"))
        for detect, method in detectors:
            path = detect()
            if path:
                values = {"game_path": os.path.abspath(path)}
                if method and _detected_launch_method(config, method):
                    values["game_launch_method"] = method
                setter = getattr(config, "set_values", None)
                if setter is not None and len(values) > 1:
                    setter(values)
                else:
                    for key, value in values.items():
                        config.set_value(key, value)
                break


def detect_launcher_path(config):
    from utils.registry.star_rail_setting import get_launcher_path

    if os.path.exists(config.launcher_path):
        return
    try:
        path = get_launcher_path()
    except OSError:
        return False
    if path:
        config.set_value("launcher_path", os.path.abspath(path))
        return True
    return False


@dataclass(frozen=True)
class Found:
    path: str
    source: str


def _running_paths():
    import psutil

    for process in psutil.process_iter(["name", "exe"]):
        if (process.info.get("name") or "").lower() == "starrail.exe":
            yield process.info.get("exe")


def _hoyoplay_paths():
    from utils.registry.star_rail_setting import game_paths

    return game_paths(skip_errors=True)


def path_key(path):
    return ntpath.normcase(ntpath.normpath(path))


def epic_managed(path, records=None):
    if sys.platform != "win32" or not path:
        return False
    try:
        return find_epic_install(path, records) is not None
    except Exception:
        return False


def _epic_paths(records):
    for root, _, launch in records:
        if isinstance(launch, str) and ntpath.basename(launch).lower() == "starrail.exe":
            candidate = os.path.join(root, launch)
            if inside(candidate, root):
                yield candidate
        for subdir in ("", "Game", "Star Rail Games", "Games/Star Rail Games", "Games/Star Rail", "Games/StarRail"):
            yield os.path.join(root, subdir, "StarRail.exe")


def search_games(configured) -> list[Found]:
    if sys.platform == "linux":
        found = {}
        sources = (("configured", lambda: (configured,)),
                   ("wine", lambda: (_wine_game_path(),)),
                   ("flatpak", _flatpak_game_paths))
        for source, paths in sources:
            try:
                for path in paths():
                    if not path or not os.path.isfile(path):
                        continue
                    key = path_key(os.path.abspath(path))
                    if key not in found:
                        found[key] = Found(os.path.abspath(path), source)
                    elif source != "configured" and found[key].source == "configured":
                        found[key] = Found(found[key].path, source)
            except Exception:
                continue
        return list(found.values())
    if sys.platform != "win32":
        return []
    found = {}
    try:
        records = list(installation_records())
    except Exception:
        records = []
    sources = (("configured", lambda: (configured,)), ("running", _running_paths),
               ("hoyoplay", _hoyoplay_paths), ("default", lambda: (_default_path(),)),
               ("start_menu", lambda: (_start_menu_path(),)), ("epic", lambda: _epic_paths(records)))
    for source, paths in sources:
        try:
            for path in paths():
                if not path or not os.path.isfile(path):
                    continue
                key = path_key(os.path.abspath(path))
                if key not in found:
                    managed = epic_managed(path, records)
                    if source != "epic" or managed:
                        found[key] = Found(os.path.abspath(path), "epic" if managed else source)
        except Exception:
            continue
    return list(found.values())
