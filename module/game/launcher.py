import os
import subprocess
import win32gui
from typing import Optional
from module.game.base import GameControllerBase
from module.game.local import LocalGameController
from utils.logger.logger import Logger


class LauncherController(GameControllerBase):
    def __init__(self, path, process_name, window_name, logger: Optional[Logger] = None,) -> None:
        super().__init__(script_path=None, logger=logger)
        self.game_path = os.path.normpath(path)
        self.process_name = process_name
        self.window_name = window_name

    def start_game_process(self, args: Optional[str] = None) -> bool:
        """启动启动器

        参数:
        - args (Optional[str]): 可选的命令行参数，例如 "--game=hkrpg_cn"，会附加到启动命令末尾。
        """
        if not os.path.exists(self.game_path):
            self.log_error(f"启动器路径不存在：{self.game_path}")
            return False

        from utils.desktop_twin import in_desktop_twin
        if in_desktop_twin():
            from utils.desktop_twin import check_launcher_not_running_elsewhere
            from utils.windows_session import process_session_id
            check_launcher_not_running_elsewhere(
                self.process_name, process_session_id(), executable=self.game_path
            )

        game_folder = self.game_path.rpartition('\\')[0]
        args_str = f' {args.strip()}' if args else ''

        # 使用 cmd start 启动（带工作目录），并附加参数
        cmd = f'cmd /C start "" /D "{game_folder}" "{self.game_path}"{args_str}'
        if not os.system(cmd):
            self.log_info(f"启动器启动：{self.game_path}{args_str}")
            return True
        else:
            self.log_error("启动启动器时发生错误")
            try:
                # 为什么有的用户环境变量内没有cmd呢？
                if args:
                    import shlex
                    args_list = shlex.split(args)
                    subprocess.Popen([self.game_path] + args_list)
                else:
                    subprocess.Popen(self.game_path)
                self.log_info(f"启动器启动：{self.game_path}{args_str}")
                return True
            except Exception as e:
                self.log_error(f"启动启动器时发生错误：{e}")
            return False

    terminate_named_process = staticmethod(LocalGameController.terminate_named_process)

    def stop_game(self) -> bool:
        """终止启动器"""
        try:
            proc_lower = (self.process_name or "").strip().lower()
            exe = self.game_path if proc_lower in ("launcher", "launcher.exe") else None
            self.terminate_named_process(self.process_name, executable=exe)
            self.log_info(f"启动器终止：{self.process_name}")
            return True
        except Exception as e:
            self.log_error(f"终止启动器时发生错误：{e}")
            return False

    def get_window_handle(self):
        result = self.get_window_handles()
        return result[0] if result else None

    def get_window_handles(self, window_names=None):
        """
        返回所有标题匹配的可见窗口，供渠道启动核实归属。
        """
        if window_names is None:
            window_names = (self.window_name,)

        def callback(hwnd, result):
            if win32gui.IsWindowVisible(hwnd):
                title = win32gui.GetWindowText(hwnd)
                if title in window_names:
                    result.append(hwnd)
        result = []
        win32gui.EnumWindows(callback, result)
        return result
