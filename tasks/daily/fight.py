from module.screen import screen
from module.config import cfg
from module.config.platform import get_control_backend
from module.game import cloud_game, require_desktop_task
from module.localization import tr
from module.logger import log
from module.notification.notification import NotificationLevel
from tasks.base.base import Base
from tasks.base.team import Team
from tasks.base.pythonchecker import PythonChecker
from utils.external_config import tool_settings
from utils.command import subprocess_with_timeout
import subprocess
import sys
import os
from module.config import fhoe_config
from module.update.extractor import strip_windows_long_path
from utils.console import pause_on_error, pause_and_retry


class Fight:

    @staticmethod
    def update():
        from module.update.update_handler import UpdateHandler
        from tasks.base.fastest_mirror import FastestMirror
        if cfg.fight_operation_mode == "exe":
            import requests
            import json
            response = requests.get(FastestMirror.get_github_api_mirror("linruowuyin", "Fhoe-Rail"), timeout=10, headers=cfg.useragent)
            if response.status_code == 200:
                data = json.loads(response.text)
                url = None
                for asset in data["assets"]:
                    url = FastestMirror.get_github_mirror(asset["browser_download_url"])
                    break
                if url is None:
                    log.error("没有找到可用更新，请稍后再试")
                    pause_on_error()
                    sys.exit(0)
                update_handler = UpdateHandler(url, cfg.fight_path, "Fhoe-Rail", os.path.join(cfg.fight_path, "map"), tool_kind="fight")
                update_handler.run()
            else:
                log.error(f"获取更新信息失败：{response.status_code}")
        elif cfg.fight_operation_mode == "source":
            cfg.set_value("fight_requirements", False)
            url = FastestMirror.get_github_mirror(
                "https://github.com/linruowuyin/Fhoe-Rail/archive/master.zip")
            update_handler = UpdateHandler(url, cfg.fight_path, "Fhoe-Rail-master", tool_kind="fight")
            update_handler.run()

    @staticmethod
    def check_path():
        status = False
        if cfg.fight_operation_mode == "exe":
            if not os.path.exists(os.path.join(cfg.fight_path, "Fhoe-Rail.exe")):
                status = True
        elif cfg.fight_operation_mode == "source":
            if not os.path.exists(os.path.join(cfg.fight_path, "fhoe.py")):
                status = True
            if not os.path.exists(os.path.join(cfg.fight_path, "点这里啦.exe")):
                status = True
        if status:
            log.warning(f"锄大地路径不存在: {cfg.fight_path}")
            Fight.update()

    @staticmethod
    def check_requirements():
        if not cfg.fight_requirements:
            log.info("开始安装依赖")
            from tasks.base.fastest_mirror import FastestMirror
            subprocess.run([cfg.python_exe_path, "-m", "pip", "install", "-i",
                           FastestMirror.get_pypi_mirror(), "pip", "--upgrade"])
            while not subprocess.run([cfg.python_exe_path, "-m", "pip", "install", "-i", FastestMirror.get_pypi_mirror(), "-r", "requirements.txt"], check=True, cwd=cfg.fight_path):
                log.error("依赖安装失败")
                pause_and_retry()
            log.info("依赖安装成功")
            cfg.set_value("fight_requirements", True)

    @staticmethod
    def before_start():
        require_desktop_task(cfg, tr("锄大地"))
        Fight.check_path()
        if cfg.fight_operation_mode == "source":
            PythonChecker.run()
            Fight.check_requirements()
        return True

    @staticmethod
    def start():
        log.hr("准备锄大地", 0)

        if sys.platform != 'win32':
            log.warning("锄大地功能仅支持 Windows 平台")
            return False

        if get_control_backend(cfg) == "cloud" and cloud_game.is_headless():
            log.error("锄大地不支持无界面模式运行")
            return False

        if Fight.before_start():
            with tool_settings("fight", cfg.fight_path, log):
                # 切换队伍
                if cfg.fight_team_enable:
                    Team.change_to(cfg.fight_team_number)

                fhoe_config.auto_config()
                log.info("开始锄大地")
                screen.change_to('main')

                fight_dir = strip_windows_long_path(os.path.abspath(cfg.fight_path))
                command = [os.path.join(fight_dir, "Fhoe-Rail.exe")] if cfg.fight_operation_mode == "exe" else [cfg.python_exe_path, "fhoe.py"]
                if subprocess_with_timeout(command, cfg.fight_timeout * 3600, fight_dir, None if cfg.fight_operation_mode == "exe" else cfg.env):
                    cfg.save_timestamp("fight_timestamp")
                    Base.send_notification_with_screenshot(cfg.notify_template['FightCompleted'], NotificationLevel.ALL)
                    return True

        log.error("锄大地失败")
        log_path = os.path.join(cfg.fight_path, "logs")
        log.error(f"锄大地日志路径: {log_path}")
        Base.send_notification_with_screenshot(cfg.notify_template['FightNotCompleted'], NotificationLevel.ERROR)
        return False

    @staticmethod
    def gui():
        if not Fight.before_start() or cfg.fight_operation_mode not in ("exe", "source"):
            return False
        with tool_settings("fight", cfg.fight_path, log, collect_on_exit=False):
            fight_dir = strip_windows_long_path(os.path.abspath(cfg.fight_path))
            if cfg.fight_operation_mode == "exe":
                subprocess.run(["start", "Fhoe-Rail.exe", "--debug"], shell=True, check=True, cwd=fight_dir)
            else:
                subprocess.run(["start", "点这里啦.exe"], shell=True, check=True, cwd=fight_dir, env=cfg.env)
        return True
