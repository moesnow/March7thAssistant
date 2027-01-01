"""Epic 本地安装清单，读取时无需加载游戏或 Windows 窗口组件。"""
import json
import ntpath
import os
from pathlib import Path


class EpicLaunchError(RuntimeError):
    """Epic 渠道启动失败。"""


def inside(path, root):
    try:
        path, root = ntpath.normcase(ntpath.normpath(path)), ntpath.normcase(ntpath.normpath(root))
        return ntpath.commonpath([path, root]) == root
    except ValueError:
        return False


def _launch_id(item):
    """应用标识取 命名空间:目录项:应用名，旧清单缺少前两项时退回应用名。"""
    namespace, catalog_item, app = item.get("CatalogNamespace"), item.get("CatalogItemId"), item.get("AppName")
    if not isinstance(app, str) or not app:
        return None
    if isinstance(namespace, str) and namespace and isinstance(catalog_item, str) and catalog_item:
        return f"{namespace}:{catalog_item}:{app}"
    return app


def _client_records():
    """新版 Epic 客户端（按用户安装）的清单，每行一条 JSON 记录；更新、移动和卸载都会追加新行，同一安装以最后一行为准。"""
    local = os.environ.get("LOCALAPPDATA")
    if not local:
        return
    try:
        lines = (Path(local) / "com.epicgames.eglv2/installations.jsonl").read_bytes().splitlines()
    except OSError:
        return
    latest = {}
    for line in lines:
        try:
            item = json.loads(line)
            latest[item["installationId"]] = item
        except (ValueError, TypeError, KeyError):
            continue
    for item in latest.values():
        # 已安装的游戏有内容待更新时 complete 也会为 false，因此不据此排除；附加内容通过 parentInstallationId 指向主程序。
        if not item.get("deleted") and not item.get("parentInstallationId"):
            yield item.get("dir"), _launch_id({
                "CatalogNamespace": item.get("namespace"), "CatalogItemId": item.get("itemId"),
                "AppName": item.get("artifactId")}), item.get("launchExecutable")


def _registry_records():
    """新版 Epic 客户端写入的卸载信息，清单缺失或格式变化时使用。"""
    try:
        import winreg
        uninstall = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Uninstall")
    except (ImportError, OSError):
        return
    with uninstall:
        index = 0
        while True:
            try:
                name = winreg.EnumKey(uninstall, index)
            except OSError:
                return
            index += 1
            if not name.startswith("EpicGames-"):
                continue
            try:
                with winreg.OpenKey(uninstall, name) as key:
                    record = winreg.QueryValueEx(key, "InstallLocation")[0], winreg.QueryValueEx(key, "EpicAppId")[0], None
            except OSError:
                continue
            yield record


def _manifest_records():
    """旧版 Epic 客户端的清单，每个应用一个 .item 文件。"""
    manifest_dir = Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData")) / "Epic/EpicGamesLauncher/Data/Manifests"
    for manifest in manifest_dir.glob("*.item"):
        try:
            with manifest.open(encoding="utf-8-sig") as stream:
                item = json.load(stream)
            app = item.get("AppName")
            if item.get("MainGameAppName", "") in ("", app):
                yield item.get("InstallLocation"), _launch_id(item), item.get("LaunchExecutable")
        except (OSError, ValueError, AttributeError):
            continue


def installation_records():
    """依次读取新版清单、卸载信息和旧版清单；同一目录只采用最先找到的来源，避免残留的旧记录造成冲突。"""
    known = set()
    for source in (_client_records, _registry_records, _manifest_records):
        roots = set()
        for root, app, launch in source():
            if not (isinstance(root, str) and ntpath.isabs(root) and isinstance(app, str) and app):
                continue
            key = ntpath.normcase(ntpath.normpath(root))
            if key not in known:
                roots.add(key)
                yield root, app, launch
        known |= roots


def find_epic_install(game_path, records=None):
    records = installation_records() if records is None else records
    installs = {(ntpath.normcase(ntpath.normpath(root)), app) for root, app, _ in records
                if inside(game_path, root)}
    if len(installs) > 1:
        raise EpicLaunchError("Epic 启动[打开协议]：多个 Epic 安装记录包含游戏路径，无法确认渠道实例")
    return next(iter(installs), None)
