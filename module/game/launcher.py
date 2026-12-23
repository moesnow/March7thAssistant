import os
from pathlib import Path
import subprocess
import time
import psutil
import win32gui
import win32process
from typing import Optional
from module.game.base import GameControllerBase
from module.game.local import LocalGameController
from utils.logger.logger import Logger
from utils.pause import pause_ctl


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

    def get_process_id(self, hwnd: Optional[int] = None) -> Optional[int]:
        """读取启动器窗口对应的进程 PID。"""
        target = self.get_window_handle() if hwnd is None else hwnd
        if not target:
            return None
        try:
            _, pid = win32process.GetWindowThreadProcessId(target)
            return int(pid) if pid else None
        except Exception:
            return None

    def get_window_handle(self):
        """定位属于配置启动器进程的可见窗口，避免误匹配同名浏览器或文件夹窗口。"""
        candidates = self.get_window_handles()
        if not candidates:
            return None
        expected_stem = Path(self.process_name).stem.casefold() if self.process_name else ""
        if not expected_stem:
            return candidates[0]
        for hwnd in candidates:
            try:
                _, pid = win32process.GetWindowThreadProcessId(hwnd)
                proc_stem = Path(psutil.Process(pid).name()).stem.casefold()
            except (psutil.Error, OSError):
                continue
            if proc_stem == expected_stem:
                return hwnd
        return None

    def wait_for_window(self, timeout: float = 30.0, poll_interval: float = 0.5) -> Optional[int]:
        """等待启动器窗口出现（不强制切换到前台，暂停期间不计入超时）。"""
        deadline = time.monotonic() + max(0.0, float(timeout))
        while True:
            before_pause = time.monotonic()
            pause_ctl.checkpoint()
            deadline += time.monotonic() - before_pause
            hwnd = self.get_window_handle()
            if hwnd:
                return hwnd
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None
            time.sleep(min(poll_interval, remaining))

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
