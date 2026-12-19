from pathlib import Path
from module.config import cfg
from module.logger import log
import shutil
import subprocess
import sys
import os
from utils.console import pause_on_error


class Genshin_StarRail_fps_unlocker:
    @staticmethod
    def _select_asset(assets):
        for suffix in (".exe", ".7z", ".zip"):
            for asset in assets:
                name = asset.get("name", "")
                if name.startswith("Unlocker") and name.lower().endswith(suffix):
                    return asset
        return None

    @staticmethod
    def update():
        from module.update.update_handler import UpdateHandler
        from tasks.base.fastest_mirror import FastestMirror
        import requests
        import json
        response = requests.get(FastestMirror.get_github_api_mirror("winTEuser", "Genshin_StarRail_fps_unlocker"), timeout=10, headers=cfg.useragent)
        if response.status_code == 200:
            data = json.loads(response.text)
            asset = Genshin_StarRail_fps_unlocker._select_asset(data.get("assets", []))
            if asset is None:
                log.error("没有找到可用更新，请稍后再试")
                pause_on_error()
                sys.exit(0)
            url = FastestMirror.get_github_mirror(asset["browser_download_url"])
            asset_name = asset["name"]
            target_dir = os.path.abspath(cfg.genshin_starRail_fps_unlocker_path)
            os.makedirs(target_dir, exist_ok=True)
            target_exe = os.path.join(target_dir, "unlocker.exe")
            update_handler = UpdateHandler(url, target_dir, "Genshin_StarRail_fps_unlocker")
            if asset_name.lower().endswith(".exe"):
                update_handler.download_file_path = target_exe
                update_handler.download_file()
            else:
                suffix = os.path.splitext(asset_name)[1].lower()
                update_handler.download_file_path = os.path.join(
                    update_handler.temp_path,
                    f"Genshin_StarRail_fps_unlocker{suffix}",
                )
                extract_dir = update_handler.extract_folder_path
                update_handler.download_file()
                if os.path.exists(extract_dir):
                    shutil.rmtree(extract_dir, ignore_errors=True)
                os.makedirs(extract_dir, exist_ok=True)
                try:
                    subprocess.run(
                        [update_handler.exe_path, "x", "-y", update_handler.download_file_path, f"-o{extract_dir}"],
                        check=True,
                    )
                    exes = [
                        path for path in Path(extract_dir).rglob("*")
                        if path.is_file() and path.name.lower().startswith("unlocker") and path.name.lower().endswith(".exe")
                    ]
                    if len(exes) != 1:
                        raise RuntimeError(f"压缩包中未找到唯一的 Unlocker 可执行文件：{asset_name}")
                    shutil.copyfile(exes[0], target_exe)
                finally:
                    if os.path.exists(update_handler.download_file_path):
                        try:
                            os.remove(update_handler.download_file_path)
                        except OSError:
                            pass
                    shutil.rmtree(extract_dir, ignore_errors=True)
        else:
            log.error(f"获取更新信息失败：{response.status_code}")
